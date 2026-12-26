"""
Causal effect estimation via IPTW (inverse probability of treatment
weighting) with a marginal-structural-model outcome stage.

Implements the IPTW backend of the ``causal_effect`` agent module
(requirement pool, P2, registered 2026-12-01). Zero new dependencies:
statsmodels (logistic PS + WLS/GEE) + sklearn LogisticRegression.

What it estimates
-----------------
The average treatment effect (ATE) of a binary exposure on a numeric
outcome, adjusted for measured confounders via stabilized IPTW. With a
subject column the outcome stage uses GEE clustered by subject, so
longitudinal (repeated-measures) tables run through the same interface.

What it is NOT
--------------
Causal interpretation requires ignorability (no unmeasured confounding),
positivity, and SUTVA; these are assumptions, never testable from the
data alone, and are shipped verbatim in ``assumptions``. Output rows
from observational microbiome data are effect ESTIMATES, not causal
proofs -- same reporting discipline as the mediation module's
cross-sectional non-causal disclosure.

Diagnostics shipped with every result
-------------------------------------
- covariate balance: standardized mean differences before/after weighting
  (Love-plot data);
- PS overlap: treated/control propensity distributions (floats for plotly);
- weight summary: stabilized-weight quantiles, truncation counts, ESS
  overall and per arm.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

_ASSUMPTIONS = [
    "Ignorability / no unmeasured confounding: all variables that influence "
    "both treatment and outcome are included in the adjustment set. This is "
    "an assumption, not a testable property of the data.",
    "Positivity: every subject could have received either treatment level. "
    "Propensity scores near 0 or 1 indicate a positivity violation; check the "
    "PS overlap diagnostics and consider restricting the population.",
    "Consistency / SUTVA: the recorded treatment level is well defined and "
    "one subject's outcome is unaffected by another's treatment.",
    "Estimates from observational data are effect ESTIMATES under these "
    "assumptions -- not causal proofs.",
]

_CATEGORICAL_MAX_LEVELS = 8

#: level values that are a rest category rather than a group to compare
_NOT_A_GROUP = {"unknown", "unk", "na", "n/a", "none", "missing", "other", "unclassified", "not available", "-"}


def _treatment_encode(series: pd.Series, reference_level: Optional[str],
                      treated_level: Optional[str] = None):
    """Map a two-level treatment column to {0, 1}; 0 = reference.

    A column with further levels (IR / IS / Unknown) is usable when the two
    to compare are named with ``reference_level`` and ``treated_level``: the
    other rows map to NaN and drop out of the analysis. A named level that is
    not in the column refuses -- it used to fall back to the first level, so a
    misspelt reference silently reversed the effect.
    """
    levels = sorted(str(v) for v in series.dropna().unique())
    named = [str(x) for x in (reference_level, treated_level) if x is not None]
    absent = [x for x in named if x not in levels]
    if absent:
        raise ValueError(
            f"treatment level(s) {absent} are not in the treatment column; its levels are {levels}")
    if len(levels) != 2 and not (len(named) == 2):
        # the example names two real groups, not an "Unknown" / "Other" rest category
        real = [x for x in levels if x.strip().lower() not in _NOT_A_GROUP]
        example = real[:2] if len(real) >= 2 else levels[:2]
        raise ValueError(
            f"treatment_column needs exactly 2 levels, got {levels}; the IPTW backend estimates the "
            "effect of a binary exposure. To compare two of them name both (reference_level and "
            f"treated_level, e.g. reference_level=\"{example[0]}\", treated_level=\"{example[-1]}\"); "
            "the other rows are then left out. Or restrict the session to those rows.")
    ref = reference_level if reference_level is not None else levels[0]
    if treated_level is not None and treated_level != ref:
        other = treated_level
    else:
        other = levels[1] if ref == levels[0] else levels[0]
    treated_level = other
    encode = {ref: 0, treated_level: 1}
    a = series.astype(str).map(encode)  # as strings: a 0 / 1 column maps like "0" / "1"
    return a, ref, treated_level


def _design_matrix(metadata: pd.DataFrame, exclude: List[str],
                   covariate_columns: Optional[List[str]]) -> pd.DataFrame:
    """Confounder design: numeric columns + one-hot categoricals.

    ``covariate_columns=None`` means "everything except treatment/outcome
    and ID-like columns"; an explicit list is honoured verbatim.
    """
    if covariate_columns:
        cols = [c for c in covariate_columns if c in metadata.columns]
        missing = set(covariate_columns) - set(cols)
        if missing:
            raise ValueError(f"covariate_columns not found in metadata: {sorted(missing)}")
    else:
        id_like = ("id", "host", "subject", "sample", "barcode", "name")
        cols = [
            c for c in metadata.columns
            if c not in exclude
            and not any(t in c.lower() for t in id_like)
        ]
    parts: List[pd.DataFrame] = []
    for c in cols:
        col = metadata[c]
        if pd.api.types.is_numeric_dtype(col):
            parts.append(pd.DataFrame({f"x::{c}": col.astype(float)}))
        elif col.nunique(dropna=True) <= _CATEGORICAL_MAX_LEVELS:
            dummies = pd.get_dummies(col.astype("category").fillna("NA"),
                                     prefix=f"c::{c}", drop_first=True,
                                     dtype=float)
            parts.append(dummies)
    if not parts:
        raise ValueError(
            "no usable confounder columns found; pass covariate_columns "
            "explicitly (numeric or low-cardinality categorical)"
        )
    design = pd.concat(parts, axis=1).dropna()
    # drop constant columns (zero-variance confounders break the logistic fit)
    keep = design.columns[design.std() > 0]
    return design[keep]


def run_causal_effect(
    metadata_df: pd.DataFrame,
    treatment_column: str,
    outcome_column: str,
    covariate_columns: Optional[List[str]] = None,
    subject_column: Optional[str] = None,
    reference_level: Optional[str] = None,
    weight_truncate_quantile: float = 0.99,
    treated_level: Optional[str] = None,
) -> Dict[str, Any]:
    """Estimate the ATE of ``treatment_column`` on ``outcome_column`` by
    stabilized IPTW. All frames are sample-keyed (one row per subject-time).

    ``reference_level`` / ``treated_level`` name the two levels of a binary
    exposure; when the column holds further levels (e.g. "Unknown") only the
    rows of the two named levels enter the analysis, and the result says how
    many were left out.

    Longitudinal tables: pass ``subject_column`` and provide one row per
    subject-time; the outcome stage is then a GEE clustered by subject
    (a pooled single-PS marginal model -- the per-timepoint cumulative-MSM
    refinement is not applied in this version and the pooling assumption is
    disclosed in ``assumptions``).
    """
    import statsmodels.api as sm

    from app.services.sklearn_compat import logistic_regression

    meta = metadata_df.copy()
    for col, name in ((treatment_column, "treatment_column"),
                      (outcome_column, "outcome_column")):
        if col not in meta.columns:
            raise ValueError(f"{name} '{col}' not found in metadata")
    if subject_column is not None and subject_column not in meta.columns:
        raise ValueError(f"subject_column '{subject_column}' not found in metadata")

    a_full, ref_level, treated_level = _treatment_encode(meta[treatment_column],
                                                         reference_level, treated_level)
    n_other_levels = int(meta[treatment_column].notna().sum() - a_full.notna().sum())
    y_full = pd.to_numeric(meta[outcome_column], errors="coerce")
    if y_full.notna().sum() == 0:
        # "only 0 complete samples" sent users looking for missing values
        numeric = [c for c in meta.columns if c not in (treatment_column, outcome_column)
                   and pd.to_numeric(meta[c], errors="coerce").notna().sum() > 0]
        raise ValueError(
            f"outcome_column '{outcome_column}' is not numeric (values such as "
            f"{', '.join(str(v) for v in meta[outcome_column].dropna().unique()[:3])}): the causal "
            "effect is a difference in the mean of a numeric outcome between treatment groups. Pass a "
            f"numeric outcome_column (numeric metadata columns: {', '.join(numeric) or 'none'}).")
    design = _design_matrix(meta, exclude=[treatment_column, outcome_column],
                            covariate_columns=covariate_columns)
    common = design.index.intersection(a_full.dropna().index).intersection(
        y_full.dropna().index)
    if len(common) < 20:
        raise ValueError(
            f"only {len(common)} complete samples; IPTW needs a reasonable "
            "sample for the propensity model (>=20, more recommended)"
        )
    design = design.loc[common]
    a = a_full.loc[common].astype(int)
    y = y_full.loc[common].astype(float)
    subject = (meta.loc[common, subject_column] if subject_column else None)

    # ── propensity scores ────────────────────────────────────────
    # L2 at C = 1 is the library default; spelled through the adapter because
    # scikit-learn deprecated the `C` keyword in 1.10.
    ps_model = logistic_regression(solver="lbfgs", regularization="l2", C=1.0, max_iter=2000)
    ps_model.fit(design.values, a.values)
    ps = ps_model.predict_proba(design.values)[:, 1]  # P(A=1 | X)
    p_treat = float(a.mean())

    # stabilized inverse-probability weights
    sw = np.where(a.values == 1, p_treat / np.clip(ps, 1e-6, 1),
                  (1 - p_treat) / np.clip(1 - ps, 1e-6, 1))
    q_hi = float(np.quantile(sw, weight_truncate_quantile))
    q_lo = float(np.quantile(sw, 1 - weight_truncate_quantile))
    n_truncated = int(((sw > q_hi) | (sw < q_lo)).sum())
    sw = np.clip(sw, q_lo, q_hi)

    # ── outcome stage: weighted MSM ───────────────────────────────
    X_out = sm.add_constant(a.values.astype(float))
    if subject is not None:
        # Weighted OLS with SUBJECT-CLUSTERED sandwich SEs. GEE's var_weights
        # are inverse-variance weights, not sampling weights -- using them
        # for IPTW biased the estimate (~+0.5 on tau=2 in the planted test);
        # WLS keeps the point estimate identical to the cross-sectional path
        # while the cluster correction widens SEs for repeated measures.
        subj_codes = pd.factorize(subject.values)[0]
        fit = sm.WLS(y.values, X_out, weights=sw).fit(
            cov_type="cluster", cov_kwds={"groups": subj_codes})
        note = ("outcome stage: weighted least squares with subject-clustered "
                f"sandwich SEs ('{subject_column}'); pooled single-PS marginal "
                "model (per-timepoint cumulative MSM refinement not applied)")
    else:
        fit = sm.WLS(y.values, X_out, weights=sw).fit(cov_type="HC1")
        note = "outcome stage: weighted least squares with robust (HC1) SE"
    ate = float(fit.params[1])
    se = float(fit.bse[1])
    ci = [float(c) for c in fit.conf_int()[1]]
    p_value = float(fit.pvalues[1])

    # ── diagnostics ───────────────────────────────────────────────
    balance = _balance_table(design, a.values, sw)
    ess_overall = float(sw.sum() ** 2 / np.square(sw).sum())
    ess_by = {
        str(k): float(sw[a.values == v].sum() ** 2 /
                      np.square(sw[a.values == v]).sum())
        for k, v in ((ref_level, 0), (treated_level, 1))
    }
    near_violation = int(((ps < 0.05) | (ps > 0.95)).sum())

    ps_hist = {
        "treated": np.histogram(ps[a.values == 1], bins=20, range=(0, 1))[0].tolist(),
        "reference": np.histogram(ps[a.values == 0], bins=20, range=(0, 1))[0].tolist(),
        "bin_edges": np.linspace(0, 1, 21).round(3).tolist(),
    }

    assumptions = list(_ASSUMPTIONS)
    if n_other_levels:
        assumptions.append(
            f"{n_other_levels} sample(s) whose '{treatment_column}' is neither {ref_level} nor "
            f"{treated_level} were left out: the estimate compares the two named levels only."
        )
    if subject is not None:
        assumptions.append(
            "Longitudinal pooling: propensity weights come from a single "
            "pooled model rather than time-stratified cumulative MSM weights."
        )
    if near_violation:
        assumptions.append(
            f"Positivity warning: {near_violation} sample(s) have a "
            "propensity score below 0.05 or above 0.95."
        )

    fig = _plots(balance, ps_hist, treated_level, ref_level)

    return {
        "estimate": {
            "estimand": "ATE (average treatment effect)",
            "treated_level": treated_level,
            "reference_level": ref_level,
            "ate": ate, "se": se, "ci95": ci, "pvalue": p_value,
            "outcome_model_note": note,
        },
        "weights": {
            "n": int(len(common)),
            "n_excluded_other_levels": n_other_levels,
            "levels_in_column": sorted(str(v) for v in meta[treatment_column].dropna().unique()),
            "stabilized": True,
            "truncated_at_quantile": weight_truncate_quantile,
            "n_truncated": n_truncated,
            "ess_overall": ess_overall,
            "ess_by_arm": ess_by,
            "quantiles": {q: float(np.quantile(sw, q))
                          for q in (0.0, 0.25, 0.5, 0.75, 1.0)},
        },
        "balance_table": balance,
        "ps_overlap": ps_hist,
        "plot_data": fig,
        "assumptions": assumptions,
        "method": ("stabilized IPTW + weighted MSM outcome stage "
                   "(GEE if subject_column, else WLS/HC1)"),
    }


def _balance_table(design: pd.DataFrame, a: np.ndarray,
                   sw: np.ndarray) -> List[Dict[str, Any]]:
    """Standardized mean differences per confounder, before and after IPTW."""
    rows = []
    t, c = a == 1, a == 0
    for col in design.columns:
        x = design[col].values.astype(float)
        denom = np.sqrt((x[t].var() + x[c].var()) / 2) or 1.0
        smd_before = (x[t].mean() - x[c].mean()) / denom
        w_t, w_c = sw[t], sw[c]
        mean_w_t = np.average(x[t], weights=w_t)
        mean_w_c = np.average(x[c], weights=w_c)
        smd_after = (mean_w_t - mean_w_c) / denom
        rows.append({
            "covariate": col,
            "smd_before": float(smd_before),
            "smd_after": float(smd_after),
            "balanced_after": bool(abs(smd_after) < 0.1),
        })
    rows.sort(key=lambda d: -abs(d["smd_before"]))
    return rows


def _plots(balance: List[Dict[str, Any]], ps_hist: Dict[str, Any],
           treated_level: str, ref_level: str):
    """Love plot (SMD before/after) + PS overlap histogram."""
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    fig = make_subplots(rows=1, cols=2,
                        subplot_titles=("Covariate balance (SMD)",
                                        f"Propensity overlap ({ref_level} vs {treated_level})"))
    names = [b["covariate"] for b in balance][::-1]
    fig.add_trace(go.Bar(
        y=names,
        x=[abs(b["smd_before"]) for b in balance][::-1],
        orientation="h", name="before IPTW",
        marker_color="#E15759"), row=1, col=1)
    fig.add_trace(go.Bar(
        y=names,
        x=[abs(b["smd_after"]) for b in balance][::-1],
        orientation="h", name="after IPTW",
        marker_color="#4E79A7"), row=1, col=1)
    fig.add_vline(x=0.1, line_dash="dash", row=1, col=1)

    edges = ps_hist["bin_edges"]
    centers = [(edges[i] + edges[i + 1]) / 2 for i in range(len(edges) - 1)]
    fig.add_trace(go.Bar(
        x=centers, y=ps_hist["reference"],
        name=ref_level, marker_color="#4E79A7", opacity=0.6), row=1, col=2)
    fig.add_trace(go.Bar(
        x=centers, y=ps_hist["treated"],
        name=treated_level, marker_color="#E15759", opacity=0.6), row=1, col=2)
    fig.update_layout(barmode="overlay", template="plotly_white",
                      title="IPTW diagnostics")
    return fig
