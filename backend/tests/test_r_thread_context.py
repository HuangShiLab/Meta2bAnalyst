"""Regression: rpy2 thread-context fix for agent executions.

The agent executor and FastAPI run module code in thread pools. rpy2 keeps
its conversion rules in a ContextVar that worker threads do not inherit, so
on-demand R package loading (ANCOMBC) raised NotImplementedError and the
module silently fell back to the 2-group Python approximation -- 3-group
designs (HMP2 diagnosis: CD/UC/nonIBD) then failed with a misleading
"Python fallback requires exactly 2 groups".
"""
import concurrent.futures

import numpy as np
import pandas as pd
import pytest

from app.services.r_analysis import (
    R_AVAILABLE,
    ensure_rpy2_thread_context,
    rpackage_available,
)

pytestmark = pytest.mark.skipif(not R_AVAILABLE, reason="rpy2/R not installed")


def _thread(fn, *args):
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return list(ex.map(lambda _: fn(*args), [1]))[0]


class TestRpy2ThreadContext:
    def test_importr_on_demand_works_in_worker_thread(self):
        """rpackage_available must not falsely report a package missing when
        probed from a pool thread."""
        assert _thread(rpackage_available, "ANCOMBC") is True

    def test_ensure_context_returns_true_in_worker_thread(self):
        assert _thread(ensure_rpy2_thread_context) is True


class TestAncomBcThreeGroupsInThread:
    """The exact HMP2 failure: 3-level group factor executed in a pool
    thread must use the R engine, not the 2-group-only fallback."""

    def _three_group_data(self):
        rng = np.random.default_rng(7)
        n = 60  # 20 per group
        features = [f"sp_{i}" for i in range(30)]
        samples = [f"S{i:03d}" for i in range(n)]
        counts = pd.DataFrame(
            rng.poisson(lam=50, size=(len(features), n)).astype(float),
            index=features, columns=samples,
        )
        # make the first 5 features clearly differential
        counts.iloc[:5, :20] *= 5
        groups = (["A"] * 20) + (["B"] * 20) + (["C"] * 20)
        meta = pd.DataFrame({"diagnosis": groups}, index=samples)
        return counts, meta

    def test_three_group_ancombc_uses_r_engine_in_thread(self):
        pytest.importorskip("rpy2")
        if not rpackage_available("ANCOMBC"):
            pytest.skip("ANCOMBC R package not installed")
        from app.services.ancom_bc import run_ancom_bc

        counts, meta = self._three_group_data()
        out = _thread(run_ancom_bc, counts, meta, "diagnosis")

        assert out.get("error") is None
        assert out["statistics"]["engine"] == "R::ANCOMBC"
        assert out["statistics"]["n_features_tested"] > 0
        sig = out["significant_features"]
        assert {"feature", "lfc", "padj", "diff_abn"} <= set(sig.columns)
        # the 5 spiked features should be recovered
        assert sum(f in set(sig["feature"]) for f in ["sp_0", "sp_1", "sp_2"]) >= 2
