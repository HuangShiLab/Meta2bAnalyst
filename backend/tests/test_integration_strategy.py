"""integration_strategy service tests: planted signal structures must drive the verdict.

The three planted worlds of Muller et al.'s protocol step 6a:
1. complementary signal (label = XOR of a microbiome factor and a metabolome
   factor): each layer alone is chance, a fusion strategy must win;
2. signal in ONE layer only: integration must NOT beat that layer;
3. pure noise: every strategy sits at chance and integration is declared
   useless.
Plus the plumbing: group-safe folds for repeated subjects, design-key pairing,
multiclass metric, determinism, JSON safety and untouched inputs.
"""
import json

import numpy as np
import pandas as pd
import pytest

from app.services.integration_strategy import run_integration_strategy

MULTI = ("early", "late", "intermediate")


def _omics(n=80, xor=False, signal_layer="both", seed=3):
    """Microbiome/metabolome tables (features x samples) + metadata.

    ``xor``: label = XOR of factor A (encoded in microbe bug0-2) and factor B
    (encoded in metabolite met0-2) -- each layer alone is marginally chance.
    ``signal_layer``: which single layer carries a plain main effect."""
    rng = np.random.default_rng(seed)
    A = rng.integers(0, 2, n)
    B = rng.integers(0, 2, n)
    if xor:
        labels = np.where(A ^ B == 1, "case", "control")
    elif signal_layer == "microbiome":
        labels = np.where(A == 1, "case", "control")
    elif signal_layer == "metabolome":
        labels = np.where(B == 1, "case", "control")
    else:
        labels = np.where(rng.integers(0, 2, n) == 1, "case", "control")
    micro = rng.gamma(4.0, 1.0, (n, 5))
    metab = rng.gamma(4.0, 1.0, (n, 5))
    if xor or signal_layer in ("both", "microbiome"):
        for c in range(3):                       # redundant copies: trees find the factor
            micro[:, c] = np.where(A == 1, 300.0, 100.0) + rng.normal(0, 25.0, n)
    if xor or signal_layer in ("both", "metabolome"):
        for c in range(3):
            metab[:, c] = np.where(B == 1, 300.0, 100.0) + rng.normal(0, 25.0, n)
    idx = [f"S{i}" for i in range(n)]
    X = pd.DataFrame(micro, index=idx, columns=[f"bug{j}" for j in range(5)]).T
    Y = pd.DataFrame(metab, index=idx, columns=[f"met{j}" for j in range(5)]).T
    meta = pd.DataFrame({"disease": labels, "subject": [f"P{i // 3}" for i in range(n)],
                         "week": [i % 3 for i in range(n)]}, index=idx)
    return X, Y, meta


class TestIntegrationStrategy:
    def test_complementary_signal_fusion_wins(self):
        # label = XOR of the two layers' hidden factors: each layer alone is
        # chance, so only a genuine fusion can score well (RF can use the
        # interaction; the linear models cannot)
        X, Y, meta = _omics(n=64, xor=True, seed=3)
        out = run_integration_strategy(X, Y, meta, group_column="disease", model="rf",
                                       n_repeats=2)
        scores = dict(zip(out["strategy_table"].index, out["strategy_table"]["score_mean"]))
        for s in ("single_microbiome", "single_metabolome"):
            assert scores[s] < 0.7, f"single omic {s} too good for a pure XOR: {scores[s]:.3f}"
        best_multi = max(scores[s] for s in MULTI)
        assert best_multi > 0.8, f"no fusion strategy beats 0.8: {scores}"
        assert out["statistics"]["integration_improves"] is True
        assert out["statistics"]["metric"] == "ROC AUC"

    def test_signal_in_one_layer_integration_does_not_win(self):
        X, Y, meta = _omics(n=64, signal_layer="microbiome", seed=4)
        out = run_integration_strategy(X, Y, meta, group_column="disease", n_repeats=2)
        assert out["statistics"]["best_single_omic"] == "single_microbiome"
        assert out["statistics"]["integration_improves"] is False
        assert any("does not beat" in t for t in out["report_text"])
        verdicts = out["comparison_table"]["verdict"].tolist()
        assert any("does not beat" in v for v in verdicts)

    def test_pure_noise_all_strategies_at_chance(self):
        X, Y, meta = _omics(n=64, signal_layer="none", seed=5)
        out = run_integration_strategy(X, Y, meta, group_column="disease", n_repeats=2)
        scores = out["strategy_table"]["score_mean"]
        assert (np.abs(np.asarray(scores.values, float) - 0.5) < 0.15).all()
        assert out["statistics"]["integration_improves"] is False

    def test_group_safe_folds_for_repeated_subjects(self):
        X, Y, meta = _omics(n=60, signal_layer="microbiome", seed=6)
        out = run_integration_strategy(X, Y, meta, group_column="disease",
                                       subject_column="subject", n_repeats=2)
        assert out["statistics"]["group_safe_folds"] is True
        assert out["statistics"]["n_subjects"] == 20 and out["n_samples"] == 60
        ft = out["fold_table"]
        for rep, sub in ft.groupby("repeat"):
            assert len(sub) == 60                       # every sample scored once per repeat
            fold_subjects = [set(g["subject"]) for _, g in sub.groupby("fold")]
            for i in range(len(fold_subjects)):
                for j in range(i + 1, len(fold_subjects)):
                    assert not (fold_subjects[i] & fold_subjects[j]), \
                        f"subject leaked between folds {i} and {j} of repeat {rep}"
        # without the subject column the folds are (honestly) not group-safe
        out2 = run_integration_strategy(X, Y, meta, group_column="disease", n_repeats=1)
        assert out2["statistics"]["group_safe_folds"] is False

    def test_repeats_really_differ_for_repeated_subjects(self):
        """Each repeat must be a new group-safe partition; identical repeats gave a
        zero-width interval and a floor p-value for the paired difference."""
        from app.services.integration_strategy import _build_folds

        groups = np.repeat(np.arange(20), 3)
        y = np.tile([0, 1], 30)
        folds, k = _build_folds(y, groups, 5, 4, 42)
        partitions = set()
        for r in range(4):
            test_sets = frozenset(frozenset(te.tolist()) for (rr, _fi, _tr, te) in folds if rr == r)
            assert len(test_sets) == k == 5
            partitions.add(test_sets)
        assert len(partitions) == 4
        assert all(not (set(groups[tr].tolist()) & set(groups[te].tolist())) for (_r, _fi, tr, te) in folds)

    def test_pairs_by_design_key_when_ids_differ(self):
        X, Y, meta = _omics(n=60, signal_layer="microbiome", seed=7)
        Y.columns = [f"MBX_{i}" for i in range(60)]
        # S_i <-> MBX_i share the design key (P_i, i): build the two row blocks
        # in the same order as the index
        s_rows = [{"subject": f"P{i}", "week": i, "disease": str(meta.loc[f"S{i}", "disease"])}
                  for i in range(60)]
        mbx_rows = [{"subject": f"P{i}", "week": i, "disease": str(meta.loc[f"S{i}", "disease"])}
                    for i in range(60)]
        meta2 = pd.DataFrame(s_rows + mbx_rows,
                             index=[f"S{i}" for i in range(60)] + [f"MBX_{i}" for i in range(60)])
        with pytest.raises(ValueError, match="shared"):
            run_integration_strategy(X, Y, meta2, group_column="disease")   # IDs differ
        out = run_integration_strategy(X, Y, meta2, group_column="disease",
                                       link_by=["subject", "week"], n_repeats=1)
        assert out["n_samples"] == 60 and out["alignment"]["n_by_design"] == 60

    def test_multiclass_metric_and_determinism(self):
        rng = np.random.default_rng(8)
        n = 60
        level = rng.integers(0, 3, n)                    # three ordered disease levels
        micro = rng.gamma(4.0, 1.0, (n, 5))
        micro[:, 0] = np.asarray([100.0, 200.0, 300.0])[level] + rng.normal(0, 15.0, n)
        metab = rng.gamma(4.0, 1.0, (n, 5))
        idx = [f"S{i}" for i in range(n)]
        X = pd.DataFrame(micro, index=idx, columns=[f"bug{j}" for j in range(5)]).T
        Y = pd.DataFrame(metab, index=idx, columns=[f"met{j}" for j in range(5)]).T
        meta = pd.DataFrame({"disease": np.asarray(["ctrl", "mild", "severe"])[level]},
                            index=idx)
        out = run_integration_strategy(X, Y, meta, group_column="disease", n_splits=3,
                                       n_repeats=1)
        assert out["statistics"]["metric"] == "balanced accuracy"
        assert out["statistics"]["chance_level"] == pytest.approx(1 / 3)
        out2 = run_integration_strategy(X, Y, meta, group_column="disease", n_splits=3,
                                        n_repeats=1)
        pd.testing.assert_frame_equal(out["strategy_table"], out2["strategy_table"])
        assert out["statistics"]["best_strategy"] == out2["statistics"]["best_strategy"]

    def test_output_contract_and_json_safety(self):
        X, Y, meta = _omics(n=60, signal_layer="microbiome", seed=9)
        X0, Y0, M0 = X.copy(deep=True), Y.copy(deep=True), meta.copy(deep=True)
        out = run_integration_strategy(X, Y, meta, group_column="disease", n_repeats=1)
        for key in ("method", "module", "engine", "provenance", "parameters", "n_samples",
                    "statistics", "report_text", "significant_features", "n_significant",
                    "plot_data", "report_table", "strategy_table", "comparison_table"):
            assert key in out, key
        assert out["module"] == "integration_strategy"
        assert "Muller" in out["provenance"]["reference"]
        assert out["provenance"]["fidelity"] == "in the style of"
        # an ENGINE label names the actual software, never a paper's protocol
        assert out["engine"] == "LogisticRegression (scikit-learn)"
        assert "eight-step protocol" in out["provenance"]["reference"]
        assert len(out["significant_features"]) <= 10 and out["significant_features"]
        assert out["report_table"]["title"] and out["report_table"]["rows"]
        assert 2 <= len(out["report_text"]) <= 6
        assert any("best single-omics" in t for t in out["report_text"])
        assert any("inside each training fold" in t for t in out["report_text"])
        for v in out["statistics"].values():            # flat scalar stats card
            assert isinstance(v, (int, float, str, bool))
        assert out["plot_data"]["data"]
        payload = {k: v for k, v in out.items() if not isinstance(v, pd.DataFrame)}
        json.dumps(json.loads(json.dumps(payload)))
        json.dumps(out, default=str)
        pd.testing.assert_frame_equal(X, X0)
        pd.testing.assert_frame_equal(Y, Y0)
        pd.testing.assert_frame_equal(meta, M0)

    def test_honest_errors(self):
        X, Y, meta = _omics(n=40, signal_layer="none", seed=10)
        with pytest.raises(ValueError, match="group_column"):
            run_integration_strategy(X, Y, meta)
        with pytest.raises(ValueError, match="omics layers"):
            run_integration_strategy(X, None, meta, group_column="disease")
        with pytest.raises(ValueError, match="metadata_df"):
            run_integration_strategy(X, Y, None, group_column="disease")
        with pytest.raises(ValueError, match="unknown strategy"):
            run_integration_strategy(X, Y, meta, group_column="disease", strategies=("early", "snf"))
        with pytest.raises(ValueError, match="decisive control"):
            run_integration_strategy(X, Y, meta, group_column="disease", strategies=("early",))
        with pytest.raises(ValueError, match="single-omics models"):
            run_integration_strategy(X, Y, meta, group_column="disease",
                                     strategies=("single_microbiome", "late"))
        with pytest.raises(ValueError, match="model must be"):
            run_integration_strategy(X, Y, meta, group_column="disease", model="xgboost")

    def test_unknown_covariate_is_a_hard_error(self):
        # REGRESSION: an unresolvable covariate used to be SILENTLY dropped, so
        # the comparison ran without the requested adjustment
        X, Y, meta = _omics(n=40, signal_layer="none", seed=10)
        with pytest.raises(ValueError, match="not found"):
            run_integration_strategy(X, Y, meta, group_column="disease",
                                     covariates=["no_such_column"], n_splits=3, n_repeats=1)

    def test_comma_string_parameters(self):
        X, Y, meta = _omics(n=40, signal_layer="microbiome", seed=11)
        meta = meta.copy()
        meta["age"] = np.arange(40, dtype=float)
        meta["sex"] = ["M", "F"] * 20
        out = run_integration_strategy(X, Y, meta, group_column="disease",
                                       covariates="age,sex",
                                       strategies="single_microbiome,single_metabolome,late",
                                       n_splits=3, n_repeats=1)
        assert out["parameters"]["covariates"] == ["age", "sex"]
        assert out["parameters"]["strategies"] == ["single_microbiome", "single_metabolome", "late"]
        assert "late" in out["strategy_table"].index

    def test_negative_metabolome_error_is_module_specific(self):
        # REGRESSION: the shared helper's error used to suggest transform='zscore',
        # a parameter this module does not have
        X, Y, meta = _omics(n=40, signal_layer="none", seed=12)
        Yneg = Y.copy()
        Yneg.iloc[0, 0] = -5.0
        with pytest.raises(ValueError, match="integration_strategy") as ei:
            run_integration_strategy(X, Yneg, meta, group_column="disease", n_splits=3, n_repeats=1)
        assert "zscore" not in str(ei.value)

    def test_single_subject_column_is_a_clear_error(self):
        # REGRESSION: one unique subject used to crash inside sklearn's
        # GroupKFold with an opaque "Cannot have number of splits" error
        X, Y, meta = _omics(n=40, signal_layer="none", seed=13)
        meta = meta.copy()
        meta["subject"] = "P0"
        with pytest.raises(ValueError, match="group-safe folds are impossible"):
            run_integration_strategy(X, Y, meta, group_column="disease", subject_column="subject",
                                     n_splits=3, n_repeats=1)

    def test_transposed_table_is_rejected_with_a_clear_error(self):
        X, Y, meta = _omics(n=40, signal_layer="none", seed=14)
        with pytest.raises(ValueError, match="transposed"):
            run_integration_strategy(X.T, Y, meta, group_column="disease",
                                     n_splits=3, n_repeats=1)
