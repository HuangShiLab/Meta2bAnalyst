"""Bidirectional mediation analysis across omics layers.

Platform-general version of the oral -> gut -> metabolite mediation screen in
Zhang et al. 2026 (Microbiome, doi:10.1186/s40168-026-02405-w):

1. Prescreen feature triplets (exposure X, mediator M, outcome Y) by Spearman
   correlations on all three pairs (p < screen_threshold).
2. For each triplet, test BOTH orderings (X -> M -> Y and M -> X -> Y):
   mediator model  M ~ X + covariates
   outcome model   Y ~ X + M + covariates
   indirect effect a*b with nonparametric bootstrap CI (default 500 resamples).
3. BH FDR across all tested triplet-direction combinations.
4. Direction counts (e.g. 41 forward vs 7 reverse in the reference paper) are
   themselves a headline result and reported first-class.

Interpretation boundary (same wording as the reference paper): with
cross-sectional data these are "associations consistent with a given ordering",
not evidence of causal directionality. This text is included in the output so
reports inherit it.

Implementation note: pure Python (numpy/statsmodels-free OLS via lstsq) so the
module runs without the R `mediation` package; bootstrap is nonparametric
percentile, matching the paper's approach.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from scipy import stats as sstats

logger = logging.getLogger(__name__)

_MAX_BOOT = 5000


def _ols_coefs(design: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Least-squares coefficients; design must include an intercept column."""
    coefs, *_ = np.linalg.lstsq(design, y, rcond=None)
    return coefs


def _indirect_effect(
    x: np.ndarray, m: np.ndarray, y: np.ndarray, covar: Optional[np.ndarray]
) -> float:
    """a*b product for X -> M -> Y (designs include intercept + covariates)."""
    n = len(y)
    base = [np.ones(n)]
    if covar is not None:
        base += [covar[:, j] for j in range(covar.shape[1])]
    # mediator model: M ~ X + C
    dm = np.column_stack(base + [x])
    a = _ols_coefs(dm, m)[-1]
    # outcome model: Y ~ X + M + C  -> b is coef of M, c' coef of X
    dy = np.column_stack(base + [x, m])
    coefs = _ols_coefs(dy, y)
    b = coefs[-1]
    return float(a * b)


def _encode_outcome(y: pd.Series) -> np.ndarray:
    """Numeric outcome as-is; two-level categorical -> 0/1 (disclosed)."""
    if pd.api.types.is_numeric_dtype(y):
        return y.astype(float).values
    levels = sorted(y.astype(str).unique())
    if len(levels) != 2:
        raise ValueError(
            f"outcome column must be numeric or two-level, found {levels}"
        )
    return (y.astype(str) == levels[1]).astype(float).values


def _build_covariates(
    metadata_df: pd.DataFrame, samples: pd.Index, covariates: Optional[List[str]]
) -> Optional[np.ndarray]:
    if not covariates:
        return None
    cols = []
    for c in covariates:
        if c not in metadata_df.columns:
            logger.warning(f"covariate '{c}' not in metadata; skipped")
            continue
        s = metadata_df.loc[samples, c]
        if pd.api.types.is_numeric_dtype(s):
            cols.append(s.astype(float).fillna(s.astype(float).median()).values)
        else:
            dummies = pd.get_dummies(s.astype(str), drop_first=True)
            cols.extend(dummies[c2].astype(float).values for c2 in dummies.columns)
    return np.column_stack(cols) if cols else None


def run_bidirectional_mediation(
    df: pd.DataFrame,
    df2: pd.DataFrame,
    metadata_df: pd.DataFrame,
    outcome_column: str,
    covariates: Optional[List[str]] = None,
    screen_threshold: float = 0.05,
    n_bootstrap: int = 500,
    fdr_threshold: float = 0.05,
    max_triplets: int = 50,
    top_n_plot: int = 20,
    random_state: int = 42,
) -> Dict[str, Any]:
    """Run the bidirectional mediation screen.

    Parameters
    ----------
    df, df2 : pd.DataFrame
        Feature tables (features x samples) for the exposure and mediator
        layers (microbiome and metabolome in the standard configuration).
    outcome_column : str
        Metadata column as outcome Y (numeric, or two-level categorical).
    """
    if df2 is None:
        raise ValueError(
            "bidirectional_mediation needs two omics layers (microbiome + metabolome)"
        )
    if outcome_column not in metadata_df.columns:
        raise ValueError(f"outcome column '{outcome_column}' not in metadata")

    common = df.columns.intersection(df2.columns).intersection(metadata_df.index)
    if len(common) < 10:
        raise ValueError(
            f"mediation needs >=10 samples shared by both layers and metadata; got {len(common)}"
        )
    for label, table in (("microbiome", df), ("metabolome", df2)):
        n_dup = int(table.index.duplicated().sum())
        if n_dup:
            raise ValueError(
                f"bidirectional_mediation needs unique feature names; the {label} table has "
                f"{n_dup} duplicated name(s) (e.g. {table.index[table.index.duplicated()][0]!r})"
            )
    x_tab = df[common].astype(float)
    m_tab = df2[common].astype(float)
    y_raw = metadata_df.loc[common, outcome_column]
    valid = y_raw.notna()
    x_tab, m_tab, y_raw = x_tab.loc[:, valid], m_tab.loc[:, valid], y_raw[valid]
    y = _encode_outcome(y_raw)
    covar = _build_covariates(metadata_df, x_tab.columns, covariates)

    n_boot = max(100, min(int(n_bootstrap), _MAX_BOOT))

    # ── 1. Spearman prescreen ────────────────────────────────────────
    def _screen_pair(a: np.ndarray, b: np.ndarray):
        rho, p = sstats.spearmanr(a, b)
        return float(rho), float(p)

    triplets: List[Dict[str, Any]] = []
    y_centered = y - y.mean()
    for xf in x_tab.index:
        xv = x_tab.loc[xf].values
        if np.std(xv) == 0:
            continue
        rho_xy, p_xy = _screen_pair(xv, y)
        if p_xy >= screen_threshold:
            continue
        for mf in m_tab.index:
            mv = m_tab.loc[mf].values
            if np.std(mv) == 0:
                continue
            rho_my, p_my = _screen_pair(mv, y)
            if p_my >= screen_threshold:
                continue
            rho_xm, p_xm = _screen_pair(xv, mv)
            if p_xm >= screen_threshold:
                continue
            triplets.append({
                "x": xf, "m": mf,
                "score": min(abs(rho_xy), abs(rho_my), abs(rho_xm)),
            })
    triplets.sort(key=lambda t: -t["score"])
    n_screened = len(triplets)
    triplets = triplets[:max_triplets]
    if not triplets:
        raise ValueError(
            f"no feature triplet passed the Spearman prescreen "
            f"(p<{screen_threshold} on all three pairs)"
        )

    # ── 2. Bootstrap both directions ─────────────────────────────────
    rng = np.random.default_rng(random_state)
    n = len(y)
    rows: List[Dict[str, Any]] = []
    for t in triplets:
        xv = x_tab.loc[t["x"]].values
        mv = m_tab.loc[t["m"]].values
        for direction, (expo, med, ename, mname) in {
            "forward": (xv, mv, t["x"], t["m"]),
            "reverse": (mv, xv, t["m"], t["x"]),
        }.items():
            ab = _indirect_effect(expo, med, y, covar)
            boots = np.empty(n_boot)
            for b_i in range(n_boot):
                idx = rng.integers(0, n, n)
                try:
                    boots[b_i] = _indirect_effect(
                        expo[idx], med[idx], y[idx],
                        covar[idx] if covar is not None else None,
                    )
                except np.linalg.LinAlgError:
                    boots[b_i] = np.nan
            boots = boots[~np.isnan(boots)]
            if len(boots) < n_boot * 0.8:
                continue
            ci_lo, ci_hi = np.percentile(boots, [2.5, 97.5])
            frac_neg = float((boots <= 0).mean())
            frac_pos = float((boots >= 0).mean())
            p_boot = min(1.0, 2 * min(frac_neg, frac_pos))
            rows.append({
                "exposure": ename,
                "mediator": mname,
                "direction": direction,
                "indirect_effect": ab,
                "ci_low": float(ci_lo),
                "ci_high": float(ci_hi),
                "p_boot": p_boot,
            })

    if not rows:
        raise ValueError("bootstrap failed for all screened triplets")

    result_df = pd.DataFrame(rows)
    # BH FDR
    pvals = result_df["p_boot"].values
    order = np.argsort(pvals)
    ranked = pvals[order]
    m = len(ranked)
    qvals = ranked * m / (np.arange(m) + 1)
    qvals = np.minimum.accumulate(qvals[::-1])[::-1]
    padj = np.empty(m)
    padj[order] = np.clip(qvals, 0, 1)
    result_df["padj"] = padj
    result_df["significant"] = (result_df["padj"] < fdr_threshold) & (
        (result_df["ci_low"] > 0) | (result_df["ci_high"] < 0)
    )
    result_df = result_df.sort_values("padj")

    sig = result_df[result_df["significant"]]
    counts = sig["direction"].value_counts().to_dict()
    n_forward = int(counts.get("forward", 0))
    n_reverse = int(counts.get("reverse", 0))

    # ── 3. Sankey of top forward mediations ──────────────────────────
    fig = go.Figure()
    plot_df = sig[sig["direction"] == "forward"].head(top_n_plot)
    if not plot_df.empty:
        x_nodes = list(dict.fromkeys(plot_df["exposure"]))
        m_nodes = list(dict.fromkeys(plot_df["mediator"]))
        labels = x_nodes + m_nodes + [outcome_column]
        idx = {lab: i for i, lab in enumerate(labels)}
        off_m = len(x_nodes)
        fig = go.Figure(go.Sankey(
            node=dict(label=labels, pad=12, thickness=16),
            link=dict(
                source=[idx[r.exposure] for r in plot_df.itertuples()]
                       + [idx[r.mediator] for r in plot_df.itertuples()],
                target=[idx[r.mediator] for r in plot_df.itertuples()]
                       + [len(labels) - 1] * len(plot_df),
                value=[abs(r.indirect_effect) for r in plot_df.itertuples()] * 2,
            ),
        ))
        fig.update_layout(
            title=f"Significant mediation paths ({len(plot_df)} of {n_forward} forward)",
            template="plotly_white",
        )

    return {
        "mediation_table": result_df,
        "significant_table": sig,
        "sankey_plot": fig,
        "statistics": {
            "method": "bidirectional mediation (a*b product, nonparametric bootstrap)",
            "outcome_column": outcome_column,
            "n_samples": n,
            "n_triplets_screened": n_screened,
            "n_triplets_tested": len(triplets),
            "n_significant_forward": n_forward,
            "n_significant_reverse": n_reverse,
            "direction_ratio": (
                round(n_forward / n_reverse, 2) if n_reverse else None
            ),
            "n_bootstrap": n_boot,
            "fdr_threshold": fdr_threshold,
            "covariates": covariates or [],
            "interpretation": (
                "Cross-sectional data: these are associations consistent with "
                "a given ordering, not evidence of causal directionality."
            ),
        },
    }
