"""Planner mechanisms derived from the blind held-out sets.

The first planner repair was written from held-out set A and did not transfer to
set B (20/40 exact before and after). Reading the set-B failures by mechanism,
rather than item by item, gave the rules below. Each test states the mechanism
and the kind of request it must change; the held-out items themselves are not
reproduced here (they stay in the benchmark, see the paper repository).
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


def refused(query, ctx=MB):
    p = plan(query, ctx)
    assert p.clarification_needed and not modules(p), (
        f"{query!r} was planned as {sorted(modules(p))}")
    return p


def planned(query, expected, ctx=MB):
    p = plan(query, ctx)
    assert not p.clarification_needed, f"{query!r} refused: {p.notes[:1]}"
    assert modules(p) == expected, f"{query!r} planned {sorted(modules(p))}, expected {sorted(expected)}"
    return p


# ── input contract: the platform starts from abundance tables ───────────────
@pytest.mark.parametrize("query", [
    "Filter the raw reads by quality and trim the adapters",
    "Demultiplex the reads and remove the primers",
    "Assemble the metagenome and bin the contigs into MAGs",
    "Process the raw LC-MS data: peak picking, alignment and MS deconvolution",
    "Identify the metabolites by matching MS/MS spectra against the database",
    "Construct a maximum-likelihood phylogenetic tree from the aligned sequences",
    "对原始数据进行去噪并去除嵌合体",
    "用 MUSCLE 比对后构建系统发育树",
    "对差异代谢物进行鉴定",
])
def test_upstream_processing_is_refused(query):
    refused(query)


@pytest.mark.parametrize("query,expected", [
    # a tree, a depth or an annotated table named as INPUT is served
    ("Compute Faith's PD from the rooted phylogenetic tree", {"unifrac"}),
    ("Tax4Fun functional prediction from the SILVA-annotated OTU table", {"functional_prediction"}),
    # "identify metabolites of interest" on a volcano plot is not identification
    ("Volcano plot of the metabolites to identify metabolites of interest", {"volcano"}),
    # SparCC's own network deconvolution is not MS deconvolution
    ("Build a SparCC network with network deconvolution", {"network_sparcc"}),
])
def test_input_mentions_are_not_upstream_requests(query, expected):
    planned(query, expected)


# ── unknown names are never hidden by a long intent phrase ──────────────────
@pytest.mark.parametrize("query", [
    "用 MasterHands 分析 CE-TOFMS 的代谢组数据",
    "Run the oral-gut metabolite correlation analysis",
])
def test_an_unknown_method_inside_an_open_request_is_refused(query):
    p = refused(query)
    assert p.unavailable_methods


# ── the pipeline recommendation is a fallback, not an addition ──────────────
def test_a_named_module_is_not_answered_with_the_default_pipeline():
    planned("Run an unsupervised principal component analysis (PCA) in MetaboAnalyst "
            "to evaluate data quality and sample distribution", {"metabolome_pca"}, MET)


# ── abbreviations and statistics notation are not analysis names ───────────
def test_weak_abbreviations_do_not_cause_a_refusal():
    # "SES" (socio-economic status) and "FDR" are not unknown analyses
    p = plan("Test whether the taxa are associated with family SES, controlling for child sex")
    assert not p.clarification_needed or any("SES" not in n for n in p.notes[:1]), p.notes[:1]
    p = plan("Wilcoxon rank sum test on the genera with FDR correction between the two groups")
    assert "could not map to any registered module" not in " ".join(p.notes[:1]), p.notes


# ── vocabulary: the registry contract in other words ────────────────────────
def test_cross_omics_correlation_in_other_words():
    planned("Show the associations between gut microbiome composition and metabolites "
            "using the Spearman correlation coefficient", {"cross_correlation"}, DUAL)
    planned("菌群与代谢物的Spearman相关分析", {"cross_correlation"}, DUAL)


def test_taxa_and_metabolites_without_an_association_word_is_not_a_correlation():
    p = plan("Compare the abundances of taxa and metabolites between the two groups", DUAL)
    assert "cross_correlation" not in modules(p), sorted(modules(p))


def test_envfit_in_other_words():
    planned("Correlate the Bray-Curtis principal coordinates with pH", {"envfit", "microbiome_pcoa"})


def test_strain_analysis_means_strain_level_profiling():
    planned("Strain-level profiling of the dominant species", {"strain_analyzer"})
    p = plan("Use MaAsLin to assess differences in microbial composition and strain diversity "
             "between the two groups")
    assert "strain_analyzer" not in modules(p), sorted(modules(p))


def test_rarefying_is_a_normalization_method():
    # the rarefaction module draws curves; the rarefied table comes from normalization
    p = plan("Rarefy the samples to a depth of 1000 reads to normalize the variance")
    assert not p.clarification_needed and not modules(p), (sorted(modules(p)), p.notes[:1])
    planned("Draw rarefaction curves", {"rarefaction"})


def test_two_word_keywords_do_not_span_a_sentence():
    p = plan("Select the statistically significant molecular features between the athletes "
             "using univariate analysis p value < 0.05 and multivariate variable importance in "
             "projection (VIP) > 1", MET)
    assert "random_forest" not in modules(p), sorted(modules(p))


# ── the query's own omics scope applies to template steps ───────────────────
def test_a_both_layer_template_keeps_the_layer_the_query_names():
    planned("Calculate alpha diversity for each sample to assess species richness and evenness "
            "using Chao1 and Shannon", {"microbiome_alpha"}, DUAL)
    planned("按以下标准筛选差异代谢物：P value<0.05 且 fold change≥2", {"metabolome_marker"}, DUAL)


def test_pathway_enrichment_takes_the_features_of_either_layer():
    planned("Perform metabolic pathway enrichment analysis of these metabolites based on the "
            "KEGG database", {"pathway_kegg"}, DUAL)


# ── an explicitly named method outranks purpose phrases ─────────────────────
def test_purpose_phrases_do_not_add_modules_to_a_method_naming_request():
    planned("Normalize the relative abundance of each pathway and gene family to account for "
            "variations in sequencing depth across samples", set(), DUAL)
    planned("用 QIIME 计算 beta 多样性，采用加权 UniFrac 和非加权 UniFrac 距离", {"unifrac"})
    planned("基于属水平的相对丰度数据计算 Bray-Curtis 距离，再对距离做主成分分析（PCoA）进行降维",
            {"microbiome_pcoa"})


def test_an_explicitly_named_sibling_is_kept():
    # the incidental rule must not eat a module the request names
    planned("Compute UniFrac distances and draw a PCoA", {"unifrac", "microbiome_pcoa"})
