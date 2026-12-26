"""MDS and logistic regression must keep working on whatever scikit-learn a fresh build installs.

requirements.txt asks for scikit-learn>=1.3.0 with no upper bound. An image
built on 2026-11-25 got 1.9.1; one built on 2026-12-26 got 1.10.0, where
``MDS(metric=False, dissimilarity="precomputed")`` and
``LogisticRegression(penalty="l2", n_jobs=-1)`` raise: the library renamed
``dissimilarity`` to ``metric`` and the bool ``metric`` to ``metric_mds``, and
``penalty`` to a plain ``l1_ratio``, in 1.8, and removed the old spellings in
1.10. Every ordination that goes through MDS and Songbird's fit broke in that
image; eight tests failed on a clean build.
"""
import inspect

import numpy as np
import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.manifold import MDS

from app.services.sklearn_compat import _has_metric_mds, precomputed_mds

_NEW_API = "metric_mds" in inspect.signature(MDS.__init__).parameters


def _distance_matrix(n=12, seed=0):
    rng = np.random.default_rng(seed)
    points = rng.normal(size=(n, 3))
    return np.sqrt(((points[:, None, :] - points[None, :, :]) ** 2).sum(axis=2))


def test_the_helper_names_the_installed_variants():
    """Documents the two API shapes this adapter exists for."""
    assert _has_metric_mds() == _NEW_API
    if _NEW_API:
        # 1.8 renamed the parameters; 1.9 still accepted the old spellings with
        # a deprecation warning, 1.10 does not.
        MDS(n_components=2, metric="precomputed", metric_mds=False)
    else:
        MDS(n_components=2, metric=False, dissimilarity="precomputed")


@pytest.mark.parametrize("metric", [True, False])
def test_precomputed_mds_fits_a_distance_matrix_on_this_version(metric):
    dm = _distance_matrix()
    mds = precomputed_mds(metric=metric, n_components=2, random_state=1, n_init=4, max_iter=300)
    coords = mds.fit_transform(dm)
    assert coords.shape == (12, 2)
    assert np.isfinite(coords).all()
    assert np.isfinite(mds.stress_) and mds.stress_ >= 0


@pytest.mark.parametrize("metric", [True, False])
def test_precomputed_mds_uses_the_precomputed_matrix_on_this_version(metric):
    """A different distance matrix gives a different embedding: the matrix
    handed in is the one being scaled, not Euclidean distances recomputed
    from its rows."""
    first = precomputed_mds(metric=metric, n_components=2, random_state=0, n_init=8).fit_transform(_distance_matrix(seed=1))
    second = precomputed_mds(metric=metric, n_components=2, random_state=0, n_init=8).fit_transform(_distance_matrix(seed=2))
    assert not np.allclose(first, second)


def test_the_metric_switch_selects_the_requested_algorithm():
    mds = precomputed_mds(metric=False, n_components=2)
    if _NEW_API:
        assert mds.metric == "precomputed" and mds.metric_mds is False
    else:
        assert mds.dissimilarity == "precomputed" and mds.metric is False
    mds = precomputed_mds(metric=True, n_components=2)
    if _NEW_API:
        assert mds.metric_mds is True
    else:
        assert mds.metric is True


@pytest.mark.parametrize("kwargs", [
    {"metric": False, "max_iter": 500, "n_init": 10},                 # analysis_engine NMDS
    {"metric": False, "n_init": 10, "max_iter": 500, "normalized_stress": "auto"},  # phylogenetic
    {"normalized_stress": False},                                     # PCoA fallback (metric MDS)
    {"n_components": 2, "metric": False},                             # multi-site
])
def test_every_call_site_shape_runs(kwargs):
    coords = precomputed_mds(n_components=kwargs.pop("n_components", 2), random_state=0, **kwargs).fit_transform(_distance_matrix())
    assert coords.shape == (12, 2)


def test_metric_mds_on_euclidean_distances_of_points_in_the_plane_is_faithful():
    """Points already lying in the embedding plane: metric MDS reproduces
    their pairwise distances closely (the classical sanity check). SMACOF is
    an iterative solver, so "closely" is a small fraction of the distance
    scale, not machine precision."""
    rng = np.random.default_rng(3)
    points = rng.normal(size=(12, 2))
    dm = np.sqrt(((points[:, None, :] - points[None, :, :]) ** 2).sum(axis=2))
    coords = precomputed_mds(metric=True, n_components=2, random_state=0, n_init=10, max_iter=1000).fit_transform(dm)
    recovered = np.sqrt(((coords[:, None, :] - coords[None, :, :]) ** 2).sum(axis=2))
    assert np.abs(recovered - dm).max() < 0.05 * dm.max()


# ---- Songbird: multinomial logistic regression with a named penalty ----

_LR_PARAMS = inspect.signature(LogisticRegression.__init__).parameters


def _three_classes(n_per_class=25, n_features=6, seed=0):
    rng = np.random.default_rng(seed)
    centers = rng.normal(size=(3, n_features)) * 1.5
    X = np.vstack([c + rng.normal(size=(n_per_class, n_features)) for c in centers])
    y = np.repeat([0, 1, 2], n_per_class)
    return X, y


@pytest.mark.parametrize("regularization", ["l2", "l1", "elasticnet", "none"])
def test_logistic_regression_fits_with_every_named_penalty(regularization):
    from app.services.sklearn_compat import logistic_regression

    X, y = _three_classes()
    solver = "saga" if regularization in ("l1", "elasticnet") else "lbfgs"
    model = logistic_regression(solver=solver, regularization=regularization, C=1.0, max_iter=500)
    model.fit(X, y)
    assert model.coef_.shape == (3, 6) and np.isfinite(model.coef_).all()
    # the fitted model is the one this scikit-learn version documents
    for removed in ("penalty", "n_jobs"):
        if removed not in _LR_PARAMS:
            assert not hasattr(model, removed)


def test_the_named_penalty_is_the_one_applied():
    from app.services.sklearn_compat import logistic_regression

    X, y = _three_classes(seed=1)
    l1 = logistic_regression(solver="saga", regularization="l1", C=0.05, max_iter=2000).fit(X, y)
    unpenalized = logistic_regression(solver="lbfgs", regularization="none", max_iter=2000).fit(X, y)
    assert np.any(l1.coef_ == 0), "a strong L1 penalty zeroes some coefficients"
    assert np.all(unpenalized.coef_ != 0)
    assert np.abs(unpenalized.coef_).sum() > np.abs(l1.coef_).sum()


def test_l2_at_c_is_the_library_default_on_this_version():
    from app.services.sklearn_compat import logistic_regression

    X, y = _three_classes(seed=2)
    ours = logistic_regression(solver="lbfgs", regularization="l2", C=1.0, max_iter=1000).fit(X, y)
    library = LogisticRegression(solver="lbfgs", max_iter=1000, random_state=42).fit(X, y)
    assert np.allclose(ours.coef_, library.coef_)


def test_logistic_regression_refuses_an_unknown_penalty():
    from app.services.sklearn_compat import logistic_regression

    with pytest.raises(ValueError, match="ridge"):
        logistic_regression(solver="lbfgs", regularization="ridge")
