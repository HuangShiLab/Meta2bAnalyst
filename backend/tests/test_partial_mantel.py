"""partial_mantel service tests: a cross-omics association manufactured by a
shared batch variable must disappear after adjustment, a direct association must
survive it, MRM must find the true predictor, and null data must stay null.
"""
import json
import re

import numpy as np
import pandas as pd
import pytest

from app.services.partial_mantel import run_partial_mantel
from tests.same_result import assert_same_result


# ─────────────────────────────── planted-data generators

def _ids(n):
    return [f"S{i:02d}" for i in range(n)]


def _tables(micro, metab, meta_rows):
    n = micro.shape[0]
    X = pd.DataFrame(micro.T, index=[f"bug{i}" for i in range(micro.shape[1])], columns=_ids(n))
    Y = pd.DataFrame(metab.T, index=[f"met{i}" for i in range(metab.shape[1])], columns=_ids(n))
    return X, Y, pd.DataFrame(meta_rows, index=_ids(n))


def _batch_confounded(n_per=12, seed=3, shift_micro=4.0, shift_metab=40.0):
    """Both layers shift with the batch; there is no cross-omics link beyond it."""
    rng = np.random.default_rng(seed)
    n = 2 * n_per
    batch = np.array(["A"] * n_per + ["B"] * n_per)
    micro = rng.gamma(2.0, 30.0, (n, 20))
    micro[batch == "B", :10] *= shift_micro
    metab = rng.normal(100.0, 12.0, (n, 12))
    metab[batch == "B", :8] += shift_metab
    return _tables(micro, metab, {"batch": batch})


def _direct(n=24, seed=5, noise=40.0):
    """Every metabolite is a direct function of the microbiome composition
    (metabolite j tracks taxa 2j, 2j+1), so the metabolome distance structure is
    driven by the microbiome; a random 'site' covariate is unrelated to both."""
    rng = np.random.default_rng(seed)
    micro = rng.gamma(2.0, 30.0, (n, 24))
    tss = micro / micro.sum(axis=1, keepdims=True)
    metab = np.zeros((n, 12))
    for j in range(12):
        metab[:, j] = 9000.0 * tss[:, 2 * j:2 * j + 2].sum(axis=1) + rng.normal(0.0, noise, n)
    site = rng.integers(0, 2, n)
    return _tables(micro, metab, {"site": np.where(site == 0, "north", "south")})


def _null(n=20, seed=0):
    """Independent layers plus a nuisance covariate: nothing to find."""
    rng = np.random.default_rng(seed)
    micro = rng.gamma(2.0, 30.0, (n, 20))
    metab = rng.normal(100.0, 12.0, (n, 12))
    cov = rng.integers(0, 2, n)
    return _tables(micro, metab, {"batch": np.where(cov == 0, "A", "B")})


# ─────────────────────────────── planted-signal tests

class TestPlantedAssociations:
    def test_batch_confounding_is_removed_by_partial_mantel(self):
        X, Y, meta = _batch_confounded()
        out = run_partial_mantel(X, Y, meta, covariates=["batch"], n_permutations=999)
        s = out["statistics"]
        assert s["plain_mantel_p"] < 0.05
        assert s["partial_p"] > 0.05
        assert s["n_covariates"] == 1
        assert "explained by batch" in out["verdict"]
        assert out["statistics"]["plain_mantel_r"] > out["statistics"]["partial_r"]

    def test_direct_association_survives_adjustment(self):
        X, Y, meta = _direct()
        out = run_partial_mantel(X, Y, meta, covariates=["site"], n_permutations=999)
        s = out["statistics"]
        assert s["plain_mantel_p"] < 0.05
        assert s["partial_p"] < 0.05
        assert "survives adjustment" in out["verdict"]

    def test_mrm_recovers_true_predictor_not_the_nuisance(self):
        X, Y, meta = _direct()
        out = run_partial_mantel(X, Y, meta, covariates=["site"], method="mrm", n_permutations=499)
        s = out["statistics"]
        rows = {r["term"]: r for r in out["mrm_table"]}
        bx = rows["microbiome"]["coefficient_standardised"]
        bz = rows["covariate:site"]["coefficient_standardised"]
        assert rows["microbiome"]["p_value"] < 0.05
        assert rows["covariate:site"]["p_value"] > 0.05
        assert abs(bx) > abs(bz)
        assert s["mrm_r2"] > 0.3
        assert s["mrm_r2_p"] < 0.05

    def test_null_partial_p_above_alpha_in_most_seeds(self):
        n_ok = 0
        for seed in range(1, 6):
            X, Y, meta = _null(seed=seed)
            out = run_partial_mantel(X, Y, meta, covariates=["batch"],
                                     n_permutations=199, random_state=seed)
            if out["statistics"]["partial_p"] > 0.05:
                n_ok += 1
        assert n_ok >= 4, [None] * (5 - n_ok)


# ─────────────────────────────── no covariates / methods

class TestMethodsAndCovariates:
    def test_no_covariates_partial_equals_plain(self):
        X, Y, _ = _batch_confounded()
        out = run_partial_mantel(X, Y, None, n_permutations=499)
        s = out["statistics"]
        assert s["n_covariates"] == 0
        assert s["partial_r"] == pytest.approx(s["plain_mantel_r"], abs=1e-12)
        assert s["partial_p"] == s["plain_mantel_p"]
        assert "plain Mantel" in out["verdict"]
        assert any("identical to the plain Mantel" in t for t in out["report_text"])

    def test_pearson_mantel_method_runs(self):
        X, Y, meta = _direct()
        out = run_partial_mantel(X, Y, meta, covariates=["site"], mantel_method="pearson",
                                 n_permutations=199)
        assert out["statistics"]["correlation_method"] == "pearson"
        assert out["statistics"]["plain_mantel_p"] < 0.05

    def test_mrm_without_covariates_fits_microbiome_only(self):
        X, Y, _ = _direct()
        out = run_partial_mantel(X, Y, None, method="mrm", n_permutations=199)
        terms = [r["term"] for r in out["mrm_table"]]
        assert terms == ["microbiome"]
        assert out["statistics"]["mrm_r2_p"] < 0.05


# ─────────────────────────────── pairing / honesty

class TestPairingAndHonesty:
    def test_link_by_pairs_layers_with_different_ids(self):
        X, Y, meta = _direct(n=20, seed=9)
        Y2 = Y.copy()
        Y2.columns = [f"MBX{i:02d}" for i in range(Y2.shape[1])]
        meta2 = pd.DataFrame({
            "site": list(meta["site"]) * 2,
            "subject": [f"P{i}" for i in range(Y.shape[1])] * 2,
        }, index=list(X.columns) + list(Y2.columns))
        with pytest.raises(ValueError, match="shared"):
            run_partial_mantel(X, Y2, meta2, covariates=["site"], n_permutations=199)
        out = run_partial_mantel(X, Y2, meta2, covariates=["site"], link_by=["subject"],
                                 n_permutations=499)
        assert out["n_samples"] == 20
        assert out["alignment"]["n_by_design"] == 20
        assert out["statistics"]["plain_mantel_p"] < 0.05

    def test_honest_errors(self):
        X, Y, meta = _direct()
        with pytest.raises(ValueError, match="df2"):
            run_partial_mantel(X, None)
        with pytest.raises(ValueError, match="method must be"):
            run_partial_mantel(X, Y, meta, method="bogus")
        with pytest.raises(ValueError, match="mantel_method must be"):
            run_partial_mantel(X, Y, meta, mantel_method="kendall")
        with pytest.raises(ValueError, match="covariates"):
            run_partial_mantel(X, Y, meta, covariates=["not_there"])
        with pytest.raises(ValueError, match="covariates"):
            run_partial_mantel(X, Y, None, covariates=["site"])
        bad = meta.copy()
        bad["constant"] = "A"
        with pytest.raises(ValueError, match="constant"):
            run_partial_mantel(X, Y, bad, covariates=["constant"], n_permutations=99)
        Yn = Y.copy()
        Yn.iloc[0, :] = Yn.iloc[0, :] - Yn.iloc[0, :].max() - 1.0   # guarantee negatives
        with pytest.raises(ValueError, match="negative"):
            run_partial_mantel(X, Yn, meta, covariates=["site"], n_permutations=99)
        with pytest.raises(ValueError, match="distance_1"):
            run_partial_mantel(X, Y, meta, distance_1="manhattan", n_permutations=99)


# ─────────────────────────────── contract / determinism / purity

class TestContract:
    def test_output_contract_partial_mantel(self):
        X, Y, meta = _batch_confounded()
        out = run_partial_mantel(X, Y, meta, covariates=["batch"], n_permutations=199)
        for key in ("method", "module", "engine", "provenance", "parameters", "n_samples",
                    "statistics", "report_text", "significant_features", "report_table",
                    "n_significant", "plot_data", "verdict"):
            assert key in out, key
        assert out["module"] == "partial_mantel"
        assert out["method"] == "partial_mantel"
        assert out["provenance"]["fidelity"] == "reimplementation"
        assert "Legendre" in out["provenance"]["reference"]
        assert 2 <= len(out["report_text"]) <= 6
        assert all(isinstance(t, str) and t for t in out["report_text"])
        assert 1 <= len(out["significant_features"]) <= 10
        assert out["report_table"]["rows"] and isinstance(out["report_table"]["title"], str)
        for k, v in out["statistics"].items():
            assert isinstance(v, (int, float, str, bool, type(None))), (k, type(v))
        assert out["plot_data"]["data"]
        assert len(out["plots"]) <= 4
        json.dumps(out)

    def test_output_contract_mrm(self):
        X, Y, meta = _direct()
        out = run_partial_mantel(X, Y, meta, covariates=["site"], method="mrm", n_permutations=199)
        assert out["method"] == "mrm"
        assert out["mrm_table"] is not None
        for row in out["mrm_table"]:
            assert {"term", "coefficient_standardised", "p_value"} <= set(row.keys())
        assert "mrm_r2" in out["statistics"] and "mrm_r2_p" in out["statistics"]
        assert "mrm_coefficients" in out["plots"]
        json.dumps(out)

    def test_deterministic_under_seed(self):
        X, Y, meta = _batch_confounded()
        a = run_partial_mantel(X, Y, meta, covariates=["batch"], method="mrm", n_permutations=199)
        b = run_partial_mantel(X, Y, meta, covariates=["batch"], method="mrm", n_permutations=199)
        assert_same_result(a["statistics"], b["statistics"])
        assert_same_result(a["mrm_table"], b["mrm_table"])

    def test_inputs_not_mutated(self):
        X, Y, meta = _batch_confounded()
        X0, Y0, M0 = X.copy(deep=True), Y.copy(deep=True), meta.copy(deep=True)
        run_partial_mantel(X, Y, meta, covariates=["batch"], method="mrm", n_permutations=199)
        pd.testing.assert_frame_equal(X, X0)
        pd.testing.assert_frame_equal(Y, Y0)
        pd.testing.assert_frame_equal(meta, M0)


# ─────────────────────────────── robustness (LLM-agent abuse)

class TestRobustness:
    def test_nan_metabolome_raises_clear_error(self):
        X, Y, meta = _direct()
        Yn = Y.copy()
        Yn.iloc[0, :4] = np.nan
        with pytest.raises(ValueError, match="missing"):
            run_partial_mantel(X, Yn, meta, covariates=["site"], n_permutations=99)

    def test_duplicate_sample_columns_deduped(self):
        X, Y, meta = _direct(n=16, seed=61)
        Xd = pd.concat([X, X[["S02"]].rename(columns={"S02": "S03"})], axis=1)  # duplicate ID
        out = run_partial_mantel(Xd, Y, meta, n_permutations=99)
        assert out["n_samples"] == 16
        assert out["alignment"]["n_duplicate_layer1"] == 1

    def test_covariates_accept_comma_string(self):
        X, Y, meta = _direct()
        a = run_partial_mantel(X, Y, meta, covariates="site", n_permutations=99)
        b = run_partial_mantel(X, Y, meta, covariates=["site"], n_permutations=99)
        assert_same_result(a["statistics"], b["statistics"])

    def test_swapped_table_raises_clear_error(self):
        X, Y, meta = _direct()
        with pytest.raises(ValueError, match="transposed"):
            run_partial_mantel(X.T, Y, meta, covariates=["site"], n_permutations=99)

    def test_link_by_accepts_comma_string(self):
        X, Y, meta = _direct(n=20, seed=9)
        Y2 = Y.copy()
        Y2.columns = [f"MBX{i:02d}" for i in range(Y2.shape[1])]
        meta2 = pd.DataFrame({
            "site": list(meta["site"]) * 2,
            "subject": [f"P{i}" for i in range(Y.shape[1])] * 2,
        }, index=list(X.columns) + list(Y2.columns))
        out = run_partial_mantel(X, Y2, meta2, covariates=["site"], link_by="subject",
                                 n_permutations=99)
        assert out["alignment"]["n_by_design"] == 20

    def test_n_permutations_rejects_bad_string(self):
        X, Y, meta = _direct()
        with pytest.raises(ValueError, match="integer"):
            run_partial_mantel(X, Y, meta, covariates=["site"], n_permutations="abc")

    def test_no_misattributed_protocol_step(self):
        X, Y, meta = _direct()
        out = run_partial_mantel(X, Y, meta, covariates=["site"], n_permutations=99)
        joined = " ".join(out["report_text"]) + " " + out["provenance"]["reference"] \
            + " " + out["provenance"]["note"]
        assert not re.search(r"(?i)per Muller", joined)
        assert not re.search(r"(?i)Muller[^;]*protocol step", joined)
        assert "Legendre" in out["provenance"]["reference"]
