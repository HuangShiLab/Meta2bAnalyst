"""
Meta2bAnalyst - Layer association: which omic carries the disease signal?
=========================================================================
Step 3 of Meta2bAnalyst's eight-step multi-omics protocol, which follows a
Chinese reading guide to Muller, Bamberger & Borenstein (Nat. Microbiol. 2026,
11:1153-1167): *compare the layers before integrating them*.  (The review
organises its methods by research question and defines no step-wise protocol;
it is cited here only for the question this step serves.)  For every layer,
three read-outs of the association with the grouping are computed on the
shared samples:

(a) PERMANOVA R² and permutation p of the grouping on the layer's ecological
    distance (scikit-bio; microbiome: Bray-Curtis on TSS-closed abundances,
    metabolome: Euclidean on log-transformed, z-scored intensities);
(b) the number of differential features at BH-FDR < 0.05 (Welch t-test for
    two groups, one-way ANOVA F-test for more), on the transformed values;
(c) a single-omics predictive model under repeated stratified K-fold CV with
    every learning step inside the fold (zero-variance drop, ANOVA
    ``SelectKBest`` capped at ``top_n_features``, standardisation, logistic
    regression or random forest).  ROC AUC for two groups, balanced accuracy
    for more.

The layer with the lowest PERMANOVA p (ties broken by the higher CV score) is
reported as ``most_informative_layer``; the best cross-validated single-omics
score is the baseline that every later integration model must beat.  When no
layer is significant the result says so instead of dressing the ranking up as
a finding (``signal_detected`` = False).

Repeated subjects: when ``subject_column`` is supplied and subjects repeat,
the differential counts and the classifier use only the FIRST sample per
subject (samples sorted by ID) to avoid pseudo-replication, while PERMANOVA
uses all shared samples with permutations that respect the subject (a factor
constant within subjects is tested by permuting whole subjects, a factor that
varies within subjects by permuting within each subject), so its p-value does
not treat repeated samples as independent.  No mixed model is fitted.

Covariates, when supplied, are residualised out of the transformed features
before the differential tests and the classifier (numeric design matrix from
the metadata columns, shared helper convention); PERMANOVA is not
covariate-adjusted and the report says so.

References
----------
- Muller, Bamberger & Borenstein 2026, Nat. Microbiol. 11:1153-1167, the review
  whose "which omic is most associated with a phenotype" question this step
  serves (it defines no step-wise protocol; doi:10.1038/s41564-026-02328-0)
- Anderson 2001, Austral Ecology 26:32-46 (PERMANOVA; doi:10.1111/j.1442-9993.2001.01070.pp.x)
"""
from __future__ import annotations

import logging
import warnings
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from scipy.spatial.distance import pdist, squareform
from scipy.stats import f as fdist
from scipy.stats import ttest_ind

from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_selection import SelectKBest, f_classif
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score, roc_auc_score
from sklearn.preprocessing import StandardScaler

from app.services.deterministic import one_openmp_thread
from app.services.multiomics_common import (
    FIDELITY_PUBLISHED,
    align_layers,
    bh_fdr,
    check_orientation,
    close_rows,
    clr_transform,
    design_matrix,
    engine_record,
    fill_feature_mean,
    prepare_metabolome,
    repeated_cv_scores,
    resolve_covariates,
    residualise,
    sanitize_json,
    top_table,
)
from app.services.study_design import factor_level

logger = logging.getLogger(__name__)

warnings.filterwarnings("ignore", category=RuntimeWarning)

ENGINE = "layer-association-python"
REFERENCE = (
    "Muller, Bamberger & Borenstein 2026, Nat. Microbiol. 11:1153-1167, the review whose "
    "'which omic is most associated with a phenotype' question this step serves (it defines "
    "no step-wise protocol; doi:10.1038/s41564-026-02328-0); "
    "Anderson 2001, Austral Ecology 26:32-46 (PERMANOVA; doi:10.1111/j.1442-9993.2001.01070.pp.x)"
)
PROVENANCE_NOTE = (
    "PERMANOVA via scikit-bio.stats.distance.permanova (Anderson 2001), differential tests via SciPy "
    "(Welch t-test / one-way ANOVA) with Benjamini-Hochberg FDR, predictive baseline via "
    "scikit-learn repeated stratified CV (LogisticRegression / RandomForestClassifier); "
    "pipeline composition follows Meta2bAnalyst's eight-step protocol, step 3 (it follows a "
    "Chinese reading guide to Muller, Bamberger & Borenstein 2026)"
)

LAYER_COLORS = {"microbiome": "#2E86AB", "metabolome": "#A23B72"}


def _as_int(value: Any, name: str) -> int:
    """Coerce a numeric parameter that an LLM agent may pass as a string ('50')."""
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be an integer, got {value!r}")


def _as_column_list(value: Optional[Sequence[str]], name: str) -> Optional[List[str]]:
    """Accept a comma-separated string ('age,batch') as a column-name list."""
    if value is None:
        return None
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return list(value)


# ──────────────────────────────────────────────────────────────────────────────
# Layer preparation: one transformed feature table + one distance matrix per layer
# ──────────────────────────────────────────────────────────────────────────────

def _prepare_microbiome(X: pd.DataFrame) -> Tuple[pd.DataFrame, np.ndarray, int]:
    """CLR-transformed table (samples x features) and Bray-Curtis distance matrix.

    ``clr_transform`` closes each sample to proportions internally, so passing
    the raw abundance table is equivalent to closing to TSS first.  Samples
    with zero total abundance cannot enter a CLR (they come back all-NaN) and
    are dropped here; the count is returned so the caller can report it.
    """
    vals = X.to_numpy(dtype=float)
    if (vals < 0).any():
        raise ValueError(
            "the microbiome table holds negative values; CLR and Bray-Curtis need "
            "non-negative abundances (counts or relative abundance)")
    tot = X.sum(axis=1)
    n_empty = int((tot <= 0).sum())
    if n_empty:
        X = X.loc[tot > 0]
    if X.shape[0] < 3:
        raise ValueError(
            f"only {X.shape[0]} microbiome sample(s) have a non-zero total abundance; "
            "at least 3 are needed")
    clr = fill_feature_mean(clr_transform(X))
    tss = close_rows(X).fillna(0.0)
    dm = squareform(pdist(tss.to_numpy(dtype=float), metric="braycurtis"))
    if not np.isfinite(dm).all():
        raise ValueError("the Bray-Curtis distance matrix is not finite")
    return clr, dm, n_empty


def _prepare_metabolome(Y: pd.DataFrame) -> Tuple[pd.DataFrame, np.ndarray, int]:
    """log-transformed table (samples x features) and Euclidean distance matrix
    on the z-scored log intensities (the metabolome convention of this platform)."""
    Yt = prepare_metabolome(Y, transform="log")   # raises on negative intensities
    var = Yt.var(axis=0, ddof=0)
    n_const = int((var <= 0).sum())
    if n_const:
        Yt = Yt.loc[:, var > 0]
    if Yt.shape[1] == 0:
        raise ValueError("every metabolite is constant across the shared samples; no metabolome signal to test")
    Yt = fill_feature_mean(Yt)
    sd = Yt.std(axis=0, ddof=0)
    Z = ((Yt - Yt.mean(axis=0)) / sd.where(sd > 0)).fillna(0.0)
    dm = squareform(pdist(Z.to_numpy(dtype=float), metric="euclidean"))
    if not np.isfinite(dm).all():
        raise ValueError("the metabolome Euclidean distance matrix is not finite")
    return Yt, dm, n_const


# ──────────────────────────────────────────────────────────────────────────────
# The three per-layer read-outs
# ──────────────────────────────────────────────────────────────────────────────

def _permanova_repeated(
    dm: np.ndarray, labels: Sequence[str], subjects: Sequence[str], n_permutations: int, seed: int,
) -> Dict[str, Any]:
    """PERMANOVA whose permutations respect the subjects.

    ``AnalysisEngine.permanova`` with ``subject_var``: a factor constant
    within subjects (case/control) is tested by permuting whole subjects, a
    factor that varies within subjects (visit) by permuting within each
    subject.  Free permutation of repeated samples treats them as independent
    and can overstate significance.
    """
    import pandas as pd

    from app.services.analysis_engine import AnalysisEngine

    dm = np.asarray(dm, dtype=float)
    if not np.isfinite(dm).all():
        raise ValueError("the distance matrix holds NaN/inf; PERMANOVA cannot run")
    ids = [str(i) for i in range(dm.shape[0])]
    frame = pd.DataFrame(dm, index=ids, columns=ids)
    meta = pd.DataFrame({"__group__": [str(v) for v in labels],
                         "__subject__": [str(v) for v in subjects]}, index=ids)
    try:
        res = AnalysisEngine().permanova(
            frame, meta, "__group__", n_permutations=int(n_permutations), random_seed=int(seed),
            subject_var="__subject__")
    except Exception as e:
        raise ValueError(f"PERMANOVA failed: {e}") from e
    r2, p = float(res["r_squared"]), float(res["pvalue"])
    if not (np.isfinite(r2) and np.isfinite(p)):
        raise ValueError(
            "PERMANOVA produced a non-finite result: the layer's distance matrix is "
            "degenerate (e.g. all samples identical, so all distances are zero) and the "
            "test is undefined")
    return {"r2": r2, "p": p, "scheme": str(res.get("permutation_scheme") or "unknown"),
            "warnings": [str(w) for w in (res.get("warnings") or [])]}


def _permanova(dm: np.ndarray, labels: Sequence[str], n_permutations: int, seed: int) -> Tuple[float, float]:
    """PERMANOVA R² and p via scikit-bio (free permutation of sample labels)."""
    from skbio import DistanceMatrix
    from skbio.stats.distance import permanova as skbio_permanova

    dm = np.asarray(dm, dtype=float)
    if not np.isfinite(dm).all():
        raise ValueError("the distance matrix holds NaN/inf; PERMANOVA cannot run")
    try:
        with one_openmp_thread():                           # same bits on every run
            res = skbio_permanova(
                DistanceMatrix(np.ascontiguousarray(dm), ids=[str(i) for i in range(dm.shape[0])]),
                list(labels), permutations=int(n_permutations), seed=seed,
            )
    except Exception as e:
        raise ValueError(f"PERMANOVA failed: {e}") from e
    p = float(res["p-value"])
    if "R2" in res.index:
        r2 = float(res["R2"])
    else:
        # scikit-bio >= 0.7 stopped reporting R²; derive it from the pseudo-F:
        # F = (SS_b/(k-1)) / (SS_w/(n-k))  =>  R² = F(k-1) / (F(k-1) + n - k)
        # (verified against SS_within / SS_total recomputed from the distance matrix)
        f_stat = float(res["test statistic"])
        n = int(res["sample size"])
        k = int(res["number of groups"])
        if not np.isfinite(f_stat):
            # skbio returns pseudo-F=nan WITH a p-value when all distances are zero
            # (e.g. identical samples) - that p is meaningless, so fail loudly
            raise ValueError(
                "PERMANOVA produced a non-finite pseudo-F: the layer's distance matrix is "
                "degenerate (e.g. all samples identical, so all distances are zero) and the "
                "test is undefined")
        r2 = 0.0 if f_stat <= 0 else float(f_stat * (k - 1) / (f_stat * (k - 1) + n - k))
    return r2, p


def _anova_f_p(F: np.ndarray, masks: List[np.ndarray]) -> np.ndarray:
    """Vectorised one-way ANOVA F-test p-values, one per feature (column of F)."""
    n, k = F.shape[0], len(masks)
    counts = np.array([float(m.sum()) for m in masks])
    means = np.stack([F[m].mean(axis=0) for m in masks])          # k x features
    grand = F.mean(axis=0)
    ssb = (counts[:, None] * (means - grand[None, :]) ** 2).sum(axis=0)
    ssw = np.zeros(F.shape[1])
    for i, m in enumerate(masks):
        ssw += ((F[m] - means[i]) ** 2).sum(axis=0)
    dfb, dfw = k - 1, n - k
    if dfw <= 0:
        return np.full(F.shape[1], np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        f_stat = (ssb / dfb) / (ssw / dfw)
    p = fdist.sf(f_stat, dfb, dfw)
    return np.nan_to_num(p, nan=1.0, posinf=0.0)


def _differential_count(F: np.ndarray, y: np.ndarray) -> int:
    """Number of features at BH-FDR < 0.05 (Welch t-test, or ANOVA F for >2 groups)."""
    classes = np.unique(y)
    if len(classes) == 2:
        m0, m1 = y == classes[0], y == classes[1]
        p = np.asarray(ttest_ind(F[m0], F[m1], axis=0, equal_var=False).pvalue, float)
    else:
        p = _anova_f_p(F, [y == c for c in classes])
    q = bh_fdr(p)
    return int((q < 0.05).sum())


def _cv_layer(
    F: np.ndarray,
    y: np.ndarray,
    n_classes: int,
    model: str,
    top_n_features: int,
    n_splits: int,
    n_repeats: int,
    seed: int,
    groups: Optional[np.ndarray] = None,
) -> Dict[str, Any]:
    """Repeated stratified K-fold CV of a single-omics classifier; all learning
    (variance filter, feature selection, scaling, the model) happens in-fold.

    With ``groups`` (subject IDs) whole subjects move between folds, so the
    model is scored on subjects it has never seen."""
    counts = np.bincount(y)
    min_class = int(counts[counts > 0].min())
    if min_class < 2:
        raise ValueError(
            "at least one group has fewer than 2 usable samples; the predictive "
            "model cannot be cross-validated")
    k_fold = int(max(2, min(n_splits, min_class)))
    if groups is not None:
        n_groups = int(len(np.unique(groups)))
        if n_groups < 4:
            raise ValueError(
                f"only {n_groups} subject(s) are available; holding out whole subjects in a "
                "cross-validation needs at least 4")
        k_fold = min(k_fold, n_groups // 2)

    def fit_predict(tr: np.ndarray, te: np.ndarray) -> np.ndarray:
        Xtr, Xte = F[tr], F[te]
        ytr = y[tr]
        sd = Xtr.std(axis=0)
        keep = sd > 0                                   # in-fold variance filter
        Xtr, Xte = Xtr[:, keep], Xte[:, keep]
        if Xtr.shape[1] == 0:                           # nothing varies in this fold
            if n_classes == 2:
                return np.full(len(te), 0.5)
            return np.full(len(te), float(ytr[0]))
        k = int(min(max(1, top_n_features), Xtr.shape[1]))
        sel = SelectKBest(f_classif, k=k).fit(Xtr, ytr)  # in-fold feature selection
        Xtr, Xte = sel.transform(Xtr), sel.transform(Xte)
        sc = StandardScaler().fit(Xtr)                   # in-fold scaling
        Xtr, Xte = sc.transform(Xtr), sc.transform(Xte)
        if model == "rf":
            clf = RandomForestClassifier(n_estimators=300, random_state=seed)
        else:
            clf = LogisticRegression(max_iter=1000)
        clf.fit(Xtr, ytr)
        if n_classes == 2:
            proba = clf.predict_proba(Xte)
            pos = int(np.where(clf.classes_ == 1)[0][0])
            return proba[:, pos]
        return clf.predict(Xte).astype(float)

    def score(y_te: np.ndarray, pred: np.ndarray) -> float:
        if n_classes == 2:
            return float(roc_auc_score(y_te, pred))
        return float(balanced_accuracy_score(y_te, pred))

    return repeated_cv_scores(
        F, y, fit_predict, n_splits=k_fold, n_repeats=n_repeats, seed=seed, score=score,
        groups=groups,
    )


# ──────────────────────────────────────────────────────────────────────────────
# Plot
# ──────────────────────────────────────────────────────────────────────────────

def _plot_layers(rows: List[Dict[str, Any]]) -> go.Figure:
    """Grouped bar chart: PERMANOVA R² (p annotated) and CV score (CI whiskers)."""
    layers = [str(r["layer"]) for r in rows]
    colors = [LAYER_COLORS.get(name, "#7A9CC6") for name in layers]
    fig = make_subplots(rows=1, cols=2, subplot_titles=(
        "PERMANOVA R² per layer (p annotated)",
        f"Cross-validated score per layer ({rows[0]['cv_metric']}, 95% CI)"))
    fig.add_trace(go.Bar(
        x=layers, y=[float(r["permanova_r2"]) for r in rows],
        marker_color=colors, showlegend=False,
        text=[f"R²={float(r['permanova_r2']):.3f}<br>p={float(r['permanova_p']):.3f}" for r in rows],
        textposition="outside", cliponaxis=False,
        hovertemplate="<b>%{x}</b><br>R² = %{y:.3f}<extra></extra>",
    ), 1, 1)
    means = [float(r["cv_score_mean"]) for r in rows]
    lows = [float(r["cv_score_ci_low"]) for r in rows]
    highs = [float(r["cv_score_ci_high"]) for r in rows]
    fig.add_trace(go.Bar(
        x=layers, y=means, marker_color=colors, showlegend=False,
        error_y=dict(type="data",
                     array=[max(0.0, h - m) for h, m in zip(highs, means)],
                     arrayminus=[max(0.0, m - lo) for m, lo in zip(means, lows)]),
        text=[f"{m:.3f}" for m in means], textposition="outside", cliponaxis=False,
        hovertemplate="<b>%{x}</b><br>CV score = %{y:.3f}<extra></extra>",
    ), 1, 2)
    r2_top = max(float(r["permanova_r2"]) for r in rows)
    fig.update_layout(
        template="plotly_white", showlegend=False, height=480, width=940,
        title="Which omic layer is most associated with the grouping?",
        yaxis1_range=[0, max(0.1, r2_top) * 1.45],
        yaxis2_range=[0, max(0.6, max(highs)) * 1.45],
        yaxis1_title="PERMANOVA R²", yaxis2_title="CV score",
    )
    return fig


def _plot_differential(rows: List[Dict[str, Any]]) -> go.Figure:
    layers = [str(r["layer"]) for r in rows]
    colors = [LAYER_COLORS.get(name, "#7A9CC6") for name in layers]
    fig = go.Figure(go.Bar(
        x=layers, y=[int(r["n_differential_features"]) for r in rows],
        marker_color=colors, showlegend=False,
        hovertemplate="<b>%{x}</b><br>%{y} differential features (BH-FDR < 0.05)<extra></extra>",
    ))
    fig.update_layout(
        template="plotly_white", height=440, width=560,
        title="Differential features per layer (BH-FDR < 0.05)",
        yaxis_title="features",
    )
    return fig


# ──────────────────────────────────────────────────────────────────────────────
# Main entry point
# ──────────────────────────────────────────────────────────────────────────────

def run_layer_association(
    df: pd.DataFrame,
    df2: Optional[pd.DataFrame] = None,
    metadata_df: Optional[pd.DataFrame] = None,
    group_column: Optional[str] = None,
    covariates: Optional[Sequence[str]] = None,
    subject_column: Optional[str] = None,
    n_permutations: int = 999,
    n_splits: int = 5,
    n_repeats: int = 5,
    model: str = "logistic",
    top_n_features: int = 50,
    random_state: int = 42,
    link_by: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Compare the microbiome and (optionally) metabolome layers on their
    association with a grouping, before any integration (eight-step protocol, step 3).

    Args:
        df, df2: microbiome / metabolome tables, FEATURES x SAMPLES exactly as
            sessions store them (index = feature names, columns = sample IDs).
            ``df2`` may be None: only the microbiome layer is analysed then and
            the result says no cross-layer comparison was possible.
        metadata_df: samples x variables with sample IDs as index (required).
        group_column: metadata column defining the groups to compare (required).
        covariates: metadata columns residualised out of the transformed
            features before the differential tests and the classifier
            (PERMANOVA is not covariate-adjusted; the report says so).
        subject_column: metadata column identifying subjects; when subjects
            repeat, the differential tests and the classifier use the first
            sample per subject (samples sorted by ID) while PERMANOVA uses all
            shared samples.
        n_permutations: PERMANOVA permutations.
        n_splits, n_repeats: repeated stratified K-fold CV settings.
        model: 'logistic' (default) or 'rf' (random forest, 300 trees).
        top_n_features: cap for the in-fold ANOVA feature selection.
        random_state: seed for PERMANOVA, the CV folds and the random forest.
        link_by: metadata columns forming the design key when the layers name
            the same sample differently (see multiomics_common.align_layers).

    Returns:
        JSON-safe dict with the per-layer table, ``most_informative_layer``,
        the best single-omics CV baseline, statistics, plots and report text.
    """
    # ── validation ────────────────────────────────────────────────────────────
    if df is None or df.size == 0:
        raise ValueError("a microbiome feature table (features x samples) is required")
    if metadata_df is None or metadata_df.size == 0:
        raise ValueError(
            "layer_association needs sample metadata with the grouping column; "
            "metadata_df is missing")
    if not group_column:
        raise ValueError(
            "group_column is required: pass the metadata column that defines the "
            "groups to compare (e.g. 'disease')")
    model = str(model).strip().lower()
    if model not in ("logistic", "rf"):
        raise ValueError(f"model must be 'logistic' or 'rf', got {model!r}")
    n_permutations = _as_int(n_permutations, "n_permutations")
    if n_permutations < 1:
        raise ValueError("n_permutations must be >= 1")
    n_splits, n_repeats = _as_int(n_splits, "n_splits"), _as_int(n_repeats, "n_repeats")
    if n_splits < 2 or n_repeats < 1:
        raise ValueError("n_splits must be >= 2 and n_repeats >= 1")
    top_n_features = max(1, _as_int(top_n_features, "top_n_features"))
    random_state = _as_int(random_state, "random_state")
    covariates = _as_column_list(covariates, "covariates")
    link_by = _as_column_list(link_by, "link_by")

    col_lookup = {str(c).strip().lower(): c for c in metadata_df.columns}
    gcol = col_lookup.get(str(group_column).strip().lower())
    if gcol is None:
        raise ValueError(
            f"group_column {group_column!r} was not found in the metadata columns "
            f"{list(metadata_df.columns)}")
    scol: Optional[str] = None
    if subject_column:
        scol = col_lookup.get(str(subject_column).strip().lower())
        if scol is None:
            raise ValueError(
                f"subject_column {subject_column!r} was not found in the metadata "
                f"columns {list(metadata_df.columns)}")

    # a transposed table (samples x features) would otherwise be silently
    # re-labelled with feature names and analysed as if they were samples
    check_orientation(df, metadata_df, "microbiome")
    if df2 is not None:
        check_orientation(df2, metadata_df, "metabolome")

    # ── alignment ─────────────────────────────────────────────────────────────
    al = align_layers(df, df2, metadata_df, link_by=link_by, with_metadata=True)
    X, Y, meta = al["X"], al["Y"], al["meta"]
    n_no_meta = int(al.get("n_without_metadata", 0) or 0)

    # samples without a group value cannot enter any statistic
    ok = meta[gcol].notna().to_numpy()
    n_no_group = int((~ok).sum())
    if n_no_group:
        X = X.iloc[ok]
        if Y is not None:
            Y = Y.iloc[ok]
        meta = meta.iloc[ok]
        logger.info("layer_association: dropped %d sample(s) with missing group", n_no_group)

    sample_ids = [str(s) for s in X.index]
    n = len(sample_ids)
    if n < 3:
        raise ValueError(f"only {n} sample(s) carry both a group value and usable data; at least 3 are needed")

    labels = [str(v) for v in meta[gcol]]
    classes = sorted(set(labels))
    n_classes = len(classes)
    if n_classes < 2:
        raise ValueError(
            f"the grouping column {gcol!r} has a single value ({classes[0]!r}); "
            "at least two groups are needed")
    class_counts = {c: labels.count(c) for c in classes}
    tiny = {c: cnt for c, cnt in class_counts.items() if cnt < 2}
    if tiny:
        raise ValueError(
            f"each group needs at least 2 samples for PERMANOVA; {tiny} ha"
            f"{'ve' if len(tiny) > 1 else 's'} fewer")
    code_of = {s: classes.index(v) for s, v in zip(sample_ids, labels)}
    label_of = dict(zip(sample_ids, labels))
    y_all = np.array([code_of[s] for s in sample_ids], dtype=int)

    # ── repeated subjects ──────────────────────────────────────────────────────
    # PERMANOVA keeps every sample but permutes by subject (below).  The classifier
    # must not see a subject in both training and test: a between-subject factor
    # (case/control) is modelled on the first sample per subject (sorted by ID); a
    # factor that changes within subjects (visit) keeps all samples and holds out
    # whole subjects in every fold.
    subjects_repeated = False
    n_subjects: Optional[int] = None
    factor_scope: Optional[str] = None
    model_ids = list(sample_ids)
    model_groups: Optional[np.ndarray] = None
    subject_of: Dict[str, str] = {}
    if scol is not None:
        subj = np.asarray(meta[scol].astype(str), dtype=object)
        subject_of = dict(zip(sample_ids, subj.tolist()))
        n_subjects = int(len(set(subj.tolist())))
        subjects_repeated = n_subjects < n
        if subjects_repeated:
            factor_scope = factor_level(pd.DataFrame({"s": subj, "g": labels}), "g", "s")
            if factor_scope == "between_subject":
                order = sorted(range(n), key=lambda i: sample_ids[i])
                seen: set = set()
                first: List[int] = []
                for i in order:
                    if subj[i] not in seen:
                        seen.add(subj[i])
                        first.append(i)
                model_ids = [sample_ids[i] for i in sorted(first)]
            else:
                model_ids = list(sample_ids)
                model_groups = np.asarray([subject_of[s] for s in model_ids], dtype=object)

    # ── covariates (differential tests + classifier only; see module docstring)
    cov_cols = resolve_covariates(covariates, meta)
    if covariates and not cov_cols:
        raise ValueError(
            f"none of the requested covariates {list(covariates)} was found in the "
            f"metadata columns {list(meta.columns)}")

    # ── per-layer preparation ─────────────────────────────────────────────────
    # when the layers name the same sample differently (link_by), layer-2 sample
    # IDs are mapped to layer-1 IDs: every downstream key (labels, subjects,
    # covariates) lives on the layer-1 naming
    s2map: Optional[Dict[str, str]] = None
    rev_map: Optional[Dict[str, str]] = None
    if Y is not None:
        s2map = dict(zip(al["samples"], al.get("samples_layer2") or al["samples"]))
        rev_map = {v: k for k, v in s2map.items()}
    layers: Dict[str, Dict[str, Any]] = {}
    micro_F, micro_dm, n_empty = _prepare_microbiome(X)
    layers["microbiome"] = {
        "F_all": micro_F, "dm": micro_dm,
        "sample_ids": [str(s) for s in micro_F.index],
        "n_features": int(micro_F.shape[1]),
        "n_features_dropped": 0, "n_zero_total_samples": int(n_empty),
    }
    if Y is not None:
        metab_F, metab_dm, n_const = _prepare_metabolome(Y)
        layers["metabolome"] = {
            "F_all": metab_F, "dm": metab_dm,
            "sample_ids": [str(s) for s in metab_F.index],
            "n_features": int(metab_F.shape[1]), "n_features_dropped": int(n_const),
            "n_zero_total_samples": 0,
        }

    # ── per-layer analysis ────────────────────────────────────────────────────
    rows: List[Dict[str, Any]] = []
    cv_metric = "roc_auc" if n_classes == 2 else "balanced_accuracy"
    for name, lay in layers.items():
        F_all = lay["F_all"]
        fwd = s2map if name == "metabolome" else None
        back = rev_map if name == "metabolome" else None
        present, present_l1 = [], []
        for s1 in model_ids:
            sid = fwd[s1] if fwd else s1
            if sid in F_all.index:
                present.append(sid)
                present_l1.append(s1)
        n_dropped_here = len(model_ids) - len(present)      # model samples this layer lost
        if len(present) < 4:
            raise ValueError(
                f"the {name} layer has only {len(present)} usable sample(s) for the "
                "predictive model (after subject de-duplication and data cleaning); "
                "at least 4 are needed")
        Fm = F_all.loc[present]
        ym = np.array([code_of[s1] for s1 in present_l1], dtype=int)
        if cov_cols:
            D, _ = design_matrix(meta.loc[present_l1], cov_cols)
            Fv = residualise(Fm.to_numpy(dtype=float), D)
        else:
            Fv = Fm.to_numpy(dtype=float)
        n_diff = _differential_count(Fv, ym)
        cv_groups = (np.asarray([subject_of[s1] for s1 in present_l1], dtype=object)
                     if model_groups is not None else None)
        cv = _cv_layer(Fv, ym, n_classes, model, top_n_features, n_splits, n_repeats, random_state,
                       groups=cv_groups)
        labels_layer = [label_of[(back[sid] if back else sid)] for sid in lay["sample_ids"]]
        scheme, p_warnings = "free", []
        if subjects_repeated:
            # keep the design: permutations respect the subject (between- or
            # within-subject scheme chosen from the data)
            subjects_layer = [subject_of[(back[sid] if back else sid)] for sid in lay["sample_ids"]]
            rep = _permanova_repeated(lay["dm"], labels_layer, subjects_layer, n_permutations,
                                      random_state)
            r2, p, scheme, p_warnings = rep["r2"], rep["p"], rep["scheme"], rep["warnings"]
        else:
            r2, p = _permanova(lay["dm"], labels_layer, n_permutations, random_state)
        rows.append({
            "layer": name,
            "n_features": lay["n_features"],
            "permanova_r2": float(r2),
            "permanova_p": float(p),
            "permanova_scheme": scheme,
            "permanova_warnings": list(p_warnings),
            "n_differential_features": int(n_diff),
            "cv_score_mean": float(cv["mean"]),
            "cv_score_ci_low": float(cv["ci_low"]),
            "cv_score_ci_high": float(cv["ci_high"]),
            "cv_metric": cv_metric,
            "cv_n_splits": int(cv["n_splits"]),
            "n_samples_permanova": int(len(lay["sample_ids"])),
            "n_samples_used": int(len(present)),
            "n_samples_dropped": int(n_dropped_here),
            "n_features_dropped": int(lay["n_features_dropped"]),
        })

    # ── verdicts ──────────────────────────────────────────────────────────────
    by_layer = {str(r["layer"]): r for r in rows}
    min_p = min(float(r["permanova_p"]) for r in rows)
    tied = [r for r in rows if float(r["permanova_p"]) == min_p]
    most = max(tied, key=lambda r: float(r["cv_score_mean"]))
    best = max(rows, key=lambda r: float(r["cv_score_mean"]))
    signal_detected = bool(min_p < 0.05)
    n_sig_layers = sum(1 for r in rows if float(r["permanova_p"]) < 0.05)

    stats: Dict[str, Any] = {
        "n_samples": int(n),
        "n_samples_used_model": int(min(r["n_samples_used"] for r in rows)),
        "n_groups": int(n_classes),
        "group_column": str(gcol),
        "most_informative_layer": str(most["layer"]),
        "most_informative_permanova_r2": float(most["permanova_r2"]),
        "most_informative_permanova_p": float(most["permanova_p"]),
        "best_single_omic_layer": str(best["layer"]),
        "best_single_omic_cv_score": float(best["cv_score_mean"]),
        "best_single_omic_ci_low": float(best["cv_score_ci_low"]),
        "best_single_omic_ci_high": float(best["cv_score_ci_high"]),
        "cv_metric": cv_metric,
        "signal_detected": signal_detected,
        "n_significant_layers": int(n_sig_layers),
        "n_subjects": n_subjects,
        "subjects_repeated": bool(subjects_repeated),
        "permanova_permutation": "subject-restricted" if subjects_repeated else "free",
        "factor_scope": factor_scope,
        "model_cv": ("subjects held out" if model_groups is not None
                     else "first sample per subject" if subjects_repeated else "all samples"),
        "microbiome_permanova_r2": float(by_layer["microbiome"]["permanova_r2"]) if "microbiome" in by_layer else None,
        "microbiome_permanova_p": float(by_layer["microbiome"]["permanova_p"]) if "microbiome" in by_layer else None,
        "microbiome_cv_score_mean": float(by_layer["microbiome"]["cv_score_mean"]) if "microbiome" in by_layer else None,
        "metabolome_permanova_r2": float(by_layer["metabolome"]["permanova_r2"]) if "metabolome" in by_layer else None,
        "metabolome_permanova_p": float(by_layer["metabolome"]["permanova_p"]) if "metabolome" in by_layer else None,
        "metabolome_cv_score_mean": float(by_layer["metabolome"]["cv_score_mean"]) if "metabolome" in by_layer else None,
        "n_differential_microbiome": int(by_layer["microbiome"]["n_differential_features"]) if "microbiome" in by_layer else None,
        "n_differential_metabolome": int(by_layer["metabolome"]["n_differential_features"]) if "metabolome" in by_layer else None,
    }

    # ── report ────────────────────────────────────────────────────────────────
    group_desc = ", ".join(f"{c} n={cnt}" for c, cnt in class_counts.items())
    layer_names = " and ".join(rows_l["layer"] for rows_l in rows)
    no_meta_desc = (f" ({n_no_meta} sample(s) absent from the metadata were excluded)"
                    if n_no_meta else "")
    first = (
        f"Compared the {layer_names} layer(s) on {n} shared samples{no_meta_desc} "
        f"({n_classes} groups of "
        f"metadata column {gcol!r}: {group_desc}) using three read-outs per layer: PERMANOVA "
        f"R² on the layer's ecological distance (Bray-Curtis for the microbiome, Euclidean on "
        f"z-scored log intensities for the metabolome), the count of differential features at "
        f"BH-FDR < 0.05, and a repeated {rows[0]['cv_n_splits']}-fold cross-validated "
        f"single-omics classifier ({cv_metric} with in-fold ANOVA feature selection capped at "
        f"{top_n_features} features)."
    )
    if cov_cols:
        first += (
            f" The covariate(s) {', '.join(str(c) for c in cov_cols)} were residualised out of "
            "the transformed features before the differential tests and the classifier; "
            "PERMANOVA ran on the unadjusted layer distances (not covariate-adjusted)."
        )
    lines = [first]
    lines.append(
        f"Reading the result: {most['layer']} shows the stronger association with the grouping "
        f"(PERMANOVA R² = {float(most['permanova_r2']):.3f}, p = {float(most['permanova_p']):.3f}; "
        f"{cv_metric} = {float(most['cv_score_mean']):.3f}). The best single-omics cross-validated "
        f"score ({float(best['cv_score_mean']):.3f} for {best['layer']}, 95% CI "
        f"{float(best['cv_score_ci_low']):.3f}-{float(best['cv_score_ci_high']):.3f}) is the baseline "
        "that every later integration model must beat."
    )
    if not signal_detected:
        lines.append(
            "No layer shows a statistically clear association with the grouping (PERMANOVA "
            "p >= 0.05 in every layer): treat the layer ranking as descriptive and do not "
            "claim a most-informative omic."
        )
    else:
        lines.append(
            f"At least one layer is significantly associated with the grouping (PERMANOVA "
            f"p < 0.05 in {n_sig_layers} of {len(rows)} layers). Interpret the differential-feature "
            "counts and the cross-validated score together with PERMANOVA before trusting the ranking."
        )
    if subjects_repeated:
        schemes = sorted({str(r.get("permanova_scheme")) for r in rows})
        if model_groups is None:
            how = ("the differential counts and the classifier use only the first sample per "
                   "subject (samples sorted by ID), because the grouping is fixed per subject")
        else:
            how = ("the grouping changes within subjects, so the differential counts and the "
                   "classifier use all samples with whole subjects held out in every fold")
        lines.append(
            f"Repeated measures: {n_subjects} subjects contribute {n} samples. PERMANOVA used all "
            f"samples with permutations restricted by subject ({', '.join(schemes)} scheme), so "
            f"repeated samples are not treated as independent; {how}. No mixed model was fitted."
        )
        engine_warnings = sorted({w for r in rows for w in (r.get("permanova_warnings") or [])})
        for w in engine_warnings:
            lines.append(f"PERMANOVA note: {w}")
    lines.append(
        f"Small-sample caveat: with fewer than ~20 samples per group both the PERMANOVA p-values "
        f"and the cross-validated scores are unstable, and the layer ranking can flip; the CV "
        f"interval of the best score spans {float(best['cv_score_ci_low']):.3f}-"
        f"{float(best['cv_score_ci_high']):.3f}."
        + (f" {n_no_group} sample(s) without a group value were excluded." if n_no_group else "")
    )
    lines.append(f"Engine: {ENGINE} -- {PROVENANCE_NOTE}")
    report_text = lines[:6]

    layer_table = pd.DataFrame(rows)
    fig = _plot_layers(rows)

    return sanitize_json({
        "method": "layer_association",
        "module": "layer_association",
        "engine": ENGINE,
        "provenance": engine_record(ENGINE, FIDELITY_PUBLISHED, REFERENCE, PROVENANCE_NOTE),
        "parameters": {
            "group_column": str(gcol),
            "covariates": [str(c) for c in cov_cols],
            "subject_column": str(scol) if scol else None,
            "n_permutations": n_permutations,
            "n_splits": n_splits,
            "n_repeats": n_repeats,
            "model": model,
            "top_n_features": top_n_features,
            "random_state": int(random_state),
            "link_by": list(al.get("link_by") or []),
            "classes": classes,
        },
        "n_samples": int(n),
        "most_informative_layer": str(most["layer"]),
        "most_informative_permanova_r2": float(most["permanova_r2"]),
        "most_informative_permanova_p": float(most["permanova_p"]),
        "best_single_omic_layer": str(best["layer"]),
        "best_single_omic_cv_score": float(best["cv_score_mean"]),
        "statistics": stats,
        "layer_table": layer_table,
        "report_table": {"title": "Per-layer association with the grouping",
                         "rows": top_table(layer_table, n=10)},
        "significant_features": top_table(layer_table, n=10),
        "n_significant": int(n_sig_layers),
        "plot_data": fig.to_dict(),
        "plots": {"per_layer_bars": fig.to_dict(),
                  "differential_features": _plot_differential(rows).to_dict()},
        "report_text": report_text,
        "alignment": {k: v for k, v in al.items() if k.startswith("n_") or k == "link_by"},
    })
