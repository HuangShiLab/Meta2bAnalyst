"""Covariates are refused when the metadata lacks them and found when it has them.

The live retry measurement of 2026-12-29 (the paper's scripts/retry_live.py) showed two
things a plan's author could not see: four modules dropped a covariate the session lacked
without a word (resolve_covariates returned the columns that exist), and the metabolome
marker refused a reference level the executor had chosen for a numeric grouping column,
because the executor names levels as strings and the module compared them as numbers.
"""
import numpy as np
import pandas as pd
import pytest

from app.services.multiomics_common import resolve_covariates


def test_resolve_covariates_matches_case_insensitively_and_refuses_what_is_absent():
    meta = pd.DataFrame({"Age": [1, 2, 3], "Sex": ["a", "b", "a"]})
    assert resolve_covariates(["age", "SEX"], meta) == ["Age", "Sex"]
    assert resolve_covariates(["Age", "age"], meta) == ["Age"]
    with pytest.raises(ValueError, match=r"covariates \['zzz'\] not found in the metadata columns"):
        resolve_covariates(["Age", "zzz"], meta)
    with pytest.raises(ValueError, match="the session has no metadata"):
        resolve_covariates(["Age"], None)
    assert resolve_covariates([], meta) == []
    assert resolve_covariates(None, None) == []


def test_marker_finds_a_reference_level_the_executor_names_as_a_string():
    from app.services.metabolomics_analysis import run_metabolomics_marker_discovery

    rng = np.random.default_rng(0)
    n = 24
    df = pd.DataFrame(rng.normal(size=(n, 6)) + 10, index=[f"s{i}" for i in range(n)], columns=[f"m{j}" for j in range(6)])
    meta = pd.DataFrame({"Day": [-21, 0] * (n // 2)}, index=df.index)
    res = run_metabolomics_marker_discovery(df, meta, group_column="Day", reference_group="-21")
    assert res["reference_group"] == "-21"
    (comparison,) = res["comparisons"].values()
    assert comparison["n_ref"] == n // 2          # the twelve samples whose Day is -21 were found as the reference
    with pytest.raises(ValueError, match="Reference group '7' not found in Day"):
        run_metabolomics_marker_discovery(df, meta, group_column="Day", reference_group="7")
