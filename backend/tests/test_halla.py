"""halla service tests.

Planted truth (seeded): two independent co-varying modules -- microbes
A1..A5 with metabolites B1..B5 (shared latent factor a) and microbes C1..C5
with metabolites D1..D5 (shared latent factor c) -- in a background of
noise features.  HAllA must recover the planted pairs with precision >= 0.9
and recall >= 0.7 while testing far fewer than all pairs; pure noise must
yield almost nothing.
"""
import json

import numpy as np
import pandas as pd
import pytest

from app.services.halla import run_halla
from tests.same_result import assert_same_result

N = 100


def _sig(z):
    return 1.0 / (1.0 + np.exp(-z))


def _modules(n=N, seed=23):
    """Features x samples tables; planted = all (A_i, B_j) and (C_i, D_j) pairs."""
    rng = np.random.default_rng(seed)
    a = rng.normal(size=n)                        # latent of module A/B
    c = rng.normal(size=n)                        # latent of module C/D (independent)
    # microbes: planted features are a small, latent-driven share of the row;
    # a dominant stable backbone keeps the CLR squeeze negligible
    share_a = 0.020 + 0.012 * _sig(1.3 * a[:, None] + 0.3 * rng.normal(size=(n, 5)))
    share_c = 0.020 + 0.012 * _sig(1.3 * c[:, None] + 0.3 * rng.normal(size=(n, 5)))
    n_noise_m = 28
    base = rng.dirichlet(np.full(n_noise_m, 40.0)) * 0.84
    noise_m = base[None, :] * np.exp(0.15 * rng.normal(size=(n, n_noise_m)))
    props = np.column_stack([share_a, share_c, noise_m])
    props = props / props.sum(axis=1, keepdims=True)
    micro = rng.multinomial(20000, props).astype(float)          # samples x features

    met_b = 500.0 * np.exp(0.85 * a[:, None] + 0.4 * rng.normal(size=(n, 5)))
    met_d = 500.0 * np.exp(0.85 * c[:, None] + 0.4 * rng.normal(size=(n, 5)))
    noise_t = 400.0 * np.exp(0.35 * rng.normal(size=(n, 28)))
    metab = np.column_stack([met_b, met_d, noise_t])

    samples = [f"S{i}" for i in range(n)]
    cols_m = [f"A{i + 1}" for i in range(5)] + [f"C{i + 1}" for i in range(5)] \
        + [f"nm_{k}" for k in range(n_noise_m)]
    cols_t = [f"B{i + 1}" for i in range(5)] + [f"D{i + 1}" for i in range(5)] \
        + [f"nt_{k}" for k in range(28)]
    X = pd.DataFrame(micro.T, index=cols_m, columns=samples)
    Y = pd.DataFrame(metab.T, index=cols_t, columns=samples)
    planted = {(f"A{i}", f"B{j}") for i in range(1, 6) for j in range(1, 6)} | \
              {(f"C{i}", f"D{j}") for i in range(1, 6) for j in range(1, 6)}
    return X, Y, planted


def _pure_noise(n=N, seed=5):
    rng = np.random.default_rng(seed)
    base = rng.dirichlet(np.full(20, 30.0))
    noise_m = base[None, :] * np.exp(0.2 * rng.normal(size=(n, 20)))
    props = noise_m / noise_m.sum(axis=1, keepdims=True)
    micro = rng.multinomial(20000, props).astype(float)
    metab = 400.0 * np.exp(0.35 * rng.normal(size=(n, 20)))
    samples = [f"S{i}" for i in range(n)]
    X = pd.DataFrame(micro.T, index=[f"nm_{k}" for k in range(20)], columns=samples)
    Y = pd.DataFrame(metab.T, index=[f"nt_{k}" for k in range(20)], columns=samples)
    return X, Y


class TestHalla:
    def test_planted_modules_recovered_with_precision_and_recall(self):
        # 300 permutations: with 100 the floor p-value 1/101 is too coarse for
        # the per-level BH over the handful of tests at the top levels
        X, Y, planted = _modules()
        out = run_halla(X, Y, n_permutations=300)
        pairs = out["pairs"]
        assert len(pairs) > 0
        rep = {(r["microbe"], r["metabolite"]) for _, r in pairs.iterrows()}
        tp = len(rep & planted)
        precision = tp / len(rep)
        recall = tp / len(planted)
        assert precision >= 0.9, f"precision {precision:.2f}; false positives: {sorted(rep - planted)}"
        assert recall >= 0.7, f"recall {recall:.2f}"
        # every reported pair passes the threshold and the table is sorted by q
        assert (pairs["padj"] < 0.05).all()
        assert pairs["padj"].is_monotonic_increasing
        # the cluster summary records significant cluster pairs
        assert out["statistics"]["n_significant_clusters"] >= 1
        assert len(out["clusters"]) == out["statistics"]["n_significant_clusters"]
        assert (out["clusters"]["size_x"] >= 1).all() and (out["clusters"]["size_y"] >= 1).all()

    def test_far_fewer_tests_than_all_pairs(self):
        X, Y, _ = _modules()
        out = run_halla(X, Y, n_permutations=300)
        s = out["statistics"]
        assert s["n_all_pairs"] == 38 * 38                  # 5+5+28 features per layer
        assert s["n_tests_performed"] < 0.3 * s["n_all_pairs"]
        assert abs(s["fraction_of_all_pairs_tested"] - s["n_tests_performed"] / s["n_all_pairs"]) < 1e-9
        assert s["fraction_of_all_pairs_tested"] < 0.3

    def test_pure_noise_yields_almost_nothing(self):
        X, Y = _pure_noise()
        out = run_halla(X, Y)
        s = out["statistics"]
        assert s["n_significant_pairs"] <= 2, s
        assert s["n_leaf_pairs_reached"] <= 5, s
        # permutation p-values cannot undercut the +1 floor
        if len(out["pairs"]):
            assert (out["pairs"]["pvalue"] >= s["pvalue_floor"] - 1e-12).all()
        assert out["n_significant"] == s["n_significant_pairs"]

    def test_deterministic_under_seed(self):
        X, Y, _ = _modules(seed=9)
        a = run_halla(X, Y)
        b = run_halla(X, Y)
        pd.testing.assert_frame_equal(a["pairs"], b["pairs"])
        assert_same_result(a["correlations"], b["correlations"])
        # a different seed permutes the null but the observed correlations stay
        c = run_halla(X, Y, random_state=43)
        np.testing.assert_allclose(c["correlations"].to_numpy(), a["correlations"].to_numpy())

    def test_link_by_pairs_samples_when_ids_differ(self):
        X, Y, planted = _modules()
        Y2 = Y.copy()
        Y2.columns = [f"MBX_{i}" for i in range(N)]
        link_meta = pd.DataFrame(
            {"subject": [f"P{i}" for i in range(N)] * 2},
            index=[f"S{i}" for i in range(N)] + [f"MBX_{i}" for i in range(N)])
        with pytest.raises(ValueError, match="shared"):
            run_halla(X, Y2)
        out = run_halla(X, Y2, link_meta, link_by=["subject"], n_permutations=300)
        assert out["n_samples"] == N and out["alignment"]["n_by_design"] == N
        rep = {(r["microbe"], r["metabolite"]) for _, r in out["pairs"].iterrows()}
        assert rep and len(rep & planted) >= 1

    def test_output_contract_no_mutation(self):
        X, Y, _ = _modules(seed=11)
        X0, Y0 = X.copy(), Y.copy()
        out = run_halla(X, Y, n_permutations=300)
        for key in ("method", "module", "engine", "provenance", "parameters", "n_samples",
                    "statistics", "report_text", "significant_features", "report_table",
                    "n_significant", "plot_data", "plots"):
            assert key in out, key
        assert out["module"] == "halla" and out["engine"] == "halla-python"
        assert out["provenance"]["fidelity"] == "reimplementation"
        assert "HAllA" in out["provenance"]["reference"]
        # verified DOI; the review is cited for the research question only
        assert "doi:10.1093/bioinformatics/btac232" in out["provenance"]["reference"]
        assert "eight-step protocol" in out["provenance"]["reference"]
        assert 2 <= len(out["report_text"]) <= 6
        assert any("all-against-all" in t for t in out["report_text"])
        assert any("permutation" in t.lower() for t in out["report_text"])
        assert all(isinstance(v, (bool, int, float, str)) or v is None
                   for v in out["statistics"].values())
        assert len(out["significant_features"]) <= 10
        assert out["report_table"]["title"] and out["report_table"]["rows"]
        assert out["plot_data"]["data"] and out["plots"]["heatmap_significant"]["data"]
        assert "root_null_calibration" in out["plots"]
        # inputs untouched
        pd.testing.assert_frame_equal(X, X0)
        pd.testing.assert_frame_equal(Y, Y0)
        # JSON-safe apart from the DataFrames
        json.dumps({k: v for k, v in out.items() if not isinstance(v, pd.DataFrame)},
                   allow_nan=False)

    def test_honest_errors(self):
        X, Y, _ = _modules()
        with pytest.raises(ValueError, match="metabolome"):
            run_halla(X)
        with pytest.raises(ValueError, match="unknown correlation"):
            run_halla(X, Y, correlation="mic")
        with pytest.raises(ValueError, match="too small"):
            run_halla(X, Y, n_permutations=5)
        with pytest.raises(ValueError, match="min_cluster_size"):
            run_halla(X, Y, min_cluster_size=1)
        Yneg = Y.copy()
        Yneg.iloc[0, 0] = -3.0
        with pytest.raises(ValueError, match="negative"):
            run_halla(X, Yneg)
        Y2 = Y.copy()
        Y2.columns = [f"Z{i}" for i in range(N)]
        with pytest.raises(ValueError, match="shared"):
            run_halla(X, Y2)

    def test_string_parameters_are_coerced_and_fdr_validated(self):
        X, Y, _ = _modules()
        out = run_halla(X, Y, n_permutations="50", min_cluster_size="2", max_features="5",
                        fdr="0.1", random_state="42")
        assert out["statistics"]["n_microbes"] == 5 and out["statistics"]["n_metabolites"] == 5
        assert out["parameters"]["fdr"] == 0.1
        with pytest.raises(ValueError, match="fdr"):
            run_halla(X, Y, n_permutations=50, fdr="0")

    def test_one_feature_layer(self):
        X, Y, _ = _modules()
        out = run_halla(X.iloc[[0]].copy(), Y.iloc[[0]].copy(), n_permutations=20,
                        min_cluster_size=2)
        assert out["statistics"]["n_tests_performed"] == 1
        assert out["statistics"]["n_all_pairs"] == 1

    def test_transposed_table_is_rejected_with_a_clear_error(self):
        X, Y, _ = _modules()
        meta = pd.DataFrame({"x": np.arange(N, dtype=float)},
                            index=[f"S{i}" for i in range(N)])
        with pytest.raises(ValueError, match="transposed"):
            run_halla(X.T, Y, meta)
