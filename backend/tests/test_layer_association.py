"""layer_association service tests: planted disease signal must be found in the
layer that carries it, noise must not be called a finding, and the output must
honour the module contract (JSON-safe, statistics scalars, inputs untouched).
"""
import json
import re

import numpy as np
import pandas as pd
import pytest

from app.services.layer_association import run_layer_association


# ─────────────────────────────── planted-data generators

def _make(groups=("Case", "Control"), per_group=20, metab_signal=True, seed=7):
    """Microbiome = pure Poisson noise (never informative); metabolome = noise
    plus, when ``metab_signal``, a large shift of the first 6 metabolites in the
    FIRST group only.  Returns tables as sessions store them: FEATURES x SAMPLES."""
    rng = np.random.default_rng(seed)
    labels = np.concatenate([[g] * per_group for g in groups])
    rng.shuffle(labels)
    n = len(labels)
    micro = rng.poisson(lam=60, size=(n, 20)).astype(float)
    metab = rng.normal(120.0, 15.0, (n, 12))
    if metab_signal:
        shift = 40.0 * (labels == groups[0])
        metab[:, :6] += shift[:, None]
    ids = [f"S{i:02d}" for i in range(n)]
    X = pd.DataFrame(micro.T, index=[f"bug{i}" for i in range(20)], columns=ids)
    Y = pd.DataFrame(metab.T, index=[f"met{i}" for i in range(12)], columns=ids)
    meta = pd.DataFrame({"disease": labels, "age": rng.normal(50, 10, n)}, index=ids)
    return X, Y, meta


def _repeated(n_subj=12, seed=11):
    """n_subj subjects x 2 visits; sample IDs S00..S{n-1} sorted, subject of
    S_i = P{i // 2} -> the first sample per subject is S00, S02, S04, ..."""
    rng = np.random.default_rng(seed)
    n = 2 * n_subj
    subjects = [f"P{i // 2}" for i in range(n)]
    labels = np.array(["Case" if (i // 2) % 2 == 0 else "Control" for i in range(n)])
    ids = [f"S{i:02d}" for i in range(n)]
    micro = rng.poisson(lam=60, size=(n, 20)).astype(float)
    metab = rng.normal(120.0, 15.0, (n, 12))
    metab[labels == "Case", :6] += 40.0
    X = pd.DataFrame(micro.T, index=[f"bug{i}" for i in range(20)], columns=ids)
    Y = pd.DataFrame(metab.T, index=[f"met{i}" for i in range(12)], columns=ids)
    meta = pd.DataFrame({"disease": labels, "subject": subjects}, index=ids)
    return X, Y, meta


def _assert_same_result(a, b, rel=1e-9):
    """Same structure and values, floats to reduction-order noise.

    Two runs on the same inputs agree bit for bit only when every floating
    point sum happens in the same order. With several BLAS threads and no R
    loaded (a host without rpy2), pandas / NumPy reductions can be chunked
    differently from one call to the next, so an R² may differ in the 16th
    digit (seen on a 12-vCPU host: 0.045702163263274614 against
    0.045702163263274725). That is the same result; a changed p-value,
    feature count, ranking or label is not, and still fails.
    """
    if isinstance(a, dict) and isinstance(b, dict):
        assert list(a) == list(b)
        for key in a:
            _assert_same_result(a[key], b[key], rel)
    elif isinstance(a, list) and isinstance(b, list):
        assert len(a) == len(b)
        for x, y in zip(a, b):
            _assert_same_result(x, y, rel)
    elif isinstance(a, float) and isinstance(b, float):
        if np.isnan(a) and np.isnan(b):
            return
        assert a == pytest.approx(b, rel=rel, abs=1e-12), (a, b)
    else:
        assert a == b, (a, b)


# ─────────────────────────────── planted-signal tests

class TestPlantedSignal:
    def test_metabolome_only_signal_is_most_informative(self):
        X, Y, meta = _make(metab_signal=True)
        out = run_layer_association(X, Y, meta, group_column="disease", n_permutations=499)
        assert out["most_informative_layer"] == "metabolome"
        assert out["statistics"]["best_single_omic_layer"] == "metabolome"
        assert out["statistics"]["signal_detected"] is True
        rows = {r["layer"]: r for r in out["layer_table"]}
        assert rows["metabolome"]["permanova_r2"] > rows["microbiome"]["permanova_r2"]
        assert rows["metabolome"]["permanova_p"] < rows["microbiome"]["permanova_p"]
        assert rows["metabolome"]["cv_score_mean"] > rows["microbiome"]["cv_score_mean"] + 0.2
        assert rows["metabolome"]["n_differential_features"] > 0
        assert rows["microbiome"]["n_differential_features"] == 0
        assert rows["microbiome"]["cv_metric"] == "roc_auc"

    def test_pure_noise_is_not_called_a_finding(self):
        X, Y, meta = _make(metab_signal=False)
        out = run_layer_association(X, Y, meta, group_column="disease", n_permutations=499)
        rows = {r["layer"]: r for r in out["layer_table"]}
        assert rows["microbiome"]["permanova_p"] > 0.05
        assert rows["metabolome"]["permanova_p"] > 0.05
        assert out["statistics"]["signal_detected"] is False
        assert out["n_significant"] == 0
        # CV score at chance for both layers (within 0.15 of 0.5)
        for r in rows.values():
            assert abs(r["cv_score_mean"] - 0.5) < 0.15, r
        # the report must not claim a most-informative omic
        assert any("do not claim" in t for t in out["report_text"])

    def test_three_groups_uses_anova_and_balanced_accuracy(self):
        X, Y, meta = _make(groups=("A", "B", "C"), per_group=10, metab_signal=True)
        out = run_layer_association(X, Y, meta, group_column="disease", n_permutations=499)
        assert out["statistics"]["n_groups"] == 3
        rows = {r["layer"]: r for r in out["layer_table"]}
        assert rows["metabolome"]["cv_metric"] == "balanced_accuracy"
        assert out["most_informative_layer"] == "metabolome"


# ─────────────────────────────── repeated subjects / pairing

class TestSubjectsAndPairing:
    def test_repeated_subjects_first_sample_used_for_model_permanova_all(self):
        X, Y, meta = _repeated()
        out = run_layer_association(X, Y, meta, group_column="disease", subject_column="subject",
                                    n_permutations=499)
        s = out["statistics"]
        assert s["n_samples"] == 24 and s["n_subjects"] == 12
        assert s["subjects_repeated"] is True
        assert s["n_samples_used_model"] == 12          # first sample per subject
        rows = {r["layer"]: r for r in out["layer_table"]}
        assert rows["metabolome"]["n_samples_used"] == 12
        assert rows["metabolome"]["n_samples_permanova"] == 24   # PERMANOVA: all samples
        assert any("repeated measures" in t.lower() for t in out["report_text"])
        # the planted metabolome signal survives the de-duplication
        assert out["most_informative_layer"] == "metabolome"

    @staticmethod
    def _repeated_table(n_subj, r, seed, visit_effect=None, n_feat=20):
        """n_subj subjects x r repeats; every subject gets its own composition."""
        rng = np.random.default_rng(seed)
        effect = np.repeat(rng.normal(0, 1.0, (n_subj, n_feat)), r, axis=0)
        if visit_effect is not None:                  # samples alternate V1, V2, V1, V2
            effect = effect + np.tile(np.vstack([visit_effect, np.zeros(n_feat)]), (n_subj * r // 2, 1))
        micro = rng.poisson(np.exp(6.0 + effect)).astype(float)
        n = n_subj * r
        ids = [f"S{i:02d}" for i in range(n)]
        return (pd.DataFrame(micro.T, index=[f"bug{i}" for i in range(n_feat)], columns=ids),
                [f"P{i // r}" for i in range(n)], ids)

    def test_repeated_subjects_permanova_permutes_by_subject(self):
        """Every subject carries its own composition and the grouping is fixed per
        subject with no real difference between the groups.  Free permutation of the
        40 samples reads the 4 repeats of a subject as independent evidence; whole-subject
        permutation keeps the nominal error rate."""
        from app.services.layer_association import _permanova, _permanova_repeated, _prepare_microbiome

        n_subj, r, n_draws = 10, 4, 16
        sig_free, sig_restricted = 0, 0
        for draw in range(n_draws):
            X, subjects, ids = self._repeated_table(n_subj, r, 100 + draw)
            labels = [str(v) for v in np.repeat(np.array(["Case" if s % 2 == 0 else "Control"
                                                           for s in range(n_subj)]), r)]
            meta = pd.DataFrame({"disease": labels, "subject": subjects}, index=ids)
            _F_prep, dm, _ = _prepare_microbiome(X.T)          # the service hands it samples x features
            _r2_free, p_free = _permanova(dm, labels, 999, 42)
            rep = _permanova_repeated(dm, labels, subjects, 999, 42)
            sig_free += int(p_free < 0.05)
            sig_restricted += int(rep["p"] < 0.05)
            if draw == 0:
                out = run_layer_association(X, None, meta, group_column="disease",
                                            subject_column="subject", n_permutations=999)
                rows = {r_["layer"]: r_ for r_ in out["layer_table"]}
                assert out["statistics"]["permanova_permutation"] == "subject-restricted"
                assert out["statistics"]["factor_scope"] == "between_subject"
                assert out["statistics"]["model_cv"] == "first sample per subject"
                assert out["statistics"]["n_samples_used_model"] == n_subj
                assert rows["microbiome"]["permanova_scheme"] == "between_subject"
                assert rows["microbiome"]["permanova_p"] == rep["p"]
                assert rows["microbiome"]["n_samples_permanova"] == n_subj * r
                assert p_free < 0.05                                  # the free test is fooled
                assert rows["microbiome"]["permanova_p"] > p_free     # the design-aware test is not
                text = " ".join(out["report_text"])
                assert "restricted by subject (between_subject scheme)" in text
                assert "first sample per subject" in text
        # free permutation rejects (nearly) every null draw; whole-subject permutation
        # stays at the nominal 5 % (at most 2 of 16 by chance, P = 0.04)
        assert sig_free >= 14, sig_free
        assert sig_restricted <= 2, sig_restricted

    def test_within_subject_factor_keeps_all_samples_and_holds_out_subjects(self):
        """Visit changes inside every subject: all samples enter the model, the CV folds
        hold out whole subjects, and the PERMANOVA labels are shuffled inside each subject."""
        visit_effect = np.array([1.5] * 6 + [-1.5] * 6 + [0.0] * 8)     # the same shift in everyone
        X, subjects, ids = self._repeated_table(10, 4, 7, visit_effect=visit_effect)
        meta = pd.DataFrame({"visit": ["V1", "V2"] * 2 * 10, "subject": subjects}, index=ids)
        out = run_layer_association(X, None, meta, group_column="visit", subject_column="subject",
                                    n_permutations=999)
        stats = out["statistics"]
        row = {r["layer"]: r for r in out["layer_table"]}["microbiome"]
        assert stats["subjects_repeated"] is True
        assert stats["factor_scope"] == "within_subject"
        assert stats["model_cv"] == "subjects held out"
        assert stats["n_samples_used_model"] == stats["n_samples"] == 40
        assert row["permanova_scheme"] == "within_subject"
        assert row["permanova_p"] < 0.05 and row["cv_score_mean"] > 0.75
        text = " ".join(out["report_text"])
        assert "within_subject scheme" in text and "whole subjects held out" in text

    def test_within_subject_factor_without_an_effect_is_not_significant(self):
        X, subjects, ids = self._repeated_table(10, 4, 7)
        meta = pd.DataFrame({"visit": ["V1", "V2"] * 20, "subject": subjects}, index=ids)
        out = run_layer_association(X, None, meta, group_column="visit", subject_column="subject",
                                    n_permutations=999)
        row = {r["layer"]: r for r in out["layer_table"]}["microbiome"]
        assert row["permanova_p"] > 0.05
        assert 0.25 < row["cv_score_mean"] < 0.75

    def test_unique_subjects_do_not_trigger_dedup(self):
        X, Y, meta = _make()
        meta = meta.copy()
        meta["subject"] = [f"P{i}" for i in range(meta.shape[0])]
        out = run_layer_association(X, Y, meta, group_column="disease", subject_column="subject",
                                    n_permutations=199)
        assert out["statistics"]["subjects_repeated"] is False
        assert out["statistics"]["n_samples_used_model"] == out["statistics"]["n_samples"]

    def test_link_by_pairs_layers_with_different_ids(self):
        X, Y, meta = _make(per_group=12, metab_signal=True, seed=13)
        Y2 = Y.copy()
        Y2.columns = [f"MBX{i:02d}" for i in range(Y2.shape[1])]
        meta2 = pd.DataFrame({
            "disease": list(meta["disease"]) * 2,
            "subject": [f"P{i}" for i in range(meta.shape[0])] * 2,
        }, index=list(X.columns) + list(Y2.columns))
        with pytest.raises(ValueError, match="shared"):
            run_layer_association(X, Y2, meta2, group_column="disease", n_permutations=199)
        out = run_layer_association(X, Y2, meta2, group_column="disease", link_by=["subject"],
                                    n_permutations=499)
        assert out["n_samples"] == 24
        assert out["alignment"]["n_by_design"] == 24
        assert out["most_informative_layer"] == "metabolome"


# ─────────────────────────────── honesty / errors

class TestHonestErrors:
    def test_missing_group_column_raises(self):
        X, Y, meta = _make()
        with pytest.raises(ValueError, match="group_column is required"):
            run_layer_association(X, Y, meta, group_column=None)
        with pytest.raises(ValueError, match="not found"):
            run_layer_association(X, Y, meta, group_column="not_a_column")
        with pytest.raises(ValueError, match="metadata"):
            run_layer_association(X, Y, None, group_column="disease")

    def test_single_sample_group_raises(self):
        X, Y, meta = _make()
        meta = meta.copy()
        labels = list(meta["disease"])
        labels[0] = "Singleton"
        meta["disease"] = labels
        with pytest.raises(ValueError, match="at least 2 samples"):
            run_layer_association(X, Y, meta, group_column="disease")

    def test_unknown_model_raises(self):
        X, Y, meta = _make()
        with pytest.raises(ValueError, match="model must be"):
            run_layer_association(X, Y, meta, group_column="disease", model="svm")

    def test_unknown_covariate_raises(self):
        X, Y, meta = _make()
        with pytest.raises(ValueError, match="covariate"):
            run_layer_association(X, Y, meta, group_column="disease", covariates=["not_there"])

    def test_negative_microbiome_raises(self):
        X, Y, meta = _make()
        Xn = X.copy()
        Xn.iloc[0, 0] = -5.0
        with pytest.raises(ValueError, match="negative"):
            run_layer_association(Xn, Y, meta, group_column="disease")

    def test_single_layer_runs_and_says_so(self):
        X, Y, meta = _make(metab_signal=True)
        out = run_layer_association(X, None, meta, group_column="disease", n_permutations=499)
        assert out["most_informative_layer"] == "microbiome"
        assert out["statistics"]["metabolome_permanova_p"] is None
        assert any("microbiome layer" in t for t in out["report_text"])


# ─────────────────────────────── contract / determinism / purity

class TestContract:
    def test_output_contract_and_json_safety(self):
        X, Y, meta = _make(per_group=12, metab_signal=True, seed=21)
        out = run_layer_association(X, Y, meta, group_column="disease", model="rf",
                                    n_permutations=199, n_repeats=2)
        for key in ("method", "module", "engine", "provenance", "parameters", "n_samples",
                    "statistics", "report_text", "significant_features", "report_table",
                    "n_significant", "plot_data"):
            assert key in out, key
        assert out["module"] == "layer_association"
        assert out["provenance"]["fidelity"] == "published software"
        assert "Muller" in out["provenance"]["reference"]
        assert 2 <= len(out["report_text"]) <= 6
        assert all(isinstance(t, str) and t for t in out["report_text"])
        assert 1 <= len(out["significant_features"]) <= 10
        assert isinstance(out["report_table"]["rows"], list) and out["report_table"]["rows"]
        for row in out["significant_features"]:
            assert isinstance(row, dict) and "layer" in row
        required_cols = {"layer", "permanova_r2", "permanova_p", "n_differential_features",
                         "cv_score_mean", "cv_score_ci_low", "cv_score_ci_high", "cv_metric",
                         "n_samples_used"}
        assert required_cols <= set(out["layer_table"][0].keys())
        # statistics: scalars only
        for k, v in out["statistics"].items():
            assert isinstance(v, (int, float, str, bool, type(None))), (k, type(v))
        # one main plotly figure, built on the plotly_white template (plotly
        # serialises the named template into its resolved dict), with data
        assert out["plot_data"]["data"]
        assert out["plot_data"]["layout"].get("template") is not None
        assert len(out["plots"]) <= 4
        json.dumps(out)                                    # JSON-safe without default=str

    def test_deterministic_under_seed(self):
        X, Y, meta = _make(per_group=12, metab_signal=True, seed=5)
        a = run_layer_association(X, Y, meta, group_column="disease", n_permutations=199)
        b = run_layer_association(X, Y, meta, group_column="disease", n_permutations=199)
        _assert_same_result(a["statistics"], b["statistics"])
        _assert_same_result(a["layer_table"], b["layer_table"])

    def test_inputs_not_mutated(self):
        X, Y, meta = _make(metab_signal=True)
        X0, Y0, M0 = X.copy(deep=True), Y.copy(deep=True), meta.copy(deep=True)
        out = run_layer_association(X, Y, meta, group_column="disease", covariates=["age"],
                                    n_permutations=199, n_repeats=2)
        pd.testing.assert_frame_equal(X, X0)
        pd.testing.assert_frame_equal(Y, Y0)
        pd.testing.assert_frame_equal(meta, M0)
        # the covariate handling must be disclosed (residualised features,
        # unadjusted PERMANOVA) and the report stays within 2-6 strings
        assert any("residualised out" in t and "not covariate-adjusted" in t
                   for t in out["report_text"])
        assert len(out["report_text"]) <= 6


# ─────────────────────────────── robustness (LLM-agent abuse)

class TestRobustness:
    def test_degenerate_microbiome_permanova_raises_clear_error(self):
        X, Y, meta = _make(metab_signal=True)
        Xc = X.copy()
        for c in Xc.columns:                                # identical profiles, non-zero total
            Xc[c] = 5.0
        with pytest.raises(ValueError, match="pseudo-F"):
            run_layer_association(Xc, Y, meta, group_column="disease", n_permutations=99)

    def test_numeric_params_accept_strings(self):
        X, Y, meta = _make(per_group=8, metab_signal=True, seed=44)
        out = run_layer_association(X, Y, meta, group_column="disease", n_permutations="49",
                                    n_splits="3", n_repeats="2", top_n_features="10")
        assert out["parameters"]["top_n_features"] == 10
        assert out["parameters"]["n_splits"] == 3

    def test_numeric_params_reject_bad_strings(self):
        X, Y, meta = _make(per_group=8, metab_signal=True, seed=45)
        with pytest.raises(ValueError, match="integer"):
            run_layer_association(X, Y, meta, group_column="disease", top_n_features="abc")
        with pytest.raises(ValueError, match="integer"):
            run_layer_association(X, Y, meta, group_column="disease", n_permutations="abc")

    def test_covariates_accept_comma_string(self):
        X, Y, meta = _make(per_group=8, metab_signal=True, seed=46)
        a = run_layer_association(X, Y, meta, group_column="disease", covariates="age",
                                  n_permutations=49, n_repeats=2)
        b = run_layer_association(X, Y, meta, group_column="disease", covariates=["age"],
                                  n_permutations=49, n_repeats=2)
        _assert_same_result(a["statistics"], b["statistics"])

    def test_duplicate_sample_columns_handled(self):
        X, Y, meta = _make(per_group=8, metab_signal=True, seed=47)
        Xd = pd.concat([X, X[["S00"]].rename(columns={"S00": "S01"})], axis=1)  # duplicate ID
        out = run_layer_association(Xd, Y, meta, group_column="disease", n_permutations=49)
        assert out["n_samples"] == 16
        assert out["alignment"]["n_duplicate_layer1"] == 1

    def test_swapped_table_raises_clear_error(self):
        X, Y, meta = _make(per_group=8, metab_signal=True, seed=48)
        with pytest.raises(ValueError, match="transposed"):
            run_layer_association(X.T, Y, meta, group_column="disease", n_permutations=49)

    def test_link_by_accepts_comma_string(self):
        X, Y, meta = _make(per_group=6, metab_signal=True, seed=49)    # 12 samples
        Y2 = Y.copy()
        Y2.columns = [f"MBX{i:02d}" for i in range(Y2.shape[1])]
        meta2 = pd.DataFrame({
            "disease": list(meta["disease"]) * 2,
            "subject": [f"P{i}" for i in range(meta.shape[0])] * 2,
        }, index=list(X.columns) + list(Y2.columns))
        out = run_layer_association(X, Y2, meta2, group_column="disease", link_by="subject",
                                    n_permutations=49)
        assert out["alignment"]["n_by_design"] == 12

    def test_zero_total_sample_drop_count_is_samples_only(self):
        X, Y, meta = _make(per_group=8, metab_signal=True, seed=50)
        Xz = X.copy()
        Xz["S00"] = 0.0                                     # one all-zero sample
        out = run_layer_association(Xz, Y, meta, group_column="disease",
                                    n_permutations=49, n_repeats=2)
        row = out["layer_table"][0]
        assert row["n_samples_dropped"] == 1 and row["n_features_dropped"] == 0

    def test_constant_metabolites_counted_as_features_not_samples(self):
        X, Y, meta = _make(per_group=8, metab_signal=True, seed=51)
        Yc = Y.copy()
        Yc.iloc[3, :] = 100.0                               # met3 constant across samples
        out = run_layer_association(X, Yc, meta, group_column="disease",
                                    n_permutations=49, n_repeats=2)
        rows = {r["layer"]: r for r in out["layer_table"]}
        assert rows["metabolome"]["n_features_dropped"] == 1
        assert rows["metabolome"]["n_samples_dropped"] == 0

    def test_model_name_normalised(self):
        X, Y, meta = _make(per_group=8, metab_signal=True, seed=52)
        out = run_layer_association(X, Y, meta, group_column="disease", model=" RF ",
                                    n_permutations=49, n_repeats=2)
        assert out["parameters"]["model"] == "rf"

    def test_no_misattributed_protocol_step(self):
        X, Y, meta = _make(per_group=8, metab_signal=True, seed=53)
        out = run_layer_association(X, Y, meta, group_column="disease", n_permutations=49)
        joined = " ".join(out["report_text"]) + " " + out["provenance"]["reference"] \
            + " " + out["provenance"]["note"]
        assert not re.search(r"(?i)per Muller", joined)
        assert not re.search(r"(?i)Muller[^;]*protocol step", joined)
        assert "Muller" in out["provenance"]["reference"]      # still cited for the question
