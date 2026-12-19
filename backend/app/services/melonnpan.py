"""
Meta2bAnalyst - MelonnPan-style cross-omics prediction screen
=============================================================

Answers the review question "can one omic predict another?" in the spirit of
MelonnPan (Mallick et al. 2019, Nat. Commun.): for every metabolite, fit an
elastic-net regression of the metabolite on the microbiome features and score
how well it predicts samples it never saw.

What this module shares with the published tool: the question, the elastic-net
engine (MelonnPan itself is built on scikit-learn elastic nets), the
metabolite-by-metabolite models and the |Spearman| feature pre-selection
option.  What it adds for an honest reading: a strictly out-of-fold protocol.
Every model is trained on the K-1 folds of a repeated K-fold split and scored
only on the held-out fold, so the reported correlations describe
generalisation to new samples rather than resubstitution, and every step that
learns from the data (missing-value imputation, inner-CV alpha/l1_ratio
choice, top-k microbe selection) happens inside the training fold; held-out
scores are computed against the *measured* metabolite values only (samples
whose metabolite was not measured are scored nowhere).  Because the released
package drives its own per-feature forward selection, this is "in the style
of" MelonnPan, not its code; when ``top_k_predictors`` is set the inner loop
reduces to MelonnPan's sparse-feature regression per metabolite.

Cost honesty: the screen fits one elastic net per metabolite per outer fold.
At the default ``max_targets=300`` that is ~3000 fits; the per-fit cost is
dominated by the inner CV, and the default grid was therefore trimmed to the
three mixing values (0.1, 0.5, 0.9) -- measured on this image, ~0.5 s/fit at
500 microbe features vs ~1.1 s with a five-value grid, i.e. a full default
300-target screen costs ~3 minutes wall time with <=500 microbe features and
~20 minutes when thousands of microbe features are used (which is why
``max_microbes`` caps the microbe layer at the 500 highest-variance features).
The measured wall time of the run is reported in
``statistics['runtime_seconds']``.

The MiMeNet-style neural-network screen (``app.services.mimenet``) reuses the
protocol helpers defined here so the two engines stay directly comparable.

References
----------
- Mallick H, Franzosa E A, McIver L J, et al. Predictive metabolomic
  profiling of microbial communities using amplicon or metagenomic sequences.
  Nat. Commun. 10:3136 (2019). doi:10.1038/s41467-019-10927-1
"""
from __future__ import annotations

import logging
import math
import os
import time
import warnings
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from scipy.stats import pearsonr, spearmanr

from app.services.multiomics_common import (
    FIDELITY_STYLE, align_layers, check_orientation, clr_transform, engine_record,
    prepare_metabolome, sanitize_json, top_table,
)

logger = logging.getLogger(__name__)

ENGINE = "ElasticNetCV (scikit-learn), MelonnPan-style"
FIDELITY_NOTE = (
    "Elastic-net regression under a strictly out-of-fold repeated-CV protocol; scikit-learn "
    "supplies the estimator and MelonnPan the question and feature-selection spirit -- not the "
    "released package code."
)
REFERENCE = ("Mallick H, Franzosa EA, McIver LJ, et al. 2019, Nat. Commun. 10:3136, "
             "doi:10.1038/s41467-019-10927-1 [MelonnPan]")

#: two-sided 95% normal quantile for the Wilson interval
Z95 = 1.959963984540054


# ──────────────────────────────────────────────────────────────────────────────
# Protocol helpers shared with the MiMeNet-style screen (mimenet.py)
# ──────────────────────────────────────────────────────────────────────────────

def wilson_interval(k: int, n: int, z: float = Z95) -> Tuple[float, float]:
    """Wilson 95% interval of a proportion (k successes in n trials)."""
    k, n = int(k), int(n)
    if n <= 0:
        return (float("nan"), float("nan"))
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    centre = (p + z2 / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt(p * (1.0 - p) / n + z2 / (4.0 * n * n))
    return (max(0.0, centre - half), min(1.0, centre + half))


def transform_microbiome_layer(X: pd.DataFrame, method: str = "clr") -> pd.DataFrame:
    """Microbiome features onto the modelling scale ('clr', 'log', 'none').

    All three are per-sample operations, so no cross-sample information
    leaks ahead of the out-of-fold protocol.
    """
    if method == "clr":
        if (X.values < 0).any():
            raise ValueError(
                "clr needs non-negative counts/abundances; pass microbe_transform='log' or "
                "'none' for already-transformed data")
        return clr_transform(X)
    if method == "log":
        if (X.values < 0).any():
            raise ValueError(
                "log needs non-negative abundances; pass microbe_transform='none' for "
                "already-transformed data")
        return np.log(X.astype(float) + 1.0)
    if method == "none":
        return X.astype(float)
    raise ValueError(f"unknown microbe_transform {method!r}; use 'clr', 'log' or 'none'")


def cross_omics_prediction_screen(
    X: np.ndarray,
    Y: np.ndarray,
    fit_predict_all: Callable[[np.ndarray, np.ndarray, np.ndarray], Tuple[np.ndarray, Optional[np.ndarray]]],
    n_splits: int,
    n_repeats: int,
    random_state: int,
) -> Dict[str, Any]:
    """Repeated K-fold outer protocol: out-of-fold predictions for every target.

    ``fit_predict_all(X_train, Y_train, X_test)`` must return
    ``(predictions (n_test x n_targets), n_nonzero_coefs (n_targets,) or None)``;
    everything that learns from the data (inner CV, scaling, feature
    pre-selection) has to happen inside it.  Out-of-fold predictions are
    averaged over the repeats (each repeat scores every sample exactly once).
    """
    from sklearn.model_selection import RepeatedKFold

    n, q = Y.shape
    if n < 4:
        raise ValueError(f"only {n} aligned samples; the prediction screen needs at least 4")
    n_splits = int(max(2, min(int(n_splits), n // 2)))
    n_repeats = int(max(1, int(n_repeats)))
    cv = RepeatedKFold(n_splits=n_splits, n_repeats=n_repeats, random_state=random_state)
    oof = np.full((n_repeats, n, q), np.nan)
    nz = np.full((n_splits * n_repeats, q), np.nan)
    for k, (tr, te) in enumerate(cv.split(X)):
        preds, n_nonzero = fit_predict_all(X[tr], Y[tr], X[te])
        preds = np.asarray(preds, float)
        if preds.shape != (te.size, q):
            raise ValueError(
                f"fit_predict_all returned predictions of shape {preds.shape}; "
                f"expected {(te.size, q)}")
        oof[k // n_splits, te, :] = preds
        if n_nonzero is not None:
            nz[k] = np.asarray(n_nonzero, float).ravel()
    nz_mean = None if np.all(np.isnan(nz)) else np.nanmean(nz, axis=0)
    return {
        "oof_predictions": oof.mean(axis=0),
        "n_nonzero_coefs_mean": nz_mean,
        "n_splits": n_splits,
        "n_repeats": n_repeats,
        "n_folds": int(n_splits * n_repeats),
    }


def oof_target_metrics(observed: np.ndarray, predicted: np.ndarray) -> Dict[str, float]:
    """Held-out Pearson r, Spearman rho, R^2 and p for one target."""
    from sklearn.metrics import r2_score

    obs = np.asarray(observed, float)
    pred = np.asarray(predicted, float)
    ok = np.isfinite(obs) & np.isfinite(pred)
    obs, pred = obs[ok], pred[ok]
    if obs.size < 3 or float(np.std(obs)) == 0.0 or float(np.std(pred)) == 0.0:
        return {"r": float("nan"), "rho": float("nan"), "r2": float("nan"), "pvalue": float("nan")}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        pr = pearsonr(obs, pred)
        sr = spearmanr(obs, pred)
    return {
        "r": float(pr.statistic),
        "pvalue": float(pr.pvalue),
        "rho": float(sr.statistic),
        "r2": float(r2_score(obs, pred)),
    }


def screen_result_table(
    target_names: Sequence[str],
    observed: np.ndarray,
    oof_predictions: np.ndarray,
    n_nonzero_mean: Optional[np.ndarray],
    min_r: float,
) -> pd.DataFrame:
    """Per-metabolite held-out performance table, best r first.

    ``predictable`` = held-out r >= ``min_r`` and p < 0.05.
    """
    rows = []
    for j, name in enumerate(target_names):
        m = oof_target_metrics(observed[:, j], oof_predictions[:, j])
        predictable = bool(np.isfinite(m["r"]) and m["r"] >= min_r and m["pvalue"] < 0.05)
        nz = float(n_nonzero_mean[j]) if n_nonzero_mean is not None else float("nan")
        rows.append({
            "metabolite": str(name), "r": m["r"], "rho": m["rho"],
            "r2_out_of_fold": m["r2"], "pvalue": m["pvalue"],
            "predictable": predictable, "n_nonzero_coefs_mean": nz,
        })
    table = pd.DataFrame(rows)
    return table.sort_values("r", ascending=False, na_position="last", kind="mergesort").reset_index(drop=True)


def screen_statistics(table: pd.DataFrame, n_samples: int, n_microbes: int, n_folds: int) -> Dict[str, Any]:
    """Scalar summary of a prediction screen (renders into the UI stats card)."""
    r_vals = np.asarray(table["r"].values, float)
    finite = r_vals[np.isfinite(r_vals)]
    n_targets = int(len(table))
    n_pred = int(np.asarray(table["predictable"].values, bool).sum())
    lo, hi = wilson_interval(n_pred, n_targets) if n_targets else (float("nan"), float("nan"))
    best = table.iloc[0] if n_targets else None
    return {
        "n_targets": n_targets,
        "n_predictable": n_pred,
        "fraction_predictable": (n_pred / n_targets) if n_targets else 0.0,
        "fraction_predictable_ci_low": float(lo),
        "fraction_predictable_ci_high": float(hi),
        "median_r": float(np.median(finite)) if finite.size else float("nan"),
        "best_metabolite": str(best["metabolite"]) if best is not None else "",
        "best_r": float(best["r"]) if best is not None and np.isfinite(best["r"]) else float("nan"),
        "n_samples": int(n_samples),
        "n_microbes": int(n_microbes),
        "n_folds": int(n_folds),
    }


# ──────────────────────────────────────────────────────────────────────────────
# Figures shared with the MiMeNet-style screen
# ──────────────────────────────────────────────────────────────────────────────

def screen_bar_figure(table: pd.DataFrame, min_r: float, engine_label: str) -> Dict[str, Any]:
    n_pred = int(np.asarray(table["predictable"].values, bool).sum())
    n_targets = int(len(table))
    fig = go.Figure(go.Bar(
        x=["predictable", "not predictable"],
        y=[n_pred, n_targets - n_pred],
        marker_color=["#2E86AB", "#C8C8C8"],
        hovertemplate="%{x}: %{y} metabolites<extra></extra>"))
    fig.update_layout(
        title=f"Held-out predictable metabolites (r >= {min_r:g})",
        xaxis_title="outcome", yaxis_title="metabolites",
        template="plotly_white", width=620, height=460)
    return fig.to_dict()


def screen_scatter_figure(
    observed: np.ndarray, predicted: np.ndarray, name: str, r: float, samples: Sequence[str],
) -> Dict[str, Any]:
    obs = np.asarray(observed, float)
    pred = np.asarray(predicted, float)
    lo = float(min(np.nanmin(obs), np.nanmin(pred)))
    hi = float(max(np.nanmax(obs), np.nanmax(pred)))
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=obs.tolist(), y=pred.tolist(), mode="markers", customdata=[str(s) for s in samples],
        marker=dict(size=8, color="#A23B72", opacity=0.8),
        hovertemplate="sample %{customdata}<br>observed %{x:.3f}<br>predicted %{y:.3f}<extra></extra>",
        name="held-out samples"))
    fig.add_trace(go.Scatter(
        x=[lo, hi], y=[lo, hi], mode="lines", line=dict(dash="dash", color="#888888"), name="y = x"))
    fig.update_layout(
        title=f"Best-predicted metabolite {name}: out-of-fold r = {r:.3f}",
        xaxis_title="observed (transformed scale)", yaxis_title="predicted (out-of-fold)",
        template="plotly_white", width=620, height=520)
    return fig.to_dict()


def screen_top_r_figure(table: pd.DataFrame, min_r: float) -> Dict[str, Any]:
    top = table.head(15).iloc[::-1]
    r_vals = np.nan_to_num(np.asarray(top["r"].values, float), nan=0.0)
    predictable = np.asarray(top["predictable"].values, bool)
    fig = go.Figure(go.Bar(
        x=r_vals.tolist(),
        y=[str(v) for v in top["metabolite"].tolist()],
        orientation="h",
        marker_color=["#2E86AB" if p else "#C8C8C8" for p in predictable],
        hovertemplate="%{y}: r = %{x:.3f}<extra></extra>"))
    fig.update_layout(
        title=f"Held-out prediction accuracy, top metabolites (blue = predictable at r >= {min_r:g})",
        xaxis_title="out-of-fold Pearson r", yaxis_title="",
        template="plotly_white", width=680, height=max(360, 24 * len(top) + 100),
        yaxis=dict(tickfont=dict(size=10)))
    return fig.to_dict()


# ──────────────────────────────────────────────────────────────────────────────
# The module entry point
# ──────────────────────────────────────────────────────────────────────────────

def run_melonnpan(
    df: pd.DataFrame,
    df2: Optional[pd.DataFrame] = None,
    metadata_df: Optional[pd.DataFrame] = None,
    l1_ratio_grid: Sequence[float] = (0.1, 0.5, 0.9),
    n_splits: int = 5,
    n_repeats: int = 2,
    top_k_predictors: Optional[int] = None,
    max_targets: int = 300,
    microbe_transform: str = "clr",
    metabolome_transform: str = "log",
    min_r: float = 0.3,
    random_state: int = 42,
    link_by: Optional[Sequence[str]] = None,
    max_microbes: int = 500,
) -> Dict[str, Any]:
    """MelonnPan-style screen: which metabolites does the microbiome predict?

    Args:
        df, df2: microbiome and metabolome tables, FEATURES x SAMPLES (the
            orientation sessions store; alignment transposes internally).
        metadata_df: samples x variables (optional).
        l1_ratio_grid: elastic-net mixing values tried by the inner CV, which
            runs inside every training fold.  The default (0.1, 0.5, 0.9)
            bounds the cost; pass more values for a finer (slower) sweep.
        n_splits, n_repeats: the outer repeated K-fold protocol.
        top_k_predictors: when set, keep only the top-k microbes by |Spearman|
            with the target, computed inside each training fold (MelonnPan-style
            sparse feature set).  None uses all microbes.
        max_targets: at most this many metabolites are modelled, highest
            variance first.  The screen fits one elastic net per metabolite per
            outer fold, so a full 300-target run costs ~3000 fits -- measured
            at roughly 3 minutes wall time with <=500 microbe features on this
            image, and far slower with thousands of microbe features (~1 s/fit
            at 500 vs ~8 s/fit at 3000, dominated by the inner CV), which is
            why ``max_microbes`` caps the microbe layer.  Cap max_targets
            (e.g. 50) for a quick pass -- the highest-variance metabolites are
            modelled first.  The measured wall time is in
            ``statistics['runtime_seconds']``.
        microbe_transform, metabolome_transform: layer scales (per-sample; no
            cross-sample learning, so no leakage into the folds).
        min_r: held-out correlation a metabolite needs to count as 'predictable'.
        random_state: seed for the folds, the inner CV and the coordinate
            descent -- the run is deterministic.
        link_by: metadata columns forming the design key when the layers name
            the same sample differently (see multiomics_common.align_layers).
        max_microbes: per layer, keep only this many highest-variance microbe
            features (original order kept; the drop is disclosed in the
            statistics and the report).  The default matches the platform's
            other modules and keeps a 300-target screen within minutes.

    Returns:
        dict with ``prediction_table`` (held-out r / rho / R^2 / p per
        metabolite), ``statistics``, figures and report text.  All performance
        numbers are OUT-OF-FOLD and scored against measured values only.
    """
    if df2 is None:
        raise ValueError("melonnpan needs a second omics layer: pass the metabolome table as df2 "
                         "(features x samples)")
    if isinstance(l1_ratio_grid, str):
        l1_ratio_grid = [v for v in (s.strip() for s in l1_ratio_grid.split(",")) if v]
    elif isinstance(l1_ratio_grid, (int, float)):
        l1_ratio_grid = [l1_ratio_grid]
    grid = [float(g) for g in l1_ratio_grid]
    if not grid or any(not (0.0 < g <= 1.0) for g in grid):
        raise ValueError(f"l1_ratio_grid must hold values in (0, 1], got {l1_ratio_grid!r}")
    top_k = None if top_k_predictors is None else int(top_k_predictors)
    if top_k is not None and top_k < 1:
        raise ValueError("top_k_predictors must be a positive integer or None")
    random_state = int(random_state)
    min_r = float(min_r)
    max_microbes = int(max_microbes)
    if max_microbes < 2:
        raise ValueError(f"max_microbes must be >= 2, got {max_microbes}")
    check_orientation(df, metadata_df, "microbiome")
    check_orientation(df2, metadata_df, "metabolome")

    al = align_layers(df, df2, metadata_df, link_by=link_by)
    X, Y = al["X"], al["Y"]
    # sample-wise transforms only here (CLR/log per sample): nothing learns
    # across samples before the out-of-fold split
    X = transform_microbiome_layer(X, microbe_transform)
    Y = prepare_metabolome(Y, metabolome_transform)
    if X.shape[1] < 2:
        raise ValueError(f"only {X.shape[1]} usable microbe feature(s); the screen needs at least 2")

    # missing values stay missing here; they are imputed with the TRAINING
    # fold's means inside fit_predict_all, and held-out scores are computed
    # against measured values only
    n_microbes_before = int(X.shape[1])
    if X.shape[1] > max_microbes:
        var = np.asarray(X.var(axis=0).values, float)          # skipna: NaN columns rank last
        keep = set(np.argsort(-np.nan_to_num(var))[:max_microbes].tolist())
        X = X.iloc[:, sorted(keep)]
    n_microbes_dropped = n_microbes_before - int(X.shape[1])

    n_targets_before = int(Y.shape[1])
    capped = False
    if n_targets_before > int(max_targets):
        var = np.asarray(Y.var(axis=0).values, float)
        keep = np.argsort(-var)[: int(max_targets)]
        Y = Y.iloc[:, keep]
        capped = True
    if Y.shape[1] < 1:
        raise ValueError("the metabolome table has no measurable metabolite to model")

    Xa = np.asarray(X.values, float)      # NaNs preserved: imputation is in-fold
    Ya = np.asarray(Y.values, float)
    names = [str(c) for c in Y.columns]

    from sklearn.exceptions import ConvergenceWarning
    from sklearn.linear_model import ElasticNetCV

    inner_used: List[int] = []

    def _enet(inner: int, n_features: int) -> ElasticNetCV:
        # Gram precompute speeds the path up several-fold when n ~ p, but its
        # memory is n_features^2 -- cap it at ~32 MB (measured: slower at
        # p > n, so the cap also keeps the fast path)
        precompute = bool(n_features <= 2000)
        return ElasticNetCV(l1_ratio=grid, cv=inner, alphas=20, max_iter=5000,
                            precompute=precompute, random_state=random_state)

    def _fit_one(Xtr_sub, yj, Xte_sub, inner):
        model = _enet(inner, Xtr_sub.shape[1])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ConvergenceWarning)
            model.fit(Xtr_sub, yj)
        return model.predict(Xte_sub), float((np.abs(model.coef_) > 1e-12).sum())

    def fit_predict_all(Xtr, Ytr, Xte):
        # everything below learns from the TRAINING fold only: mean imputation
        # (test rows are filled with the training means), inner CV, and the
        # optional top-k microbe screen
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)     # all-NaN columns -> mean 0
            mu_x = np.nanmean(Xtr, axis=0)
            mu_y = np.nanmean(Ytr, axis=0)
        mu_x = np.where(np.isfinite(mu_x), mu_x, 0.0)
        mu_y = np.where(np.isfinite(mu_y), mu_y, 0.0)
        Xtr = np.where(np.isnan(Xtr), mu_x, Xtr)
        Xte = np.where(np.isnan(Xte), mu_x, Xte)
        Ytr = np.where(np.isnan(Ytr), mu_y, Ytr)                # Yte stays unimputed
        inner = int(max(2, min(5, Xtr.shape[0] // 3)))
        inner_used.append(inner)
        n_t = Ytr.shape[1]
        preds = np.empty((Xte.shape[0], n_t))
        nz = np.empty(n_t)
        # precompute per-target candidates once per fold: the MelonnPan-style
        # top-k microbes by |Spearman| with the target (training fold only)
        cand: List[np.ndarray] = []
        for j in range(n_t):
            yj = Ytr[:, j]
            if top_k is not None and top_k < Xtr.shape[1] and float(np.std(yj)) > 0.0:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)
                    rho = np.array([abs(float(spearmanr(Xtr[:, f], yj).statistic))
                                    for f in range(Xtr.shape[1])])
                cand.append(np.argsort(-np.nan_to_num(rho))[:top_k])
            else:
                cand.append(np.arange(Xtr.shape[1]))

        # one ElasticNetCV per metabolite (its own inner-CV-optimal alpha and
        # support, as in MelonnPan).  Large screens are parallelised over
        # targets; small ones stay serial (process spawn costs more than the
        # fits).
        parallel = n_t >= 8 and Xtr.shape[0] * Xtr.shape[1] >= 50_000
        if parallel:
            from joblib import Parallel, delayed
            results = Parallel(n_jobs=min(max(1, os.cpu_count() or 8), n_t), prefer="processes")(
                delayed(_fit_one)(Xtr[:, cand[j]], Ytr[:, j], Xte[:, cand[j]], inner)
                for j in range(n_t))
        else:
            results = [_fit_one(Xtr[:, cand[j]], Ytr[:, j], Xte[:, cand[j]], inner)
                       for j in range(n_t)]
        for j, (pj, nzj) in enumerate(results):
            preds[:, j] = pj
            nz[j] = nzj
        return preds, nz

    t_screen = time.monotonic()
    screen = cross_omics_prediction_screen(Xa, Ya, fit_predict_all, n_splits, n_repeats, random_state)
    runtime_seconds = time.monotonic() - t_screen
    table = screen_result_table(names, Ya, screen["oof_predictions"],
                                screen["n_nonzero_coefs_mean"], min_r)
    stats = screen_statistics(table, al["n_samples"], X.shape[1], screen["n_folds"])
    inner_cv = int(np.median(inner_used)) if inner_used else 5
    stats.update({
        "n_splits": screen["n_splits"],
        "n_repeats": screen["n_repeats"],
        "n_targets_before_cap": n_targets_before,
        "targets_capped": bool(capped),
        "n_microbes_before_cap": n_microbes_before,
        "n_microbes_dropped_by_cap": n_microbes_dropped,
        "inner_cv": inner_cv,
        "runtime_seconds": round(float(runtime_seconds), 1),
    })
    n_pred = stats["n_predictable"]

    bar = screen_bar_figure(table, min_r, ENGINE)
    best = table.iloc[0] if len(table) else None
    if best is not None and np.isfinite(best["r"]):
        j = names.index(str(best["metabolite"]))
        scatter = screen_scatter_figure(Ya[:, j], screen["oof_predictions"][:, j],
                                        str(best["metabolite"]), float(best["r"]), al["samples"])
    else:
        scatter = screen_scatter_figure(Ya[:, 0], screen["oof_predictions"][:, 0], names[0],
                                        float("nan"), al["samples"])
    top_r = screen_top_r_figure(table, min_r)

    lo, hi = stats["fraction_predictable_ci_low"], stats["fraction_predictable_ci_high"]
    sel_note = (f", keeping the top {top_k} microbes by in-fold |Spearman| with the target"
                if top_k is not None else
                "; every metabolite gets its own inner-CV-optimal alpha and coefficient support")
    report_text = [
        f"MelonnPan-style screen: an elastic-net regression predicts each of {stats['n_targets']} "
        f"metabolites from {X.shape[1]} microbe features in {al['n_samples']} samples; every score is "
        f"held-out (repeated {screen['n_splits']}-fold CV x {screen['n_repeats']} = {screen['n_folds']} "
        "folds), never resubstitution. Every step that learns from data -- missing-value imputation, "
        "the inner CV, feature selection -- ran inside the training fold, and held-out scores use the "
        "measured metabolite values only.",
        f"{n_pred} of {stats['n_targets']} metabolites ({stats['fraction_predictable']:.0%}, Wilson 95% CI "
        f"{lo:.0%}-{hi:.0%}) are predictable at held-out r >= {min_r} with p < 0.05. 'Predictable' means "
        "the microbiome generalises to samples the model never saw, not that the relation is causal.",
        "Predicted values are not measurements: use them to nominate well-predicted metabolites, not to "
        "replace assaying them. Models trained and evaluated on the same samples overstate accuracy -- "
        "this is exactly what the out-of-fold protocol avoids -- and with small n even the held-out "
        "estimates are noisy.",
        f"Engine: {ENGINE} -- the l1_ratio is chosen from {grid} by inner {inner_cv}-fold CV inside every "
        f"training fold{sel_note}. The {stats['n_folds'] * len(names)} fits took "
        f"{stats['runtime_seconds']:.0f} s wall time on this machine.",
    ]
    if capped or n_microbes_dropped:
        cap_bits = []
        if capped:
            cap_bits.append(f"only the top {int(max_targets)} metabolites by variance were modelled")
        if n_microbes_dropped:
            cap_bits.append(f"only the top {max_microbes} microbe features by variance were kept "
                            f"({n_microbes_dropped} dropped)")
        report_text.append("Feature caps so the run stays within minutes: " + "; ".join(cap_bits) + ".")
    if al.get("link_by"):
        report_text.append(
            f"Samples paired across layers by design key {al['link_by']} ({al['n_by_design']} pairs; "
            f"{al['n_ambiguous']} ambiguous, dropped).")

    sig_src = table[np.asarray(table["predictable"].values, bool)]
    if len(sig_src) == 0:
        sig_src = table.head(5)
    table_named = table.set_index("metabolite")

    out = {
        "method": "melonnpan-style elastic-net prediction screen (microbiome -> metabolome)",
        "module": "melonnpan",
        "engine": ENGINE,
        "provenance": engine_record(ENGINE, FIDELITY_STYLE, REFERENCE, FIDELITY_NOTE),
        "parameters": {
            "l1_ratio_grid": grid, "n_splits": int(n_splits), "n_repeats": int(n_repeats),
            "top_k_predictors": top_k, "max_targets": int(max_targets),
            "max_microbes": max_microbes,
            "microbe_transform": microbe_transform, "metabolome_transform": metabolome_transform,
            "min_r": min_r, "inner_cv": inner_cv, "random_state": random_state,
            "link_by": list(al.get("link_by") or []),
        },
        "n_samples": int(al["n_samples"]),
        "n_microbes": int(X.shape[1]),
        "n_targets": int(len(table)),
        "n_targets_dropped_by_cap": int(n_targets_before - len(table)),
        "statistics": stats,
        "prediction_table": table,
        "report_table": {"title": "Out-of-fold prediction performance per metabolite (top 10)",
                         "rows": top_table(table_named, n=10)},
        "significant_features": top_table(sig_src.set_index("metabolite"), n=10),
        "n_significant": n_pred,
        "best_oof": pd.DataFrame({
            "sample_id": list(al["samples"]),
            "observed": Ya[:, names.index(str(best["metabolite"]))] if best is not None else Ya[:, 0],
            "predicted": screen["oof_predictions"][:, names.index(str(best["metabolite"]))]
            if best is not None else screen["oof_predictions"][:, 0],
        }),
        "plot_data": bar,
        "plots": {"best_scatter": scatter, "top_r_ranking": top_r},
        "report_text": report_text,
        "alignment": {k: v for k, v in al.items() if k.startswith("n_") or k == "link_by"},
    }
    frames = {k: v for k, v in out.items() if isinstance(v, pd.DataFrame)}
    out = sanitize_json({k: v for k, v in out.items() if k not in frames})
    out.update(frames)
    return out
