"""mimenet service tests: the network must predict a planted (log-linear) target
on held-out samples and refuse to call noise predictable.

Synthetic truth: one metabolite is the PRODUCT of two microbes (a*b + noise);
after the log/clr transforms the relation is largely linear, so a healthy
network recovers it easily at held-out r > 0.5 -- the same protocol must leave
pure-noise metabolites unpredictable and every promise of the output contract
intact.
"""
import json

import numpy as np
import pandas as pd
import pytest

from app.services.mimenet import run_mimenet


def _planted(n=110, n_noise_microbes=6, n_noise_metabolites=3, seed=9):
    rng = np.random.default_rng(seed)
    a = rng.gamma(3.0, 1.0, (n, 2))                       # the two signal microbes
    noise_microbes = rng.gamma(2.0, 1.0, (n, n_noise_microbes))
    micro = np.hstack([a, noise_microbes])
    met_prod = 50.0 * a[:, 0] * a[:, 1] * np.exp(0.15 * rng.normal(size=n))   # product + noise
    noise_mets = 50.0 * np.exp(1.0 + 0.5 * rng.normal(size=(n, n_noise_metabolites)))
    metab = np.column_stack([met_prod, noise_mets])
    idx = [f"S{i}" for i in range(n)]
    X = pd.DataFrame(micro, index=idx, columns=[f"bug{j}" for j in range(2 + n_noise_microbes)]).T
    Y = pd.DataFrame(metab, index=idx,
                     columns=["met_prod"] + [f"met_noise{j}" for j in range(n_noise_metabolites)]).T
    return X, Y


class TestMimenet:
    def test_small_training_folds_run_without_early_stopping_and_say_so(self):
        """24 samples leave about 16 per training fold: sklearn's early-stopping
        split is one or two samples there (and refused outright below 11), which
        used to end the screen with a bare sklearn error.  Such folds now run a
        fixed number of iterations and the result says so; large folds keep the
        early stopping."""
        X, Y = _planted(n=24, seed=3)
        out = run_mimenet(X, Y, n_splits=3, n_repeats=1)
        assert out["statistics"]["early_stopping_folds"] == f"0/{out['statistics']['n_folds']}"
        assert "no early stopping" in " ".join(out["report_text"])
        assert len(out["prediction_table"]) == Y.shape[0]
        big = run_mimenet(*_planted(), n_splits=5, n_repeats=1)
        assert big["statistics"]["early_stopping_folds"] == f"{big['statistics']['n_folds']}/{big['statistics']['n_folds']}"
        assert "early stopping on a 10 % validation split" in " ".join(big["report_text"])

    def test_product_metabolite_is_predictable(self):
        X, Y = _planted()
        out = run_mimenet(X, Y)
        row = out["prediction_table"].loc[out["prediction_table"]["metabolite"] == "met_prod"]
        assert len(row) == 1
        r = float(row["r"].iloc[0])
        assert r > 0.5, f"planted product metabolite held-out r {r:.3f}"
        assert bool(row["predictable"].iloc[0]) is True
        assert out["statistics"]["best_metabolite"] == "met_prod"

    def test_noise_metabolites_are_not_predictable(self):
        X, Y = _planted()
        out = run_mimenet(X, Y)
        noise_rows = out["prediction_table"][out["prediction_table"]["metabolite"] != "met_prod"]
        assert (np.abs(np.asarray(noise_rows["r"].values, float)) < 0.3).all()
        assert not np.asarray(noise_rows["predictable"].values, bool).any()

    def test_preselect_inside_the_fold(self):
        X, Y = _planted()
        out = run_mimenet(X, Y, preselect=3)
        row = out["prediction_table"].loc[out["prediction_table"]["metabolite"] == "met_prod"]
        r = float(row["r"].iloc[0])
        assert r > 0.5, f"preselected network still finds the signal: r {r:.3f}"
        # the fold models only ever saw 3 input features
        assert float(row["n_nonzero_coefs_mean"].iloc[0]) <= 3 + 1e-9

    def test_deterministic_under_seed(self):
        X, Y = _planted(n=60)
        a = run_mimenet(X, Y, random_state=3)
        b = run_mimenet(X, Y, random_state=3)
        cols = ["r", "rho", "r2_out_of_fold", "pvalue", "n_nonzero_coefs_mean"]
        assert np.allclose(a["prediction_table"][cols].values, b["prediction_table"][cols].values)
        assert a["statistics"]["best_metabolite"] == b["statistics"]["best_metabolite"]

    def test_pairs_by_design_key_when_ids_differ(self):
        X, Y = _planted(n=60)
        n = 60
        Y.columns = [f"MBX_{i}" for i in range(n)]
        meta = pd.DataFrame({"subject": [f"P{i}" for i in range(n)] * 2},
                            index=[f"S{i}" for i in range(n)] + [f"MBX_{i}" for i in range(n)])
        with pytest.raises(ValueError, match="shared"):
            run_mimenet(X, Y)
        out = run_mimenet(X, Y, meta, link_by=["subject"])
        assert out["n_samples"] == n and out["alignment"]["n_by_design"] == n
        row = out["prediction_table"].loc[out["prediction_table"]["metabolite"] == "met_prod"]
        assert float(row["r"].iloc[0]) > 0.5

    def test_output_contract_and_json_safety(self):
        X, Y = _planted()
        out = run_mimenet(X, Y)
        for key in ("method", "module", "engine", "provenance", "parameters", "n_samples",
                    "statistics", "report_text", "significant_features", "n_significant",
                    "plot_data", "report_table", "prediction_table"):
            assert key in out, key
        assert out["module"] == "mimenet"
        assert out["engine"] == "MLPRegressor (scikit-learn), MiMeNet-style"
        assert out["provenance"]["fidelity"] == "in the style of"
        assert "MiMeNet" in out["provenance"]["reference"]
        assert all(isinstance(t, str) and t for t in out["report_text"])
        assert 2 <= len(out["report_text"]) <= 6
        assert any("not measurements" in t for t in out["report_text"])
        assert any("held-out" in t for t in out["report_text"])
        for v in out["statistics"].values():                    # flat scalar stats card
            assert isinstance(v, (int, float, str, bool))
        assert len(out["significant_features"]) <= 10
        assert isinstance(out["report_table"]["rows"], list) and out["report_table"]["rows"]
        assert out["plot_data"]["data"]
        template = out["plot_data"].get("layout", {}).get("template", "plotly_white")
        assert template == "plotly_white" or "white" in json.dumps(template, default=str)
        assert "best_scatter" in out["plots"]
        payload = {k: v for k, v in out.items() if not isinstance(v, pd.DataFrame)}
        json.dumps(json.loads(json.dumps(payload)))
        json.dumps(out, default=str)

    def test_inputs_are_not_mutated_and_errors_are_honest(self):
        X, Y = _planted(n=30)
        X0, Y0 = X.copy(deep=True), Y.copy(deep=True)
        run_mimenet(X, Y)
        pd.testing.assert_frame_equal(X, X0)
        pd.testing.assert_frame_equal(Y, Y0)
        with pytest.raises(ValueError, match="metabolome"):
            run_mimenet(X, None)
        with pytest.raises(ValueError, match="hidden_layers"):
            run_mimenet(X, Y, hidden_layers=(0, -2))

    def test_heldout_scores_use_measured_values_only(self):
        # LEAKAGE REGRESSION: imputation used to run on the FULL table before
        # the CV split and the held-out r included imputed target constants
        X, Y = _planted(n=60)
        Y = Y.copy()
        Y.iloc[0, ::4] = np.nan                    # 15 of 60 met_prod values missing
        out = run_mimenet(X, Y, n_splits=4, n_repeats=1, random_state=5)
        row = out["prediction_table"].loc[out["prediction_table"]["metabolite"] == "met_prod"]
        r_tab = float(row["r"].iloc[0])
        bo = out["best_oof"]
        obs = pd.to_numeric(bo["observed"], errors="coerce").to_numpy(float)
        pred = pd.to_numeric(bo["predicted"], errors="coerce").to_numpy(float)
        assert int((~np.isfinite(obs)).sum()) == 15
        ok = np.isfinite(obs) & np.isfinite(pred)
        r_measured = float(np.corrcoef(obs[ok], pred[ok])[0, 1])
        assert abs(r_tab - r_measured) < 1e-8

    def test_hidden_layers_and_scalars_as_strings(self):
        X, Y = _planted(n=40)
        out = run_mimenet(X, Y, hidden_layers="32,16", alpha="1e-4", preselect="3",
                          max_targets="2", min_r="0.3", random_state="42")
        assert out["parameters"]["hidden_layers"] == [32, 16]
        assert out["parameters"]["alpha"] == 1e-4
        assert out["parameters"]["preselect"] == 3
        out2 = run_mimenet(X, Y, hidden_layers="64")
        assert out2["parameters"]["hidden_layers"] == [64]

    def test_max_microbes_cap_is_disclosed(self):
        X, Y = _planted()                          # 8 microbe features
        out = run_mimenet(X, Y, max_microbes=4)
        assert out["statistics"]["n_microbes"] == 4
        assert out["statistics"]["n_microbes_dropped_by_cap"] == 4
        assert out["parameters"]["max_microbes"] == 4
        assert any("microbe features" in t for t in out["report_text"])
        assert "runtime_seconds" in out["statistics"]

    def test_transposed_table_is_rejected_with_a_clear_error(self):
        X, Y = _planted(n=30)
        meta = pd.DataFrame({"x": np.arange(30, dtype=float)},
                            index=[f"S{i}" for i in range(30)])
        with pytest.raises(ValueError, match="transposed"):
            run_mimenet(X.T, Y, meta)
