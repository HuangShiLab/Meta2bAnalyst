"""Repeated measures in the cross-sectional multi-omics modules.

Mantel, Procrustes, HAllA, mmvec, cross-correlation, MOFA, SNF ... assume
independent samples and know nothing about the study design.  When a step
names a ``subject_column`` and subjects contribute more than one sample, the
executor merges the samples per subject before these modules run (and tells
the module's result, and the interpretation, that it did).  Every other
module that receives a repeated subject column gets a notice instead.
"""
import asyncio

import numpy as np
import pandas as pd
import pytest

from app.agent.executor import (
    PlanStep,
    WorkflowExecutor,
    _collapse_repeated_subjects,
    _get_module_function,
)


def _repeated_two_layer(n_subj=30, r=4, seed=3, link=False):
    """Two layers that share nothing but the subject: each subject has its own
    microbiome composition and its own, independently drawn, metabolome profile."""
    rng = np.random.default_rng(seed)
    mb_effect = rng.normal(0, 1.0, (n_subj, 12))
    mt_effect = rng.normal(0, 1.0, (n_subj, 18))
    groups = rng.choice(["A", "B"], n_subj)
    mb = rng.poisson(np.exp(5 + np.repeat(mb_effect, r, axis=0))).astype(float)
    mt = rng.normal(8, 1, (n_subj * r, 18)) + np.repeat(mt_effect, r, axis=0)
    n = n_subj * r
    ids = [f"S{i:03d}" for i in range(n)]
    ids2 = [f"MBX{i:03d}" for i in range(n)] if link else ids
    rows = [(ids[i], groups[i // r], f"P{i // r}", f"T{i % r}") for i in range(n)]
    if link:                       # the second layer names the same samples differently
        rows += [(ids2[i], groups[i // r], f"P{i // r}", f"T{i % r}") for i in range(n)]
    meta = pd.DataFrame({"group": [x[1] for x in rows], "subject": [x[2] for x in rows],
                         "time": [x[3] for x in rows]}, index=[x[0] for x in rows])
    X = pd.DataFrame(mb.T, index=[f"bug{i}" for i in range(12)], columns=ids)
    Y = pd.DataFrame(mt.T, index=[f"met{i}" for i in range(18)], columns=ids2)
    return X, Y, meta


def _mantel(**kw):
    return _get_module_function("mantel_test")(**kw)


class TestMergePerSubject:
    def test_mantel_on_repeated_samples_runs_per_subject(self):
        """The spurious Mantel correlation: both layers cluster by subject, so 120
        samples from 30 unrelated layers look 'significantly' coupled."""
        X, Y, meta = _repeated_two_layer()
        naive = _mantel(df=X, df2=Y, metadata_df=meta, permutations=499)["statistics"]
        assert naive["correlation"] > 0.1 and naive["pvalue"] < 0.01
        assert naive["n_common_samples"] == 120

        kw = {"df": X, "df2": Y, "metadata_df": meta, "subject_column": "subject", "permutations": 499}
        record = _collapse_repeated_subjects("mantel_test", kw)
        assert record["collapsed"] is True
        assert record["n_samples"] == 120 and record["n_subjects"] == 30 and record["n_units"] == 30
        assert record["dropped_metadata_columns"] == ["time"]
        per_subject = _mantel(**kw)["statistics"]
        assert per_subject["n_common_samples"] == 30
        assert abs(per_subject["correlation"]) < 0.2 and per_subject["pvalue"] > 0.05

    def test_the_merge_is_the_mean_over_a_subjects_samples(self):
        X, Y, meta = _repeated_two_layer(r=4)
        kw = {"df": X, "df2": Y, "metadata_df": meta, "subject_column": "subject"}
        _collapse_repeated_subjects("cross_correlation", kw)
        cols = [c for c in X.columns if meta.loc[c, "subject"] == "P7"]
        np.testing.assert_allclose(kw["df"]["P7"].to_numpy(), X[cols].mean(axis=1).to_numpy())
        np.testing.assert_allclose(kw["df2"]["P7"].to_numpy(), Y[cols].mean(axis=1).to_numpy())
        assert list(kw["df"].columns) == sorted(f"P{i}" for i in range(30))
        assert list(kw["metadata_df"].index) == sorted(f"P{i}" for i in range(30))
        assert kw["metadata_df"].loc["P7", "group"] == meta.loc[cols[0], "group"]

    def test_design_key_pairing_ends_in_a_shared_subject_index(self):
        X, Y, meta = _repeated_two_layer(link=True, seed=5)
        kw = {"df": X, "df2": Y, "metadata_df": meta, "subject_column": "subject", "permutations": 499,
              "link_by": ["subject", "time"]}
        record = _collapse_repeated_subjects("mantel_test", kw)
        assert record["n_samples"] == 120            # paired observations, not 240 sample columns
        assert "link_by" not in kw                   # the layers now share the subject index
        assert list(kw["df"].columns) == list(kw["df2"].columns)
        res = _mantel(**kw)
        assert res["statistics"]["n_common_samples"] == 30
        assert res["statistics"]["pvalue"] > 0.05

    def test_wrappers_that_tell_layers_apart_by_identity_keep_working(self):
        """wgcna hands the session tables alongside df and checks ``df is
        microbiome_df``; the merged frames must stay the same object."""
        X, Y, meta = _repeated_two_layer()
        kw = {"df": X, "microbiome_df": X, "metabolome_df": Y, "metadata_df": meta,
              "subject_column": "subject"}
        assert _collapse_repeated_subjects("wgcna", kw)["collapsed"] is True
        assert kw["df"] is kw["microbiome_df"]
        assert kw["metabolome_df"].shape == (18, 30)

    def test_samples_without_a_subject_value_stay_their_own_row(self):
        X, Y, meta = _repeated_two_layer()
        meta = meta.copy()
        meta.loc["S000", "subject"] = np.nan
        kw = {"df": X, "df2": Y, "metadata_df": meta, "subject_column": "subject"}
        record = _collapse_repeated_subjects("mantel_test", kw)
        assert record["n_subjects"] == 30 and record["n_units"] == 31
        assert "S000" in kw["df"].columns and "S000" in kw["metadata_df"].index
        np.testing.assert_allclose(kw["df"]["S000"].to_numpy(), X["S000"].to_numpy())

    def test_a_group_that_changes_within_a_subject_blocks_the_merge(self):
        X, Y, meta = _repeated_two_layer()
        kw = {"df": X, "df2": Y, "metadata_df": meta, "subject_column": "subject", "group_column": "time"}
        record = _collapse_repeated_subjects("mantel_test", kw)
        assert record["collapsed"] is False
        assert "time" in record["reason"]
        assert kw["df"] is X and kw["metadata_df"] is meta

    def test_a_covariate_that_changes_within_a_subject_is_averaged_or_dropped(self):
        """A measurement repeated at every visit cannot be carried to the subject
        row as it is: a numeric one enters as its per-subject mean, a categorical
        one leaves the step -- and the result says which."""
        X, Y, meta = _repeated_two_layer()
        meta = meta.copy()
        meta["dose"] = np.tile(np.arange(4) * 0.5, 30)            # measured at every visit
        kw = {"df": X, "df2": Y, "metadata_df": meta, "subject_column": "subject",
              "covariates": ["time", "dose", "group"]}
        record = _collapse_repeated_subjects("adjusted_association", kw)
        assert record["collapsed"] is True
        assert record["covariates_averaged"] == ["dose"] and record["covariates_dropped"] == ["time"]
        assert kw["covariates"] == ["dose", "group"]
        assert "time" not in kw["metadata_df"].columns
        assert kw["metadata_df"]["group"].nunique() == 2
        np.testing.assert_allclose(kw["metadata_df"]["dose"].to_numpy(), [0.75] * 30)
        from app.agent.executor import _repeated_measures_note
        note = _repeated_measures_note("adjusted_association", record)
        assert "dose were measured at every visit" in note and "time change within" in note

class TestNotices:
    def test_single_layer_modules_keep_every_sample_and_say_so(self):
        X, _Y, meta = _repeated_two_layer()
        kw = {"df": X, "metadata_df": meta, "subject_column": "subject", "group_column": "group"}
        record = _collapse_repeated_subjects("microbiome_marker", kw)
        assert record["collapsed"] is False
        assert record["n_samples"] == 120 and record["n_subjects"] == 30
        assert "independent" in record["reason"]
        assert kw["df"] is X

    def test_modules_that_model_the_design_are_never_touched(self):
        X, Y, meta = _repeated_two_layer()
        for module in ("permanova", "layer_association", "integration_strategy", "sample_linkage"):
            kw = {"df": X, "df2": Y, "metadata_df": meta, "subject_column": "subject"}
            assert _collapse_repeated_subjects(module, kw) is None, module
            assert kw["df"] is X

    def test_nothing_happens_without_repeats_or_without_a_subject_column(self):
        X, Y, meta = _repeated_two_layer(n_subj=30, r=1)
        kw = {"df": X, "df2": Y, "metadata_df": meta, "subject_column": "subject"}
        assert _collapse_repeated_subjects("mantel_test", kw) is None
        X, Y, meta = _repeated_two_layer()
        kw = {"df": X, "df2": Y, "metadata_df": meta}
        assert _collapse_repeated_subjects("mantel_test", kw) is None
        kw = {"df": X, "df2": Y, "metadata_df": meta, "subject_column": "no_such_column"}
        assert _collapse_repeated_subjects("mantel_test", kw) is None


class TestThroughTheExecutor:
    def _run(self, module, params, data=None):
        X, Y, meta = data or _repeated_two_layer()
        ex = WorkflowExecutor(session_id="collapse-test")
        ex.set_session_data(X, Y, meta)
        step = PlanStep(id="s1", module=module, params=dict(params), depends_on=[], description="")
        out = asyncio.run(ex._execute_step(step))
        return ex, out["result"]

    def test_the_result_carries_the_record_and_a_warning(self):
        ex, res = self._run("mantel_test", {"subject_column": "subject", "group_column": "group",
                                            "permutations": 199})
        assert res["statistics"]["n_common_samples"] == 30
        assert res["subject_collapse"]["n_samples"] == 120
        assert res["subject_collapse"]["n_subjects"] == 30
        assert any("one row per subject" in w for w in res["warnings"])
        assert "repeated_measures" not in res
        # the session tables are untouched for the steps that model the design
        assert ex.session_data["microbiome"].shape[1] == 120

    def test_a_single_layer_step_gets_the_notice(self):
        _ex, res = self._run("microbiome_marker", {"subject_column": "subject", "group_column": "group",
                                                   "reference_group": "A"})
        assert res["repeated_measures"]["collapsed"] is False
        assert "subject_collapse" not in res
        assert any("not independent" in w for w in res["warnings"])

    def test_without_a_subject_column_the_step_is_unchanged(self):
        _ex, res = self._run("mantel_test", {"group_column": "group", "permutations": 199})
        assert res["statistics"]["n_common_samples"] == 120
        assert "subject_collapse" not in res and "repeated_measures" not in res
        assert not res.get("warnings")

    def test_the_permanova_step_still_sees_every_sample(self):
        X, Y, meta = _repeated_two_layer()
        _ex, res = self._run("permanova", {"subject_column": "subject", "group_column": "group",
                                           "permutations": 199, "data_type": "microbiome"})
        assert "subject_collapse" not in res and "repeated_measures" not in res
        assert res.get("permutation_scheme") in ("between_subject", None) or res.get("n_samples") == 120


def test_interpretation_names_the_repeated_measures():
    from app.services.interpretation_engine import EnhancedInterpreter

    results = {
        "step12_mantel": {"module": "mantel_test", "result_data": {
            "statistics": {"correlation": 0.1, "pvalue": 0.4},
            "subject_collapse": {"collapsed": True, "n_samples": 120, "n_subjects": 30}}},
        "step10_marker": {"module": "microbiome_marker", "result_data": {
            "repeated_measures": {"collapsed": False, "n_samples": 120, "n_subjects": 30}}},
    }
    caveats = EnhancedInterpreter()._generate_caveats(results, {"n_samples": 120})
    joined = " ".join(caveats)
    assert "120 samples come from 30 subjects" in joined
    assert "one row per subject" in joined and "optimistic" in joined


@pytest.mark.parametrize("module", ["mantel_test", "cross_correlation", "mmvec", "wgcna"])
def test_the_merge_lists_cover_the_registered_names(module):
    from app.agent.executor import _SUBJECT_COLLAPSE_MODULES
    from app.agent.module_registry import get_module_spec

    assert module in _SUBJECT_COLLAPSE_MODULES
    assert get_module_spec(module) is not None
