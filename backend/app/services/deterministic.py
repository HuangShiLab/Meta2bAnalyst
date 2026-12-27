"""Deterministic results on a many-core host.

skbio's distance-based tests (PERMANOVA, Mantel, PERMDISP) sum their statistics
in numba ``prange`` loops. Which thread adds its partial sum first depends on
scheduling, so one and the same distance matrix gives a pseudo-F of
18.811494848435096 in one call and 18.811494848435103 in the next. The noise is
in the last bits of the statistic - and it does not stay there: a permuted
grouping that is the observed one up to group order has the same pseudo-F up to
such noise, and whether it still counts as "at least as large" decides between
p = 0.01 and p = 0.02 (99 permutations). Run the same analysis twice and the
platform reports two p-values, which is what the fixed seed is there to
prevent. It happens in the shipped image as much as on a host without R.

One OpenMP thread makes the reduction sequential and every run gives the same
bits. These tests are small next to what the twelve threads of a Mac Studio can
use: PERMANOVA of 1,000 samples with 999 permutations took 0.33 s on one thread
and 0.39 s on twelve. An OpenMP thread count belongs to the calling thread, so
an R call running in another thread keeps its own.
"""
from contextlib import contextmanager

try:
    from threadpoolctl import threadpool_limits
except ImportError:                                  # pragma: no cover - ships with scikit-learn
    threadpool_limits = None


@contextmanager
def one_openmp_thread():
    """Inside: every OpenMP pool of this thread runs on one thread; restored after."""
    if threadpool_limits is None:                    # pragma: no cover
        yield
        return
    with threadpool_limits(limits=1, user_api="openmp"):
        yield
