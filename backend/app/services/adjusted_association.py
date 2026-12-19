"""
Meta2bAnalyst - adjusted (covariate-controlled) microbe-metabolite association
==============================================================================
Protocol step 5 of Meta2bAnalyst's eight-step multi-omics protocol, which
follows a Chinese reading guide to Muller, Bamberger & Borenstein
(Nat. Microbiol. 2026, 11:1153-1167): locate *specific* microbe-metabolite
relationships with regression/association methods that control confounders
such as age, sex, medication, diet or study batch, then correct for multiple
testing.  The review itself organises methods by research question, not by
numbered steps; the step order comes from the reading guide.

Three methods are provided:

* ``partial_spearman`` -- the workhorse.  Both layers are ranked column-wise,
  the ranks are residualised on the covariate design matrix, and the matrix of
  (Pearson) correlations of the rank residuals is the partial Spearman matrix.
  With an intercept-only design this reduces *exactly* to the ordinary
  pairwise Spearman correlation, so "adjusted" and "unadjusted" differ only by
  what the covariates explain.  t-approximation p-values use
  ``n - 2 - n_covariates`` degrees of freedom; BH-FDR over all pairs.
* ``partial_kendall`` -- a two-stage procedure: partial Spearman screens all
  pairs, then the top ``5 * top_n`` candidate pairs are re-tested with
  Kendall's tau-b on the covariate-residualised (un-ranked) values; FDR over
  the tested candidates only.
* ``ols`` -- partial Spearman screens, then the top ``5 * top_n`` candidates
  are refitted as OLS ``metabolite ~ microbe + covariates`` with HC1
  heteroscedasticity-robust standard errors; the reported effect is the
  microbe's regression coefficient.  FDR over the tested candidates only.

Honesty notes shipped with every result: compositional data cannot distinguish
"a taxon drives the metabolite" from "another taxon changed", an adjusted
association is not mechanism, and pairs that were significant only because of
a confounder are exactly what this module is meant to expose (they are counted
in ``n_lost_after_adjustment``).

References
----------
- Muller E, Bamberger T, Borenstein E (2026). Nat. Microbiol. 11:1153-1167,
  doi:10.1038/s41564-026-02328-0 -- the review whose reading guide defines
  Meta2bAnalyst's eight-step protocol (cited for the research question, not
  for a step).
- Benjamini Y & Hochberg Y (1995). Controlling the false discovery rate.
  J. R. Stat. Soc. B 57:289-300.
- Kendall M G (1938). A new measure of rank correlation. Biometrika 30:81-93.
- MacKinnon J G & White H (1985). Some heteroskedasticity-consistent
  covariance matrix estimators with improved finite sample properties.
  J. Econometrics 29:305-325 (HC1).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from app.services.multiomics_common import (
    FIDELITY_REIMPLEMENTATION,
    align_layers,
    bh_fdr,
    check_orientation,
    clr_transform,
    corr_matrix,
    correlation_pvalues,
    design_matrix,
    engine_record,
    fill_feature_mean,
    prepare_metabolome,
    resolve_covariates,
    residualise,
    sanitize_json,
    top_table,
    variance_partition,
)

logger = logging.getLogger(__name__)

ENGINE = "adjusted-association-python"
MODULE = "adjusted_association"
REFERENCE = (
    "Muller, Bamberger & Borenstein 2026, Nat. Microbiol. 11:1153-1167 "
    "(doi:10.1038/s41564-026-02328-0) -- covariate-controlled association; "
    "Benjamini & Hochberg 1995, J. R. Stat. Soc. B 57:289-300. "
    "Per the eight-step protocol (step 5), which follows a Chinese reading guide to the review."
)
FIDELITY_NOTE = (
    "partial Spearman (ranks residualised on the covariate design), two-stage "
    "partial Kendall tau-b and HC1-robust OLS re-implemented in Python; no "
    "official reference implementation exists for this protocol step."
)

METHODS = ("partial_spearman", "partial_kendall", "ols")
#: candidate pairs re-tested in the second stage of partial_kendall / ols
CANDIDATE_FACTOR = 5
#: cap of pairs drawn in the volcano plot (the full matrix can be 10^5 pairs)
MAX_VOLCANO_POINTS = 4000


# ──────────────────────────────────────────────────────────────────────────────
# small local helpers (multiomics_common's equivalents are private)
# ──────────────────────────────────────────────────────────────────────────────

def _rank_columns(M: np.ndarray) -> np.ndarray:
    """Column-wise average ranks with NaN propagated (rank of NaN = NaN)."""
    out = np.full(M.shape, np.nan, dtype=float)
    for j in range(M.shape[1]):
        col = M[:, j]
        ok = ~np.isnan(col)
        if ok.any():
            out[ok, j] = pd.Series(col[ok]).rank().to_numpy()
    return out


def _prep_layer(M: pd.DataFrame, transform: str, name: str) -> tuple:
    """Missing-value fill + analysis transform; returns (matrix, n_imputed).

    Missing values are replaced by the feature mean *before* the transform and
    any degenerate rows left by the transform (e.g. an all-zero sample under
    CLR) are filled afterwards, so the analysis matrices are always finite.
    """
    n_imputed = int(M.isna().sum().sum())
    M = fill_feature_mean(M)
    if transform == "clr":
        if (M < 0).any().any():
            raise ValueError(
                f"{name}: transform='clr' needs non-negative counts or abundances; "
                "pass microbe_transform='log' or 'none' for signed data")
        M = clr_transform(M)
    elif transform == "log":
        M = prepare_metabolome(M, transform="log", offset=1.0)
    elif transform == "zscore":
        if name != "metabolome":
            raise ValueError(
                f"{name}: transform='zscore' applies to the metabolome layer only; "
                "microbiome transforms are 'clr', 'log' or 'none'")
        M = prepare_metabolome(M, transform="zscore")
    elif transform == "none":
        M = M.astype(float)
    else:
        allowed = ("'clr', 'log' or 'none'" if name == "microbiome"
                   else "'log', 'zscore' or 'none'")
        raise ValueError(f"unknown {name} transform {transform!r} (use {allowed})")
    left = int(M.isna().sum().sum())
    if left:
        n_imputed += left
        M = fill_feature_mean(M)
    return M, n_imputed


def _cap_features(M: pd.DataFrame, max_features: int) -> tuple:
    """Keep the ``max_features`` highest-variance features (original order)."""
    if max_features and M.shape[1] > int(max_features):
        var = M.var(axis=0, ddof=0)
        keep = set(var.sort_values(ascending=False, kind="stable").head(int(max_features)).index)
        dropped = M.shape[1] - len(keep)
        M = M.loc[:, [c for c in M.columns if c in keep]]
        return M, int(dropped)
    return M, 0


def _volcano(tab: pd.DataFrame, stat_col: str, fdr: float, method: str) -> Dict[str, Any]:
    """-log10(q) vs effect size; significant pairs highlighted."""
    d = tab.dropna(subset=["padj"]).copy()
    if len(d) > MAX_VOLCANO_POINTS:
        d = d.sort_values("padj", kind="stable").head(MAX_VOLCANO_POINTS)
    d = d.assign(neglogq=[-np.log10(max(v, 1e-300)) for v in d["padj"]])
    sig = d["padj"] < fdr
    names = np.asarray([f"{m}<br>{t}" for m, t in zip(d["microbe"], d["metabolite"])], dtype=object)
    cd = np.column_stack([names, d["padj"].to_numpy()])
    fig = go.Figure()
    ns = d[~sig.to_numpy(dtype=bool)]
    fig.add_trace(go.Scattergl(x=ns[stat_col], y=ns["neglogq"], mode="markers", name="not significant",
                               marker=dict(size=5, color="#9aa5b1", opacity=0.55),
                               customdata=cd[~sig.to_numpy(dtype=bool)],
                               hovertemplate="%{customdata[0]}<br>%{x:.3f}<br>q %{customdata[1]:.3g}<extra></extra>"))
    sg = d[sig.to_numpy(dtype=bool)]
    fig.add_trace(go.Scattergl(x=sg[stat_col], y=sg["neglogq"], mode="markers", name=f"q < {fdr}",
                               marker=dict(size=7, color="#C0392B", opacity=0.9, line=dict(width=0.5, color="white")),
                               customdata=cd[sig.to_numpy(dtype=bool)],
                               hovertemplate="<b>%{customdata[0]}</b><br>%{x:.3f}<br>q %{customdata[1]:.3g}<extra></extra>"))
    fig.update_layout(
        title=f"Adjusted association volcano ({method}, {stat_col} vs -log10 FDR q)",
        xaxis_title=f"{stat_col} (adjusted)",
        yaxis_title="-log10(padj)",
        template="plotly_white", width=760, height=560,
        legend=dict(orientation="h", y=-0.2, x=0.5, xanchor="center"))
    return fig.to_dict()


def _top_pair_heatmap(R: np.ndarray, x_names: Sequence[str], y_names: Sequence[str],
                      tab: pd.DataFrame, stat_col: str) -> Dict[str, Any]:
    """Partial-correlation sub-matrix of the features appearing in the top pairs."""
    top = tab.head(20)
    x_feat = [m for m in dict.fromkeys(top["microbe"].tolist()) if m in set(x_names)]
    y_feat = [m for m in dict.fromkeys(top["metabolite"].tolist()) if m in set(y_names)]
    xi = [list(x_names).index(m) for m in x_feat]
    yi = [list(y_names).index(m) for m in y_feat]
    z = R[np.ix_(xi, yi)]
    fig = go.Figure(go.Heatmap(
        z=z, x=[str(c) for c in y_feat], y=[str(c) for c in x_feat],
        colorscale="RdBu", zmid=0, colorbar=dict(title=stat_col)))
    fig.update_layout(
        title=f"{stat_col} of the top {len(top)} adjusted pairs (features ordered as they appear)",
        xaxis_title="metabolite", yaxis_title="microbe",
        template="plotly_white", width=900, height=max(420, 26 * len(x_feat)),
        xaxis=dict(tickfont=dict(size=9)), yaxis=dict(tickfont=dict(size=9)))
    return fig.to_dict()


# ──────────────────────────────────────────────────────────────────────────────
# public entry point
# ──────────────────────────────────────────────────────────────────────────────

def run_adjusted_association(
    df: pd.DataFrame,
    df2: Optional[pd.DataFrame] = None,
    metadata_df: Optional[pd.DataFrame] = None,
    covariates: Optional[Sequence[str]] = None,
    method: str = "partial_spearman",
    microbe_transform: str = "clr",
    metabolome_transform: str = "log",
    max_features: int = 300,
    top_n: int = 50,
    fdr: float = 0.05,
    random_state: int = 42,
    link_by: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Covariate-controlled microbe-metabolite association (module ``adjusted_association``).

    Args:
        df: microbiome table, features x samples (as sessions store it).
        df2: metabolome table, features x samples.  Required.
        metadata_df: samples x variables, sample IDs as index (needed for
            ``covariates``).
        covariates: metadata column names to adjust for (case-insensitive;
            numeric columns enter as they are, categoricals are one-hot
            encoded, missing values imputed -- see ``design_matrix``).
        method: ``partial_spearman`` | ``partial_kendall`` | ``ols``.
        microbe_transform: ``clr`` (default) | ``log`` | ``none``.
        metabolome_transform: ``log`` (default) | ``zscore`` | ``none``.
        max_features: per layer, keep only this many highest-variance features.
        top_n: target size of the reported table; the second-stage methods
            re-test ``5 * top_n`` candidates screened by partial Spearman.
        fdr: Benjamini-Hochberg threshold for calling a pair significant.
        random_state: accepted for contract compatibility; the procedure is
            fully deterministic (no stochastic component).
        link_by: metadata columns forming the design key when the two layers
            name the same sample differently (see ``align_layers``).

    Returns:
        dict with the pair table, partial/unadjusted correlation and p-value
        matrices, statistics, two Plotly figures and report text.
    """
    if df2 is None:
        raise ValueError("adjusted_association needs a second (metabolome) table in df2")
    if method not in METHODS:
        raise ValueError(f"unknown method {method!r}; choose from {', '.join(METHODS)}")
    if isinstance(covariates, str):
        covariates = [v.strip() for v in covariates.split(",") if v.strip()]
    if covariates and metadata_df is None:
        raise ValueError(
            f"covariates {list(covariates)} were requested but no metadata_df was supplied; "
            "covariate adjustment is impossible without sample metadata")
    covariates = [str(c).strip() for c in covariates] if covariates else []
    fdr = float(fdr)
    if not (0.0 < fdr < 1.0):
        raise ValueError(f"fdr must lie strictly between 0 and 1, got {fdr}")
    random_state = int(random_state)
    check_orientation(df, metadata_df, "microbiome")
    check_orientation(df2, metadata_df, "metabolome")

    al = align_layers(df, df2, metadata_df, link_by=link_by, with_metadata=bool(covariates))
    X, Y, meta = al["X"], al["Y"], al["meta"]
    n = int(al["n_samples"])

    Xa, n_imp_x = _prep_layer(X, microbe_transform, "microbiome")
    Ya, n_imp_y = _prep_layer(Y, metabolome_transform, "metabolome")
    Xa, drop_x = _cap_features(Xa, max_features)
    Ya, drop_y = _cap_features(Ya, max_features)
    p, q = Xa.shape[1], Ya.shape[1]
    if p < 1 or q < 1:
        raise ValueError("no features left after preprocessing; cannot test associations")

    # ── covariate design ──
    cov_cols = resolve_covariates(covariates, meta)
    missing_cov = [c for c in covariates
                   if str(c).strip().lower() not in {str(r).strip().lower() for r in cov_cols}]
    if missing_cov:
        raise ValueError(
            f"covariate(s) {missing_cov} not found in the metadata columns "
            f"{list(meta.columns) if meta is not None else []}; adjustment set must be explicit")
    if cov_cols:
        meta = meta.loc[Xa.index]
        D, labels = design_matrix(meta, cov_cols)
    else:
        D, labels = np.ones((n, 1)), ["intercept"]
    n_cov = int(D.shape[1] - 1)
    residual_df = n - D.shape[1]
    if residual_df < 2:
        raise ValueError(
            f"not enough residual degrees of freedom: {n} samples against a design of "
            f"{D.shape[1]} column(s) leaves {residual_df}; drop covariates or add samples")

    Xv = Xa.to_numpy(dtype=float)
    Yv = Ya.to_numpy(dtype=float)

    # ── partial Spearman: rank, residualise on the design, correlate residuals ──
    RX = residualise(_rank_columns(Xv), D)
    RY = residualise(_rank_columns(Yv), D)
    R_partial = corr_matrix(RX, RY, method="pearson")
    P_partial = correlation_pvalues(R_partial, n, n_covariates=n_cov)
    Q_partial = bh_fdr(P_partial)
    # unadjusted comparison: the same pipeline on an intercept-only design
    RX0 = residualise(_rank_columns(Xv), np.ones((n, 1)))
    RY0 = residualise(_rank_columns(Yv), np.ones((n, 1)))
    R_raw = corr_matrix(RX0, RY0, method="pearson")
    P_raw = correlation_pvalues(R_raw, n, n_covariates=0)
    Q_raw = bh_fdr(P_raw)

    x_names = [str(c) for c in Xa.columns]
    y_names = [str(c) for c in Ya.columns]
    flat_R, flat_P, flat_Q = R_partial.ravel(), P_partial.ravel(), Q_partial.ravel()
    flat_Rr, flat_Pr, flat_Qr = R_raw.ravel(), P_raw.ravel(), Q_raw.ravel()

    n_pairs_total = p * q
    if method == "partial_spearman":
        # every pair is tested; the table is the full matrix sorted by q
        order = np.arange(n_pairs_total)
        stat_col = "partial_r"
    else:
        # two-stage: partial Spearman screens, the top candidates are re-tested
        n_candidates = int(min(max(int(top_n) * CANDIDATE_FACTOR, 1), n_pairs_total))
        order = np.argsort(-np.abs(flat_R), kind="stable")[:n_candidates]
        stat_col = "tau" if method == "partial_kendall" else "beta"

    rows: List[Dict[str, Any]] = []
    if method == "partial_spearman":
        for k in order:
            i, j = divmod(int(k), q)
            rows.append({"microbe": x_names[i], "metabolite": y_names[j],
                         "partial_r": float(flat_R[k]), "pvalue": float(flat_P[k]),
                         "padj": float(flat_Q[k]), "raw_r": float(flat_Rr[k]),
                         "raw_pvalue": float(flat_Pr[k]), "raw_padj": float(flat_Qr[k])})
    else:
        if method == "partial_kendall":
            from scipy.stats import kendalltau
            Xres, Yres = residualise(Xv, D), residualise(Yv, D)
            for k in order:
                i, j = divmod(int(k), q)
                if np.std(Xres[:, i]) < 1e-12 or np.std(Yres[:, j]) < 1e-12:
                    tau, pv = 0.0, 1.0
                else:
                    tau, pv = kendalltau(Xres[:, i], Yres[:, j], variant="b")
                    tau = float(tau) if np.isfinite(tau) else 0.0
                    pv = float(pv) if np.isfinite(pv) else 1.0
                rows.append({"microbe": x_names[i], "metabolite": y_names[j], "tau": tau,
                             "partial_r": float(flat_R[k]), "pvalue": pv,
                             "raw_r": float(flat_Rr[k]), "raw_pvalue": float(flat_Pr[k])})
        else:  # ols
            import statsmodels.api as sm
            Dcov = D[:, 1:]
            for k in order:
                i, j = divmod(int(k), q)
                if np.std(Xv[:, i]) < 1e-12:
                    beta, pv = 0.0, 1.0
                else:
                    design = np.column_stack([np.ones(n), Xv[:, i], Dcov])
                    fit = sm.OLS(Yv[:, j], design).fit(cov_type="HC1")
                    beta = float(fit.params[1])
                    pv = float(fit.pvalues[1])
                    if not np.isfinite(beta):
                        beta, pv = 0.0, 1.0
                    elif not np.isfinite(pv):
                        pv = 1.0
                rows.append({"microbe": x_names[i], "metabolite": y_names[j], "beta": beta,
                             "partial_r": float(flat_R[k]), "pvalue": pv,
                             "raw_r": float(flat_Rr[k]), "raw_pvalue": float(flat_Pr[k])})
        # FDR over the tested candidate pairs only (raw q still over all pairs)
        cand_q = bh_fdr(np.array([r["pvalue"] for r in rows], dtype=float))
        for r, cq, k in zip(rows, cand_q, order):
            r["padj"] = float(cq)
            r["raw_padj"] = float(flat_Qr[int(k)])

    table = pd.DataFrame(rows)
    if len(table) == 0:
        raise ValueError("no pairs were tested; check the input tables")
    stat_name = {"partial_r": "partial_r", "tau": "tau", "beta": "beta"}[stat_col]
    table = table.sort_values(["padj", stat_name], ascending=[True, False],
                              kind="stable").reset_index(drop=True)

    # variance partition for the top 20 pairs
    vp_cols = {"r2_covariates": [], "partial_r2": []}
    top = table.head(20)
    for _, row in top.iterrows():
        i = x_names.index(str(row["microbe"]))
        j = y_names.index(str(row["metabolite"]))
        vp = variance_partition(Yv[:, j], Xv[:, i], D)
        vp_cols["r2_covariates"].append(float(vp["r2_covariates"]))
        vp_cols["partial_r2"].append(float(vp["partial_r2"]))
    for c, vals in vp_cols.items():
        table[c] = np.nan
        table.loc[top.index, c] = vals

    # ── statistics ──
    sig = table["padj"] < fdr
    raw_sig_tested = table["raw_padj"] < fdr
    if method == "partial_spearman":
        n_raw_sig = int((Q_raw < fdr).sum())
        n_lost = int(((Q_raw < fdr) & ~(Q_partial < fdr)).sum())
        n_both = int(((Q_partial < fdr) & (Q_raw < fdr)).sum())
        n_sig = int((Q_partial < fdr).sum())
    else:
        n_raw_sig = int((Q_raw < fdr).sum())          # over all pairs, for context
        n_lost = int((raw_sig_tested & ~sig).sum())   # over the tested candidates
        n_both = int((sig & raw_sig_tested).sum())
        n_sig = int(sig.sum())
    stats: Dict[str, Any] = {
        "method": method,
        "n_samples": n,
        "n_microbes": int(p),
        "n_metabolites": int(q),
        "n_pairs_tested": int(len(table)),
        "n_pairs_total": int(n_pairs_total),
        "n_covariates": n_cov,
        "covariate_columns": ", ".join(labels[1:]) if n_cov else "none",
        "residual_df": int(residual_df),
        "fdr_threshold": float(fdr),
        "n_significant": int(n_sig),
        "n_raw_significant": int(n_raw_sig),
        "n_significant_both": int(n_both),
        "n_lost_after_adjustment": int(n_lost),
        "n_imputed_microbiome": int(n_imp_x),
        "n_imputed_metabolome": int(n_imp_y),
        "n_features_dropped_microbiome": int(drop_x),
        "n_features_dropped_metabolome": int(drop_y),
        "n_microbes_before_cap": int(drop_x + p),
        "n_metabolites_before_cap": int(drop_y + q),
    }

    # ── report text ──
    transform_txt = (f"microbiome centred log-ratio (CLR) transformed, metabolome log-transformed")
    if microbe_transform != "clr" or metabolome_transform != "log":
        transform_txt = f"microbiome '{microbe_transform}' transformed, metabolome '{metabolome_transform}' transformed"
    cap_txt = ""
    if drop_x or drop_y:
        cap_txt = (f" Feature caps: {drop_x} microbe(s) and {drop_y} metabolite(s) below the "
                   f"highest-variance {max_features} were dropped.")
    twostage_txt = ""
    if method == "partial_kendall":
        twostage_txt = (f" The {method} option is a two-stage procedure: partial Spearman screened all "
                        f"{n_pairs_total} pairs and the top {len(table)} candidate(s) were re-tested with "
                        "Kendall tau-b on covariate residuals (the tau p-value is the standard asymptotic "
                        "approximation: it does not lose the covariate degrees of freedom, so treat it as "
                        "approximate); the q-values cover the tested candidates only.")
    elif method == "ols":
        twostage_txt = (f" The {method} option is a two-stage procedure: partial Spearman screened all "
                        f"{n_pairs_total} pairs and the top {len(table)} candidate(s) were re-tested with "
                        "HC1-robust OLS of the metabolite on the microbe plus the covariates; "
                        "the q-values cover the tested candidates only.")
    txt = [
        (f"Adjusted association ({method.replace('_', ' ')}): {p} microbes x {q} metabolites = "
         f"{n_pairs_total} possible pairs on {n} paired samples, {transform_txt}; "
         f"{n_imp_x} microbiome and {n_imp_y} metabolite value(s) imputed by feature mean.{cap_txt} "
         f"{len(table)} pair(s) were tested and ranked by Benjamini-Hochberg q."),
        ("Compositional caveat: microbiome data are relative abundances, so a significant microbe-metabolite "
         "correlation can also arise because OTHER taxa changed while the total stays fixed; the CLR transform "
         "does not restore absolute quantification. Treat every pair as a candidate for validation, not a "
         "production/consumption claim."),
        (f"Covariates adjusted for: {stats['covariate_columns']} "
         + (f"({n_cov} column(s) in the design after encoding: numeric covariates as measured, categorical "
            f"covariates one-hot encoded with the first level dropped, missing numeric values filled with the "
            f"column median). Residual degrees of freedom: {residual_df}."
            if n_cov else
            "(none supplied -- these results are UNADJUSTED; the unadjusted matrix is reported alongside for "
            "comparison).")
        ),
        (f"Multiple testing: {len(table)} test(s) corrected by Benjamini-Hochberg FDR at q < {fdr}; "
         f"{n_sig} pair(s) significant after adjustment, {n_raw_sig} significant unadjusted, "
         f"{n_both} significant under both, and {n_lost} raw-significant pair(s) lost after adjustment -- "
         "the latter are pairs whose association is explained by the covariates (confounding), which is exactly "
         "what protocol step 5 of the eight-step protocol is designed to expose." + twostage_txt),
        ("An adjusted association is not mechanism: controlling the measured covariates does not exclude "
         "residual confounding, reverse causation or ecological indirect effects."),
        (f"Engine: {ENGINE} -- {FIDELITY_NOTE} Reference: {REFERENCE}"),
    ]

    volcano = _volcano(table, stat_name, fdr, method)
    heatmap = _top_pair_heatmap(R_partial, x_names, y_names, table, "partial_r")
    pairs = table.copy()

    out: Dict[str, Any] = {
        "method": MODULE,
        "module": MODULE,
        "engine": ENGINE,
        "provenance": engine_record(ENGINE, FIDELITY_REIMPLEMENTATION, REFERENCE, FIDELITY_NOTE),
        "parameters": {
            "method": method, "covariates": cov_cols, "microbe_transform": microbe_transform,
            "metabolome_transform": metabolome_transform, "max_features": int(max_features),
            "top_n": int(top_n), "fdr": float(fdr), "random_state": int(random_state),
            "link_by": list(al.get("link_by") or []),
        },
        "n_samples": n,
        "statistics": sanitize_json(stats),
        "pairs": pairs,
        "partial_correlations": pd.DataFrame(R_partial, index=x_names, columns=y_names),
        "unadjusted_correlations": pd.DataFrame(R_raw, index=x_names, columns=y_names),
        "partial_pvalues": pd.DataFrame(P_partial, index=x_names, columns=y_names),
        "unadjusted_pvalues": pd.DataFrame(P_raw, index=x_names, columns=y_names),
        "design_matrix": pd.DataFrame(D, columns=labels),
        "significant_features": top_table(table.head(10)),
        "report_table": {"title": f"Adjusted microbe-metabolite pairs ({method}, BH q < {fdr} highlighted)",
                         "rows": top_table(table.head(25))},
        "n_significant": int(n_sig),
        "plot_data": volcano,
        "plots": {"volcano": volcano, "heatmap_top_pairs": heatmap},
        "report_text": txt,
        "alignment": {k: v for k, v in al.items() if k.startswith("n_") or k == "link_by"},
    }
    # keep the DataFrames (the executor serialises them separately); everything
    # else passes through sanitize_json so the dict is JSON-safe
    return {k: (v if isinstance(v, pd.DataFrame) else sanitize_json(v)) for k, v in out.items()}
