"""
Sparse Canonical Correlation Analysis (Sparse CCA)
====================================================
Integrates microbiome and metabolome data by finding sparse linear combinations
of features from each omics layer that are most correlated across the layers.

This is PMA's ``CCA`` (Witten, Tibshirani & Hastie 2009, penalized matrix
decomposition with L1 bounds on both canonical vectors), reimplemented in NumPy:
each table is centred and scaled to unit variance, the two canonical vectors
alternate as soft-thresholded gradients normalised to unit L2 norm, the threshold
is found by bisection so that the L1 norm stays within ``sparsity * sqrt(p)``
(PMA's ``penalty``; 1 is dense, smaller is sparser), and a component is deflated
by appending a row of ``sqrt(d) u`` to one table and of ``-sqrt(d) v`` to the
other (PMA's device). A component's correlation is the Pearson correlation
between its two composite scores, as PMA reports it.

What was wrong before (found by the eighth blind review, 2026-12-29): the
module maximised the cross-covariance of standardised blocks under unit-norm
(not whitened) weights and reported the inner product of the composites as the
"canonical correlation"; that quantity is a covariance between composites of
unequal variances and exceeded 1 (1.59 on a 60-sample simulation), and the
deflation lacked the normalisation by the composite variances, so the second
component was an artefact (-1.59). ``tests/test_sparse_cca_reference.py`` pins
the unpenalised limit to the singular value decomposition and the bounds;
``tests/test_sparse_cca_pma.py`` compares with PMA itself where PMA is installed
(it is not in the deployment image).
"""
import logging
from typing import Dict, Any, Optional, Tuple

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

METHOD = "PMD with L1 bounds on standardised blocks (PMA::CCA), NumPy"


def _soft_threshold(x: np.ndarray, gamma: float) -> np.ndarray:
    """Soft-thresholding operator (proximal operator for L1)."""
    return np.sign(x) * np.maximum(np.abs(x) - gamma, 0.0)


def _binary_search(argu: np.ndarray, sumabs: float) -> float:
    """PMA's BinarySearch: the threshold at which the soft-thresholded, L2-normalised
    vector's L1 norm meets ``sumabs`` (0 when the bound is not binding)."""
    norm = float(np.linalg.norm(argu))
    if norm == 0 or float(np.abs(argu / norm).sum()) <= sumabs:
        return 0.0
    lam1, lam2 = 0.0, float(np.abs(argu).max()) - 1e-5
    for _ in range(150):
        mid = (lam1 + lam2) / 2
        su = _soft_threshold(argu, mid)
        n = float(np.linalg.norm(su))
        below = (float(np.abs(su / n).sum()) < sumabs) if n > 0 else False
        if below:
            lam2 = mid
        else:
            lam1 = mid
        if lam2 - lam1 < 1e-6:
            return (lam1 + lam2) / 2
    return (lam1 + lam2) / 2


def _sparse_pair(Xs: np.ndarray, Ys: np.ndarray, v0: np.ndarray, sumabs_u: float, sumabs_v: float,
                 max_iter: int, tol: float) -> Tuple[np.ndarray, np.ndarray]:
    """PMA's SparseCCA: alternating soft-thresholded updates until the right vector moves
    by less than ``tol`` in L1 (or ``max_iter`` iterations)."""
    v = v0.copy()
    v_old = np.full_like(v, np.nan)
    u = np.zeros(Xs.shape[1])
    for _ in range(max_iter):
        moved = not np.all(np.isfinite(v_old)) or float(np.abs(v_old - v).sum()) > tol
        if not moved:
            break
        argu = Xs.T @ (Ys @ v)
        su = _soft_threshold(argu, _binary_search(argu, sumabs_u))
        nu = float(np.linalg.norm(su))
        u = su / nu if nu > 0 else np.zeros_like(su)
        v_old = v
        argv = Ys.T @ (Xs @ u)
        sv = _soft_threshold(argv, _binary_search(argv, sumabs_v))
        nv = float(np.linalg.norm(sv))
        v = sv / nv if nv > 0 else np.zeros_like(sv)
    return u, v


def sparse_cca(X: np.ndarray, Y: np.ndarray,
               n_components: int = 2,
               sparsity_x: float = 0.3,
               sparsity_y: float = 0.3,
               max_iter: int = 500,
               tol: float = 1e-6,
               **_unused) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Sparse CCA: PMA's CCAAlgorithm, standard type, in NumPy.

    Parameters
    ----------
    X : array, shape (n_samples, p1) -- microbiome data
    Y : array, shape (n_samples, p2) -- metabolome data
    n_components : number of canonical components
    sparsity_x : L1 bound on the microbiome canonical vector as a fraction of its
        maximum sqrt(p1) (PMA's penaltyx): 1 is dense, smaller is sparser
    sparsity_y : the same for the metabolome canonical vector (PMA's penaltyz)
    max_iter : the most alternating updates per component (PMA stops at 15;
        here the updates also stop when the right vector moves by less than tol)
    tol : PMA's stopping rule, sum of absolute changes of the right vector

    Returns
    -------
    u : canonical weights for X (p1 x n_components)
    v : canonical weights for Y (p2 x n_components)
    correlations : Pearson correlation between each component's two composite
        scores, computed on the centred and scaled tables (PMA's cors)
    """
    n, p1 = X.shape
    _, p2 = Y.shape
    # R's scale: the sample standard deviation (denominator n - 1)
    Xs = (X - X.mean(axis=0)) / X.std(axis=0, ddof=1)
    Ys = (Y - Y.mean(axis=0)) / Y.std(axis=0, ddof=1)

    # PMA's starting vectors: the leading right singular vectors of the cross-covariance
    _, _, Vt = np.linalg.svd(Xs.T @ Ys, full_matrices=False)
    v_init = np.zeros((p2, n_components))
    v_init[:, : min(n_components, Vt.shape[0])] = Vt[:n_components].T

    u = np.zeros((p1, n_components))
    v = np.zeros((p2, n_components))
    correlations = np.zeros(n_components)
    Xr, Yr = Xs.copy(), Ys.copy()   # the deflated tables (PMA appends rows instead of subtracting)
    for k in range(n_components):
        u[:, k], v[:, k] = _sparse_pair(Xr, Yr, v_init[:, k], sparsity_x * np.sqrt(p1), sparsity_y * np.sqrt(p2),
                                        max_iter, tol)
        d = float(((Xr @ u[:, k]) * (Yr @ v[:, k])).sum())
        if d > 0:
            Xr = np.vstack([Xr, np.sqrt(d) * u[:, k][None, :]])
            Yr = np.vstack([Yr, -np.sqrt(d) * v[:, k][None, :]])
        xu, yv = Xs @ u[:, k], Ys @ v[:, k]
        correlations[k] = float(np.corrcoef(xu, yv)[0, 1]) if (u[:, k] != 0).any() and (v[:, k] != 0).any() else 0.0

    return u, v, correlations


def run_sparse_cca_analysis(microbiome_df: pd.DataFrame,
                            metabolome_df: pd.DataFrame,
                            metadata_df: Optional[pd.DataFrame] = None,
                            parameters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Sparse CCA analysis for microbiome × metabolome integration.

    Parameters
    ----------
    microbiome_df : samples × features (genus/taxa)
    metabolome_df : samples × features (metabolites)
    metadata_df : optional sample metadata
    parameters : dict with keys:
        - n_components (2)
        - sparsity_x (0.3): L1 bound on the microbiome canonical vector, as a fraction of sqrt(p)
        - sparsity_y (0.3): the same for the metabolome canonical vector
        - max_iter (500): the most alternating updates per component
        - n_permutations (999): row permutations of the microbiome table for the p-values
    """
    params = parameters or {}
    n_components = params.get('n_components', 2)
    sparsity_x = params.get('sparsity_x', 0.3)
    sparsity_y = params.get('sparsity_y', 0.3)
    max_iter = int(params.get('max_iter', 500))
    random_state = int(params.get('random_state', 42))   # the permutation test must repeat bit for bit (the fit itself is deterministic)

    # Ensure common samples
    common = microbiome_df.index.intersection(metabolome_df.index)
    if len(common) == 0:
        raise ValueError("No common samples between microbiome and metabolome data")

    X = microbiome_df.loc[common].values.astype(float)
    Y = metabolome_df.loc[common].values.astype(float)

    # Remove zero-variance features
    X = X[:, X.std(axis=0) > 0]
    Y = Y[:, Y.std(axis=0) > 0]

    u, v, correlations = sparse_cca(X, Y, n_components=n_components,
                                     sparsity_x=sparsity_x, sparsity_y=sparsity_y,
                                     max_iter=max_iter)

    # Build results
    x_features = microbiome_df.loc[common].columns[microbiome_df.loc[common].std(axis=0) > 0].tolist()
    y_features = metabolome_df.loc[common].columns[metabolome_df.loc[common].std(axis=0) > 0].tolist()

    u_df = pd.DataFrame(u, index=x_features, columns=[f'CC{i+1}' for i in range(n_components)])
    v_df = pd.DataFrame(v, index=y_features, columns=[f'CC{i+1}' for i in range(n_components)])

    # Extract significant loadings
    top_microbiome = {}
    top_metabolome = {}
    for k in range(n_components):
        cc_name = f'CC{k+1}'
        u_k = u_df[cc_name].abs().sort_values(ascending=False)
        v_k = v_df[cc_name].abs().sort_values(ascending=False)
        top_microbiome[cc_name] = u_k[u_k > 0].head(20).to_dict()
        top_metabolome[cc_name] = v_k[v_k > 0].head(20).to_dict()

    # Canonical variable scores
    # the same centring and scaling as the fit (R's scale: sample sd)
    Xs = (X - X.mean(axis=0)) / X.std(axis=0, ddof=1)
    Ys = (Y - Y.mean(axis=0)) / Y.std(axis=0, ddof=1)
    scores_x = Xs @ u
    scores_y = Ys @ v

    score_df = pd.DataFrame({
        **{f'X_CC{i+1}': scores_x[:, i] for i in range(n_components)},
        **{f'Y_CC{i+1}': scores_y[:, i] for i in range(n_components)},
    }, index=common)

    # Permutation test for significance
    n_perm = params.get('n_permutations', 999)
    perm_corr = np.zeros((n_perm, n_components))
    rng = np.random.default_rng(random_state)
    for i in range(n_perm):
        idx = rng.permutation(X.shape[0])
        _, _, c = sparse_cca(X[idx], Y, n_components=n_components,
                              sparsity_x=sparsity_x, sparsity_y=sparsity_y, max_iter=100)
        perm_corr[i] = c

    pvalues = [(perm_corr[:, k] >= correlations[k]).mean() for k in range(n_components)]

    return {
        'method': METHOD,
        'engine': 'numpy::PMD-CCA',
        'correlation_definition': "Pearson correlation between each component's two composite scores (PMA's cors); "
                                  "the L1 bounds are sparsity_x*sqrt(p_microbiome) and sparsity_y*sqrt(p_metabolome)",
        'validation': {'planted_and_reference_tests': True,
                       'reference_equivalence_test': 'tests/test_sparse_cca_pma.py runs where the PMA R package is installed; '
                                                     'PMA is not in the deployment image, so there the module is held to the '
                                                     'unpenalised-limit and bound tests only'},
        'n_components': n_components,
        'n_samples': len(common),
        'n_microbiome_features': X.shape[1],
        'n_metabolome_features': Y.shape[1],
        'canonical_correlations': correlations.tolist(),
        'pvalues': pvalues,
        'sparsity_x': sparsity_x,
        'sparsity_y': sparsity_y,
        'u_loadings': u_df.to_dict(),
        'v_loadings': v_df.to_dict(),
        'top_microbiome_features': top_microbiome,
        'top_metabolome_features': top_metabolome,
        'canonical_scores': score_df.to_dict(),
        'plot_data': _sparse_cca_plot_data(score_df, metadata_df, common),
    }


def _sparse_cca_plot_data(score_df, metadata_df, common):
    """Build Plotly scatter data for canonical scores."""
    traces = []
    group_col = None
    if metadata_df is not None:
        for col in metadata_df.columns:
            if metadata_df[col].dtype == 'object' or metadata_df[col].nunique() < 15:
                group_col = col
                break

    if group_col and group_col in metadata_df.columns:
        common_meta = common.intersection(metadata_df.index)
        groups = metadata_df.loc[common_meta, group_col]
        for grp in groups.unique():
            mask = groups == grp
            samps = mask[mask].index
            traces.append({
                'x': score_df.loc[samps, 'X_CC1'].tolist(),
                'y': score_df.loc[samps, 'Y_CC1'].tolist(),
                'mode': 'markers',
                'name': str(grp),
                'text': samps.tolist(),
                'marker': {'size': 10, 'opacity': 0.8},
            })
    else:
        traces.append({
            'x': score_df['X_CC1'].tolist(),
            'y': score_df['Y_CC1'].tolist(),
            'mode': 'markers',
            'name': 'Samples',
            'text': score_df.index.tolist(),
            'marker': {'size': 10, 'opacity': 0.8},
        })

    return {
        'data': traces,
        'layout': {
            'title': 'Sparse CCA: Microbiome CC1 vs Metabolome CC1',
            'xaxis': {'title': 'Microbiome Canonical Score (CC1)'},
            'yaxis': {'title': 'Metabolome Canonical Score (CC1)'},
            'hovermode': 'closest',
        }
    }
