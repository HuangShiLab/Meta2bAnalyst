"""
Meta2bAnalyst - the WGCNA engine call that runs inside the R process.

``r_wgcna.r_wgcna`` starts a child process (see ``r_isolated.py``) and that
child calls ``wgcna_session`` here.  The module is therefore deliberately
light: it imports rpy2 and WGCNA only, never the application's R bridge (which
loads seven unrelated R packages at import), so a child starts in a few
seconds.

``blockwiseModules`` takes the correlation function *by name* (``corFnc="cor"``)
and looks it up in the calling frame.  WGCNA attaches S4Vectors/IRanges, whose
``cor`` shadows ``stats::cor`` on the search path, and that S4 generic rejects
WGCNA's own ``weights.x``/``cosine`` arguments ("unused arguments (weights.x =
NULL, ...)").  Binding WGCNA's ``cor`` in the wrapper's frame is what makes the
internal calls resolve to the right function (verified against WGCNA 1.74).
"""
import threading
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

_LOCK = threading.RLock()
_LOADED = False

_R_SOURCE = r'''
m2b.wgcna <- function(x, power, min_module_size, merge_cut_height, network_type, cor_method,
                      max_block_size, sft_cut, sft_max_power, stage_seconds, progress_file) {
  on.exit(setTimeLimit())
  # progress markers for the parent: a stage R never leaves shows where a run got stuck
  mark <- function(s) {
    if (!is.null(progress_file))
      cat(format(Sys.time(), "%Y-%m-%d %H:%M:%S"), s, "\n", sep = " ",
          file = progress_file, append = TRUE)
  }
  # see the module docstring: the internal lookups of `cor` must find WGCNA's own
  cor <- WGCNA::cor
  dat <- as.matrix(x)
  notes <- character(0)
  sft_table <- NULL

  if (is.null(power)) {
    mark("pickSoftThreshold")
    setTimeLimit(elapsed = stage_seconds)
    # pickSoftThreshold prints its fit table even with verbose = 0: keep it out of the logs
    sft <- tryCatch(
      capture.output(
        res <- WGCNA::pickSoftThreshold(dat, powerVector = seq_len(sft_max_power),
                                        networkType = network_type, RsquaredCut = sft_cut, verbose = 0),
        type = "output"),
      error = function(e) e)
    if (!inherits(sft, "error")) sft <- res
    setTimeLimit()
    mark("pickSoftThreshold done")
    if (inherits(sft, "error")) {
      notes <- c(notes, paste("scale-free topology fit failed (", conditionMessage(sft), "); using power 6", sep = ""))
      power <- 6L
    } else {
      fi <- sft$fitIndices
      sft_table <- data.frame(power = as.integer(fi$Power), scale_free_r2 = as.numeric(fi$SFT.R.sq),
                              slope = as.numeric(fi$slope), mean_connectivity = as.numeric(fi$mean.k.))
      if (is.null(sft$powerEstimate) || !is.finite(sft$powerEstimate)) {
        notes <- c(notes, paste0("no soft-threshold power reaches the scale-free fit cut-off (R2 >= ",
                                 sft_cut, "); using power 6 instead"))
        power <- 6L
      } else {
        power <- as.integer(sft$powerEstimate)
      }
    }
  }

  tom_type <- if (network_type == "signed") "signed" else "unsigned"
  cor_options <- if (cor_method == "spearman") "use = 'p', method = 'spearman'" else "use = 'p'"
  mark("blockwiseModules")
  setTimeLimit(elapsed = stage_seconds)
  net <- tryCatch(
    WGCNA::blockwiseModules(dat, power = power, networkType = network_type, TOMType = tom_type,
                            minModuleSize = min_module_size, mergeCutHeight = merge_cut_height,
                            numericLabels = TRUE, saveTOMs = FALSE, verbose = 0,
                            maxBlockSize = max_block_size, corType = "pearson", corOptions = cor_options),
    error = function(e) e)
  setTimeLimit()
  mark("blockwiseModules done")
  if (inherits(net, "error")) stop(conditionMessage(net), call. = FALSE)

  mark("assembly")
  dend <- net$dendrograms[[1]]
  genes <- net$blockGenes[[1]]
  mes <- as.data.frame(net$MEs)
  mes$sample <- rownames(net$MEs)
  list(
    labels = as.integer(net$colors),
    colors = as.character(WGCNA::labels2colors(net$colors)),
    unmerged_labels = as.integer(net$unmergedColors),
    merge = as.matrix(dend$merge),
    height = as.numeric(dend$height),
    order = as.integer(dend$order),
    leaf_genes = as.integer(genes[dend$order]),
    good_samples = as.logical(net$goodSamples),
    good_genes = as.logical(net$goodGenes),
    mes = mes,
    power = as.integer(power),
    sft_table = sft_table,
    notes = notes,
    version = as.character(utils::packageVersion("WGCNA"))
  )
}
'''

#: WGCNA's own guidance: module detection needs at least ~15 samples
MIN_SAMPLES_WGCNA = 15


def _set_converter() -> bool:
    """rpy2 keeps its conversion rules in a ContextVar that thread workers do
    not inherit; set the default converter for the current thread."""
    try:
        import rpy2.robjects as ro
        from rpy2.robjects import conversion as _conv

        if getattr(_conv, "converter_ctx", None) is not None:
            _conv.converter_ctx.set(ro.default_converter)
        return True
    except Exception:
        return False


def _ensure_functions() -> bool:
    global _LOADED
    if _LOADED:
        return True
    import rpy2.robjects as ro
    from rpy2.robjects.packages import importr

    with _LOCK:
        importr("WGCNA")
        ro.r(_R_SOURCE)
        _LOADED = True
    return True


def wgcna_session(
    data: pd.DataFrame,
    power: Optional[int] = None,
    min_module_size: int = 10,
    merge_cut_height: float = 0.25,
    network_type: str = "unsigned",
    correlation: str = "pearson",
    max_block_size: int = 5000,
    sft_cut: float = 0.80,
    stage_seconds: float = 300.0,
    progress_file: Optional[str] = None,
) -> Dict[str, Any]:
    """``WGCNA::blockwiseModules`` on one feature table (samples x features).

    R's own ``setTimeLimit`` bounds each stage at ``stage_seconds`` wherever R
    checks for interrupts; the hard limit lives in the parent process.
    """
    import rpy2.robjects as ro
    from rpy2.robjects import pandas2ri
    from rpy2.robjects.conversion import localconverter

    if data.shape[0] < MIN_SAMPLES_WGCNA:
        raise ValueError(
            f"WGCNA needs at least {MIN_SAMPLES_WGCNA} samples to fit co-expression modules; "
            f"the table has {data.shape[0]}"
        )
    _ensure_functions()
    _set_converter()
    with _LOCK, localconverter(ro.default_converter + pandas2ri.converter):
        try:
            out = ro.globalenv["m2b.wgcna"](
                data, ro.NULL if power is None else int(power), int(min_module_size),
                float(merge_cut_height), str(network_type), str(correlation), int(max_block_size),
                float(sft_cut), 15, float(stage_seconds),
                ro.NULL if not progress_file else str(progress_file),
            )
        except Exception as exc:
            raise RuntimeError(f"WGCNA failed: {exc}") from exc
        res = {str(k): v for k, v in out.items()}
    mes = res["mes"] if isinstance(res["mes"], pd.DataFrame) else pd.DataFrame(np.asarray(res["mes"]))
    res["mes"] = mes
    res["labels"] = [int(v) for v in np.asarray(res["labels"]).ravel().tolist()]
    res["unmerged_labels"] = [int(v) for v in np.asarray(res["unmerged_labels"]).ravel().tolist()]
    res["colors"] = [str(v) for v in np.asarray(res["colors"]).ravel().tolist()]
    res["power"] = int(np.asarray(res["power"]).ravel()[0])
    res["notes"] = [str(v) for v in np.asarray(res["notes"]).ravel().tolist()]
    res["version"] = str(np.asarray(res["version"]).ravel()[0])
    sft = res.get("sft_table")
    if sft is None or not isinstance(sft, pd.DataFrame):
        res["sft_table"] = None
    else:
        res["sft_table"] = pd.DataFrame(sft).replace({np.nan: None})
    return res
