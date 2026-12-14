"""Named-analysis guard.

Held-out finding (2026-12): a request that named an analysis the keyword
engine did not know matched the open-intent pattern through "run" /
"analysis" and was answered with the full default pipeline, without warning -
the failure the platform attributes to context-blind models. Such requests
must now be refused, and the refusal must be final (the LLM fallback cannot
override it with a substitute plan).
"""
import asyncio

import pytest

from app.agent.planner import AnalysisPlanner

BENIGN = {"data_validator", "normalization", "imputation", "report_generator"}
MB = {"session_files": ["microbiome_abundance.tsv", "sample_metadata.tsv"],
      "available_data": "microbiome_only"}
MET = {"session_files": ["metabolome_abundance.csv", "sample_metadata.csv"],
       "available_data": "metabolome_only"}
DUAL = {"session_files": ["microbiome_abundance.tsv", "metabolome_abundance.csv",
                          "sample_metadata.tsv"], "available_data": None}


def plan(query, ctx=MB):
    return asyncio.run(AnalysisPlanner(use_llm=False).plan(query, dict(ctx)))


def modules(p):
    return {s.module for s in p.steps} - BENIGN


UNRECOGNISED = [
    "Pool effect sizes across cohorts with a random-effects meta-analysis",
    "Train a deep autoencoder with a joint reconstruction and regression loss for multi-omics integration",
    "Run a structural equation model on the microbiome data",
    "Run hierarchical clustering of the samples",
    "Run a Cox regression of the clinical metadata",
    "Run gradient on the microbiome data",
    "Run attribution on the microbiome data",
    "Run a FlashWeave-style graphical lasso variant on my data",
]


@pytest.mark.parametrize("query", UNRECOGNISED)
def test_unrecognised_named_analysis_is_refused_not_planned(query):
    p = plan(query)
    assert p.clarification_needed, f"{query!r} was planned as {sorted(modules(p))}"
    assert not modules(p), "nothing may be planned in place of an unrecognised analysis"
    assert p.unavailable_methods, "the refusal must be final (LLM fallback cannot override)"


OPEN_REQUESTS = [
    "analyse my microbiome data",
    "explore my 16S data",
    "分析我的菌群数据",
    "帮我看看这批数据",
    "analyse my QIIME2 data",
    "推荐一个分析流程",
    "run something on my data",
    "run an overview of the case-control study",
]


@pytest.mark.parametrize("query", OPEN_REQUESTS)
def test_open_requests_are_not_refused(query):
    p = plan(query)
    assert not p.clarification_needed, f"open request {query!r} was refused: {p.notes[:1]}"
    assert modules(p), "an open request still gets the data-driven pipeline"


RECOGNISED = [
    ("PERMANOVA with 999 permutations on the Bray-Curtis distances", {"permanova"}),
    ("ASV-level differential abundance between the groups", {"microbiome_marker"}),
    ("Run ANCOM-BC differential abundance", {"ancom_bc"}),
    ("find differential markers comparing visits", {"microbiome_marker"}),
    ("做稀释曲线", {"rarefaction"}),
    ("随机森林分类", {"random_forest"}),
    ("Run ComBat-seq batch correction", {"batch_correction"}),
    ("Run K-means clustering on the microbiome data", {"enterotype"}),
    ("Run Jensen-Shannon clustering on the microbiome data", {"enterotype"}),
    ("Run before-after comparison on the microbiome data", {"paired_differential_test"}),
    ("Run propensity score weighting on the microbiome data", {"causal_effect"}),
    ("在控制年龄、性别、BMI等协变量的条件下分析菌群特征与疾病状态的关联", {"maaslin3"}),
    ("Run a sample-size calculation", {"power_analysis"}),
]


@pytest.mark.parametrize("query,required", RECOGNISED)
def test_recognised_analysis_is_planned(query, required):
    p = plan(query)
    assert not p.clarification_needed, f"{query!r} refused: {p.notes[:1]}"
    assert required <= modules(p), f"{query!r} planned {sorted(modules(p))}, need {sorted(required)}"


def test_named_method_beats_its_generic_sibling():
    p = plan("Estimate microbe-metabolite co-occurrence probabilities with mmvec", DUAL)
    assert "mmvec" in modules(p)
    assert "network_sparcc" not in modules(p)


def test_pls_da_on_a_metabolome_session_is_not_refused():
    # 'pls-da' used to be an alias of diablo (two omics layers), which turned a
    # plain metabolomics PLS-DA request into a false "data not available" refusal
    p = plan("Fit PLS-DA to the metabolomics data to discriminate the two groups", MET)
    assert not p.clarification_needed, p.notes[:1]
    assert "opls_da" in modules(p)


def test_predicting_metabolites_from_the_microbiome_is_not_refused():
    # naming one layer of an integration analysis must not rule the other out
    p = plan("用梯度提升预测代谢物", DUAL)
    assert not p.clarification_needed, p.notes[:1]
    assert "cross_omics_gbdt" in modules(p)


def test_unrecognised_name_next_to_a_recognised_analysis_is_disclosed():
    p = plan("Build a SparCC network and a random-effects meta-analysis", MB)
    assert "network_sparcc" in modules(p)
    assert any("not recognised" in n and "meta-analysis" in n for n in p.notes), p.notes


def test_data_and_upstream_vocabulary_is_not_mistaken_for_an_analysis():
    for q in ["analyse my metagenome-assembled genomes", "explore the dose-response data",
              "run something on the LC-MS table", " Analyse my ASV-level OTU table"]:
        p = plan(q)
        assert "could not map to any registered module" not in " ".join(p.notes), (q, p.notes[:1])


def test_omics_vocabulary_knows_microbe_and_taxa_words():
    from app.agent.planner import _infer_data_type
    assert _infer_data_type("microbe-metabolite co-occurrence")["microbiome"] is True
    assert _infer_data_type("用mmvec估计菌属-代谢物共现概率")["microbiome"] is True


def test_metabolic_is_not_metabolome_vocabulary():
    # "metabolic pathway" is a microbiome-function request; reading "metabolic"
    # as the metabolome layer dropped the pathway module
    p = plan("KEGG metabolic pathway enrichment")
    assert "pathway_kegg" in modules(p), (sorted(modules(p)), p.notes[:1])


@pytest.mark.parametrize("query", [
    "compare the groups", "比较两组之间的差异", "which features differ between treated and control?"])
def test_unmapped_request_is_a_comprehension_clarification_not_a_data_refusal(query):
    # the reason must be the true one, and it must not block the LLM fallback
    p = plan(query)
    assert p.clarification_needed and not modules(p)
    assert not p.data_blocker
    assert not any("needs data the session does not have" in n for n in p.notes), p.notes
    assert any("could not determine which analysis" in n for n in p.notes), p.notes


def test_cross_site_permanova_routes_in_a_two_omics_session():
    p = plan("跨位点PERMANOVA", DUAL)
    assert not p.clarification_needed and "cross_site_permanova" in modules(p), (sorted(modules(p)), p.notes[:1])


def test_refusal_blocks_the_llm_fallback(monkeypatch):
    """plan() must return the rule refusal without calling _llm_plan."""
    calls = []

    async def fake_llm(self, query, context=None):
        calls.append(query)
        return None

    monkeypatch.setattr(AnalysisPlanner, "_llm_plan", fake_llm)
    planner = AnalysisPlanner(use_llm=True)
    p = asyncio.run(planner.plan(
        "Pool effect sizes across cohorts with a random-effects meta-analysis", dict(MB)))
    assert p.clarification_needed and calls == []
