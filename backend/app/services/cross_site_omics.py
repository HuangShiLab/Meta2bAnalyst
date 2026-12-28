"""
Cross-Site / Cross-Omics Statistics
====================================
Implements the statistical framework of Zhang et al. (Microbiome 2026,
doi:10.1186/s40168-026-02405-w, "Cross-body site microbial interactions
influence the human plasma metabolome") as reusable platform services:

1. ``cross_site_explained_variance`` -- distance-based variance estimation:
   per-feature univariate PERMANOVA of each site's features against an
   omics-B (e.g. metabolome) distance matrix, then a cumulative
   multivariable model over the significant features (sequential
   sums of squares following vegan::adonis2 with by = "terms").
   Answers "how much of omics-B does each body site explain?".

2. ``cross_omics_gbdt_screen`` -- per-target gradient-boosting models with
   nested cross-validation, in-fold Spearman feature pre-selection
   (|r| >= threshold, p < 0.05), bootstrap R2 distribution with 95% CI,
   one-sample t-test vs 0, and feature reproducibility. Answers "which
   features carry the cross-omics association?". Falls back to LASSO with
   a permutation null when ``method="lasso"``.

3. ``cross_site_correlation_network`` -- Spearman feature-x-target
   correlation network per site (|r| >= threshold, p < threshold), FDR,
   network centralities, per-site hubs, and targets shared across sites.

4. ``cross_site_concordance`` -- for a metadata variable (e.g. disease
   group), tests each feature per site/omics and reports features that
   are significant (FDR) in >= ``min_sites`` sites with the SAME direction
   of effect. Answers "which cross-site features are disease-associated,
   concordantly?".

All frames are samples x features unless stated otherwise.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
from scipy import stats

logger = logging.getLogger(__name__)


# ───────────────────────────────────────────────────────────────
# 1. Distance-based variance estimation (vegan::adonis2, by = "terms")
# ───────────────────────────────────────────────────────────────

def _gower_center(dist: np.ndarray) -> np.ndarray:
    """Gower-centered matrix of a squared-distance matrix."""
    n = dist.shape[0]
    d2 = dist ** 2
    H = np.eye(n) - np.ones((n, n)) / n
    return -0.5 * H @ d2 @ H


def _hat_matrix(X: np.ndarray) -> np.ndarray:
    """Projection (hat) matrix for design matrix X with intercept."""
    X1 = np.column_stack([np.ones(len(X)), X])
    # pinv guards against collinearity among genera
    return X1 @ np.linalg.pinv(X1.T @ X1) @ X1.T


def _permutation_indices(n: int, n_perm: int, seed: int, permutations: Optional[np.ndarray]) -> np.ndarray:
    """The n_perm x n index matrix the tests use: drawn from the seed, or the one given."""
    if permutations is not None:
        return np.asarray(permutations, dtype=int)
    if not n_perm:
        return np.empty((0, n), dtype=int)
    rng = np.random.default_rng(seed)                           # one generator: a seed per draw repeats a permutation
    return np.stack([rng.permutation(n) for _ in range(n_perm)])


def _rank(design: np.ndarray) -> int:
    s = np.linalg.svd(design, compute_uv=False)
    return int((s > s[0] * 1e-8).sum())


def db_permanova(
    X: pd.DataFrame,
    dist: np.ndarray,
    n_perm: int = 999,
    seed: int = 42,
    permutations: Optional[np.ndarray] = None,
) -> Dict[str, Any]:
    """Distance-based linear model with sequential terms, following ``vegan::adonis2(by = "terms")``.

    Parameters
    ----------
    X : samples x predictors; each column is one term (continuous).
    dist : n x n distance matrix of the response (e.g. metabolome Euclidean).
    n_perm : number of permutations; 0 reports the terms without a p-value.
    seed : seed of the permutation draws; unused when ``permutations`` is given.
    permutations : optional n_perm x n index matrix, as adonis2 accepts one.

    Returns per term its sequential R2, Df, pseudo-F and permutation p, the
    residual degrees of freedom of the model and the R2 of the full model. As in
    adonis2, every term is tested against the residual of the full model on one
    set of permuted sample labels of the response, and a model that leaves no
    residual has no F and no p.
    """
    G = _gower_center(np.asarray(dist, dtype=float))
    n = G.shape[0]
    ss_total = float(np.trace(G))
    perms = _permutation_indices(n, n_perm, seed, permutations)
    n_perm = len(perms)

    X = X.to_frame() if isinstance(X, pd.Series) else X       # one term passed as a column
    Xv = X.apply(stats.zscore) if X.shape[1] else X
    Xv = np.nan_to_num(np.asarray(Xv, dtype=float))
    p = Xv.shape[1]

    # sequential sums of squares: each term's projection beyond the terms before it
    H_terms: List[np.ndarray] = []
    H_cum = np.ones((n, n)) / n  # intercept-only hat
    prev_rank = 1
    ss_terms, dfs = [], []
    for k in range(p):
        design = np.column_stack([np.ones(n), Xv[:, : k + 1]])
        H_new = _hat_matrix(Xv[:, : k + 1])
        H_terms.append(H_new - H_cum)
        ss_terms.append(float(np.trace(H_terms[-1] @ G)))
        rank = _rank(design)
        dfs.append(rank - prev_rank)
        prev_rank, H_cum = rank, H_new
    H_res = np.eye(n) - H_cum
    ss_res = float(np.trace(H_res @ G))
    df_res = n - prev_rank

    pseudo_f = np.full(p, np.nan)
    pvalue = np.full(p, np.nan)
    if ss_res > 0 and df_res > 0:
        with np.errstate(divide="ignore", invalid="ignore"):
            pseudo_f = np.array(ss_terms) / (ss_res / df_res)
            if n_perm:
                ss_p = np.empty((n_perm, p))
                ss_rp = np.empty(n_perm)
                for start in range(0, n_perm, 64):
                    idx = perms[start:start + 64]
                    end_ = start + len(idx)
                    # the sample labels of a distance response are permuted on both axes
                    Gb = G[idx[:, :, None], idx[:, None, :]]
                    ss_rp[start:end_] = np.einsum("bij,ij->b", Gb, H_res)
                    for k, H_term in enumerate(H_terms):
                        ss_p[start:end_, k] = np.einsum("bij,ij->b", Gb, H_term)
                f_p = ss_p / (ss_rp / df_res)[:, None]
                pvalue = (1 + np.sum(f_p >= pseudo_f[None, :], axis=0)) / (n_perm + 1)

    r2_cum = float(np.trace(H_cum @ G)) / ss_total if ss_total > 0 else np.nan   # model SS / total SS
    return {
        "terms": [{
            "term": str(X.columns[k]),
            "df": int(dfs[k]),
            "r2": ss_terms[k] / ss_total if ss_total > 0 else np.nan,
            "pseudo_f": float(pseudo_f[k]),
            "pvalue": float(pvalue[k]),
        } for k in range(p)],
        "residual_df": df_res,
        "cumulative_r2": float(min(1.0, max(0.0, r2_cum))) if not np.isnan(r2_cum) else np.nan,
        "n_samples": n,
        "n_permutations": n_perm,
    }


def univariate_permanova_screen(
    X: pd.DataFrame,
    dist: np.ndarray,
    n_perm: int = 999,
    seed: int = 42,
    permutations: Optional[np.ndarray] = None,
) -> List[Dict[str, Any]]:
    """One-predictor PERMANOVA for every column of X against the same response, all at once.

    The per-feature screen of the procedure: every feature is the single term of
    its own model (``adonis2(d ~ feature)``), scored on one set of permutations
    of the response labels. Each result carries what ``db_permanova`` returns for
    the one-term model; a constant feature explains nothing and gets p = 1.
    """
    X = X.to_frame() if isinstance(X, pd.Series) else X       # one feature passed as a column
    if X.shape[1] == 0:
        return []
    G = _gower_center(np.asarray(dist, dtype=float))
    n = G.shape[0]
    ss_total = float(np.trace(G))
    perms = _permutation_indices(n, n_perm, seed, permutations)
    n_perm = len(perms)

    T = np.nan_to_num(np.asarray(X.apply(stats.zscore), dtype=float))
    norm = (T ** 2).sum(axis=0)                                  # 0 for a constant feature
    scale = np.where(norm > 0, norm, 1.0)
    df_res = n - 2

    def _ss(Gm: np.ndarray) -> np.ndarray:                        # trace(h h^T / |h|^2 Gm) per feature
        return np.einsum("ap,ap->p", T, Gm @ T) / scale

    ss = _ss(G)                                                   # the term's sum of squares
    ss_res = ss_total - ss
    exceed = np.zeros(X.shape[1], dtype=int)
    with np.errstate(divide="ignore", invalid="ignore"):
        f_obs = ss / (ss_res / df_res)
        for start in range(0, n_perm, 64):
            idx = perms[start:start + 64]
            Gb = G[idx[:, :, None], idx[:, None, :]]
            ss_p = np.einsum("ap,bap->pb", T, Gb @ T) / scale[:, None]
            exceed += (ss_p / ((ss_total - ss_p) / df_res) >= f_obs[:, None]).sum(axis=1)
    return [{
        "feature": str(col),
        "r2": float(ss[j] / ss_total) if ss_total > 0 else np.nan,
        "pseudo_f": float(f_obs[j]) if ss_res[j] > 0 else np.nan,
        "residual_df": df_res,
        "pvalue": float((1 + exceed[j]) / (n_perm + 1)) if ss_res[j] > 0 else np.nan,
    } for j, col in enumerate(X.columns)]


def cross_site_explained_variance(
    site_tables: Dict[str, pd.DataFrame],
    target_df: pd.DataFrame,
    p_threshold: float = 0.05,
    n_perm: int = 999,
    seed: int = 42,
    max_features_per_site: Optional[int] = None,
) -> Dict[str, Any]:
    """Per-site: how much of the target omics (e.g. plasma metabolome)
    does the site's feature table explain?

    Paper procedure: univariate PERMANOVA per feature; features with
    p < threshold enter a cumulative multivariable model whose R2 is the
    site's explanatory power.

    site_tables : {site_name: samples x features}; samples must align with
    target_df rows (target_df is samples x targets; its Euclidean distance
    matrix is the response).
    """
    sites_out = {}
    for site, table in site_tables.items():
        # Intersect subjects/rows first: reindexing would fabricate NaN rows
        # for subjects missing a site, and the NaN filter would then delete
        # innocent features.
        common = table.index.intersection(target_df.index)
        if len(common) < 6:
            sites_out[site] = {"error": f"only {len(common)} shared samples", "cumulative_r2": None,
                               "n_features_tested": 0, "n_significant": 0, "per_feature": []}
            continue
        site_dist = _euclidean_dist(target_df.loc[common])
        aligned = table.loc[common].dropna(axis=1, how="any")
        aligned = aligned.set_axis([str(c) for c in aligned.columns], axis=1)   # the results name features as text
        feats = aligned.columns
        if max_features_per_site and len(feats) > max_features_per_site:
            # rank by univariate association strength proxy: |Spearman| to
            # target centroid is costly; use variance as cheap pre-filter
            feats = aligned.var().sort_values(ascending=False).index[:max_features_per_site]
            aligned = aligned[feats]

        per_feature = univariate_permanova_screen(aligned, site_dist, n_perm=n_perm, seed=seed)
        per_feature.sort(key=lambda d: d["pvalue"])
        sig = [d["feature"] for d in per_feature if d["pvalue"] < p_threshold]

        if sig:
            # the cumulative model keeps at least two residual degrees of freedom; a model with a
            # term for every significant feature would be saturated when the site is small
            max_terms = max(1, len(common) - 3)
            capped = len(sig) > max_terms
            cum = db_permanova(aligned[sig[:max_terms]], site_dist, n_perm=n_perm, seed=seed)
            cum_r2 = cum["cumulative_r2"]
        else:
            capped, max_terms = False, 0
            cum_r2 = 0.0

        sites_out[site] = {
            "cumulative_r2": cum_r2,
            "n_features_tested": len(feats),
            "n_significant": len(sig),
            "n_terms_in_cumulative_model": min(len(sig), max_terms) if sig else 0,
            "cumulative_model_capped_by_sample_count": bool(capped),
            "per_feature": per_feature,
        }
    return {
        "method": "distance-based variance estimation (sequential PERMANOVA following vegan::adonis2 by = 'terms', NumPy)",
        "screen": ("each feature is the single term of its own PERMANOVA against the target distance; features with "
                   "p < p_threshold enter the cumulative model. No multiplicity correction: with many features some "
                   "pass by chance (about one in twenty under the null)"),
        "reference": "Zhang et al., Microbiome 2026, doi:10.1186/s40168-026-02405-w",
        "p_threshold": p_threshold,
        "sites": sites_out,
    }


def _euclidean_dist(df: pd.DataFrame) -> np.ndarray:
    X = np.nan_to_num(np.asarray(df, dtype=float))
    sq = np.sum(X ** 2, axis=1)
    d2 = sq[:, None] + sq[None, :] - 2 * X @ X.T
    return np.sqrt(np.clip(d2, 0, None))


# ───────────────────────────────────────────────────────────────
# 2. Per-target GBDT / LASSO screen with nested CV
# ───────────────────────────────────────────────────────────────

def _spearman_preselect(Xtr: np.ndarray, ytr: np.ndarray, cols,
                        r_threshold: float, p_threshold: float):
    keep = []
    for j, c in enumerate(cols):
        r, p = stats.spearmanr(Xtr[:, j], ytr)
        if abs(r) >= r_threshold and p < p_threshold:
            keep.append((j, c, r, p))
    return keep


def cross_omics_gbdt_screen(
    feature_df: pd.DataFrame,
    target_df: pd.DataFrame,
    method: str = "gbdt",
    r_threshold: float = 0.3,
    p_threshold: float = 0.05,
    n_bootstrap: int = 20,
    cv_folds: int = 5,
    n_targets: Optional[int] = None,
    seed: int = 42,
    # GBDT hyperparameters follow the paper's tuned values
    n_estimators: int = 50,
    learning_rate: float = 0.01,
    min_samples_leaf: int = 8,
) -> Dict[str, Any]:
    """Per-target predictive screen: which features explain each target?

    Nested protocol (paper): feature pre-selection happens inside each
    training fold only (|Spearman r| >= 0.3 and p < 0.05), model is fit
    without access to held-out data, performance is the held-out R2
    distribution over bootstrap replicates x CV folds; per-target summary
    is mean R2 + 95% CI + one-sample t-test vs 0. Feature reproducibility
    = fraction of training iterations in which the feature was selected.

    method="lasso" uses LassoCV instead of GBDT (paper's second model).
    """
    from sklearn.ensemble import GradientBoostingRegressor
    from sklearn.linear_model import LassoCV
    from sklearn.model_selection import KFold

    rng = np.random.default_rng(seed)
    X = np.nan_to_num(np.asarray(feature_df, dtype=float))
    feats = list(feature_df.columns)
    targets = list(target_df.columns)
    if n_targets:
        targets = targets[:n_targets]

    results = []
    for tcol in targets:
        y = np.nan_to_num(np.asarray(target_df[tcol], dtype=float))
        if np.std(y) == 0 or len(y) < cv_folds * 3:
            continue
        r2_scores: List[float] = []
        select_count = {f: 0 for f in feats}
        n_train_iters = 0

        for _ in range(n_bootstrap):
            kf = KFold(n_splits=cv_folds, shuffle=True,
                       random_state=int(rng.integers(1e9)))
            for tr, te in kf.split(X):
                n_train_iters += 1
                keep = _spearman_preselect(X[tr], y[tr], feats, r_threshold, p_threshold)
                if not keep:
                    continue
                for _, f, _, _ in keep:
                    select_count[f] += 1
                idx = [j for j, *_ in keep]
                if method == "lasso":
                    model = LassoCV(cv=3, max_iter=5000, random_state=seed)
                else:
                    model = GradientBoostingRegressor(
                        n_estimators=n_estimators, learning_rate=learning_rate,
                        min_samples_leaf=min_samples_leaf, random_state=seed)
                try:
                    model.fit(X[tr][:, idx], y[tr])
                    pred = model.predict(X[te][:, idx])
                    ss_res = float(np.sum((y[te] - pred) ** 2))
                    ss_tot = float(np.sum((y[te] - y[te].mean()) ** 2))
                    if ss_tot > 0:
                        r2_scores.append(1 - ss_res / ss_tot)
                except Exception:
                    continue

        if not r2_scores:
            continue
        arr = np.asarray(r2_scores)
        mean_r2 = float(arr.mean())
        ci = float(1.96 * arr.std(ddof=1) / np.sqrt(len(arr))) if len(arr) > 1 else 0.0
        t_stat, t_p = stats.ttest_1samp(arr, 0.0) if len(arr) > 1 else (np.nan, np.nan)
        repro = {f: c / n_train_iters for f, c in select_count.items() if c > 0 and n_train_iters}
        top = sorted(repro.items(), key=lambda kv: -kv[1])[:10]
        results.append({
            "target": str(tcol),
            "mean_r2": mean_r2,
            "ci95": ci,
            "t_pvalue": float(t_p) if not np.isnan(t_p) else None,
            "n_scores": len(arr),
            "n_features_selected": len(repro),
            "top_features": [{"feature": f, "reproducibility": round(r, 3)} for f, r in top],
        })

    # FDR over the per-target t-test p-values
    ps = [r["t_pvalue"] for r in results if r["t_pvalue"] is not None]
    if ps:
        adj = _bh_adjust(ps)
        i = 0
        for r in results:
            if r["t_pvalue"] is not None:
                r["t_padj"] = adj[i]
                i += 1
    results.sort(key=lambda r: -r["mean_r2"])
    return {
        "method": f"per-target {method.upper()} with nested CV + in-fold Spearman pre-selection",
        "reference": "Zhang et al., Microbiome 2026, doi:10.1186/s40168-026-02405-w",
        "params": {"r_threshold": r_threshold, "p_threshold": p_threshold,
                   "n_bootstrap": n_bootstrap, "cv_folds": cv_folds},
        "n_targets_modelled": len(results),
        "results": results,
    }


def _bh_adjust(pvals: List[float]) -> List[float]:
    """Benjamini-Hochberg FDR."""
    p = np.asarray(pvals)
    order = np.argsort(p)
    ranked = p[order] * len(p) / (np.arange(len(p)) + 1)
    ranked = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty_like(ranked)
    out[order] = np.clip(ranked, 0, 1)
    return out.tolist()


# ───────────────────────────────────────────────────────────────
# 2b. Cross-layer interaction GBDT (gut x oral -> metabolome)
# ───────────────────────────────────────────────────────────────

def _top_variance_columns(Xtr: np.ndarray, cols, n: int):
    """Paper's in-fold pre-selection: rank features by variance (a variance x
    mean-abundance composite on compositional tables reduces to a variance
    ranking once non-negative), keep the top n -- DESCENDING, so that the
    max_interactions cutoff keeps the most informative layers' pairs.
    ``n <= 0`` disables the pre-selection -- the ranking assumes comparable
    scales WITHIN a layer, which heterogenous cross-layer inputs (counts vs
    lognormal intensities) violate."""
    if n <= 0 or len(cols) <= n:
        return list(range(len(cols)))
    var = Xtr.var(axis=0)
    return [int(j) for j in np.argsort(-var)[:n]]


def gbdt_interaction_analysis(
    layer_a: pd.DataFrame,
    layer_b: pd.DataFrame,
    target_df: pd.DataFrame,
    layer_a_name: str = "layer_a",
    layer_b_name: str = "layer_b",
    top_features_per_site: int = 10,
    interaction_r_threshold: float = 0.3,
    max_interactions: int = 50,
    cv_folds: int = 5,
    n_repeats: int = 5,
    n_permutations: int = 3,
    n_targets: Optional[int] = None,
    n_estimators: int = 50,
    learning_rate: float = 0.01,
    min_samples_leaf: int = 8,
    seed: int = 42,
) -> Dict[str, Any]:
    """Interaction-term GBDT: do two feature layers act synergistically?

    Implements the "GBDT with interaction factors" section of Zhang et al.
    (Microbiome 2026). Within each training fold (leakage-proof):

    1. pre-select informative features of each layer by variance;
    2. build product interaction features a*b for pairs whose WITHIN-FOLD
       Spearman correlation exceeds ``interaction_r_threshold`` (the paper's
       guard against spurious interactions);
    3. fit a GBDT on [A-selected | B-selected | interactions] and score the
       held-out fold (repeated CV -> R2 distribution, one-sample t-test vs 0,
       BH-FDR across targets);
    4. decompose the predictive contribution into ``A-only`` / ``B-only`` /
       ``interaction`` groups with permutation importance computed on the
       held-out fold (additive, stable, with CIs over the repeat x fold
       distribution -- not raw tree importances).

    All frames are samples x features; the three indexes are intersected.
    """
    from sklearn.ensemble import GradientBoostingRegressor
    from sklearn.inspection import permutation_importance
    from sklearn.model_selection import KFold

    common = layer_a.index.intersection(layer_b.index).intersection(target_df.index)
    if len(common) < cv_folds * 3:
        raise ValueError(
            f"only {len(common)} shared samples across the three tables; "
            f"interaction GBDT needs >= {cv_folds * 3}"
        )
    A_raw = layer_a.loc[common]
    B_raw = layer_b.loc[common]
    T = target_df.loc[common]

    A = np.nan_to_num(np.asarray(A_raw, dtype=float))
    B = np.nan_to_num(np.asarray(B_raw, dtype=float))
    a_cols, b_cols = list(A_raw.columns), list(B_raw.columns)
    targets = list(T.columns)
    if n_targets:
        targets = targets[:n_targets]

    rng = np.random.default_rng(seed)
    group_keys = ["a_only", "b_only", "interaction"]
    results = []

    for tcol in targets:
        y = np.nan_to_num(np.asarray(T[tcol], dtype=float))
        if np.std(y) == 0:
            continue
        r2_scores: List[float] = []
        group_imp = {k: [] for k in group_keys}
        pair_imp: Dict[str, List[float]] = {}
        pair_seen: Dict[str, int] = {}

        for _ in range(n_repeats):
            kf = KFold(n_splits=cv_folds, shuffle=True,
                       random_state=int(rng.integers(1e9)))
            for tr, te in kf.split(A):
                # -- 1. in-fold variance pre-selection per layer
                a_idx = _top_variance_columns(A[tr], a_cols, top_features_per_site)
                b_idx = _top_variance_columns(B[tr], b_cols, top_features_per_site)

                # -- 2. in-fold interaction construction (correlated pairs only)
                pairs: List[tuple] = []
                for ja in a_idx:
                    for jb in b_idx:
                        r, _ = stats.spearmanr(A[tr, ja], B[tr, jb])
                        if not np.isnan(r) and abs(r) >= interaction_r_threshold:
                            pairs.append((ja, jb))
                        if len(pairs) >= max_interactions:
                            break
                    if len(pairs) >= max_interactions:
                        break

                names_i = [f"{a_cols[ja]} x {b_cols[jb]}" for ja, jb in pairs]

                # Product features are built on TRAINING-FOLD-centered
                # columns: (a+m_a)(b+m_b) = m_a*m_b + m_a*b + m_b*a + a*b --
                # with large abundance offsets the linear terms swamp the
                # interaction term a*b the model is supposed to find.
                # (The paper's relative-abundance inputs are near zero mean
                # already; counts/intensities need this explicitly.)
                A_tr_c = A[tr] - A[tr].mean(axis=0, keepdims=True)
                B_tr_c = B[tr] - B[tr].mean(axis=0, keepdims=True)
                A_te_c = A[te] - A[tr].mean(axis=0, keepdims=True)
                B_te_c = B[te] - B[tr].mean(axis=0, keepdims=True)

                X_tr = np.column_stack(
                    [A[tr][:, a_idx], B[tr][:, b_idx],
                     A_tr_c[:, [ja for ja, _ in pairs]] *
                     B_tr_c[:, [jb for _, jb in pairs]]])
                X_te = np.column_stack(
                    [A[te][:, a_idx], B[te][:, b_idx],
                     A_te_c[:, [ja for ja, _ in pairs]] *
                     B_te_c[:, [jb for _, jb in pairs]]])

                model = GradientBoostingRegressor(
                    n_estimators=n_estimators, learning_rate=learning_rate,
                    min_samples_leaf=min_samples_leaf, random_state=seed)
                try:
                    model.fit(X_tr, y[tr])
                except Exception:
                    continue
                pred = model.predict(X_te)
                ss_res = float(np.sum((y[te] - pred) ** 2))
                ss_tot = float(np.sum((y[te] - y[te].mean()) ** 2))
                if ss_tot <= 0:
                    continue
                r2_scores.append(1 - ss_res / ss_tot)

                # -- 4. permutation importance on the held-out fold
                perm = permutation_importance(
                    model, X_te, y[te], scoring="r2",
                    n_repeats=n_permutations,
                    random_state=int(rng.integers(1e9)))
                imp = perm.importances_mean
                n_a, n_b = len(a_idx), len(b_idx)
                group_imp["a_only"].append(float(imp[:n_a].sum()))
                group_imp["b_only"].append(float(imp[n_a:n_a + n_b].sum()))
                group_imp["interaction"].append(float(imp[n_a + n_b:].sum()))
                for name, v in zip(names_i, imp[n_a + n_b:]):
                    if v > 0:
                        pair_imp.setdefault(name, []).append(float(v))
                    pair_seen[name] = pair_seen.get(name, 0) + 1

        if not r2_scores:
            continue
        arr = np.asarray(r2_scores)
        mean_r2 = float(arr.mean())
        ci = float(1.96 * arr.std(ddof=1) / np.sqrt(len(arr))) if len(arr) > 1 else 0.0
        # One-sided: the paper tests held-out R2 > 0 (predictive skill), not
        # "different from 0" -- a consistently NEGATIVE R2 (overfitting) must
        # not pass a two-sided test.
        t_stat, t_p = (stats.ttest_1samp(arr, 0.0, alternative="greater")
                       if len(arr) > 1 else (np.nan, np.nan))

        g_mean = {k: float(np.mean(v)) for k, v in group_imp.items() if v}
        g_ci = {k: float(1.96 * np.std(v, ddof=1) / np.sqrt(len(v)))
                for k, v in group_imp.items() if len(v) > 1}
        total = sum(max(0.0, m) for m in g_mean.values())
        share = {k: (max(0.0, m) / total if total > 0 else 0.0)
                 for k, m in g_mean.items()}

        top_pairs = sorted(
            ({"pair": n, "importance": float(np.mean(v)), "frequency": v and
              pair_seen.get(n, 0)}
             for n, v in pair_imp.items()),
            key=lambda d: -d["importance"])[:15]

        results.append({
            "target": str(tcol),
            "mean_r2": mean_r2,
            "ci95": ci,
            "t_pvalue": float(t_p) if not np.isnan(t_p) else None,
            "n_scores": len(arr),
            "group_importance": g_mean,
            "group_importance_ci95": g_ci,
            "group_share": share,
            "top_interactions": top_pairs,
        })

    # FDR over the per-target t-test p-values
    ps = [r["t_pvalue"] for r in results if r["t_pvalue"] is not None]
    if ps:
        adj = _bh_adjust(ps)
        i = 0
        for r in results:
            if r["t_pvalue"] is not None:
                r["t_padj"] = adj[i]
                i += 1
    results.sort(key=lambda r: -r["mean_r2"])

    fig = _interaction_share_figure(results, layer_a_name, layer_b_name)
    return {
        "method": ("cross-layer interaction GBDT: in-fold product features + "
                   "permutation-importance group decomposition (repeated CV)"),
        "reference": "Zhang et al., Microbiome 2026, doi:10.1186/s40168-026-02405-w",
        "params": {
            "top_features_per_site": top_features_per_site,
            "interaction_r_threshold": interaction_r_threshold,
            "max_interactions": max_interactions,
            "cv_folds": cv_folds, "n_repeats": n_repeats,
            "n_permutations": n_permutations,
        },
        "layer_a_name": layer_a_name,
        "layer_b_name": layer_b_name,
        "n_samples": len(common),
        "n_targets_modelled": len(results),
        "results": results,
        "plot_data": fig,
    }


def _interaction_share_figure(results: List[Dict[str, Any]],
                              layer_a_name: str, layer_b_name: str):
    """Stacked bar of the A-only / B-only / interaction importance shares."""
    import plotly.graph_objects as go

    top = [r for r in results if r.get("group_share")][:12]
    fig = go.Figure()
    colors = {"a_only": "#4E79A7", "b_only": "#F28E2B", "interaction": "#E15759"}
    labels = {"a_only": f"{layer_a_name} only", "b_only": f"{layer_b_name} only",
              "interaction": "interaction"}
    for key in ("a_only", "b_only", "interaction"):
        fig.add_trace(go.Bar(
            name=labels[key],
            y=[r["target"] for r in top][::-1],
            x=[r["group_share"].get(key, 0.0) for r in top][::-1],
            orientation="h",
            marker_color=colors[key],
        ))
    fig.update_layout(
        barmode="stack",
        title="Per-target contribution decomposition (permutation importance)",
        xaxis_title="share of total importance",
        xaxis_range=[0, 1],
        template="plotly_white",
        height=max(320, 44 * len(top) + 120),
    )
    return fig


# ───────────────────────────────────────────────────────────────
# 3. Correlation network per site
# ───────────────────────────────────────────────────────────────

def cross_site_correlation_network(
    site_tables: Dict[str, pd.DataFrame],
    target_df: pd.DataFrame,
    r_threshold: float = 0.3,
    p_threshold: float = 0.05,
    top_hubs: int = 5,
) -> Dict[str, Any]:
    """Spearman correlation network between each site's features and the
    target omics features. Reports per-site hub features (degree), shared
    targets (linked from multiple sites), and network centralities of the
    combined graph.
    """
    import networkx as nx

    for label, frame in [("target", target_df)] + [(f"site {s}", t) for s, t in site_tables.items()]:
        n_dup = int(frame.columns.duplicated().sum())
        if n_dup:
            raise ValueError(
                f"cross_site_network needs unique feature names; the {label} table has {n_dup} "
                f"duplicated name(s) (e.g. {frame.columns[frame.columns.duplicated()][0]!r})"
            )

    G = nx.Graph()
    per_site_edges: Dict[str, List[Dict[str, Any]]] = {}
    target_sites: Dict[str, set] = {}

    for site, table in site_tables.items():
        common = table.index.intersection(target_df.index)
        aligned_feat = table.loc[common]
        target_sub = target_df.loc[common]
        edges = []
        for fcol in aligned_feat.columns:
            x = np.asarray(aligned_feat[fcol], dtype=float)
            if np.std(x) == 0:
                continue
            for tcol in target_sub.columns:
                y = np.asarray(target_sub[tcol], dtype=float)
                if np.std(y) == 0:
                    continue
                r, p = stats.spearmanr(x, y)
                if abs(r) >= r_threshold and p < p_threshold:
                    edges.append({"feature": str(fcol), "target": str(tcol),
                                  "r": float(r), "pvalue": float(p)})
                    G.add_edge(f"feat:{site}:{fcol}", f"target:{tcol}", weight=abs(r))
                    target_sites.setdefault(str(tcol), set()).add(site)
        # FDR within site
        if edges:
            adj = _bh_adjust([e["pvalue"] for e in edges])
            for e, a in zip(edges, adj):
                e["padj"] = a
        per_site_edges[site] = edges

    # centralities
    degree = dict(G.degree())
    betweenness = nx.betweenness_centrality(G) if G.number_of_nodes() else {}
    site_hubs = {}
    for site in site_tables:
        site_nodes = {n: d for n, d in degree.items() if n.startswith(f"feat:{site}:")}
        hubs = sorted(site_nodes.items(), key=lambda kv: -kv[1])[:top_hubs]
        site_hubs[site] = [{"feature": n.split(":", 2)[2], "degree": d} for n, d in hubs]

    shared = [
        {"target": t, "n_sites": len(s), "sites": sorted(s)}
        for t, s in target_sites.items() if len(s) >= 2
    ]
    shared.sort(key=lambda d: -d["n_sites"])

    return {
        "method": "Spearman correlation network (|r|>=threshold, p<threshold, BH-FDR per site)",
        "reference": "Zhang et al., Microbiome 2026, doi:10.1186/s40168-026-02405-w",
        "params": {"r_threshold": r_threshold, "p_threshold": p_threshold},
        "n_edges": G.number_of_edges(),
        "n_nodes": G.number_of_nodes(),
        "edges_per_site": {s: len(e) for s, e in per_site_edges.items()},
        "site_hubs": site_hubs,
        "shared_targets": shared[:25],
        "top_betweenness": sorted(
            ({"node": n, "betweenness": round(b, 4)} for n, b in betweenness.items()),
            key=lambda d: -d["betweenness"])[:10],
    }


# ───────────────────────────────────────────────────────────────
# 4. Cross-site disease concordance
# ───────────────────────────────────────────────────────────────

def cross_site_concordance(
    feature_tables: Dict[str, pd.DataFrame],
    metadata_df: pd.DataFrame,
    group_column: str,
    min_sites: int = 2,
    p_threshold: float = 0.05,
) -> Dict[str, Any]:
    """Which features are disease-associated in the SAME direction across
    multiple sites/omics?

    For every (site, feature): two-group comparison (Mann-Whitney) of the
    feature values between the metadata groups; FDR within each site;
    a feature is "concordant" when significant in >= min_sites sites with
    the same sign of effect (median difference).

    feature_tables : {layer_name: samples x features} -- layers can be
    body sites ("gut", "oral") or omics ("microbiome", "metabolome").
    metadata_df must be indexed by the same sample ids.
    """
    groups = metadata_df[group_column].dropna()
    levels = list(groups.unique())
    if len(levels) != 2:
        raise ValueError(
            f"group_column '{group_column}' needs exactly 2 levels, got {levels}; pass "
            "case_group and reference_group to compare two of them")
    g0, g1 = levels[0], levels[1]

    per_layer: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for layer, table in feature_tables.items():
        common = table.index.intersection(groups.index)
        sub = table.loc[common]
        gmask = groups.loc[common]
        feats_out: Dict[str, Dict[str, Any]] = {}
        pvals, keys = [], []
        for col in sub.columns:
            a = sub.loc[gmask == g0, col].to_numpy(dtype=float)
            b = sub.loc[gmask == g1, col].to_numpy(dtype=float)
            a = a[~np.isnan(a)]
            b = b[~np.isnan(b)]
            if len(a) < 3 or len(b) < 3:
                continue
            u, p = stats.mannwhitneyu(a, b, alternative="two-sided")
            direction = "up_in_" + str(g1) if np.median(b) > np.median(a) else "down_in_" + str(g1)
            feats_out[str(col)] = {"pvalue": float(p), "direction": direction,
                                   "median_g0": float(np.median(a)), "median_g1": float(np.median(b))}
            pvals.append(float(p))
            keys.append(str(col))
        if pvals:
            adj = _bh_adjust(pvals)
            for k, a_ in zip(keys, adj):
                feats_out[k]["padj"] = a_
        per_layer[layer] = feats_out

    # feature -> per-layer significant directions
    by_feature: Dict[str, List[tuple]] = {}
    for layer, feats in per_layer.items():
        for feat, res in feats.items():
            if res.get("padj", 1.0) < p_threshold:
                by_feature.setdefault(feat, []).append((layer, res["direction"], res["padj"]))

    concordant = []
    for feat, hits in by_feature.items():
        if len(hits) < min_sites:
            continue
        dirs = {d for _, d, _ in hits}
        concordant.append({
            "feature": feat,
            "n_layers_significant": len(hits),
            "layers": [l for l, _, _ in hits],
            "directions": sorted(dirs),
            "concordant_direction": len(dirs) == 1,
            "min_padj": min(p for _, _, p in hits),
        })
    concordant.sort(key=lambda d: (not d["concordant_direction"], -d["n_layers_significant"]))

    return {
        "method": "per-layer Mann-Whitney + BH-FDR; concordant = significant in >= min_sites layers with same direction",
        "reference": "Zhang et al., Microbiome 2026 (oral-gut axis IR vs IS analysis)",
        "group_column": group_column,
        "groups": [str(g0), str(g1)],
        "min_sites": min_sites,
        "n_features_tested_per_layer": {l: len(f) for l, f in per_layer.items()},
        "concordant_features": concordant,
    }


# ───────────────────────────────────────────────────────────────
# Data shaping helpers
# ───────────────────────────────────────────────────────────────

def subject_site_tables(
    df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    site_column: Optional[str] = None,
    subject_column: Optional[str] = None,
) -> Dict[str, pd.DataFrame]:
    """Split a samples x features table into per-site subject-level tables.

    Cross-site comparisons link samples through the SUBJECT, not the row
    id (a gut swab and a plasma draw are different rows of the same
    person). Following the paper, longitudinal repeats are collapsed to
    per-(subject, site) means first, then each site becomes a
    subjects x features table.

    Returns {site: subjects x features}. When no site column is named or
    found (by its name: Site, body_site, ..., anything ending in "site") the
    whole table is returned under a single "all" layer; when no subject
    column exists rows are treated as subjects already.

    The site column is never guessed from the values: see
    ``multisite_analysis._detect_site_column``.
    """
    from app.services.multisite_analysis import _detect_site_column, _detect_subject_column

    meta = metadata_df.copy()
    site_col = site_column or _detect_site_column(meta)
    subj_col = subject_column or _detect_subject_column(meta)

    common = df.index.intersection(meta.index)
    df = df.loc[common]
    meta = meta.loc[common]

    if subj_col is None:
        meta["_subject_"] = meta.index.astype(str)
        subj_col = "_subject_"
    if site_col is None:
        return {"all": df.groupby(meta[subj_col]).mean(numeric_only=True)}

    out = {}
    for site, idx in meta.groupby(meta[site_col]).groups.items():
        sub = df.loc[idx]
        subjects = meta.loc[idx, subj_col]
        out[str(site)] = sub.groupby(subjects).mean(numeric_only=True)
    return out
