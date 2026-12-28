"""Differential PREVALENCE analysis (DiPPER-style, pure Python).

Differential ABUNDURE asks "how much"; differential PREVALENCE asks
"detected vs not-detected" -- the group difference in presence/absence
patterns that MaAsLin-3's IBDMDB replication attributed to 77% of
associations (Nickols 2026). Pelto et al. 2026 (DiPPER, Bioconductor
devel) is the reference implementation; the container does not carry that
package, so this is a conjugate beta-binomial Bayesian version with the
Jeffreys prior: per group, prevalence ~ Beta(k + 1/2, n - k + 1/2); the
posterior of the between-group difference is summarized by Monte Carlo
draws (median, 95% credible interval, P(diff > 0)).

Provenance disclosure is mandatory: this is NOT the R DiPPER package and
carries no covariate adjustment or random effects (v1); it is the
standard conjugate analysis of two binomial samples.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

#: Null calibration of record (docs/validation/null_calibration.md, design A): the per-feature
#: values are posterior tail probabilities under a Jeffreys prior, calibrated at 0.05 but not
#: uniform over the whole range. The run is repeated by the paper's scripts/null_calibration.py.
CALIBRATION_NOTE = (
    "Calibration note: the per-feature values are posterior tail probabilities from a "
    "Jeffreys-prior beta-binomial, not frequentist P values. In 200 null replicates of 30 features "
    "(20 + 20 samples, equal prevalence) 4.9% of features fell below 0.05 (calibrated at that level), "
    "while the distribution of the probabilities departs from uniform (KS D = 0.10); the q values inherit this."
)

_PROVENANCE = (
    "Differential prevalence v1: conjugate beta-binomial posterior "
    "(Jeffreys Beta(0.5, 0.5) prior) per group, Monte-Carlo posterior of the "
    "between-group difference (deterministic seed). Pure-Python "
    "DiPPER-STYLE analysis -- NOT the R DiPPER package; no covariate "
    "adjustment or random effects in v1."
)


def run_differential_prevalence(
    df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_column: Optional[str] = None,
    presence_threshold: float = 0.0,
    n_draws: int = 20000,
    fdr_alpha: float = 0.05,
    random_state: int = 42,
    case_group: Optional[str] = None,
    reference_group: Optional[str] = None,
) -> Dict[str, Any]:
    """Presence/absence group comparison for every feature.

    ``df`` is the session-standard features x samples table; presence is
    abundance > ``presence_threshold`` (0 = any nonzero signal).  When the
    grouping column holds more than two levels, ``case_group`` and
    ``reference_group`` name the two to compare.
    """
    if df is None or getattr(df, "empty", False):
        raise ValueError("differential_prevalence needs a feature table")
    if metadata_df is None or metadata_df.empty:
        raise ValueError("differential_prevalence needs metadata with a "
                         "two-level grouping column")

    if not group_column or group_column not in metadata_df.columns:
        raise ValueError(
            f"differential_prevalence: group_column "
            f"'{group_column}' not found in metadata (available: "
            f"{list(metadata_df.columns)})")

    common = df.columns.intersection(metadata_df.index)
    if len(common) < 8:
        raise ValueError(
            f"too few samples shared between table and metadata "
            f"({len(common)}) for a prevalence comparison")

    meta = metadata_df.loc[common, group_column].dropna()
    levels = sorted(str(v) for v in meta.unique())
    if len(levels) != 2:
        named = {str(g) for g in (case_group, reference_group) if g is not None}
        if len(named) == 2 and named <= set(levels):
            meta = meta[meta.astype(str).isin(named)]
            levels = sorted(named)
        else:
            raise ValueError(
                f"differential_prevalence needs exactly 2 group levels, got "
                f"{levels}; pass case_group and reference_group to compare two of them")

    g1_samples = [s for s in meta.index if str(meta[s]) == levels[0]]
    g2_samples = [s for s in meta.index if str(meta[s]) == levels[1]]
    if min(len(g1_samples), len(g2_samples)) < 4:
        raise ValueError(
            f"both groups need >= 4 samples for a prevalence comparison "
            f"({levels[0]}: {len(g1_samples)}, {levels[1]}: {len(g2_samples)})")

    presence = (df[list(common)] > presence_threshold)
    n1, n2 = len(g1_samples), len(g2_samples)

    rng = np.random.default_rng(random_state)
    rows = []
    n_all_absent = 0
    for feature, row in presence.iterrows():
        k1 = int(row[g1_samples].sum())
        k2 = int(row[g2_samples].sum())
        if k1 + k2 == 0:
            n_all_absent += 1
            continue
        # conjugate posteriors: Beta(k+0.5, n-k+0.5)
        d1 = rng.beta(k1 + 0.5, n1 - k1 + 0.5, n_draws)
        d2 = rng.beta(k2 + 0.5, n2 - k2 + 0.5, n_draws)
        diff = d1 - d2                       # levels[0] - levels[1]
        lo, med, hi = np.percentile(diff, [2.5, 50, 97.5])
        p_gt = float((diff > 0).mean())
        p_two = 2 * min(p_gt, 1 - p_gt)
        rows.append({
            "feature": str(feature),
            f"prevalence_{levels[0]}": round(k1 / n1, 3),
            f"prevalence_{levels[1]}": round(k2 / n2, 3),
            "diff": round(float(med), 3),
            "ci95_low": round(float(lo), 3),
            "ci95_high": round(float(hi), 3),
            "p_two_sided": round(p_two, 5),
            "higher_in": levels[0] if med > 0 else levels[1],
        })

    if not rows:
        raise ValueError("no feature is present in any sample under the "
                         "presence threshold")

    # BH-FDR over the two-sided tail probabilities
    rows.sort(key=lambda r: r["p_two_sided"])
    m = len(rows)
    prev = 1.0
    for rank in range(m, 0, -1):
        r = rows[rank - 1]
        prev = min(prev, r["p_two_sided"] * m / rank)
        r["qvalue"] = round(min(prev, 1.0), 5)
        r["significant"] = bool(r["qvalue"] < fdr_alpha
                                and (r["ci95_low"] > 0 or r["ci95_high"] < 0))
    # stable presentation: significant first, then by |diff|
    rows.sort(key=lambda r: (not r["significant"], -abs(r["diff"])))

    n_sig = sum(1 for r in rows if r["significant"])
    top = rows[:25]
    plot = {
        "data": [{
            "type": "bar",
            "x": [r["feature"] for r in top],
            "y": [r["diff"] for r in top],
            "marker": {"color": ["#d62728" if r["significant"] else "#7f7f7f"
                                 for r in top]},
            "error_y": {
                "type": "data",
                "symmetric": False,
                "array": [r["ci95_high"] - r["diff"] for r in top],
                "arrayminus": [r["diff"] - r["ci95_low"] for r in top],
            },
        }],
        "layout": {
            "title": f"Posterior prevalence difference "
                     f"({levels[0]} − {levels[1]}), 95% CrI",
            "xaxis": {"title": "feature", "tickangle": -45},
            "yaxis": {"title": "posterior median difference"},
            "margin": {"b": 140},
        },
    }
    return {
        "table": rows,
        "n_features_tested": len(rows),
        "n_significant": n_sig,
        "n_excluded_absent": n_all_absent,
        "groups": {"levels": levels,
                   "n_samples": {levels[0]: n1, levels[1]: n2}},
        "presence_threshold": presence_threshold,
        "method": "conjugate beta-binomial (Jeffreys prior) + MC posterior difference",
        "provenance": _PROVENANCE,
        "plot_data": plot,
        "statistics": {
            "n_features_tested": len(rows),
            "n_significant": n_sig,
            "prevalence_difference_test": "beta-binomial CrI excludes 0 at "
                                          f"q<{fdr_alpha} (BH-FDR)",
            # shown by the interface as a calibration note (EngineNotice); the numbers are the
            # platform's null-calibration run of record, docs/validation/null_calibration.md
            "calibration_note": CALIBRATION_NOTE,
        },
    }
