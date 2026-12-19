"""
Meta2bAnalyst - Partial Mantel / MRM: global cross-omics association (eight-step protocol, step 4)
==================================================================================================
"Is there a global association between the microbiome and the metabolome, and
does it survive adjustment for covariates?"  (Step 4 of Meta2bAnalyst's
eight-step multi-omics protocol, which follows a Chinese reading guide to
Muller, Bamberger & Borenstein, Nat. Microbiol. 2026 -- the review itself
organises its methods by research question and defines no step-wise protocol.)
Distances follow the platform conventions (see cross_omics): microbiome
TSS-closed abundances -> Bray-Curtis; metabolome log-transformed intensities ->
Euclidean on z-scored features.  Covariates become a Gower dissimilarity matrix
over the selected metadata columns.

Two methods (both re-implemented in NumPy/SciPy; scikit-bio has neither):

* **partial Mantel** (Legendre 2000, "Comparison of permutation methods for the
  partial correlation and partial Mantel tests"): take the lower-triangle
  vectors of X (microbiome distances), Y (metabolome distances) and Z (covariate
  distances); for Spearman, rank all three vectors first; residualise X and Y on
  [1, Z] by least squares; the partial r is the correlation of the residuals.
  Significance permutes the rows AND columns of X jointly (sample labels) and
  recomputes X*'s residuals on Z every permutation;
  p = (1 + #{|r_perm| >= |r_obs|}) / (n_perm + 1).  The plain Mantel r and p are
  reported alongside, computed on the SAME permutation stream so the two
  p-values are directly comparable.  With no covariates the partial test is
  identical to the plain Mantel (the result says so).

* **MRM** -- multiple regression on distance matrices (Legendre, Lapointe &
  Casgrain 1994): regress the standardised metabolome distance vector on the
  standardised microbiome and per-covariate distance vectors (plus intercept);
  coefficients are reported standardised.  Every coefficient gets a permutation
  p from permuting that explanatory matrix (rows and columns together) while the
  response and the other matrices stay fixed; the overall R² p permutes the
  response matrix (the standard MRM overall test) -- pooling R² nulls across
  permutations of *different* matrices would leave the true predictor in the
  model and inflate the null.

The verdict compares plain and partial at p < 0.05: "association survives
adjustment", "the association is explained by <covariates>", or "no global
association".

References
----------
- Legendre 2000, "Comparison of permutation methods for the partial correlation
  and partial Mantel tests". J. Stat. Comput. Simul. 67:37-73;
  doi:10.1080/00949650008812035
- Legendre P, Lapointe F J, Casgrain P 1994. Modeling brain evolution from
  behavior: a permutational regression approach. Evolution 48:1487-1499 (MRM);
  doi:10.1111/j.1558-5646.1994.tb02191.x
- Mantel 1967, Cancer Res. 27:209-220 (the plain Mantel test)
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from scipy.spatial.distance import pdist, squareform
from scipy.stats import rankdata

from app.services.multiomics_common import (
    FIDELITY_REIMPLEMENTATION,
    align_layers,
    check_orientation,
    close_rows,
    clr_transform,
    engine_record,
    gower_distance,
    prepare_metabolome,
    resolve_covariates,
    sanitize_json,
)

logger = logging.getLogger(__name__)

ENGINE = "partial-mantel-python"
REFERENCE = (
    "Legendre 2000, 'Comparison of permutation methods for the partial correlation and "
    "partial Mantel tests', J. Stat. Comput. Simul. 67:37-73, doi:10.1080/00949650008812035; "
    "Legendre, Lapointe & Casgrain 1994, MRM, Evolution 48:1487-1499, "
    "doi:10.1111/j.1558-5646.1994.tb02191.x; Mantel 1967, Cancer Res. 27:209-220"
)
PROVENANCE_NOTE = (
    "reimplementation of the partial Mantel test (Legendre 2000) and of MRM (Legendre, "
    "Lapointe & Casgrain 1994) in NumPy/SciPy; plain and partial p-values share one "
    "permutation stream so they are directly comparable"
)

COLOR_PLAIN, COLOR_PARTIAL = "#7A9CC6", "#A23B72"


# ──────────────────────────────────────────────────────────────────────────────
# Distance-matrix plumbing
# ──────────────────────────────────────────────────────────────────────────────

def _triangle(n: int) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Lower-triangle indices (row > col) and a lookup matrix pos[a, b] -> flat
    position of pair (a, b) in the triangle vector (-1 on the diagonal)."""
    r, c = np.tril_indices(n, -1)
    pos = np.full((n, n), -1, dtype=np.int64)
    pos[r, c] = np.arange(len(r))
    return r, c, pos


def _permuted_index(perm: np.ndarray, r: np.ndarray, c: np.ndarray, pos: np.ndarray) -> np.ndarray:
    """Flat positions into the ORIGINAL triangle vector holding the distances of
    the relabelled matrix: X*[i, j] = X[perm[i], perm[j]] permutes rows and
    columns jointly, so the permuted triangle is a gather of the original one."""
    a, b = perm[r], perm[c]
    hi, lo = np.maximum(a, b), np.minimum(a, b)
    return pos[hi, lo]


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    a = a - a.mean()
    b = b - b.mean()
    den = np.sqrt(float(a @ a) * float(b @ b))
    return float(a @ b) / den if den > 0 else float("nan")


def _rank(v: np.ndarray) -> np.ndarray:
    return rankdata(v, method="average")


def _residualiser(z: np.ndarray) -> Callable[[np.ndarray], np.ndarray]:
    """Residuals of a vector after least-squares regression on [1, z] (closed
    form; the design is fixed across permutations)."""
    m = z.shape[0]
    D = np.column_stack([np.ones(m), z])
    AtA = D.T @ D
    if np.linalg.matrix_rank(AtA) < 2:
        raise ValueError(
            "the covariate distance vector is constant; it cannot be adjusted for")
    Ainv = np.linalg.inv(AtA)
    Dt = D.T

    def resid(v: np.ndarray) -> np.ndarray:
        return v - D @ (Ainv @ (Dt @ v))

    return resid


def _microbiome_distance(X: pd.DataFrame, metric: str) -> np.ndarray:
    """Microbiome n x n distance matrix (TSS-closed Bray-Curtis by default)."""
    if metric not in ("braycurtis", "euclidean", "jaccard"):
        raise ValueError(
            f"distance_1 must be 'braycurtis', 'euclidean' or 'jaccard', got {metric!r}")
    vals = X.to_numpy(dtype=float)
    if not np.isfinite(vals).all():
        raise ValueError("the microbiome table holds non-finite values")
    if (vals < 0).any() and metric != "euclidean":
        raise ValueError(
            f"{metric} distance needs non-negative microbiome abundances; this table "
            "has negative values (already log-ratio transformed?)")
    tot = X.sum(axis=1)
    if (tot <= 0).any():
        n_empty = int((tot <= 0).sum())
        raise ValueError(
            f"{n_empty} sample(s) have zero total microbiome abundance; the "
            f"{metric} distance is undefined for them")
    if metric == "braycurtis":
        M = close_rows(X).fillna(0.0)
        dm = squareform(pdist(M.to_numpy(dtype=float), metric="braycurtis"))
    elif metric == "jaccard":
        M = (vals > 0).astype(float)
        dm = squareform(pdist(M, metric="jaccard"))
    else:  # euclidean on z-scored CLR values (compositional convention here)
        M = clr_transform(X)
        sd = M.std(axis=0, ddof=0)
        M = ((M - M.mean(axis=0)) / sd.where(sd > 0)).fillna(0.0)
        dm = squareform(pdist(M.to_numpy(dtype=float), metric="euclidean"))
    if not np.isfinite(dm).all():
        raise ValueError(f"the microbiome {metric} distance matrix is not finite")
    return dm


def _metabolome_distance(Y: pd.DataFrame, metric: str) -> np.ndarray:
    """Metabolome n x n distance matrix (log, z-score, Euclidean by default)."""
    if metric not in ("euclidean", "braycurtis"):
        raise ValueError(f"distance_2 must be 'euclidean' or 'braycurtis', got {metric!r}")
    n_nan = int(Y.isna().to_numpy().sum())
    if n_nan:
        # missing values would silently become 0 ("average") in the z-score /
        # closing paths below - refuse instead of computing on hidden imputations
        raise ValueError(
            f"the metabolome table holds {n_nan} missing value(s) (NaN); impute them first "
            "(e.g. feature mean, as the omics_qc and layer-association modules do) or remove "
            "the affected samples before the Mantel/MRM distance computation")
    Yt = prepare_metabolome(Y, transform="log")   # raises on negative intensities
    var = Yt.var(axis=0, ddof=0)
    if (var <= 0).any():
        Yt = Yt.loc[:, var > 0]                   # constant metabolites add no distance
    if Yt.shape[1] == 0:
        raise ValueError("every metabolite is constant across the shared samples")
    if metric == "euclidean":
        sd = Yt.std(axis=0, ddof=0)
        M = ((Yt - Yt.mean(axis=0)) / sd.where(sd > 0)).fillna(0.0)
        dm = squareform(pdist(M.to_numpy(dtype=float), metric="euclidean"))
    else:
        tot = Yt.sum(axis=1)
        if (tot <= 0).any():
            raise ValueError(
                f"{int((tot <= 0).sum())} sample(s) have zero total metabolome intensity; "
                "Bray-Curtis is undefined for them")
        M = close_rows(Yt).fillna(0.0)
        dm = squareform(pdist(M.to_numpy(dtype=float), metric="braycurtis"))
    if not np.isfinite(dm).all():
        raise ValueError(f"the metabolome {metric} distance matrix is not finite")
    return dm


# ──────────────────────────────────────────────────────────────────────────────
# Partial Mantel (and plain Mantel on the same permutation stream)
# ──────────────────────────────────────────────────────────────────────────────

def _mantel_permutation_test(
    Dx: np.ndarray,
    Dy: np.ndarray,
    Z: Optional[np.ndarray],
    method: str,
    n_permutations: int,
    seed: int,
) -> Dict[str, Any]:
    """Plain and partial Mantel r and p from one shared permutation stream.

    Permutations relabel the microbiome matrix (rows and columns jointly); the
    plain r correlates the permuted triangle with the (fixed) metabolome vector,
    the partial r correlates the residuals of the permuted triangle on Z with
    the residuals of Y on Z (Legendre 2000).
    """
    n = Dx.shape[0]
    r, c, pos = _triangle(n)
    x_raw = Dx[r, c].astype(float)
    y_raw = Dy[r, c].astype(float)
    spearman = method == "spearman"
    x = _rank(x_raw) if spearman else x_raw
    y = _rank(y_raw) if spearman else y_raw
    plain_r = _corr(x, y)

    resid: Optional[Callable[[np.ndarray], np.ndarray]] = None
    ry: Optional[np.ndarray] = None
    partial_r = None
    if Z is not None:
        z_raw = Z[r, c].astype(float)
        z = _rank(z_raw) if spearman else z_raw
        resid = _residualiser(z)
        ry = resid(y)
        partial_r = _corr(resid(x), ry)

    rng = np.random.default_rng(seed)
    hits_plain = hits_partial = 0
    for _ in range(int(n_permutations)):
        perm = rng.permutation(n)
        xs = x_raw[_permuted_index(perm, r, c, pos)]
        if spearman:
            xs = _rank(xs)
        if abs(_corr(xs, y)) >= abs(plain_r) - 1e-12:
            hits_plain += 1
        if resid is not None:
            if abs(_corr(resid(xs), ry)) >= abs(partial_r) - 1e-12:
                hits_partial += 1
    plain_p = (1 + hits_plain) / (n_permutations + 1)
    if resid is None:
        return {"plain_r": plain_r, "plain_p": plain_p,
                "partial_r": plain_r, "partial_p": plain_p, "n_pairs": int(len(x))}
    partial_p = (1 + hits_partial) / (n_permutations + 1)
    return {"plain_r": plain_r, "plain_p": plain_p,
            "partial_r": partial_r, "partial_p": partial_p, "n_pairs": int(len(x))}


# ──────────────────────────────────────────────────────────────────────────────
# MRM: multiple regression on distance matrices
# ──────────────────────────────────────────────────────────────────────────────

def _mrm(
    Dx: np.ndarray,
    Dy: np.ndarray,
    z_mats: Sequence[np.ndarray],
    z_names: Sequence[str],
    n_permutations: int,
    seed: int,
) -> Dict[str, Any]:
    """Regress the standardised metabolome distance vector on the standardised
    microbiome + covariate distance vectors; every coefficient gets a permutation
    p from permuting that explanatory matrix in turn (others fixed), and the
    overall R² p from permuting the response matrix (standard MRM overall test)."""
    n = Dx.shape[0]
    r, c, pos = _triangle(n)
    y_raw = Dy[r, c].astype(float)
    cols_raw = [Dx[r, c].astype(float)] + [np.asarray(Z[r, c], float) for Z in z_mats]
    names = ["microbiome"] + [f"covariate:{nm}" for nm in z_names]

    y_sd = float(y_raw.std(ddof=0))
    if y_sd <= 0:
        raise ValueError("the metabolome distance vector is constant; MRM cannot fit it")
    y_mean = float(y_raw.mean())
    ys = (y_raw - y_mean) / y_sd
    mus = [float(v.mean()) for v in cols_raw]
    sds = [float(v.std(ddof=0)) for v in cols_raw]
    for nm, sd_ in zip(names, sds):
        if sd_ <= 0:
            raise ValueError(
                f"the distance vector of '{nm}' is constant across the shared samples; "
                "MRM cannot fit it")
    cols = [(v - mu) / sd for v, mu, sd in zip(cols_raw, mus, sds)]
    m = len(ys)
    M = np.column_stack([np.ones(m)] + cols)
    beta = np.linalg.lstsq(M, ys, rcond=None)[0]
    sst = float(((ys - ys.mean()) ** 2).sum())          # = m for a standardised vector
    r2 = float(1.0 - float(((ys - M @ beta) ** 2).sum()) / sst) if sst > 0 else float("nan")

    rng = np.random.default_rng(seed)
    n_predictors = len(cols)
    coef_null: List[List[float]] = [[] for _ in range(n_predictors)]
    for j in range(n_predictors):
        raw, mu, sd = cols_raw[j], mus[j], sds[j]
        for _ in range(int(n_permutations)):
            perm = rng.permutation(n)
            vj = (raw[_permuted_index(perm, r, c, pos)] - mu) / sd
            Mp = M.copy()
            Mp[:, j + 1] = vj
            bp = np.linalg.lstsq(Mp, ys, rcond=None)[0]
            coef_null[j].append(float(bp[j + 1]))

    # overall R² p: permute the RESPONSE matrix (rows and columns jointly) and
    # refit the full model -- permuting an explanatory matrix instead would leave
    # the remaining predictors' association with Y intact and inflate the null
    r2_null: List[float] = []
    for _ in range(int(n_permutations)):
        perm = rng.permutation(n)
        ys_p = y_raw[_permuted_index(perm, r, c, pos)]
        ys_p = (ys_p - y_mean) / y_sd
        bp = np.linalg.lstsq(M, ys_p, rcond=None)[0]
        r2_null.append(1.0 - float(((ys_p - M @ bp) ** 2).sum()) / sst)

    coef_p = [
        (1 + sum(1 for b in coef_null[j] if abs(b) >= abs(float(beta[j + 1])) - 1e-12)) / (n_permutations + 1)
        for j in range(n_predictors)
    ]
    r2_p = (1 + sum(1 for v in r2_null if v >= r2 - 1e-12)) / (n_permutations + 1)
    table = pd.DataFrame({
        "term": names,
        "coefficient_standardised": [float(beta[j + 1]) for j in range(n_predictors)],
        "p_value": [float(pv) for pv in coef_p],
    })
    return {"r2": r2, "r2_p": float(r2_p), "table": table}


# ──────────────────────────────────────────────────────────────────────────────
# Plot
# ──────────────────────────────────────────────────────────────────────────────

def _plot_mantel_bars(plain_r: float, plain_p: float, partial_r: float, partial_p: float,
                      cov_names: Sequence[str]) -> go.Figure:
    label2 = "partial Mantel" + (f" (adj. {', '.join(cov_names)})" if cov_names else "")
    fig = go.Figure(go.Bar(
        x=["plain Mantel", label2], y=[plain_r, partial_r],
        marker_color=[COLOR_PLAIN, COLOR_PARTIAL],
        text=[f"r={plain_r:.3f}<br>p={plain_p:.3f}", f"r={partial_r:.3f}<br>p={partial_p:.3f}"],
        textposition="outside", cliponaxis=False,
        hovertemplate="<b>%{x}</b><br>r = %{y:.3f}<extra></extra>",
    ))
    lo = min(0.0, plain_r, partial_r)
    hi = max(0.05, plain_r, partial_r)
    fig.update_layout(
        template="plotly_white", height=480, width=640,
        title="Global cross-omics association: plain vs covariate-adjusted Mantel",
        yaxis_title="Mantel r (distance correlation)",
        yaxis_range=[lo * 1.4 - 0.02, hi * 1.5 + 0.05],
    )
    return fig


def _plot_mrm(table: pd.DataFrame) -> go.Figure:
    fig = go.Figure(go.Bar(
        x=[str(t) for t in table["term"]],
        y=[float(v) for v in table["coefficient_standardised"]],
        marker_color=[COLOR_PLAIN if str(t) == "microbiome" else "#B0B7C3" for t in table["term"]],
        text=[f"β={float(v):.3f}<br>p={float(p):.3f}"
              for v, p in zip(table["coefficient_standardised"], table["p_value"])],
        textposition="outside", cliponaxis=False,
        hovertemplate="<b>%{x}</b><br>standardised coefficient = %{y:.3f}<extra></extra>",
    ))
    vals = [float(v) for v in table["coefficient_standardised"]]
    fig.update_layout(
        template="plotly_white", height=480, width=640,
        title="MRM: standardised coefficients (distance-matrix regression)",
        yaxis_title="standardised coefficient",
        yaxis_range=[min(0.0, *vals) * 1.45 - 0.02, max(0.05, *vals) * 1.45 + 0.05],
    )
    return fig


# ──────────────────────────────────────────────────────────────────────────────
# Main entry point
# ──────────────────────────────────────────────────────────────────────────────

def run_partial_mantel(
    df: pd.DataFrame,
    df2: Optional[pd.DataFrame] = None,
    metadata_df: Optional[pd.DataFrame] = None,
    covariates: Optional[Sequence[str]] = None,
    method: str = "partial_mantel",
    distance_1: str = "braycurtis",
    distance_2: str = "euclidean",
    mantel_method: str = "spearman",
    n_permutations: int = 999,
    random_state: int = 42,
    link_by: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Global microbiome-metabolome association, controlling for covariates
    (eight-step protocol, step 4): partial Mantel test or MRM.

    Args:
        df, df2: microbiome / metabolome tables, FEATURES x SAMPLES exactly as
            sessions store them (index = feature names, columns = sample IDs).
        metadata_df: samples x variables with sample IDs as index; required when
            ``covariates`` are requested.
        covariates: metadata columns to adjust for; they become a Gower distance
            matrix (partial Mantel) / one Gower matrix per column (MRM).  With
            none, the partial test is identical to the plain Mantel and the
            result says so.
        method: 'partial_mantel' (default) or 'mrm'.
        distance_1: microbiome metric -- 'braycurtis' (on TSS-closed abundances,
            default), 'jaccard' (presence/absence) or 'euclidean' (on z-scored
            CLR values).
        distance_2: metabolome metric -- 'euclidean' (on z-scored log
            intensities, default) or 'braycurtis' (on closed log intensities).
        mantel_method: 'spearman' (default: rank the distance vectors first) or
            'pearson'.
        n_permutations: label permutations for every p-value.
        random_state: seed for the permutation RNG (deterministic).
        link_by: metadata columns forming the design key when the layers name
            the same sample differently (see multiomics_common.align_layers).

    Returns:
        JSON-safe dict with plain and partial Mantel r/p, the verdict, MRM
        coefficients when requested, statistics, plot and report text.
    """
    if df2 is None:
        raise ValueError(
            "partial Mantel / MRM needs a second omics table (df2, the metabolome) "
            "for the same samples; none was given")
    if method not in ("partial_mantel", "mrm"):
        raise ValueError(f"method must be 'partial_mantel' or 'mrm', got {method!r}")
    if mantel_method not in ("spearman", "pearson"):
        raise ValueError(f"mantel_method must be 'spearman' or 'pearson', got {mantel_method!r}")
    try:
        n_permutations = int(n_permutations)
    except (TypeError, ValueError):
        raise ValueError(f"n_permutations must be an integer, got {n_permutations!r}")
    if n_permutations < 1:
        raise ValueError("n_permutations must be >= 1")
    if isinstance(covariates, str):                       # "age,batch" -> column list
        covariates = [p.strip() for p in covariates.split(",") if p.strip()]
    if isinstance(link_by, str):
        link_by = [p.strip() for p in link_by.split(",") if p.strip()]

    # a transposed table (samples x features) would be silently re-labelled with
    # feature names and paired against the wrong samples
    check_orientation(df, metadata_df, "microbiome")
    check_orientation(df2, metadata_df, "metabolome")

    al = align_layers(df, df2, metadata_df, link_by=link_by, with_metadata=bool(covariates))
    X, Y, meta = al["X"], al["Y"], al["meta"]
    cov_cols = resolve_covariates(covariates, meta)
    if covariates and not cov_cols:
        raise ValueError(
            f"none of the requested covariates {list(covariates)} was found in the metadata "
            f"({list(meta.columns) if meta is not None else 'no metadata available'}); "
            "pass metadata_df with those columns")

    # one Gower matrix per covariate (MRM regressors); the combined one (partial
    # Mantel Z) is their average, which is what gower over all columns computes
    z_mats: List[np.ndarray] = []
    for col in cov_cols:
        g = gower_distance(meta[[col]])
        if not (g > 0).any():
            raise ValueError(
                f"covariate {col!r} is constant across the shared samples; it cannot "
                "be adjusted for")
        z_mats.append(g)
    Z = gower_distance(meta[cov_cols]) if cov_cols else None

    Dx = _microbiome_distance(X, distance_1)
    Dy = _metabolome_distance(Y, distance_2)

    man = _mantel_permutation_test(Dx, Dy, Z, mantel_method, n_permutations, random_state)
    n = int(X.shape[0])
    n_pairs = int(n * (n - 1) // 2)
    cov_names = [str(c) for c in cov_cols]
    plain_r, plain_p = float(man["plain_r"]), float(man["plain_p"])
    partial_r, partial_p = float(man["partial_r"]), float(man["partial_p"])

    # ── verdict (p < 0.05 on partial vs plain) ────────────────────────────────
    names_str = ", ".join(cov_names)
    if not cov_names:
        verdict = (
            "no covariates were supplied, so this is a plain Mantel test; a global "
            "cross-omics association is present" if plain_p < 0.05 else
            "no covariates were supplied, so this is a plain Mantel test; no global "
            "cross-omics association")
    elif plain_p < 0.05 and partial_p < 0.05:
        verdict = f"association survives adjustment for {names_str}"
    elif plain_p < 0.05 and partial_p >= 0.05:
        verdict = f"the association is explained by {names_str}"
    elif partial_p < 0.05:
        # nothing "survived" here: the unadjusted association was not significant,
        # the adjusted one is (suppression) - say exactly that
        verdict = (f"the adjusted association is significant but the unadjusted one is not: "
                   f"the association emerges only after adjustment for {names_str} "
                   "(possible suppression - interpret with care)")
    else:
        verdict = "no global association"

    # ── MRM ───────────────────────────────────────────────────────────────────
    mrm: Optional[Dict[str, Any]] = None
    if method == "mrm":
        mrm = _mrm(Dx, Dy, z_mats, cov_names, n_permutations, random_state)

    # ── tables ────────────────────────────────────────────────────────────────
    label2 = ("partial Mantel (adjusted for " + names_str + ")" if cov_names
              else "partial Mantel (no covariates; identical to plain)")
    rows = [
        {"comparison": "plain Mantel", "mantel_r": plain_r, "p_value": plain_p},
        {"comparison": label2, "mantel_r": partial_r, "p_value": partial_p},
    ]
    if mrm is not None:
        mrm_table = mrm["table"]
        rows = [
            {"comparison": str(t), "coefficient_standardised": float(v), "p_value": float(p)}
            for t, v, p in zip(mrm_table["term"], mrm_table["coefficient_standardised"], mrm_table["p_value"])
        ]
    report_table = {
        "title": ("MRM: metabolome distances regressed on microbiome + covariate distances"
                  if mrm is not None else
                  "Global cross-omics association: plain vs partial Mantel"),
        "rows": rows,
    }
    significant = [row for row in rows if float(row.get("p_value", 1.0)) < 0.05][:10]

    stats: Dict[str, Any] = {
        "method": method,
        "n_samples": n,
        "n_pairs": int(man["n_pairs"]),
        "n_permutations": n_permutations,
        "correlation_method": mantel_method,
        "plain_mantel_r": plain_r,
        "plain_mantel_p": plain_p,
        "partial_r": partial_r,
        "partial_p": partial_p,
        "n_covariates": len(cov_names),
        "covariates": names_str,
        "verdict": verdict,
    }
    if mrm is not None:
        stats["mrm_r2"] = float(mrm["r2"])
        stats["mrm_r2_p"] = float(mrm["r2_p"])

    # ── report text ───────────────────────────────────────────────────────────
    dist_desc = (
        f"microbiome {distance_1} distances on TSS-closed abundances vs metabolome "
        f"{distance_2} distances on log-transformed, z-scored intensities")
    lines = [
        f"Global cross-omics association on {n} paired samples ({man['n_pairs']} sample "
        f"pairs; {dist_desc}): plain Mantel r = {plain_r:.3f} ({mantel_method}; p = "
        f"{plain_p:.3f} from {n_permutations} label permutations of the microbiome matrix).",
    ]
    if cov_names:
        lines.append(
            f"Partial Mantel adjusts both distance vectors for {names_str}: each vector is "
            f"regressed on the covariate Gower distances and the residuals are correlated "
            f"(Legendre 2000): r = {partial_r:.3f}, p = {partial_p:.3f}. Verdict: {verdict}."
        )
    else:
        lines.append(
            "No covariates were supplied: the partial test is identical to the plain Mantel "
            "(n_covariates = 0), and the p-values come from the same permutations."
        )
    if mrm is not None:
        lines.append(
            f"MRM regresses the metabolome distance vector on the microbiome and covariate "
            f"distance vectors (standardised coefficients, all vectors z-scored): overall "
            f"R² = {float(mrm['r2']):.3f} (p = {float(mrm['r2_p']):.3f}, response matrix "
            "permuted); each explanatory matrix is permuted (rows and columns together) in "
            "turn, with the others fixed, for its coefficient p-value."
        )
    lines.append(
        "Caveats: the partial Mantel test is known to be conservative and can distort the "
        "correlation structure when the covariate distances are strongly related to both "
        "layers (Legendre 2000); the plain Mantel r is shown for comparison and the verdict "
        "compares the two at p < 0.05. A significant Mantel r means the two distance "
        "structures co-vary, not that particular taxa drive particular metabolites."
        + (" The MRM coefficient p-values permute each explanatory matrix in turn with the "
           "others fixed; with collinear predictors this null can differ from the "
           "response-permutation scheme (used for the R2 test), so read the coefficients "
           "alongside the overall R2." if mrm is not None else "")
    )
    lines.append(f"Engine: {ENGINE} -- {PROVENANCE_NOTE}")
    if al.get("link_by"):
        lines.append(
            f"Samples paired across layers by design key {al['link_by']} "
            f"({al.get('n_by_design', n)} pairs; {al.get('n_ambiguous', 0)} ambiguous, dropped)."
        )
    report_text = lines[:6]

    fig = _plot_mantel_bars(plain_r, plain_p, partial_r, partial_p, cov_names)
    plots: Dict[str, Any] = {"mantel_bars": fig.to_dict()}
    if mrm is not None:
        plots["mrm_coefficients"] = _plot_mrm(mrm["table"]).to_dict()

    return sanitize_json({
        "method": method,
        "module": "partial_mantel",
        "engine": ENGINE,
        "provenance": engine_record(ENGINE, FIDELITY_REIMPLEMENTATION, REFERENCE, PROVENANCE_NOTE),
        "parameters": {
            "method": method,
            "covariates": cov_names,
            "distance_1": distance_1,
            "distance_2": distance_2,
            "mantel_method": mantel_method,
            "n_permutations": n_permutations,
            "random_state": int(random_state),
            "link_by": list(al.get("link_by") or []),
        },
        "n_samples": n,
        "statistics": stats,
        "verdict": verdict,
        "plain_mantel": {"r": plain_r, "p": plain_p, "correlation_method": mantel_method,
                         "n_permutations": n_permutations},
        "partial_mantel": {"r": partial_r, "p": partial_p,
                           "covariates": cov_names,
                           "n_covariates": len(cov_names)},
        "mrm_table": mrm["table"] if mrm is not None else None,
        "report_table": report_table,
        "significant_features": significant,
        "n_significant": len(significant),
        "plot_data": fig.to_dict(),
        "plots": plots,
        "report_text": report_text,
        "alignment": {k: v for k, v in al.items() if k.startswith("n_") or k == "link_by"},
    })
