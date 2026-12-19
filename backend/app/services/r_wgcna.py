"""
Meta2bAnalyst - WGCNA engine (R).

The R package WGCNA has been part of the platform image all along while the
``wgcna`` module ran a correlation matrix with a simplified tree cut.  This
module is the only place that reaches ``WGCNA::blockwiseModules`` and
``WGCNA::pickSoftThreshold``, so ``services/wgcna.py`` stays importable where R
is absent and can fall back to its disclosed approximation there.

The R call itself runs in a short-lived child process (``r_isolated.py``):
``r_wgcna`` pickles the table and the options, ``r_wgcna_core.wgcna_session``
does the work, and the parent enforces a hard wall-clock limit.  R's own
``setTimeLimit`` only fires where R checks for interrupts, so on its own it
cannot stop a run that is stuck inside C code.  The child also writes progress
markers, so a stopped run reports the stage it reached.

``blockwiseModules`` takes the correlation function *by name* (``corFnc="cor"``)
and looks it up in the calling frame; see ``r_wgcna_core`` for why the wrapper
binds WGCNA's own ``cor`` (verified against WGCNA 1.74).
"""
import logging
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np

from app.services.r_analysis import rpackage_available, rpy2_available
from app.services.r_isolated import isolation_enabled, run_isolated

logger = logging.getLogger(__name__)

#: re-exported so ``services/wgcna.py`` keeps one import for the sample rule
from app.services.r_wgcna_core import MIN_SAMPLES_WGCNA  # noqa: E402,F401

#: the hard limit is the two R stages (soft threshold, modules) plus start-up
_HARD_LIMIT_MARGIN_SECONDS = 120


def wgcna_available() -> bool:
    """Whether the R package WGCNA can be reached from this process."""
    return rpy2_available() and rpackage_available("WGCNA")


def hclust_to_linkage(merge: np.ndarray, height: np.ndarray) -> np.ndarray:
    """R ``hclust`` merge/height steps -> scipy linkage matrix.

    R numbers singletons as negative 1-based indices and merged clusters as the
    positive 1-based step that formed them; scipy wants 0-based observation
    indices and cluster ids ``n + row``.
    """
    merge = np.asarray(merge, dtype=float)
    n = merge.shape[0] + 1
    link = np.zeros((n - 1, 4), dtype=float)
    for i in range(n - 1):
        for j in range(2):
            v = merge[i, j]
            link[i, j] = -v - 1 if v < 0 else n + v - 1
    link[:, 2] = np.asarray(height, dtype=float)
    # cluster sizes (scipy's fourth column), accumulated from the steps
    size = np.ones(n)
    for i in range(n - 1):
        a, b = link[i, 0], link[i, 1]
        sa = 1 if a < n else size[int(a) - n]
        sb = 1 if b < n else size[int(b) - n]
        size[i] = sa + sb
        link[i, 3] = size[i]
    return link


def r_wgcna(
    data,
    power: Optional[int] = None,
    min_module_size: int = 10,
    merge_cut_height: float = 0.25,
    network_type: str = "unsigned",
    correlation: str = "pearson",
    max_block_size: int = 5000,
    sft_cut: float = 0.80,
    stage_seconds: float = 300.0,
    hard_timeout: Optional[float] = None,
) -> Dict[str, Any]:
    """``WGCNA::blockwiseModules`` on one feature table.

    Args:
        data: Samples x features, numeric, complete (no missing values).
        power: Soft-threshold power; ``None`` takes the smallest power whose
            scale-free topology fit reaches ``sft_cut`` (6 if none does).
        min_module_size, merge_cut_height: WGCNA parameters of the same names.
        network_type: 'unsigned' (|r|^power), 'signed' or 'signed hybrid'.
        correlation: Pearson or Spearman correlations for the network.
        max_block_size: Largest block of features handled at once.
        stage_seconds: R stage budget (checked only where R can be interrupted).
        hard_timeout: Wall-clock limit of the whole call in its child process
            (default: two stages plus a start-up margin).

    Returns:
        Dict with per-feature module ``labels`` (0 = unassigned), module
        eigengenes ``mes`` (samples x modules), the dendrogram steps, the
        scale-free fit table and the notes of the run.

    Raises:
        TimeoutError: the child process exceeded the hard limit and was stopped.
        RuntimeError: WGCNA is unavailable or failed.
    """
    if not wgcna_available():
        raise RuntimeError("the R package WGCNA is not available in this environment")
    options: Dict[str, Any] = dict(
        power=power, min_module_size=int(min_module_size), merge_cut_height=float(merge_cut_height),
        network_type=str(network_type), correlation=str(correlation), max_block_size=int(max_block_size),
        sft_cut=float(sft_cut), stage_seconds=float(stage_seconds),
    )
    if not isolation_enabled():
        from app.services.r_wgcna_core import wgcna_session

        return wgcna_session(data, **options)
    limit = float(hard_timeout) if hard_timeout else 2.0 * float(stage_seconds) + _HARD_LIMIT_MARGIN_SECONDS
    with tempfile.TemporaryDirectory(prefix="m2b-wgcna-") as tmp:
        progress = Path(tmp) / "progress.log"
        progress.write_text("")
        try:
            return run_isolated("app.services.r_wgcna_core", "wgcna_session", (data,), options, limit,
                                "WGCNA", progress_file=str(progress))
        finally:
            marks = [ln for ln in progress.read_text().splitlines() if ln.strip()]
            if marks:
                logger.info("WGCNA stages: %s", " -> ".join(ln.split(" ", 1)[-1] for ln in marks))
