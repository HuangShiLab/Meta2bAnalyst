"""Microbial dysbiosis index (MD-index).

Per-sample log-ratio of the total abundance of case-enriched features to
case-depleted features, as used in Gao et al. 2026 (Nat Commun,
doi:10.1038/s41467-026-74917-w) and originally Gevers et al. 2014:

    MD-index_i = log( sum_abundance(increased features, sample i)
                      / sum_abundance(decreased features, sample i) )

Enriched/depleted sets are defined by a two-group Mann-Whitney screen
(p < threshold) on the same dataset — so the index is descriptive of the
cohort it was trained on and must not be compared across cohorts without
re-deriving the feature sets.

NOT to be confused with the platform's `dmi` module (Degree of Microbial
Individuality, a longitudinal per-taxon specificity metric).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from scipy.stats import mannwhitneyu

from app.services.multiomics_common import merged_table_note

logger = logging.getLogger(__name__)


def run_dysbiosis_index(
    df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_column: str,
    case_group: Optional[str] = None,
    reference_group: Optional[str] = None,
    pvalue_threshold: float = 0.05,
    min_prevalence: float = 0.1,
) -> Dict[str, Any]:
    """Compute the MD-index for every sample and compare it between groups.

    Parameters
    ----------
    df : pd.DataFrame
        Feature table (features x samples); counts or relative abundance.
    metadata_df : pd.DataFrame
        Sample metadata indexed by sample ID.
    group_column : str
        Two-level grouping variable (e.g. disease status).
    case_group / reference_group : str, optional
        Level treated as case / reference. Defaults: reference = first sorted
        level, case = the other.
    pvalue_threshold : float
        Mann-Whitney screen threshold defining enriched/depleted features.
    min_prevalence : float
        Features present in fewer samples than this fraction are ignored.
    """
    if metadata_df is None or group_column not in metadata_df.columns:
        raise ValueError(f"metadata must contain group column '{group_column}'")

    common = df.columns.intersection(metadata_df.index)
    if len(common) < 4:
        raise ValueError("too few samples shared between table and metadata")
    table = df[common].astype(float)
    groups = metadata_df.loc[common, group_column]
    # a sample with no group label belongs to neither group; it used to become
    # a group of its own called "nan"
    unlabelled = groups.isna()
    n_unlabelled = int(unlabelled.sum())
    if n_unlabelled:
        table, groups = table.loc[:, ~unlabelled], groups[~unlabelled]
        common = groups.index
    groups = groups.astype(str)

    levels = sorted(groups.unique())
    if len(levels) != 2:
        # a multi-level column: an explicit case/reference pair names the two
        # levels to compare (the saliva/urine demo's Group has five grades)
        named = {str(g) for g in (case_group, reference_group) if g is not None}
        if len(named) == 2 and named <= set(levels):
            keep = groups.isin(named)
            table, groups = table.loc[:, keep], groups[keep]
            common = list(groups.index)                 # the per-sample rows below
            levels = sorted(named)
        else:
            raise ValueError(
                f"MD-index needs exactly 2 groups in '{group_column}', found {levels}; pass "
                "case_group and reference_group to compare two of them"
            )
    # Group-level resolution: explicit labels win; otherwise a reference-like
    # level name (control/healthy/...) is preferred as reference, falling back
    # to the alphabetically first level.
    _REF_HINTS = ("control", "healthy", "normal", "hc", "baseline", "neg")
    if case_group in levels and reference_group in levels:
        case, ref = case_group, reference_group
    elif case_group in levels:
        case = case_group
        ref = [l for l in levels if l != case][0]
    elif reference_group in levels:
        ref = reference_group
        case = [l for l in levels if l != ref][0]
    else:
        ref = next(
            (l for l in levels if any(h in l.lower() for h in _REF_HINTS)),
            levels[0],
        )
        case = [l for l in levels if l != ref][0]

    case_mask = groups == case
    ref_mask = groups == ref
    n_case, n_ref = int(case_mask.sum()), int(ref_mask.sum())
    if n_case < 2 or n_ref < 2:
        raise ValueError(f"need >=2 samples per group (case={n_case}, ref={n_ref})")

    # Prevalence filter across all samples
    prevalence = (table > 0).sum(axis=1) / table.shape[1]
    table = table.loc[prevalence >= min_prevalence]
    if table.empty:
        raise ValueError("no features pass the prevalence filter")

    # Mann-Whitney screen -> enriched / depleted sets
    case_vals = table.loc[:, case_mask]
    ref_vals = table.loc[:, ref_mask]
    increased, depleted = [], []
    screen_rows = []
    for feature in table.index:
        x = case_vals.loc[feature].values
        y = ref_vals.loc[feature].values
        try:
            _, p = mannwhitneyu(x, y, alternative="two-sided")
        except ValueError:
            continue
        case_med, ref_med = float(np.median(x)), float(np.median(y))
        screen_rows.append({"feature": feature, "pvalue": float(p),
                            "case_median": case_med, "ref_median": ref_med})
        if p < pvalue_threshold:
            (increased if case_med > ref_med else depleted).append(feature)
    screen_df = pd.DataFrame(screen_rows)

    if not increased or not depleted:
        merged = merged_table_note(df)
        raise ValueError(
            f"screen found increased={len(increased)}, depleted={len(depleted)} "
            f"features at p<{pvalue_threshold}; MD-index needs both sets — "
            "loosen pvalue_threshold or check group separation"
            + (". " + merged if merged else "")
        )

    # Relative abundance within each sample, then log-ratio index
    rel = table.div(table.sum(axis=0).replace(0, np.nan), axis=1).fillna(0.0)
    inc_sum = rel.loc[increased].sum(axis=0)
    dec_sum = rel.loc[depleted].sum(axis=0)
    eps = 1e-6
    md_index = np.log((inc_sum + eps) / (dec_sum + eps))

    index_df = pd.DataFrame({
        "sample_id": common,
        "md_index": md_index.values,
        group_column: groups.values,
    })

    # Group comparison of the index itself
    stat, p_index = mannwhitneyu(
        md_index[case_mask].values, md_index[ref_mask].values,
        alternative="two-sided",
    )

    fig = go.Figure()
    for level, color in [(ref, "#4E79A7"), (case, "#E15759")]:
        vals = md_index[groups == level]
        fig.add_trace(go.Box(
            y=vals, name=level, boxpoints="all", jitter=0.4, pointpos=0,
            marker=dict(color=color, size=6, opacity=0.7),
        ))
    fig.update_layout(
        title=f"Microbial Dysbiosis Index ({case} vs {ref})",
        yaxis_title="MD-index (log ratio)",
        template="plotly_white", showlegend=False,
    )

    statistics = {
        "method": "MD-index (log ratio of case-enriched to case-depleted abundance)",
        "case_group": case,
        "reference_group": ref,
        "n_case": n_case,
        "n_reference": n_ref,
        "n_features_screened": int(len(screen_df)),
        "n_increased": len(increased),
        "n_depleted": len(depleted),
        "increased_features": increased[:50],
        "depleted_features": depleted[:50],
        "md_index_case_median": float(md_index[case_mask].median()),
        "md_index_reference_median": float(md_index[ref_mask].median()),
        "mannwhitney_pvalue": float(p_index),
        "screen_threshold": pvalue_threshold,
        "note": "Feature sets are derived from this dataset; the index is "
                "cohort-relative and not comparable across studies without "
                "re-deriving the sets.",
    }
    if n_unlabelled:
        statistics["n_without_group_label"] = n_unlabelled
    if merged_table_note(df):
        statistics["warning"] = merged_table_note(df)
    return {
        "index_table": index_df,
        "plot_data": fig,
        "screen_table": screen_df,
        "statistics": statistics,
    }
