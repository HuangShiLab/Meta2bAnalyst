"""
Meta2bAnalyst - MOFA+ multi-omics factor analysis

``run_mofa`` takes the platform's tables (features x samples) and finds latent
factors shared by the microbiome and metabolome layers.

Engine
------
With the Python package ``mofapy2`` installed (the reference implementation of
MOFA+, about 1 MB, NumPy only) the model is the real MOFA+ (Argelaguet et al.,
Genome Biology 2020): a Bayesian factor model with a spike-and-slab prior on the
weights and automatic relevance determination, trained by variational inference.
Variance explained is read from the fitted model, not recomputed.

Without mofapy2 the call falls back to a PCA of the concatenated, scaled
blocks, which is *not* MOFA; that result carries ``engine='python-approx::joint-PCA'``.
``run_mofa_plus`` is the older samples x features entry kept for the REST route.

Reference:
  Argelaguet R, Arnol D, Bredikhin D, et al. MOFA+: a statistical framework for
  comprehensive integration of multi-modal single-cell data. Genome Biol 21, 111 (2020).
"""
import importlib.util
import logging
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from scipy.stats import kruskal
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

logger = logging.getLogger(__name__)

ENGINE_MOFA = "mofapy2::MOFA+"
ENGINE_PYTHON = "python-approx::joint-PCA"

REFERENCE = ("Argelaguet R, Arnol D, Bredikhin D, et al. MOFA+: a statistical framework for "
             "comprehensive integration of multi-modal single-cell data. Genome Biology 21:111 "
             "(2020), doi:10.1186/s13059-020-02015-1; mofapy2")

APPROXIMATION_NOTE = (
    "PCA of the CLR/log-transformed, standardised and concatenated blocks. One "
    "covariance structure for all features: no per-view likelihoods, no spike-and-slab "
    "sparsity and no factor-wise relevance determination. It is not MOFA/MOFA+ and must "
    "not be reported as such."
)


def mofapy2_available() -> bool:
    """Whether the mofapy2 package can be imported (its real dependencies are small)."""
    try:
        return importlib.util.find_spec("mofapy2") is not None
    except Exception:  # pragma: no cover - broken installation
        return False


def mofapy2_version() -> Optional[str]:
    try:
        import mofapy2

        return str(getattr(mofapy2, "__version__", "unknown"))
    except Exception:  # pragma: no cover
        return None


# ─────────────────────────────── Python approximation (kept, disclosed)


def _clr_transform(df: pd.DataFrame, pseudo_count: float = 1e-6) -> pd.DataFrame:
    """CLR for a samples x features matrix (approximation path only)."""
    vals = df.to_numpy(dtype=float)
    vals = np.where(vals < 0, 0, vals) + pseudo_count
    log_vals = np.log(vals)
    return pd.DataFrame(log_vals - log_vals.mean(axis=1, keepdims=True), index=df.index, columns=df.columns)


def _log1p_transform(df: pd.DataFrame) -> pd.DataFrame:
    vals = np.where(df.to_numpy(dtype=float) < 0, 0, df.to_numpy(dtype=float))
    return pd.DataFrame(np.log1p(vals), index=df.index, columns=df.columns)


def _joint_pca(mb: pd.DataFrame, mt: pd.DataFrame, n_factors: int) -> Dict[str, Any]:
    """PCA of the concatenated scaled blocks; the disclosed stand-in for MOFA+."""
    mb_scaled = StandardScaler().fit_transform(_clr_transform(mb).values)
    mt_scaled = StandardScaler().fit_transform(_log1p_transform(mt).values)
    joint = np.hstack([mb_scaled, mt_scaled])
    n_factors = int(max(1, min(n_factors, joint.shape[0] - 1, joint.shape[1])))
    pca = PCA(n_components=n_factors, random_state=42)
    scores = pca.fit_transform(joint)
    return {
        "Z": scores,
        "W": {"microbiome": pca.components_[:, : mb.shape[1]].T,
              "metabolome": pca.components_[:, mb.shape[1]:].T},
        "r2": {"microbiome": [float(v) for v in pca.explained_variance_ratio_],
               "metabolome": [float(v) for v in pca.explained_variance_ratio_]},
        "total": {"microbiome": float(pca.explained_variance_ratio_.sum()),
                  "metabolome": float(pca.explained_variance_ratio_.sum())},
        "n_factors": int(n_factors),
    }


# ─────────────────────────────── mofapy2 (the real MOFA+)


def _mofapy2_fit(
    views: Dict[str, pd.DataFrame],
    n_factors: int,
    convergence: str = "medium",
    max_iterations: int = 1000,
    seed: int = 42,
    scale_views: bool = False,
) -> Dict[str, Any]:
    """Fit MOFA+ with mofapy2; ``views`` are samples x features frames sharing one index."""
    from mofapy2.run.entry_point import entry_point

    names = sorted(views)  # mofapy2 orders the views itself (alphabetically)
    n = next(iter(views.values())).shape[0]
    for view in views.values():
        # mofapy2 matches samples across views by name; unequal indexes would
        # silently double the samples (each seen in one view only)
        if not view.index.equals(next(iter(views.values())).index):
            raise ValueError("mofapy2 needs the same sample index in every view")
    n_factors = int(max(1, min(n_factors, n - 1)))
    frames = []
    for name in names:
        v = views[name]
        frames.append(pd.DataFrame({
            "sample": np.repeat(np.asarray(v.index, dtype=object), v.shape[1]),
            "feature": np.tile(np.asarray(v.columns, dtype=object), v.shape[0]),
            "view": name,
            "value": v.to_numpy(dtype=float).ravel(),
        }))
    data = pd.concat(frames, ignore_index=True)
    data["value"] = data["value"].astype(float)

    ent = entry_point()
    ent.set_data_options(scale_groups=False, scale_views=bool(scale_views))
    ent.set_data_df(data, likelihoods=["gaussian"] * len(names))
    # MOFA+ = spike-and-slab on the weights plus ARD on the weights (the package defaults)
    ent.set_model_options(factors=n_factors, spikeslab_factors=False, spikeslab_weights=True,
                          ard_factors=False, ard_weights=True)
    ent.set_train_options(iter=int(max_iterations), convergence_mode=str(convergence),
                          startELBO=1, freqELBO=5, dropR2=None, gpu_mode=False,
                          verbose=False, quiet=True, seed=int(seed))
    ent.build()
    ent.run()

    r2_views = np.asarray(ent.model.calculate_variance_explained()[0], dtype=float)  # views x factors
    total_views = np.asarray(ent.model.calculate_variance_explained(total=True)[0], dtype=float).ravel()
    Z = np.asarray(ent.model.nodes["Z"].getExpectation(), dtype=float)              # samples x factors
    W_list = ent.model.nodes["W"].getExpectation()                                    # one array per view
    fitted_names = [str(getattr(node, "view_name", names[m]))
                    for m, node in enumerate(ent.model.nodes["Y"].getNodes())]

    # order the factors by the variance they explain, largest first
    order = np.argsort(-r2_views.sum(axis=0), kind="stable")
    out: Dict[str, Any] = {
        "Z": Z[:, order], "W": {}, "r2": {}, "total": {},
        "fitted_view_names": fitted_names, "n_factors": int(Z.shape[1]),
    }
    for m, fitted in enumerate(fitted_names):
        key = fitted if fitted in views else names[m]
        out["W"][key] = np.asarray(W_list[m], dtype=float)[:, order]
        out["r2"][key] = r2_views[m, order].tolist()
        out["total"][key] = float(total_views[m])
    return out


# ─────────────────────────────── Shared assembly


def _factor_group_table(Z: pd.DataFrame, groups: Optional[pd.Series]) -> pd.DataFrame:
    """Kruskal-Wallis test of each factor against the grouping (BH-adjusted)."""
    from app.services.multiomics_common import bh_fdr

    empty = pd.DataFrame(columns=["factor", "kruskal_H", "p", "q"])
    if groups is None or Z.shape[1] == 0:
        return empty
    common = [s for s in Z.index if s in set(groups.index)]
    g = pd.Series([str(v) for v in groups.loc[common].values], index=common, dtype=object)
    keep = (g != "nan") & (g.str.strip() != "")
    g, Zs = g[keep], Z.loc[g.index[keep]]
    levels = sorted(g.unique())
    if len(levels) < 2 or min(int((g == lv).sum()) for lv in levels) < 3:
        return empty
    rows = []
    for f in Zs.columns:
        try:
            stat, p = kruskal(*[Zs.loc[g == lv, f].to_numpy(dtype=float) for lv in levels])
        except ValueError:
            stat, p = np.nan, np.nan
        rows.append((f, float(stat), float(p)))
    table = pd.DataFrame(rows, columns=["factor", "kruskal_H", "p"])
    table["q"] = bh_fdr(table["p"].to_numpy(dtype=float))
    return table


def _loading_figure(W: Dict[str, np.ndarray], names: Dict[str, List[str]], factors: List[str],
                    n_show: int = 8) -> dict:
    rows, labels = [], []
    for view in ("microbiome", "metabolome"):
        w = W[view]
        for i in np.argsort(-np.abs(w).max(axis=1))[:n_show]:
            rows.append(w[i, :])
            labels.append(f"[{view[:3].upper()}] {names[view][i]}")
    fig = go.Figure(data=go.Heatmap(
        z=np.asarray(rows), x=factors, y=labels, colorscale="RdBu_r", zmid=0,
        colorbar=dict(title="Weight"),
        hovertemplate="%{y} × %{x}<br>weight %{z:.3f}<extra></extra>",
    ))
    fig.update_layout(title="Top feature weights per factor", xaxis_title="Factor", yaxis_title="Feature",
                      template="plotly_white", width=750, height=max(400, 22 * len(labels)),
                      margin=dict(l=180))
    return fig.to_dict()


def _assemble(
    fit: Dict[str, Any],
    mb: pd.DataFrame,
    mt: pd.DataFrame,
    meta: Optional[pd.DataFrame],
    group_column: Optional[str],
) -> Dict[str, Any]:
    from app.services.multiomics_common import top_table

    K = int(fit["Z"].shape[1])
    factors = [f"Factor{k + 1}" for k in range(K)]
    Z = pd.DataFrame(fit["Z"], index=mb.index, columns=factors)
    W = {"microbiome": fit["W"]["microbiome"], "metabolome": fit["W"]["metabolome"]}
    names = {"microbiome": [str(c) for c in mb.columns], "metabolome": [str(c) for c in mt.columns]}
    r2m = [float(v) for v in fit["r2"]["microbiome"]]
    r2t = [float(v) for v in fit["r2"]["metabolome"]]

    r2_table = pd.DataFrame({
        "factor": factors,
        "variance_explained_microbiome": r2m,
        "variance_explained_metabolome": r2t,
        "active": [bool(max(a, b) >= 0.01) for a, b in zip(r2m, r2t)],
    })

    top_features: Dict[str, Dict[str, List[str]]] = {}
    top_rows: List[Dict[str, Any]] = []
    for k, f in enumerate(factors):
        top_features[f] = {}
        for view in ("microbiome", "metabolome"):
            w = W[view][:, k]
            order = np.argsort(-np.abs(w))[:10]
            top_features[f][view] = [names[view][i] for i in order]
            for rank, i in enumerate(order[:5], start=1):
                top_rows.append({"factor": f, "layer": view, "feature": names[view][i],
                                 "weight": float(w[i]), "rank": rank})

    groups = group_col = None
    if group_column:
        # a group column that was asked for by name must exist; skipping the
        # association silently would hide the misnamed column behind factors
        # that look analysed but were never tested
        if meta is None:
            raise ValueError(
                f"group_column='{group_column}' was requested but no metadata was supplied "
                "for the factor-group association"
            )
        wanted = str(group_column).strip().lower()
        group_col = next((c for c in meta.columns if str(c).strip().lower() == wanted), None)
        if group_col is None:
            raise ValueError(
                f"Group column '{group_column}' not found in the metadata. Available columns: "
                f"{', '.join(str(c) for c in meta.columns[:30])}"
            )
        groups = meta[group_col]
    group_table = _factor_group_table(Z, groups)

    # ---- plots
    plot_df = Z.copy()
    plot_df.insert(0, "sample", [str(s) for s in plot_df.index])
    plot_df = plot_df.rename(columns={f"Factor{k + 1}": f"Factor {k + 1}" for k in range(K)})
    if K == 1:
        plot_df["Factor 2"] = 0.0
    second = (r2m[1] if len(r2m) > 1 else 0.0), (r2t[1] if len(r2t) > 1 else 0.0)
    labels = {
        "Factor 1": f"Factor 1 ({r2m[0] * 100:.1f}% / {r2t[0] * 100:.1f}%)",
        "Factor 2": f"Factor 2 ({second[0] * 100:.1f}% / {second[1] * 100:.1f}%)",
    }
    if groups is not None:
        plot_df["_group"] = [str(v) for v in groups.reindex(Z.index).values]
        fig_scatter = px.scatter(plot_df, x="Factor 1", y="Factor 2", color="_group", hover_name="sample",
                                 labels=labels, template="plotly_white")
    else:
        fig_scatter = px.scatter(plot_df, x="Factor 1", y="Factor 2", hover_name="sample", labels=labels,
                                 template="plotly_white", color_discrete_sequence=["#2E86AB"])
    fig_scatter.update_traces(marker=dict(size=10, opacity=0.8, line=dict(width=1, color="DarkSlateGrey")))
    fig_scatter.update_layout(
        title="MOFA+ factors (variance explained: microbiome / metabolome)", width=700, height=550,
        legend=dict(orientation="h", yanchor="bottom", y=-0.25, xanchor="center", x=0.5),
    )

    fig_variance = go.Figure()
    fig_variance.add_trace(go.Bar(name="Microbiome", x=factors, y=r2m, marker_color="#2E86AB"))
    fig_variance.add_trace(go.Bar(name="Metabolome", x=factors, y=r2t, marker_color="#A23B72"))
    fig_variance.update_layout(
        barmode="group", title="Variance explained per factor by omics layer",
        xaxis_title="Factor", yaxis_title="Variance explained (fraction of the layer's total)",
        template="plotly_white", width=700, height=450,
        legend=dict(orientation="h", yanchor="bottom", y=-0.25, xanchor="center", x=0.5),
    )
    plot_data = {
        "factor_scatter": fig_scatter.to_dict(),
        "variance_explained": fig_variance.to_dict(),
        "loading_heatmap": _loading_figure(W, names, factors),
    }
    if len(group_table):
        fig_g = go.Figure()
        fig_g.add_trace(go.Bar(x=list(group_table["factor"]),
                               y=[-np.log10(max(float(p), 1e-300)) for p in group_table["p"]],
                               marker_color="#e07b39"))
        fig_g.update_layout(
            title=f"Association of each factor with '{group_col}' (-log10 p, Kruskal-Wallis)",
            xaxis_title="Factor", yaxis_title="-log10 p", template="plotly_white", width=650, height=420,
        )
        plot_data["factor_group_association"] = fig_g.to_dict()

    stats: Dict[str, Any] = {
        "n_factors": K,
        "n_samples": int(Z.shape[0]),
        "n_microbiome_features": int(mb.shape[1]),
        "n_metabolome_features": int(mt.shape[1]),
        "variance_explained_ratio": [float(v) for v in np.mean(np.vstack([r2m, r2t]), axis=0)],
        "variance_explained_microbiome": r2m,
        "variance_explained_metabolome": r2t,
        "total_variance_explained": {k: float(v) for k, v in fit["total"].items()},
        "n_active_factors": int(r2_table["active"].sum()),
        "top_features_per_factor": top_features,
        "factor_table": top_table(r2_table, n=20),
    }
    if len(group_table):
        stats["factor_group_association"] = top_table(group_table, n=20)
        best = group_table.sort_values("q").iloc[0]
        stats["top_group_factor"] = {
            "factor": str(best["factor"]), "kruskal_H": float(best["kruskal_H"]),
            "p": float(best["p"]), "q": float(best["q"]), "group_column": str(group_col),
        }
    if K >= 2:
        corr = np.corrcoef(Z.to_numpy(dtype=float).T) - np.eye(K)
        stats["max_abs_factor_correlation"] = float(np.max(np.abs(corr)))
    return {
        "plot_data": plot_data, "statistics": stats, "factor_scores": Z, "top_rows": top_rows,
        "r2_table": r2_table, "group_table": group_table,
    }


def run_mofa(
    microbiome_df: pd.DataFrame,
    metabolome_df: pd.DataFrame,
    metadata_df: Optional[pd.DataFrame] = None,
    n_factors: int = 5,
    group_column: Optional[str] = None,
    engine: str = "auto",
    convergence: str = "medium",
    max_iterations: int = 0,
    seed: int = 42,
    scale_views: bool = False,
    link_by: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """MOFA+ factor analysis of the microbiome and metabolome layers.

    Args:
        microbiome_df, metabolome_df: Feature tables (features x samples).
        metadata_df: Optional metadata (samples x traits).
        n_factors: Number of latent factors.
        group_column: Optional metadata column; each factor is then tested
            against it (Kruskal-Wallis) and used to colour the factor plot.
        engine: 'auto' (mofapy2 when importable), 'mofapy2' or 'python'.
        convergence: mofapy2 convergence mode ('fast', 'medium', 'slow').
        max_iterations: Training iteration cap (0 = mofapy2 default 1000).
        seed: Random seed of the variational inference.
        scale_views: Standardise each view to unit variance before training.
        link_by: Metadata columns (e.g. subject and timepoint) that pair the
            samples of the two layers when their IDs differ.

    Returns:
        Dictionary with plot_data, statistics, factor_scores, provenance and report_text.
    """
    from app.services.multiomics_common import (
        FIDELITY_APPROXIMATION, FIDELITY_PUBLISHED, align_layers, clr_transform, engine_record,
        fill_feature_mean, prepare_metabolome, sanitize_json, top_table,
    )

    if engine not in ("auto", "mofapy2", "python"):
        raise ValueError(f"engine must be 'auto', 'mofapy2' or 'python'; got {engine!r}")
    if convergence not in ("fast", "medium", "slow"):
        raise ValueError(f"convergence must be 'fast', 'medium' or 'slow'; got {convergence!r}")
    use_mofa = mofapy2_available() if engine == "auto" else engine == "mofapy2"
    if engine == "mofapy2" and not mofapy2_available():
        # an explicit engine request must fail loudly where the package is missing,
        # not crash later with an ImportError from inside the fit
        raise RuntimeError(
            "the Python package mofapy2 is not installed on this server, so MOFA+ cannot "
            "be run as published; re-send with engine='python' to run the disclosed joint-PCA "
            "approximation instead"
        )

    al = align_layers(microbiome_df, metabolome_df, metadata_df, link_by=link_by)
    X, Y, meta = al["X"], al["Y"], al["meta"]
    if X.shape[1] < 2 or Y.shape[1] < 2:
        raise ValueError("MOFA needs at least 2 features with variance in each layer")
    for layer, frame in (("microbiome", X), ("metabolome", Y)):
        dup = int(pd.Index([str(c) for c in frame.columns]).duplicated().sum())
        if dup:
            raise ValueError(
                f"the {layer} table has {dup} duplicated feature names; MOFA needs unique names"
            )
    n_missing = int(X.isna().sum().sum() + Y.isna().sum().sum())
    X = fill_feature_mean(X.loc[:, X.var(axis=0) > 0])
    Y = fill_feature_mean(Y.loc[:, Y.var(axis=0) > 0])
    imputation_note = (
        f"{n_missing} missing values were replaced by the feature mean before the "
        "CLR/log transformation."
    ) if n_missing else None
    X_clr = clr_transform(X).fillna(0.0)
    try:
        Y_log = prepare_metabolome(Y, transform="log")
    except ValueError:
        Y_log = prepare_metabolome(Y, transform="zscore")
    # align_layers pairs the layers positionally and keeps each layer's own
    # sample IDs; mofapy2 identifies a sample by NAME, so with a design-key
    # pairing (IDs differ between the layers) it would see two disjoint sets
    # of samples, each observed in one view only.  One index for both views.
    if len(Y_log.index) != len(X_clr.index):
        raise ValueError("the two layers are not paired one-to-one after alignment")
    if not Y_log.index.equals(X_clr.index):
        Y_log = Y_log.set_axis(X_clr.index, axis=0)
        pairing_note = (
            f"the layers were paired by design key ({', '.join(link_by)}); the {len(X_clr)} "
            "paired samples carry the microbiome sample IDs in the factor table"
        )
    else:
        pairing_note = None

    if use_mofa:
        fit = _mofapy2_fit(
            {"microbiome": X_clr, "metabolome": Y_log}, n_factors=int(n_factors),
            convergence=convergence, max_iterations=int(max_iterations) or 1000, seed=int(seed),
            scale_views=bool(scale_views),
        )
        provenance = engine_record(
            ENGINE_MOFA, FIDELITY_PUBLISHED, REFERENCE,
            note=f"mofapy2 {mofapy2_version()} (MOFA+: spike-and-slab weights, ARD weights; "
                 f"gaussian likelihoods; convergence '{convergence}', seed {seed})",
        )
    else:
        fit = _joint_pca(X_clr, Y_log, int(n_factors))
        provenance = engine_record(ENGINE_PYTHON, FIDELITY_APPROXIMATION, REFERENCE, APPROXIMATION_NOTE)

    out = _assemble(fit, X_clr, Y_log, meta, group_column)
    stats = out["statistics"]
    Z: pd.DataFrame = out["factor_scores"]
    r2m, r2t = stats["variance_explained_microbiome"], stats["variance_explained_metabolome"]

    if use_mofa:
        notes = [
            f"MOFA+ (mofapy2 {mofapy2_version()}) fitted {stats['n_factors']} factor(s) to "
            f"{stats['n_samples']} paired samples ({stats['n_microbiome_features']} microbiome and "
            f"{stats['n_metabolome_features']} metabolite features, CLR and log scale); the factors "
            f"together explain {stats['total_variance_explained']['microbiome'] * 100:.1f}% of the "
            f"microbiome and {stats['total_variance_explained']['metabolome'] * 100:.1f}% of the "
            "metabolome variance.",
            "Variance explained per factor (microbiome / metabolome): "
            + ", ".join(f"F{k + 1} {a * 100:.1f}% / {b * 100:.1f}%" for k, (a, b) in enumerate(zip(r2m, r2t)))
            + f". {stats['n_active_factors']} factor(s) explain at least 1% in a layer; a factor "
            "below that has found no structure and should not be interpreted.",
        ]
        if stats.get("top_group_factor"):
            tg = stats["top_group_factor"]
            notes.append(
                f"{tg['factor']} differs most between the groups of '{tg['group_column']}' "
                f"(Kruskal-Wallis H = {tg['kruskal_H']:.2f}, BH q = {tg['q']:.3g}); the other factors "
                "are listed in statistics.factor_group_association."
            )
        notes.append(
            "The factors are unsupervised and are not adjusted for covariates such as batch, drugs "
            "or diet; check the factor plot against the metadata before reading a factor as biology."
        )
        if imputation_note:
            notes.append(imputation_note)
        if pairing_note:
            notes.append(pairing_note)
    else:
        notes = [
            "MOFA+ could not be run as published because the Python package mofapy2 is not "
            "installed on this server. What ran instead is a PCA of the concatenated, scaled blocks.",
            "This approximation is not MOFA/MOFA+ and must not be reported as such; install mofapy2 "
            "(about 1 MB, NumPy only) to obtain MOFA+ factors.",
        ]
        if r2m:
            notes.append(
                f"The first components explain {r2m[0] * 100:.1f}% (microbiome) and "
                f"{r2t[0] * 100:.1f}% (metabolome) of the joint variance."
            )
        if imputation_note:
            notes.append(imputation_note)
        if pairing_note:
            notes.append(pairing_note)

    logger.info(f"MOFA complete: engine={provenance['engine']}, factors={stats['n_factors']}")
    scores = Z.copy()
    scores.insert(0, "sample", [str(s) for s in scores.index])
    return {
        "method": "mofa",
        "module": "mofa",
        "engine": provenance["engine"],
        "provenance": provenance,
        "parameters": {
            "n_factors": n_factors, "group_column": group_column, "engine": engine,
            "convergence": convergence if use_mofa else None, "seed": seed,
            "link_by": al.get("link_by") or None,
        },
        "n_samples": stats["n_samples"],
        "alignment": {k: v for k, v in al.items() if k.startswith("n_")},
        "plot_data": out["plot_data"],
        "statistics": sanitize_json(stats),
        "factor_scores": top_table(scores, n=100000),
        "significant_features": out["top_rows"],
        "n_significant": len(out["top_rows"]),
        "report_table": {
            "title": "MOFA+ factors: variance explained per layer",
            "rows": top_table(out["r2_table"], n=10),
        },
        "report_text": notes,
    }


def run_mofa_plus(
    microbiome_df: pd.DataFrame,
    metabolome_df: pd.DataFrame,
    metadata_df: Optional[pd.DataFrame] = None,
    n_factors: int = 5,
    group_column: Optional[str] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    """Older entry point taking samples x features matrices (the REST route)."""
    if microbiome_df.empty or metabolome_df.empty:
        raise ValueError("microbiome_df and metabolome_df must be non-empty.")
    return run_mofa(
        microbiome_df.T, metabolome_df.T, metadata_df, n_factors=n_factors,
        group_column=group_column, **kwargs,
    )
