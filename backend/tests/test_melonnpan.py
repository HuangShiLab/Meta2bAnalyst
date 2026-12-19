"""melonnpan service tests: planted metabolites must be predictable on held-out samples.

Synthetic truth: one metabolite is a sparse linear function of 3 microbes
(a power-law mixture, i.e. linear after log/clr) plus noise; the rest are pure
noise.  A correct screen finds the planted metabolite at held-out r well above
chance, leaves the noise metabolites unpredictable, and keeps every promise of
the output contract (out-of-fold scores, deterministic, JSON-safe, inputs
untouched).
"""
import json

import numpy as np
import pandas as pd
import pytest

from app.services.melonnpan import run_melonnpan, wilson_interval


def _planted(n=80, n_noise_microbes=7, n_noise_metabolites=3, seed=5):
    rng = np.random.default_rng(seed)
    a = rng.gamma(3.0, 1.0, (n, 3))                       # the three signal microbes
    noise_microbes = rng.gamma(2.0, 1.0, (n, n_noise_microbes))
    micro = np.hstack([a, noise_microbes])
    # met_signal = a0^0.8 * a1^0.7 / a2^0.9 * noise -> linear in the microbe logs
    signal = 0.8 * np.log(a[:, 0]) + 0.7 * np.log(a[:, 1]) - 0.9 * np.log(a[:, 2])
    met_signal = 100.0 * np.exp(signal + 0.35 * rng.normal(size=n))
    noise_mets = 100.0 * np.exp(1.0 + 0.6 * rng.normal(size=(n, n_noise_metabolites)))
    metab = np.column_stack([met_signal, noise_mets])
    idx = [f"S{i}" for i in range(n)]
    X = pd.DataFrame(micro, index=idx, columns=[f"bug{j}" for j in range(3 + n_noise_microbes)]).T
    Y = pd.DataFrame(metab, index=idx,
                     columns=["met_signal"] + [f"met_noise{j}" for j in range(n_noise_metabolites)]).T
    return X, Y


class TestMelonnpan:
    def test_sparse_linear_metabolite_is_predictable(self):
        X, Y = _planted()
        out = run_melonnpan(X, Y)
        row = out["prediction_table"].loc[out["prediction_table"]["metabolite"] == "met_signal"]
        assert len(row) == 1
        r = float(row["r"].iloc[0])
        assert r > 0.6, f"planted metabolite held-out r {r:.3f}"
        assert bool(row["predictable"].iloc[0]) is True
        assert out["statistics"]["n_predictable"] >= 1
        assert out["statistics"]["best_metabolite"] == "met_signal"

    def test_noise_metabolite_is_not_predictable(self):
        X, Y = _planted()
        out = run_melonnpan(X, Y)
        row = out["prediction_table"].loc[out["prediction_table"]["metabolite"] == "met_noise0"]
        r = float(row["r"].iloc[0])
        assert abs(r) < 0.3, f"noise metabolite held-out r {r:.3f}"
        assert bool(row["predictable"].iloc[0]) is False
        # fraction and its Wilson interval bracket the count
        s = out["statistics"]
        assert s["fraction_predictable"] == pytest.approx(s["n_predictable"] / s["n_targets"])
        assert s["fraction_predictable_ci_low"] <= s["fraction_predictable"] <= s["fraction_predictable_ci_high"]

    def test_wilson_interval_known_values(self):
        lo, hi = wilson_interval(7, 10)
        assert lo == pytest.approx(0.3968, abs=1e-3)
        assert hi == pytest.approx(0.8922, abs=1e-3)
        lo0, hi0 = wilson_interval(0, 10)
        assert lo0 == pytest.approx(0.0, abs=1e-9)
        assert 0.0 < hi0 < 0.28
        lo10, hi10 = wilson_interval(10, 10)
        assert 0.72 < lo10 < 1.0 and hi10 == pytest.approx(1.0, abs=1e-9)

    def test_top_k_feature_selection_inside_the_fold(self):
        X, Y = _planted()
        out = run_melonnpan(X, Y, top_k_predictors=3)
        row = out["prediction_table"].loc[out["prediction_table"]["metabolite"] == "met_signal"]
        r = float(row["r"].iloc[0])
        assert r > 0.5, f"top-k selection kept the signal: r {r:.3f}"
        assert bool(row["predictable"].iloc[0]) is True
        # only 3 microbes could enter each model
        assert float(row["n_nonzero_coefs_mean"].iloc[0]) <= 3 + 1e-9

    def test_deterministic_under_seed(self):
        X, Y = _planted(n=60)
        a = run_melonnpan(X, Y, random_state=7)
        b = run_melonnpan(X, Y, random_state=7)
        cols = ["r", "rho", "r2_out_of_fold", "pvalue", "n_nonzero_coefs_mean"]
        assert np.allclose(a["prediction_table"][cols].values, b["prediction_table"][cols].values)
        assert list(a["statistics"]["best_metabolite"]) == list(b["statistics"]["best_metabolite"])

    def test_max_targets_caps_by_variance(self):
        X, Y = _planted()
        out = run_melonnpan(X, Y, max_targets=2)
        assert out["n_targets"] == 2 and out["statistics"]["targets_capped"] is True
        assert out["n_targets_dropped_by_cap"] == out["statistics"]["n_targets_before_cap"] - 2
        assert "met_signal" in set(out["prediction_table"]["metabolite"])   # highest variance kept

    def test_pairs_by_design_key_when_ids_differ(self):
        X, Y = _planted(n=60)
        n = 60
        Y.columns = [f"MBX_{i}" for i in range(n)]
        meta = pd.DataFrame({"subject": [f"P{i}" for i in range(n)] * 2},
                            index=[f"S{i}" for i in range(n)] + [f"MBX_{i}" for i in range(n)])
        with pytest.raises(ValueError, match="shared"):
            run_melonnpan(X, Y)                          # unlike IDs: nothing shared
        out = run_melonnpan(X, Y, meta, link_by=["subject"])
        assert out["n_samples"] == n and out["alignment"]["n_by_design"] == n
        row = out["prediction_table"].loc[out["prediction_table"]["metabolite"] == "met_signal"]
        assert float(row["r"].iloc[0]) > 0.5

    def test_output_contract_and_json_safety(self):
        X, Y = _planted()
        out = run_melonnpan(X, Y)
        for key in ("method", "module", "engine", "provenance", "parameters", "n_samples",
                    "statistics", "report_text", "significant_features", "n_significant",
                    "plot_data", "report_table", "prediction_table"):
            assert key in out, key
        assert out["module"] == "melonnpan"
        assert out["engine"] == "ElasticNetCV (scikit-learn), MelonnPan-style"
        assert out["provenance"]["fidelity"] == "in the style of"
        assert "MelonnPan" in out["provenance"]["reference"]
        assert all(isinstance(t, str) and t for t in out["report_text"])
        assert 2 <= len(out["report_text"]) <= 6
        assert any("not measurements" in t for t in out["report_text"])
        assert any("out-of-fold" in t or "held-out" in t for t in out["report_text"])
        # statistics is a flat card of scalars
        for v in out["statistics"].values():
            assert isinstance(v, (int, float, str, bool))
        assert len(out["significant_features"]) <= 10
        assert isinstance(out["report_table"]["rows"], list) and out["report_table"]["rows"]
        assert out["plot_data"]["data"]
        template = out["plot_data"].get("layout", {}).get("template", "plotly_white")
        assert template == "plotly_white" or "white" in json.dumps(template, default=str)
        assert "best_scatter" in out["plots"]
        # the sanitised payload (DataFrames excluded) must be plain JSON
        payload = {k: v for k, v in out.items() if not isinstance(v, pd.DataFrame)}
        json.dumps(json.loads(json.dumps(payload)))
        json.dumps(out, default=str)                          # full result serialisable

    def test_inputs_are_not_mutated(self):
        X, Y = _planted()
        X0, Y0 = X.copy(deep=True), Y.copy(deep=True)
        run_melonnpan(X, Y)
        pd.testing.assert_frame_equal(X, X0)
        pd.testing.assert_frame_equal(Y, Y0)

    def test_honest_errors(self):
        X, Y = _planted(n=20)
        with pytest.raises(ValueError, match="metabolome"):
            run_melonnpan(X, None)
        with pytest.raises(ValueError, match="microbe_transform"):
            run_melonnpan(X, Y, microbe_transform="bogus")
        with pytest.raises(ValueError, match="non-negative"):
            run_melonnpan(-X.abs(), Y)                        # clr refuses negative input

    def test_heldout_scores_use_measured_values_only(self):
        # LEAKAGE REGRESSION: missing metabolite values used to be filled with
        # the full-table feature mean BEFORE the CV split, and the held-out r
        # was computed against those imputed constants.  The protocol must
        # impute inside the training fold and score measured samples only.
        X, Y = _planted(n=60)
        Y = Y.copy()
        Y.iloc[0, ::4] = np.nan                    # 15 of 60 met_signal values missing
        out = run_melonnpan(X, Y, n_splits=4, n_repeats=1, random_state=7)
        row = out["prediction_table"].loc[out["prediction_table"]["metabolite"] == "met_signal"]
        r_tab = float(row["r"].iloc[0])
        bo = out["best_oof"]
        obs = pd.to_numeric(bo["observed"], errors="coerce").to_numpy(float)
        pred = pd.to_numeric(bo["predicted"], errors="coerce").to_numpy(float)
        n_missing = int((~np.isfinite(obs)).sum())
        assert n_missing == 15, "unmeasured samples must stay missing in best_oof"
        ok = np.isfinite(obs) & np.isfinite(pred)
        r_measured = float(np.corrcoef(obs[ok], pred[ok])[0, 1])
        assert abs(r_tab - r_measured) < 1e-8, \
            f"reported r {r_tab} must equal the r over MEASURED pairs only {r_measured}"
        assert bool(row["predictable"].iloc[0]) is True

    def test_inner_cv_parameter_reports_the_protocol_actually_used(self):
        # REGRESSION: parameters['inner_cv'] used to be hardcoded 5 while small
        # runs shrink the inner CV (n=12 -> train ~9 -> inner 3)
        X, Y = _planted(n=12)
        out = run_melonnpan(X, Y, n_splits=5, n_repeats=1, random_state=3)
        n_train = 12 * (out["statistics"]["n_splits"] - 1) // out["statistics"]["n_splits"]
        expected_inner = max(2, min(5, n_train // 3))
        assert out["parameters"]["inner_cv"] == expected_inner
        assert out["statistics"]["inner_cv"] == expected_inner

    def test_scalar_and_comma_string_l1_ratio_grid_and_string_random_state(self):
        X, Y = _planted(n=24)
        out = run_melonnpan(X, Y, l1_ratio_grid=0.5, random_state="42")
        assert out["parameters"]["l1_ratio_grid"] == [0.5]
        out = run_melonnpan(X, Y, l1_ratio_grid="0.1,0.9", random_state="42")
        assert out["parameters"]["l1_ratio_grid"] == [0.1, 0.9]
        with pytest.raises(ValueError, match="l1_ratio_grid"):
            run_melonnpan(X, Y, l1_ratio_grid=1.5)

    def test_max_microbes_cap_is_disclosed(self):
        X, Y = _planted()                          # 10 microbe features
        out = run_melonnpan(X, Y, max_microbes=4)
        assert out["statistics"]["n_microbes"] == 4
        assert out["statistics"]["n_microbes_before_cap"] == 10
        assert out["statistics"]["n_microbes_dropped_by_cap"] == 6
        assert out["parameters"]["max_microbes"] == 4
        assert any("microbe features" in t for t in out["report_text"])
        assert "runtime_seconds" in out["statistics"]

    def test_transposed_table_is_rejected_with_a_clear_error(self):
        X, Y = _planted(n=30)
        meta = pd.DataFrame({"x": np.arange(30, dtype=float)},
                            index=[f"S{i}" for i in range(30)])
        with pytest.raises(ValueError, match="transposed"):
            run_melonnpan(X.T, Y, meta)
