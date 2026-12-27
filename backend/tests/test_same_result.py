"""assert_same_result: last-digit noise is the same result, a real change is not."""
import numpy as np
import pandas as pd
import pytest

from tests.same_result import assert_same_result

# The two values one seeded R² took in two runs on a 12-vCPU host with no R loaded.
R2 = 0.045702163263274614
R2_AGAIN = 0.045702163263274725


def test_the_same_result_passes():
    out = {"n": 3, "r2": R2, "ok": True, "note": None, "rows": [{"p": 1e-300, "label": "a"}]}
    assert_same_result(out, {"n": 3, "r2": R2, "ok": True, "note": None,
                             "rows": [{"p": 1e-300, "label": "a"}]})


def test_last_digit_noise_passes_wherever_it_lands():
    assert_same_result({"r2": R2}, {"r2": R2_AGAIN})
    assert_same_result({"p": 1e-300}, {"p": 1.0000000001e-300})    # tiny values compare relatively
    assert_same_result({"x": 1.0}, {"x": 1.0 + 1e-10})            # inside the tolerance
    assert_same_result([{"rows": [R2, [R2]]}], [{"rows": [R2_AGAIN, [R2_AGAIN]]}])
    assert_same_result({"a": float("nan")}, {"a": float("nan")})


def test_a_changed_number_fails():
    with pytest.raises(AssertionError):
        assert_same_result({"p": 0.0312}, {"p": 0.0420})          # a re-drawn permutation, say
    with pytest.raises(AssertionError):
        assert_same_result({"r2": 0.0457021633}, {"r2": 0.0457021635})   # 4e-9 relative: beyond noise
    with pytest.raises(AssertionError):
        assert_same_result({"n_significant": 12}, {"n_significant": 13})
    with pytest.raises(AssertionError):
        assert_same_result({"r2": 0.5}, {"r2": float("nan")})


def test_a_changed_structure_or_label_fails():
    with pytest.raises(AssertionError):
        assert_same_result({"n": 1, "r2": R2}, {"n": 1})                    # key missing
    with pytest.raises(AssertionError):
        assert_same_result({"n": 1, "r2": R2}, {"r2": R2, "n": 1})         # keys reordered
    with pytest.raises(AssertionError):
        assert_same_result([1, 2, 3], [1, 2])                               # a row lost
    with pytest.raises(AssertionError):
        assert_same_result({"best": "met12"}, {"best": "met13"})            # the ranking moved
    with pytest.raises(AssertionError):
        assert_same_result([{"sample": "S01", "cluster": 1}, {"sample": "S02", "cluster": 1}],
                           [{"sample": "S02", "cluster": 1}, {"sample": "S01", "cluster": 1}])
    with pytest.raises(AssertionError):
        assert_same_result([1, 2], (1, 2))                                  # list against tuple


def test_tables_compare_labels_exactly_and_floats_to_noise():
    one = pd.DataFrame({"r": [R2, 0.2], "p": [0.5, 0.25], "n": [10, 20]}, index=["a", "b"])
    same = pd.DataFrame({"r": [R2_AGAIN, 0.2], "p": [0.5, 0.25], "n": [10, 20]}, index=["a", "b"])
    assert_same_result(one, same)
    with pytest.raises(AssertionError):
        assert_same_result(one, same.rename(index={"a": "c"}))
    with pytest.raises(AssertionError):
        assert_same_result(one, same.iloc[::-1])
    with pytest.raises(AssertionError):
        assert_same_result(one, same.assign(n=[10, 21]))       # an integer count is never noise
    with pytest.raises(AssertionError):
        assert_same_result(one, same[["p", "r", "n"]])

    series = pd.Series([R2, 1.5], index=["x", "y"])
    assert_same_result(series, pd.Series([R2_AGAIN, 1.5], index=["x", "y"]))
    with pytest.raises(AssertionError):
        assert_same_result(series, pd.Series([R2_AGAIN, 1.5], index=["x", "z"]))


def test_arrays():
    one = np.array([[R2, 1.0], [2.0, np.nan]])
    assert_same_result(one, np.array([[R2_AGAIN, 1.0], [2.0, np.nan]]))
    with pytest.raises(AssertionError):
        assert_same_result(one, np.array([[R2, 1.0, 2.0]]))     # shape differs
    with pytest.raises(AssertionError):
        assert_same_result(np.array([1, 2]), np.array([1, 3]))
