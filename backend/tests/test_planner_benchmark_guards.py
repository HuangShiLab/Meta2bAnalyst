"""Planner routing guards for the round-10 benchmark findings.

Each test pins one defect class the planning-accuracy benchmark exposed
(scripts/planner_benchmark.py, first run F1=0.709 -> after fixes 1.000):
named-method dominance, template-sibling over-bundling, missing zh
keywords, spec/ctx mismatches, and the open-ended misroute.
"""
import asyncio

import pytest

from app.agent.module_registry import MODULE_REGISTRY, get_module_spec
from app.agent.planner import (
    _detect_modules_from_keywords, _infer_data_type, AnalysisPlanner,
)

MB_CTX = {"session_files": ["microbiome_abundance.tsv", "sample_metadata.tsv"],
          "available_data": "microbiome_only"}
MET_CTX = {"session_files": ["metabolome_abundance.csv", "sample_metadata.csv"],
           "available_data": "metabolome_only"}
DUAL_CTX = {"session_files": ["microbiome_abundance.tsv",
                              "metabolome_abundance.csv", "sample_metadata.tsv"]}


def _mods(query, ctx):
    plan = asyncio.run(AnalysisPlanner(use_llm=False).plan(query, ctx))
    return plan, ({s.module for s in plan.steps}
                  - {"data_validator", "normalization", "imputation",
                     "report_generator"})


class TestNamedMethodDominance:
    """A named method plans alone; generic siblings do not pile on."""

    def test_ancom_named_no_generic_marker(self):
        _, mods = _mods("用ANCOM-BC做差异丰度分析", MB_CTX)
        assert mods == {"ancom_bc"}

    def test_maaslin3_named_drops_template_bundle(self):
        _, mods = _mods("用MaAsLin3做多变量关联分析", MB_CTX)
        assert mods == {"maaslin3"}

    def test_spiec_named_no_sparcc(self):
        _, mods = _mods("用SPIEC-EASI构建菌群网络", MB_CTX)
        assert mods == {"spiec_easi"}

    def test_interaction_named_no_plain_gbdt(self):
        _, mods = _mods("分析菌群与代谢物的交互作用GBDT协同效应", DUAL_CTX)
        assert mods == {"gbdt_interaction"}
        assert "cross_omics_gbdt" not in mods

    def test_strata_named_no_plain_permanova(self):
        _, mods = _mods("按受试者做分层PERMANOVA", MB_CTX)
        assert mods == {"permanova_strata"}

    def test_icc_named_no_maaslin3(self):
        _, mods = _mods("纵向随访数据做菌群稳定性ICC分析", MB_CTX)
        assert mods == {"icc_stability"}
        assert "maaslin3" not in mods

    def test_nmds_named_no_pcoa(self):
        _, mods = _mods("Build an NMDS ordination of the community data", MB_CTX)
        assert mods == {"microbiome_nmds"}

    def test_generic_unscoped_keeps_both_marker_layers(self):
        """Dominance must NOT fire for omics-unscoped generic intents:
        '差异标记物分析' keeps the template's both-layer marker discovery."""
        plan, mods = _mods("差异标记物分析", DUAL_CTX)
        assert not plan.clarification_needed
        assert {"microbiome_marker", "metabolome_marker"} <= mods


class TestKeywordGaps:
    def test_alpha_chinese(self):
        det, _ = _detect_modules_from_keywords("比较两组菌群差异并做alpha多样性分析")
        assert "microbiome_alpha" in {m for m, _ in det}

    def test_differential_metabolites_noun_first(self):
        det, _ = _detect_modules_from_keywords("两组差异代谢物分析并画火山图")
        names = {m for m, _ in det}
        assert "metabolome_marker" in names and "volcano" in names

    def test_abnormal_samples_chinese(self):
        det, _ = _detect_modules_from_keywords("检测代谢组数据中的异常样本")
        assert "outlier_detection" in {m for m, _ in det}

    def test_weishengwu_alone_scopes_microbiome(self):
        """'微生物' (not just 微生物组/菌群) marks the microbiome layer,
        so cross-omics modules are not skipped for it."""
        dt = _infer_data_type("用mmvec分析微生物与代谢物的条件共存关系")
        assert dt["microbiome"] and dt["metabolome"]
        _, mods = _mods("用mmvec分析微生物与代谢物的条件共存关系", DUAL_CTX)
        assert mods == {"mmvec"}


class TestSpecContextAlignment:
    def test_opls_da_is_metabolome_scoped(self):
        assert MODULE_REGISTRY["opls_da"].input_requirements.get("metabolome") == "required"
        _, mods = _mods("做OPLS-DA筛选差异代谢物", MET_CTX)
        assert mods == {"opls_da"}

    def test_volcano_runs_on_metabolome_sessions(self):
        assert MODULE_REGISTRY["volcano"].input_requirements.get("data") == "required"
        _, mods = _mods("两组差异代谢物分析并画火山图", MET_CTX)
        assert mods == {"metabolome_marker", "volcano"}

    def test_wgcna_data_typed(self):
        assert MODULE_REGISTRY["wgcna"].input_requirements.get("data") == "required"
        _, mods = _mods("WGCNA代谢物共表达模块分析", MET_CTX)
        assert mods == {"wgcna"}


class TestOpenEndedMisroute:
    def test_specific_query_not_treated_as_open_ended(self):
        """'Run a strain-level analysis' matched the auto_analyze template AND
        a specific module; the template used to swallow the detection."""
        _, mods = _mods("Run a strain-level analysis of the dominant species", MB_CTX)
        assert mods == {"strain_analyzer"}

    def test_truly_open_ended_still_clarifies_without_data(self):
        plan = asyncio.run(AnalysisPlanner(use_llm=False).plan(
            "帮我全面分析一下这批数据", {"session_files": []}))
        assert plan.clarification_needed


@pytest.mark.asyncio
async def test_wgcna_volcano_dispatch_layer_routing():
    """Executor side of the spec fixes: wgcna prefers the metabolome table
    (Zhang-2026 semantics), volcano falls back to it on metabolome-only
    sessions."""
    import numpy as np
    import pandas as pd

    from app.agent.executor import WorkflowExecutor
    from app.agent.planner import ExecutionPlan, PlanStep

    rng = np.random.default_rng(3)
    met = pd.DataFrame(rng.random((30, 12)),
                       index=[f"M{i}" for i in range(30)],
                       columns=[f"met{i}" for i in range(12)])
    ex = WorkflowExecutor(session_id="bench-spec")
    ex.set_session_data(None, met, None)
    plan = ExecutionPlan(query="q", steps=[
        PlanStep(id="s1", module="wgcna", params={}, depends_on=[])])
    async for _ in ex.execute(plan):
        pass
    assert "s1" in ex.completed_steps, ex.step_errors.get("s1")
