"""Sparse CCA against PMA itself (the reference implementation), where PMA is installed.

The deployment image does not carry PMA, so this test runs only where the package is
present (a throwaway container with ``install.packages("PMA")``, as in the paper's
record of 2026-12-29). It calls ``CCA()`` from R with the same penalties and requires
the same canonical vectors (up to sign), the same composite correlations and the same
order of components as the NumPy reimplementation.
"""
import numpy as np
import pytest

# rpy2 is in the deployment image and absent on the CI runner: skip the module there instead of failing collection
pytest.importorskip("rpy2.robjects", reason="rpy2 is not installed in this environment")
import rpy2.robjects as ro  # noqa: E402
from rpy2.robjects.packages import importr  # noqa: E402

from app.services.r_analysis import R_AVAILABLE, rpackage_available

pytestmark = pytest.mark.skipif(
    not R_AVAILABLE or not rpackage_available("PMA"),
    reason="rpy2/R with PMA not installed in this environment",
)


def _rmat(a):
    a = np.asarray(a, dtype=float)
    return ro.r.matrix(ro.FloatVector(a.ravel().tolist()), nrow=a.shape[0], ncol=a.shape[1], byrow=True)


def _pma_cca(X, Y, penaltyx, penaltyz, K, niter):
    pma = importr("PMA")
    ro.r("set.seed(1)")   # SparseCCA draws its first comparison vector at random; the result does not depend on it
    res = pma.CCA(_rmat(X), _rmat(Y), typex="standard", typez="standard", penaltyx=penaltyx, penaltyz=penaltyz,
                  K=K, niter=niter, trace=False)
    u = np.array(res.rx2("u"))
    v = np.array(res.rx2("v"))
    cors = np.array(res.rx2("cors"))
    return u, v, cors


@pytest.mark.parametrize("seed,shape,sparsity", [(0, (60, 8, 6), 0.9), (1, (60, 8, 6), 0.5), (2, (80, 40, 30), 0.3),
                                                 (3, (50, 12, 12), 0.7), (4, (80, 40, 30), 0.15)])
def test_matches_pma_cca(seed, shape, sparsity):
    n, p1, p2 = shape
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, p1))
    Y = X @ rng.normal(size=(p1, p2)) * 0.5 + rng.normal(size=(n, p2))
    from app.services.sparse_cca import sparse_cca
    u, v, c = sparse_cca(X, Y, n_components=2, sparsity_x=sparsity, sparsity_y=sparsity, max_iter=200)
    pu, pv, pc = _pma_cca(X, Y, sparsity, sparsity, 2, 200)
    for k in range(2):
        su = 1.0 if u[:, k] @ pu[:, k] >= 0 else -1.0
        sv = 1.0 if v[:, k] @ pv[:, k] >= 0 else -1.0
        assert np.abs(su * u[:, k] - pu[:, k]).max() < 1e-4, (seed, sparsity, k)
        assert np.abs(sv * v[:, k] - pv[:, k]).max() < 1e-4, (seed, sparsity, k)
        assert c[k] == pytest.approx(float(pc[k]), abs=1e-5)
