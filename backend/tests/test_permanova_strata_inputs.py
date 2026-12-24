"""Stratified PERMANOVA: every term of the model must have a value for every sample it uses.

On the iPOP example (``covariates = [Age, Gender]``, one visit without an age)
the module died inside R with ``Error in na.fail.default(...): missing values
in object``; a covariate that is not in the metadata was dropped with a line
in the log, so the model that ran was not the model asked for; and a missing
group label became a level of its own called "nan".
"""
import numpy as np
import pandas as pd
import pytest

from app.services.permanova_strata import run_permanova_strata


def _tables(n=20, seed=0):
    rng = np.random.default_rng(seed)
    groups = ["a"] * (n // 2) + ["b"] * (n // 2)
    table = pd.DataFrame(rng.random((8, n)) + 0.1, index=[f"f{i}" for i in range(8)],
                         columns=[f"S{i:02d}" for i in range(n)])
    meta = pd.DataFrame({"grp": groups, "age": rng.integers(20, 60, n).astype(float),
                         "sex": rng.choice(["F", "M"], n)}, index=table.columns)
    return table, meta


class TestModelTerms:
    def test_samples_without_a_value_for_a_term_are_left_out_and_counted(self):
        table, meta = _tables()
        meta.loc[["S03", "S10"], "age"] = np.nan
        statistics = run_permanova_strata(table, meta, group_column="grp", covariates=["age", "sex"],
                                          n_permutations=19)["statistics"]
        assert statistics["n_dropped_missing"] == 2 and statistics["n_samples"] == 18
        assert "2 sample(s) had no value" in statistics["note"] and "age" in statistics["note"]
        full = run_permanova_strata(table, meta.dropna(), group_column="grp", covariates=["age", "sex"],
                                    n_permutations=19)["statistics"]
        assert "n_dropped_missing" not in full and full["n_samples"] == 18

    def test_a_missing_group_label_does_not_become_a_group(self):
        table, meta = _tables()
        meta.loc["S07", "grp"] = np.nan
        result = run_permanova_strata(table, meta, group_column="grp", n_permutations=19)
        assert result["statistics"]["n_dropped_missing"] == 1 and result["statistics"]["n_samples"] == 19
        assert result["statistics"]["df_within"] == 17  # 19 samples, two groups

    def test_a_missing_stratum_value_is_counted_too(self):
        table, meta = _tables()
        meta["block"] = [f"P{i % 5}" for i in range(len(meta))]
        meta.loc["S01", "block"] = np.nan
        statistics = run_permanova_strata(table, meta, group_column="grp", strata_column="block",
                                          n_permutations=19)["statistics"]
        assert statistics["n_dropped_missing"] == 1 and statistics["n_samples"] == 19

    def test_a_term_that_is_not_in_the_metadata_refuses(self):
        table, meta = _tables()
        with pytest.raises(ValueError, match=r"model term\(s\) not in the metadata: height, weight.*Metadata columns: grp, age, sex"):
            run_permanova_strata(table, meta, group_column="grp", covariates=["height", "weight"])
        with pytest.raises(ValueError, match="not in the metadata: site"):
            run_permanova_strata(table, meta, group_column="grp", strata_column="site")

    def test_a_group_column_that_is_not_in_the_metadata_refuses(self):
        table, meta = _tables()
        with pytest.raises(ValueError, match="group_column 'condition' is not in the metadata. Metadata columns: grp, age, sex"):
            run_permanova_strata(table, meta, group_column="condition")
        with pytest.raises(ValueError, match="permanova_strata needs a metadata column"):
            run_permanova_strata(table, None, group_column="grp")

    def test_no_usable_sample_at_all_refuses(self):
        table, meta = _tables()
        meta["age"] = np.nan
        with pytest.raises(ValueError, match="no sample has a value for every model term"):
            run_permanova_strata(table, meta, group_column="grp", covariates=["age"])
