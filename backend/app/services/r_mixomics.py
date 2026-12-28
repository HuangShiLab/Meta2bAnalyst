"""
Meta2bAnalyst - mixOmics engines (R) for the DIABLO and sPLS modules.

mixOmics has been part of the platform image all along, but nothing called it:
the ``diablo`` module pushed a concatenation of the two blocks through sklearn's
PLSRegression, which is not the DIABLO multi-block algorithm.  This module is
the only place that talks to mixOmics, through rpy2, so the calling services
stay importable on hosts without R and can fall back to a disclosed
approximation there.

Each call runs one R function that receives data frames and scalars and returns
data frames and vectors; nothing else crosses the rpy2 boundary.  The public
entry points (``r_block_splsda``, ``r_spls``) run that R function in a
short-lived child process with a hard wall-clock limit (``r_isolated.py``);
the ``*_session`` functions are the in-process form the child calls, serialised
on ``R_LOCK`` when a caller opts out of isolation with ``M2B_R_IN_PROCESS=1``.

The DIABLO call follows the mixOmics workflow (Singh et al., Bioinformatics
2019;35:3055-3062): the number of components is read off the cross-validated
balanced error rate of the unsparse model, the number of features selected per
component (keepX) is tuned by ``tune.block.splsda`` when asked, and the final
``block.splsda`` is assessed with repeated M-fold cross-validation.
"""
import json
import logging
import threading
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from app.services.r_analysis import (
    R_LOCK,
    ensure_rpy2_thread_context,
    rpackage_available,
    rpy2_available,
)
from app.services.r_isolated import isolation_enabled, run_isolated

#: start-up margin added to the R stage budgets for the hard limit
_HARD_LIMIT_MARGIN_SECONDS = 120

logger = logging.getLogger(__name__)

MIXOMICS_VERSION: Optional[str] = None

#: Functions are defined in the R session once; guarded by its own lock so two
#: threads cannot evaluate the source at the same time.
_LOAD_LOCK = threading.Lock()
_LOADED = False


#: R source.  ``stage_seconds`` bounds each of the three stages separately
#: (component selection, keepX tuning, final fit) with ``setTimeLimit`` so a
#: slow tuning step degrades to untuned defaults instead of taking the whole
#: call down.
_R_SOURCE = r'''
m2b.pick_ncomp <- function(ber, tol) {
  # smallest number of components after which the balanced error rate stops
  # improving by at least ``tol``; the largest candidate if it never does
  K <- length(ber)
  for (k in seq_len(K - 1)) {
    if (!is.finite(ber[k + 1]) || ber[k] - ber[k + 1] < tol) return(k)
  }
  K
}

m2b.diablo <- function(x1, x2, y, ncomp, kx1, kx2, design_value, scheme, folds, nrepeat,
                       seed, tune, test_keepx, default_keep, max_comp, stage_seconds) {
  on.exit(setTimeLimit())
  X <- list(block1 = as.matrix(x1), block2 = as.matrix(x2))
  Y <- factor(y)
  design <- matrix(design_value, ncol = 2, nrow = 2, dimnames = list(names(X), names(X)))
  diag(design) <- 0
  notes <- character(0)
  # mixOmics refuses a block that holds a near-zero-variance feature ("There are features with
  # zero variance in block ..."): a sparse feature is constant inside a training fold. Remove them
  # by mixOmics' own rule before any stage, and return their names so the caller can report them.
  nzv1 <- mixOmics::nearZeroVar(X$block1); nzv2 <- mixOmics::nearZeroVar(X$block2)
  removed1 <- colnames(X$block1)[nzv1$Position]; removed2 <- colnames(X$block2)[nzv2$Position]
  if (length(nzv1$Position)) X$block1 <- X$block1[, -nzv1$Position, drop = FALSE]
  if (length(nzv2$Position)) X$block2 <- X$block2[, -nzv2$Position, drop = FALSE]
  if (length(removed1) || length(removed2))
    notes <- c(notes, paste0("near-zero-variance features removed before fitting (mixOmics::nearZeroVar): ",
                             "block1 ", length(removed1), ", block2 ", length(removed2)))
  set.seed(seed)

  # ---- stage 1: number of components ------------------------------------
  ncomp_table <- NULL
  if (is.null(ncomp)) {
    set.seed(seed)
    setTimeLimit(elapsed = stage_seconds)
    picked <- tryCatch({
      base <- mixOmics::block.plsda(X, Y, ncomp = max_comp, design = design, scheme = scheme)
      p0 <- mixOmics::perf(base, validation = "Mfold", folds = folds, nrepeat = nrepeat,
                           progressBar = FALSE)
      rate <- p0$AveragedPredict.error.rate
      data.frame(component = seq_len(max_comp),
                 balanced_error_rate = as.numeric(rate["Overall.BER", ]),
                 error_rate = as.numeric(rate["Overall.ER", ]))
    }, error = function(e) e)
    setTimeLimit()
    if (inherits(picked, "error")) {
      ncomp <- min(2L, max_comp)
      notes <- c(notes, paste("component selection failed (", conditionMessage(picked),
                              "); using ", ncomp, sep = ""))
    } else {
      ncomp_table <- picked
      ncomp <- m2b.pick_ncomp(picked$balanced_error_rate, 0.01)
    }
  }
  ncomp <- as.integer(min(ncomp, max_comp))
  # a single keepX value applies to every component
  if (!is.null(kx1) && length(kx1) == 1) kx1 <- rep(kx1, ncomp)
  if (!is.null(kx2) && length(kx2) == 1) kx2 <- rep(kx2, ncomp)

  # ---- stage 2: features per component (keepX) ---------------------------
  tuning_table <- NULL
  tuned <- FALSE
  if (tune && (is.null(kx1) || is.null(kx2))) {
    set.seed(seed)
    setTimeLimit(elapsed = stage_seconds)
    tk1 <- unique(test_keepx[test_keepx >= 1 & test_keepx <= ncol(X$block1)])
    tk2 <- unique(test_keepx[test_keepx >= 1 & test_keepx <= ncol(X$block2)])
    if (length(tk1) == 0) tk1 <- min(5L, ncol(X$block1))
    if (length(tk2) == 0) tk2 <- min(5L, ncol(X$block2))
    tn <- tryCatch(
      mixOmics::tune.block.splsda(X, Y, ncomp = ncomp, test.keepX = list(block1 = tk1, block2 = tk2),
                                  design = design, scheme = scheme, validation = "Mfold",
                                  folds = folds, nrepeat = nrepeat, progressBar = FALSE),
      error = function(e) e)
    setTimeLimit()
    if (inherits(tn, "error")) {
      notes <- c(notes, paste("keepX tuning skipped (", conditionMessage(tn), ")", sep = ""))
    } else {
      # a block the caller fixed stays fixed; only the missing sizes are tuned
      if (is.null(kx1)) kx1 <- pmin(as.integer(round(tn$choice.keepX$block1)), ncol(X$block1))
      if (is.null(kx2)) kx2 <- pmin(as.integer(round(tn$choice.keepX$block2)), ncol(X$block2))
      tuned <- TRUE
    }
  }
  if (is.null(kx1)) kx1 <- rep(min(default_keep, ncol(X$block1)), ncomp)
  if (is.null(kx2)) kx2 <- rep(min(default_keep, ncol(X$block2)), ncomp)
  kx1 <- pmin(as.integer(kx1), ncol(X$block1))[seq_len(ncomp)]
  kx2 <- pmin(as.integer(kx2), ncol(X$block2))[seq_len(ncomp)]
  if (tuned) {
    # what the fitted model actually uses, tuned or fixed per block
    tuning_table <- data.frame(block = rep(c("block1", "block2"), each = ncomp),
                               component = rep(seq_len(ncomp), times = 2),
                               keepX = c(kx1, kx2))
  }

  # ---- stage 3: final model and repeated cross-validation ----------------
  # the budget guards the open-ended search stages; the fit itself keeps a floor
  setTimeLimit(elapsed = max(stage_seconds, 60))
  fitted <- tryCatch({
    res <- mixOmics::block.splsda(X, Y, ncomp = ncomp, keepX = list(block1 = kx1, block2 = kx2),
                                  design = design, scheme = scheme)
    pf <- mixOmics::perf(res, validation = "Mfold", folds = folds, nrepeat = nrepeat,
                         progressBar = FALSE)
    list(res = res, pf = pf)
  }, error = function(e) e)
  setTimeLimit()
  if (inherits(fitted, "error")) stop(conditionMessage(fitted), call. = FALSE)
  res <- fitted$res
  pf <- fitted$pf
  comps <- paste0("comp", seq_len(ncomp))

  with_feature <- function(m, features) {
    d <- data.frame(feature = features, as.data.frame(m, check.names = FALSE), check.names = FALSE)
    names(d)[-1] <- comps
    d
  }
  with_sample <- function(m, samples) {
    d <- data.frame(sample = samples, as.data.frame(m, check.names = FALSE), check.names = FALSE)
    names(d)[-1] <- comps
    d
  }
  # error rates per block: components in rows, distances in columns
  distance_table <- function(m, label) {
    if (is.null(m)) return(NULL)   # e.g. no spread with a single repeat
    d <- as.data.frame(t(as.matrix(m)), check.names = FALSE)
    names(d) <- comps
    d[[label]] <- colnames(m)
    d[, c(label, comps), drop = FALSE]
  }
  # averaged / per-class error rates: measures in rows, components in columns
  measure_table <- function(m, label) {
    if (is.null(m)) return(NULL)
    d <- as.data.frame(m, check.names = FALSE)
    names(d) <- comps
    d[[label]] <- rownames(m)
    d[, c(label, comps), drop = FALSE]
  }
  # majority vote over the repeats at the last component
  votes <- sapply(pf$AveragedPredict.class, function(m) m[, ncol(m)])
  predicted <- apply(votes, 1, function(v) {
    t <- table(v)
    names(t)[which.max(t)]
  })
  confusion <- as.data.frame(table(observed = Y, predicted = factor(predicted, levels = levels(Y))))

  list(
    ncomp = ncomp, keep1 = as.integer(kx1), keep2 = as.integer(kx2),
    variates1 = with_sample(res$variates$block1, rownames(X$block1)),
    variates2 = with_sample(res$variates$block2, rownames(X$block2)),
    loadings1 = with_feature(res$loadings$block1, colnames(X$block1)),
    loadings2 = with_feature(res$loadings$block2, colnames(X$block2)),
    explained1 = as.numeric(res$prop_expl_var$block1),
    explained2 = as.numeric(res$prop_expl_var$block2),
    error_rate1 = distance_table(pf$error.rate$block1, "distance"),
    error_rate2 = distance_table(pf$error.rate$block2, "distance"),
    error_rate_sd1 = distance_table(pf$error.rate.sd$block1, "distance"),
    error_rate_sd2 = distance_table(pf$error.rate.sd$block2, "distance"),
    averaged_error = measure_table(pf$AveragedPredict.error.rate, "measure"),
    weighted_error = measure_table(pf$WeightedPredict.error.rate, "measure"),
    per_class_error1 = measure_table(pf$error.rate.per.class$block1$centroids.dist, "class"),
    per_class_error2 = measure_table(pf$error.rate.per.class$block2$centroids.dist, "class"),
    predicted = data.frame(sample = rownames(X$block1), predicted = predicted,
                           observed = as.character(Y), stringsAsFactors = FALSE),
    confusion = confusion, ncomp_table = ncomp_table, tuning_table = tuning_table,
    notes = notes, classes = levels(Y), version = as.character(utils::packageVersion("mixOmics")),
    removed1 = removed1, removed2 = removed2
  )
}

m2b.spls <- function(x, y, ncomp, kx, ky, folds, nrepeat, seed, tune, test_kx, test_ky,
                     default_keep, stage_seconds) {
  on.exit(setTimeLimit())
  X <- as.matrix(x)
  Ym <- as.matrix(y)
  notes <- character(0)
  nzvx <- mixOmics::nearZeroVar(X); nzvy <- mixOmics::nearZeroVar(Ym)
  removed_x <- colnames(X)[nzvx$Position]; removed_y <- colnames(Ym)[nzvy$Position]
  if (length(nzvx$Position)) X <- X[, -nzvx$Position, drop = FALSE]
  if (length(nzvy$Position)) Ym <- Ym[, -nzvy$Position, drop = FALSE]
  if (length(removed_x) || length(removed_y))
    notes <- c(notes, paste0("near-zero-variance features removed before fitting (mixOmics::nearZeroVar): ",
                             "x ", length(removed_x), ", y ", length(removed_y)))
  tuning_table <- NULL
  tuned <- FALSE
  set.seed(seed)
  if (tune && (is.null(kx) || is.null(ky))) {
    setTimeLimit(elapsed = stage_seconds)
    tkx <- unique(test_kx[test_kx >= 1 & test_kx <= ncol(X)])
    tky <- unique(test_ky[test_ky >= 1 & test_ky <= ncol(Ym)])
    if (length(tkx) == 0) tkx <- min(5L, ncol(X))
    if (length(tky) == 0) tky <- min(5L, ncol(Ym))
    tn <- tryCatch(
      mixOmics::tune.spls(X, Ym, ncomp = ncomp, test.keepX = tkx, test.keepY = tky,
                          validation = "Mfold", folds = folds, nrepeat = nrepeat,
                          progressBar = FALSE),
      error = function(e) e)
    setTimeLimit()
    if (inherits(tn, "error")) {
      notes <- c(notes, paste("tuning skipped (", conditionMessage(tn), ")", sep = ""))
    } else {
      # a side the caller fixed stays fixed; only the missing sizes are tuned
      if (is.null(kx)) kx <- as.integer(round(tn$choice.keepX))
      if (is.null(ky)) ky <- as.integer(round(tn$choice.keepY))
      tuned <- TRUE
    }
  }
  if (is.null(kx)) kx <- rep(min(default_keep, ncol(X)), ncomp)
  if (is.null(ky)) ky <- rep(min(default_keep, ncol(Ym)), ncomp)
  if (length(kx) == 1) kx <- rep(kx, ncomp)
  if (length(ky) == 1) ky <- rep(ky, ncomp)
  kx <- pmin(as.integer(kx)[seq_len(ncomp)], ncol(X))
  ky <- pmin(as.integer(ky)[seq_len(ncomp)], ncol(Ym))
  if (tuned) {
    # what the fitted model actually uses, tuned or fixed per side
    tuning_table <- data.frame(component = rep(seq_len(ncomp), times = 2),
                               block = rep(c("X", "Y"), each = ncomp),
                               keep = c(kx, ky))
  }

  setTimeLimit(elapsed = max(stage_seconds, 60))
  fitted <- tryCatch({
    res <- mixOmics::spls(X, Ym, ncomp = ncomp, keepX = kx, keepY = ky, mode = "regression")
    pf <- mixOmics::perf(res, validation = "Mfold", folds = folds, nrepeat = nrepeat,
                         progressBar = FALSE)
    list(res = res, pf = pf)
  }, error = function(e) e)
  setTimeLimit()
  if (inherits(fitted, "error")) stop(conditionMessage(fitted), call. = FALSE)
  res <- fitted$res
  pf <- fitted$pf
  comps <- paste0("comp", seq_len(ncomp))

  tagged <- function(m, label, values) {
    d <- data.frame(as.data.frame(m, check.names = FALSE), check.names = FALSE)
    names(d) <- comps
    d[label] <- values
    d[, c(label, comps)]
  }
  summary_of <- function(s) {
    d <- as.data.frame(s)
    out <- data.frame(feature = character(0), component = integer(0), mean = numeric(0),
                      sd = numeric(0), stringsAsFactors = FALSE)
    if (is.null(d) || !all(c("feature", "comp", "mean") %in% names(d))) return(out)
    out <- data.frame(feature = as.character(d$feature), component = as.integer(d$comp),
                      mean = as.numeric(d$mean), sd = as.numeric(d$sd), stringsAsFactors = FALSE)
    out
  }
  # stability is a list with one named vector per component (sorted by stability)
  stability_long <- function(s) {
    if (is.null(s)) return(NULL)
    do.call(rbind, lapply(seq_along(s), function(k) {
      data.frame(feature = as.character(names(s[[k]])), component = k,
                 stability = as.numeric(s[[k]]), stringsAsFactors = FALSE)
    }))
  }
  list(
    ncomp = ncomp, keep_x = as.integer(kx), keep_y = as.integer(ky),
    variates_x = tagged(res$variates$X, "sample", rownames(X)),
    variates_y = tagged(res$variates$Y, "sample", rownames(Ym)),
    loadings_x = tagged(res$loadings$X, "feature", colnames(X)),
    loadings_y = tagged(res$loadings$Y, "feature", colnames(Ym)),
    explained_x = as.numeric(res$prop_expl_var$X),
    explained_y = as.numeric(res$prop_expl_var$Y),
    component_correlation = as.data.frame(cor(res$variates$X, res$variates$Y)),
    r2 = summary_of(pf$measures$R2$summary),
    q2 = summary_of(pf$measures$Q2$summary),
    q2_total = summary_of(pf$measures$Q2.total$summary),
    stability_x = stability_long(pf$features$stability.X),
    stability_y = stability_long(pf$features$stability.Y),
    cor_tpred = summary_of(pf$measures$cor.tpred$summary),
    tuning_table = tuning_table, notes = notes,
    version = as.character(utils::packageVersion("mixOmics")),
    removed_x = removed_x, removed_y = removed_y
  )
}
'''


def mixomics_available() -> bool:
    """Whether the R package mixOmics can be reached from this process."""
    return rpy2_available() and rpackage_available("mixOmics")


def _ensure_functions() -> bool:
    """Define the R helper functions once per R session."""
    global _LOADED
    if not mixomics_available():
        return False
    with _LOAD_LOCK:
        if _LOADED:
            return True
        if not ensure_rpy2_thread_context():
            return False
        import rpy2.robjects as ro

        with R_LOCK:
            ro.r(_R_SOURCE)
        _LOADED = True
    return True


def _call(function_name: str, *args) -> Dict[str, Any]:
    """Run one of the R functions above and return its list as Python objects."""
    if not _ensure_functions():
        raise RuntimeError(
            "the R package mixOmics is not available in this environment, so the "
            "published method cannot be run here"
        )
    import rpy2.robjects as ro
    from rpy2.robjects import pandas2ri
    from rpy2.robjects.conversion import localconverter

    with R_LOCK:
        ensure_rpy2_thread_context()
        with localconverter(ro.default_converter + pandas2ri.converter):
            try:
                out = ro.globalenv[function_name](*args)
            except Exception as exc:  # rpy2 raises RRuntimeError, a subclass
                raise RuntimeError(f"mixOmics failed: {exc}") from exc
            return {str(k): _clean_null(v) for k, v in out.items()}


def _as_dict_list(table: Any) -> Optional[List[Dict[str, Any]]]:
    """R data frame (already a pandas frame or array) -> list of row dicts, or None."""
    table = _clean_null(table)
    if table is None:
        return None
    frame = table if isinstance(table, pd.DataFrame) else pd.DataFrame(np.asarray(table))
    return sanitize_frame(frame)


def sanitize_frame(frame: pd.DataFrame) -> List[Dict[str, Any]]:
    """Rows of ``frame`` as plain Python types (JSON-safe)."""
    records = frame.to_dict(orient="records")
    return json.loads(json.dumps(records, default=_json_default))


def _json_default(value: Any) -> Any:
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        value = float(value)
    if isinstance(value, float) and (np.isnan(value) or np.isinf(value)):
        return None
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    return str(value)


def _clean_null(table: Any) -> Any:
    """Replace R NULL with None, leaving converted frames and arrays alone."""
    if table is None:
        return None
    try:
        import rpy2.rinterface_lib.sexp as _sexp

        if isinstance(table, _sexp.NULLType):
            return None
    except Exception:  # pragma: no cover - rpy2 absent
        return None
    return table


def _scalar(values: Any) -> Any:
    """Single-element R vector -> Python scalar."""
    flat = np.asarray(values).ravel().tolist()
    return flat[0] if flat else None


def _str_list(values: Any) -> List[str]:
    if values is None:
        return []
    return [str(v) for v in np.asarray(values).ravel().tolist()]


def _int_list(values: Any) -> List[int]:
    if values is None:
        return []
    return [int(v) for v in np.asarray(values).ravel().tolist()]


def _int_seq(values: Any) -> Optional[List[int]]:
    """None, one number or a list of numbers -> list of ints (None stays None)."""
    if values is None or values == "" or values == 0:
        return None
    items = values if isinstance(values, (list, tuple, np.ndarray)) else [values]
    return [int(float(v)) for v in items]


def _float_list(values: Any) -> List[float]:
    if values is None:
        return []
    return [float(v) for v in np.asarray(values).ravel().tolist()]


def block_splsda_session(
    x1: pd.DataFrame,
    x2: pd.DataFrame,
    y: Sequence[str],
    ncomp: Optional[int] = None,
    keep_x: Optional[Sequence[int]] = None,
    keep_y: Optional[Sequence[int]] = None,
    design_value: float = 1.0,
    scheme: str = "horst",
    folds: int = 5,
    nrepeat: int = 3,
    seed: int = 42,
    tune: bool = False,
    test_keep_x: Sequence[int] = (5, 10, 15, 20),
    default_keep: int = 10,
    stage_seconds: float = 300.0,
) -> Dict[str, Any]:
    """mixOmics DIABLO (``block.splsda``) on two blocks, with repeated M-fold CV.

    Args:
        x1, x2: Blocks, samples x features, same samples in the same order.
        y: Group label per sample.
        ncomp: Number of components; ``None`` selects it from the
            cross-validated balanced error rate of the unsparse model.
        keep_x, keep_y: Features selected per component in block 1 / block 2.
            ``None`` for one block leaves that block's choice to ``tune`` and,
            failing that, to ``default_keep``; a block the caller fixes is never
            overridden by tuning.
        design_value: Off-diagonal of the block design: 1 couples the blocks
            fully (the supervised DIABLO setting), 0 makes them independent.
        folds, nrepeat: M-fold cross-validation layout for ``perf``/``tune``.
        tune: Tune keepX with ``tune.block.splsda`` over ``test_keep_x``.
        stage_seconds: Time budget for each of the three stages.
    """
    import rpy2.robjects as ro

    keep_x, keep_y = _int_seq(keep_x), _int_seq(keep_y)
    labels = [str(v) for v in y]
    counts = pd.Series(labels).value_counts()
    if len(counts) < 2:
        raise ValueError("DIABLO needs at least two classes in group_column")
    if counts.min() < 2:
        raise ValueError(
            "DIABLO cross-validation needs at least 2 samples per class; class "
            f"'{counts.idxmin()}' has {int(counts.min())}"
        )
    folds = int(max(2, min(int(folds), int(counts.min()))))
    nrepeat = int(max(1, int(nrepeat)))
    max_comp = int(max(2, min(6, len(labels) - 2, min(x1.shape[1], x2.shape[1]))))
    if ncomp is not None:
        ncomp = int(max(1, min(int(ncomp), max_comp)))

    # the rpy2 vector constructors below allocate through the embedded R: like
    # the R call itself they must run under R_LOCK or two threads corrupt it
    with R_LOCK:
        out = _call(
            "m2b.diablo",
            x1, x2, ro.StrVector(labels), ro.NULL if ncomp is None else ncomp,
            ro.NULL if keep_x is None else ro.IntVector(keep_x),
            ro.NULL if keep_y is None else ro.IntVector(keep_y),
            float(design_value), str(scheme), folds, nrepeat, int(seed), bool(tune),
            ro.IntVector([int(v) for v in test_keep_x]), int(default_keep), max_comp,
            float(stage_seconds),
        )
    out["ncomp"] = int(_scalar(out["ncomp"]))
    out["keep1"], out["keep2"] = _int_list(out["keep1"]), _int_list(out["keep2"])
    out["explained1"], out["explained2"] = _float_list(out["explained1"]), _float_list(out["explained2"])
    out["classes"] = _str_list(out["classes"])
    out["notes"] = _str_list(out["notes"])
    out["removed1"], out["removed2"] = _str_list(out["removed1"]), _str_list(out["removed2"])
    out["version"] = str(_scalar(out["version"]))
    for key in ("ncomp_table", "tuning_table"):
        out[key] = _as_dict_list(_clean_null(out[key]))
    return out


def spls_session(
    x: pd.DataFrame,
    y: pd.DataFrame,
    ncomp: int = 2,
    keep_x: Optional[Sequence[int]] = None,
    keep_y: Optional[Sequence[int]] = None,
    folds: int = 5,
    nrepeat: int = 3,
    seed: int = 42,
    tune: bool = False,
    test_keep_x: Sequence[int] = (5, 10, 15, 20),
    test_keep_y: Sequence[int] = (5, 10, 15, 20),
    default_keep: int = 10,
    stage_seconds: float = 300.0,
) -> Dict[str, Any]:
    """mixOmics sPLS (``spls``, regression mode) between two blocks.

    Args:
        x, y: Blocks, samples x features, same samples in the same order.
        ncomp: Number of components.
        keep_x, keep_y: Features selected per component in X / Y; ``None``
            leaves the choice to ``tune`` and, failing that, to ``default_keep``.
    """
    import rpy2.robjects as ro

    keep_x, keep_y = _int_seq(keep_x), _int_seq(keep_y)
    n = x.shape[0]
    folds = int(max(2, min(int(folds), n // 2)))
    nrepeat = int(max(1, int(nrepeat)))
    ncomp = int(max(1, min(int(ncomp), n - 2, x.shape[1], y.shape[1])))
    # same as r_block_splsda: build the vectors under R_LOCK (thread safety)
    with R_LOCK:
        out = _call(
            "m2b.spls",
            x, y, ncomp,
            ro.NULL if keep_x is None else ro.IntVector(keep_x),
            ro.NULL if keep_y is None else ro.IntVector(keep_y),
            folds, nrepeat, int(seed), bool(tune),
            ro.IntVector([int(v) for v in test_keep_x]),
            ro.IntVector([int(v) for v in test_keep_y]),
            int(default_keep), float(stage_seconds),
        )
    out["ncomp"] = int(_scalar(out["ncomp"]))
    for key in ("keep_x", "keep_y"):
        out[key] = _int_list(out[key])
    for key in ("explained_x", "explained_y"):
        out[key] = _float_list(out[key])
    out["notes"] = _str_list(out["notes"])
    out["removed_x"], out["removed_y"] = _str_list(out["removed_x"]), _str_list(out["removed_y"])
    out["version"] = str(_scalar(out["version"]))
    out["tuning_table"] = _as_dict_list(_clean_null(out["tuning_table"]))
    for key in ("r2", "q2", "q2_total", "cor_tpred", "stability_x", "stability_y"):
        out[key] = _as_dict_list(_clean_null(out[key])) or []
    corr = _clean_null(out["component_correlation"])
    if isinstance(corr, pd.DataFrame):
        out["component_correlation"] = [[float(v) for v in row] for row in corr.values.tolist()]
    elif corr is not None:
        out["component_correlation"] = [[float(v) for v in row] for row in np.asarray(corr).tolist()]
    else:
        out["component_correlation"] = []
    return out


# ─────────────────────────────── public entry points (isolated R process)


def _run(session_name: str, args: tuple, kwargs: Dict[str, Any], stage_seconds: float,
         n_stages: int, label: str, hard_timeout: Optional[float]) -> Dict[str, Any]:
    if not mixomics_available():
        raise RuntimeError(
            "the R package mixOmics is not available in this environment, so the "
            "published method cannot be run here"
        )
    if not isolation_enabled():
        return globals()[session_name](*args, **kwargs)
    limit = (float(hard_timeout) if hard_timeout
             else n_stages * float(stage_seconds) + _HARD_LIMIT_MARGIN_SECONDS)
    return run_isolated("app.services.r_mixomics", session_name, args, kwargs, limit, label)


def r_block_splsda(
    x1: pd.DataFrame,
    x2: pd.DataFrame,
    y: Sequence[str],
    ncomp: Optional[int] = None,
    keep_x: Optional[Sequence[int]] = None,
    keep_y: Optional[Sequence[int]] = None,
    design_value: float = 1.0,
    scheme: str = "horst",
    folds: int = 5,
    nrepeat: int = 3,
    seed: int = 42,
    tune: bool = False,
    test_keep_x: Sequence[int] = (5, 10, 15, 20),
    default_keep: int = 10,
    stage_seconds: float = 300.0,
    hard_timeout: Optional[float] = None,
) -> Dict[str, Any]:
    """mixOmics DIABLO (``block.splsda``); see ``block_splsda_session``.

    Runs in a child process with a hard wall-clock limit (``hard_timeout``,
    default three stage budgets plus a start-up margin); a ``TimeoutError``
    means the R run was stopped.
    """
    return _run(
        "block_splsda_session", (x1, x2, [str(v) for v in y]),
        dict(ncomp=ncomp, keep_x=keep_x, keep_y=keep_y, design_value=design_value, scheme=scheme,
             folds=folds, nrepeat=nrepeat, seed=seed, tune=tune, test_keep_x=test_keep_x,
             default_keep=default_keep, stage_seconds=stage_seconds),
        stage_seconds, 3, "mixOmics DIABLO", hard_timeout)


def r_spls(
    x: pd.DataFrame,
    y: pd.DataFrame,
    ncomp: int = 2,
    keep_x: Optional[Sequence[int]] = None,
    keep_y: Optional[Sequence[int]] = None,
    folds: int = 5,
    nrepeat: int = 3,
    seed: int = 42,
    tune: bool = False,
    test_keep_x: Sequence[int] = (5, 10, 15, 20),
    test_keep_y: Sequence[int] = (5, 10, 15, 20),
    default_keep: int = 10,
    stage_seconds: float = 300.0,
    hard_timeout: Optional[float] = None,
) -> Dict[str, Any]:
    """mixOmics sPLS (``spls``); see ``spls_session``.

    Runs in a child process with a hard wall-clock limit, like ``r_block_splsda``.
    """
    return _run(
        "spls_session", (x, y),
        dict(ncomp=ncomp, keep_x=keep_x, keep_y=keep_y, folds=folds, nrepeat=nrepeat, seed=seed,
             tune=tune, test_keep_x=test_keep_x, test_keep_y=test_keep_y, default_keep=default_keep,
             stage_seconds=stage_seconds),
        stage_seconds, 3, "mixOmics sPLS", hard_timeout)
