"""Two runs of one seeded computation give the same result - or the test fails.

``assert_same_result(a, b)`` compares results the way the module contract means
it: the same structure, labels, counts and strings, and floats equal to
reduction-order noise.

Two runs on the same inputs agree bit for bit only when every floating point
sum happens in the same order. With several BLAS threads and no R loaded (a
host without rpy2, such as the CI runner), pandas / NumPy reductions can be
chunked differently from one call to the next, so a statistic may differ in
its last digits: an R² of 0.045702163263274614 in one run and
0.045702163263274725 in the next was seen on a 12-vCPU host. That is the same
result. A p-value that moves by more than that, a changed count, ranking or
label, a missing key, a row out of order - any of those is a different result.

Use it wherever a test runs a module twice (same seed, or two spellings of
one argument, such as ``"a,b"`` and ``["a", "b"]``) and compares the outputs.
"""
import math

import numpy as np
import pandas as pd
import pytest


def assert_same_result(a, b, rel=1e-9, abs_tol=1e-12):
    """Floats agree to ``rel`` (``abs_tol`` near zero); everything else exactly."""
    if isinstance(a, dict) and isinstance(b, dict):
        assert list(a) == list(b)
        for key in a:
            assert_same_result(a[key], b[key], rel, abs_tol)
    elif isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        assert type(a) is type(b) and len(a) == len(b)
        for x, y in zip(a, b):
            assert_same_result(x, y, rel, abs_tol)
    elif isinstance(a, pd.DataFrame) and isinstance(b, pd.DataFrame):
        assert list(a.columns) == list(b.columns)
        assert list(a.index) == list(b.index)
        for name in a.columns:
            assert_same_result(a[name].tolist(), b[name].tolist(), rel, abs_tol)
    elif isinstance(a, pd.Series) and isinstance(b, pd.Series):
        assert list(a.index) == list(b.index)
        assert_same_result(a.tolist(), b.tolist(), rel, abs_tol)
    elif isinstance(a, np.ndarray) and isinstance(b, np.ndarray):
        assert a.shape == b.shape
        assert_same_result(a.tolist(), b.tolist(), rel, abs_tol)
    elif isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) and math.isnan(b):
            return
        assert a == pytest.approx(b, rel=rel, abs=abs_tol), (a, b)
    else:
        assert a == b, (a, b)
