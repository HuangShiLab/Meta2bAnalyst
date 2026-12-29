"""Procrustes (PROTEST) against vegan::protest, the reference implementation in the image.

``test_verification_fixes.py`` compares the statistic with SciPy's. Here the whole
test is compared: vegan's ``protest`` is given the very permutation matrix the module
draws (its seed, made 1-based), and must return the same m2, the same Procrustes
correlation and the same permutation P. This closes, for Procrustes, the gap the
eighth blind review named (2026-12-29): the module was compared with SciPy's statistic,
not with a permutation test of vegan's protest.
"""
import numpy as np
import pytest

# rpy2 is in the deployment image and absent on the CI runner: skip the module there instead of failing collection
pytest.importorskip("rpy2.robjects", reason="rpy2 is not installed in this environment")
import rpy2.robjects as ro  # noqa: E402
from rpy2.robjects.packages import importr  # noqa: E402

from app.services.cross_omics import procrustes_analysis
from app.services.r_analysis import R_AVAILABLE, rpackage_available

pytestmark = pytest.mark.skipif(
    not R_AVAILABLE or not rpackage_available("vegan"),
    reason="rpy2/R with vegan not installed in this environment",
)


def _rmat(a):
    a = np.asarray(a, dtype=float)
    return ro.r.matrix(ro.FloatVector(a.ravel().tolist()), nrow=a.shape[0], ncol=a.shape[1], byrow=True)


@pytest.mark.parametrize("seed,shape", [(3, (25, 3, 2)), (4, (30, 4, 4)), (5, (20, 2, 5)), (6, (40, 3, 3))])
def test_same_statistic_and_same_permutation_p_as_vegan_protest(seed, shape):
    n, kx, ky = shape
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, kx))
    k = min(kx, ky)
    Y = rng.normal(size=(n, ky))
    Y[:, :k] += 0.6 * X[:, :k]
    n_perm = 99
    ours = procrustes_analysis(X, Y, n_permutations=n_perm, random_seed=42)
    # the module's own permutation set, drawn as it draws it, made 1-based for R
    g = np.random.default_rng(42)   # the module's generator: n_perm draws in a row, as it draws them
    perm = np.array([g.permutation(n) for _ in range(n_perm)]) + 1
    vegan = importr("vegan")
    res = vegan.protest(_rmat(X), _rmat(Y), permutations=_rmat(perm))
    assert ours["m2"] == pytest.approx(float(res.rx2("ss")[0]), abs=1e-10)
    assert ours["procrustes_r"] == pytest.approx(float(res.rx2("t0")[0]), abs=1e-10)
    assert ours["pvalue"] == pytest.approx(float(res.rx2("signif")[0]), abs=1e-12)
