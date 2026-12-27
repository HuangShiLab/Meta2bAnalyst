"""
Meta2bAnalyst - per-omics quality control (eight-step multi-omics protocol, step 2)
===================================================================================

Step 2 of Meta2bAnalyst's eight-step multi-omics protocol, which follows a
Chinese reading guide to Muller, Bamberger & Borenstein (Nat. Microbiol. 2026,
11:1153-1167): quality-control each omics layer before integration --
microbiome: sequencing depth and low-prevalence features; metabolome: missing
values, instrument drift and batch differences; both: batch effects.  (The
review organises its methods by research question and defines no step-wise
protocol; it is cited here only for the question this step serves.)

Every layer gets the same check table (rows = checks, columns = layer, value,
status in {pass, warn, info, not_tested}, detail):

* sample/feature counts and library sizes (per-sample totals);
* zero fraction and low-prevalence features (present in fewer than
  ``prevalence_threshold``% of samples);
* dominance (the largest share a single feature takes of any one sample);
* missing values (``nan_fraction``, features missing in more than
  ``missing_threshold``% of samples);
* heteroscedasticity (Spearman correlation of feature mean and feature SD;
  a strong mean-variance trend);
* batch effect (PERMANOVA -- ``skbio.stats.distance.permanova``, a published
  implementation -- on Bray-Curtis distances of TSS-normalised microbiome
  profiles, or Euclidean distances of z-scored, mean-imputed metabolome
  profiles; R^2 recovered exactly from the pseudo-F statistic);
* sample-type check across layers (shared samples must describe the same
  specimen type).

Cross-layer: the number of exactly shared samples and a batch-confound flag
(both layers show batch R^2 >= 0.10).

All thresholds are platform heuristics, not validated cutoffs; every check
says plainly when it cannot be tested instead of guessing.

References
----------
- Muller, Bamberger & Borenstein. Nat. Microbiol. 11:1153-1167 (2026), the review
  whose per-layer quality-control question this check serves (it defines no
  step-wise protocol). doi:10.1038/s41564-026-02328-0
- Anderson M J. A new method for non-parametric multivariate analysis of
  variance. Austral Ecology 26:32-46 (2001) (PERMANOVA). doi:10.1111/j.1442-9993.2001.01070.pp.x
"""
from __future__ import annotations

import inspect
import logging
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from scipy.spatial.distance import pdist, squareform
from scipy.stats import spearmanr

from app.services.deterministic import one_openmp_thread
from app.services.multiomics_common import (
    FIDELITY_STYLE, check_orientation, engine_record, fill_feature_mean,
    prepare_metabolome, sanitize_json, to_samples_x_features, top_table,
)

logger = logging.getLogger(__name__)

ENGINE = "omics-qc"
MODULE = "omics_qc"
REFERENCE = ("Muller, Bamberger & Borenstein, Nat. Microbiol. 11:1153-1167 (2026), the review whose "
             "per-layer quality-control question this check serves (its analysis order is not a "
             "protocol); doi:10.1038/s41564-026-02328-0. Batch testing: Anderson, 2001, Austral "
             "Ecology 26:32-46 (PERMANOVA); doi:10.1111/j.1442-9993.2001.01070.pp.x")
FIDELITY_NOTE = ("platform QC check: heuristic thresholds (prevalence, missingness, dominance, "
                 "mean-variance trend) that are not validated cutoffs; batch R^2/p via "
                 "skbio.stats.distance.permanova, a published implementation")

_SCALAR_CHECKS = [
    "n_samples", "n_features", "library_size_min", "library_size_median", "library_size_max",
    "constant_total",
    "zero_fraction", "n_low_prevalence_features", "dominance", "nan_fraction",
    "n_features_high_missing", "heteroscedasticity", "batch_R2", "batch_p",
]

# status -> colour band on the status heatmap (zmin=-1, zmax=2)
_STATUS_CODE = {"not_tested": -1, "pass": 0, "info": 1, "warn": 2}
_STATUS_COLORSCALE = [
    [0.0, "#bdbdbd"], [1 / 6, "#bdbdbd"], [1 / 6, "#43a047"], [0.5, "#43a047"],
    [0.5, "#1e88e5"], [5 / 6, "#1e88e5"], [5 / 6, "#ef6c00"], [1.0, "#ef6c00"],
]


# ──────────────────────────────────────────────────────────────────────────────
# small local helpers
# ──────────────────────────────────────────────────────────────────────────────

def _row(check: str, layer: str, value: Any, status: str, detail: str) -> Dict[str, Any]:
    return {"check": check, "layer": layer, "value": value, "status": status, "detail": detail}


def _num(v: Any, nd: int = 4) -> Optional[float]:
    """Rounded, JSON-safe float (None when missing/non-finite)."""
    if v is None:
        return None
    v = float(v)
    return round(v, nd) if np.isfinite(v) else None


def _prep_meta(metadata_df: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
    if metadata_df is None or len(metadata_df) == 0:
        return None
    meta = metadata_df.copy()
    meta.index = [str(s) for s in meta.index]
    dup = meta.index.duplicated(keep="first")
    if dup.any():
        meta = meta.loc[~dup]
    return meta


def _load_layer(df: pd.DataFrame, name: str) -> Tuple[pd.DataFrame, int]:
    """Session table (features x samples) -> samples x features; duplicate
    sample IDs are dropped (kept first) and counted (disclosed in the result)."""
    X = to_samples_x_features(df, name)
    dup = pd.Index(X.index).duplicated(keep="first")
    n_dup = int(dup.sum())
    if n_dup:
        logger.info("%s: dropped %d duplicate sample ID(s)", name, n_dup)
        X = X.loc[~dup]
    return X, n_dup


def _find_col(meta: Optional[pd.DataFrame], name: Optional[str]) -> Optional[Any]:
    if meta is None or name is None:
        return None
    lookup = {str(c).strip().lower(): c for c in meta.columns}
    return lookup.get(str(name).strip().lower())


# ──────────────────────────────────────────────────────────────────────────────
# per-layer checks
# ──────────────────────────────────────────────────────────────────────────────

def _base_checks(X: pd.DataFrame, layer: str, prevalence_threshold: float,
                 missing_threshold: float, dominance_threshold: float) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    n, p = X.shape
    V = X.to_numpy(dtype=float)

    rows.append(_row("n_samples", layer, int(n), "info", f"{n} sample(s)"))
    rows.append(_row("n_features", layer, int(p), "info", f"{p} feature(s)"))

    lib = X.sum(axis=1).to_numpy(dtype=float)          # observed total per sample
    n_zero_lib = int((lib <= 0).sum())
    rows.append(_row("library_size_min", layer, _num(lib.min(), 2),
                     "warn" if n_zero_lib else "pass",
                     f"smallest sample total"
                     + (f" - {n_zero_lib} sample(s) with zero total (likely failed libraries)" if n_zero_lib else "")))
    rows.append(_row("library_size_median", layer, _num(float(np.median(lib)), 2), "info", "median sample total"))
    rows.append(_row("library_size_max", layer, _num(lib.max(), 2), "info", "largest sample total"))
    # 0.1 % relative spread: closed tables differ only by rounding of their
    # values, while count tables vary by far more than that between samples
    if n > 1 and lib.max() > 0 and bool(np.isclose(lib.max(), lib.min(), rtol=1e-3, atol=1e-6)):
        rows.append(_row("constant_total", layer, _num(lib.max(), 2), "info",
                         "every sample has the same total: the table is already closed (relative "
                         "abundance) or lists several taxonomic ranks that each sum to the same value; "
                         "'library size' is then not a sequencing depth"))

    n_zeros = int((V == 0).sum())
    rows.append(_row("zero_fraction", layer, _num(n_zeros / V.size if V.size else 0.0), "info",
                     f"{n_zeros} zero entries of {int(V.size)}"))

    cut = n * prevalence_threshold / 100.0
    present = (V > 0).sum(axis=0)                       # NaN is never > 0
    n_low = int((present < cut).sum())
    rows.append(_row("n_low_prevalence_features", layer, int(n_low), "warn" if n_low else "pass",
                     f"{n_low} feature(s) present in fewer than {prevalence_threshold}% of samples "
                     f"(cut {cut:.1f}) - consider prevalence filtering"))

    pos = lib > 0
    if pos.any():
        shares = V[pos] / lib[pos][:, None]
        i, j = np.unravel_index(int(np.nanargmax(shares)), shares.shape)
        dom = float(shares[i, j])
        samples_pos = [str(s) for s, ok in zip(X.index, pos) if ok]
        rows.append(_row("dominance", layer, _num(dom),
                         "warn" if dom > dominance_threshold else "pass",
                         f"feature {X.columns[j]} holds {dom * 100:.1f}% of sample {samples_pos[i]}'s total"))
    else:
        rows.append(_row("dominance", layer, None, "not_tested", "all samples have zero total"))

    n_nan = int(np.isnan(V).sum())
    nan_fraction = n_nan / V.size if V.size else 0.0
    miss_cut = missing_threshold / 100.0
    status = "pass" if nan_fraction == 0 else ("warn" if nan_fraction > miss_cut else "info")
    rows.append(_row("nan_fraction", layer, _num(nan_fraction), status,
                     f"{n_nan} missing cells (warn above {missing_threshold}%) - impute before "
                     f"distance-based and model-based modules"))

    miss_feat = np.isnan(V).mean(axis=0)
    high = [str(X.columns[j]) for j in np.where(miss_feat > miss_cut)[0]]
    rows.append(_row("n_features_high_missing", layer, int(len(high)), "warn" if high else "pass",
                     (f"{len(high)} feature(s) missing in more than {missing_threshold}% of samples: "
                      + ", ".join(high[:5]) + ("..." if len(high) > 5 else ""))
                     if high else f"no feature missing in more than {missing_threshold}% of samples"))

    means = X.mean(axis=0).to_numpy(dtype=float)
    sds = X.std(axis=0, ddof=0).to_numpy(dtype=float)
    ok = np.isfinite(means) & np.isfinite(sds)
    rho = float("nan")
    if ok.sum() >= 3 and n >= 3:
        rho = float(spearmanr(means[ok], sds[ok]).statistic)
    if np.isfinite(rho):
        rows.append(_row("heteroscedasticity", layer, _num(rho), "warn" if rho > 0.7 else "pass",
                         f"Spearman(feature mean, feature SD) = {rho:.3f}; above 0.7 the mean-variance "
                         f"trend is strong - a log/CLR transform or variance-stabilising weights help"))
    else:
        rows.append(_row("heteroscedasticity", layer, None, "not_tested",
                         "needs at least 3 features with observed values"))
    return rows


def _batch_permanova(X: pd.DataFrame, layer: str, meta: Optional[pd.DataFrame],
                     batch_column: Optional[str], n_permutations: int,
                     random_state: int) -> Tuple[Optional[float], Optional[float], str, bool]:
    """PERMANOVA of the layer's distances over the batch column.

    Microbiome: Bray-Curtis on TSS-normalised profiles; metabolome: Euclidean
    on z-scored, feature-mean-imputed profiles.  Returns (R2, p, detail, tested);
    R^2 is recovered exactly from the pseudo-F statistic.
    """
    not_tested = lambda why: (None, None, f"not tested: {why}", False)  # noqa: E731
    if meta is None:
        return not_tested("no metadata supplied")
    col = _find_col(meta, batch_column)
    if col is None:
        return not_tested(f"batch column {batch_column!r} not found in the metadata")
    sub = meta.reindex([str(s) for s in X.index])
    keep = sub[col].notna()
    if not keep.any():
        return not_tested("no sample carries batch metadata")
    groups = sub.loc[keep, col].astype(str)
    vc = groups.value_counts()
    if groups.nunique() < 2 or int(vc.min()) < 2:
        return not_tested(f"PERMANOVA needs at least 2 batches with 2 samples each (got {vc.to_dict()})")

    Xk = X.loc[list(groups.index)]
    if layer == "microbiome":
        tot = Xk.sum(axis=1)
        good = tot > 0
        if int(good.sum()) < 4:
            return not_tested("fewer than 4 samples with non-zero totals")
        Xk = Xk.loc[good]                       # boolean mask: drop zero-total samples
        groups = groups.loc[list(Xk.index)]
        P = Xk.div(Xk.sum(axis=1), axis=0)              # TSS
        dm = pdist(P.to_numpy(dtype=float), metric="braycurtis")
        dist = "Bray-Curtis on TSS-normalised profiles"
    else:
        Z = prepare_metabolome(fill_feature_mean(Xk), transform="zscore")
        dm = pdist(Z.to_numpy(dtype=float), metric="euclidean")
        dist = "Euclidean on z-scored, feature-mean-imputed profiles"
    if not np.isfinite(np.asarray(dm, dtype=float)).all():
        return not_tested("non-finite distances")

    from skbio.stats.distance import DistanceMatrix
    from skbio.stats.distance import permanova as skbio_permanova

    D = DistanceMatrix(squareform(np.asarray(dm, dtype=float)), ids=[str(s) for s in Xk.index])
    kwargs: Dict[str, Any] = {"permutations": int(n_permutations)}
    if "seed" in inspect.signature(skbio_permanova).parameters:
        kwargs["seed"] = int(random_state)
    else:                                                # older skbio: seed the global RNG
        np.random.seed(int(random_state))
    try:
        with one_openmp_thread():                           # same bits on every run
            res = skbio_permanova(D, groups, **kwargs)
    except Exception as e:                               # degenerate input skbio rejects outright
        return not_tested(f"skbio PERMANOVA failed: {e}")
    pseudo_f = float(res.get("test statistic", res.get("pseudo-F", float("nan"))))
    pv = float(res.get("p-value", float("nan")))
    if not np.isfinite(pseudo_f):
        # skbio returns pseudo-F=nan (with a misleading p) when all distances are
        # zero, e.g. identical/duplicate samples - never report that p
        return not_tested(f"degenerate distances: pseudo-F is not finite (e.g. identical or "
                          f"duplicate samples give all-zero distances) - PERMANOVA is undefined")
    if not np.isfinite(pv):
        return not_tested("PERMANOVA p-value is not finite (degenerate grouping or distances)")
    k, nn = int(groups.nunique()), int(len(groups))
    dfb, dfw = k - 1, nn - k
    denom = pseudo_f * dfb + dfw
    r2 = float(pseudo_f * dfb / denom) if denom > 0 else float("nan")
    if r2 < 0:                                           # float noise around a degenerate F ~ 0
        r2 = 0.0
    if not np.isfinite(r2) or r2 > 1 + 1e-9:
        return not_tested(f"degenerate PERMANOVA (pseudo-F={pseudo_f:.4g} gives R^2={r2:.4g}) "
                          "- e.g. duplicate or identical samples")
    detail = (f"PERMANOVA pseudo-F={pseudo_f:.2f}, R^2={r2:.3f}, p={pv:.3f} ({dist}; {k} batches, "
              f"n={nn}, {n_permutations} permutations, seed {int(random_state)})")
    return r2, pv, detail, True


def _sample_type_check(X1: pd.DataFrame, X2: pd.DataFrame, meta: Optional[pd.DataFrame],
                       sample_type_column: Optional[str], layer1: str, layer2: str) -> Tuple[Optional[int], str, str]:
    """Are the layers' sample types identical for shared samples?  With one
    metadata table, shared IDs share one metadata row, so the check verifies
    coverage and whether the layers cover the same specimen types."""
    if meta is None or sample_type_column is None:
        return None, "not_tested", "not tested: no sample_type column supplied"
    col = _find_col(meta, sample_type_column)
    if col is None:
        return None, "not_tested", f"not tested: sample_type column {sample_type_column!r} not in metadata"

    def _types(samples: pd.Index) -> set:
        idx = set(meta.index)
        return {str(meta.at[s, col]) for s in samples
                if s in idx and pd.notna(meta.at[s, col])}

    s2_idx = set(X2.index)
    shared = [s for s in X1.index if s in s2_idx]
    typed = [s for s in shared if s in set(meta.index) and pd.notna(meta.at[s, col])]
    if not typed:
        return None, "not_tested", "not tested: no shared sample carries sample_type metadata"
    unverifiable = len(shared) - len(typed)
    t1, t2 = _types(X1.index), _types(X2.index)
    detail = (f"{len(typed)} shared sample(s) verified - they share one metadata row, so the recorded "
              f"sample_type is identical; types covered: {sorted(t1)}")
    status = "pass"
    if unverifiable:
        status = "info"
        detail += f"; {unverifiable} shared sample(s) could not be verified (no metadata)"
    if t1 != t2:
        status = "warn"
        detail += (f"; the layers cover different sample types ({layer1} {sorted(t1)} vs {layer2} "
                   f"{sorted(t2)}) - different tissues/times are separate specimens per the eight-step "
                   f"protocol (step 1)")
    return 0, status, detail


# ──────────────────────────────────────────────────────────────────────────────
# plots
# ──────────────────────────────────────────────────────────────────────────────

def _status_heatmap(table: pd.DataFrame) -> Dict[str, Any]:
    layers = list(dict.fromkeys(table["layer"]))
    checks = list(dict.fromkeys(table["check"]))
    z, text = [], []
    for c in checks:
        zr, tr = [], []
        for lyr in layers:
            sel = table[(table["check"] == c) & (table["layer"] == lyr)]
            st = str(sel.iloc[0]["status"]) if len(sel) else "not_tested"
            zr.append(_STATUS_CODE[st])
            tr.append(st)
        z.append(zr)
        text.append(tr)
    fig = go.Figure(go.Heatmap(
        z=z, x=layers, y=checks, zmin=-1, zmax=2, colorscale=_STATUS_COLORSCALE,
        text=text, texttemplate="%{text}", textfont=dict(size=10), xgap=3, ygap=3,
        colorbar=dict(title="status", tickvals=[-1, 0, 1, 2],
                      ticktext=["not tested", "pass", "info", "warn"])))
    fig.update_layout(title="QC status by check and layer", template="plotly_white",
                      width=640, height=max(360, 26 * len(checks) + 120))
    return fig.to_dict()


def _library_bar(X1: pd.DataFrame, X2: Optional[pd.DataFrame],
                 layer1: str = "microbiome", layer2: str = "metabolome") -> Dict[str, Any]:
    fig = go.Figure()
    for colour, (layer, Xl) in zip(("#2E86AB", "#A23B72"), ((layer1, X1), (layer2, X2))):
        if Xl is None:
            continue
        lib = Xl.sum(axis=1)
        fig.add_trace(go.Bar(x=[str(s) for s in Xl.index], y=[float(v) for v in lib.values], name=layer,
                             marker_color=colour))
    fig.update_layout(title="Library size (sample total) per layer", template="plotly_white",
                      barmode="group", xaxis_title="sample", yaxis_title="total",
                      width=900, height=420)
    return fig.to_dict()


# ──────────────────────────────────────────────────────────────────────────────
# main entry point
# ──────────────────────────────────────────────────────────────────────────────

def run_omics_qc(
    df: pd.DataFrame,
    df2: Optional[pd.DataFrame] = None,
    metadata_df: Optional[pd.DataFrame] = None,
    batch_column: Optional[str] = None,
    sample_type_column: Optional[str] = None,
    prevalence_threshold: float = 10,
    missing_threshold: float = 50,
    dominance_threshold: float = 0.5,
    n_permutations: int = 199,
    random_state: int = 42,
    layer1: str = "microbiome",
    layer2: str = "metabolome",
) -> Dict[str, Any]:
    """Per-omics quality control (eight-step protocol, step 2): depth, prevalence,
    missingness, dominance, mean-variance trend and batch effects per layer,
    plus cross-layer batch confounding.

    Args:
        df: microbiome table, features x samples (as sessions store it).
        df2: optional metabolome table, features x samples.
        metadata_df: samples x variables, sample IDs as index (needed for the
            batch and sample-type checks).
        batch_column: metadata column naming the batch; without it (or with
            fewer than 2 samples per batch) the batch check is ``not_tested``.
        sample_type_column: metadata column naming the specimen type; compared
            across the layers' shared samples.
        prevalence_threshold: a feature present in fewer than this % of
            samples is counted as low prevalence.
        missing_threshold: a feature missing in more than this % of samples
            counts as high missing.
        dominance_threshold: warn when one feature holds more than this share
            of any sample's total.
        n_permutations: PERMANOVA permutations (seeded by ``random_state``).
        layer1, layer2: what the two tables are.  A session without a
            microbiome hands its metabolome as ``df``; calling that
            "microbiome" mislabelled every statistic and sentence of the
            report and selected the microbiome distance for the batch test.

    Returns:
        dict with the check table (``qc_table``), per-layer statistics, the
        cross-layer batch-confound flag and two Plotly figures.
    """
    # a transposed table (samples x features) would silently turn every QC check
    # into statistics about the wrong axis
    check_orientation(df, metadata_df, layer1)
    if df2 is not None:
        check_orientation(df2, metadata_df, layer2)

    X1, n_dup1 = _load_layer(df, layer1)
    X2, n_dup2 = _load_layer(df2, layer2) if df2 is not None else (None, 0)
    meta = _prep_meta(metadata_df)

    rows: List[Dict[str, Any]] = []
    batch: Dict[str, Tuple[Optional[float], Optional[float]]] = {}
    for layer, Xl in ((layer1, X1), (layer2, X2)):
        if Xl is None:
            continue
        rows += _base_checks(Xl, layer, prevalence_threshold, missing_threshold, dominance_threshold)
        r2, pv, detail, tested = _batch_permanova(Xl, layer, meta, batch_column, n_permutations, random_state)
        batch[layer] = (r2, pv)
        status = ("warn" if pv is not None and pv < 0.05 else "pass") if tested else "not_tested"
        rows.append(_row("batch_R2", layer, _num(r2), status, detail))
        rows.append(_row("batch_p", layer, _num(pv), status, detail))

    st_value, st_status, st_detail = (None, "not_tested", "not tested: single layer, nothing to compare") \
        if X2 is None else _sample_type_check(X1, X2, meta, sample_type_column, layer1, layer2)
    layers_present = [layer for layer, Xl in ((layer1, X1), (layer2, X2)) if Xl is not None]
    for layer in layers_present:
        rows.append(_row("sample_type_check", layer, st_value, st_status, st_detail))

    table = pd.DataFrame(rows, columns=["check", "layer", "value", "status", "detail"])

    # ── statistics (scalars only) ──
    stats: Dict[str, Any] = {}
    for layer, Xl in ((layer1, X1), (layer2, X2)):
        if Xl is None:
            continue
        by_check = {r["check"]: r for r in rows if r["layer"] == layer}
        for check in _SCALAR_CHECKS:
            key = "heteroscedasticity_rho" if check == "heteroscedasticity" else check
            r = by_check.get(check)
            stats[f"{layer}_{key}"] = r["value"] if r is not None else None

    shared = sorted(set(X1.index) & set(X2.index)) if X2 is not None else []
    confound = 0
    if X2 is not None:
        b1, b2 = batch.get(layer1, (None, None))[0], batch.get(layer2, (None, None))[0]
        if b1 is not None and b2 is not None and b1 >= 0.10 and b2 >= 0.10:
            confound = 1
    stats["n_shared_samples"] = int(len(shared))
    stats["cross_layer_batch_confound"] = int(confound)
    stats[f"{layer1}_n_duplicate_ids_dropped"] = int(n_dup1)
    if X2 is not None:
        stats[f"{layer2}_n_duplicate_ids_dropped"] = int(n_dup2)
    stats["n_warnings"] = int((table["status"] == "warn").sum())
    stats["n_checks"] = int(table["status"].isin(["pass", "warn", "info"]).sum())
    stats["n_not_tested"] = int((table["status"] == "not_tested").sum())

    # ── plots ──
    status_fig = _status_heatmap(table)
    lib_fig = _library_bar(X1, X2, layer1, layer2)

    # ── report text ──
    t1 = (f"Per-omics QC on {X1.shape[0]} {layer1} sample(s) x {X1.shape[1]} features"
          + (f" and {X2.shape[0]} {layer2} sample(s) x {X2.shape[1]} features" if X2 is not None else "")
          + f". Thresholds are heuristics, not validated cutoffs: prevalence < {prevalence_threshold}% of "
            f"samples, missing > {missing_threshold}%, dominance > {dominance_threshold}, mean-SD Spearman "
            f"> 0.7, batch R^2 >= 0.10.")
    if n_dup1 or n_dup2:
        t1 += (f" Dropped as duplicate sample IDs (first occurrence kept): "
               f"{n_dup1} {layer1}, {n_dup2} {layer2}.")
    warn_rows = table[table["status"] == "warn"]
    if len(warn_rows):
        items = [f"{r['layer']} {r['check']}" for _, r in warn_rows.head(8).iterrows()]
        more = f" (+{len(warn_rows) - 8} more)" if len(warn_rows) > 8 else ""
        t2 = f"Warnings ({len(warn_rows)}): " + "; ".join(items) + more + "."
    else:
        t2 = "No check raised a warning."

    # only the layers present AND tested are named: a single-layer session
    # must not be told "metabolome R^2=None" about a table it never had
    tested = [(layer, batch[layer][0], batch[layer][1]) for layer in layers_present
              if batch[layer][0] is not None]
    if len(tested) == 2:
        (l1, mb_r2, mb_p), (l2, mt_r2, mt_p) = tested
        t3 = (f"Batch PERMANOVA (skbio; Anderson 2001): {l1} R^2={mb_r2:.3f} (p={mb_p:.3f}), "
              f"{l2} R^2={mt_r2:.3f} (p={mt_p:.3f}). "
              + ("Batch explains at least 10% of the variance in BOTH layers: it confounds cross-omics "
                 "comparisons - include batch as a covariate in the association modules." if confound else
                 "Batch does not reach the confounding flag (R^2 >= 0.10 in both layers)."))
    elif tested:
        described = ", ".join(f"{l} R^2={r:.3f} (p={p:.3f})" for l, r, p in tested)
        t3 = (f"Batch PERMANOVA (skbio; Anderson 2001) ran on the tested layer(s) ({described}); "
              "with a single tested layer there is no cross-layer confounding flag.")
    else:
        t3 = ("Batch was not tested: supply metadata with a batch column holding at least 2 samples in each "
              "of at least 2 batches to quantify batch effects (and include batch as a covariate if known).")

    closed = [str(l) for l, c in zip(table["layer"], table["check"]) if c == "constant_total"]
    if closed:
        t2 += (f" The {' and '.join(closed)} table has the same total in every sample: the values are "
               "already relative abundances, and a total that is a multiple of 100 means several "
               "taxonomic ranks are listed side by side (use the species-level rows only).")

    tips: List[str] = []
    warn_pairs = {(r["layer"], r["check"]) for _, r in warn_rows.iterrows()}
    if any(c == "n_low_prevalence_features" for _, c in warn_pairs):
        tips.append("prevalence-filter rare features before integration")
    if any(c == "n_features_high_missing" for _, c in warn_pairs):
        tips.append("drop features missing in more than half the samples and impute the rest (feature median)")
    if any(c == "nan_fraction" for _, c in warn_pairs):
        tips.append("impute missing values before distance- and model-based modules")
    if any(c == "dominance" for _, c in warn_pairs):
        tips.append("inspect the dominated sample - one feature carrying most of the signal skews distances "
                    "and correlations")
    if any(c == "heteroscedasticity" for _, c in warn_pairs):
        tips.append("apply a variance-stabilising transform (log/CLR) so the mean-variance trend does not "
                    "drive the associations")
    if any(c == "library_size_min" for _, c in warn_pairs):
        tips.append("check the samples with zero total signal - they are likely failed libraries")
    texts = [t1, t2, t3]
    if tips:
        texts.append("Suggested actions: " + "; ".join(tips) + ".")
    texts.append(f"Engine: {ENGINE} (platform QC check; batch R^2/p via skbio.stats.distance.permanova, a "
                 f"published implementation - Anderson 2001; all thresholds are platform heuristics). "
                 f"Reference: {REFERENCE}")

    # ── result tables ──
    if len(warn_rows):
        significant = top_table(warn_rows, n=10, columns=["layer", "check", "value", "status", "detail"])
    else:
        significant = top_table(table.head(10), n=10, columns=["layer", "check", "value", "status", "detail"])

    lib_df = pd.DataFrame(
        [{"sample": str(s), "layer": layer, "total": float(v)}
         for layer, Xl in ((layer1, X1), (layer2, X2)) if Xl is not None
         for s, v in zip(Xl.index, Xl.sum(axis=1).values)])

    return sanitize_json({
        "method": MODULE,
        "module": MODULE,
        "engine": ENGINE,
        "provenance": engine_record(ENGINE, FIDELITY_STYLE, REFERENCE, FIDELITY_NOTE),
        "parameters": {
            "batch_column": batch_column, "sample_type_column": sample_type_column,
            "prevalence_threshold": prevalence_threshold, "missing_threshold": missing_threshold,
            "dominance_threshold": dominance_threshold, "n_permutations": int(n_permutations),
            "random_state": int(random_state),
        },
        "n_samples": int(X1.shape[0]),
        "statistics": stats,
        "qc_table": table,
        "library_sizes": lib_df,
        "shared_samples": shared,
        "report_table": {"title": "Per-omics QC checks", "rows": table},
        "significant_features": significant,
        "n_significant": int(len(warn_rows)),
        "plot_data": status_fig,
        "plots": {"status_heatmap": status_fig, "library_sizes": lib_fig},
        "report_text": texts,
    })
