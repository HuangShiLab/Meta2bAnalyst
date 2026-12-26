"""Adapters for scikit-learn API changes between releases.

``requirements.txt`` asks for ``scikit-learn>=1.3.0`` with no upper bound, so
an image installs whatever that resolves to on build day: 1.9.1 on
2026-11-25, 1.10.0 on 2026-12-26. The second image failed eight tests, all
through two estimators whose keywords the library renamed in 1.8 and stopped
accepting in 1.10:

- ``manifold.MDS``: ``dissimilarity="precomputed"`` became
  ``metric="precomputed"``, and the metric / non-metric switch ``metric``
  (bool) became ``metric_mds``. Every ordination goes through it: NMDS, the
  phylogenetic ordination, the Python PCoA fallback, the multi-site embedding.
- ``linear_model.LogisticRegression``: ``penalty`` became a plain ``l1_ratio``
  and ``n_jobs`` went away; Songbird fits through it.
"""
from functools import lru_cache
from inspect import signature

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.manifold import MDS

__all__ = ["logistic_regression", "precomputed_mds"]


@lru_cache(maxsize=None)
def _has_metric_mds() -> bool:
    """True on scikit-learn >= 1.8, where ``metric_mds`` exists."""
    return "metric_mds" in signature(MDS.__init__).parameters


def precomputed_mds(*, metric: bool = True, **kwargs) -> MDS:
    """``sklearn.manifold.MDS`` to fit on a precomputed dissimilarity matrix.

    ``metric`` keeps its classic meaning here, metric versus non-metric MDS.
    The other keyword arguments are passed on unchanged.
    """
    kwargs.setdefault("random_state", 42)
    if _has_metric_mds():
        kwargs["metric"] = "precomputed"
        kwargs["metric_mds"] = bool(metric)
    else:
        kwargs["metric"] = bool(metric)
        kwargs["dissimilarity"] = "precomputed"
    return MDS(**kwargs)


@lru_cache(maxsize=None)
def _lr_params() -> frozenset:
    return frozenset(signature(LogisticRegression.__init__).parameters)


def logistic_regression(*, solver: str, regularization: str = "l2", C: float = 1.0, **kwargs) -> LogisticRegression:
    """``sklearn.linear_model.LogisticRegression`` with a named penalty.

    ``regularization`` is one of ``"l2"``, ``"l1"``, ``"elasticnet"``,
    ``"none"`` and ``C`` the inverse strength, as the Songbird module states
    them. scikit-learn 1.8 folded ``penalty`` into ``l1_ratio`` (a number in
    [0, 1]) and deprecated ``n_jobs``; 1.10 removed both and introduced
    ``alpha`` (the reciprocal of ``C``, 0 meaning unpenalized).
    """
    if regularization not in ("l2", "l1", "elasticnet", "none"):
        raise ValueError(
            f"regularization must be 'l2', 'l1', 'elasticnet' or 'none', not {regularization!r}"
        )
    kwargs.setdefault("random_state", 42)
    if "penalty" in _lr_params():  # scikit-learn < 1.10
        kwargs["penalty"] = None if regularization == "none" else regularization
        kwargs["C"] = 1.0 if regularization == "none" else C
        kwargs["l1_ratio"] = 0.5 if regularization == "elasticnet" else None
        if "n_jobs" in _lr_params():
            kwargs["n_jobs"] = -1
    else:  # scikit-learn >= 1.10
        kwargs["l1_ratio"] = {"l1": 1.0, "elasticnet": 0.5}.get(regularization, 0.0)
        if "alpha" in _lr_params():
            kwargs["alpha"] = 0.0 if regularization == "none" else 1.0 / C
        else:
            kwargs["C"] = np.inf if regularization == "none" else C
    return LogisticRegression(solver=solver, **kwargs)
