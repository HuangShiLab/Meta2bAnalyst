#!/usr/bin/env python3
"""Meta2bAnalyst - SPIEC-EASI Network Inference Module

Sparse Inverse Covariance Estimation for microbial association networks.
Calls SpiecEasi::spiec.easi via rpy2 when the package is installed (it is not
in the platform image); otherwise the platform's Python implementation of the
same steps: clr(x + 1), neighborhood selection (Meinshausen-Buhlmann) or the
graphical lasso along a log-spaced lambda path, and StARS (Stability Approach
to Regularization Selection) as pulsar implements it.

References:
    Kurtz ZD, et al. (2015) Sparse and Compositionally Robust Inference of
    Microbial Ecological Networks. PLoS Computational Biology 11(5): e1004226.
    Liu H, Roeder K, Wasserman L. (2010) Stability approach to regularization
    selection (StARS) for high dimensional graphical models. NIPS 23.
"""

import logging
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler

from app.services.r_analysis import (ensure_rpy2_thread_context, with_r_lock,
                                     r_list_get, r_py)
import plotly.graph_objects as go

logger = logging.getLogger(__name__)

# ─────────────────────────────── R availability

R_AVAILABLE = False
R_SPIECEASI_AVAILABLE = False
try:
    import rpy2.robjects as ro
    from rpy2.robjects import pandas2ri
    from rpy2.robjects.conversion import localconverter
    from rpy2.robjects.packages import importr

    R_AVAILABLE = True
    try:
        importr("SpiecEasi")
        R_SPIECEASI_AVAILABLE = True
        logger.info("R package SpiecEasi is available")
    except Exception as e:
        logger.warning(f"R package SpiecEasi not available: {e}")
except ImportError as e:
    logger.warning(f"rpy2 not installed ({e}). Using Python fallback for SPIEC-EASI.")


# ─────────────────────────────── Public API


def run_spiec_easi(
    df: pd.DataFrame,
    method: str = "mb",
    lambda_min_ratio: float = 1e-3,
    nlambda: int = 40,
    rep_num: int = 20,
    subsample_ratio: Optional[float] = None,
    stars_threshold: float = 0.05,
    seed: int = 42,
) -> Dict[str, Any]:
    """Run SPIEC-EASI sparse inverse covariance estimation.

    Parameters
    ----------
    df : pd.DataFrame
        Feature table **features × samples** (e.g. OTU/ASV table).
        Raw counts or normalized abundances; CLR is applied internally.
    method : str
        Network estimation method: ``"mb"`` (Meinshausen-Buhlmann / neighborhood
        selection), ``"glasso"`` (graphical lasso) or ``"slr"`` (sparse linear
        regression). The first two run in Python when the R package is absent;
        ``"slr"`` only through R.
    lambda_min_ratio : float
        Ratio of minimum to maximum regularization parameter lambda (SpiecEasi's default, 1e-3).
    nlambda : int
        Number of log-spaced lambda values along the regularization path. The
        default, 40, is finer than SpiecEasi's 20 so that the StARS crossing is
        located (with 20 points the bundled gingival cohort selects the empty
        graph at the sparsest lambda).
    rep_num : int
        Number of StARS subsamples.
    subsample_ratio : float, optional
        Subsample size as a fraction of the samples; by default pulsar's rule
        (10 sqrt(n) / n when n > 144, else 0.8).
    stars_threshold : float
        StARS instability threshold (SpiecEasi passes 0.05).
    seed : int
        Seed of the subsampling.
        Number of subsampling replicates for StARS stability selection.

    Returns
    -------
    dict
        ``{"adjacency_matrix": dict, "network_data": dict,
        "stability_scores": list, "plot_data": dict, "method": str,
        "engine": str, "r_engine_used": bool}``. ``engine`` is
        ``"R::SpiecEasi"`` or ``"python::spiec-easi"``, the platform's
        implementation of the same steps (CLR, neighborhood selection or
        graphical lasso, StARS).
    """
    if df.shape[0] < 2 or df.shape[1] < 3:
        raise ValueError("SPIEC-EASI requires >=2 features and >=3 samples.")

    method = str(method).strip().lower()
    if method not in ("mb", "glasso", "slr"):
        raise ValueError(
            f"Unknown SPIEC-EASI method {method!r}: choose 'mb' (neighborhood selection), "
            "'glasso' (graphical lasso) or 'slr'."
        )

    if R_AVAILABLE and R_SPIECEASI_AVAILABLE:
        try:
            result = _run_spiec_easi_r(df, method, lambda_min_ratio, nlambda, rep_num, subsample_ratio, stars_threshold)
            result["r_engine_used"] = True
            result["engine"] = "R::SpiecEasi"
            return result
        except Exception as e:
            logger.error(f"SPIEC-EASI R call failed: {e}; falling back to Python")
            if method == "slr":
                # the Python implementation has no sparse linear regression;
                # running glasso under this name would be a different method
                raise ValueError(
                    f"SPIEC-EASI method 'slr' needs the R package SpiecEasi and that call failed: {e}. "
                    "Use 'mb' or 'glasso'."
                ) from e
    elif method == "slr":
        raise ValueError(
            "SPIEC-EASI method 'slr' (sparse linear regression) is only run by the R package "
            "SpiecEasi, which is not installed here. Use 'mb' or 'glasso'."
        )

    result = _run_spiec_easi_python(df, method, lambda_min_ratio, nlambda, rep_num,
                                    subsample_ratio=subsample_ratio, stars_threshold=stars_threshold, seed=seed)
    result["r_engine_used"] = False
    result["engine"] = "python::spiec-easi"
    return result


# ─────────────────────────────── R implementation


@with_r_lock
def _run_spiec_easi_r(
    df: pd.DataFrame,
    method: str,
    lambda_min_ratio: float,
    nlambda: int,
    rep_num: int,
    subsample_ratio: Optional[float] = None,
    stars_threshold: float = 0.05,
) -> Dict[str, Any]:
    """Call SpiecEasi::spiec.easi via rpy2."""
    # worker threads do not inherit rpy2's conversion context
    ensure_rpy2_thread_context()

    features = df.index.tolist()

    with localconverter(ro.default_converter + pandas2ri.converter):
        r_counts = ro.conversion.py2rpy(df.values)

        ro.r("""
        run_spiec <- function(counts, method, lambda_min_ratio, nlambda, rep_num, subsample_ratio, stars_threshold) {
            library(SpiecEasi)
            # SpiecEasi expects samples × features
            mat <- t(as.matrix(counts))
            # Ensure valid method
            method <- match.arg(method, choices = c("glasso", "mb", "slr"))
            se <- spiec.easi(
                mat,
                method = method,
                lambda.min.ratio = lambda_min_ratio,
                nlambda = as.integer(nlambda),
                pulsar.params = c(list(rep.num = as.integer(rep_num), ncores = 1,
                                       thresh = stars_threshold),
                                  if (!is.null(subsample_ratio)) list(subsample.ratio = subsample_ratio) else list())
            )
            # Extract adjacency matrix (binary) and stability scores
            adj <- as.matrix(getRefit(se))
            # Convert to partial correlation-like weights
            beta <- as.matrix(se$est$beta)
            # Stability path
            stab <- se$select$stars$summary
            list(adjacency = adj, beta = beta, stability = stab)
        }
        """)
        r_func = ro.r["run_spiec"]
        r_ratio = ro.NULL if subsample_ratio is None else float(subsample_ratio)
        result_r = r_func(r_counts, method, lambda_min_ratio, nlambda, rep_num, r_ratio, stars_threshold)

        adj = r_py(r_list_get(result_r, "adjacency"))
        beta = r_py(r_list_get(result_r, "beta"))
        stab = r_py(r_list_get(result_r, "stability"))

    adj_df = pd.DataFrame(adj, index=features, columns=features)
    beta_df = pd.DataFrame(beta, index=features, columns=features)

    # Convert to partial correlation matrix
    pcor_df = _beta_to_partial_correlation(beta_df)

    # Zero out non-selected edges
    pcor_df = pcor_df * adj_df

    # Network data
    network_data = _extract_network_data(pcor_df, adj_df)

    # Plotly network
    plot_data = _build_network_plot(network_data, pcor_df)

    # StARS stability (if vector-like)
    stability_scores = stab.tolist() if hasattr(stab, "tolist") else list(stab) if stab is not None else []

    return {
        "adjacency_matrix": adj_df.to_dict(),
        "partial_correlation": pcor_df.to_dict(),
        "network_data": network_data,
        "stability_scores": stability_scores,
        "plot_data": plot_data,
        "method": method,
    }


# ─────────────────────────────── Python implementation
#
# The platform image has no build of the SpiecEasi package, so this is the
# engine every run uses (``python::spiec-easi``).  For one table it follows the
# package's own steps (SpiecEasi master, R/spiec-easi.R and R/SparseICov.R;
# pulsar master, R/mcPulsarSelect.R):
#   1. X = clr(x + 1)                                    .spiec.easi.norm
#   2. lambda = exp(seq(log(lmax), log(lmax * lambda_min_ratio), nlambda)),
#      lmax = largest off-diagonal |correlation| of X   getLamPath, getMaxCov
#   3. mb: per node a Lasso of that node on the others along the path, an edge
#      where either coefficient is non-zero (the 'or' rule); glasso: sklearn's
#      GraphicalLasso along the path                      neighborhood.net
#   4. StARS: N subsamples of size b(n) (10 sqrt(n) when n > 144, else 0.8 n);
#      theta = selection frequency of each edge; instability(lambda) =
#      4 sum theta (1 - theta) / (p (p - 1)), made non-decreasing along the
#      path; the selected lambda is the densest one before the instability
#      first reaches the threshold (the densest when it never does)
#                                                          stars.stability, .starsind
#   5. refit on the full table at the selected lambda.
# Until 2026-12-28 step 4 took the lambda of the highest mean selection
# frequency, which is the densest end of the path: the "sparse" network of the
# bundled gingival cohort had all 990 possible edges.

STARS_SUBSAMPLE_RULE_N = 144     # pulsar:::.ratcheck: 10 sqrt(n) / n above this, 0.8 below
_EPS = 1e-9                      # a coefficient below this is zero (the reference drops exact zeros)


def _spiec_easi_norm(df: pd.DataFrame) -> np.ndarray:
    """clr(x + 1) as SpiecEasi:::.spiec.easi.norm applies it to one table; returns samples x features."""
    logx = np.log(df.values.T.astype(float) + 1.0)
    return logx - logx.mean(axis=1, keepdims=True)


def _lambda_path(X: np.ndarray, lambda_min_ratio: float, nlambda: int) -> np.ndarray:
    """pulsar::getLamPath(log = TRUE) from SpiecEasi's lambda.max = getMaxCov(cor(X)): decreasing."""
    corr = np.corrcoef(X, rowvar=False)
    if corr.ndim == 0:
        raise ValueError("SPIEC-EASI needs at least two features.")
    lambda_max = float(np.max(np.abs(corr[~np.eye(corr.shape[0], dtype=bool)])))
    if not np.isfinite(lambda_max) or lambda_max <= 0:
        raise ValueError("SPIEC-EASI: the features are constant or uncorrelated, so there is no regularization path.")
    return np.exp(np.linspace(np.log(lambda_max), np.log(lambda_max * lambda_min_ratio), num=int(nlambda)))


def _subsample_size(n_samples: int, subsample_ratio) -> int:
    ratio = 10.0 * np.sqrt(n_samples) / n_samples if n_samples > STARS_SUBSAMPLE_RULE_N else 0.8
    if subsample_ratio is not None:
        ratio = float(subsample_ratio)
    if not 0 < ratio < 1:
        raise ValueError(f"subsample_ratio must lie strictly between 0 and 1, got {subsample_ratio!r}")
    b = int(np.floor(n_samples * ratio))
    if b < 2:
        raise ValueError("SPIEC-EASI needs at least three samples for the stability selection.")
    return min(b, n_samples - 1)


def _meinshausen_buhlmann_path(
    X: np.ndarray,
    lambdas: np.ndarray,
) -> np.ndarray:
    """Neighborhood selection via Lasso for each variable along the path.

    Returns a 3D array of shape (nlambda, n_features, n_features) where entry
    [l, i, j] is the coefficient of variable j when predicting variable i at
    lambdas[l]; diagonals are zero.  Regressors are standardized; Lasso's
    ``alpha`` is glmnet's ``lambda`` for the same objective.
    """
    from sklearn.linear_model import lasso_path

    n_samples, n_features = X.shape
    n_lambda = len(lambdas)
    coef_path = np.zeros((n_lambda, n_features, n_features))

    X_std = StandardScaler().fit_transform(X)
    alphas = np.asarray(lambdas, dtype=float)

    # One warm-started path per variable.  A cold ``Lasso`` fit per lambda
    # (what this did before) is nlambda x p fits per subsample, which on the
    # 843-sample public demo table ran past the fifteen-minute limit; the
    # solutions are the same (test_spiec_easi_stars.py requires them to agree
    # with cold fits).
    for i in range(n_features):
        mask = np.ones(n_features, dtype=bool)
        mask[i] = False
        try:
            _, coefs, _ = lasso_path(X_std[:, mask], X_std[:, i], alphas=alphas,
                                     precompute=False, max_iter=5000)
        except Exception as e:    # a failed neighborhood regression is reported, not returned as zeros
            raise ValueError(
                f"SPIEC-EASI: the neighborhood regression of feature {i} failed along the regularization path: {e}"
            ) from e
        # coefs: (n_features - 1, n_lambda) -> insert back into the full feature space
        coef_path[:, i, mask] = coefs.T

    return coef_path


def _or_rule_adjacency(coef_path: np.ndarray) -> np.ndarray:
    """SpiecEasi's default symmetrization (``sym = 'or'``): an edge where either coefficient is non-zero."""
    nz = np.abs(coef_path) > _EPS
    adj = (nz | nz.transpose(0, 2, 1)).astype(float)
    idx = np.arange(adj.shape[1])
    adj[:, idx, idx] = 0.0
    return adj


def _mb_partial_correlation(coef: np.ndarray, nz: np.ndarray) -> np.ndarray:
    """Partial correlation implied by the neighborhood regressions of standardized data.

    Where both coefficients are non-zero the regression identity gives
    sign(b_ij) sqrt(b_ij b_ji); under the 'or' rule an edge with one zero
    coefficient takes the other one.  Diagonal 1.
    """
    b = np.where(nz, coef, 0.0)
    both = nz & nz.T
    m = b + b.T
    pc = np.where(both, np.sign(m) * np.sqrt(np.clip(np.abs(b * b.T), 0.0, None)), m)
    np.fill_diagonal(pc, 1.0)
    return np.clip(pc, -1.0, 1.0)


def _glasso_fit(X: np.ndarray, lam: float) -> np.ndarray:
    """sklearn's GraphicalLasso at one lambda on standardized data; ``alpha`` is glasso's rho."""
    from sklearn.covariance import GraphicalLasso

    X_std = StandardScaler().fit_transform(X)
    try:
        return GraphicalLasso(alpha=float(lam), max_iter=200).fit(X_std).precision_
    except Exception as e:
        raise ValueError(f"SPIEC-EASI: the graphical lasso did not converge at lambda {lam:.4g}: {e}") from e


def _glasso_path(X: np.ndarray, lambdas: np.ndarray):
    """Adjacency along the path and, per lambda, whether the fit failed (1) or not (0)."""
    from sklearn.covariance import GraphicalLasso

    n_features = X.shape[1]
    X_std = StandardScaler().fit_transform(X)
    adj = np.zeros((len(lambdas), n_features, n_features))
    failed = np.zeros(len(lambdas), dtype=int)
    idx = np.arange(n_features)
    for li, lam in enumerate(lambdas):
        try:
            prec = GraphicalLasso(alpha=float(lam), max_iter=200).fit(X_std).precision_
        except Exception:
            failed[li] = 1        # never an empty graph standing in for a failed fit
            continue
        a = np.abs(prec) > _EPS
        a[idx, idx] = False
        adj[li] = a.astype(float)
    return adj, failed


def _instability(theta: np.ndarray) -> np.ndarray:
    """pulsar's and huge's StARS summary along the path: 4 sum theta (1 - theta) / (p (p - 1)), summed over the whole matrix."""
    n_lambda, n_features, _ = theta.shape
    return 4.0 * np.einsum("lij,lij->l", theta, 1.0 - theta) / (n_features * (n_features - 1))


def _stars_index(summary: np.ndarray, threshold: float) -> int:
    """pulsar:::.starsind on the cumulative-max instability: the densest lambda before the first crossing."""
    above = np.nonzero(summary >= threshold)[0]
    if not above.size:
        return len(summary) - 1
    return max(int(above[0]) - 1, 0)         # pulsar: max(which.max(summary >= thresh)[1] - 1, 1), one-based


def _stars_selection(
    X: np.ndarray,
    method: str,
    lambdas: np.ndarray,
    rep_num: int = 20,
    subsample_ratio: Optional[float] = None,
    threshold: float = 0.05,
    seed: int = 42,
) -> tuple:
    """StARS as pulsar implements it (``stars.stability``), for either estimator.

    Returns
    -------
    best_idx : int
        Index of the selected lambda.
    instability : np.ndarray
        Shape ``(nlambda,)`` — the StARS summary along the path, made non-decreasing.
    theta_best : np.ndarray
        Edge selection frequencies at the selected lambda (the ``merge`` of pulsar).
    record : dict
        Subsample size, failed fits per lambda and any warning.
    """
    n_samples, n_features = X.shape
    n_lambda = len(lambdas)
    b = _subsample_size(n_samples, subsample_ratio)
    rng = np.random.default_rng(seed)
    freq = np.zeros((n_lambda, n_features, n_features))
    failed = np.zeros(n_lambda, dtype=int)
    for _ in range(rep_num):
        idx = rng.choice(n_samples, size=b, replace=False)
        if method == "mb":
            adj_l = _or_rule_adjacency(_meinshausen_buhlmann_path(X[idx], lambdas))
        else:
            adj_l, fail_l = _glasso_path(X[idx], lambdas)
            failed += fail_l
        freq += adj_l

    theta = freq / rep_num
    instability = np.maximum.accumulate(_instability(theta))

    best_idx = _stars_index(instability, threshold)
    warnings = []
    if not (instability >= threshold).any():
        warnings.append(f"StARS instability never reached {threshold:g} on this path; the densest lambda was "
                        "selected. Lower lambda_min_ratio or raise stars_threshold.")
    if failed.any():
        warnings.append(f"The graphical lasso failed in {int(failed.sum())} subsample fits along the path; "
                        "a lambda with a failed fit is not selected.")
        selectable = failed == 0
        lower = np.nonzero(selectable[:best_idx + 1])[0]
        if not selectable[best_idx]:
            if lower.size:
                warnings.append(f"The StARS lambda (index {best_idx}) had a failed fit; the nearest sparser "
                                f"lambda without one (index {int(lower[-1])}) was selected.")
                best_idx = int(lower[-1])
            else:
                raise ValueError("SPIEC-EASI: the graphical lasso failed in every subsample fit up to the StARS lambda.")
    return best_idx, instability, theta[best_idx], {"subsample_size": int(b), "rep_num": int(rep_num),
                                                   "threshold": float(threshold), "failed_fits": failed.tolist(),
                                                   "warnings": warnings}


def _beta_to_partial_correlation(beta_df: pd.DataFrame) -> pd.DataFrame:
    """Convert a coefficient/precision matrix to partial correlations."""
    M = beta_df.values.copy()
    n = M.shape[0]
    pcor = np.zeros_like(M)
    for i in range(n):
        for j in range(n):
            if i == j:
                pcor[i, j] = 1.0
                continue
            denom = np.sqrt(abs(M[i, i] * M[j, j]))
            if denom > 1e-12:
                pcor[i, j] = -M[i, j] / denom
            else:
                pcor[i, j] = 0.0
    pcor = np.clip(pcor, -1.0, 1.0)
    return pd.DataFrame(pcor, index=beta_df.index, columns=beta_df.columns)


def _extract_network_data(
    pcor_df: pd.DataFrame,
    adj_df: pd.DataFrame,
    threshold: float = 0.0,
) -> Dict[str, Any]:
    """Build a node/edge dictionary from the adjacency and partial-correlation matrices."""
    import networkx as nx

    features = pcor_df.index.tolist()
    n = len(features)

    G = nx.Graph()
    G.add_nodes_from(features)

    edges = []
    for i in range(n):
        for j in range(i + 1, n):
            if adj_df.iloc[i, j] > threshold or abs(pcor_df.iloc[i, j]) > threshold:
                w = float(pcor_df.iloc[i, j])
                G.add_edge(features[i], features[j], weight=abs(w), correlation=w)
                edges.append({
                    "source": features[i],
                    "target": features[j],
                    "partial_correlation": w,
                    "weight": abs(w),
                })

    stats = {
        "node_count": len(G.nodes),
        "edge_count": len(G.edges),
        "density": nx.density(G),
    }
    try:
        stats["average_degree"] = sum(dict(G.degree()).values()) / len(G.nodes) if G.nodes else 0.0
    except Exception:
        stats["average_degree"] = 0.0

    try:
        clustering = nx.clustering(G, weight="weight")
        stats["average_clustering"] = sum(clustering.values()) / len(G.nodes) if G.nodes else 0.0
    except Exception:
        stats["average_clustering"] = 0.0

    # Hub nodes (top 20% by degree)
    if G.nodes:
        deg_sorted = sorted(dict(G.degree()).items(), key=lambda x: x[1], reverse=True)
        n_hubs = max(1, min(10, int(np.ceil(0.2 * len(G.nodes)))))
        hubs = [n for n, _ in deg_sorted[:n_hubs]]
    else:
        hubs = []
    stats["hubs"] = hubs

    # Node-level stats
    nodes_stats = {}
    for node in G.nodes:
        nodes_stats[node] = {
            "degree": int(dict(G.degree()).get(node, 0)),
            "is_hub": node in hubs,
        }
    stats["nodes"] = nodes_stats
    stats["edges"] = edges

    return stats


def _build_network_plot(network_data: Dict[str, Any], pcor_df: pd.DataFrame) -> Dict[str, Any]:
    """Generate a Plotly network figure with spring layout.

    Edge width encodes absolute partial correlation strength.
    """
    import networkx as nx

    features = pcor_df.index.tolist()
    n = len(features)

    G = nx.Graph()
    G.add_nodes_from(features)
    for i in range(n):
        for j in range(i + 1, n):
            w = float(pcor_df.iloc[i, j])
            if abs(w) > 1e-9:
                G.add_edge(features[i], features[j], weight=abs(w), correlation=w)

    if len(G.nodes) == 0:
        fig = go.Figure()
        fig.update_layout(title="SPIEC-EASI Network (no edges)", template="plotly_white")
        return fig.to_dict()

    pos = nx.spring_layout(G, k=0.5, iterations=50, seed=42)
    degree_dict = dict(G.degree())
    max_deg = max(degree_dict.values()) if degree_dict else 1

    # Edge traces: width ~ |partial correlation|
    edge_traces = []
    for u, v, data in G.edges(data=True):
        x0, y0 = pos[u]
        x1, y1 = pos[v]
        corr = data.get("correlation", 0.0)
        width = 0.5 + 4.0 * abs(corr)  # scale 0.5–4.5
        color = "#e11d48" if corr > 0 else "#2563eb"
        edge_traces.append(
            go.Scatter(
                x=[x0, x1, None],
                y=[y0, y1, None],
                mode="lines",
                line=dict(color=color, width=width),
                hoverinfo="text",
                text=f"{u} — {v}<br>Partial r: {corr:.3f}",
                showlegend=False,
            )
        )

    # Node trace
    node_x = []
    node_y = []
    node_text = []
    node_size = []
    node_color = []
    hub_nodes = set(network_data.get("hubs", []))
    for node in G.nodes:
        x, y = pos[node]
        node_x.append(x)
        node_y.append(y)
        deg = degree_dict.get(node, 0)
        node_text.append(f"<b>{node}</b><br>Degree: {deg}")
        node_size.append(8 + 25 * (deg / (max_deg + 1e-6)))
        node_color.append("#7c3aed" if node in hub_nodes else "#64748b")

    node_trace = go.Scatter(
        x=node_x,
        y=node_y,
        mode="markers+text",
        text=[str(n) for n in G.nodes],
        textposition="top center",
        textfont=dict(size=8, color="#1e293b"),
        hoverinfo="text",
        hovertext=node_text,
        marker=dict(
            color=node_color,
            size=node_size,
            line=dict(width=1.5, color="#ffffff"),
        ),
        showlegend=False,
    )

    fig = go.Figure(data=edge_traces + [node_trace])
    fig.update_layout(
        title="SPIEC-EASI Inferred Network (Partial Correlation)",
        template="plotly_white",
        width=850,
        height=700,
        hovermode="closest",
        xaxis=dict(showgrid=False, zeroline=False, showticklabels=False),
        yaxis=dict(showgrid=False, zeroline=False, showticklabels=False),
        margin=dict(l=20, r=20, t=60, b=20),
    )
    return fig.to_dict()


def _run_spiec_easi_python(
    df: pd.DataFrame,
    method: str,
    lambda_min_ratio: float,
    nlambda: int,
    rep_num: int,
    subsample_ratio: Optional[float] = None,
    stars_threshold: float = 0.05,
    seed: int = 42,
) -> Dict[str, Any]:
    """The platform's implementation of spiec.easi for one table (the steps are listed at the top of this section)."""
    features = df.index.tolist()
    X = _spiec_easi_norm(df)                      # samples x features
    n_samples, n_features = X.shape

    lambdas = _lambda_path(X, lambda_min_ratio, nlambda)
    best_idx, instability, theta_best, selection = _stars_selection(
        X, method, lambdas, rep_num=rep_num, subsample_ratio=subsample_ratio,
        threshold=stars_threshold, seed=seed)
    best_lambda = float(lambdas[best_idx])

    # Refit on the full table at the selected lambda
    if method == "mb":
        beta = _meinshausen_buhlmann_path(X, np.array([best_lambda]))[0]
        nz = np.abs(beta) > _EPS
        adj = (nz | nz.T).astype(float)              # the 'or' rule, as in the subsamples
        np.fill_diagonal(adj, 0.0)
        pcor = _mb_partial_correlation(beta, nz)
    else:
        prec = _glasso_fit(X, best_lambda)
        adj = (np.abs(prec) > _EPS).astype(float)
        np.fill_diagonal(adj, 0.0)
        pcor = _beta_to_partial_correlation(pd.DataFrame(prec, index=features, columns=features)).values
    adj_df = pd.DataFrame(adj, index=features, columns=features)
    pcor_df = pd.DataFrame(pcor, index=features, columns=features) * adj_df

    network_data = _extract_network_data(pcor_df, adj_df)
    plot_data = _build_network_plot(network_data, pcor_df)

    warnings = list(selection["warnings"])
    if best_idx == 0 and len(instability) > 1 and instability[1] >= stars_threshold:
        warnings.append(f"StARS selected the sparsest lambda of the path: the instability crosses {stars_threshold:g} "
                        f"between the first two lambdas, and the network holds {int(adj.sum() // 2)} edges. A finer "
                        "path (nlambda) or a larger stars_threshold gives a denser network.")
    values = df.values.astype(float)
    if not np.allclose(values, np.round(values)):
        what = ("relative abundances" if np.allclose(values.sum(axis=0), 1.0, rtol=1e-3, atol=1e-3)
                else "non-integer values, not counts")
        warnings.append("SpiecEasi adds 1 to every value before the CLR, which assumes a count table; this table "
                        f"holds {what}, so the pseudocount dominates the rare taxa. Multiply by the sequencing "
                        "depth (or upload counts) for a count-scale network.")

    return {
        "adjacency_matrix": adj_df.to_dict(),
        "partial_correlation": pcor_df.to_dict(),
        "network_data": network_data,
        "stability_scores": instability.tolist(),
        "edge_frequencies": pd.DataFrame(theta_best, index=features, columns=features).to_dict(),
        "best_lambda": best_lambda,
        "best_lambda_index": int(best_idx),
        "lambda_path": lambdas.tolist(),
        "selection": {k: v for k, v in selection.items() if k != "warnings"},
        "n_samples": int(n_samples),
        "n_features": int(n_features),
        "n_edges": int(adj.sum() // 2),
        "possible_edges": int(n_features * (n_features - 1) // 2),
        "normalization": "clr(x + 1), zeros excluded from the centring (SpiecEasi:::.spiec.easi.norm)",
        "selection_rule": ("StARS as pulsar implements it: instability = 4 sum theta(1 - theta) / (p (p - 1)) over "
                           f"{int(n_samples)} samples in subsamples of {selection['subsample_size']}, made "
                           "non-decreasing along the path; the densest lambda before the instability first reaches "
                           f"{stars_threshold:g} (twice the paper's beta; SpiecEasi passes this value) is refit on the full table"),
        "plot_data": plot_data,
        "method": method,
        "warnings": warnings,
    }


# ─────────────────────────────── Helpers for pandas / JSON safety


def _sanitize_floats(obj: Any) -> Any:
    """Recursively convert NaN/Inf to None for JSON safety."""
    import math

    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, dict):
        return {k: _sanitize_floats(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_floats(v) for v in obj]
    return obj
