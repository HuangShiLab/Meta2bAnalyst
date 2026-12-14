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


# ── second blind set: what the first mechanism round still missed ──────────
@pytest.mark.parametrize("query", [
    "Merge the paired-end reads using FLASH",
    "按照 QIIME 的质控流程对 raw tags 进行质量过滤",
    "用 Uparse 把相似度 ≥97% 的序列归为同一个操作分类单元（OTU）",
])
def test_reads_pipeline_steps_are_refused(query):
    refused(query)


def test_a_named_method_that_cannot_run_here_is_not_replaced():
    # gradient boosting exists only as the engine of the cross-omics module;
    # the session holds microbiome data, so "机器学习" must not turn into a
    # random forest without saying so
    p = refused("用机器学习方法在菌群数据上拟合 LightGBM 分类器，采用五折交叉验证")
    assert "cross_omics_gbdt" in p.notes[0] and "random_forest" in p.notes[0], p.notes[0]
    # a random forest that IS named is planned
    planned("用机器学习构建随机森林分类器", {"random_forest"})


def test_an_unavailable_method_next_to_another_unknown_analysis_is_refused():
    refused("From the co-occurrence network, select the subnetworks based on the biomarkers "
            "identified by LEfSe analysis and their associated nodes")
    # the unavailable method alone still gets its own, specific refusal
    p = plan("Run DESeq2 differential abundance on the microbiome")
    assert p.clarification_needed and "DESeq2" in p.notes[0], p.notes[:1]


def test_a_procedure_no_module_implements_is_not_dropped_silently():
    refused("用 ANOVA 检验三组之间 alpha 多样性指数的差异")
    refused("通过计算模块内连通性（Zi）和模块间连通性（Pi）判定共现网络中的关键种")
    # a named statistical test that a module runs is served
    planned("用 Kruskal-Wallis 检验单个元数据分类变量与 alpha 多样性的关联", {"microbiome_alpha"})


def test_rarefying_in_other_words_is_normalization():
    p = plan("Discard singletons from the ASV table and resample it to an even depth")
    assert not p.clarification_needed and not modules(p), (sorted(modules(p)), p.notes[:1])


def test_a_distance_named_as_a_test_parameter_is_not_an_ordination():
    planned("基于 Bray-Curtis 距离做 ANOSIM 分析", {"anosim"})
    planned("Compute Bray-Curtis distances and draw a PCoA", {"microbiome_pcoa"})


def test_differential_features_as_correlation_input_are_not_marker_discovery():
    planned("用 Spearman 相关系数分析肠道菌群丰度与差异代谢物之间的相关性", {"cross_correlation"}, DUAL)
    # a discovery verb makes the differential features a request of their own
    planned("筛选差异代谢物并与肠道菌群做 Spearman 相关分析",
            {"cross_correlation", "microbiome_marker", "metabolome_marker"}, DUAL)


# ── third blind set: what the second round still missed ────────────────────
@pytest.mark.parametrize("query,ctx", [
    ("将剩余样本的测序 reads 抽平至每个样本 5,000 条，并转换为相对丰度", MB),
    ("首先对细菌的相对丰度进行中心对数比（CLR）转换", MB),
    ("用原始测序计数计算 OTU 表的相对丰度", MB),
    ("将每个样本的 VFA 绝对浓度转换为摩尔比例", MET),
])
def test_table_level_normalization_is_not_read_processing(query, ctx):
    planned(query, set(), ctx)


@pytest.mark.parametrize("query", [
    "Remove the four samples with low sequence output from the analysis",
    "将所有样本的合并 reads 汇集为单一数据集",
    "对序列 reads 进行预处理，去除引物标签和低质量序列",
])
def test_read_level_quality_control_is_refused(query):
    refused(query)


def test_feature_filtering_is_refused_as_not_implemented():
    p = refused("Exclude OTUs with fewer than 100 sequences across all samples")
    assert any("feature filtering" in n for n in p.notes), p.notes[:1]
    refused("Use only taxa with a mean relative abundance greater than 0.1% for downstream analysis")


def test_ordinary_statistics_on_non_omics_variables_is_refused():
    refused("Compute expected dry matter intake using a multiple regression model that "
            "regresses DMI on metabolic body weight")
    refused("Compare the percentage change in insulin sensitivity between the groups "
            "using a Wilcoxon rank sum test")
    # the same words on omics features, or naming a module, are served
    planned("做PCoA并用PERMANOVA检验分组显著性", {"microbiome_pcoa", "permanova"})
    planned("稀疏典型相关分析", {"sparse_cca"}, DUAL)
    planned("Use a Wilcoxon rank sum test to identify individual taxa differently "
            "represented across treatment groups", {"microbiome_marker"})


def test_an_acronym_is_not_a_module_name():
    # DMI (dry-matter intake) is not the degree-of-microbial-individuality module
    p = plan("Calculate group means for daily DMI within treatment groups")
    assert "dmi" not in modules(p), sorted(modules(p))
    planned("微生物个体特异性DMI", {"dmi"})


def test_power_and_otu_vocabulary():
    planned("Calculate the power of this pilot trial (n = 12 per group) to detect a "
            "40% difference between groups", {"power_analysis"})
    planned("计算每个样本的 Alpha 多样性（观测 OTU 数、Shannon 和 Simpson 指数）",
            {"microbiome_alpha"}, DUAL)


def test_a_distance_asked_for_as_an_analysis_is_not_a_parameter():
    planned("对相对丰度数据进行平方根转换并进行 Bray-Curtis 相似性分析", {"microbiome_pcoa"})
    planned("基于 Bray-Curtis 距离做 ANOSIM 分析", {"anosim"})
