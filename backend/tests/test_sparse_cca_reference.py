"""Sparse CCA (PMA's CCA in NumPy): the unpenalised limit is the SVD, the bounds hold,
a planted support is recovered, and the reported correlations are correlations.

The module was held to behaviour tests only until the eighth blind review (2026-12-29)
asked for a reference test; writing one showed that the old implementation reported
"canonical correlations" above 1 and a deflated second component that was an artefact.
The reference implementation itself (the PMA R package) is not in the deployment image;
``test_sparse_cca_pma.py`` compares with it where it is installed.
"""
import numpy as np
import pandas as pd
import pytest

from app.services.sparse_cca import METHOD, _sparse_pair, run_sparse_cca_analysis, sparse_cca


def _standardised(A):
    return (A - A.mean(axis=0)) / A.std(axis=0, ddof=1)


@pytest.mark.parametrize("seed,shape", [(0, (60, 8, 6)), (1, (40, 30, 5)), (2, (30, 6, 25)), (3, (200, 12, 12))])
def test_unpenalised_limit_is_the_singular_value_decomposition(seed, shape):
    """With sparsity 1 the canonical vectors are the leading singular vectors of the
    standardised cross-covariance, component after component, and each correlation is
    the Pearson correlation of the two composite scores."""
    n, p1, p2 = shape
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, p1))
    Y = X @ rng.normal(size=(p1, p2)) * 0.5 + rng.normal(size=(n, p2))
    Xs, Ys = _standardised(X), _standardised(Y)
    U, s, Vt = np.linalg.svd(Xs.T @ Ys, full_matrices=False)
    u, v, c = sparse_cca(X, Y, n_components=3, sparsity_x=1.0, sparsity_y=1.0)
    for k in range(3):
        assert abs(u[:, k] @ U[:, k]) == pytest.approx(1.0, abs=1e-8)
        assert abs(v[:, k] @ Vt[k]) == pytest.approx(1.0, abs=1e-8)
        r = np.corrcoef(Xs @ u[:, k], Ys @ v[:, k])[0, 1]
        assert c[k] == pytest.approx(r, abs=1e-12)
        assert 0.0 <= c[k] <= 1.0
    # the composite correlations need not decrease (PMA deflates the cross-covariance, not the scores)


@pytest.mark.parametrize("sparsity", [0.9, 0.5, 0.2])
def test_l1_bounds_hold_and_the_solution_is_a_fixed_point(sparsity):
    rng = np.random.default_rng(11)
    n, p1, p2 = 70, 40, 30
    z = rng.normal(size=n)
    X = rng.normal(size=(n, p1))
    Y = rng.normal(size=(n, p2))
    X[:, [3, 17, 31]] += z[:, None]
    Y[:, [2, 11, 26]] += z[:, None]
    u, v, c = sparse_cca(X, Y, n_components=2, sparsity_x=sparsity, sparsity_y=sparsity)
    for k in range(2):
        assert np.linalg.norm(u[:, k]) == pytest.approx(1.0, abs=1e-12)
        assert np.linalg.norm(v[:, k]) == pytest.approx(1.0, abs=1e-12)
        assert np.abs(u[:, k]).sum() <= sparsity * np.sqrt(p1) + 1e-6
        assert np.abs(v[:, k]).sum() <= sparsity * np.sqrt(p2) + 1e-6
        if sparsity <= 0.5:
            assert (u[:, k] != 0).sum() < p1 and (v[:, k] != 0).sum() < p2
        assert 0.0 <= c[k] <= 1.0
    # a fixed point of the alternating update: one more pass from the solution changes nothing
    Xs, Ys = _standardised(X), _standardised(Y)
    d = float(((Xs @ u[:, 0]) * (Ys @ v[:, 0])).sum())
    Xr = np.vstack([Xs, np.sqrt(d) * u[:, 0][None, :]])
    Yr = np.vstack([Ys, -np.sqrt(d) * v[:, 0][None, :]])
    u1, v1 = _sparse_pair(Xs, Ys, v[:, 0], sparsity * np.sqrt(p1), sparsity * np.sqrt(p2), 1, 1e-6)
    assert np.abs(u1 - u[:, 0]).max() < 1e-6 and np.abs(v1 - v[:, 0]).max() < 1e-6   # the bisection stops at 1e-6
    u2, v2 = _sparse_pair(Xr, Yr, v[:, 1], sparsity * np.sqrt(p1), sparsity * np.sqrt(p2), 1, 1e-6)
    assert np.abs(u2 - u[:, 1]).max() < 1e-6 and np.abs(v2 - v[:, 1]).max() < 1e-6


def test_planted_support_is_recovered_where_the_dense_solution_spreads():
    """Three features of each block share one latent factor. At sparsity 0.3 the module's
    support holds all three on each side and little else; the dense solution puts weight
    on every feature; at sparsity 0.15 the single feature kept on each side is a planted one."""
    for seed in range(6):
        rng = np.random.default_rng(seed)
        n, p1, p2 = 80, 40, 30
        z = rng.normal(size=n)
        sx, sy = rng.choice(p1, 3, replace=False), rng.choice(p2, 3, replace=False)
        X, Y = rng.normal(size=(n, p1)), rng.normal(size=(n, p2))
        X[:, sx] += 0.8 * z[:, None]
        Y[:, sy] += 0.8 * z[:, None]
        u, v, c = sparse_cca(X, Y, n_components=1, sparsity_x=0.3, sparsity_y=0.3)
        nx, ny = set(np.flatnonzero(u[:, 0])), set(np.flatnonzero(v[:, 0]))
        assert set(sx) <= nx and set(sy) <= ny, (seed, sorted(nx), sorted(ny))
        assert len(nx) <= 7 and len(ny) <= 4, (seed, len(nx), len(ny))
        assert c[0] > 0.6
        u, v, _ = sparse_cca(X, Y, n_components=1, sparsity_x=1.0, sparsity_y=1.0)
        assert (u[:, 0] != 0).sum() == p1 and (v[:, 0] != 0).sum() == p2
        u, v, _ = sparse_cca(X, Y, n_components=1, sparsity_x=0.15, sparsity_y=0.15)
        assert set(np.flatnonzero(u[:, 0])) <= set(sx) and set(np.flatnonzero(v[:, 0])) <= set(sy)


def test_run_states_its_method_and_its_validation_status():
    rng = np.random.default_rng(5)
    n = 50
    mb = pd.DataFrame(rng.normal(size=(n, 9)), index=[f"s{i}" for i in range(n)], columns=[f"g{j}" for j in range(9)])
    z = rng.normal(size=n)
    mt = pd.DataFrame(rng.normal(size=(n, 7)), index=mb.index, columns=[f"m{j}" for j in range(7)])
    mt[mt.columns[0]] += z
    mb[mb.columns[0]] += z
    res = run_sparse_cca_analysis(mb, mt, None, {"n_permutations": 19})
    assert res["method"] == METHOD
    assert res["engine"] == "numpy::PMD-CCA"
    assert res["validation"]["planted_and_reference_tests"] is True
    assert "PMA" in res["validation"]["reference_equivalence_test"]
    assert all(0.0 <= c <= 1.0 for c in res["canonical_correlations"])
    assert all(0.0 <= p <= 1.0 for p in res["pvalues"])
    assert len(res["canonical_correlations"]) == len(res["pvalues"]) == res["n_components"]
