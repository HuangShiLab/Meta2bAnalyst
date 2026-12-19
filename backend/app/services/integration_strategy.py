"""
Meta2bAnalyst - multi-omics integration strategy comparison
===========================================================

Protocol step 6a of Meta2bAnalyst's eight-step multi-omics protocol, which
follows a Chinese reading guide to Muller, Bamberger & Borenstein (Nat.
Microbiol. 2026): train single-omics models on the microbiome and the
metabolome separately and compare them with early fusion (concatenated
blocks, each block rescaled to equal total variance so the wider layer cannot
dominate by feature count), late fusion (the mean of the two single-omics
predicted probabilities) and intermediate fusion (a joint PCA of the
concatenated scaled blocks, whose latent scores enter the classifier).

The decisive control is the BEST single-omics model, not chance: a multi-omics
strategy only counts as an improvement when it beats the strongest single
layer with a positive paired difference over the CV repeats (bootstrap
p < 0.05 from multiomics_common.paired_difference AND mean difference > 0).
Every strategy is scored on the SAME folds, and every step that learns from
the data (feature imputation, zero-variance filtering, univariate selection,
scaling, the PCA) is fitted inside each training fold, so no strategy can win
by leakage.  (The covariate design -- if requested -- is encoded once on the
full cohort: its levels and median imputation see all samples.)

Binary outcomes are scored by ROC AUC; multi-class outcomes by balanced
accuracy (reported in ``statistics['metric']``).  When a subject column is
given and subjects repeat across samples, folds are group-safe (own repeated
GroupKFold: no subject is split between train and test).

References
----------
- Muller, Bamberger & Borenstein. Nat. Microbiol. 11:1153-1167 (2026)
  (doi:10.1038/s41564-026-02328-0) -- cited for the integration research
  question (early/late integration; "does the multi-omics model beat the best
  single-omics?"), not for a numbered step; the step order comes from a
  Chinese reading guide to the review.
"""
from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from app.services.multiomics_common import (
    FIDELITY_STYLE, align_layers, check_orientation, clr_transform, design_matrix,
    engine_record, paired_difference, prepare_metabolome, resolve_covariates,
    sanitize_json, top_table,
)

logger = logging.getLogger(__name__)

ENGINE_LOGISTIC = "LogisticRegression (scikit-learn)"
ENGINE_RF = "RandomForestClassifier (scikit-learn)"
REFERENCE = ("Muller, Bamberger & Borenstein, Nat. Microbiol. 11:1153-1167 (2026) "
             "(doi:10.1038/s41564-026-02328-0) -- early/late integration and the "
             "best-single-omics control. Per the eight-step protocol (step 6a), which "
             "follows a Chinese reading guide to the review.")

ALLOWED_STRATEGIES = ("single_microbiome", "single_metabolome", "early", "late", "intermediate")
MULTI_STRATEGIES = ("early", "late", "intermediate")


# ──────────────────────────────────────────────────────────────────────────────
# Fold construction: same folds for every strategy, group-safe when asked
# ──────────────────────────────────────────────────────────────────────────────

def _build_folds(
    y: np.ndarray,
    groups: Optional[np.ndarray],
    n_splits: int,
    n_repeats: int,
    seed: int,
) -> Tuple[List[Tuple[int, int, np.ndarray, np.ndarray]], int]:
    """Repeated folds as (repeat, fold_index, train_idx, test_idx).

    With ``groups`` a GroupKFold over the rotated group order (repeats differ,
    folds stay group-safe); otherwise a stratified repeated K-fold so the
    class balance survives in every fold.
    """
    from sklearn.model_selection import GroupKFold, RepeatedStratifiedKFold

    n = len(y)
    n_repeats = int(max(1, n_repeats))
    folds: List[Tuple[int, int, np.ndarray, np.ndarray]] = []
    if groups is not None:
        n_groups = int(len(set(groups.tolist())))
        k = int(max(2, min(int(n_splits), n_groups // 2)))
        gkf = GroupKFold(n_splits=k)
        for r in range(n_repeats):
            perm = np.random.default_rng(seed + r).permutation(n)
            for fi, (tr, te) in enumerate(gkf.split(np.zeros((n, 1)), None, groups[perm])):
                folds.append((r, fi, perm[tr], perm[te]))
        return folds, k
    k = int(max(2, min(int(n_splits), n // 2)))
    cv = RepeatedStratifiedKFold(n_splits=k, n_repeats=n_repeats, random_state=seed)
    for i, (tr, te) in enumerate(cv.split(np.zeros((n, 1)), y)):
        folds.append((i // k, i % k, tr, te))
    return folds, k


# ──────────────────────────────────────────────────────────────────────────────
# In-fold preprocessing: fill -> drop zero-variance -> select -> scale
# ──────────────────────────────────────────────────────────────────────────────

def _fold_block(A: np.ndarray, tr: np.ndarray, te: np.ndarray, y_tr: np.ndarray,
                top_n: int) -> Tuple[np.ndarray, np.ndarray, int]:
    """Impute / filter / select / scale ONE omics layer for a training fold.

    Everything is fitted on the training rows only; the test rows are
    transformed with the training-fold statistics.
    """
    from sklearn.feature_selection import f_classif
    from sklearn.preprocessing import StandardScaler

    a_tr_raw, a_te_raw = A[tr], A[te]
    mu = np.nanmean(a_tr_raw, axis=0)
    mu = np.where(np.isfinite(mu), mu, 0.0)
    a_tr = np.where(np.isnan(a_tr_raw), mu, a_tr_raw)
    a_te = np.where(np.isnan(a_te_raw), mu, a_te_raw)
    keep = a_tr.var(axis=0) > 1e-12
    a_tr, a_te = a_tr[:, keep], a_te[:, keep]
    if a_tr.shape[1] == 0:
        raise ValueError("a training fold has no variable features left after preprocessing")
    k = int(min(int(top_n), a_tr.shape[1]))
    f_stat, _ = f_classif(a_tr, y_tr)
    scores = np.nan_to_num(np.asarray(f_stat, float))
    idx = np.argsort(-scores)[:k]
    scaler = StandardScaler().fit(a_tr[:, idx])
    return scaler.transform(a_tr[:, idx]), scaler.transform(a_te[:, idx]), k


def _equalise(a_tr: np.ndarray, a_te: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Rescale a block to unit total variance (train-fold statistics).

    Early fusion concatenates the two blocks after this step, so a layer with
    more features cannot dominate the classifier by feature count.
    """
    v = float(np.asarray(a_tr, float).var(axis=0).sum())
    s = 1.0 / math.sqrt(v) if v > 1e-12 else 1.0
    return a_tr * s, a_te * s


# ──────────────────────────────────────────────────────────────────────────────
# The module entry point
# ──────────────────────────────────────────────────────────────────────────────

def run_integration_strategy(
    df: pd.DataFrame,
    df2: Optional[pd.DataFrame] = None,
    metadata_df: Optional[pd.DataFrame] = None,
    group_column: Optional[str] = None,
    covariates: Optional[Sequence[str]] = None,
    subject_column: Optional[str] = None,
    strategies: Sequence[str] = ("single_microbiome", "single_metabolome", "early",
                                 "late", "intermediate"),
    model: str = "logistic",
    n_splits: int = 5,
    n_repeats: int = 5,
    latent_dim: int = 5,
    top_n_features: int = 50,
    random_state: int = 42,
    link_by: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Does combining microbiome and metabolome beat the best single omic?

    Args:
        df, df2: microbiome and metabolome tables, FEATURES x SAMPLES.
        metadata_df: samples x variables; ``group_column`` is the outcome.
        group_column: REQUIRED metadata column with the class labels.
        covariates: optional metadata columns added to every strategy's
            feature set (one-hot / numeric design, appended after the omics
            blocks).
        subject_column: when set and subjects repeat across samples, folds are
            group-safe (no subject in both train and test).
        strategies: any of "single_microbiome", "single_metabolome", "early"
            (concatenated blocks, equalised total variance), "late" (mean of
            the two single-omics probabilities) and "intermediate" (in-fold
            joint PCA of the concatenated scaled blocks).  "late" needs both
            single-omics strategies present.
        model: "logistic" (LogisticRegression, max_iter 2000) or "rf"
            (RandomForestClassifier, 400 trees).
        n_splits, n_repeats: repeated stratified K-fold (group-safe when a
            subject column with repeats is given); every strategy uses the
            SAME folds.
        latent_dim: components of the intermediate-fusion PCA.
        top_n_features: per layer, the number of features kept by in-fold
            f_classif selection.
        random_state: seed for folds, classifiers and the PCA.
        link_by: metadata columns forming the design key when the layers name
            the same sample differently (see multiomics_common.align_layers).

    Returns:
        dict with ``strategy_table`` (score mean / CI per strategy),
        ``comparison_table`` (paired difference of every multi-omics strategy
        against the best single-omics strategy), ``fold_table`` (the sample ->
        fold assignments, so group safety can be checked), statistics, figures
        and report text.  Binary outcomes score ROC AUC, multi-class balanced
        accuracy.
    """
    if df2 is None:
        raise ValueError("integration_strategy needs both omics layers: the microbiome (df) and the "
                         "metabolome (df2), features x samples")
    if not group_column:
        raise ValueError("integration_strategy needs group_column: the metadata column holding the "
                         "outcome to predict (e.g. disease status)")
    if metadata_df is None:
        raise ValueError("integration_strategy needs metadata_df carrying the group_column labels")
    if isinstance(strategies, str):
        strategies = [v.strip() for v in strategies.split(",") if v.strip()]
    if isinstance(covariates, str):
        covariates = [v.strip() for v in covariates.split(",") if v.strip()]
    strategies = tuple(strategies)
    if not strategies:
        raise ValueError(f"strategies is empty; choose from {ALLOWED_STRATEGIES}")
    unknown = [s for s in strategies if s not in ALLOWED_STRATEGIES]
    if unknown:
        raise ValueError(f"unknown strategy {unknown}; choose from {ALLOWED_STRATEGIES}")
    singles_present = [s for s in strategies if s.startswith("single")]
    if not singles_present:
        raise ValueError("strategies must include at least one single-omics strategy -- it is the "
                         "decisive control")
    if "late" in strategies and not {"single_microbiome", "single_metabolome"} <= set(strategies):
        raise ValueError("strategy 'late' averages the two single-omics models, so "
                         "'single_microbiome' and 'single_metabolome' must be in strategies too")
    if model not in ("logistic", "rf"):
        raise ValueError(f"model must be 'logistic' or 'rf', got {model!r}")
    random_state = int(random_state)
    link_by = list(link_by) if link_by is not None else None
    check_orientation(df, metadata_df, "microbiome")
    check_orientation(df2, metadata_df, "metabolome")

    al = align_layers(df, df2, metadata_df, link_by=link_by, with_metadata=True)
    X, Y, meta = al["X"], al["Y"], al["meta"]
    if group_column not in meta.columns:
        raise ValueError(f"group_column {group_column!r} is not a metadata column; available: "
                         f"{list(meta.columns)[:12]}")
    labels_raw = meta[group_column]
    labelled = np.asarray(labels_raw.notna().values, bool)
    n_labelled = int(labelled.sum())
    n_dropped_labels = int(len(labels_raw) - n_labelled)
    if n_dropped_labels:
        logger.info("integration_strategy: %d sample(s) without a %s label dropped",
                    n_dropped_labels, group_column)
    meta = meta.loc[labelled]
    X, Y = X.loc[labelled], Y.loc[labelled]
    if (X.values < 0).any():
        raise ValueError("clr needs non-negative counts/abundances in the microbiome table")
    if (np.asarray(Y.values, float) < 0).any():
        # module-specific guidance: this module has no transform parameter, and
        # prepare_metabolome's error suggests one that does not exist here
        raise ValueError(
            "integration_strategy log-transforms the metabolome, which needs non-negative "
            "intensities; the metabolome table holds negative values. Shift the table (e.g. "
            "subtract its minimum) or pre-transform it before calling this module.")
    A = np.asarray(clr_transform(X).values, float)          # per-sample transform, no learning
    B = np.asarray(prepare_metabolome(Y, "log").values, float)

    labels = np.asarray(meta[group_column].astype(str), dtype=object)
    classes = sorted(set(labels.tolist()))
    if len(classes) < 2:
        raise ValueError(f"the outcome column {group_column!r} has a single level; at least 2 are "
                         "needed for a prediction comparison")
    enc = {c: i for i, c in enumerate(classes)}
    y = np.asarray([enc[v] for v in labels.tolist()], int)
    n = len(y)
    min_class = int(min((y == i).sum() for i in range(len(classes))))

    # subject groups: group-safe folds only when subjects actually repeat
    groups: Optional[np.ndarray] = None
    if subject_column is not None:
        if subject_column not in meta.columns:
            raise ValueError(f"subject_column {subject_column!r} is not a metadata column")
        subj = np.asarray(meta[subject_column].astype(str), dtype=object)
        n_subjects = len(set(subj.tolist()))
        if n_subjects < n:
            if n_subjects < 2:
                raise ValueError(
                    f"subject_column {subject_column!r} holds only {n_subjects} unique value(s) "
                    f"across {n} samples: group-safe folds are impossible because every fold "
                    "would contain that subject's samples. Drop the subject_column (samples are "
                    "then treated as independent) or fix the column.")
            groups = subj
    group_safe = groups is not None

    cov_used = resolve_covariates(covariates, meta)
    requested_cov = [str(c).strip() for c in (covariates or [])]
    missing_cov = [c for c in requested_cov
                   if c.lower() not in {str(r).strip().lower() for r in cov_used}]
    if missing_cov:
        raise ValueError(
            f"covariate(s) {missing_cov} not found in the metadata columns "
            f"{list(meta.columns)[:12]}; silently dropping a requested covariate would change "
            "the comparison, so the adjustment set must be explicit")
    C: Optional[np.ndarray] = None
    if cov_used:
        D, _ = design_matrix(meta.loc[:, cov_used], cov_used)
        C = np.asarray(D[:, 1:], float)                     # drop the intercept column

    folds, k = _build_folds(y, groups, n_splits, n_repeats, random_state)
    binary = len(classes) == 2
    for (_, _, tr, te) in folds:
        if np.unique(y[tr]).size < 2 or (binary and np.unique(y[te]).size < 2):
            raise ValueError(
                "a fold holds a single outcome class; group-safe folds need subjects that mix the "
                "outcome, or a smaller n_splits")
    if not group_safe and min_class < k:
        raise ValueError(f"the least frequent outcome class has only {min_class} sample(s); "
                         f"stratified {k}-fold needs at least that many per class -- reduce n_splits")

    from sklearn.decomposition import PCA
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import balanced_accuracy_score, roc_auc_score

    engine = ENGINE_LOGISTIC if model == "logistic" else ENGINE_RF

    def make_clf():
        if model == "logistic":
            return LogisticRegression(max_iter=2000, random_state=random_state)
        return RandomForestClassifier(n_estimators=400, random_state=random_state)

    def fold_score(y_te: np.ndarray, prob: np.ndarray) -> float:
        if binary:
            return float(roc_auc_score(y_te, prob[:, 1]))
        return float(balanced_accuracy_score(y_te, np.argmax(prob, axis=1)))

    n_cov = int(C.shape[1]) if C is not None else 0
    per_repeat = {s: [[] for _ in range(int(max(1, n_repeats)))] for s in strategies}
    feat_counts: Dict[str, List[int]] = {s: [] for s in strategies}
    micro_sel: List[int] = []
    met_sel: List[int] = []

    for (r, _, tr, te) in folds:
        y_tr, y_te = y[tr], y[te]
        A_tr, A_te, k_a = _fold_block(A, tr, te, y_tr, top_n_features)
        B_tr, B_te, k_b = _fold_block(B, tr, te, y_tr, top_n_features)
        micro_sel.append(int(k_a))
        met_sel.append(int(k_b))
        # equal-total-variance blocks for early / intermediate fusion
        A_eq_tr, A_eq_te = _equalise(A_tr, A_te)
        B_eq_tr, B_eq_te = _equalise(B_tr, B_te)
        omics_tr = np.hstack([A_eq_tr, B_eq_tr])
        omics_te = np.hstack([A_eq_te, B_eq_te])
        n_comp = int(max(1, min(int(latent_dim), omics_tr.shape[1], omics_tr.shape[0])))
        pca = PCA(n_components=n_comp, random_state=random_state).fit(omics_tr)
        I_tr, I_te = pca.transform(omics_tr), pca.transform(omics_te)
        M_tr = np.hstack([A_tr, C[tr]]) if C is not None else A_tr
        M_te = np.hstack([A_te, C[te]]) if C is not None else A_te
        T_tr = np.hstack([B_tr, C[tr]]) if C is not None else B_tr
        T_te = np.hstack([B_te, C[te]]) if C is not None else B_te
        E_tr = np.hstack([omics_tr, C[tr]]) if C is not None else omics_tr
        E_te = np.hstack([omics_te, C[te]]) if C is not None else omics_te
        if C is not None:
            I_tr, I_te = np.hstack([I_tr, C[tr]]), np.hstack([I_te, C[te]])
        blocks = {
            "single_microbiome": (M_tr, M_te, k_a + n_cov),
            "single_metabolome": (T_tr, T_te, k_b + n_cov),
            "early": (E_tr, E_te, k_a + k_b + n_cov),
            "intermediate": (I_tr, I_te, n_comp + n_cov),
        }
        probs: Dict[str, np.ndarray] = {}
        for s in strategies:
            if s == "late":
                continue
            bx_tr, bx_te, n_feat = blocks[s]
            clf = make_clf().fit(bx_tr, y_tr)
            p = np.asarray(clf.predict_proba(bx_te), float)
            probs[s] = p
            feat_counts[s].append(int(n_feat))
            per_repeat[s][r].append(fold_score(y_te, p))
        if "late" in strategies:
            # late fusion: the mean of the two single-omics probability vectors
            p_late = 0.5 * (probs["single_microbiome"] + probs["single_metabolome"])
            probs["late"] = p_late
            feat_counts["late"].append(int(k_a + k_b + n_cov))
            per_repeat["late"][r].append(fold_score(y_te, p_late))

    rep_scores = {s: np.asarray([float(np.mean(v)) if v else float("nan")
                                 for v in per_repeat[s]], float) for s in strategies}
    strategy_rows = []
    for s in strategies:
        arr = rep_scores[s][np.isfinite(rep_scores[s])]
        strategy_rows.append({
            "strategy": s,
            "score_mean": float(arr.mean()) if arr.size else float("nan"),
            "ci_low": float(np.percentile(arr, 2.5)) if arr.size else float("nan"),
            "ci_high": float(np.percentile(arr, 97.5)) if arr.size else float("nan"),
            "n_features": int(np.median(feat_counts[s])) if feat_counts[s] else 0,
        })
    strategy_table = pd.DataFrame(strategy_rows).set_index("strategy")
    means = {row["strategy"]: row["score_mean"] for row in strategy_rows}

    best_single = max(singles_present, key=lambda s: means[s])
    multi_names = [s for s in strategies if s in MULTI_STRATEGIES]
    comparison_rows = []
    for s in multi_names:
        diff = paired_difference(rep_scores[s], rep_scores[best_single], seed=random_state)
        improves = bool(np.isfinite(diff["pvalue"]) and diff["pvalue"] < 0.05 and diff["mean"] > 0)
        comparison_rows.append({
            "strategy": s,
            "difference_mean": diff["mean"], "ci_low": diff["ci_low"], "ci_high": diff["ci_high"],
            "pvalue": diff["pvalue"], "improves": improves,
            "verdict": (f"beats {best_single} (p = {diff['pvalue']:.3f})" if improves
                        else f"does not beat {best_single}"),
        })
    comparison_table = pd.DataFrame(comparison_rows).set_index("strategy")

    integration_improves = bool(any(r["improves"] for r in comparison_rows))
    best_strategy = max(strategies, key=lambda s: means[s])
    if multi_names:
        best_multi = max(multi_names, key=lambda s: means[s])
        diff = paired_difference(rep_scores[best_multi], rep_scores[best_single], seed=random_state)
        diff_mean, diff_p = diff["mean"], diff["pvalue"]
        diff_lo, diff_hi = diff["ci_low"], diff["ci_high"]
    else:
        best_multi = None
        diff_mean = diff_p = diff_lo = diff_hi = float("nan")

    stats = {
        "best_strategy": best_strategy,
        "best_strategy_score": float(means[best_strategy]),
        "best_single_omic": best_single,
        "best_single_omic_score": float(means[best_single]),
        "difference_vs_best_single": float(diff_mean),
        "difference_p": float(diff_p),
        "difference_ci_low": float(diff_lo),
        "difference_ci_high": float(diff_hi),
        "integration_improves": integration_improves,
        "metric": "ROC AUC" if binary else "balanced accuracy",
        "chance_level": 0.5 if binary else 1.0 / len(classes),
        "group_safe_folds": group_safe,
        "n_samples": int(n),
        "n_microbes": int(A.shape[1]),
        "n_metabolites": int(B.shape[1]),
        "n_classes": int(len(classes)),
        "n_splits": int(k),
        "n_repeats": int(max(1, n_repeats)),
        "n_folds": int(len(folds)),
        "n_subjects": int(len(set(groups.tolist()))) if group_safe else int(n),
        "n_features_microbiome": int(np.median(micro_sel)) if micro_sel else 0,
        "n_features_metabolome": int(np.median(met_sel)) if met_sel else 0,
    }

    # ── figure: scores per strategy with CI whiskers and the decisive control ──
    order = [s for s in ALLOWED_STRATEGIES if s in strategies]
    ys = [means[s] for s in order]
    err_hi = [max(0.0, dict((r["strategy"], r["ci_high"]) for r in strategy_rows)[s] - means[s])
              for s in order]
    err_lo = [max(0.0, means[s] - dict((r["strategy"], r["ci_low"]) for r in strategy_rows)[s])
              for s in order]
    colors = ["#2E86AB" if s in MULTI_STRATEGIES else "#C8C8C8" for s in order]
    fig = go.Figure(go.Bar(
        x=order, y=ys, marker_color=colors,
        error_y=dict(type="data", array=err_hi, arrayminus=err_lo, visible=True),
        hovertemplate="%{x}: %{y:.3f}<extra></extra>"))
    fig.add_shape(type="line", x0=-0.5, x1=len(order) - 0.5, y0=float(means[best_single]),
                  y1=float(means[best_single]), line=dict(dash="dash", color="#B33A3A"))
    fig.add_annotation(xref="paper", x=0.5, y=float(means[best_single]),
                       text=f"best single omic ({best_single})", showarrow=False,
                       yshift=14, font=dict(size=11, color="#B33A3A"))
    fig.update_layout(
        title=f"Integration strategies ({stats['metric']}, repeated {k}-fold x "
              f"{int(max(1, n_repeats))}; grey = single omics, blue = multi-omics)",
        xaxis_title="strategy", yaxis_title=stats["metric"],
        yaxis_range=[0, max(1.02, float(np.nanmax(ys)) + 0.05)],
        template="plotly_white", width=720, height=500)

    fold_records = []
    samples = list(al["samples"])
    subj_out = groups if groups is not None else np.asarray(samples, dtype=object)
    for (r, fi, tr, te) in folds:
        for i in te:
            fold_records.append({"sample_id": str(samples[i]), "label": str(labels[i]),
                                 "subject": str(subj_out[i]), "repeat": int(r), "fold": int(fi)})
    fold_table = pd.DataFrame(fold_records)

    # ── report text ──
    metric = stats["metric"]
    report_text = [
        f"Integration strategy comparison: {metric} over {stats['n_folds']} held-out folds "
        f"(repeated {k}-fold x {int(max(1, n_repeats))}) for {', '.join(order)}; every strategy uses "
        "the SAME folds and all feature selection happens inside each training fold (top "
        f"{int(top_n_features)} features per layer by in-fold f_classif; CLR microbiome / log "
        "metabolome).",
        "The decisive control is the best single-omics model, not chance: a multi-omics strategy "
        "counts as an improvement ONLY when the paired bootstrap over the per-repeat mean scores of "
        "the SAME folds gives a positive mean difference AND p < 0.05 (statistics['integration_improves']).",
    ]
    if integration_improves and best_multi is not None:
        report_text.append(
            f"{best_multi} wins: it scores {means[best_multi]:.3f} and beats the best single-omics "
            f"model ({best_single}, {means[best_single]:.3f}) by {diff_mean:+.3f} "
            f"(95% CI {diff_lo:+.3f} to {diff_hi:+.3f}, p = {diff_p:.3f}).")
    else:
        overall = best_multi if best_multi is not None else best_strategy
        report_text.append(
            f"The best strategy overall is {overall} ({means[overall]:.3f}), but combining the omics "
            f"does not beat the best single-omics model ({best_single}, {means[best_single]:.3f}) on "
            "these samples -- adding the second layer buys nothing here.")
    report_text.append(
        f"With {n} samples and hundreds of features, even leak-free estimates are noisy and "
        "high-dimensional overfitting is the default failure mode; differences smaller than the "
        "confidence intervals are no differences at all.")
    fold_note = (f"fold-safe by {subject_column} ({stats['n_subjects']} subjects)"
                 if group_safe else "stratified by outcome (samples treated as independent)")
    extras = [f"Engine: {engine}; folds are {fold_note}."]
    if cov_used:
        extras.append(f"Covariate columns {cov_used} are appended to every strategy's feature set "
                      "(one-hot / median encoding fitted on the full cohort, not per fold).")
    if al.get("link_by"):
        extras.append(f"Samples paired across layers by design key {al['link_by']} "
                      f"({al['n_by_design']} pairs; {al['n_ambiguous']} ambiguous, dropped).")
    if n_dropped_labels:
        extras.append(f"{n_dropped_labels} sample(s) without a {group_column} label were dropped.")
    report_text.extend(extras[:2])                          # keep report_text within 6 strings

    strategy_named = strategy_table.reset_index()
    sig_rows = top_table(strategy_named.set_index("strategy"), n=10)
    out = {
        "method": "integration strategy comparison: single-omics vs early / late / intermediate fusion",
        "module": "integration_strategy",
        "engine": engine,
        "provenance": engine_record(engine, FIDELITY_STYLE, REFERENCE,
                                    "Repeated CV comparison of fusion strategies with the best "
                                    "single-omics model as the decisive control."),
        "parameters": {
            "group_column": group_column, "covariates": list(cov_used),
            "subject_column": subject_column, "strategies": list(order), "model": model,
            "n_splits": int(n_splits), "n_repeats": int(n_repeats), "latent_dim": int(latent_dim),
            "top_n_features": int(top_n_features), "random_state": int(random_state),
            "link_by": list(al.get("link_by") or []),
        },
        "n_samples": int(n),
        "statistics": stats,
        "strategy_table": strategy_table,
        "comparison_table": comparison_table,
        "fold_table": fold_table,
        "report_table": {"title": "Strategy scores (repeated cross-validation, held-out folds)",
                         "rows": sig_rows},
        "significant_features": sig_rows,
        "n_significant": int(len(strategy_rows)),
        "plot_data": fig.to_dict(),
        "report_text": report_text,
        "alignment": {k2: v for k2, v in al.items() if k2.startswith("n_") or k2 == "link_by"},
    }
    frames = {k2: v for k2, v in out.items() if isinstance(v, pd.DataFrame)}
    out = sanitize_json({k2: v for k2, v in out.items() if k2 not in frames})
    out.update(frames)
    return out
