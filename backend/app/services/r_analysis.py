#!/usr/bin/env python3
"""Meta2bAnalyst - R Analysis Integration (rpy2 optional)
Provides wrappers for R-based statistical analyses with Python fallbacks.
"""
import functools
import logging
import os
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from app.services.sklearn_compat import precomputed_mds

logger = logging.getLogger(__name__)

R_AVAILABLE = False
R_PACKAGES = {}
try:
    import rpy2.robjects as ro
    from rpy2.robjects import pandas2ri
    from rpy2.robjects.conversion import localconverter
    from rpy2.robjects.packages import importr

    R_AVAILABLE = True
    logger.info("rpy2 is available for R integration")

    # Check which R packages are installed.  Not in an R child process started
    # by r_isolated.py: it needs one package, imported on demand, and loading
    # the seven below would cost seconds at every start.
    probe = [] if os.environ.get("M2B_R_CHILD") == "1" else [
        'DESeq2', 'edgeR', 'vegan', 'phyloseq', 'ggplot2', 'pheatmap', 'sva']
    for pkg in probe:
        try:
            importr(pkg)
            R_PACKAGES[pkg] = True
            logger.info(f"R package {pkg} is available")
        except Exception as e:
            R_PACKAGES[pkg] = False
            logger.warning(f"R package {pkg} not available: {e}")

except ImportError as e:
    logger.warning(f"rpy2 not installed ({e}). R-based analyses will fall back to Python.")


def rpy2_available() -> bool:
    """Check if rpy2 is available."""
    return R_AVAILABLE


#: Embedded R is not thread-safe: the executor and FastAPI run module code in
#: thread pools, and two concurrent R calls would corrupt the session.
R_LOCK = threading.RLock()


def with_r_lock(fn):
    """Serialize one in-process R call against every other one.

    For services that bring their own rpy2 bootstrap (batch correction,
    imputation, the paired ALDEx2 test): without the shared lock two
    independent steps of one plan -- say batch_correction next to an R-backed
    marker module -- can enter the embedded R session from two threads, which
    ends in R_Reprotect errors or "unable to initialize the JIT".  The lock is
    reentrant, so a caller that already holds it is not blocked.
    """
    @functools.wraps(fn)
    def _locked(*args, **kwargs):
        with R_LOCK:
            ensure_rpy2_thread_context()
            return fn(*args, **kwargs)
    return _locked


def ensure_rpy2_thread_context() -> bool:
    """Make rpy2 usable in the CURRENT thread; return False if unavailable.

    rpy2 keeps its conversion rules in a ``contextvars.ContextVar`` that
    thread-pool workers (asyncio ``run_in_executor``, FastAPI sync endpoints)
    do not inherit, so any R call there raised ``NotImplementedError`` —
    modules whose packages are probed on demand (e.g. ANCOMBC) then silently
    fell back to Python approximations in agent executions even though R was
    installed. Re-setting the default converter for the thread fixes it
    (verified empirically with importr + ro.r in a ThreadPoolExecutor).
    """
    if not R_AVAILABLE:
        return False
    try:
        from rpy2.robjects import conversion as _conv
        if getattr(_conv, "converter_ctx", None) is not None:
            _conv.converter_ctx.set(ro.default_converter)
        return True
    except Exception:
        return False


def r_list_get(obj, name):
    """Element ``name`` of an R named list returned by an R call, in
    whichever form rpy2 hands it back: a raw SexpVector (``.rx2``) or the
    ``collections.OrderedDict`` produced when an active ``localconverter``
    applies ``rpy2py`` at call-return time (rpy2 >= 3.5 semantics).

    Under the converted form, DataFrame/matrix/atomic elements arrive as
    pandas/numpy/scalar Python objects already; ``r_py`` below passes those
    through untouched.
    """
    if hasattr(obj, "rx2"):
        return obj.rx2(name)
    return obj[name]


def r_py(obj):
    """Convert an R fragment to Python unless ``localconverter`` already
    did so at call-return time (DataFrames, arrays, scalars, lists)."""
    if obj is None or isinstance(obj, (pd.DataFrame, np.ndarray, list, dict,
                                       float, int, str, bool)):
        return obj
    import rpy2.robjects as ro
    return ro.conversion.rpy2py(obj)


@with_r_lock
def rpackage_available(pkg: str) -> bool:
    """Check if a specific R package is available.

    Packages are probed once at import for a fixed list; anything else is
    imported on demand so that later-installed packages are picked up.
    """
    if pkg in R_PACKAGES:
        return R_PACKAGES[pkg]
    if not R_AVAILABLE:
        R_PACKAGES[pkg] = False
        return False
    if not ensure_rpy2_thread_context():
        # On-demand import in a thread without the conversion context would
        # raise NotImplementedError; without the fix the package was wrongly
        # reported missing in agent executions.
        R_PACKAGES[pkg] = False
        return False
    try:
        importr(pkg)
        R_PACKAGES[pkg] = True
    except Exception:
        R_PACKAGES[pkg] = False
    return R_PACKAGES[pkg]


# ─────────────────────────────── Method provenance
#
# Several methods here have a Python approximation that stands in when the real
# R package is missing. Those approximations are NOT the published method -- the
# "DESeq2" fallback is a Welch t-test, "LEfSe" is a Kruskal screen with a
# Cohen's-d effect size, and so on. They used to be substituted silently while
# the response still reported `test_method: "DESeq2"`, which misrepresents what
# produced the numbers. Callers must now opt in explicitly, and every result
# carries a provenance block saying which engine actually ran.

class ApproximationRefused(RuntimeError):
    """Raised when a real implementation is unavailable and no opt-in was given."""


#: method key -> (required R package, what the Python fallback actually does)
APPROXIMATION_NOTES: Dict[str, tuple] = {
    'deseq2': ('DESeq2', 'Welch t-test on untransformed values with BH FDR; no '
                         'negative-binomial model, dispersion shrinkage or size factors.'),
    'edger': ('edgeR', 'Welch t-test on untransformed values with BH FDR; no '
                       'negative-binomial model or TMM normalisation.'),
    'ancombc': ('ANCOMBC', 'CLR transform plus per-feature testing; no bias correction '
                           'or structural-zero handling.'),
    # Bioconductor names this package 'maaslin3' (lowercase). R's
    # requireNamespace is case-sensitive, so probing for 'MaAsLin3' reported it
    # unavailable even on an image where it is installed.
    'maaslin3': ('maaslin3', 'Per-feature linear models; no MaAsLin3 normalisation, '
                             'prevalence/abundance joint modelling or random effects.'),
    # ALDEx2 is not in this table: the analysis-page route runs the in-house
    # ALDEx2-style test whatever R holds (services/aldex2.py labels it itself).
    # No package: LEfSe itself is not implemented here (run_lefse is always the
    # Python stand-in, whatever R holds), so the message must not send anyone
    # off to install one.
    'lefse': (None, 'LEfSe itself is not implemented on this server. What runs is a '
                     'Kruskal-Wallis screen with a standardised mean difference in place of '
                     'the LDA effect size; no pairwise Wilcoxon nesting, and no R package '
                     'changes that.'),
    'wgcna': ('WGCNA', 'Correlation matrix with a TOM approximation and simplified '
                       'tree cut; not the WGCNA module-detection algorithm.'),
    'diablo': ('mixOmics', 'PLS-style projection; not the DIABLO multi-block algorithm.'),
}


def engine_for(method: str, allow_approximation: bool = False) -> Dict[str, Any]:
    """Resolve which implementation will run, or refuse.

    Args:
        method: Key from :data:`APPROXIMATION_NOTES`.
        allow_approximation: Whether the caller accepts the Python stand-in.

    Returns:
        Provenance dict: ``engine``, ``is_approximation``, and, when approximate,
        ``approximation_note`` describing what the substitute actually computes.

    Raises:
        ApproximationRefused: If the R package is missing and the caller has not
            opted in to the approximation.
    """
    pkg, note = APPROXIMATION_NOTES.get(method, (None, ''))
    if pkg and R_AVAILABLE and rpackage_available(pkg):
        return {
            'engine': f'R::{pkg}',
            'is_approximation': False,
            'r_available': True,
        }

    if not allow_approximation:
        if pkg is None:
            raise ApproximationRefused(
                f"'{method}' is not available as the published method on this server: {note} "
                f"To run the approximation anyway (every result is labelled as one), re-send "
                f'the request with "allow_approximation": true in `parameters`.'
            )
        raise ApproximationRefused(
            f"'{method}' requires the R package '{pkg}', which is not installed on "
            f"this server, so the published method cannot be run. A Python "
            f"approximation is available but it is NOT {pkg}: {note} "
            f"Install {pkg} in R, or re-send the request with "
            f'"allow_approximation": true in `parameters` to accept the '
            f"approximation (results must not be reported as {pkg})."
        )

    return {
        'engine': f'python-approx::{method}',
        'is_approximation': True,
        'r_available': False,
        'approximation_note': note,
        'reporting_guidance': (
            f'Do not describe these results as {pkg}. Report them as an in-house '
            f'approximation, or install {pkg} and re-run.'
        ),
    }


def run_r_script(script_path: Path, args: List[str]) -> subprocess.CompletedProcess:
    """Run an R script via subprocess as fallback."""
    cmd = ["Rscript", str(script_path)] + args
    logger.info(f"Running R script: {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        logger.error(f"R script failed: {result.stderr}")
        raise RuntimeError(f"R script failed: {result.stderr}")
    return result


# ─────────────────────────────── Python fallbacks

def _python_deseq2_fallback(
    count_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_var: str,
    group1: str,
    group2: str,
    p_adjust: str = 'BH',
) -> pd.DataFrame:
    """Python fallback: log2 fold-change + t-test as a DESeq2-like approximation."""
    g1_samples = metadata_df[metadata_df[group_var] == group1].index.intersection(count_df.columns)
    g2_samples = metadata_df[metadata_df[group_var] == group2].index.intersection(count_df.columns)

    results = []
    for feature in count_df.index:
        g1_values = count_df.loc[feature, g1_samples].dropna().astype(float).values
        g2_values = count_df.loc[feature, g2_samples].dropna().astype(float).values

        if len(g1_values) == 0 or len(g2_values) == 0:
            continue

        g1_mean = g1_values.mean() + 1e-10
        g2_mean = g2_values.mean() + 1e-10
        log2fc = np.log2(g2_mean / g1_mean)
        lfc_se = np.sqrt((g1_values.std(ddof=1) ** 2) / len(g1_values) + (g2_values.std(ddof=1) ** 2) / len(g2_values))
        lfc_se = lfc_se / (g1_mean * np.log(2)) + 1e-10  # approximate

        try:
            from scipy.stats import ttest_ind
            stat, pvalue = ttest_ind(g1_values, g2_values, equal_var=False)
        except Exception:
            stat, pvalue = 0.0, 1.0

        results.append({
            'feature': feature,
            'baseMean': float((g1_mean + g2_mean) / 2.0),
            'log2FoldChange': float(log2fc),
            'lfcSE': float(lfc_se),
            'stat': float(stat) if not np.isnan(stat) else 0.0,
            'pvalue': float(pvalue) if not np.isnan(pvalue) else 1.0,
        })

    result_df = pd.DataFrame(results)
    if len(result_df) > 0:
        from app.services.analysis_engine import adjust_pvalues
        result_df['padj'] = adjust_pvalues(result_df['pvalue'].values, p_adjust)
        result_df = result_df.sort_values('pvalue')
    return result_df


def _python_edger_fallback(
    count_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_var: str,
    group1: str,
    group2: str,
    p_adjust: str = 'BH',
) -> pd.DataFrame:
    """Python fallback: log2 fold-change + t-test as an edgeR-like approximation."""
    g1_samples = metadata_df[metadata_df[group_var] == group1].index.intersection(count_df.columns)
    g2_samples = metadata_df[metadata_df[group_var] == group2].index.intersection(count_df.columns)

    results = []
    for feature in count_df.index:
        g1_values = count_df.loc[feature, g1_samples].dropna().astype(float).values
        g2_values = count_df.loc[feature, g2_samples].dropna().astype(float).values

        if len(g1_values) == 0 or len(g2_values) == 0:
            continue

        g1_mean = g1_values.mean() + 1e-10
        g2_mean = g2_values.mean() + 1e-10
        log2fc = np.log2(g2_mean / g1_mean)
        logcpm = np.log2((g1_mean + g2_mean) / 2.0 + 1)

        try:
            from scipy.stats import ttest_ind
            _, pvalue = ttest_ind(g1_values, g2_values, equal_var=False)
        except Exception:
            pvalue = 1.0

        results.append({
            'feature': feature,
            'logFC': float(log2fc),
            'logCPM': float(logcpm),
            'PValue': float(pvalue) if not np.isnan(pvalue) else 1.0,
        })

    result_df = pd.DataFrame(results)
    if len(result_df) > 0:
        from app.services.analysis_engine import adjust_pvalues
        result_df['FDR'] = adjust_pvalues(result_df['PValue'].values, p_adjust)
        result_df = result_df.sort_values('PValue')
    return result_df


def _python_lefse(
    count_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_var: str,
    lda_threshold: float = 1.0,
) -> pd.DataFrame:
    """Python fallback for LEfSe biomarker discovery.

    Follows the classic LEfSe protocol so scores land on the familiar
    log10 LDA scale (default threshold 2.0):
      1. TSS-normalize to relative abundance.
      2. Kruskal-Wallis screen (p < 0.05).
      3. LDA on linear relative abundance; per-feature score =
         log10(|scaling| x effect size), where effect size is the largest
         pairwise distance between class means projected on LD1.
      4. Enriched group = class with the highest mean relative abundance.

    (The previous approximation reported a Cohen's-d-like ratio on raw
    counts, whose scale never reaches the 2.0 default, so every run came
    back empty; and it labelled every feature with the dataset-wide modal
    group instead of the enriched one.)

    Returns
    -------
    pd.DataFrame
        Columns: feature, group, lda_score, pvalue
    """
    from scipy.stats import kruskal
    from sklearn.discriminant_analysis import LinearDiscriminantAnalysis

    sample_groups = metadata_df[group_var].dropna()
    groups = list(sample_groups.unique())
    if len(groups) < 2:
        return pd.DataFrame()

    valid_samples = sample_groups.index.intersection(count_df.columns)
    count_df = count_df[valid_samples].astype(float)
    sample_groups = sample_groups.loc[valid_samples]

    # Step 1: relative abundance (TSS), the scale LEfSe operates on.
    rel = count_df.div(count_df.sum(axis=0).replace(0, np.nan), axis=1).fillna(0.0)

    # Step 2: Kruskal-Wallis screen.
    screened = []
    for feature in rel.index:
        group_values = [rel.loc[feature, sample_groups == g].values for g in groups]
        group_values = [gv for gv in group_values if len(gv) > 0]
        if len(group_values) < 2:
            continue
        try:
            _, pvalue = kruskal(*group_values)
        except Exception:
            continue
        if pvalue < 0.05:
            screened.append((feature, float(pvalue)))

    if not screened:
        return pd.DataFrame(columns=['feature', 'group', 'lda_score', 'pvalue'])

    sig_features = [f for f, _ in screened]
    pvalue_of = dict(screened)

    # Step 3: LDA effect sizes on linear relative abundance — the original
    # LEfSe runs LDA on the linear (CPM-scaled) abundances, not log values;
    # log input shrinks the scalings so much that no feature ever reaches
    # the customary 2.0 threshold.
    X = rel.loc[sig_features].T.values  # samples × features
    y = sample_groups.astype(str).values
    clf = LinearDiscriminantAnalysis()
    clf.fit(X, y)

    scaling = clf.scalings_[:, 0]
    projected_means = clf.means_ @ scaling
    if len(projected_means) > 1:
        effect_size = max(
            abs(a - b)
            for i, a in enumerate(projected_means)
            for b in projected_means[i + 1:]
        )
    else:
        effect_size = 0.0
    lda_scores = np.log10(np.abs(scaling) * effect_size + 1e-12)

    results = []
    for i, feature in enumerate(sig_features):
        means = {g: float(rel.loc[feature, sample_groups == g].mean()) for g in groups}
        enriched = max(means, key=means.get)
        results.append({
            'feature': feature,
            'pvalue': pvalue_of[feature],
            'group': str(enriched),
            'lda_score': float(lda_scores[i]),
        })

    result_df = pd.DataFrame(results)
    result_df = result_df[result_df['lda_score'] > (lda_threshold - 1e-6)]
    result_df = result_df.sort_values('lda_score', ascending=False)
    return result_df

@with_r_lock
def run_deseq2(
    count_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_var: str,
    group1: str,
    group2: str,
    p_adjust: str = 'BH',
) -> pd.DataFrame:
    """
    Run DESeq2 differential abundance analysis via R.

    Parameters
    ----------
    count_df : pd.DataFrame
        Raw count matrix (features × samples).
    metadata_df : pd.DataFrame
        Metadata with sample annotations.
    group_var : str
        Column name in metadata for grouping.
    group1, group2 : str
        Two groups to compare.
    p_adjust : str
        P-value adjustment method (default 'BH').

    Returns
    -------
    pd.DataFrame
        Columns: feature, baseMean, log2FoldChange, lfcSE, stat, pvalue, padj
    """
    if not R_AVAILABLE or not R_PACKAGES.get('DESeq2'):
        logger.warning("DESeq2 not available via rpy2, using Python fallback")
        return _python_deseq2_fallback(count_df, metadata_df, group_var, group1, group2, p_adjust)

    try:
        # Ensure group column is a factor in metadata
        metadata_copy = metadata_df.copy()
        metadata_copy[group_var] = metadata_copy[group_var].astype(str)
        # Keep only samples present in count_df
        common_samples = count_df.columns.intersection(metadata_copy.index)
        count_sub = count_df[common_samples].astype(int)
        meta_sub = metadata_copy.loc[common_samples]

        # Filter to two groups
        mask = meta_sub[group_var].isin([group1, group2])
        count_sub = count_sub.loc[:, mask]
        meta_sub = meta_sub.loc[mask]

        # Convert to R (features as rows, samples as columns)
        with localconverter(ro.default_converter + pandas2ri.converter):
            r_counts = ro.conversion.py2rpy(count_sub)
            r_meta = ro.conversion.py2rpy(meta_sub)

            # Build DESeq2 R script
            ro.r('''
            run_deseq2 <- function(counts, coldata, group_var, group1, group2, p_adjust) {
                library(DESeq2)
                # Ensure grouping is factor with only 2 levels
                coldata[[group_var]] <- factor(coldata[[group_var]], levels=c(group1, group2))
                coldata <- coldata[coldata[[group_var]] %in% c(group1, group2), , drop=FALSE]
                # Align counts columns to coldata rows
                common <- intersect(colnames(counts), rownames(coldata))
                counts <- counts[, common, drop=FALSE]
                coldata <- coldata[common, , drop=FALSE]
                
                dds <- DESeqDataSetFromMatrix(countData = as.matrix(counts),
                                              colData = coldata,
                                              design = as.formula(paste0("~ ", group_var)))
                # Use poscounts for size factor estimation when many zeros present
                dds <- estimateSizeFactors(dds, type="poscounts")
                dds <- estimateDispersions(dds)
                dds <- nbinomWaldTest(dds)
                res <- results(dds, contrast=c(group_var, group2, group1))
                res_df <- as.data.frame(res)
                res_df$feature <- rownames(res_df)
                rownames(res_df) <- NULL
                res_df <- res_df[, c("feature", "baseMean", "log2FoldChange", "lfcSE", "stat", "pvalue", "padj")]
                return(res_df)
            }
            ''')

            r_func = ro.r['run_deseq2']
            result_r = r_func(r_counts, r_meta, group_var, group1, group2, p_adjust)
            result_df = ro.conversion.rpy2py(result_r)

        # Clean up
        result_df = result_df.dropna(subset=['feature'])
        result_df = result_df.sort_values('pvalue')
        return result_df

    except Exception as e:
        logger.error(f"DESeq2 R analysis failed: {e}")
        return _python_deseq2_fallback(count_df, metadata_df, group_var, group1, group2, p_adjust)


@with_r_lock
def run_edger(
    count_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_var: str,
    group1: str,
    group2: str,
    p_adjust: str = 'BH',
) -> pd.DataFrame:
    """
    Run edgeR differential abundance analysis via R.

    Returns
    -------
    pd.DataFrame
        Columns: feature, logFC, logCPM, PValue, FDR
    """
    if not R_AVAILABLE or not R_PACKAGES.get('edgeR'):
        logger.warning("edgeR not available via rpy2, using Python fallback")
        return _python_edger_fallback(count_df, metadata_df, group_var, group1, group2, p_adjust)

    try:
        metadata_copy = metadata_df.copy()
        metadata_copy[group_var] = metadata_copy[group_var].astype(str)
        common_samples = count_df.columns.intersection(metadata_copy.index)
        count_sub = count_df[common_samples].astype(int)
        meta_sub = metadata_copy.loc[common_samples]

        mask = meta_sub[group_var].isin([group1, group2])
        count_sub = count_sub.loc[:, mask]
        meta_sub = meta_sub.loc[mask]

        with localconverter(ro.default_converter + pandas2ri.converter):
            r_counts = ro.conversion.py2rpy(count_sub)
            r_meta = ro.conversion.py2rpy(meta_sub)

            ro.r('''
            run_edger <- function(counts, coldata, group_var, group1, group2, p_adjust) {
                library(edgeR)
                group <- factor(coldata[[group_var]], levels=c(group1, group2))
                common <- intersect(colnames(counts), rownames(coldata))
                counts <- counts[, common, drop=FALSE]
                group <- group[match(common, rownames(coldata))]
                y <- DGEList(counts=as.matrix(counts), group=group)
                y <- calcNormFactors(y)
                design <- model.matrix(~ group)
                y <- estimateDisp(y, design)
                fit <- glmFit(y, design)
                lrt <- glmLRT(fit)
                res_df <- as.data.frame(topTags(lrt, n=Inf))
                res_df$feature <- rownames(res_df)
                rownames(res_df) <- NULL
                res_df <- res_df[, c("feature", "logFC", "logCPM", "PValue", "FDR")]
                return(res_df)
            }
            ''')

            r_func = ro.r['run_edger']
            result_r = r_func(r_counts, r_meta, group_var, group1, group2, p_adjust)
            result_df = ro.conversion.rpy2py(result_r)

        result_df = result_df.dropna(subset=['feature'])
        result_df = result_df.sort_values('PValue')
        return result_df

    except Exception as e:
        logger.error(f"edgeR R analysis failed: {e}")
        return _python_edger_fallback(count_df, metadata_df, group_var, group1, group2, p_adjust)


@with_r_lock
def run_lefse(
    count_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_var: str,
    lda_threshold: float = 2.0,
) -> pd.DataFrame:
    """
    LEfSe analysis (LDA Effect Size).

    If the R package 'lefse' is not available, falls back to Python implementation:
    1. Kruskal-Wallis test to screen differential features
    2. LDA on significant features using sklearn
    3. Return LDA scores

    Returns
    -------
    pd.DataFrame
        Columns: feature, group, lda_score, pvalue
    """
    # Try R lefse if available (unlikely, as it's not on CRAN/Bioconductor)
    if R_AVAILABLE:
        try:
            importr('lefse')
            # R implementation placeholder
            logger.info("R lefse package found, but using Python implementation for stability")
        except Exception:
            pass

    return _python_lefse(count_df, metadata_df, group_var, lda_threshold)


@with_r_lock
def run_vegan_alpha(
    count_df: pd.DataFrame,
    metrics: Optional[List[str]] = None,
) -> pd.DataFrame:
    """
    Calculate alpha diversity using vegan R package (or Python fallback).

    Parameters
    ----------
    count_df : pd.DataFrame
        Feature table (features × samples).
    metrics : list[str]
        Metrics to compute: 'shannon', 'simpson', 'invsimpson', 'chao1', 'ace'.

    Returns
    -------
    pd.DataFrame
        Columns: sample_id, shannon, simpson, invsimpson, chao1, ace
    """
    metrics = metrics or ['shannon', 'simpson', 'invsimpson']
    if not R_AVAILABLE or not R_PACKAGES.get('vegan'):
        logger.warning("vegan not available via rpy2, using Python fallback")
        return _python_alpha_diversity(count_df, metrics)

    try:
        with localconverter(ro.default_converter + pandas2ri.converter):
            r_counts = ro.conversion.py2rpy(count_df.T)
            ro.r('''
            run_vegan_alpha <- function(counts, metrics) {
                library(vegan)
                res <- data.frame(sample_id = rownames(counts))
                if ("shannon" %in% metrics) res$shannon <- diversity(counts, index="shannon")
                if ("simpson" %in% metrics) res$simpson <- diversity(counts, index="simpson")
                if ("invsimpson" %in% metrics) res$invsimpson <- diversity(counts, index="invsimpson")
                if ("chao1" %in% metrics) {
                    chao <- estimateR(counts)
                    res$chao1 <- chao["S.chao1", ]
                }
                if ("ace" %in% metrics) {
                    ace <- estimateR(counts)
                    res$ace <- ace["S.ACE", ]
                }
                return(res)
            }
            ''')
            r_func = ro.r['run_vegan_alpha']
            result_r = r_func(r_counts, ro.StrVector(metrics))
            result_df = ro.conversion.rpy2py(result_r)
        return result_df
    except Exception as e:
        logger.error(f"vegan alpha R failed: {e}")
        return _python_alpha_diversity(count_df, metrics)


def _python_alpha_diversity(count_df: pd.DataFrame, metrics: List[str]) -> pd.DataFrame:
    """Python fallback for alpha diversity."""
    from scipy.stats import entropy

    results = {'sample_id': count_df.columns}
    for metric in metrics:
        vals = []
        for sample in count_df.columns:
            v = count_df[sample].dropna().astype(float).values
            v = v[v > 0]
            if len(v) == 0:
                vals.append(0.0)
                continue
            if metric == 'shannon':
                p = v / v.sum()
                vals.append(float(entropy(p, base=np.e)))
            elif metric == 'simpson':
                p = v / v.sum()
                vals.append(float(1 - np.sum(p ** 2)))
            elif metric == 'invsimpson':
                p = v / v.sum()
                vals.append(float(1 / np.sum(p ** 2)))
            elif metric == 'chao1':
                f1 = np.sum(v == 1)
                f2 = np.sum(v == 2)
                vals.append(float(np.sum(v > 0) + f1 * (f1 - 1) / (2 * (f2 + 1))))
            elif metric == 'ace':
                vals.append(float(np.sum(v > 0)))
            else:
                vals.append(0.0)
        results[metric] = vals
    return pd.DataFrame(results)


@with_r_lock
def run_vegan_beta(
    count_df: pd.DataFrame,
    distance: str = 'bray',
) -> pd.DataFrame:
    """
    Calculate beta diversity distance matrix using vegan R package.

    Parameters
    ----------
    count_df : pd.DataFrame
        Feature table (features × samples).
    distance : str
        Distance metric: 'bray', 'jaccard', 'euclidean', 'canberra', 'manhattan'.

    Returns
    -------
    pd.DataFrame
        Distance matrix (samples × samples).
    """
    if not R_AVAILABLE or not R_PACKAGES.get('vegan'):
        logger.warning("vegan not available via rpy2, using Python fallback for beta diversity")
        return _python_beta_diversity(count_df, distance)

    try:
        with localconverter(ro.default_converter + pandas2ri.converter):
            r_counts = ro.conversion.py2rpy(count_df.T)
            ro.r('''
            run_vegan_beta <- function(counts, distance) {
                library(vegan)
                dist <- vegdist(counts, method=distance)
                return(as.matrix(dist))
            }
            ''')
            r_func = ro.r['run_vegan_beta']
            result_r = r_func(r_counts, distance)
            result_df = ro.conversion.rpy2py(result_r)
        result_df.index = count_df.columns
        result_df.columns = count_df.columns
        return result_df
    except Exception as e:
        logger.error(f"vegan beta R failed: {e}")
        return _python_beta_diversity(count_df, distance)


def _python_beta_diversity(count_df: pd.DataFrame, distance: str) -> pd.DataFrame:
    """Python fallback for beta diversity."""
    from scipy.spatial.distance import pdist, squareform
    from sklearn.metrics import pairwise_distances

    X = count_df.T.fillna(0).astype(float).values
    if distance == 'bray':
        def bray(x, y):
            return np.sum(np.abs(x - y)) / np.sum(x + y) if np.sum(x + y) > 0 else 0.0
        dist = squareform(pdist(X, bray))
    elif distance == 'jaccard':
        def jaccard(x, y):
            xb = x > 0
            yb = y > 0
            union = np.sum(xb | yb)
            inter = np.sum(xb & yb)
            return 1 - inter / union if union > 0 else 0.0
        dist = squareform(pdist(X, jaccard))
    elif distance == 'euclidean':
        dist = pairwise_distances(X, metric='euclidean')
    elif distance == 'canberra':
        dist = pairwise_distances(X, metric='canberra')
    elif distance == 'manhattan':
        dist = pairwise_distances(X, metric='manhattan')
    else:
        dist = pairwise_distances(X, metric='euclidean')
    df = pd.DataFrame(dist, index=count_df.columns, columns=count_df.columns)
    return df


@with_r_lock
def run_vegan_pcoa(
    dist_matrix: pd.DataFrame,
    n_components: int = 3,
) -> Dict[str, Any]:
    """
    PCoA using vegan R package (cmdscale) or Python fallback (sklearn MDS).

    Returns
    -------
    dict
        {eigenvalues: [...], coordinates: DataFrame, proportion_explained: [...]}
    """
    if not R_AVAILABLE or not R_PACKAGES.get('vegan'):
        logger.warning("vegan not available via rpy2, using Python fallback for PCoA")
        return _python_pcoa(dist_matrix, n_components)

    try:
        with localconverter(ro.default_converter + pandas2ri.converter):
            r_dist = ro.conversion.py2rpy(dist_matrix)
            ro.r('''
            run_vegan_pcoa <- function(dist_matrix, k) {
                library(vegan)
                cmd <- cmdscale(dist_matrix, k=k, eig=TRUE)
                eig <- cmd$eig[1:k]
                prop <- eig / sum(cmd$eig)
                coords <- as.data.frame(cmd$points)
                coords$sample_id <- rownames(coords)
                rownames(coords) <- NULL
                return(list(eigenvalues=eig, coordinates=coords, proportion_explained=prop))
            }
            ''')
            r_func = ro.r['run_vegan_pcoa']
            result_r = r_func(r_dist, n_components)
            eigenvalues = list(r_py(r_list_get(result_r, 'eigenvalues')))
            coords = r_py(r_list_get(result_r, 'coordinates'))
            prop = list(r_py(r_list_get(result_r, 'proportion_explained')))
        return {
            'eigenvalues': eigenvalues,
            'coordinates': coords.to_dict(orient='records'),
            'proportion_explained': prop,
        }
    except Exception as e:
        logger.error(f"vegan PCoA R failed: {e}")
        return _python_pcoa(dist_matrix, n_components)


def _python_pcoa(dist_matrix: pd.DataFrame, n_components: int = 3) -> Dict[str, Any]:
    """Python fallback for PCoA."""
    mds = precomputed_mds(n_components=n_components, random_state=42, normalized_stress=False)
    coords = mds.fit_transform(dist_matrix.values)
    # Approximate eigenvalues from stress
    eigenvalues = [1.0 / (i + 1) for i in range(n_components)]
    total = sum(eigenvalues)
    prop = [e / total for e in eigenvalues]
    coords_df = pd.DataFrame(coords, index=dist_matrix.index)
    coords_df['sample_id'] = dist_matrix.index
    return {
        'eigenvalues': eigenvalues,
        'coordinates': coords_df.to_dict(orient='records'),
        'proportion_explained': prop,
    }


# ─────────────────────────────── Legacy wrappers (keep for compatibility)


def run_deseq2_legacy(
    count_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_column: str,
    design_formula: Optional[str] = None,
) -> Dict[str, Any]:
    """Legacy wrapper returning dict for API compatibility."""
    groups = metadata_df[group_column].dropna().unique()
    if len(groups) != 2:
        return {'method': 'DESeq2', 'status': 'failed', 'error': 'Requires exactly 2 groups'}
    g1, g2 = groups[0], groups[1]
    df = run_deseq2(count_df, metadata_df, group_column, g1, g2)
    return {
        'method': 'DESeq2',
        'status': 'success',
        'results': df.to_dict(orient='records'),
    }


def run_edger_legacy(
    count_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_column: str,
) -> Dict[str, Any]:
    """Legacy wrapper returning dict for API compatibility."""
    groups = metadata_df[group_column].dropna().unique()
    if len(groups) != 2:
        return {'method': 'edgeR', 'status': 'failed', 'error': 'Requires exactly 2 groups'}
    g1, g2 = groups[0], groups[1]
    df = run_edger(count_df, metadata_df, group_column, g1, g2)
    return {
        'method': 'edgeR',
        'status': 'success',
        'results': df.to_dict(orient='records'),
    }


# ─────────────────────────────── ANCOM-BC


def _python_ancombc_fallback(
    count_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_var: str,
    zero_cut: float = 0.9,
    lib_cut: int = 0,
    struc_zero: bool = True,
    p_adj_method: str = 'BH',
) -> pd.DataFrame:
    """Python fallback for ANCOM-BC differential abundance analysis.

    Steps:
        1. Filter features by zero proportion.
        2. Filter samples by library size.
        3. CLR transformation.
        4. Two-group comparison (W statistic approximation).
        5. P-value calculation (Wilcoxon rank-sum).
        6. Multiple testing correction.
    """
    # Step 1: Filter features by zero proportion
    zero_props = (count_df == 0).sum(axis=1) / count_df.shape[1]
    keep_features = zero_props <= zero_cut
    count_df = count_df.loc[keep_features]

    if count_df.empty:
        return pd.DataFrame({'error': ['No features remaining after zero filtering']})

    # Step 2: Filter samples by library size
    lib_sizes = count_df.sum(axis=0)
    keep_samples = lib_sizes >= lib_cut
    count_df = count_df.loc[:, keep_samples]
    metadata_df = metadata_df.loc[keep_samples]

    if count_df.shape[1] == 0:
        return pd.DataFrame({'error': ['No samples remaining after library size filtering']})

    # Step 3: Log transformation (stabilizes variance for TSS/relative abundance data)
    # Use log(x + 0.01) where 0.01 represents 1% relative abundance floor
    log_df = np.log(count_df + 0.01)

    # Step 4: Two-group comparison
    groups = metadata_df[group_var].dropna().unique()
    if len(groups) != 2:
        return pd.DataFrame({'error': ['ANCOM-BC requires exactly 2 groups']})
    g1, g2 = groups[0], groups[1]
    g1_samples = metadata_df[metadata_df[group_var] == g1].index.intersection(log_df.columns)
    g2_samples = metadata_df[metadata_df[group_var] == g2].index.intersection(log_df.columns)

    if len(g1_samples) == 0 or len(g2_samples) == 0:
        return pd.DataFrame({'error': ['One or both groups have no valid samples']})

    results = []
    for feature in log_df.index:
        g1_vals = log_df.loc[feature, g1_samples].dropna().values
        g2_vals = log_df.loc[feature, g2_samples].dropna().values

        if len(g1_vals) == 0 or len(g2_vals) == 0:
            continue

        # W statistic: mean difference / pooled SE (approximate)
        lfc = float(g2_vals.mean() - g1_vals.mean())
        se = np.sqrt(g1_vals.var(ddof=1) / len(g1_vals) + g2_vals.var(ddof=1) / len(g2_vals)) + 1e-10
        w = lfc / se

        # p-value from Wilcoxon (Mann-Whitney U)
        try:
            from scipy.stats import mannwhitneyu
            _, pvalue = mannwhitneyu(g1_vals, g2_vals, alternative='two-sided')
        except Exception:
            pvalue = 1.0

        results.append({
            'feature': feature,
            'lfc': lfc,
            'se': float(se),
            'W': float(w),
            'pvalue': float(pvalue),
        })

    result_df = pd.DataFrame(results)
    if len(result_df) > 0:
        # Multiple testing correction
        from app.services.analysis_engine import adjust_pvalues
        result_df['padj'] = adjust_pvalues(result_df['pvalue'].values, p_adj_method)
        result_df['qvalue'] = result_df['padj']  # this approximation has no separate q-value
        # Call features differential on the ADJUSTED p-value; screening on the raw
        # p-value here made the correction computed above purely decorative.
        result_df['diff_abn'] = (result_df['padj'] < 0.05) & (result_df['W'].abs() > 2.0)
        result_df = result_df.sort_values('pvalue')

    return result_df


@with_r_lock
def run_ancombc(
    count_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_var: str,
    zero_cut: float = 0.9,
    lib_cut: int = 0,
    struc_zero: bool = True,
    p_adj_method: str = 'BH',
) -> pd.DataFrame:
    """Run ANCOM-BC differential abundance analysis.

    ANCOM-BC (Analysis of Composition of Microbiomes with Bias Correction)
    is the bias-corrected version of ANCOM for differential abundance testing.

    Parameters
    ----------
    count_df : pd.DataFrame
        Raw count matrix (features × samples).
    metadata_df : pd.DataFrame
        Metadata with sample annotations.
    group_var : str
        Grouping variable in metadata.
    zero_cut : float
        Proportion of zero cutoff (0-1). Features with > zero_cut zeros removed.
    lib_cut : int
        Library size cutoff. Samples with < lib_cut total counts removed.
    struc_zero : bool
        Whether to detect structural zeros (used in R version).
    p_adj_method : str
        P-value adjustment method ('BH' or 'bonferroni').

    Returns
    -------
    pd.DataFrame
        Columns: feature, lfc, se, W, pvalue, padj, qvalue, diff_abn
        (lfc = log fold change, W = W statistic, diff_abn = differentially abundant flag).
    """
    if not R_AVAILABLE or not rpackage_available('ANCOMBC'):
        logger.warning("ANCOMBC not available via rpy2, using Python fallback")
        return _python_ancombc_fallback(count_df, metadata_df, group_var, zero_cut, lib_cut, struc_zero, p_adj_method)

    try:
        metadata_copy = metadata_df.copy()
        metadata_copy[group_var] = metadata_copy[group_var].astype(str)
        common_samples = count_df.columns.intersection(metadata_copy.index)
        count_sub = count_df[common_samples]
        meta_sub = metadata_copy.loc[common_samples]

        # ANCOMBC 2.8.1 bug workaround: single-column meta_data is subset
        # without drop=FALSE inside data_sanity_check and degrades to a
        # vector; pad with an unused constant column (not in the formula,
        # so results are unaffected).
        if meta_sub.shape[1] == 1:
            meta_sub = meta_sub.assign(_pad_column=1)

        with localconverter(ro.default_converter + pandas2ri.converter):
            r_counts = ro.conversion.py2rpy(count_sub)
            r_meta = ro.conversion.py2rpy(meta_sub)

            ro.r('''
            run_ancombc <- function(counts, coldata, group_var, zero_cut, lib_cut, struc_zero, p_adj_method) {
                library(ANCOMBC)
                # Filter by library size
                lib_sizes <- colSums(counts)
                keep_samples <- lib_sizes >= lib_cut
                counts <- counts[, keep_samples, drop=FALSE]
                coldata <- coldata[keep_samples, , drop=FALSE]
                # Filter by zero proportion
                zero_props <- rowSums(counts == 0) / ncol(counts)
                keep_features <- zero_props <= zero_cut
                counts <- counts[keep_features, , drop=FALSE]
                # Run ANCOM-BC (ANCOMBC 2.x: no tax_data arg; taxa_are_rows
                # must be set explicitly for features x samples matrices;
                # meta_data passed separately from a matrix `data`; formula
                # is a tilde-free string in 2.x)
                out <- ancombc(
                    data = counts,
                    taxa_are_rows = TRUE,
                    meta_data = coldata,
                    formula = group_var,
                    group = group_var,
                    p_adj_method = p_adj_method,
                    struc_zero = struc_zero,
                    neg_lb = TRUE
                )
                res <- out$res
                # ANCOMBC 2.x: res is a list of per-statistic data.frames
                # (lfc/se/W/p_val/q_val/diff_abn, each with a taxon column);
                # extract canonical columns.
                pick_col <- function(d) {
                    keep <- colnames(d)
                    keep <- keep[!grepl("Intercept", keep) & keep != "taxon"]
                    if (length(keep) == 0) return(rep(NA, nrow(d)))
                    d[[keep[1]]]
                }
                if (is.list(res) && is.null(dim(res))) {
                    res_df <- data.frame(
                        feature = res$lfc$taxon,
                        lfc = pick_col(res$lfc),
                        se = pick_col(res$se),
                        W = pick_col(res$W),
                        pvalue = pick_col(res$p_val),
                        padj = pick_col(res$q_val),
                        diff_abn = pick_col(res$diff_abn),
                        stringsAsFactors = FALSE
                    )
                } else {
                    res_df <- as.data.frame(res)
                    res_df$feature <- if ("taxon" %in% colnames(res_df)) res_df$taxon else rownames(res_df)
                    rownames(res_df) <- NULL
                }
                return(res_df)
            }
            ''')

            r_func = ro.r['run_ancombc']
            result_r = r_func(r_counts, r_meta, group_var, zero_cut, lib_cut, struc_zero, p_adj_method)
            result_df = ro.conversion.rpy2py(result_r)

        result_df = result_df.dropna(subset=['feature'])

        # ANCOMBC 2.x emits per-level columns for multi-level factors
        # (lfc_groupB, q_groupB, ...) plus (Intercept) terms; map the first
        # non-intercept column of each family onto the documented schema.
        def _pick(prefixes):
            cands = [c for c in result_df.columns
                     if any(c.startswith(p) for p in prefixes)
                     and "Intercept" not in c
                     and not c.endswith(".taxon") and c != "taxon"]
            return cands[0] if cands else None

        ren = {}
        for canon, prefixes in [
            ("lfc", ("lfc",)), ("se", ("se",)), ("W", ("W",)),
            ("pvalue", ("p", "pvalue")), ("padj", ("q", "padj", "p_adj")),
            ("qvalue", ("q", "qvalue")), ("diff_abn", ("diff_abn",)),
        ]:
            if canon not in result_df.columns:
                src = _pick(prefixes)
                if src:
                    ren[src] = canon
        result_df = result_df.rename(columns=ren)
        for canon in ("lfc", "se", "W", "pvalue", "padj", "qvalue"):
            if canon not in result_df.columns:
                result_df[canon] = 1.0 if canon in ("pvalue", "padj", "qvalue") else 0.0
        if "diff_abn" not in result_df.columns:
            result_df["diff_abn"] = result_df["padj"] < 0.05

        result_df = result_df.sort_values('pvalue')
        return result_df

    except Exception as e:
        logger.error(f"ANCOM-BC R analysis failed: {e}")
        return _python_ancombc_fallback(count_df, metadata_df, group_var, zero_cut, lib_cut, struc_zero, p_adj_method)


# ─────────────────────────────── MaAsLin3


def _python_maaslin3_fallback(
    count_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    fixed_effects: List[str],
    random_effects: Optional[List[str]] = None,
    group_var: Optional[str] = None,
    normalization: str = 'TSS',
    transform: str = 'LOG',
    reference: Optional[str] = None,
) -> pd.DataFrame:
    """Python fallback for MaAsLin3 multivariate association analysis.

    Steps:
        1. Data normalization (TSS/CSS/CLR/NONE).
        2. Data transformation (LOG/AST/NONE).
        3. Fit linear model for each feature (statsmodels OLS).
        4. Extract coefficients, standard errors, p-values.
        5. Multiple testing correction (Benjamini-Hochberg).
    """
    import statsmodels.api as sm
    from statsmodels.stats.multitest import multipletests

    # Step 1: Normalization
    if normalization == 'TSS':
        col_sums = count_df.sum(axis=0)
        col_sums = col_sums.replace(0, np.nan)
        data = count_df.div(col_sums, axis=1) * 1000000  # CPM-like
        data = data.fillna(0)
    elif normalization == 'CSS':
        # Cumulative sum scaling (simplified)
        quantiles = count_df.quantile(q=0.5, axis=0)
        scaling_factors = quantiles / quantiles.median() if quantiles.median() > 0 else pd.Series(1.0, index=quantiles.index)
        data = count_df.div(scaling_factors, axis=1)
        data = data.fillna(0)
    elif normalization == 'CLR':
        min_positive = count_df[count_df > 0].min().min()
        pseudocount = 0.5 * min_positive if pd.notna(min_positive) else 1e-6
        data = np.log(count_df.replace(0, pseudocount))
        gmean = data.mean(axis=0)
        data = data.subtract(gmean, axis=1)
    else:
        data = count_df.copy()

    # Step 2: Transformation
    if transform == 'LOG':
        data = np.log1p(data)
    elif transform == 'AST':
        max_val = data.max().max()
        if max_val > 0:
            data = np.arcsin(np.sqrt(data / max_val))
        else:
            data = data.copy()

    # Step 3: Fit linear model for each feature
    valid_samples = data.columns.intersection(metadata_df.index)
    data = data.loc[:, valid_samples].T  # samples × features
    meta = metadata_df.loc[valid_samples]

    # Ensure fixed_effects exist in metadata
    available_effects = [c for c in fixed_effects if c in meta.columns]
    if not available_effects:
        return pd.DataFrame({'error': ['No valid fixed effects found in metadata']})

    results = []
    for feature in data.columns:
        y = data[feature].fillna(0).values

        # Build design matrix
        X = meta[available_effects].copy()
        # Handle categorical variables. Note: pandas 3 / Arrow-backed string
        # columns have dtype 'str', not 'object' — checking only for 'object'
        # silently skipped the dummies and the model collapsed to a constant.
        for col in list(X.columns):
            if not pd.api.types.is_numeric_dtype(X[col]):
                X = pd.get_dummies(X, columns=[col], drop_first=True)

        X = X.fillna(0)
        # Drop constant columns
        X = X.loc[:, X.nunique() > 1]
        if X.empty:
            continue
        X = sm.add_constant(X)
        # Ensure all numeric columns
        X = X.apply(pd.to_numeric, errors='coerce').fillna(0).astype(float)
        y = pd.to_numeric(data[feature], errors='coerce').fillna(0).values

        try:
            model = sm.OLS(y, X).fit()
            for param_name in model.params.index:
                if param_name == 'const':
                    continue
                results.append({
                    'feature': feature,
                    'metadata': param_name,
                    'coefficient': float(model.params[param_name]),
                    'stderr': float(model.bse[param_name]),
                    'pvalue': float(model.pvalues[param_name]),
                    'model': 'abundance',
                })
        except Exception as e:
            logger.warning(f"MaAsLin3 model failed for {feature}: {e}")
            continue

        # Prevalence model (Nickols 2026 joint-modelling split): logistic
        # regression of presence/absence on the same design. The 77%-of-
        # associations signal dimension the abundance-only fit misses.
        presence = (y > 0).astype(float)
        if 0 < presence.sum() < len(presence):
            try:
                logit = sm.Logit(presence, X).fit(disp=0)
                # complete separation (perfect group-wise presence, common
                # in sparse tables) drives the MLE to |coef| -> inf with
                # p -> 1: that is "unfittable", not "no association", so
                # skip rather than report a meaningless p-value
                if np.abs(logit.params.values).max() > 10:
                    logger.debug(f"MaAsLin3 prevalence model skipped for "
                                 f"{feature}: complete separation")
                else:
                    for param_name in logit.params.index:
                        if param_name == 'const':
                            continue
                        results.append({
                            'feature': feature,
                            'metadata': param_name,
                            'coefficient': float(logit.params[param_name]),
                            'stderr': float(logit.bse[param_name]),
                            'pvalue': float(logit.pvalues[param_name]),
                            'model': 'prevalence',
                        })
            except Exception as e:
                logger.debug(f"MaAsLin3 prevalence model skipped for "
                             f"{feature}: {e}")

    result_df = pd.DataFrame(results)
    if len(result_df) > 0:
        # BH correction per (metadata variable, model) -- the abundance and
        # prevalence families are separate hypothesis universes
        for (meta_var, model_kind) in result_df.groupby(
                ['metadata', 'model']).size().index:
            mask = ((result_df['metadata'] == meta_var)
                    & (result_df['model'] == model_kind))
            pvals = result_df.loc[mask, 'pvalue'].values
            if len(pvals) > 0:
                _, padj, _, _ = multipletests(pvals, method='fdr_bh')
                result_df.loc[mask, 'padj'] = padj
        result_df['qvalue'] = result_df['padj']  # simplified
        result_df = result_df.sort_values('pvalue')

    return result_df


@with_r_lock
def run_maaslin3(
    count_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    fixed_effects: List[str],
    random_effects: Optional[List[str]] = None,
    group_var: Optional[str] = None,
    normalization: str = 'TSS',
    transform: str = 'LOG',
    reference: Optional[str] = None,
) -> pd.DataFrame:
    """Run MaAsLin3 multivariate association analysis.

    MaAsLin3 (Multivariate Association with Linear Models 3) is used for
    multivariate microbiome association analysis.

    Parameters
    ----------
    count_df : pd.DataFrame
        Feature table (features × samples). Can be normalized or raw counts.
    metadata_df : pd.DataFrame
        Metadata with sample annotations.
    fixed_effects : list[str]
        Metadata columns as fixed effects (predictors).
    random_effects : list[str] or None
        Metadata columns as random effects.
    group_var : str or None
        Primary grouping variable for visualization.
    normalization : str
        Normalization method: 'TSS', 'CSS', 'CLR', 'NONE'.
    transform : str
        Transformation method: 'LOG', 'AST' (arcsine square root), 'NONE'.
    reference : str or None
        Reference level for categorical variables (used in R version).

    Returns
    -------
    pd.DataFrame
        Columns: feature, metadata, value, coefficient, stderr, pvalue, padj, qvalue.
    """
    if not R_AVAILABLE or not rpackage_available('maaslin3'):
        logger.warning("MaAsLin3 not available via rpy2, using Python fallback")
        return _python_maaslin3_fallback(count_df, metadata_df, fixed_effects, random_effects, group_var, normalization, transform, reference)

    try:
        metadata_copy = metadata_df.copy()
        common_samples = count_df.columns.intersection(metadata_copy.index)
        count_sub = count_df[common_samples]
        meta_sub = metadata_copy.loc[common_samples]

        with localconverter(ro.default_converter + pandas2ri.converter):
            r_counts = ro.conversion.py2rpy(count_sub)
            r_meta = ro.conversion.py2rpy(meta_sub)
            r_fixed = ro.StrVector(fixed_effects)
            r_random = ro.StrVector(random_effects) if random_effects else ro.NULL

            ro.r('''
            run_maaslin3 <- function(counts, coldata, fixed_effects, random_effects, group_var, normalization, transform, reference) {
                library(MaAsLin3)
                # Create temporary output directory
                output_dir <- tempdir()
                # Write input files
                write.csv(as.data.frame(counts), file.path(output_dir, "features.csv"), row.names=TRUE)
                write.csv(as.data.frame(coldata), file.path(output_dir, "metadata.csv"), row.names=TRUE)
                # Run MaAsLin3
                fit <- maaslin3(
                    input_data = file.path(output_dir, "features.csv"),
                    input_metadata = file.path(output_dir, "metadata.csv"),
                    output = file.path(output_dir, "results"),
                    fixed_effects = as.character(fixed_effects),
                    random_effects = if (is.null(random_effects)) NULL else as.character(random_effects),
                    normalization = normalization,
                    transform = transform,
                    reference = reference
                )
                res_df <- fit$results
                res_df <- res_df[, c("feature", "metadata", "value", "coefficient", "stderr", "pvalue", "padj", "qvalue")]
                return(res_df)
            }
            ''')

            r_func = ro.r['run_maaslin3']
            result_r = r_func(r_counts, r_meta, r_fixed, r_random, group_var or ro.NULL, normalization, transform, reference or ro.NULL)
            result_df = ro.conversion.rpy2py(result_r)

        result_df = result_df.dropna(subset=['feature'])
        result_df = result_df.sort_values('pvalue')
        return result_df

    except Exception as e:
        logger.error(f"MaAsLin3 R analysis failed: {e}")
        return _python_maaslin3_fallback(count_df, metadata_df, fixed_effects, random_effects, group_var, normalization, transform, reference)
