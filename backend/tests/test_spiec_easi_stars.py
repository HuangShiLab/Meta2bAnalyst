"""SPIEC-EASI's Python engine follows the reference package's steps.

The platform image has no SpiecEasi build, so ``python::spiec-easi`` is the engine every
run uses.  Before 2026-12-28 its StARS step took the lambda of the highest mean selection
frequency -- the densest end of the path -- so the "sparse" network of the bundled gingival
cohort had all 990 possible edges, and a cold Lasso fit per lambda per node ran the
843-sample public demo past the fifteen-minute limit.  These tests pin the selection rule
to pulsar's and huge's code, the path to cold fits, and the recovery of planted edges.
"""
import inspect

import numpy as np
import pandas as pd
import pytest

from app.services import spiec_easi as sp


def _planted(n=800, p=24, pairs=6, blocks=2, a=0.5, pair_w=0.5, depth=20000, seed=3):
    """Counts from a sparse Gaussian model: `pairs` isolated pairs with precision entry -pair_w and `blocks`
    equicorrelated blocks of five with off-diagonal a; the other features independent. Returns features x samples
    and the true edge matrix."""
    rng = np.random.default_rng(seed)
    omega = np.eye(p)
    for k in range(pairs):
        i, j = 2 * k, 2 * k + 1
        omega[i, j] = omega[j, i] = -pair_w
    for b in range(blocks):
        idx = np.arange(12 + b * 5, 12 + b * 5 + 5)
        for i in idx:
            for j in idx:
                if i != j:
                    omega[i, j] = a
    truth = (omega != 0) & ~np.eye(p, dtype=bool)
    z = rng.multivariate_normal(np.zeros(p), np.linalg.inv(omega), size=n)
    comp = np.exp(z)
    comp /= comp.sum(axis=1, keepdims=True)
    counts = np.array([rng.multinomial(depth, c) for c in comp])
    return pd.DataFrame(counts.T, index=[f"otu{i:02d}" for i in range(p)],
                        columns=[f"s{k}" for k in range(n)]), truth


def _edges(out, features):
    return np.array([[bool(out["adjacency_matrix"][a][b]) for b in features] for a in features])


def test_stars_index_is_the_densest_lambda_before_the_instability_crosses():
    assert sp._stars_index(np.array([0.01, 0.03, 0.06, 0.10]), 0.05) == 1
    assert sp._stars_index(np.array([0.06, 0.10]), 0.05) == 0            # crosses at the sparsest lambda
    assert sp._stars_index(np.array([0.01, 0.02, 0.03]), 0.05) == 2      # never crosses: the densest


def test_instability_is_pulsar_formula_over_the_whole_matrix():
    theta = np.zeros((1, 4, 4))
    theta[0, 0, 1] = theta[0, 1, 0] = 0.5
    theta[0, 2, 3] = theta[0, 3, 2] = 0.5
    # two edges at 0.5 on each side of the diagonal: sum theta(1 - theta) = 4 x 0.25
    assert sp._instability(theta).tolist() == pytest.approx([4 * 1.0 / (4 * 3)])


def test_subsample_size_follows_pulsar_rule():
    assert sp._subsample_size(261, None) == 161            # floor(10 sqrt(261))
    assert sp._subsample_size(100, None) == 80             # 0.8 n when n <= 144
    assert sp._subsample_size(261, 0.5) == 130
    with pytest.raises(ValueError):
        sp._subsample_size(261, 1.0)


def test_defaults_are_the_reference_values():
    sig = inspect.signature(sp.run_spiec_easi).parameters
    assert sig["lambda_min_ratio"].default == 1e-3          # SpiecEasi
    assert sig["rep_num"].default == 20
    assert sig["stars_threshold"].default == 0.05           # what spiec.easi passes to pulsar
    assert sig["nlambda"].default == 40                     # finer than SpiecEasi's 20 (see the docstring)


def test_neighborhood_path_agrees_with_one_cold_fit_per_lambda():
    rng = np.random.default_rng(1)
    X = rng.normal(size=(60, 7))
    X[:, 1] += 0.8 * X[:, 0]
    X[:, 5] -= 0.7 * X[:, 4]
    lambdas = np.array([0.5, 0.3, 0.2, 0.1, 0.05, 0.02])
    path = sp._meinshausen_buhlmann_path(X, lambdas)

    from sklearn.linear_model import Lasso
    Xs = (X - X.mean(0)) / X.std(0)
    cold = np.zeros_like(path)
    for i in range(X.shape[1]):
        mask = np.arange(X.shape[1]) != i
        for li, lam in enumerate(lambdas):
            cold[li, i, mask] = Lasso(alpha=lam, max_iter=5000, fit_intercept=False).fit(Xs[:, mask], Xs[:, i]).coef_
    assert np.abs(path - cold).max() < 5e-3
    # the selected edges are the same wherever a coefficient is not negligible
    assert np.array_equal(np.abs(path) > 1e-2, np.abs(cold) > 1e-2)


def test_planted_edges_are_recovered_and_the_network_is_far_from_complete():
    df, truth = _planted()
    out = sp.run_spiec_easi(df)                        # the defaults: mb, nlambda 40, rep_num 20, threshold 0.05
    est = _edges(out, list(df.index))
    n_possible = 24 * 23 // 2
    assert out["engine"] == "python::spiec-easi"
    # every planted pair is in the network, and what is in the network is almost all planted
    pairs = np.zeros_like(truth)
    for k in range(6):
        pairs[2 * k, 2 * k + 1] = pairs[2 * k + 1, 2 * k] = True
    assert (est & pairs).sum() == pairs.sum()
    tp = (est & truth).sum() // 2
    assert tp / (est.sum() // 2) >= 0.8
    assert out["n_edges"] == est.sum() // 2
    assert out["n_edges"] <= n_possible // 2            # before the fix: every possible edge
    # the selection is a crossing on the path, not the dense end, and the instability is the recorded one
    assert 0 <= out["best_lambda_index"] < len(out["lambda_path"]) - 1
    assert out["stability_scores"][out["best_lambda_index"]] < 0.05 <= out["stability_scores"][out["best_lambda_index"] + 1]
    assert out["selection"]["subsample_size"] == int(np.floor(10 * np.sqrt(800)))
    assert all(np.diff(out["stability_scores"]) >= -1e-12)
    assert not [w for w in out["warnings"] if "failed" in w]
    # the network's partial correlations are non-zero where there is an edge
    pc = np.array([[out["partial_correlation"][a][b] for b in df.index] for a in df.index])
    assert np.all(np.abs(pc[est.astype(bool)]) > 1e-6)
    assert np.all(pc[~est.astype(bool)] == 0)


def test_the_gingival_cohort_no_longer_returns_every_possible_edge():
    # a compositional table with weak structure: the selection must stay far from the dense end
    rng = np.random.default_rng(5)
    p = 30
    z = rng.normal(size=(300, p))
    z[:, 3:6] += 0.5 * z[:, [2]]
    comp = np.exp(z)
    comp /= comp.sum(1, keepdims=True)
    counts = np.array([rng.multinomial(5000, c) for c in comp])
    df = pd.DataFrame(counts.T, index=[f"g{i}" for i in range(p)], columns=[f"s{k}" for k in range(300)])
    out = sp.run_spiec_easi(df, method="mb")
    assert out["n_edges"] < 0.5 * out["possible_edges"]


def test_a_failed_glasso_fit_is_reported_not_returned_as_an_empty_graph(monkeypatch):
    import sklearn.covariance

    def fail(self, X, y=None):
        raise RuntimeError("no convergence")

    monkeypatch.setattr(sklearn.covariance.GraphicalLasso, "fit", fail)
    df, _ = _planted(n=200)
    with pytest.raises(ValueError, match="failed in every subsample fit"):
        sp.run_spiec_easi(df, method="glasso", rep_num=2, nlambda=5)


def test_a_relative_abundance_table_is_named_in_a_warning():
    df, _ = _planted(n=300)
    prop = df / df.sum(axis=0)
    out = sp.run_spiec_easi(prop, method="mb", rep_num=5, nlambda=10)
    assert any("relative abundances" in w for w in out["warnings"])
    assert not any("count table" in w for w in sp.run_spiec_easi(df, method="mb", rep_num=5, nlambda=10)["warnings"])
    percent = prop * 100
    assert any("not counts" in w for w in sp.run_spiec_easi(percent, method="mb", rep_num=5, nlambda=10)["warnings"])


def test_executor_binding_passes_the_selection_parameters():
    from app.agent.executor import _get_module_function
    df, _ = _planted(n=300, pairs=2, blocks=1)
    run = _get_module_function("spiec_easi")
    out = run(df, stars_threshold=0.1, rep_num=5, nlambda=10)
    assert out["selection"]["threshold"] == 0.1
    assert out["selection"]["rep_num"] == 5
    assert len(out["lambda_path"]) == 10
