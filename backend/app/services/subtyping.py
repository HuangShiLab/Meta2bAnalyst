"""
Meta2bAnalyst - patient subtyping across omics layers (SNF, iCluster)
====================================================================

Part of Meta2bAnalyst's eight-step multi-omics protocol (a platform workflow
that follows a Chinese reading guide to Muller, Bamberger & Borenstein,
Nat. Microbiol. 2026); it answers the review's research question "how can
patients be grouped on the basis of variation across multiple molecular
layers?"  Two faithful re-implementations
of the classic integrative-clustering pair, in NumPy so they run in the
shipped image.  Both take the session tables (features x samples) and the
metadata, align the layers through ``align_layers`` (sample IDs or a
design key via ``link_by``) and share the downstream protocol: transform
each layer, build a patient representation, scan k with silhouette plus
bootstrap stability (``cluster_stability``), pick
``k = argmax jaccard_mean * (silhouette + 1) / 2``, build the consensus
matrix and, when a ``group_column`` is given, test cluster x group
association with chi-square (a same-cohort association, stated in the
report as NOT independent validation of the subtypes).  The bootstrap
stability and consensus re-sample patients and re-cluster the FIXED fused
network (the network is not re-fused per resample); the report says so.

run_snf - Similarity Network Fusion (Wang et al. 2014)
    Per layer: a patient-patient kernel with the paper's LOCAL scaling,
    ``S_ij = exp(-d_ij^2 / (2 eps_i eps_j))``, where ``d`` is Euclidean
    distance on the transformed profiles and ``eps_i`` is the mean
    distance of patient i to its ``n_neighbors`` nearest OTHER patients
    (the same local-scaling family as the SNFtool kernel, stated here
    rather than reproduced entry-for-entry).  The full kernel P, the kNN
    graphs and the fusion loop are the SNFtool reference implementation
    (verified against SNFtool::SNF): the full kernel P
    is normalised to rows summing to 1 with the diagonal set to 0.5
    (self-similarity), and the kNN transition graph W keeps the
    ``n_neighbors`` strongest neighbours INCLUDING self, row-stochastic
    and fixed for the whole fusion.  The full kernels are then fused for
    ``n_fusion`` rounds with the paper's update (Wang 2014, Eq. 3;
    identical to SNFtool::SNF):

        P_i <- W_i ( mean over the OTHER layers j != i of P_j ) W_i^T,
        re-normalised: diagonal back to 0.5, rows to sum 1, symmetrised
        (a row that sums to 0 gets the uniform 1/n).

    The fused network is the mean of the final full kernels, normalised
    the same way (diagonal 0.5, rows sum 1).  With a single layer there
    is nothing to fuse and the network is that layer's kernel - stated
    as such in the report.

run_icluster - iCluster (Shen, Olshen & Ladanyi 2009)
    A joint latent variable model ``X_b ~ Z L_b^T`` with one shared
    factor-score matrix Z (n x q, unit-norm columns) and sparse block
    loadings L_b, fitted by an alternating regularised-SVD scheme (the
    spectral cousin of the published EM):
      1. Z starts as the top-q left singular vectors of the
         column-concatenated standardised blocks;
      2. loadings: with Z fixed, each block solves the lasso
         ``min 0.5*||X_b - Z L_b^T||_F^2 + lambda_ * ||L_b||_1``, whose
         solution is the elementwise soft-threshold
         ``L_b = soft(Z^T X_b, lambda_)``.  Because every block is
         column-standardised and Z has unit columns, the noise entries of
         ``Z^T X_b`` are of order 1, so lambda_ is a threshold in noise
         units and stays comparable across n and p (it is NOT the
         published iCluster+ per-feature penalty calibration);
      3. factor scores: ``Z <- least squares of X on [L_1 .. L_K]``,
         columns re-normalised to unit norm (the scale returns through
         the next step 2).
    ``latent_dim`` q is chosen by a BIC analogue over 1..max_latent_dim,
    ``BIC(q) = SSR(q) + q * (sum_b p_b) * ln(n)`` with SSR the sum of
    squared residuals of the fitted model: a Gaussian RSS analogue, NOT
    the published iCluster+ likelihood BIC; this is stated in the report.
    The published EM is NOT reproduced; this is stated in the report.

Neither module calls R, torch or the network; both are deterministic for
a fixed ``random_state``.

References
----------
- Wang B, Mezlini A M, Demir F, et al. Similarity network fusion for
  aggregating data types on a genomic scale. Nat. Methods 11:333-337
  (2014). doi:10.1038/nmeth.2810
- Shen R, Olshen A B, Ladanyi M. Integrative clustering of multiple
  genomic data types using a joint latent variable model with application
  to breast and lung cancer subtype analysis. Bioinformatics 25:2906-2912
  (2009). doi:10.1093/bioinformatics/btp543
- Mo Q, Wang S, Seshan V E, et al. Pattern discovery and cancer gene
  identification in integrated cancer genomic data (iCluster+, the sparse
  penalty variant). Proc. Natl Acad. Sci. USA 110:4245-4250 (2013).
  doi:10.1073/pnas.1208949110
"""
from __future__ import annotations

import itertools
import logging
import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from scipy.stats import chi2_contingency

from app.services.multiomics_common import (
    FIDELITY_REIMPLEMENTATION,
    align_layers,
    check_orientation,
    clr_transform,
    cluster_stability,
    consensus_matrix,
    engine_record,
    fill_feature_mean,
    prepare_metabolome,
    sanitize_json,
    top_table,
)

logger = logging.getLogger(__name__)

ENGINE_SNF = "snf-numpy"
ENGINE_ICLUSTER = "icluster-numpy"

REFERENCE_SNF = (
    "Wang et al. 2014, Similarity network fusion for aggregating data types on a "
    "genomic scale, Nat. Methods 11:333-337 (2014), doi:10.1038/nmeth.2810"
)
NOTE_SNF = (
    "reimplementation of similarity network fusion (locally scaled Gaussian kernels, "
    "kNN graphs, iterative status-matrix fusion) in NumPy; not the R SNFtool package"
)

REFERENCE_ICLUSTER = (
    "Shen, Olshen & Ladanyi 2009, Integrative clustering of multiple genomic data types "
    "using a joint latent variable model with application to breast cancer, "
    "Bioinformatics 25:2906-2912 (2009), doi:10.1093/bioinformatics/btp543; "
    "Mo Q, Wang S, Seshan VE, et al. 2013 (iCluster+, sparse penalty), PNAS 110:4245-4250, "
    "doi:10.1073/pnas.1208949110"
)
NOTE_ICLUSTER = (
    "reimplementation of the iCluster joint latent variable model by an alternating "
    "regularised-SVD scheme with soft-thresholded loadings; not the published EM "
    "(iClusterPlus), lambda_ has no published default calibration"
)

K_RULE = "argmax over k of jaccard_mean * (silhouette + 1) / 2"
STABILITY_READING = (
    "A real subgroup re-forms under bootstrap resampling (mean Jaccard near 1); "
    "a value near 0 means the group is chance."
)


# ──────────────────────────────────────────────────────────────────────────────
# Shared preprocessing and small numeric helpers
# ──────────────────────────────────────────────────────────────────────────────

_TRUE_STRINGS = {"true", "t", "yes", "y", "1", "on"}
_FALSE_STRINGS = {"false", "f", "no", "n", "0", "off"}


def _as_int(value: Any, name: str) -> Optional[int]:
    """An LLM agent tends to pass scalars as strings ("5"); coerce or say
    clearly what was wrong instead of dying in a C-level comparison."""
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be an integer, got {value!r}") from None


def _as_float(value: Any, name: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number, got {value!r}") from None


def _as_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in _TRUE_STRINGS:
            return True
        if v in _FALSE_STRINGS:
            return False
    raise ValueError(f"{name} must be a boolean (true/false), got {value!r}")


def _as_k_range(value: Any, name: str = "k_range") -> List[int]:
    """k_range accepts a list/tuple of ints or a string like "2,3,4" / "2-5"."""
    if isinstance(value, str):
        ks: List[int] = []
        for part in value.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                lo, _, hi = part.partition("-")
                try:
                    ks.extend(range(int(lo), int(hi) + 1))
                except ValueError:
                    raise ValueError(f"{name} must be like '2,3,4' or '2-5', got {value!r}") from None
            else:
                ks.append(_as_int(part, name))   # type: ignore[arg-type]
        return ks
    if isinstance(value, (list, tuple)):
        out = []
        for v in value:
            iv = _as_int(v, name)
            if iv is None:
                raise ValueError(f"{name} holds a null; integers are required")
            out.append(iv)
        return out
    iv = _as_int(value, name)
    if iv is None:
        raise ValueError(f"{name} must be integers like (2, 3, 4) or '2-5', got {value!r}")
    return [iv]


def _prepare_layer(M: pd.DataFrame, kind: str, top_n_features: int, scale: bool) -> pd.DataFrame:
    """One layer (samples x features) -> transform, impute, truncate, standardise."""
    if kind == "microbiome":
        if (M.to_numpy(dtype=float) < 0).any():
            raise ValueError(
                "the microbiome layer holds negative values; CLR needs non-negative "
                "counts / relative abundances")
        P = fill_feature_mean(clr_transform(M))
    else:
        if (M.to_numpy(dtype=float) < 0).any():
            raise ValueError(
                "the metabolome layer holds negative intensities; subtyping expects "
                "non-negative (e.g. log-transformable) intensities")
        P = fill_feature_mean(prepare_metabolome(M, transform="log"))
    if top_n_features and P.shape[1] > int(top_n_features):
        var = np.asarray(P.var(axis=0, ddof=0).to_numpy(), dtype=float)
        keep = np.argsort(-var, kind="stable")[: int(top_n_features)]
        P = P.iloc[:, keep]
    if scale:
        A = P.to_numpy(dtype=float)
        mu = A.mean(axis=0)
        sd = A.std(axis=0, ddof=0)
        sd = np.where(sd > 0, sd, 1.0)
        P = pd.DataFrame((A - mu) / sd, index=P.index, columns=P.columns)
    return P


def _prepare_blocks(al: Dict[str, Any], top_n_features: int, scale: bool) -> Tuple[List[pd.DataFrame], List[str]]:
    X, Y = al["X"], al["Y"]
    blocks = [_prepare_layer(X, "microbiome", top_n_features, scale)]
    names = ["microbiome"]
    if Y is not None:
        blocks.append(_prepare_layer(Y, "metabolome", top_n_features, scale))
        names.append("metabolome")
    return blocks, names


def _standardise_columns(A: np.ndarray) -> np.ndarray:
    mu = A.mean(axis=0)
    sd = A.std(axis=0, ddof=0)
    sd = np.where(sd > 0, sd, 1.0)
    return (A - mu) / sd


def _valid_ks(k_range: Sequence[int], n: int) -> List[int]:
    ks = sorted({int(k) for k in k_range if int(k) >= 2 and 2 * int(k) <= n})
    if not ks:
        raise ValueError(
            f"no usable k in k_range={list(k_range)} for n={n} samples "
            f"(need 2 <= k <= n//2={n // 2}); supply more samples or a smaller k_range")
    return ks


def _resolve_k(k: Optional[int], ks: List[int], n: int) -> Tuple[List[int], Optional[int]]:
    """Validated k list; an explicit k is used for the selection but the others are still reported."""
    if k is None:
        return ks, None
    k = int(k)
    if k < 2 or 2 * k > n:
        raise ValueError(f"k={k} is not usable for n={n} samples (need 2 <= k <= n//2={n // 2})")
    return sorted(set(ks) | {k}), k


# ──────────────────────────────────────────────────────────────────────────────
# SNF kernels and fusion
# ──────────────────────────────────────────────────────────────────────────────

def _local_kernel(mat: np.ndarray, n_neighbors: int) -> np.ndarray:
    """Locally scaled Gaussian kernel (Wang et al. 2014).

    eps_i = mean Euclidean distance of patient i to its ``n_neighbors``
    nearest other patients; S_ij = exp(-d_ij^2 / (2 eps_i eps_j))."""
    from scipy.spatial.distance import pdist, squareform
    d = squareform(pdist(mat, "euclidean"))
    d = (d + d.T) / 2.0
    np.fill_diagonal(d, 0.0)
    n = d.shape[0]
    nn = int(max(1, min(n_neighbors, n - 1)))
    dn = d.copy()
    np.fill_diagonal(dn, np.inf)
    eps = np.partition(dn, nn - 1, axis=1)[:, :nn].mean(axis=1)
    pos = eps[eps > 0]
    fallback = float(pos.min()) if pos.size else 1.0
    eps = np.where(eps > 0, eps, fallback)
    return np.exp(-(d ** 2) / (2.0 * np.outer(eps, eps)))


def _row_normalise(M: np.ndarray) -> np.ndarray:
    """Rows sum to 1; a row that sums to 0 gets the uniform 1/n."""
    s = M.sum(axis=1, keepdims=True)
    return np.divide(M, s, out=np.full_like(M, 1.0 / M.shape[1]), where=s > 0)


def _normalise_mdiag(X: np.ndarray) -> np.ndarray:
    """SNFtool's ``normalize()``: divide by 2*(row sum minus the diagonal),
    set the diagonal to 0.5 (self-similarity) and symmetrise."""
    rs = X.sum(axis=1) - np.diagonal(X)
    rs = np.where(rs > 0, rs, 1.0)
    X = X / (2.0 * rs[:, None])
    np.fill_diagonal(X, 0.5)
    return (X + X.T) / 2.0


def _snf_kernels(mat: np.ndarray, n_neighbors: int) -> Tuple[np.ndarray, np.ndarray]:
    """Full kernel P (rows sum to 1, diagonal 0.5, symmetric) and the fixed
    row-stochastic kNN transition graph W keeping the ``n_neighbors``
    strongest neighbours INCLUDING self (SNFtool ``.dominateset``)."""
    n = mat.shape[0]
    nn = int(max(1, min(n_neighbors, n - 1)))
    S = _local_kernel(mat, n_neighbors)
    off = S.sum(axis=1) - np.diagonal(S)
    off = np.where(off > 0, off, 1.0)
    P = S / (2.0 * off[:, None])
    np.fill_diagonal(P, 0.5)
    P = (P + P.T) / 2.0
    keep = np.argsort(-P, axis=1)[:, :nn]            # top nn incl. self (diag 0.5)
    W = np.zeros_like(P)
    rows = np.repeat(np.arange(n), nn)
    W[rows, keep.ravel()] = P[rows, keep.ravel()]
    return P, _row_normalise(W)


def _snf_fuse(kernels: List[np.ndarray], knn_graphs: List[np.ndarray], n_fusion: int) -> np.ndarray:
    """The paper's iterative update (identical to SNFtool::SNF):

        S_i <- W_i ( mean over the OTHER layers j != i of P_j ) W_i^T,
        then P_i is re-normalised (diagonal back to 0.5, rows to sum 1,
        symmetrised); W_i are the FIXED row-stochastic kNN graphs.

    The fused network is the mean of the final full kernels, normalised the
    same way (diagonal 0.5, rows sum 1).  With a single layer there is
    nothing to fuse and the network is that layer's kernel.
    """
    C = len(kernels)
    if C == 1:
        return kernels[0].copy()
    Wall = [P.copy() for P in kernels]
    for _ in range(max(1, int(n_fusion))):
        nxt = []
        for i in range(C):
            others = np.zeros_like(Wall[0])
            for j in range(C):
                if j != i:
                    others += Wall[j]
            nxt.append(knn_graphs[i] @ (others / (C - 1)) @ knn_graphs[i].T)
        Wall = [_normalise_mdiag(M) for M in nxt]
    fused = np.zeros_like(Wall[0])
    for M in Wall:
        fused += M
    return _normalise_mdiag(fused / C)


def _spectral_labels(affinity: np.ndarray, k: int, seed: int) -> np.ndarray:
    """Spectral clustering on a precomputed affinity, with deterministic
    fallbacks for the occasional ARPACK non-convergence (random-init
    eigen-solver, then a bumped n_init)."""
    from sklearn.cluster import SpectralClustering
    if affinity.shape[0] <= k:
        raise ValueError(f"need more than k={k} samples to fit k clusters (got {affinity.shape[0]})")
    attempts: List[Dict[str, Any]] = [{}, {"eigen_solver": "random"},
                                      {"eigen_solver": "arpack", "n_init": 30}]
    last: Exception = RuntimeError("no attempt was made")
    for a, extra in enumerate(attempts):
        try:
            model = SpectralClustering(
                n_clusters=int(k), affinity="precomputed", assign_labels="kmeans",
                random_state=int(seed) + a, **extra)
            labels = np.asarray(model.fit_predict(affinity))
            if len(np.unique(labels)) > 1:
                return labels
            last = ValueError(f"spectral clustering collapsed to a single cluster at k={k}")
        except Exception as exc:      # ARPACK non-convergence and friends
            last = exc
    raise ValueError(f"spectral clustering failed at k={k}: {last}")


def _sil_distance_from_similarity(F: np.ndarray) -> np.ndarray:
    """Silhouette distance for a fused similarity: 1 - S, min-max stretched.

    Row-normalised fused similarities live on a compressed ~1/n scale (the
    off-diagonal mass sums to 0.5), so a raw ``1 - S`` puts every pairwise
    distance between 0.95 and 1 and the silhouette cannot tell k=2 from k=3.
    The stretch rescales that axis; silhouette itself is scale-invariant, so
    only the shift - which a raw 1 - S arbitrarily fixes at 1 - changes."""
    D = 1.0 - F
    off = ~np.eye(D.shape[0], dtype=bool)
    dmin, dmax = float(D[off].min()), float(D[off].max())
    if dmax > dmin:
        D = (D - dmin) / (dmax - dmin)
    np.fill_diagonal(D, 0.0)
    return np.clip(D, 0.0, None)


def _silhouette(distance: Optional[np.ndarray], coords: Optional[np.ndarray], labels: np.ndarray) -> float:
    from sklearn.metrics import silhouette_score
    try:
        if distance is not None:
            return float(silhouette_score(distance, labels, metric="precomputed"))
        return float(silhouette_score(coords, labels, metric="euclidean"))
    except ValueError:                # a cluster smaller than 2, single cluster, ...
        return float("nan")


# ──────────────────────────────────────────────────────────────────────────────
# iCluster fit
# ──────────────────────────────────────────────────────────────────────────────

def _soft(M: np.ndarray, t: float) -> np.ndarray:
    return np.sign(M) * np.maximum(np.abs(M) - t, 0.0)


def _icluster_fit(mats: List[np.ndarray], q: int, lam: float, n_iter: int
                  ) -> Tuple[np.ndarray, List[np.ndarray], float]:
    """Alternating regularised-SVD fit of X_b ~ Z L_b^T (see module docstring).

    With Z fixed at unit-norm columns, each block solves the lasso
    ``min 0.5*||X_b - Z L_b^T||_F^2 + lam*||L_b||_1``, whose exact solution is
    the elementwise soft-threshold ``L_b = soft(Z^T X_b, lam)``; with L fixed,
    Z is the least-squares refit with columns re-normalised.  Because the
    blocks are column-standardised, the noise entries of ``Z^T X_b`` are of
    order 1 regardless of n, so ``lam`` stays a threshold in noise units
    (comparable across n and p).

    Returns Z (n x q, unit-norm columns), the loadings L_b (p_b x q,
    soft-thresholded at ``lam``) and the SSR of the fitted model.
    """
    n = mats[0].shape[0]
    X = np.hstack(mats)
    U, _s, _vt = np.linalg.svd(X, full_matrices=False)
    qq = int(min(q, U.shape[1]))
    Z = np.array(U[:, :qq], dtype=float, copy=True)
    if qq < q:
        Z = np.hstack([Z, np.zeros((n, q - qq))])
    for _ in range(max(1, int(n_iter))):
        Ls = [_soft(Z.T @ M, lam).T for M in mats]         # each (p_b x q)
        Wcat = np.vstack(Ls)                               # (P x q)
        if not np.any(Wcat):
            raise ValueError(
                f"lambda_={lam} soft-thresholds every loading to zero; lower lambda_")
        G = Wcat.T @ Wcat
        Zf = X @ Wcat @ np.linalg.pinv(G)
        nrm = np.linalg.norm(Zf, axis=0)
        nrm = np.where(nrm > 0, nrm, 1.0)
        Z = Zf / nrm
    Ls = [_soft(Z.T @ M, lam).T for M in mats]             # (p_b x q)
    Wcat = np.vstack(Ls)
    resid = X - Z @ Wcat.T
    ssr = float((resid ** 2).sum())
    return Z, Ls, ssr


# ──────────────────────────────────────────────────────────────────────────────
# Shared downstream: k selection, clinical crosstab, marker table
# ──────────────────────────────────────────────────────────────────────────────

def _k_selection(
    cluster_fn: Callable[[np.ndarray, int], np.ndarray],
    n: int,
    sil_fn: Callable[[np.ndarray], float],
    ks: Sequence[int],
    n_bootstrap: int,
    seed: int,
) -> List[Dict[str, Any]]:
    """Silhouette + bootstrap stability for every k (the per-k table)."""
    stab = cluster_stability(cluster_fn, int(n), ks, n_bootstrap=int(n_bootstrap), seed=int(seed))
    rows = []
    for kk in ks:
        labels = np.asarray(cluster_fn(np.arange(int(n)), int(kk)))
        sil = float(sil_fn(labels))
        rec = {
            "k": int(kk),
            "silhouette": sil,
            "jaccard_mean": float(stab["per_k"][int(kk)]["jaccard_mean"]),
            "jaccard_min": float(stab["per_k"][int(kk)]["jaccard_min"]),
            "ari_mean": float(stab["per_k"][int(kk)]["ari_mean"]),
            "n_clusters": int(len(np.unique(labels))),
            "n_resamples_skipped": int(stab["per_k"][int(kk)]["n_resamples_skipped"]),
        }
        rec["selection_score"] = rec["jaccard_mean"] * (sil + 1.0) / 2.0 if np.isfinite(sil) else -1.0
        rows.append(rec)
    return rows


def _skipped_resamples_note(sel_rows: List[Dict[str, Any]]) -> Optional[str]:
    """Bootstrap resamples that held too few distinct samples to cluster."""
    skipped = {int(r["k"]): int(r.get("n_resamples_skipped", 0)) for r in sel_rows}
    if not any(skipped.values()):
        return None
    return ("Some bootstrap resamples held fewer distinct samples than clusters and could not be "
            "clustered (skipped: " + ", ".join(f"k={k}: {v}" for k, v in sorted(skipped.items()) if v)
            + "); the stability is the mean over the remaining resamples, and with this few samples "
            "it is a rough guide only.")


def _clinical_block(labels: np.ndarray, meta: Optional[pd.DataFrame], group_column: Optional[str]
                    ) -> Dict[str, Any]:
    """Chi-square of cluster x group; flags cells whose expected count is < 5."""
    out: Dict[str, Any] = {"p": None, "chi2": None, "cramers_v": None, "crosstab": None, "rough": False}
    if not group_column:
        return out
    if meta is None or group_column not in meta.columns:
        raise ValueError(
            f"group_column {group_column!r} was requested but is not in the metadata; "
            "supply metadata_df with that column")
    gvals = meta[group_column]
    ok = np.asarray(gvals.notna().to_numpy(), dtype=bool)
    if ok.sum() < 3 or len(np.unique(gvals[ok])) < 2:
        logger.info("group_column %s has too few usable values for a chi-square", group_column)
        return out
    groups = np.asarray(gvals[ok].astype(str), dtype=object)
    ct = pd.crosstab(pd.Series(labels[ok], name="cluster"),
                     pd.Series(groups, name=group_column))
    arr = ct.to_numpy(dtype=float)
    chi2, p, _dof, expected = chi2_contingency(arr)
    n_tot = float(arr.sum())
    r_c, c_c = arr.shape
    v = float("nan")
    if min(r_c, c_c) > 1 and n_tot > 0:
        v = math.sqrt(chi2 / (n_tot * (min(r_c, c_c) - 1)))
    out.update(p=float(p), chi2=float(chi2), cramers_v=v,
               crosstab=ct.reset_index(), rough=bool((expected < 5).any()))
    return out


def _marker_table(blocks: List[pd.DataFrame], block_names: List[str], mats: List[np.ndarray],
                  labels: np.ndarray, Ls: Optional[List[np.ndarray]] = None) -> pd.DataFrame:
    """Features ranked by between-cluster ANOVA F (iCluster also weighs the |loading|)."""
    names: List[str] = []
    blk: List[str] = []
    for bdf, bname in zip(blocks, block_names):
        names.extend(str(c) for c in bdf.columns)
        blk.extend([bname] * bdf.shape[1])
    Xall = np.hstack(mats)
    from sklearn.feature_selection import f_classif
    with np.errstate(divide="ignore", invalid="ignore"):
        F, _p = f_classif(Xall, labels)
    F = np.where(np.isfinite(F), F, 0.0)
    sd = Xall.std(axis=0, ddof=0)
    sd = np.where(sd > 0, sd, 1.0)
    clusters = [int(c) for c in np.unique(labels)]
    smd = np.zeros((len(clusters), Xall.shape[1]))
    for r, c in enumerate(clusters):
        m = labels == c
        smd[r] = (Xall[m].mean(axis=0) - Xall[~m].mean(axis=0)) / sd
    best = np.argmax(np.abs(smd), axis=0)
    df = pd.DataFrame({
        "feature": names,
        "block": blk,
        "anova_F": F,
        "top_cluster": [f"cluster_{clusters[i] + 1}" for i in best],
        "smd_top_cluster": smd[best, np.arange(Xall.shape[1])],
    })
    if Ls is not None:
        load = np.concatenate([np.linalg.norm(L, axis=1) for L in Ls])
        df["loading_norm"] = load
        df["loading_x_F"] = F * load
        return df.sort_values("loading_x_F", ascending=False, kind="mergesort").reset_index(drop=True)
    return df.sort_values("anova_F", ascending=False, kind="mergesort").reset_index(drop=True)


# ──────────────────────────────────────────────────────────────────────────────
# Plots
# ──────────────────────────────────────────────────────────────────────────────

def _cluster_scatter(coords: np.ndarray, labels: np.ndarray, samples: Sequence[str],
                    xlabel: str, ylabel: str, title: str) -> Dict[str, Any]:
    fig = go.Figure()
    x = coords[:, 0]
    y = coords[:, 1] if coords.shape[1] > 1 else np.zeros(len(x))
    for c in np.unique(labels):
        m = labels == c
        idx = np.where(m)[0]
        fig.add_trace(go.Scatter(
            x=x[m], y=y[m], mode="markers", name=f"cluster {int(c) + 1} (n={int(m.sum())})",
            text=[str(samples[i]) for i in idx], marker=dict(size=8, opacity=0.85),
            hovertemplate="<b>%{text}</b><br>" + xlabel + " %{x:.3f}<br>" + ylabel + " %{y:.3f}<extra></extra>"))
    fig.update_layout(title=title, xaxis_title=xlabel, yaxis_title=ylabel,
                      template="plotly_white", width=760, height=620,
                      legend=dict(orientation="h", y=-0.12, x=0.5, xanchor="center"))
    return fig.to_dict()


def _consensus_heatmap(cons: np.ndarray, labels: np.ndarray, samples: Sequence[str], k: int) -> Dict[str, Any]:
    order = np.argsort(labels, kind="stable")
    C = cons[np.ix_(order, order)]
    ids = [str(samples[i]) for i in order]
    fig = go.Figure(go.Heatmap(
        z=C, x=ids, y=ids, colorscale="Viridis",
        colorbar=dict(title="consensus")))
    fig.update_layout(
        title=f"Consensus matrix at k={k} (samples ordered by cluster; fraction of "
              f"bootstrap resamples in which two samples share a cluster)",
        template="plotly_white", width=720, height=680,
        xaxis=dict(showticklabels=False, ticks=""), yaxis=dict(showticklabels=False, ticks=""))
    return fig.to_dict()


def _stability_bar(rows: List[Dict[str, Any]], k_sel: int) -> Dict[str, Any]:
    ks = [r["k"] for r in rows]
    jm = [r["jaccard_mean"] for r in rows]
    jn = [r["jaccard_min"] for r in rows]
    cols = ["#1b7837" if r["k"] == k_sel else "#a6dba0" for r in rows]
    fig = go.Figure()
    fig.add_trace(go.Bar(x=[str(k) for k in ks], y=jm, name="Jaccard mean",
                         marker_color=cols, hovertemplate="k=%{x}<br>mean %{y:.3f}<extra></extra>"))
    fig.add_trace(go.Bar(x=[str(k) for k in ks], y=jn, name="Jaccard min",
                         marker_color="#bdbdbd", hovertemplate="k=%{x}<br>min %{y:.3f}<extra></extra>"))
    fig.update_layout(
        title=f"Bootstrap stability per k (green = selected k={k_sel}); "
              "near 1 the clusters re-form under resampling",
        xaxis_title="k (number of clusters)", yaxis_title="Jaccard", yaxis=dict(range=[0, 1]),
        template="plotly_white", width=760, height=460,
        legend=dict(orientation="h", y=-0.2, x=0.5, xanchor="center"))
    return fig.to_dict()


def _loadings_heatmap(Ls: List[np.ndarray], block_names: List[str],
                      blocks: List[pd.DataFrame], top: int = 20) -> Optional[Dict[str, Any]]:
    yl: List[str] = []
    rows = []
    for L, bname, bdf in zip(Ls, block_names, blocks):
        ln = np.linalg.norm(L, axis=1)
        idx = np.argsort(-ln, kind="stable")[:top]
        idx = idx[np.linalg.norm(L[idx], axis=1) > 0]
        if idx.size:
            rows.append(L[idx])
            yl.extend(f"{bname}|{bdf.columns[i]}" for i in idx)
    if not yl:
        return None
    z = np.vstack(rows)
    fig = go.Figure(go.Heatmap(
        z=z, y=yl, x=[f"latent {j + 1}" for j in range(z.shape[1])],
        colorscale="RdBu", zmid=0, colorbar=dict(title="loading")))
    fig.update_layout(title="Top loadings per block (soft-thresholded, unit-Z scale)",
                      template="plotly_white", width=760, height=max(420, 16 * len(yl)),
                      xaxis=dict(tickfont=dict(size=10)), yaxis=dict(tickfont=dict(size=9)))
    return fig.to_dict()


def _stability_reading_text(mean: float, mn: float) -> str:
    verdict = ("the groups re-form under resampling"
               if mean >= 0.7 else
               "the grouping is only partly reproducible under resampling - be careful"
               if mean >= 0.4 else
               "the groups barely re-form under resampling: treat them as chance until validated")
    return (f"Bootstrap stability at the selected k: mean Jaccard {mean:.2f} (min {mn:.2f}) - "
            f"{verdict}. {STABILITY_READING} Stability re-samples patients and re-clusters the "
            "fixed representation of the full cohort (the SNF network is not re-fused and the "
            "iCluster model is not re-fitted per resample), so these values are optimistic "
            "bounds on reproducibility.")


# ──────────────────────────────────────────────────────────────────────────────
# Module A: SNF
# ──────────────────────────────────────────────────────────────────────────────

def run_snf(
    df: pd.DataFrame,
    df2: Optional[pd.DataFrame] = None,
    metadata_df: Optional[pd.DataFrame] = None,
    k: Optional[int] = None,
    k_range: Sequence[int] = (2, 3, 4, 5, 6),
    n_neighbors: int = 20,
    n_fusion: int = 20,
    n_bootstrap: int = 30,
    scale: bool = True,
    group_column: Optional[str] = None,
    top_n_features: int = 200,
    random_state: int = 42,
    link_by: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Similarity network fusion of microbiome (+ metabolome) patient networks.

    Args:
        df, df2: session tables, FEATURES x SAMPLES (microbiome, metabolome;
            the metabolome may be omitted, which skips fusion and clusters the
            microbiome kernel alone - stated in the report).
        metadata_df: samples x variables, needed for ``group_column`` or ``link_by``.
        k: use this k instead of the argmax rule (the other k are still reported).
        k_range: candidate numbers of clusters.
        n_neighbors: kNN graph size and the local-scale neighbourhood.
        n_fusion: status-matrix fusion iterations (paper default 20).
        n_bootstrap: bootstrap resamples for stability and the consensus matrix.
        scale: standardise each layer's columns after the transform.
        group_column: metadata column for the cluster x group chi-square.
        top_n_features: keep at most this many highest-variance features per layer.
        random_state: everything seeded from it (deterministic).
        link_by: metadata columns forming the design key when the layers name
            the same sample differently.

    Returns:
        JSON-safe dict: assignments, stability/k-selection tables, consensus
        heatmap as ``plot_data``, statistics, report text and extra plots.
    """
    # LLM agents pass scalars as strings ("5", "false", "2-5", "subject,week");
    # coerce at the boundary so nothing dies in a C-level comparison or treats
    # the string "false" as truthy.
    k = _as_int(k, "k")
    k_range = _as_k_range(k_range)
    n_neighbors = _as_int(n_neighbors, "n_neighbors")
    n_fusion = _as_int(n_fusion, "n_fusion")
    n_bootstrap = _as_int(n_bootstrap, "n_bootstrap")
    top_n_features = _as_int(top_n_features, "top_n_features")
    random_state = _as_int(random_state, "random_state")
    scale = _as_bool(scale, "scale")
    if isinstance(link_by, str):
        link_by = [p.strip() for p in link_by.split(",") if p.strip()]
    if link_by is not None and metadata_df is None:
        raise ValueError("link_by names metadata columns, so metadata_df is required")
    # a samples-x-features table must be rejected clearly, not clustered with
    # feature names as "samples"
    if metadata_df is not None:
        check_orientation(df, metadata_df, "microbiome")
        if df2 is not None:
            check_orientation(df2, metadata_df, "metabolome")
    al = align_layers(df, df2, metadata_df, link_by=link_by)
    samples: List[str] = al["samples"]
    n = int(al["n_samples"])
    meta = al["meta"]
    if meta is not None:
        meta = meta.reindex(samples)
    blocks, block_names = _prepare_blocks(al, top_n_features, scale)
    mats = [b.to_numpy(dtype=float) for b in blocks]

    pairs = [_snf_kernels(m, n_neighbors) for m in mats]
    kernels = [p for p, _w in pairs]
    knn_graphs = [w for _p, w in pairs]
    F = _snf_fuse(kernels, knn_graphs, int(n_fusion))
    D = _sil_distance_from_similarity(F)

    ks, k_given = _resolve_k(k, _valid_ks(k_range, n), n)

    calls = itertools.count(1)

    def cluster_fn(idx: np.ndarray, kk: int) -> np.ndarray:
        # bootstrap resampling repeats samples: cluster the UNIQUE submatrix, map back;
        # every call gets the next seed in a deterministic sequence, so the stability
        # scan sees the solver's own seed variance ("another random seed" of the protocol)
        seed = int(random_state) + next(calls)
        uniq, inv = np.unique(np.asarray(idx), return_inverse=True)
        sub = F[np.ix_(uniq, uniq)]
        return _spectral_labels(sub, int(kk), seed)[inv]

    sil_fn = lambda labels: _silhouette(D, None, labels)  # noqa: E731
    sel_rows = _k_selection(cluster_fn, n, sil_fn, ks, n_bootstrap, random_state)

    if k_given is not None:
        k_sel, k_rule = k_given, f"user-specified k={k_given}"
    else:
        best = max(range(len(sel_rows)), key=lambda i: sel_rows[i]["selection_score"])
        k_sel, k_rule = int(sel_rows[best]["k"]), K_RULE
    rec_sel = next(r for r in sel_rows if r["k"] == k_sel)
    labels = np.asarray(cluster_fn(np.arange(n), k_sel))
    n_found = int(len(np.unique(labels)))
    cons = consensus_matrix(cluster_fn, n, k_sel, n_bootstrap=int(n_bootstrap), seed=random_state)

    clinical = _clinical_block(labels, meta, group_column)

    feat_df = _marker_table(blocks, block_names, mats, labels)
    assign = pd.DataFrame({"sample": samples, "cluster": (labels + 1).astype(int)})
    if clinical["crosstab"] is not None:
        gcol = [None if pd.isna(v) else str(v) for v in meta[group_column].to_numpy()]  # type: ignore[index]
        assign["group"] = gcol

    sel_df = pd.DataFrame(sel_rows)
    sel_df["selected"] = [bool(r["k"] == k_sel) for r in sel_rows]
    stats: Dict[str, Any] = {
        "k_selected": int(k_sel),
        "k_rule": k_rule,
        "silhouette": float(rec_sel["silhouette"]) if np.isfinite(rec_sel["silhouette"]) else None,
        "stability_jaccard_mean": float(rec_sel["jaccard_mean"]),
        "stability_jaccard_min": float(rec_sel["jaccard_min"]),
        "n_clusters_found": n_found,
        "clinical_support_p": clinical["p"],
        "chi_square": clinical["chi2"],
        "cramers_v": clinical["cramers_v"] if clinical["cramers_v"] is not None and np.isfinite(clinical["cramers_v"]) else None,
        "n_neighbors": int(max(1, min(n_neighbors, n - 1))),
        "n_fusion": int(n_fusion),
        "n_bootstrap": int(n_bootstrap),
        "n_resamples_skipped": int(sum(int(r.get("n_resamples_skipped", 0)) for r in sel_rows)),
        "n_layers": len(mats),
        "n_features_microbiome": int(blocks[0].shape[1]),
        "n_features_metabolome": int(blocks[1].shape[1]) if len(blocks) > 1 else 0,
    }

    layers_desc = " + ".join(block_names)
    report_text = [
        f"Similarity network fusion (Wang et al. 2014) built a patient-patient network for each layer "
        f"({layers_desc}; locally scaled Gaussian kernel, {stats['n_neighbors']} nearest neighbours) and fused "
        f"{len(mats)} network(s) over {int(n_fusion)} iterations with the paper's update "
        f"P_i <- W_i (mean over the other layers) W_i^T (fixed row-stochastic kNN graphs W, diagonal 0.5, "
        f"rows re-normalised); spectral clustering on the fused network at k={k_sel} ({k_rule}) found "
        f"{n_found} cluster(s) of {n} patients.",
        f"Per-layer preprocessing: centred log-ratio (microbiome) / log (metabolome), mean imputation, "
        f"features entering the kernels: "
        f"{', '.join(f'{b.shape[1]} {nm}' for b, nm in zip(blocks, block_names))} "
        f"(top_n_features cap {int(top_n_features)} per layer, highest-variance kept first), "
        f"column standardisation ({'on' if scale else 'off'}); silhouette on the min-max stretched "
        f"fused distance {stats['silhouette'] if stats['silhouette'] is not None else float('nan'):.2f}.",
        _stability_reading_text(float(rec_sel["jaccard_mean"]), float(rec_sel["jaccard_min"])),
        "The clusters are descriptive of THIS cohort: treat them as hypotheses until the subgroups are "
        "reproduced in an independent cohort and supported by independent clinical variables.",
    ]
    skipped_note = _skipped_resamples_note(sel_rows)
    if skipped_note:
        report_text.insert(3, skipped_note)
    if clinical["p"] is not None:
        rough = (" Expected counts are below 5 in some cells, so the chi-square approximation is rough."
                 if clinical["rough"] else "")
        report_text.append(
            f"Cluster x {group_column} association: chi-square = {clinical['chi2']:.2f}, "
            f"p = {clinical['p']:.3g}, Cramer's V = {clinical['cramers_v']:.2f}.  This is an "
            f"association within THIS cohort (clinical_support_p is not independent subtype "
            f"validation).{rough}")
    single_layer_note = (
        " Only one layer was supplied, so nothing was fused: the network is that layer's "
        "locally scaled kernel; SNF is meant for two or more layers." if len(mats) == 1 else "")
    report_text.append(
        f"Engine: {ENGINE_SNF} -- {NOTE_SNF}. Similarity = exp(-d^2 / (2 eps_i eps_j)) with eps the mean "
        "distance to the nearest neighbours; the kNN graph keeps self (diagonal 0.5) and is "
        f"row-stochastic, the fused kernels are symmetrised (SNFtool plumbing).{single_layer_note}")

    consensus_fig = _consensus_heatmap(cons, labels, samples, k_sel)
    vals, vecs = np.linalg.eigh(F)
    order = np.argsort(vals)[::-1]
    E = vecs[:, order]
    eig_fig = _cluster_scatter(
        E[:, 1:3] if E.shape[1] > 2 else E[:, :1], labels, samples,
        "eigenvector 2", "eigenvector 3",
        f"Patients on the leading eigenvectors of the fused network (k={k_sel})")
    stab_fig = _stability_bar(sel_rows, k_sel)

    out = {
        "method": "snf",
        "module": "snf",
        "engine": ENGINE_SNF,
        "provenance": engine_record(ENGINE_SNF, FIDELITY_REIMPLEMENTATION, REFERENCE_SNF, NOTE_SNF),
        "parameters": {
            "k": k, "k_range": [int(x) for x in ks], "n_neighbors": int(n_neighbors),
            "n_fusion": int(n_fusion), "n_bootstrap": int(n_bootstrap), "scale": bool(scale),
            "group_column": group_column, "top_n_features": int(top_n_features),
            "random_state": int(random_state), "link_by": list(al.get("link_by") or []),
        },
        "n_samples": n,
        "n_layers": len(mats),
        "statistics": stats,
        "assignments": assign,
        "crosstab": clinical["crosstab"],
        "stability_table": sel_df[["k", "jaccard_mean", "jaccard_min", "ari_mean", "n_clusters"]],
        "k_selection_table": sel_df,
        "cluster_markers": feat_df,
        "report_table": {
            "title": f"Top features driving the {n_found} SNF clusters (ANOVA F across clusters)",
            "rows": top_table(feat_df, n=10),
        },
        "significant_features": top_table(feat_df, n=10),
        "n_significant": int(min(10, feat_df.shape[0])),
        "report_text": report_text,
        "plot_data": consensus_fig,
        "plots": {"eigenvector_scatter": eig_fig, "stability_by_k": stab_fig},
        "alignment": {key: val for key, val in al.items()
                      if key.startswith("n_") or key in ("link_by", "samples_layer2")},
    }
    return sanitize_json(out)


# ──────────────────────────────────────────────────────────────────────────────
# Module B: iCluster
# ──────────────────────────────────────────────────────────────────────────────

def run_icluster(
    df: pd.DataFrame,
    df2: Optional[pd.DataFrame] = None,
    metadata_df: Optional[pd.DataFrame] = None,
    k: Optional[int] = None,
    k_range: Sequence[int] = (2, 3, 4, 5, 6),
    latent_dim: Optional[int] = None,
    max_latent_dim: int = 10,
    lambda_: float = 0.3,
    n_iter: int = 100,
    n_bootstrap: int = 30,
    group_column: Optional[str] = None,
    top_n_features: int = 200,
    random_state: int = 42,
    link_by: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """iCluster: joint latent variable clustering of microbiome (+ metabolome).

    Args:
        df, df2, metadata_df: as in :func:`run_snf`.
        k: use this k instead of the argmax rule (the other k are still reported).
        k_range: candidate numbers of clusters.
        latent_dim: number of shared factors; chosen by BIC when None.
        max_latent_dim: largest q scanned by the BIC.
        lambda_: soft-threshold on the unit-Z-scale loadings (dimensionless:
            noise loading entries are ~ N(0,1) in that scale).
        n_iter: alternating fit iterations.
        n_bootstrap, group_column, top_n_features, random_state, link_by: as in
            :func:`run_snf`.

    Returns:
        dict with ``assignments``, ``factor_scores``, ``q-selection`` and stability
        tables, factor scatter as ``plot_data``, statistics, report text and
        extra plots (loading heatmap, stability per k).
    """
    # string-scalar coercion as in run_snf
    k = _as_int(k, "k")
    k_range = _as_k_range(k_range)
    latent_dim = _as_int(latent_dim, "latent_dim")
    max_latent_dim = _as_int(max_latent_dim, "max_latent_dim")
    lambda_ = _as_float(lambda_, "lambda_")
    n_iter = _as_int(n_iter, "n_iter")
    n_bootstrap = _as_int(n_bootstrap, "n_bootstrap")
    top_n_features = _as_int(top_n_features, "top_n_features")
    random_state = _as_int(random_state, "random_state")
    if isinstance(link_by, str):
        link_by = [p.strip() for p in link_by.split(",") if p.strip()]
    if link_by is not None and metadata_df is None:
        raise ValueError("link_by names metadata columns, so metadata_df is required")
    if metadata_df is not None:
        check_orientation(df, metadata_df, "microbiome")
        if df2 is not None:
            check_orientation(df2, metadata_df, "metabolome")
    al = align_layers(df, df2, metadata_df, link_by=link_by)
    samples: List[str] = al["samples"]
    n = int(al["n_samples"])
    meta = al["meta"]
    if meta is not None:
        meta = meta.reindex(samples)
    blocks, block_names = _prepare_blocks(al, top_n_features, True)
    mats = [b.to_numpy(dtype=float) for b in blocks]
    P_tot = int(sum(m.shape[1] for m in mats))

    q_max = int(min(max_latent_dim, n - 1, P_tot - 1))
    if q_max < 1:
        raise ValueError(f"latent_dim scan needs at least 2 samples and features (n={n}, P={P_tot})")
    q_rows: List[Dict[str, Any]] = []
    fits: Dict[int, Tuple[np.ndarray, List[np.ndarray]]] = {}
    for q in range(1, q_max + 1):
        Z, Ls, ssr = _icluster_fit(mats, q, float(lambda_), int(n_iter))
        q_rows.append({"q": q, "ssr": ssr, "bic": ssr + q * P_tot * math.log(n)})
        fits[q] = (Z, Ls)
    if latent_dim is not None:
        q_sel = int(min(max(int(latent_dim), 1), q_max))
        q_rule = f"user-specified latent_dim={latent_dim}"
    else:
        q_sel = int(min(q_rows, key=lambda r: r["bic"])["q"])
        q_rule = ("argmin BIC = SSR + q * (p_microbiome + p_metabolome) * ln(n) "
                  "(Gaussian RSS analogue; not the published iCluster+ likelihood BIC)")
    Z, Ls = fits[q_sel]
    Zc = _standardise_columns(Z)           # k-means sees comparable factor scales

    ks, k_given = _resolve_k(k, _valid_ks(k_range, n), n)

    calls = itertools.count(1)

    def cluster_fn(idx: np.ndarray, kk: int) -> np.ndarray:
        from sklearn.cluster import KMeans
        seed = int(random_state) + next(calls)
        return np.asarray(KMeans(n_clusters=int(kk), n_init=10,
                                 random_state=seed).fit_predict(Zc[np.asarray(idx)]))

    sil_fn = lambda labels: _silhouette(None, Zc, labels)  # noqa: E731
    sel_rows = _k_selection(cluster_fn, n, sil_fn, ks, n_bootstrap, random_state)

    if k_given is not None:
        k_sel, k_rule = k_given, f"user-specified k={k_given}"
    else:
        best = max(range(len(sel_rows)), key=lambda i: sel_rows[i]["selection_score"])
        k_sel, k_rule = int(sel_rows[best]["k"]), K_RULE
    rec_sel = next(r for r in sel_rows if r["k"] == k_sel)
    labels = np.asarray(cluster_fn(np.arange(n), k_sel))
    n_found = int(len(np.unique(labels)))
    cons = consensus_matrix(cluster_fn, n, k_sel, n_bootstrap=int(n_bootstrap), seed=random_state)

    clinical = _clinical_block(labels, meta, group_column)

    feat_df = _marker_table(blocks, block_names, mats, labels, Ls=Ls)
    assign = pd.DataFrame({"sample": samples, "cluster": (labels + 1).astype(int)})
    if clinical["crosstab"] is not None:
        gcol = [None if pd.isna(v) else str(v) for v in meta[group_column].to_numpy()]  # type: ignore[index]
        assign["group"] = gcol

    sel_df = pd.DataFrame(sel_rows)
    sel_df["selected"] = [bool(r["k"] == k_sel) for r in sel_rows]
    q_df = pd.DataFrame(q_rows)
    q_df["selected"] = [bool(r["q"] == q_sel) for r in q_rows]
    stats: Dict[str, Any] = {
        "k_selected": int(k_sel),
        "k_rule": k_rule,
        "latent_dim_selected": int(q_sel),
        "latent_dim_rule": q_rule,
        "lambda_": float(lambda_),
        "n_iter": int(n_iter),
        "silhouette": float(rec_sel["silhouette"]) if np.isfinite(rec_sel["silhouette"]) else None,
        "stability_jaccard_mean": float(rec_sel["jaccard_mean"]),
        "stability_jaccard_min": float(rec_sel["jaccard_min"]),
        "n_clusters_found": n_found,
        "clinical_support_p": clinical["p"],
        "chi_square": clinical["chi2"],
        "cramers_v": clinical["cramers_v"] if clinical["cramers_v"] is not None and np.isfinite(clinical["cramers_v"]) else None,
        "n_bootstrap": int(n_bootstrap),
        "n_resamples_skipped": int(sum(int(r.get("n_resamples_skipped", 0)) for r in sel_rows)),
        "n_layers": len(mats),
        "n_features_microbiome": int(blocks[0].shape[1]),
        "n_features_metabolome": int(blocks[1].shape[1]) if len(blocks) > 1 else 0,
    }

    layers_desc = " + ".join(block_names)
    report_text = [
        f"iCluster (Shen, Olshen & Ladanyi 2009) fitted a joint latent variable model X_b ~ Z W_b^T to "
        f"{len(mats)} block(s) ({layers_desc}; {n} samples) with q={q_sel} shared factor(s) ({q_rule}), "
        f"loadings sparsified by soft-thresholding at lambda_={lambda_} ({int(n_iter)} alternating "
        f"regularised-SVD iterations); k-means on the factor scores at k={k_sel} ({k_rule}) found "
        f"{n_found} cluster(s).",
        "The model is linear and assumes the omics blocks share their dominant variation through common "
        "factors: structure that lives in only one block, or non-linear structure, will not show up in Z.",
        f"latent_dim was chosen by BIC = SSR + q * ({blocks[0].shape[1]}"
        + (f" + {blocks[1].shape[1]}" if len(blocks) > 1 else "")
        + f") * ln({n}), SSR being the sum of squared residuals of the fitted model -- a "
        f"Gaussian RSS analogue, not the published iCluster+ likelihood BIC. "
        + _stability_reading_text(float(rec_sel["jaccard_mean"]), float(rec_sel["jaccard_min"])),
        "The clusters are descriptive of THIS cohort: treat them as hypotheses until the subgroups are "
        "reproduced in an independent cohort and supported by independent clinical variables.",
    ]
    skipped_note = _skipped_resamples_note(sel_rows)
    if skipped_note:
        report_text.insert(4, skipped_note)
    if clinical["p"] is not None:
        rough = (" Expected counts are below 5 in some cells, so the chi-square approximation is rough."
                 if clinical["rough"] else "")
        report_text.append(
            f"Cluster x {group_column} association: chi-square = {clinical['chi2']:.2f}, "
            f"p = {clinical['p']:.3g}, Cramer's V = {clinical['cramers_v']:.2f}.{rough}")
    report_text.append(
        f"Engine: {ENGINE_ICLUSTER} -- {NOTE_ICLUSTER}.")

    factor_fig = _cluster_scatter(
        Z, labels, samples, "factor 1", "factor 2",
        f"iCluster factor scores (q={q_sel}), k-means at k={k_sel}")
    load_fig = _loadings_heatmap(Ls, block_names, blocks)
    stab_fig = _stability_bar(sel_rows, k_sel)
    plots = {"stability_by_k": stab_fig}
    if load_fig is not None:
        plots["loadings_heatmap"] = load_fig

    out = {
        "method": "icluster",
        "module": "icluster",
        "engine": ENGINE_ICLUSTER,
        "provenance": engine_record(ENGINE_ICLUSTER, FIDELITY_REIMPLEMENTATION, REFERENCE_ICLUSTER, NOTE_ICLUSTER),
        "parameters": {
            "k": k, "k_range": [int(x) for x in ks], "latent_dim": latent_dim,
            "max_latent_dim": int(max_latent_dim), "lambda_": float(lambda_),
            "n_iter": int(n_iter), "n_bootstrap": int(n_bootstrap),
            "group_column": group_column, "top_n_features": int(top_n_features),
            "random_state": int(random_state), "link_by": list(al.get("link_by") or []),
        },
        "n_samples": n,
        "n_layers": len(mats),
        "statistics": stats,
        "assignments": assign,
        "crosstab": clinical["crosstab"],
        "factor_scores": pd.DataFrame(
            {"sample": samples, **{f"factor_{j + 1}": Z[:, j] for j in range(Z.shape[1])}}),
        "q_selection_table": q_df,
        "stability_table": sel_df[["k", "jaccard_mean", "jaccard_min", "ari_mean", "n_clusters"]],
        "k_selection_table": sel_df,
        "cluster_markers": feat_df,
        "report_table": {
            "title": f"Top features driving the {n_found} iCluster clusters (|loading| x ANOVA F)",
            "rows": top_table(feat_df, n=10),
        },
        "significant_features": top_table(feat_df, n=10),
        "n_significant": int(min(10, feat_df.shape[0])),
        "report_text": report_text,
        "plot_data": factor_fig,
        "plots": plots,
        "alignment": {key: val for key, val in al.items()
                      if key.startswith("n_") or key in ("link_by", "samples_layer2")},
    }
    return sanitize_json(out)
