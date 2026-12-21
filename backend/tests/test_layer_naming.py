"""The protocol bookkeeping modules name the layer the session actually holds.

On the sample-data matrix (2026-12) a metabolome-only session handed its
metabolome as ``df`` to omics_qc and sample_linkage, which both hard-coded
``df`` = "microbiome": the QC reported "261 microbiome sample(s) x 1125
features", keyed its statistics ``microbiome_*`` and -- because the batch
test picks its distance by layer name -- ran Bray-Curtis on TSS profiles over
metabolite concentrations.
"""
import asyncio

import numpy as np
import pandas as pd
import pytest

from app.agent.executor import WorkflowExecutor
from app.agent.planner import ExecutionPlan, PlanStep
from app.services.omics_qc import run_omics_qc

KO_LAYER = "functional (KO)"
BRAY_CURTIS = "Bray-Curtis on TSS-normalised profiles"
Z_SCORED_EUCLIDEAN = "Euclidean on z-scored, feature-mean-imputed profiles"


def _tables(with_microbiome=True, with_metabolome=True, metabolome_is_ko=False, seed=3):
    rng = np.random.default_rng(seed)
    samples = [f"S{i}" for i in range(24)]
    mb = pd.DataFrame(rng.poisson(30, (20, 24)), index=[f"g__Genus{i}" for i in range(20)], columns=samples)
    features = ([f"K{i:05d}" for i in range(1, 16)] if metabolome_is_ko else [f"Met{i}" for i in range(15)])
    met = pd.DataFrame(rng.normal(100, 10, (15, 24)), index=features, columns=samples)
    meta = pd.DataFrame({"batch": ["B0"] * 12 + ["B1"] * 12,
                         "subject": [f"H{i % 12}" for i in range(24)]}, index=samples)
    return (mb if with_microbiome else None, met if with_metabolome else None, meta)


def _result(module, tables, params=None):
    executor = WorkflowExecutor(session_id="layer-name")
    executor.set_session_data(*tables)
    plan = ExecutionPlan(query="layers", steps=[
        PlanStep(id="s1", module=module, params=dict(params or {}), depends_on=[])])

    async def _collect():
        return [ev async for ev in executor.execute(plan)]

    asyncio.run(_collect())
    result = executor.state["s1"]
    assert not result.get("error"), result.get("error")
    return result


def _prose(result):
    return " ".join(t for t in result["report_text"] if "Engine:" not in t)


def _detail(result, check):
    return next(r["detail"] for r in result["qc_table"] if r["check"] == check)


class TestMetabolomeOnlySession:
    def test_omics_qc_keys_and_names_the_metabolome(self):
        out = _result("omics_qc", _tables(with_microbiome=False), {"batch_column": "batch"})
        keys = list(out["statistics"])
        assert any(k.startswith("metabolome_") for k in keys), keys
        assert not any(k.startswith("microbiome_") for k in keys), keys
        assert {r["layer"] for r in out["qc_table"]} == {"metabolome"}
        assert "metabolome sample(s)" in _prose(out) and "microbiome" not in _prose(out)
        assert {t["name"] for t in out["plots"]["library_sizes"]["data"]} == {"metabolome"}
        assert Z_SCORED_EUCLIDEAN in _detail(out, "batch_R2")

    def test_sample_linkage_names_the_metabolome(self):
        out = _result("sample_linkage", _tables(with_microbiome=False))
        assert "metabolome sample(s)" in _prose(out) and "microbiome sample(s)" not in _prose(out)
        assert "with the microbiome table as df and this table as df2" in _prose(out)
        assert out["report_table"]["title"] == "Sample linkage (one row per metabolome sample)"
        title = out["plots"]["match_counts"]["layout"]["title"]["text"]
        assert "metabolome" in title and "microbiome" not in title


class TestTwoLayerSession:
    def test_omics_qc_keeps_both_names(self):
        out = _result("omics_qc", _tables(), {"batch_column": "batch"})
        assert {r["layer"] for r in out["qc_table"]} == {"microbiome", "metabolome"}
        assert "microbiome_batch_R2" in out["statistics"]
        assert "metabolome_batch_R2" in out["statistics"]
        assert {t["name"] for t in out["plots"]["library_sizes"]["data"]} == {"microbiome", "metabolome"}
        assert BRAY_CURTIS in _detail(out, "batch_R2")

    def test_sample_linkage_keeps_both_names(self):
        out = _result("sample_linkage", _tables())
        assert "24 microbiome sample(s) vs 24 metabolome sample(s)" in _prose(out)


class TestKOTable:
    """A HUMAnN3 profile is stored as the session's metabolome layer; its
    rows are KO ids, and the report must not call it a metabolome."""

    @pytest.mark.parametrize("with_microbiome", [False, True])
    def test_a_ko_table_in_the_metabolome_slot_is_not_called_a_metabolome(self, with_microbiome):
        out = _result("omics_qc", _tables(with_microbiome=with_microbiome, metabolome_is_ko=True),
                      {"batch_column": "batch"})
        expected = {KO_LAYER} | ({"microbiome"} if with_microbiome else set())
        assert {r["layer"] for r in out["qc_table"]} == expected
        assert f"{KO_LAYER} R^2=" in _prose(out)
        assert "metabolome" not in _prose(out)
        assert not any(k.startswith("metabolome_") for k in out["statistics"])
        if not with_microbiome:
            assert any(k.startswith(f"{KO_LAYER}_") for k in out["statistics"])

    def test_sample_linkage_names_the_ko_layer(self):
        out = _result("sample_linkage", _tables(with_microbiome=False, metabolome_is_ko=True))
        assert f"24 {KO_LAYER} sample(s)" in _prose(out)


class TestTheNameSelectsTheDistance:
    def test_single_layer_metabolome_rows_equal_the_two_layer_metabolome_rows(self):
        mb, met, meta = _tables()
        single = run_omics_qc(met, None, meta, batch_column="batch", layer1="metabolome")
        dual = run_omics_qc(mb, met, meta, batch_column="batch")
        theirs = [r for r in dual["qc_table"] if r["layer"] == "metabolome"]
        assert [r["check"] for r in single["qc_table"]] == [r["check"] for r in theirs]
        for mine, other in zip(single["qc_table"], theirs):
            assert mine["value"] == other["value"], mine["check"]
        assert single["statistics"]["metabolome_batch_R2"] == dual["statistics"]["metabolome_batch_R2"]

    def test_called_microbiome_the_batch_test_ran_the_microbiome_distance(self):
        # the service default, i.e. how the executor called it before the fix
        _, met, meta = _tables()
        mislabelled = run_omics_qc(met, None, meta, batch_column="batch")
        assert BRAY_CURTIS in _detail(mislabelled, "batch_R2")
        assert Z_SCORED_EUCLIDEAN not in _detail(mislabelled, "batch_R2")
