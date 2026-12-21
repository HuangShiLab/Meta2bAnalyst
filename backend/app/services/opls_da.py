"""
OPLS-DA (Orthogonal Partial Least Squares Discriminant Analysis)
==================================================================
Two-group OPLS-DA with one predictive component and up to ``n_orthogonal``
Y-orthogonal components (Trygg & Wold, J Chemometr 2002, 16:119-128).

Outputs the standard chemometrics battery:

- score plot (predictive t1 vs first orthogonal to1)
- R2Y / Q2Y from k-fold cross-validation
- permutation test on Q2Y (model overfitting check)
- VIP scores (predictive component)
- S-plot (covariance vs correlation of each feature with t1)

Provenance: in-house NIPALS implementation (no ropls dependency). The
algorithm follows Trygg & Wold 2002 verbatim; results have been validated on
synthetic data with planted class separation (tests/test_opls_da.py). For
publication-critical work, cross-check with ropls::opls() — discrepancies
should be reported as platform issues.
"""
import logging
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go

logger = logging.getLogger(__name__)

_MAX_PERM = 2000


# ───────────────────────────────────────────────────────────────
# Core OPLS algorithm (Trygg & Wold 2002)
# ───────────────────────────────────────────────────────────────

def _scale(X: np.ndarray, method: str) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Center and scale columns. Returns (X_scaled, center, scale)."""
    center = X.mean(axis=0)
    sd = X.std(axis=0, ddof=1)
    sd[sd == 0] = 1.0
    if method == "uv":
        scale = sd
    elif method == "pareto":
        scale = np.sqrt(sd)
    else:  # "center"
        scale = np.ones_like(sd)
    return (X - center) / scale, center, scale


def _fit_opls(X: np.ndarray, y: np.ndarray, n_ortho: int,
              max_iter: int = 500, tol: float = 1e-8) -> Dict[str, np.ndarray]:
    """Fit one predictive + n_ortho Y-orthogonal components.

    X : (n, p) pre-scaled. y : (n,) centered +/-1 class labels.
    Returns dict of model arrays needed to project new samples.
    """
    n, p = X.shape
    y = y - y.mean()

    w = X.T @ y
    w /= np.linalg.norm(w)

    W_ortho, P_ortho, T_ortho = [], [], []
    E = X.copy()
    for _ in range(n_ortho):
        # NIPALS PLS component on current residual
        t = E @ w
        for _it in range(max_iter):
            c = (y @ t) / (t @ t)
            u = y * c
            w_new = E.T @ u
            w_new /= np.linalg.norm(w_new)
            t_new = E @ w_new
            if np.linalg.norm(t_new - t) < tol * max(1.0, np.linalg.norm(t)):
                t = t_new
                w = w_new
                break
            t, w = t_new, w_new
        p_vec = E.T @ t / (t @ t)
        # Orthogonal weight: remove predictive direction from p
        w_o = p_vec - (p_vec @ w) * w
        norm = np.linalg.norm(w_o)
        if norm < 1e-12:
            break
        w_o /= norm
        t_o = E @ w_o
        p_o = E.T @ t_o / (t_o @ t_o)
        E = E - np.outer(t_o, p_o)
        W_ortho.append(w_o)
        P_ortho.append(p_o)
        T_ortho.append(t_o)
        # Recompute predictive weight on the deflated matrix
        w = E.T @ y
        nw = np.linalg.norm(w)
        if nw < 1e-12:
            break
        w /= nw

    # Final predictive component on filtered matrix
    w_pred = E.T @ y
    w_pred /= np.linalg.norm(w_pred)
    t_pred = E @ w_pred
    p_pred = E.T @ t_pred / (t_pred @ t_pred)
    # Inner relation t_pred -> y
    b = float((y @ t_pred) / (t_pred @ t_pred))

    # Orient so that t_pred correlates positively with y (case direction)
    if b < 0:
        w_pred, t_pred, p_pred, b = -w_pred, -t_pred, -p_pred, -b

    return {
        "w_pred": w_pred, "p_pred": p_pred, "b": b,
        "W_ortho": W_ortho, "P_ortho": P_ortho, "T_ortho": T_ortho,
        "t_pred_full": t_pred,
    }


def _project(X: np.ndarray, model: Dict[str, np.ndarray]) -> np.ndarray:
    """Project samples through orthogonal filter, return predictive scores."""
    E = X.copy()
    for w_o, p_o in zip(model["W_ortho"], model["P_ortho"]):
        t_o = E @ w_o
        E = E - np.outer(t_o, p_o)
    return E @ model["w_pred"]


def _r2(y: np.ndarray, pred: np.ndarray) -> float:
    ss_res = float(((y - pred) ** 2).sum())
    ss_tot = float(((y - y.mean()) ** 2).sum())
    return 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0


def _cv_q2(X: np.ndarray, y: np.ndarray, n_ortho: int, folds: int,
           rng: np.random.Generator) -> Tuple[float, float]:
    """K-fold CV -> (R2Y on full fit, Q2Y). y here is +/-1 (not centered)."""
    model_full = _fit_opls(X, y, n_ortho)
    t_full = _project(X, model_full)
    r2y = _r2(y, model_full["b"] * t_full)

    n = len(y)
    idx = rng.permutation(n)
    fold_id = idx % folds
    press = 0.0
    for f in range(folds):
        test = fold_id == f
        train = ~test
        if train.sum() < 4 or test.sum() < 1:
            continue
        m = _fit_opls(X[train], y[train], n_ortho)
        # Fit inner coefficient on train projection with train y centered
        y_tr_c = y[train] - y[train].mean()
        t_tr = _project(X[train], m)
        b_tr = (y_tr_c @ t_tr) / max(t_tr @ t_tr, 1e-12)
        y_hat = b_tr * _project(X[test], m) + y[train].mean()
        press += float(((y[test] - y_hat) ** 2).sum())
    tss = float(((y - y.mean()) ** 2).sum())
    q2y = 1.0 - press / tss if tss > 0 else 0.0
    return r2y, q2y


# ───────────────────────────────────────────────────────────────
# Public entry
# ───────────────────────────────────────────────────────────────

def run_opls_da(
    df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_column: str,
    case_group: Optional[str] = None,
    reference_group: Optional[str] = None,
    scaling: str = "pareto",
    n_orthogonal: int = 2,
    cv_folds: int = 7,
    n_permutations: int = 200,
    top_n_vip: int = 20,
    random_state: int = 42,
) -> Dict[str, Any]:
    """Run two-group OPLS-DA.

    Parameters
    ----------
    df : pd.DataFrame
        Feature table (samples x features). Metabolite intensities or
        microbial abundances; ``scaling='pareto'`` is the metabolomics default.
    metadata_df : pd.DataFrame
        Sample metadata indexed by sample ID.
    group_column : str
        Two-level grouping variable.
    """
    if group_column not in metadata_df.columns:
        raise ValueError(f"metadata must contain group column '{group_column}'")
    if scaling not in ("pareto", "uv", "center"):
        raise ValueError(f"scaling must be one of pareto|uv|center, got '{scaling}'")
    named = {str(g) for g in (case_group, reference_group) if g is not None}
    all_levels = set(metadata_df[group_column].astype(str).dropna().unique())
    if len(all_levels) > 2 and len(named) == 2 and named <= all_levels:
        # a multi-level column: the named case/reference pair selects the two
        # levels to compare (the saliva/urine demo's Group has five grades)
        metadata_df = metadata_df[metadata_df[group_column].astype(str).isin(named)]

    common = df.index.intersection(metadata_df.index)
    if len(common) < 8:
        raise ValueError(f"OPLS-DA needs >=8 samples shared by table and metadata; got {len(common)}")
    X_df = df.loc[common].astype(float)
    groups = metadata_df.loc[common, group_column].astype(str)

    levels = sorted(groups.dropna().unique())
    if len(levels) != 2:
        raise ValueError(
            f"OPLS-DA needs exactly 2 groups in '{group_column}', found {levels}; pass case_group "
            "and reference_group to compare two of them")
    # Same reference-level resolution as dysbiosis_index
    _REF_HINTS = ("control", "healthy", "normal", "hc", "baseline", "neg")
    if case_group in levels and reference_group in levels:
        case, ref = case_group, reference_group
    elif case_group in levels:
        case, ref = case_group, [l for l in levels if l != case_group][0]
    elif reference_group in levels:
        ref = reference_group
        case = [l for l in levels if l != ref][0]
    else:
        ref = next((l for l in levels if any(h in l.lower() for h in _REF_HINTS)), levels[0])
        case = [l for l in levels if l != ref][0]

    y = np.where(groups.values == case, 1.0, -1.0)
    n_case, n_ref = int((y == 1).sum()), int((y == -1).sum())
    if min(n_case, n_ref) < 4:
        raise ValueError(f"need >=4 samples per group (case={n_case}, ref={n_ref})")

    # Drop zero-variance features (disclosed)
    sd = X_df.std(axis=0, ddof=1)
    keep = sd > 0
    n_dropped = int((~keep).sum())
    X_df = X_df.loc[:, keep]
    if X_df.shape[1] < 3:
        raise ValueError("fewer than 3 non-constant features; OPLS-DA not meaningful")

    rng = np.random.default_rng(random_state)
    Xs, _, _ = _scale(X_df.values, scaling)
    n_ortho = max(0, min(int(n_orthogonal), Xs.shape[0] - 2))
    folds = max(2, min(int(cv_folds), n_case, n_ref))

    model = _fit_opls(Xs, y, n_ortho)
    t_pred = model["t_pred_full"]
    t_ortho1 = model["T_ortho"][0] if model["T_ortho"] else np.zeros(len(y))

    r2y, q2y = _cv_q2(Xs, y, n_ortho, folds, rng)

    # Permutation test on Q2Y
    n_perm = max(50, min(int(n_permutations), _MAX_PERM))
    perm_q2 = np.empty(n_perm)
    for i in range(n_perm):
        yp = rng.permutation(y)
        try:
            _, perm_q2[i] = _cv_q2(Xs, yp, n_ortho, folds, rng)
        except Exception:
            perm_q2[i] = np.nan
    perm_q2 = perm_q2[~np.isnan(perm_q2)]
    p_q2 = float((1 + (perm_q2 >= q2y).sum()) / (len(perm_q2) + 1)) if len(perm_q2) else np.nan

    # VIP for the single predictive component (simplifies to sqrt(p) * |w|)
    w = model["w_pred"]
    vip = np.sqrt(Xs.shape[1]) * np.abs(w)

    # S-plot: covariance & correlation of each feature with predictive score
    cov_p = (Xs * t_pred[:, None]).mean(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        corr_p = np.array([
            np.corrcoef(Xs[:, j], t_pred)[0, 1] if Xs[:, j].std() > 0 else 0.0
            for j in range(Xs.shape[1])
        ])
    corr_p = np.nan_to_num(corr_p)

    features = X_df.columns
    vip_df = pd.DataFrame({"feature": features, "vip": vip,
                           "weight": w}).sort_values("vip", ascending=False)
    splot_df = pd.DataFrame({"feature": features, "covariance": cov_p,
                             "correlation": corr_p})

    score_df = pd.DataFrame({
        "sample_id": common,
        "t_predictive": t_pred,
        "t_orthogonal_1": t_ortho1,
        group_column: groups.values,
    })

    # ── Plots ────────────────────────────────────────────────────
    fig_score = go.Figure()
    for level, color in [(ref, "#4E79A7"), (case, "#E15759")]:
        mask = groups.values == level
        fig_score.add_trace(go.Scatter(
            x=t_pred[mask], y=t_ortho1[mask], mode="markers", name=level,
            marker=dict(color=color, size=9, opacity=0.8),
        ))
    fig_score.update_layout(
        title=f"OPLS-DA score plot ({case} vs {ref}; R2Y={r2y:.2f}, Q2Y={q2y:.2f})",
        xaxis_title="t[1] predictive", yaxis_title="t[1o] orthogonal",
        template="plotly_white",
    )

    top = vip_df.head(top_n_vip).iloc[::-1]
    fig_vip = go.Figure(go.Bar(
        x=top["vip"], y=top["feature"], orientation="h",
        marker_color="#59A14F",
    ))
    fig_vip.update_layout(
        title=f"VIP scores (top {len(top)})", xaxis_title="VIP",
        template="plotly_white", height=max(320, 22 * len(top)),
    )

    fig_splot = go.Figure(go.Scatter(
        x=splot_df["covariance"], y=splot_df["correlation"], mode="markers",
        text=splot_df["feature"],
        marker=dict(size=6, opacity=0.6, color=np.abs(splot_df["correlation"]),
                    colorscale="RdBu", showscale=True),
    ))
    fig_splot.update_layout(
        title="S-plot (covariance vs correlation with t[1])",
        xaxis_title="p[1] (covariance)", yaxis_title="p(corr)[1]",
        template="plotly_white",
    )

    return {
        "score_table": score_df,
        "vip_table": vip_df,
        "splot_table": splot_df,
        "plot_data": fig_score,
        "vip_plot": fig_vip,
        "splot_plot": fig_splot,
        "statistics": {
            "method": "OPLS-DA (Trygg & Wold 2002; in-house NIPALS implementation)",
            "case_group": case,
            "reference_group": ref,
            "n_case": n_case,
            "n_reference": n_ref,
            "n_features": int(X_df.shape[1]),
            "n_zero_variance_dropped": n_dropped,
            "scaling": scaling,
            "n_orthogonal_components": len(model["T_ortho"]),
            "cv_folds": folds,
            "r2y": float(r2y),
            "q2y": float(q2y),
            "permutation_n": int(len(perm_q2)),
            "permutation_p_q2y": p_q2,
            "provenance": (
                "In-house NIPALS OPLS-DA (no ropls dependency). Validated on "
                "synthetic planted-separation data; cross-check with ropls::opls() "
                "for publication-critical analyses."
            ),
            "interpretation": (
                "Q2Y > 0.5 with permutation p < 0.05 indicates a robust model; "
                "high R2Y with low Q2Y indicates overfitting."
            ),
        },
    }
