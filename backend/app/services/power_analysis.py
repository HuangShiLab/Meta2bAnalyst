"""Sample-size / power analysis for two-group design (Gao 2026 RCT
teaching support).

Two modes:
- design mode: effect size (Cohen's d) + alpha + target power -> required
  n per group (statsmodels TTestIndPower);
- pilot mode: an uploaded table + a grouping column + a target variable ->
  observed Cohen's d, then the design-mode numbers, so students see how
  their pilot data translates into a required cohort size.

Provenance: two-sample t-test framework (zt-based); proportions/power for
other tests are out of scope v1.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

import numpy as np
import pandas as pd

_PROVENANCE = (
    "Power analysis v1: two-sample t-test (two-sided, equal groups, "
    "zt approximation via statsmodels TTestIndPower). Cohen's d from pilot "
    "data uses pooled-SD standardization. Other test families "
    "(proportions, ANOVA, survival) are out of scope v1."
)


def run_power_analysis(
    effect_size: Optional[float] = None,
    alpha: float = 0.05,
    target_power: float = 0.8,
    n_per_group: Optional[int] = None,
    pilot_df: Optional[pd.DataFrame] = None,
    pilot_target_column: Optional[str] = None,
    pilot_group_column: Optional[str] = None,
    pilot_groups: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Compute required n (given d) or achieved power (given n); optionally
    derive d from pilot data (pilot_df: samples x columns incl. target+group
    or features x samples + separate handling is the caller's job)."""
    from statsmodels.stats.power import TTestIndPower

    analysis = TTestIndPower()
    derived_from_pilot = False

    if pilot_df is not None and pilot_target_column and pilot_group_column:
        if pilot_target_column not in pilot_df.columns:
            raise ValueError(
                f"power_analysis: pilot target column "
                f"'{pilot_target_column}' not found "
                f"(available: {list(pilot_df.columns)})")
        if pilot_group_column not in pilot_df.columns:
            raise ValueError(
                f"power_analysis: pilot group column "
                f"'{pilot_group_column}' not found")
        shown_values = [str(v) for v in pilot_df[pilot_target_column].dropna().unique()[:3]]
        pilot_df = pilot_df.copy()
        pilot_df[pilot_target_column] = pd.to_numeric(pilot_df[pilot_target_column], errors="coerce")
        if pilot_df[pilot_target_column].notna().sum() == 0:
            # "could not convert string to float: 'No'" was the whole message
            numeric = [c for c in pilot_df.columns if c not in (pilot_group_column, pilot_target_column)
                       and pd.to_numeric(pilot_df[c], errors="coerce").notna().sum() > 0]
            raise ValueError(
                f"power_analysis: pilot target column '{pilot_target_column}' is not numeric (values such "
                f"as {', '.join(shown_values)}); the "
                "pilot effect size is a difference in means. Pass a numeric pilot_target_column (numeric "
                f"metadata columns: {', '.join(numeric) or 'none'}).")
        grouped = pilot_df.dropna(
            subset=[pilot_target_column, pilot_group_column]).groupby(
            pilot_group_column)[pilot_target_column]
        levels = sorted(grouped.groups)
        if len(levels) > 2 and pilot_groups and set(map(str, pilot_groups)) <= set(levels):
            # a multi-level column: the named pair selects the two to compare
            levels = sorted(map(str, pilot_groups))
        if len(levels) != 2:
            raise ValueError(
                f"power_analysis pilot needs exactly 2 group levels, got "
                f"{levels}; pass case_group and reference_group to compare two of them")
        a = grouped.get_group(levels[0]).astype(float).values
        b = grouped.get_group(levels[1]).astype(float).values
        if min(len(a), len(b)) < 3:
            raise ValueError("pilot groups need >= 3 observations each")
        pooled_sd = np.sqrt(
            ((len(a) - 1) * a.std(ddof=1) ** 2 +
             (len(b) - 1) * b.std(ddof=1) ** 2) / (len(a) + len(b) - 2))
        if pooled_sd == 0:
            raise ValueError(
                "pilot groups have zero pooled variance; cannot standardize "
                "an effect size")
        effect_size = float(abs(a.mean() - b.mean()) / pooled_sd)
        derived_from_pilot = True

    if effect_size is None or effect_size <= 0:
        raise ValueError(
            "power_analysis needs a positive effect_size (Cohen's d), or "
            "pilot data to derive one")

    result: Dict[str, Any] = {
        "effect_size_cohens_d": round(float(effect_size), 4),
        "alpha": alpha,
        "derived_from_pilot": derived_from_pilot,
    }
    if derived_from_pilot:
        result["pilot"] = {
            "levels": [str(levels[0]), str(levels[1])],
            "n_per_group": [int(len(a)), int(len(b))],
            "means": [round(float(a.mean()), 4), round(float(b.mean()), 4)],
            "pooled_sd": round(float(pooled_sd), 4),
        }

    if n_per_group:
        power = analysis.power(
            effect_size=effect_size, nobs1=int(n_per_group), alpha=alpha,
            ratio=1.0)
        result["mode"] = "achieved_power"
        result["n_per_group"] = int(n_per_group)
        result["achieved_power"] = round(float(power), 4)
        # required n at the target power for comparison
        req = analysis.solve_power(
            effect_size=effect_size, power=target_power, alpha=alpha,
            ratio=1.0)
        result["required_n_per_group_for_target"] = int(np.ceil(req))
    else:
        required = analysis.solve_power(
            effect_size=effect_size, power=target_power, alpha=alpha,
            ratio=1.0)
        result["mode"] = "required_n"
        result["target_power"] = target_power
        result["required_n_per_group"] = int(np.ceil(required))
        achieved = analysis.power(
            effect_size=effect_size, nobs1=int(np.ceil(required)),
            alpha=alpha, ratio=1.0)
        result["achieved_power_at_required_n"] = round(float(achieved), 4)

    # teaching curve: power at a grid of cohort sizes
    grid = [5, 10, 15, 20, 30, 40, 50, 75, 100, 150, 200]
    curve = [{"n_per_group": n,
              "power": round(float(analysis.power(
                  effect_size=effect_size, nobs1=n, alpha=alpha,
                  ratio=1.0)), 3)}
             for n in grid]
    result["power_curve"] = curve
    result["plot_data"] = {
        "data": [{
            "type": "scatter", "mode": "lines+markers",
            "x": [c["n_per_group"] for c in curve],
            "y": [c["power"] for c in curve],
        }],
        "layout": {
            "title": f"Power vs cohort size (d={effect_size:.2f}, "
                     f"alpha={alpha})",
            "xaxis": {"title": "n per group"},
            "yaxis": {"title": "power", "range": [0, 1.05]},
        },
    }
    result["provenance"] = _PROVENANCE
    result["statistics"] = {
        key: result[key] for key in
        ("effect_size_cohens_d", "mode",
         "required_n_per_group", "required_n_per_group_for_target")
        if key in result}
    return result
