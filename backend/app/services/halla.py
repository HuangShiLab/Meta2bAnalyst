"""
Meta2bAnalyst - HAllA (Hierarchical All-against-All association testing)
========================================================================
A NumPy/SciPy reimplementation of the HAllA idea (biobakery/halla,
Huttenhower lab): find which microbes associate with which metabolites
without testing every feature pair blindly.

The algorithm implemented here (stated exactly, so results are readable):

1. each layer's features are hierarchically clustered (average linkage on
   the distance ``1 - |correlation|`` between features, the correlation
   being Spearman by default);
2. top-down: the pair of root clusters is tested first.  The omnibus
   statistic of a cluster pair is the maximum |correlation| over all
   feature pairs between the two clusters; clusters larger than
   ``MAX_REPRESENTATIVES`` members are represented by their most central
   features (highest mean within-cluster |correlation|) -- a stated cap;
3. the null distribution of the omnibus statistic comes from permuting the
   sample order of the metabolome.  The same ``n_permutations`` permutations
   are reused for every test: for each permutation the FULL p x q
   correlation matrix X vs permuted Y is computed once, and every cluster
   pair's null maximum is the maximum over the sub-block of that matrix --
   cheap, and consistent across all tests;
4. Benjamini-Hochberg FDR is applied per hierarchy level among the tests
   performed at that level; the traversal descends into the children of a
   cluster pair only when the pair is significant (q < ``fdr``).  Internal
   clusters smaller than ``min_cluster_size`` are never tested; the descent
   jumps straight to their leaves (single features);
5. at the bottom, the individual feature pairs reached through significant
   chains are reported when their own permutation p-value survives BH
   across all candidate pairs.

What is NOT copied from the original software: HAllA's distance-correlation
duality, its chi-square/MIC omnibus options and its hierarchical FDR
weighting; this implementation uses the max-|rho| omnibus with permutation
p-values throughout, which is the variant Meta2bAnalyst's eight-step protocol
(hierarchy-based association step) uses.

References
----------
- HAllA (Huttenhower lab, github.com/biobakery/halla): Ghazi A R, Sucipto K,
  Rahnavard A, et al. "High-sensitivity pattern discovery in large, paired
  multiomic datasets". Bioinformatics 38(Suppl. 1):i378-i385 (2022);
  doi:10.1093/bioinformatics/btac232
- Muller E, Bamberger T, Borenstein E (2026). Nat. Microbiol. 11:1153-1167,
  doi:10.1038/s41564-026-02328-0 -- the review whose reading guide defines
  Meta2bAnalyst's eight-step protocol (cited for the microbe-metabolite
  association research question, not for a step).
- Benjamini Y & Hochberg Y (1995). Controlling the false discovery rate.
  J. R. Stat. Soc. B 57:289-300.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from scipy.cluster.hierarchy import leaves_list, linkage
from scipy.spatial.distance import squareform

from app.services.multiomics_common import (
    FIDELITY_REIMPLEMENTATION,
    align_layers,
    bh_fdr,
    check_orientation,
    clr_transform,
    corr_matrix,
    engine_record,
    fill_feature_mean,
    permutation_pvalue,
    prepare_metabolome,
    sanitize_json,
    top_table,
)

logger = logging.getLogger(__name__)

ENGINE = "halla-python"
MODULE = "halla"
REFERENCE = (
    "HAllA (Huttenhower lab, biobakery/halla): 'High-sensitivity pattern discovery in large, "
    "paired multiomic datasets', Bioinformatics 38(Suppl. 1):i378-i385, 2022, "
    "doi:10.1093/bioinformatics/btac232; Muller, Bamberger & Borenstein 2026, "
    "Nat. Microbiol. 11:1153-1167, doi:10.1038/s41564-026-02328-0 "
    "(association research question). Per the eight-step protocol, which follows "
    "a Chinese reading guide to the review."
)
FIDELITY_NOTE = (
    "NumPy/SciPy reimplementation of HAllA's hierarchical all-against-all testing "
    "(average-linkage clustering on 1-|rho|, omnibus max-|rho| permutation test, "
    "top-down descent, per-level BH-FDR); not the original halla package."
)

CORRELATIONS = ("spearman", "pearson")
#: clusters larger than this are summarised by their most central features
MAX_REPRESENTATIVES = 12
MIN_PERMUTATIONS = 10
#: safety bound for the traversal depth
MAX_LEVELS = 2000


# ──────────────────────────────────────────────────────────────────────────────
# preprocessing (module-1 style: fill, transform, top-variance cap)
# ──────────────────────────────────────────────────────────────────────────────

def _rank_columns(M: np.ndarray) -> np.ndarray:
    """Column-wise average ranks (NaN propagated)."""
    out = np.full(M.shape, np.nan, dtype=float)
    for j in range(M.shape[1]):
        col = M[:, j]
        ok = ~np.isnan(col)
        if ok.any():
            out[ok, j] = pd.Series(col[ok]).rank().to_numpy()
    return out


def _cap_features(M: pd.DataFrame, max_features: int) -> Tuple[pd.DataFrame, int]:
    """Keep the ``max_features`` highest-variance features (original order)."""
    if max_features and M.shape[1] > int(max_features):
        var = M.var(axis=0, ddof=0)
        keep = set(var.sort_values(ascending=False, kind="stable").head(int(max_features)).index)
        dropped = M.shape[1] - len(keep)
        return M.loc[:, [c for c in M.columns if c in keep]], int(dropped)
    return M, 0


# ──────────────────────────────────────────────────────────────────────────────
# dendrogram handling
# ──────────────────────────────────────────────────────────────────────────────

def _cluster_tree(Rabs: np.ndarray) -> Dict[str, Any]:
    """Average-linkage dendrogram of the features on distance 1 - |corr|."""
    m = Rabs.shape[0]
    D = 1.0 - np.clip(Rabs, 0.0, 1.0)
    D = (D + D.T) / 2.0
    np.fill_diagonal(D, 0.0)
    members = {i: [i] for i in range(m)}
    children: Dict[int, Tuple[int, int]] = {}
    leaf_order = list(range(m))
    if m >= 2:
        Z = linkage(squareform(D, checks=False), method="average")
        for i, row in enumerate(Z):
            a, b = int(row[0]), int(row[1])
            members[m + i] = members[a] + members[b]
            children[m + i] = (a, b)
        leaf_order = [int(v) for v in leaves_list(Z)]
    return {"members": members, "children": children, "root": 2 * m - 2 if m >= 2 else 0,
            "leaf_order": leaf_order}


def _testable_descendants(node: int, tree: Dict[str, Any], min_size: int) -> List[int]:
    """The node itself when it is a leaf or big enough; otherwise its testable
    descendants (sub-``min_size`` internal nodes are never tested)."""
    if node not in tree["children"]:
        return [node]
    if len(tree["members"][node]) >= min_size:
        return [node]
    out: List[int] = []
    for ch in tree["children"][node]:
        out.extend(_testable_descendants(ch, tree, min_size))
    return out


def _children_testable(node: int, tree: Dict[str, Any], min_size: int) -> List[int]:
    """Testable children of ``node`` for the next level (a leaf cannot descend)."""
    if node not in tree["children"]:
        return [node]
    out: List[int] = []
    for ch in tree["children"][node]:
        out.extend(_testable_descendants(ch, tree, min_size))
    return out


def _representatives(node: int, tree: Dict[str, Any], Rabs: np.ndarray,
                     cap: int) -> List[int]:
    """Up to ``cap`` members: the most central features of the cluster."""
    mem = tree["members"][node]
    if len(mem) <= cap:
        return list(mem)
    S = Rabs[np.ix_(mem, mem)]
    centr = (S.sum(axis=1) - 1.0) / max(len(mem) - 1, 1)   # diag (=1) removed
    order = np.argsort(-centr, kind="stable")[:cap]
    return [mem[i] for i in order]


def _node_label(node: int, tree: Dict[str, Any], names: Sequence[str]) -> str:
    if node not in tree["children"]:
        return str(names[node])
    return f"cl{node - len(names)}"


# ──────────────────────────────────────────────────────────────────────────────
# public entry point
# ──────────────────────────────────────────────────────────────────────────────

def run_halla(
    df: pd.DataFrame,
    df2: Optional[pd.DataFrame] = None,
    metadata_df: Optional[pd.DataFrame] = None,
    n_permutations: int = 100,
    min_cluster_size: int = 3,
    correlation: str = "spearman",
    max_features: int = 500,
    fdr: float = 0.05,
    random_state: int = 42,
    link_by: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Hierarchical All-against-All association testing (module ``halla``).

    Args:
        df: microbiome table, features x samples (as sessions store it).
        df2: metabolome table, features x samples.  Required.
        metadata_df: samples x variables (only used with ``link_by``).
        n_permutations: permutations of the metabolome sample order forming
            the omnibus null (shared across all tests).  p-values cannot be
            smaller than ``1 / (n_permutations + 1)``.
        min_cluster_size: internal clusters smaller than this are never
            tested; the descent goes straight to their leaves.
        correlation: ``spearman`` (default) or ``pearson``, used both for the
            feature clustering and the omnibus statistic.
        max_features: per layer, keep only this many highest-variance features.
        fdr: BH threshold, applied per hierarchy level (descent) and across
            the candidate feature pairs (reporting).
        random_state: seed for the permutations.
        link_by: metadata columns forming the design key when the layers name
            the same sample differently (see ``align_layers``).

    Returns:
        dict with the significant pair table, the significant cluster-pair
        summary, statistics, Plotly figures and report text.
    """
    if df2 is None:
        raise ValueError("halla needs a second (metabolome) table in df2")
    if correlation not in CORRELATIONS:
        raise ValueError(f"unknown correlation {correlation!r}; choose from {', '.join(CORRELATIONS)}")
    n_permutations = int(n_permutations)
    if n_permutations < MIN_PERMUTATIONS:
        raise ValueError(
            f"n_permutations={n_permutations} is too small to build a permutation null; "
            f"use at least {MIN_PERMUTATIONS} (default 100)")
    min_cluster_size = int(min_cluster_size)
    if min_cluster_size < 2:
        raise ValueError("min_cluster_size must be >= 2 (single features are tested at the leaves)")
    fdr = float(fdr)
    if not (0.0 < fdr < 1.0):
        raise ValueError(f"fdr must lie strictly between 0 and 1, got {fdr}")
    max_features = int(max_features)
    random_state = int(random_state)
    check_orientation(df, metadata_df, "microbiome")
    check_orientation(df2, metadata_df, "metabolome")

    al = align_layers(df, df2, metadata_df, link_by=link_by)
    X, Y = al["X"], al["Y"]
    n = int(al["n_samples"])

    # ── preprocessing: fill missing, CLR / log, top-variance cap ──
    n_imp_x = int(X.isna().sum().sum())
    Xa = fill_feature_mean(X)
    if (Xa < 0).any().any():
        raise ValueError("microbiome transform 'clr' needs non-negative counts or abundances")
    Xa = clr_transform(Xa)
    n_imp_x += int(Xa.isna().sum().sum())              # degenerate all-zero samples -> feature mean
    Xa = fill_feature_mean(Xa)
    Ya = fill_feature_mean(Y)
    n_imp_y = int(Y.isna().sum().sum())
    if (Ya < 0).any().any():
        raise ValueError(
            "halla log-transforms the metabolome, which requires non-negative intensities; "
            "the metabolome table holds negative values")
    Ya = np.log(Ya + 1.0)
    Xa, drop_x = _cap_features(Xa, max_features)
    Ya, drop_y = _cap_features(Ya, max_features)
    p, q = int(Xa.shape[1]), int(Ya.shape[1])
    if p < 1 or q < 1:
        raise ValueError("no features left after preprocessing; cannot run HAllA")

    Xv = Xa.to_numpy(dtype=float)
    Yv = Ya.to_numpy(dtype=float)

    # Spearman is computed as Pearson of the ranks, so the permutation null
    # (a row permutation of the rank matrix) needs no re-ranking
    A_ = _rank_columns(Xv) if correlation == "spearman" else Xv
    B_ = _rank_columns(Yv) if correlation == "spearman" else Yv
    R = corr_matrix(A_, B_, method="pearson")           # observed p x q correlations
    RA = np.abs(R)
    Rxx = np.abs(corr_matrix(A_, A_, method="pearson"))  # within-layer, for clustering + centrality
    Ryy = np.abs(corr_matrix(B_, B_, method="pearson"))

    # ── permutation null: full p x q matrix per permutation, float32 ──
    rng = np.random.default_rng(random_state)
    perms = [rng.permutation(n) for _ in range(n_permutations)]
    Ac = A_ - A_.mean(axis=0, keepdims=True)
    Bc = B_ - B_.mean(axis=0, keepdims=True)            # centring is invariant under row permutation
    an = np.sqrt((Ac ** 2).sum(axis=0))
    bn = np.sqrt((Bc ** 2).sum(axis=0))
    denom = np.outer(an, bn)
    nulls = np.empty((n_permutations, p, q), dtype=np.float32)
    for k, perm in enumerate(perms):
        with np.errstate(divide="ignore", invalid="ignore"):
            Rk = (Ac.T @ Bc[perm]) / denom
        Rk[~np.isfinite(Rk)] = 0.0
        np.abs(Rk, out=Rk)
        nulls[k] = Rk.astype(np.float32)

    # ── dendrograms ──
    tx = _cluster_tree(Rxx)
    ty = _cluster_tree(Ryy)
    x_names = [str(c) for c in Xa.columns]
    y_names = [str(c) for c in Ya.columns]

    def _pair_label(nx: int, ny: int) -> str:
        sx, sy = len(tx["members"][nx]), len(ty["members"][ny])
        return (f"X:{_node_label(nx, tx, x_names)}({sx}) "
                f"x Y:{_node_label(ny, ty, y_names)}({sy})")

    # ── top-down traversal: test level, BH per level, descend when significant ──
    frontier = [(nx, ny, _pair_label(nx, ny))
                for nx in _testable_descendants(tx["root"], tx, min_cluster_size)
                for ny in _testable_descendants(ty["root"], ty, min_cluster_size)]
    level, tests_done = 0, 0
    cluster_rows: List[Dict[str, Any]] = []
    leaf_candidates: List[Dict[str, Any]] = []
    root_null: Optional[Dict[str, Any]] = None
    while frontier and level < MAX_LEVELS:
        evaluated = []
        for nx, ny, path in frontier:
            rx = _representatives(nx, tx, Rxx, MAX_REPRESENTATIVES)
            ry = _representatives(ny, ty, Ryy, MAX_REPRESENTATIVES)
            obs = float(RA[np.ix_(rx, ry)].max())
            nullmax = nulls[:, rx][:, :, ry].max(axis=(1, 2)).astype(float)
            pv = permutation_pvalue(obs, nullmax)
            evaluated.append((nx, ny, path, obs, pv, nullmax))
        qs = bh_fdr(np.array([e[4] for e in evaluated], dtype=float))
        if level == 0:
            root_null = {"obs": evaluated[0][3], "nulls": evaluated[0][5].tolist()}
        next_frontier: List[Tuple[int, int, str]] = []
        for (nx, ny, path, obs, pv, _nm), qq in zip(evaluated, qs):
            tests_done += 1
            if not (float(qq) < fdr):
                continue
            sx, sy = len(tx["members"][nx]), len(ty["members"][ny])
            if sx == 1 and sy == 1:
                leaf_candidates.append(
                    {"x": tx["members"][nx][0], "y": ty["members"][ny][0],
                     "p": float(pv), "path": path, "level": level})
                continue
            mx = tx["members"][nx]
            my = ty["members"][ny]
            cluster_rows.append({
                "level": level, "size_x": sx, "size_y": sy,
                "cluster_x": ", ".join(x_names[i] for i in mx[:5]) + (f" (+{sx - 5} more)" if sx > 5 else ""),
                "cluster_y": ", ".join(y_names[j] for j in my[:5]) + (f" (+{sy - 5} more)" if sy > 5 else ""),
                "max_corr": float(obs), "pvalue": float(pv), "q": float(qq), "path": path,
            })
            for cx in _children_testable(nx, tx, min_cluster_size):
                for cy in _children_testable(ny, ty, min_cluster_size):
                    next_frontier.append((cx, cy, f"{path} > {_pair_label(cx, cy)}"))
        level += 1
        frontier = next_frontier

    # ── bottom level: BH across all candidate feature pairs ──
    if leaf_candidates:
        qvals = bh_fdr(np.array([c["p"] for c in leaf_candidates], dtype=float))
        for c, qq in zip(leaf_candidates, qvals):
            c["padj"] = float(qq)
        reported = [c for c in leaf_candidates if c["padj"] < fdr]
        reported.sort(key=lambda c: (c["padj"], -float(RA[c["x"], c["y"]])))
    else:
        reported = []
    pairs = pd.DataFrame(
        [{"microbe": x_names[c["x"]], "metabolite": y_names[c["y"]],
          "corr": float(R[c["x"], c["y"]]), "pvalue": float(c["p"]),
          "padj": float(c["padj"]), "cluster_pair": c["path"]} for c in reported],
        columns=["microbe", "metabolite", "corr", "pvalue", "padj", "cluster_pair"])
    clusters = pd.DataFrame(cluster_rows,
                            columns=["level", "cluster_x", "cluster_y", "size_x", "size_y",
                                     "max_corr", "pvalue", "q", "path"]).sort_values(
        ["level", "q"], kind="stable").reset_index(drop=True)

    n_all_pairs = p * q
    stats: Dict[str, Any] = {
        "method": "halla",
        "n_samples": n,
        "n_microbes": p,
        "n_metabolites": q,
        "n_all_pairs": int(n_all_pairs),
        "n_permutations": n_permutations,
        "pvalue_floor": float(1.0 / (n_permutations + 1)),
        "min_cluster_size": min_cluster_size,
        "correlation": correlation,
        "max_representatives": MAX_REPRESENTATIVES,
        "n_tests_performed": int(tests_done),
        "fraction_of_all_pairs_tested": float(tests_done / n_all_pairs) if n_all_pairs else 1.0,
        "n_leaf_pairs_reached": int(len(leaf_candidates)),
        "n_significant_pairs": int(len(reported)),
        "n_significant_clusters": int(len(cluster_rows)),
        "n_imputed_microbiome": int(n_imp_x),
        "n_imputed_metabolome": int(n_imp_y),
        "n_features_dropped_microbiome": int(drop_x),
        "n_features_dropped_metabolome": int(drop_y),
    }

    # ── plots ──
    heatmap = _significant_heatmap(R, tx, ty, x_names, y_names, reported, fdr)
    plots: Dict[str, Any] = {"heatmap_significant": heatmap}
    if root_null is not None:
        plots["root_null_calibration"] = _root_null_plot(root_null)

    precision_txt = ""
    if leaf_candidates:
        precision_txt = (f" {len(reported)} of the {len(leaf_candidates)} candidate pair(s) "
                         f"reached through significant chains survive the final BH.")
    txt = [
        (f"HAllA: hierarchical all-against-all association testing. The features of each layer were "
         f"clustered (average linkage on 1 - |{correlation} correlation|) and cluster pairs were tested "
         f"top-down with an omnibus max-|correlation| statistic, descending into the children of a pair "
         f"only when it was significant (BH q < {fdr} at that level). {p} microbes x {q} metabolites "
         f"would give {n_all_pairs} all-pairs tests; {tests_done} were performed "
         f"({stats['fraction_of_all_pairs_tested']:.1%} of all pairs)."),
        (f"Permutations: {n_permutations} shuffles of the metabolome sample order form the null of every "
         f"omnibus test (the same permutations are reused, so p-values cannot be smaller than "
         f"1/{n_permutations + 1} = {stats['pvalue_floor']:.4f}; increase n_permutations for finer "
         f"resolution). Clusters larger than {MAX_REPRESENTATIVES} members are represented by their "
         f"{MAX_REPRESENTATIVES} most central features when the omnibus statistic is computed."),
        (f"Multiple testing: BH-FDR per hierarchy level controls the descent; the reported feature pairs "
         f"are the individual pairs reached through significant chains whose own permutation p-value "
         f"survives BH across all {len(leaf_candidates)} candidate pair(s) at q < {fdr}.{precision_txt} "
         f"A significant CLUSTER pair (see the cluster summary) does not imply every member pair is "
         f"associated -- only the pairs that survive to the bottom are listed."),
        (f"Preprocessing: microbiome centred log-ratio (CLR) transformed, metabolome log-transformed; "
         f"{n_imp_x} microbiome and {n_imp_y} metabolite value(s) imputed by feature mean"
         + (f"; {drop_x} microbe(s) and {drop_y} metabolite(s) below the highest-variance {max_features} were dropped."
            if drop_x or drop_y else ".")
         + " Microbiome data are relative abundances: a correlation can reflect other taxa changing, and "
           "no absolute quantification is implied. An association is not mechanism."),
        (f"Engine: {ENGINE} -- {FIDELITY_NOTE} Omnibus statistic: max |{correlation} correlation| over "
         f"representative feature pairs, null by sample permutation; reference: {REFERENCE}"),
    ]

    out: Dict[str, Any] = {
        "method": MODULE,
        "module": MODULE,
        "engine": ENGINE,
        "provenance": engine_record(ENGINE, FIDELITY_REIMPLEMENTATION, REFERENCE, FIDELITY_NOTE),
        "parameters": {
            "n_permutations": n_permutations, "min_cluster_size": min_cluster_size,
            "correlation": correlation, "max_features": int(max_features), "fdr": float(fdr),
            "random_state": int(random_state), "max_representatives": MAX_REPRESENTATIVES,
            "link_by": list(al.get("link_by") or []),
        },
        "n_samples": n,
        "statistics": sanitize_json(stats),
        "pairs": pairs,
        "clusters": clusters,
        "correlations": pd.DataFrame(R, index=x_names, columns=y_names),
        "significant_features": top_table(pairs.head(10)),
        "report_table": {"title": f"HAllA significant microbe-metabolite pairs (BH q < {fdr})",
                         "rows": top_table(pairs.head(25))},
        "n_significant": int(len(reported)),
        "plot_data": heatmap,
        "plots": plots,
        "report_text": txt,
        "alignment": {k: v for k, v in al.items() if k.startswith("n_") or k == "link_by"},
    }
    # keep the DataFrames (the executor serialises them separately); everything
    # else passes through sanitize_json so the dict is JSON-safe
    return {k: (v if isinstance(v, pd.DataFrame) else sanitize_json(v)) for k, v in out.items()}


# ──────────────────────────────────────────────────────────────────────────────
# figures
# ──────────────────────────────────────────────────────────────────────────────

def _significant_heatmap(R: np.ndarray, tx: Dict[str, Any], ty: Dict[str, Any],
                         x_names: Sequence[str], y_names: Sequence[str],
                         reported: List[Dict[str, Any]], fdr: float) -> Dict[str, Any]:
    """Correlation heatmap restricted to the significant pairs' features,
    ordered along the dendrograms (cluster members end up adjacent)."""
    note = ""
    if reported:
        sel_x = {c["x"] for c in reported}
        sel_y = {c["y"] for c in reported}
    else:
        note = f"no pairs significant at q < {fdr} -- showing the strongest features"
        sel_x, sel_y = set(range(min(len(x_names), 15))), set(range(min(len(y_names), 15)))
    ox = [i for i in tx["leaf_order"] if i in sel_x]
    oy = [j for j in ty["leaf_order"] if j in sel_y]
    z = R[np.ix_(ox, oy)]
    fig = go.Figure(go.Heatmap(
        z=z, x=[str(y_names[j]) for j in oy], y=[str(x_names[i]) for i in ox],
        colorscale="RdBu", zmid=0, colorbar=dict(title="correlation")))
    fig.update_layout(
        title="HAllA: correlations of the significant pairs' features (dendrogram order)"
              + (f" ({note})" if note else ""),
        xaxis_title="metabolite", yaxis_title="microbe",
        template="plotly_white", width=900, height=max(420, 22 * len(ox)),
        xaxis=dict(tickfont=dict(size=9)), yaxis=dict(tickfont=dict(size=9)))
    return fig.to_dict()


def _root_null_plot(root_null: Dict[str, Any]) -> Dict[str, Any]:
    """Observed root-cluster omnibus statistic against its permutation null."""
    nulls = np.asarray(root_null["nulls"], dtype=float)
    obs = float(root_null["obs"])
    fig = go.Figure()
    fig.add_trace(go.Histogram(x=nulls, nbinsx=25, marker=dict(color="#2E86AB", opacity=0.8),
                               name="null max |corr|"))
    fig.add_vline(x=obs, line=dict(color="#C0392B", width=2, dash="dash"),
                  annotation_text=f"observed {obs:.3f}", annotation_position="top")
    fig.update_layout(title="Root cluster pair: omnibus statistic vs permutation null",
                      xaxis_title="max |correlation| between representative features",
                      yaxis_title="permutations", template="plotly_white",
                      width=700, height=460, showlegend=False)
    return fig.to_dict()
