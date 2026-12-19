"""
Agent Planner
=============
Converts natural language user requests into structured execution plans.

Two modes:
1. Rule Engine (default): Keyword/template matching - works offline, no API key needed
2. LLM Mode: OpenAI/Anthropic GPT planner - requires API key, more flexible

The planner outputs a JSON DAG (Directed Acyclic Graph) where each node is
an analysis step with module name, parameters, and dependencies.
"""
import json
import re
import logging
from typing import Dict, Any, List, Optional, Tuple, Union
from dataclasses import dataclass, field

import pandas as pd

from app.agent.module_registry import MODULE_REGISTRY, get_module_spec, get_module_names

logger = logging.getLogger(__name__)


@dataclass
class PlanStep:
    """A single step in the execution plan."""
    id: str
    module: str
    params: Dict[str, Any] = field(default_factory=dict)
    depends_on: List[str] = field(default_factory=list)
    description: str = ""


@dataclass
class ExecutionPlan:
    """Complete execution plan as a DAG.

    ``clarification_needed`` is set when the planner could not work out which
    analysis the user wants. In that case the plan carries no analysis steps and
    the caller must ask the user to rephrase instead of pretending that a
    validator-only plan is a real analysis.
    """
    query: str
    steps: List[PlanStep]
    estimated_time: str = ""
    notes: List[str] = field(default_factory=list)
    clarification_needed: bool = False
    # Clickable candidate intents offered when clarification_needed is set:
    # [{"label": ..., "query": ...}], nearest first.
    suggestions: List[Dict[str, str]] = field(default_factory=list)
    # Named methods the platform cannot run (e.g. "DESeq2", "FlashWeave"). When
    # set, clarification is final: the LLM fallback is not asked to substitute.
    unavailable_methods: List[str] = field(default_factory=list)
    # The session lacks the data the query needs (no feature table, nothing
    # uploaded, or the only omics layer is ruled out). Final refusal: the LLM
    # fallback receives no session context, so it would happily fabricate a
    # plan for tables that do not exist (round-10 benchmark finding R01/R02).
    data_blocker: bool = False


# ───────────────────────────────────────────────────────────────
# TEMPLATES (Rule Engine)
# ───────────────────────────────────────────────────────────────

ANALYSIS_TEMPLATES = [
    {
        "name": "full_multiomics_pipeline",
        "patterns": [
            r"full.*multi.?omics|complete.*pipeline|run.*all.*analysis|integrat.*everything",
            r"full.*pipeline|whole.*pipeline|entire.*pipeline|end.to.end.*(analysis|pipeline|workflow)",
            r"全部.*分析|完整.*流程|多组学.*整合.*全部|全流程|整个.*流程",
        ],
        "description": "Complete multi-omics pipeline: individual profiling + integration + markers + report",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "microbiome_pcoa", "id": "step2_mb_pcoa", "depends_on": ["step1_validate"]},
            {"module": "metabolome_pca", "id": "step3_met_pca", "depends_on": ["step1_validate"]},
            {"module": "permanova", "id": "step4_permanova_mb", "depends_on": ["step2_mb_pcoa"], "params": {"data_type": "microbiome"}},
            {"module": "permanova", "id": "step5_permanova_met", "depends_on": ["step3_met_pca"], "params": {"data_type": "metabolome"}},
            {"module": "microbiome_marker", "id": "step6_mb_marker", "depends_on": ["step1_validate"]},
            {"module": "metabolome_marker", "id": "step7_met_marker", "depends_on": ["step1_validate"]},
            {"module": "procrustes", "id": "step8_procrustes", "depends_on": ["step2_mb_pcoa", "step3_met_pca"]},
            {"module": "mantel_test", "id": "step9_mantel", "depends_on": ["step1_validate"]},
            {"module": "sparse_cca", "id": "step10_scca", "depends_on": ["step1_validate"]},
            {"module": "cross_correlation", "id": "step11_crosscorr", "depends_on": ["step1_validate"]},
            {"module": "report_generator", "id": "step12_report", "depends_on": ["step2_mb_pcoa", "step3_met_pca", "step4_permanova_mb", "step5_permanova_met", "step6_mb_marker", "step7_met_marker", "step8_procrustes", "step9_mantel"]},
        ],
    },
    {
        "name": "individual_omics_profiling",
        "patterns": [
            r"individual.*omics|profil.*each|separate.*analysis|microbiome.*and.*metabolome.*separately",
            r"分别.*分析|各自.*分析|单独.*分析",
        ],
        "description": "Profile microbiome and metabolome separately with PCoA, PCA, PERMANOVA",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "microbiome_pcoa", "id": "step2_mb_pcoa", "depends_on": ["step1_validate"]},
            {"module": "metabolome_pca", "id": "step3_met_pca", "depends_on": ["step1_validate"]},
            {"module": "permanova", "id": "step4_permanova_mb", "depends_on": ["step2_mb_pcoa"], "params": {"data_type": "microbiome"}},
            {"module": "permanova", "id": "step5_permanova_met", "depends_on": ["step3_met_pca"], "params": {"data_type": "metabolome"}},
        ],
    },
    {
        "name": "marker_discovery",
        "patterns": [
            r"marker.*discover|differential.*abundance|diff.*analysis|biomarker|significant.*feature",
            # Ordinary phrasings: "find differential markers comparing visits",
            # "which markers differ between groups", "differentially abundant taxa".
            r"differential.*(marker|feature|taxa|genera|genus|specie|metabolite)",
            r"(find|identify|discover|show|list|get).*\bmarkers?\b",
            r"\bmarkers?\b.*(between|across|comparing|compare|by group|discovery)",
            r"differential(ly)?.*(analysis|abundant|expressed)",
            r"标记物|差异.*分析|差异.*代谢物|差异.*菌|差异.*标记|差异.*特征|差异.*物种",
            r"菌群.*差异|微生物.*差异|物种.*差异",  # noun-first Chinese order
        ],
        "description": "Marker discovery for both microbiome (CLR+Wilcoxon) and metabolome (log1p+Welch)",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "microbiome_marker", "id": "step2_mb_marker", "depends_on": ["step1_validate"]},
            {"module": "metabolome_marker", "id": "step3_met_marker", "depends_on": ["step1_validate"]},
            {"module": "report_generator", "id": "step4_report", "depends_on": ["step2_mb_marker", "step3_met_marker"]},
        ],
    },
    {
        "name": "procrustes_mantel",
        "patterns": [
            r"procrustes|mantel|align.*microbiome.*metabolome|compare.*ordination",
            r"procrustes|mantel|对齐.*微生物组.*代谢组",
        ],
        "description": "Procrustes alignment and Mantel test for microbiome-metabolome integration",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "microbiome_pcoa", "id": "step2_mb_pcoa", "depends_on": ["step1_validate"]},
            {"module": "metabolome_pca", "id": "step3_met_pca", "depends_on": ["step1_validate"]},
            {"module": "procrustes", "id": "step4_procrustes", "depends_on": ["step2_mb_pcoa", "step3_met_pca"]},
            {"module": "mantel_test", "id": "step5_mantel", "depends_on": ["step1_validate"]},
        ],
    },
    {
        "name": "sparse_cca_rda_o2pls",
        "patterns": [
            r"sparse.*cca|scca|rda|o2pls|canonical.*correlation|redundancy.*analysis",
            r"稀疏.*cca|rda|o2pls|典型.*相关",
        ],
        "description": "Advanced multi-omics integration: Sparse CCA, RDA, and O2PLS",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "sparse_cca", "id": "step2_scca", "depends_on": ["step1_validate"]},
            {"module": "rda", "id": "step3_rda", "depends_on": ["step1_validate"]},
            {"module": "o2pls", "id": "step4_o2pls", "depends_on": ["step1_validate"]},
        ],
    },
    {
        "name": "cross_correlation",
        "patterns": [
            r"cross.*correlation|correlat.*genera.*metabolite|heatmap.*genus.*metabolite",
            r"correlat\w*\s+(the\s+)?(genera|genus|taxa|microbe\w*|bacteri\w*|species)\b",
            r"(?=.*\b(correlat\w*|associat\w*|co-?occurr\w*|relationship|related)\b)"
            r"(genera|genus|taxa|microbe\w*|bacteri\w*)\b.*\b(with|and|against|vs\.?|versus)\b.*metabolit",
            r"交叉.*相关|菌属.*代谢物.*相关|热图.*相关|菌.*代谢物.*关联",
        ],
        "description": "Spearman cross-correlation between bacterial genera and metabolites",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "cross_correlation", "id": "step2_crosscorr", "depends_on": ["step1_validate"]},
        ],
    },
    {
        "name": "network_analysis",
        "patterns": [
            r"network|sparcc|correlation.*network|co.?occurrence",
            r"网络|共现|相关性.*网络",
        ],
        "description": "SparCC correlation network for microbiome taxa",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "network_sparcc", "id": "step2_network", "depends_on": ["step1_validate"]},
        ],
    },
    {
        "name": "pathway_analysis",
        "patterns": [
            r"pathway|kegg|enrichment|functional.*analysis",
            r"通路|kegg|富集.*分析|功能.*分析",
        ],
        "description": "KEGG pathway enrichment and functional prediction",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "pathway_kegg", "id": "step2_pathway", "depends_on": ["step1_validate"]},
            {"module": "functional_prediction", "id": "step3_picrust", "depends_on": ["step1_validate"]},
        ],
    },
    {
        "name": "alpha_diversity",
        "patterns": [
            r"alpha.*diversit|richness|shannon|simpson",
            r"alpha.*多样性|丰富度|香农|辛普森",
        ],
        "description": "Alpha diversity analysis for both microbiome and metabolome",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "microbiome_alpha", "id": "step2_mb_alpha", "depends_on": ["step1_validate"]},
            {"module": "metabolome_alpha", "id": "step3_met_alpha", "depends_on": ["step1_validate"]},
        ],
    },
    {
        "name": "dimensionality_reduction",
        "patterns": [
            r"tsne|umap|t-sne|dimension.*reduction",
            r"tsne|umap|降维|维度.*降低",
        ],
        "description": "Advanced dimensionality reduction with t-SNE and UMAP",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "tsne", "id": "step2_tsne", "depends_on": ["step1_validate"], "params": {"data_type": "microbiome"}},
            {"module": "umap", "id": "step3_umap", "depends_on": ["step1_validate"], "params": {"data_type": "microbiome"}},
        ],
    },
    {
        "name": "auto_analyze",
        "patterns": [
            r"analyze.*data|help.*analyze|analyze.*for.*me|run.*analysis|帮我分析|分析.*数据|自动分析",
            r"what.*can.*do|recommend|suggest.*analysis|应该.*分析",
        ],
        "description": "Auto-detect data type and recommend appropriate analysis pipeline",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "microbiome_pcoa", "id": "step2_mb_pcoa", "depends_on": ["step1_validate"]},
            {"module": "permanova", "id": "step3_permanova", "depends_on": ["step2_mb_pcoa"], "params": {"data_type": "microbiome"}},
            {"module": "microbiome_alpha", "id": "step4_mb_alpha", "depends_on": ["step1_validate"]},
            {"module": "microbiome_marker", "id": "step5_mb_marker", "depends_on": ["step1_validate"]},
            {"module": "network_sparcc", "id": "step6_network", "depends_on": ["step1_validate"]},
        ],
    },
    # ── Research Question Templates ──
    {
        "name": "group_effect_question",
        "patterns": [
            r"treatment.*affect|group.*effect|disease.*affect|分组.*影响|治疗.*影响|疾病.*影响",
            r"does.*treatment|does.*group|is.*there.*difference.*between",
        ],
        "description": "Test whether grouping variable affects microbiome/metabolome composition",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "microbiome_pcoa", "id": "step2_mb_pcoa", "depends_on": ["step1_validate"]},
            {"module": "permanova", "id": "step3_permanova", "depends_on": ["step2_mb_pcoa"], "params": {"data_type": "microbiome"}},
            {"module": "anosim", "id": "step4_anosim", "depends_on": ["step1_validate"]},
        ],
    },
    {
        "name": "association_question",
        "patterns": [
            r"associated.*with|correlated.*with|related.*to|相关|关联",
            r"which.*bacteria.*disease|which.*taxa.*group|what.*features.*associated",
            r"biomarker.*for|marker.*for|indicator.*of",
        ],
        "description": "Find features associated with a phenotype or grouping variable",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "microbiome_marker", "id": "step2_mb_marker", "depends_on": ["step1_validate"]},
            {"module": "random_forest", "id": "step3_rf", "depends_on": ["step1_validate"]},
            {"module": "volcano", "id": "step4_volcano", "depends_on": ["step2_mb_marker"]},
        ],
    },
    {
        "name": "integration_question",
        "patterns": [
            r"microbiome.*metabolome.*correlated|microbiome.*metabolome.*related",
            r"integrat.*microbiome.*metabolome|关联.*微生物组.*代谢组",
            r"two.*omics.*together|multi.*omics.*integrat",
        ],
        "description": "Integrate microbiome and metabolome data to find cross-omics associations",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "microbiome_pcoa", "id": "step2_mb_pcoa", "depends_on": ["step1_validate"]},
            {"module": "metabolome_pca", "id": "step3_met_pca", "depends_on": ["step1_validate"]},
            {"module": "procrustes", "id": "step4_procrustes", "depends_on": ["step2_mb_pcoa", "step3_met_pca"]},
            {"module": "mantel_test", "id": "step5_mantel", "depends_on": ["step1_validate"]},
            {"module": "cross_correlation", "id": "step6_crosscorr", "depends_on": ["step1_validate"]},
        ],
    },
    {
        "name": "temporal_question",
        "patterns": [
            r"change.*over.*time|temporal.*change|longitudinal|time.*series",
            r"随时间.*变化|纵向.*分析|时间.*序列",
            r"how.*does.*change.*over|trajectory.*analysis",
        ],
        "description": "Analyze microbiome changes over time or across timepoints",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
            {"module": "microbiome_pcoa", "id": "step2_mb_pcoa", "depends_on": ["step1_validate"]},
            {"module": "permanova", "id": "step3_permanova", "depends_on": ["step2_mb_pcoa"], "params": {"data_type": "microbiome"}},
            {"module": "maaslin3", "id": "step4_maaslin", "depends_on": ["step1_validate"]},
        ],
    },
    {
        "name": "method_recommendation",
        "patterns": [
            r"what.*method|which.*test|what.*analysis|should.*use|推荐.*方法",
            r"appropriate.*method|suitable.*test|best.*method|用什么方法",
            r"longitudinal.*method|compositional.*method|paired.*method",
        ],
        "description": "Recommend appropriate statistical methods based on data characteristics",
        "steps": [
            {"module": "data_validator", "id": "step1_validate"},
        ],
        # Advisory templates deliberately plan no analysis steps - the answer is a
        # method recommendation (see /agent/recommend), not a DAG. Flagged so the
        # validator-only plan is never presented as if it were an analysis.
        "advisory": True,
        "notes": ["This is a method recommendation request. The Agent will provide method suggestions based on data characteristics."],
    },
    {
        # Eight-step analysis order for metagenome + metabolome data, from the
        # reading guide to Muller, Bamberger & Borenstein (Nat. Microbiol.
        # 2026); the machine-readable protocol with decision points, pitfalls
        # and the method table is app/agent/protocols/multiomics_muller2026.json.
        # Asking for the protocol is consent for the whole order: a method
        # named in the same request is ADDED to it, never substituted for it
        # (``keep_all_steps`` exempts it from template-vs-named-method
        # dominance). Steps 6-8 (prediction / subtyping / knowledge) are the
        # protocol playbooks; they are named in the plan notes.
        "name": "protocol_multiomics",
        # Only distinctive phrasings trigger it: "the eight steps", the source
        # authors, a (multi-)omics "protocol", the association-before-pairs
        # order. Generic step words ("step by step", "第一步") are deliberately
        # absent - a request that lists its own steps must not get the order.
        "patterns": [
            r"八步|8\s*步|eight[- ]step",
            r"muller|bamberger|borenstein",
            r"(多组学|组学|multi.?omics|omics|宏基因组).{0,12}(协议|protocol)|(协议|protocol).{0,8}(多组学|multi.?omics)|分析协议|analysis protocol",
            r"按(?!时间).{0,8}顺序.{0,14}(分析|推进|做|走)|(多组学|宏基因组).{0,12}分析顺序|分析顺序",
            r"先.{0,10}(整体|全局).{0,14}(关联|相关).{0,16}再.{0,12}(定位|具体|逐对|找出)",
            r"first.{0,40}(global|overall).{0,40}(associat|correlat).{0,60}(then|before)",
            r"(多组学|宏基因组).{0,12}(分析流程|分析方案|怎么分析|如何分析|如何安排|怎么安排|标准流程)",
        ],
        # wins a tie against an older template that matched equally often
        "priority": 1,
        "description": ("Eight-step multi-omics protocol (reading guide to Muller, Bamberger & "
                        "Borenstein 2026): check sample correspondence, quality-control each "
                        "layer, basic results per layer, global cross-omics association, then "
                        "the specific microbe-metabolite pairs"),
        "keep_all_steps": True,
        "steps": [
            {"module": "data_validator", "id": "step1_validate",
             "description": "八步协议 · 准备：校验两张表与元数据"},
            {"module": "sample_linkage", "id": "step2_linkage", "depends_on": ["step1_validate"],
             "description": "八步协议 · 第 1 步：核对两层样本的对应关系"},
            {"module": "omics_qc", "id": "step3_qc", "depends_on": ["step1_validate", "step2_linkage"],
             "description": "八步协议 · 第 2 步：逐层质控（深度、稀疏度、缺失值、批次关联）"},
            {"module": "microbiome_pcoa", "id": "step4_mb_pcoa", "depends_on": ["step1_validate"],
             "description": "八步协议 · 第 3 步：微生物组 PCoA"},
            {"module": "metabolome_pca", "id": "step5_met_pca", "depends_on": ["step1_validate"],
             "description": "八步协议 · 第 3 步：代谢组 PCA"},
            {"module": "permanova", "id": "step6_permanova_mb", "depends_on": ["step4_mb_pcoa"],
             "params": {"data_type": "microbiome"},
             "description": "八步协议 · 第 3 步：微生物组 PERMANOVA"},
            {"module": "permanova", "id": "step7_permanova_met", "depends_on": ["step5_met_pca"],
             "params": {"data_type": "metabolome"},
             "description": "八步协议 · 第 3 步：代谢组 PERMANOVA"},
            {"module": "layer_association", "id": "step8_layer_assoc", "depends_on": ["step2_linkage"],
             "description": "八步协议 · 第 3 步：哪一层更有信息量（逐层 R² + 单组学交叉验证对照）"},
            {"module": "microbiome_marker", "id": "step9_mb_marker", "depends_on": ["step1_validate"],
             "description": "八步协议 · 第 3 步：差异菌"},
            {"module": "metabolome_marker", "id": "step10_met_marker", "depends_on": ["step1_validate"],
             "description": "八步协议 · 第 3 步：差异代谢物"},
            {"module": "mantel_test", "id": "step11_mantel", "depends_on": ["step2_linkage"],
             "description": "八步协议 · 第 4 步：Mantel 检验（整体关联）"},
            {"module": "procrustes", "id": "step12_procrustes", "depends_on": ["step4_mb_pcoa", "step5_met_pca"],
             "description": "八步协议 · 第 4 步：Procrustes 排序对齐"},
            {"module": "partial_mantel", "id": "step13_partial_mantel", "depends_on": ["step11_mantel"],
             "description": "八步协议 · 第 4 步：偏 Mantel（校正协变量后的整体关联）"},
            {"module": "mofa", "id": "step14_mofa", "depends_on": ["step2_linkage"],
             "description": "八步协议 · 第 4 步：MOFA+ 共同变化因子"},
            {"module": "adjusted_association", "id": "step15_adjusted_association", "depends_on": ["step11_mantel"],
             "description": "八步协议 · 第 5 步：校正协变量后的菌—代谢物偏相关（BH）"},
            {"module": "halla", "id": "step16_halla", "depends_on": ["step11_mantel"],
             "description": "八步协议 · 第 5 步：HAllA 分层全关联检验"},
            {"module": "mmvec", "id": "step17_mmvec", "depends_on": ["step2_linkage"],
             "description": "八步协议 · 第 5 步：mmvec 条件概率 P(代谢物 | 微生物)"},
            {"module": "report_generator", "id": "step18_report",
             "depends_on": ["step2_linkage", "step3_qc", "step4_mb_pcoa", "step5_met_pca", "step6_permanova_mb",
                            "step7_permanova_met", "step8_layer_assoc", "step9_mb_marker", "step10_met_marker",
                            "step11_mantel", "step12_procrustes", "step13_partial_mantel", "step14_mofa",
                            "step15_adjusted_association", "step16_halla", "step17_mmvec"],
             "description": "八步协议 · 汇总报告（第 1–5 步）"},
        ],
        "notes": [
            "Eight-step multi-omics protocol, steps 1-5 (reading guide to Muller, Bamberger & "
            "Borenstein, Nat. Microbiol. 2026): sample correspondence -> per-layer QC -> basic "
            "results -> global association -> specific microbe-metabolite pairs. The review "
            "itself has no numbered protocol; the order is the guide's.",
            "Name covariates (age, sex, batch, drugs, diet) in the request, or pass them as the "
            "covariates parameter of the association steps; without them partial Mantel and "
            "adjusted association run unadjusted and say so.",
            "Steps 6-8 are separate playbooks: multiomics_protocol_prediction (does integration "
            "beat the best single omics?), multiomics_protocol_subtyping (SNF / iCluster with "
            "stability), multiomics_protocol_knowledge (biological knowledge + validation plan).",
            "GET /agent/protocols/multiomics_muller2026 returns every step's goal, decision "
            "points and pitfalls; GET /agent/method-selector?q=... matches a question to the "
            "quick-reference table.",
        ],
    },
]


# ───────────────────────────────────────────────────────────────
# CLARIFICATION SUGGESTIONS
# ───────────────────────────────────────────────────────────────

# Curated clickable candidates offered when a query cannot be mapped onto any
# analysis. Ranked by keyword overlap with the user's query so the nearest
# intents come first; each "query" is a full natural-language request the
# rule engine is known to handle, so clicking one always produces a plan.
SUGGESTION_CATALOG: List[Dict[str, Any]] = [
    {
        "label": "完整多组学流程（验证→PCoA/PCA→PERMANOVA→标志物→整合→报告）",
        "query": "用完整流程分析演示数据：先做数据验证，然后微生物组 PCoA 和代谢组 PCA，接着 PERMANOVA 检验 Visit 效应，再找 Day 0 与各访视的差异标志物，最后做 Procrustes 和 Mantel 整合分析并生成报告。",
        "keywords": ["完整", "流程", "full", "pipeline", "所有", "全部", "multiomics", "multi-omics", "整个"],
    },
    {
        "label": "群落结构随分组变化（PCoA + PERMANOVA）",
        "query": "菌群群落结构在不同 Visit 之间是否有显著差异？做 PCoA 展示，并用 PERMANOVA 和 ANOSIM 检验。",
        "keywords": ["pcoa", "群落", "结构", "permanova", "beta", "分组", "组间", "visit", "ordination", "pca", "nmds", "排序"],
    },
    {
        "label": "差异标志物筛选（火山图）",
        "query": "比较 Day 0 (T4) 与后续每次访视，分别筛选微生物组（CLR+Wilcoxon）和代谢组（log1p+Welch）的差异标志物。",
        "keywords": ["标志物", "marker", "biomarker", "differential", "筛选", "火山", "volcano", "显著", "差异菌", "差异代谢"],
    },
    {
        "label": "菌群-代谢物关联整合",
        "query": "分析菌群与代谢物之间的关联：先做 cross-correlation，再做 sparse CCA，最后用 Procrustes 和 Mantel 检验两组学整体一致性。",
        "keywords": ["关联", "整合", "integration", "correlation", "cca", "procrustes", "mantel", "一致", "相关", "关系"],
    },
    {
        "label": "Alpha 多样性比较",
        "query": "比较各访视之间微生物组的 alpha 多样性（Shannon、Simpson）是否有显著差异。",
        "keywords": ["alpha", "多样性", "diversity", "shannon", "simpson", "丰富度", "richness"],
    },
    {
        "label": "共现网络分析（SparCC）",
        "query": "构建微生物组的 SparCC 共现网络，找出关键 hub 菌。",
        "keywords": ["网络", "network", "sparcc", "共现", "hub"],
    },
]


def _rank_suggestions(query: str, limit: int = 3) -> List[Dict[str, str]]:
    """Rank the suggestion catalog by keyword overlap with the query.

    Returns up to ``limit`` candidates; with zero overlap the catalog head
    (the most common classroom intents) is returned instead of nothing.
    """
    q = query.lower()
    scored = sorted(
        SUGGESTION_CATALOG,
        key=lambda s: -sum(1 for k in s["keywords"] if k in q),
    )
    top = [s for s in scored if any(k in q for k in s["keywords"])][:limit]
    if not top:
        top = scored[:limit]
    return [{"label": s["label"], "query": s["query"]} for s in top]

# ───────────────────────────────────────────────────────────────
# DATA-AWARE PLANNING
# ───────────────────────────────────────────────────────────────

def _infer_data_type_from_files(file_list: List[str]) -> Dict[str, Any]:
    """Infer data types from uploaded file names/extensions."""
    data_types = {
        "has_microbiome": False,
        "has_metabolome": False,
        "has_metaphlan": False,
        "has_humann3": False,
        "has_metadata": False,
        "format": "unknown",
    }
    
    for fname in file_list:
        fname_lower = fname.lower()
        if any(k in fname_lower for k in ['metaphlan', 'clade_name']):
            data_types["has_metaphlan"] = True
            data_types["has_microbiome"] = True
        if any(k in fname_lower for k in ['humann3', 'humann', 'genefamilies', 'pathabundance']):
            data_types["has_humann3"] = True
        if any(k in fname_lower for k in ['microbiome', 'microbe', 'microbial', '16s', 'otu', 'asv', 'species', 'feature_table']):
            data_types["has_microbiome"] = True
        if any(k in fname_lower for k in ['metabolome', 'metabolite', 'lcms', 'gcms']):
            data_types["has_metabolome"] = True
        if any(k in fname_lower for k in ['metadata', 'meta', 'sample']):
            data_types["has_metadata"] = True
    
    # Determine format
    if data_types["has_metaphlan"]:
        data_types["format"] = "metaphlan"
    elif data_types["has_humann3"]:
        data_types["format"] = "humann3"
    elif data_types["has_microbiome"] and data_types["has_metabolome"]:
        data_types["format"] = "multiomics"
    elif data_types["has_microbiome"]:
        data_types["format"] = "microbiome"
    elif data_types["has_metabolome"]:
        data_types["format"] = "metabolome"
    
    return data_types


def _get_recommended_steps(data_info: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Get recommended analysis steps based on detected data types."""
    steps = [{"module": "data_validator", "id": "step1_validate"}]
    step_num = 2
    
    if data_info["has_metaphlan"]:
        # MetaPhlAn data: PCoA, alpha, markers, network, pathway (from species)
        steps.append({"module": "microbiome_pcoa", "id": f"step{step_num}_mb_pcoa", "depends_on": ["step1_validate"]})
        step_num += 1
        steps.append({"module": "microbiome_alpha", "id": f"step{step_num}_mb_alpha", "depends_on": ["step1_validate"]})
        step_num += 1
        steps.append({"module": "permanova", "id": f"step{step_num}_permanova", "depends_on": [f"step{step_num-2}_mb_pcoa"], "params": {"data_type": "microbiome"}})
        step_num += 1
        steps.append({"module": "microbiome_marker", "id": f"step{step_num}_mb_marker", "depends_on": ["step1_validate"]})
        step_num += 1
        steps.append({"module": "network_sparcc", "id": f"step{step_num}_network", "depends_on": ["step1_validate"]})
        step_num += 1
    
    if data_info["has_humann3"]:
        # HUMAnN3 data: functional PCA, pathway analysis, functional markers
        steps.append({"module": "functional_prediction", "id": f"step{step_num}_func", "depends_on": ["step1_validate"]})
        step_num += 1
        steps.append({"module": "pathway_kegg", "id": f"step{step_num}_pathway", "depends_on": ["step1_validate"]})
        step_num += 1
    
    if data_info["has_microbiome"] and not data_info["has_metaphlan"]:
        # Standard microbiome (16S)
        steps.append({"module": "microbiome_pcoa", "id": f"step{step_num}_mb_pcoa", "depends_on": ["step1_validate"]})
        step_num += 1
        steps.append({"module": "microbiome_alpha", "id": f"step{step_num}_mb_alpha", "depends_on": ["step1_validate"]})
        step_num += 1
        steps.append({"module": "permanova", "id": f"step{step_num}_permanova", "depends_on": [f"step{step_num-2}_mb_pcoa"], "params": {"data_type": "microbiome"}})
        step_num += 1
        steps.append({"module": "microbiome_marker", "id": f"step{step_num}_mb_marker", "depends_on": ["step1_validate"]})
        step_num += 1
        steps.append({"module": "network_sparcc", "id": f"step{step_num}_network", "depends_on": ["step1_validate"]})
        step_num += 1
    
    if data_info["has_metabolome"]:
        steps.append({"module": "metabolome_pca", "id": f"step{step_num}_met_pca", "depends_on": ["step1_validate"]})
        step_num += 1
        steps.append({"module": "metabolome_marker", "id": f"step{step_num}_met_marker", "depends_on": ["step1_validate"]})
        step_num += 1
    
    if data_info["has_microbiome"] and data_info["has_metabolome"]:
        # Multi-omics integration
        steps.append({"module": "procrustes", "id": f"step{step_num}_procrustes", "depends_on": [f"step{step_num-4}_mb_pcoa" if data_info['has_microbiome'] else "step1_validate", f"step{step_num-2}_met_pca"]})
        step_num += 1
        steps.append({"module": "mantel_test", "id": f"step{step_num}_mantel", "depends_on": ["step1_validate"]})
        step_num += 1
    
    return steps

# ───────────────────────────────────────────────────────────────
# KEYWORD-BASED MODULE DETECTION
# ───────────────────────────────────────────────────────────────

MODULE_KEYWORDS = {
    # Community Structure
    "microbiome_pcoa": ["pcoa", "bray-curtis", "principal coordinate", "microbiome.{0,30}ordination", "微生物组.*pcoa", "bray", "ordination", "beta.*diversit", "beta 多样性", "β多样性"],
    "metabolome_pca": ["pca", "principal component", "metabolome.{0,30}pca", "代谢组.{0,12}pca", "代谢物.{0,8}主成分", "pca.{0,30}metabolome"],
    "microbiome_nmds": ["nmds", "non-metric", "multidimensional.{0,12}scaling"],
    "tsne": ["tsne", "t-sne", "tsne.*plot"],
    "umap": ["umap", "uniform.*manifold"],
    "permanova": ["permanova", "adonis", "metadata.*effect", "分组.*效应", "置换.*方差", "group.*effect", "treatment.*effect"],
    "anosim": ["anosim", "analysis.*similarities"],
    "microbiome_alpha": ["alpha.{0,12}diversit", "richness", "(?<!jensen-)(?<!jensen )shannon", "simpson", "pielou", "alpha diversity",
                         "alpha.*多样"],
    "metabolome_alpha": ["metabolome.*alpha", "metabolite.*richness"],
    
    # Differential Analysis
    "microbiome_marker": ["microbiome.{0,30}marker", "microbiome.{0,30}differential", "clr.*wilcoxon",
    # the module's test named for taxa: "Wilcoxon rank sum test ... to identify
    # individual taxa differently represented across groups"
    # boundaries are written out: the import-time normaliser turns "\b(" into a
    # look-BEHIND, the wrong side for the boundary that closes the group
    r"(?=.*(?<![A-Za-z0-9])(taxa|taxon|otus?|asvs?|genus|genera|species|features?)(?![A-Za-z0-9])(?!\s+(richness|diversity)))(?=.*\b(wilcoxon|mann-?whitney|rank[- ]sum)\b)",
    r"(?=.*(?:菌|物种|OTU|ASV|特征))(?=.*秩和)", "微生物组.*标记", "微生物组.{0,8}差异", "菌群.{0,10}差异", "差异.{0,10}菌群", "differential.{0,20}abundance", "biomarker", "biomarker.{0,20}discovery", "marker.{0,20}discovery", "significant.*taxa", "significant.*feature", "differential.{0,30}marker", "diff.{0,12}taxa", "差异.*标记", "标记.*发现",
                          # "which taxa are enriched/depleted" is a differential-abundance question
                          "差异菌", "菌.{0,6}富集", "富集.{0,8}菌", "哪些.{0,6}菌", "菌.{0,10}(增加|减少|升高|降低|变化)",
                          r"enriched\b.{0,60}\b(taxa|bacteri\w*|genera|genus|species|microb\w*)", r"(taxa|bacteri\w*|genera|genus|species|microb\w*)\b.{0,60}\b(enriched|depleted)"],
    "metabolome_marker": ["metabolome.{0,30}marker", "metabolome.{0,30}differential", "代谢组.*标记", "代谢物.*差异", "差异.*代谢物", "differential.{0,30}metabolite",
    # the module's test named for metabolites
    r"(?=.*\b(metabolites?|compounds?)\b)(?=.*\b(wilcoxon|mann-?whitney|rank[- ]sum|welch|t-?tests?)\b)"],
    "maaslin3": ["maaslin", "multivariate.*association", "mixed.*effects?", "longitudinal.*analysis", "纵向.*分析", "重复.*测量",
                 "协变量", "covariat", r"adjust\w*.{0,24}\bfor\b",
                 r"adjust\w*.{0,24}(confound|covariat)", r"混杂.{0,6}(因素|变量).{0,16}(调整|校正|控制|纳入)",
                 r"linear.{0,3}models?", r"\blimma\b", "多变量.{0,4}(线性|模型|关联)",
                 "mixed.{0,3}models?", "线性混合"],
    
    # Machine Learning
    "random_forest": ["random.*forest", "rf.{0,30}importance", r"feature[\s\-]{0,2}importance", "机器学习", "randomforest",
                     "随机森林", "classification"],
    
    # Network
    "network_sparcc": ["network", "sparcc", "网络", "共现", "co-occurrence", "co.*occurrence", "correlation.*network"],
    
    # Functional
    # Bare "富集" (enriched) used to route here, so "哪些菌在牙龈炎进展中富集？"
    # ("which bacteria are enriched as gingivitis progresses?") was planned as
    # KEGG pathway enrichment. Pathway routing now needs a pathway/function word.
    "pathway_kegg": ["pathway", "kegg", "通路", "通路.{0,12}富集", "富集.{0,12}通路", "功能.{0,8}富集", "富集分析", "pathway.*enrichment", "enrichment.*analysis"],
    "functional_prediction": ["picrust", "picrust2", "tax4fun", "piphillin", "functional.*prediction", "功能.*预测", "gene.*prediction"],
    
    # Integration
    # bare "alignment"/"对齐" routed read alignment and MS peak alignment here
    "procrustes": ["procrustes", "排序.{0,6}对齐", "ordination.{0,16}alignment"],
    "mantel_test": ["mantel", "距离.*相关", "distance.*correlation"],
    "cross_site_permanova": ["cross.?site.*(variance|permanova|explain)", "位点.*解释", "跨位点.*方差", "cross.?site.*permanova",
                             "跨位点.*permanova", "多位点.*permanova",
                             "explained variance.*site", "多位点.*解释"],
    "cross_omics_gbdt": ["gbdt", "gradient boost", "predict.*metabolite.*(micro|taxa|genus)",
                         "特征.*可重复性", "nested.*cv", "预测.*代谢物", "梯度提升", "gradient.?boost", "xgboost", "lightgbm"],
    "cross_site_network": ["cross.?site.*network", "位点.*网络", "跨位点.*关联.*网络",
                           "shared.*(metabolite|target)", "hub.*genus"],
    "cross_site_concordance": ["concordan", "同向", "跨位点.*(一致|同向)", "多位点.*共同.*(富集|关联)",
                               "consistent.*direction.*site"],
    "sparse_cca": ["sparse.*cca", "scca", "canonical", "典型.*相关"],
    "rda": ["rda", "redundancy", "冗余.*分析"],
    "o2pls": ["o2pls", "joint.*variation", "orthogonal"],
    "cross_correlation": ["cross.*correlation", "heatmap", "genus.{0,40}metabolite", "菌属.*代谢物",
    # the registry contract is "Spearman rank correlation between bacterial
    # genera and metabolites": a correlation word together with one microbiome
    # word and one metabolite word, in any order
    r"(?=.*correlat)(?=.*metabolit)(?=.*\b(microbiome|microbial|microbes?|bacteri\w*|taxa|genus|genera|species|fungi|communit\w*)\b)",
    r"(?=.*(?:相关|关联))(?=.*代谢物)(?=.*(?:菌|微生物))"],
    # NOTE: key was "moafa" (typo), so MOFA+ queries never routed anywhere. The
    # pattern also used "mofa\+" in a non-raw string, an invalid escape sequence.
    "mofa": ["mofa", r"mofa\+", "factor.*analysis", "multi-omics.*factor"],
    "diablo": ["diablo", "spls-da", "mixomics", "nipals", "multi.?block.*pls"],
    "wgcna": ["wgcna", "weighted.*co-expression", "module.*detection", "module.*analysis",
              "module.?trait", "co.?expression", "eigen.?(gene|taxa|microbe|feature)"],
    
    # Phylogenetic
    # bare "phylogenetic"/"系统发育" routed tree building and phylogenetic-
    # signal requests here (blind set B); only distances and diversity do
    "unifrac": ["unifrac", "weighted.{0,20}unifrac", "unweighted.{0,20}unifrac", "phylogenetic.{0,20}distance",
                "phylogenetic.{0,14}(distance|diversit)", r"phylogen\w*.{0,10}distances?",
                "系统发育.{0,10}(距离|多样性)",
                "faith", r"\bs-?pd\b"],
    
    # Strain/Source
    "strain_analyzer": [r"strain[\s-]*level", r"strain.{0,14}(profil|analys|track|identif|deconvol|assign|resolv)",
                        r"strain2bscan", r"\bani\b", "菌株"],
    "source_tracking": ["feast", "source.*track", "溯源", "source.*contribution"],
    
    # Report
    "report_generator": ["report", "pdf", "报告", "generate.*report", "export.*pdf"],
    
    # Visualization
    "taxonomy_bar": ["bar.*plot", "stacked.*bar", "taxonomy.*bar", "composition.*plot", "物种.*组成", "堆叠.*柱状图"],
    "rarefaction": ["rarefaction", "rarefaction.*curve", "sequencing.*depth", "稀疏.*曲线", "测序.*深度", "稀释曲线", "稀疏化曲线", "稀疏化"],
    "volcano": ["volcano", "volcano.*plot", "火山.*图"],
    "heatmap": ["heatmap", "heat.*map", "热图"],
    "upset": ["upset", "upset.*plot", "intersection.{0,20}plot", "intersections?", "韦恩"],
    
    # Enterotype
    "enterotype": ["enterotype", "肠型", "dirichlet.*multinomial", "dmm", "cluster.*microbiome",
                  "k.?means", "jensen.?shannon", "medoid", r"\bpam\b", "分型",
                  "样本聚类", "聚类分型", "聚类分析", "community.*typ"],
    
    # ALDEx2 / Songbird
    "aldex2": ["aldex2", "aldex", "compositional.*test"],
    "songbird": ["songbird", "qurro", "differential.*rank", "multinomial"],
    
    # Experimental Design Aware
    "batch_correction": ["batch", "batch.*effect", "批次.*效应", "combat", "mmuphin"],
    "paired_differential_test": ["paired", "配对", "成对", "paired.*test", "before.?after",
                                "pre.?post", "signed.?rank", "wilcoxon.*signed", "前后.{0,8}(比较|差异|变化|检验)"],
    "outlier_detection": ["outlier", "异常值", "离群", "outlier.*detect", "异常样本", "异常检测"],
    "normalization": ["normalize", "normalization", "standardize", "标准化", "归一化", r"\braref(y|ying|ied)\b",
                      # resampling to an even depth is the rarefaction method
                      "singleton", "resampl", r"even(ing)?\s+depth", "subsamp",
                      # the registry's own method names, and the conversions users ask for
                      r"(?<![A-Za-z0-9])clr(?![A-Za-z0-9])", r"(?<![A-Za-z0-9])ilr(?![A-Za-z0-9])",
                      r"(?<![A-Za-z0-9])tss(?![A-Za-z0-9])", r"(?<![A-Za-z0-9])css(?![A-Za-z0-9])",
                      r"(?<![A-Za-z0-9])tmm(?![A-Za-z0-9])", r"(?<![A-Za-z0-9])log1p(?![A-Za-z0-9])",
                      r"(?<![A-Za-z0-9])log10(?![A-Za-z0-9])", "pareto", r"z-?score", "分位数",
                      "中心对数比", "对数比", "摩尔比例", r"molar\s+(proportion|percentage|ratio)", "抽平", "抽稀",
                      r"pseudo.?count", "伪计数", "平方根转换", r"(?<![A-Za-z0-9])sqrt(?![A-Za-z0-9])",
                      r"log-?transform", "对数转换",
                      # a bare "relative abundance" may just name the table; the
                      # request is a conversion only when it says so
                      r"(计算|转换|换算|comput|convert|calculat)\w*.{0,30}(相对丰度|relative abundance)"],

    # Registered modules that previously had no keywords and so could not be
    # reached from natural language at all.
    "ancom_bc": ["ancom", "ancom-bc", "ancombc", "bias.?correct"],
    "spiec_easi": ["spiec", "spiec-easi", "spieceasi", "glasso", "graphical.*lasso", "inverse.*covariance",
                r"\bstars?\b", "stars.*stability"],
    "permanova_strata": ["stratified.*permanova", "permanova.*strata", "strata", "分层.*permanova", "区组",
                      "adonis2", "restricted.*permutation", "置换.{0,6}(限制|分层|区组)"],
    "imputation": ["imput", "missing.*value", "缺失值"],
    "rgcca": ["rgcca", "generali[sz]ed.*canonical", "multi.?block"],
    "mefisto": ["mefisto"],
    "mmvec": ["mmvec", "microbe.?metabolite.*(embedding|co.?occurrence)", "共现概率", "conditional.*probability.*metabolite"],
    "spatial_gradient": ["spatial.*gradient", "distance.?decay", "correlogram", "空间.*梯度", "decay", "距离衰减"],
    # "DMI" is also dry-matter intake: the acronym binds only next to a
    # microbiome or individuality word
    "dmi": [r"(?=.*(?:microb|individuality|菌|个体))(?<![A-Za-z0-9])dmi(?![A-Za-z0-9])", "individuality", "个体.*特异"],
    "icc_stability": [r"\bicc\b", "intraclass", r"\bstability\b", "between.?subject", "within.?subject",
                     "方差分解", "个体内", "个体间", "(时间|纵向|个体|菌群|分类单元|taxa).{0,8}稳定性",
                     "稳定性.{0,6}(icc|系数|分析|评估)"],

    # Dysbiosis index & mediation (P0 requirement pool)
    "dysbiosis_index": ["dysbiosis", "md.?index", "失衡指数", "菌群.*失衡",
                        r"enriched.*depleted.*(ratio|index|score)"],
    "opls_da": [r"opls", r"opls.?da", r"orthogon\w*.*partial.*least.*square",
                "vip.*score", r"s.?plot", "正交.*偏最小二乘", r"\bpls.?da\b",
                r"\bplsda\b", "偏最小二乘判别"],
    "bidirectional_mediation": ["mediation", "中介.*分析", "中介.*效应", "indirect.*effect",
                                "mediate", "bidirectional.*mediation", "双向.*中介"],

    # Causal effect estimation (IPTW; P2 requirement pool, registered 2026-12-01)
    "causal_effect": [r"causal.{0,12}effect", r"treatment.{0,6}effect",
                      r"\b(ate|ite)\b",
                      r"因果.*(效应|估计|推断)", r"(iptw|倾向.{0,4}(评分|得分))",
                      r"(暴露|干预|处理).*(效应|影响|因果)", r"confound.{0,12}(adjust|effect)",
                      r"propensity", r"love.?plot", r"covariate.{0,8}balance",
                      r"inverse.{0,8}probability", r"倾向性?评分"],

    # Interaction-term GBDT (Zhang 2026, P1 requirement pool)
    "gbdt_interaction": [r"interaction.*(gbdt|boost|gradient)", r"(gbdt|boost|gradient).*interact",
                         r"交互.*(gbdt|梯度提升|boost)", r"synerg\w*(microb|metabol)",
                         r"(gut.*oral|oral.*gut).*(interact|交互)", r"乘积.*交互",
                         r"interaction.*feature.*model"],
    "metabolite_class_enrichment": ["代谢物.*类别富集", "类别富集", "化学.*富集",
                                    "class enrichment", "metabolite.*class",
                                    "超几何.*富集", "hmdb.*superclass", "通路外.*富集",
                                    "over.?representation", "hypergeometric", "chemical.?class",
                                    "代谢物.{0,12}富集", "富集.{0,6}代谢物", "代谢.{0,4}(通路|途径).{0,6}富集"],
    "differential_prevalence": ["差异患病率", "患病率.*差异", "检出率.*差异",
                                "有无.*差异", "differential prevalence",
                                "prevalence.*differen", "presence.?absence.*(differen|比较|组间)",
                                "检出率", "beta.?binomial", "dipper", r"\bdipper\b"],
    "metabolic_contribution": ["代谢贡献", "贡献潜力", "微生物.*(贡献|支配).*代谢",
                               "mimosa", "metabolic contribution",
                               "contribution potential", "agora", "metabolic.{0,8}capacity",
                               "代谢能力", "代谢物.{0,10}(来源|归因|贡献)"],
    "envfit": ["envfit", "环境.*向量", "环境因子.*投影", "env.*vector",
               "排序.*环境", "环境.*拟合", "centroid", "environmental.{0,24}(fit|vector)",
               "fit.{0,24}environment",
               r"correlat\w*.{0,40}(principal coordinates?|ordination|pcoa|nmds)",
               r"(principal coordinates?|ordination|pcoa|nmds).{0,40}correlat\w*",
               r"(fit|relate|project)\w*.{0,30}(metadata|environmental|clinical|numeric)\s+(variables?|factors?).{0,30}(ordination|pcoa|nmds|axes)"],
    "power_analysis": ["样本量", "功效分析", "检验效能", "sample size",
                       "power analysis", "statistical power", "需要多少样本", "sample.?size", "样本含量",
                       r"(?<![A-Za-z0-9])power(?![A-Za-z0-9])"],

    # Multi-omics eight-step protocol (reading guide to Muller, Bamberger &
    # Borenstein, Nat. Microbiol. 2026).
    # Each entry binds the registry description's own terms.  Specific names
    # supersede their generic siblings through _SPECIFIC_OVERRIDES below.
    "sample_linkage": [r"sample linkage", r"linkage check", r"sample correspondence", r"pairing check",
                       r"check.*paired samples", r"paired samples.*check", r"sample pairing",
                       r"link_by", "样本对应", "样本配对", "配对检查", "样本关联检查"],
    "omics_qc": [r"omics qc", r"quality control", r"qc.*per.?(layer|omic)", r"per.?(layer|omic).*qc",
                 r"layer qc", r"batch association", r"low.?prevalence", r"heteroscedastic",
                 r"depth.*sparsity", "组学.*质控", "质量控制", "各组学.*(质量|质控)", "逐组学.*(质量|质控)"],
    "layer_association": [r"layer association", r"per.?layer signal", r"per.?omic signal",
                          r"which (omic|layer).{0,20}informative",
                          r"most informative (omic|layer|data type)", r"informative (omic|layer)",
                          r"single.?omic.{0,12}baseline", r"best single.?omic",
                          "哪(个|一层).{0,8}(组学|层).{0,12}信息", "单组学.{0,8}基线", "各层.{0,8}信号"],
    "partial_mantel": [r"partial mantel", r"mantel.{0,40}(control|adjust|covariat)",
                       r"(control|adjust|covariat).{0,40}mantel", r"\bmrm\b",
                       r"multiple regression on distance", r"偏曼特尔", "偏mantel"],
    "adjusted_association": [r"adjusted association", r"covariate.?adjusted", r"partial spearman",
                             r"partial kendall", r"confounder.{0,30}(association|correlat)",
                             r"association.{0,60}(adjust|control).{0,30}(covariat|confound|batch|drug|diet)",
                             r"variance partition", "校正.{0,8}(关联|相关)", "偏相关", "协变量.{0,8}(调整|校正)"],
    "halla": [r"\bhalla\b", r"hierarchical all.?against.?all", r"all-against-all association"],
    # "prediction of metabolites" on its own names no model (gradient boosting
    # has its own module), so only the named method, the MelonnPan phrasing and
    # the elastic-net wording bind here
    "melonnpan": [r"melonnpan", r"metabolite prediction", r"elastic.?net.{0,40}metabolit",
                  r"imput.{0,20}metabolom", "代谢物.{0,8}预测"],
    "mimenet": [r"mimenet", r"neural network.{0,40}metabolit", r"metabolit.{0,40}neural network",
                r"神经网络.{0,20}代谢物"],
    "integration_strategy": [r"integration strateg", r"early.{0,8}(and|vs|versus|or|与).{0,8}late integration",
                             r"early integration", r"late integration", r"intermediate integration",
                             r"beat.{0,20}single.?omic", r"better than.{0,30}(single.?omic|microbiome alone|metabolome alone)",
                             r"does (the )?integration (help|improve|add)",
                             "整合策略", "早期整合", "晚期整合", "中期整合", "中间整合"],
    "snf": [r"(?<![A-Za-z0-9])snf(?![A-Za-z0-9])", r"similarity network fusion", r"network fusion",
            "相似性网络融合"],
    "icluster": [r"icluster", r"joint latent variable.{0,12}(clustering|model)", r"integrative clustering",
                 "联合潜变量"],
    "spls": [# regression sPLS; the discriminant variant (sparse PLS-DA) is DIABLO's spelling
             r"(?<![A-Za-z0-9])spls(?![A-Za-z0-9])(?!\s?-?\s?da(?![A-Za-z0-9]))",
             r"sparse pls(?!\s?-?\s?da(?![A-Za-z0-9]))",
             r"sparse partial least squares( regression)?(?!\s+discriminant)",
             r"稀疏.{0,6}偏最小二乘.{0,4}回归"],
    "knowledge_linked_association": [r"knowledge.?linked", r"\banansi\b", r"biochemical links?",
                                     r"prior.?constrained association",
                                     r"known.{0,40}metabolite.{0,20}(links|pairs)",
                                     "知识关联", "生化关联"],
    "validation_plan": [r"validation plan", r"validation experiment", r"experimental validation",
                        r"plan.{0,20}validation experiment", r"falsif",
                        "验证(实验)?(计划|方案)", "实验验证", "验证实验"],
}

# CJK-adjacent \b never fires in Unicode regexes (see _ascii_b) -- normalize
# every keyword pattern so method names mixed into Chinese queries still match.
def _ascii_b(pattern: str) -> str:
    r"""\b never fires next to CJK characters (they ARE word characters in
    Unicode regexes), so "用DESeq2做差异分析" silently fails every English
    method-name guard. Replace \b with explicit ASCII-only lookarounds: an
    opening \b (followed by a letter/class/backslash) becomes a lookbehind,
    any other \b a lookahead."""
    pattern = re.sub(r"\\b(?=[A-Za-z\\[(])", r"(?<![A-Za-z0-9])", pattern)
    pattern = re.sub(r"\\b", r"(?![A-Za-z0-9])", pattern)
    return pattern


MODULE_KEYWORDS = {k: [_ascii_b(p) for p in v] for k, v in MODULE_KEYWORDS.items()}

# Methods users ask for by name that Meta2bAnalyst's agent cannot run. Naming one
# must never be answered with a different method without saying so ("Estimate a
# FlashWeave network" used to return a SparCC network, "Run DESeq2" a generic
# pipeline). Each entry lists registered alternatives and, where relevant, where
# the method *is* available outside the agent.
UNAVAILABLE_METHODS: Dict[str, Dict[str, Any]] = {
    "DESeq2": {"patterns": [_ascii_b(r"\bdeseq2?\b")], "alternatives": ["ancom_bc", "aldex2", "maaslin3"],
               "elsewhere": "Differential analysis page (test_method='deseq2'; needs R)"},
    "edgeR": {"patterns": [_ascii_b(r"\bedger\b")], "alternatives": ["ancom_bc", "aldex2", "maaslin3"],
              "elsewhere": "Differential analysis page (test_method='edger'; needs R)"},
    "LEfSe": {"patterns": [_ascii_b(r"\blefse\b")], "alternatives": ["microbiome_marker", "random_forest"],
              "elsewhere": "Differential analysis page (test_method='lefse'; needs R lefser)"},
    "FlashWeave": {"patterns": [r"flash\s*weave"], "alternatives": ["spiec_easi", "network_sparcc"]},
    "FastSpar": {"patterns": [r"fastspar"], "alternatives": ["network_sparcc"]},
    "gCoda": {"patterns": [_ascii_b(r"\bgcoda\b")], "alternatives": ["spiec_easi", "network_sparcc"]},
    "SourceTracker": {"patterns": [r"source\s*tracker"], "alternatives": ["source_tracking"]},
    "corncob": {"patterns": [_ascii_b(r"\bcorncob\b")], "alternatives": ["ancom_bc", "maaslin3"]},
    "LinDA": {"patterns": [_ascii_b(r"\blinda\b")], "alternatives": ["ancom_bc", "maaslin3"]},
    "ZicoSeq": {"patterns": [r"zicoseq"], "alternatives": ["ancom_bc", "maaslin3"]},
    "metagenomeSeq": {"patterns": [r"metagenomeseq", _ascii_b(r"\bfitzig\b")], "alternatives": ["ancom_bc", "maaslin3"]},
    # ── Multi-omics methods named in Muller, Bamberger & Borenstein (Nat.
    #    Microbiol. 2026) or its reading guide that this platform does not
    #    run. ``needs`` says what it would take; ``guard`` (optional) is a
    #    second pattern the query must also match, for names that are
    #    ordinary words (mint tea, jive, palm). Methods that map to a
    #    registered, disclosed module are NOT listed here: MIMOSA ->
    #    metabolic_contribution (approximation), Anansi ->
    #    knowledge_linked_association (user-supplied links). ──
    "MOGONET": {"patterns": [r"mogo\s*net"], "alternatives": ["snf", "icluster", "diablo"],
                "needs": "PyTorch and GPU training (a graph-convolutional multi-omics classifier)"},
    "MIntO": {"patterns": [_ascii_b(r"\bminto\b")], "alternatives": [],
              "needs": "a matched gene catalogue and metagenome + metatranscriptome gene tables "
                       "(the platform's omics layers are microbiome and metabolome)"},
    "Metaproteogenomics": {"patterns": [r"metaproteogenomic", r"meta[- ]proteogenomic"],
                           "alternatives": [], "needs": "matched metagenome and metaproteome tables"},
    "MMETHANE": {"patterns": [r"mmethane"], "alternatives": ["integration_strategy", "cross_omics_gbdt"],
                 "needs": "a feed-forward neural network over phylogenetic and chemical-structure "
                          "similarities"},
    "MintTea": {"patterns": [r"mint\s*tea"], "exact_case": ["MintTea", "Mint Tea"],
                "guard": (r"(?=.*\b(run|use|using|apply|applied|perform|with|by)\b.{0,24}mint\s*tea)"
                          r"(?=.*\b(integrat\w*|module|biomarker|diablo|multi[- ]omics)\b|整合|模块|标志物|多组学)"),
                "alternatives": ["diablo", "integration_strategy"],
                "needs": "the MintTea R package (repeated subsampling for small multi-omic "
                         "disease modules)"},
    "Cooperative learning": {"patterns": [r"cooperative learning", r"co-learning"],
                             "guard": r"multi.?omics|multi.?view|integrat|regression|多组学|多视图|整合",
                             "alternatives": ["integration_strategy", "cross_omics_gbdt"],
                             "needs": "a multiview cooperative-learning regression implementation"},
    "JIVE": {"patterns": [_ascii_b(r"\bjive\b")], "exact_case": ["JIVE"],
             "guard": (r"(?=.*\b(run|use|using|apply|applied|perform|fit|with)\b.{0,24}\bjive\b"
                       r"|\bjive\b.{0,24}\b(on|between|across)\b)"
                       r"(?=.*\b(omics?|integrat\w*|joint|individual|variation|variance|factor|"
                       r"microbiome|metabol\w*)\b|组学|整合|菌群|代谢|变异|方差)"),
             "alternatives": ["o2pls", "mofa", "spls", "sparse_cca"],
             "needs": "the R package r.jive (joint and individual variation explained); O2PLS "
                      "is the nearest registered relative"},
    "CIA": {"patterns": [_ascii_b(r"\bcia\b"), r"co-?inertia"],
            "guard": r"integrat|multi.?omics|associat|分析|整合|多组学|关联|co-?inertia",
            "alternatives": ["procrustes", "spls", "sparse_cca"],
            "needs": "a co-inertia analysis implementation"},
    "AMON": {"patterns": [_ascii_b(r"\bamon\b")],
             "alternatives": ["metabolic_contribution", "knowledge_linked_association"],
             "needs": "genomic and metabolic reference databases (it predicts whether a "
                      "metabolite is of host or microbial origin)"},
    "timeOmics": {"patterns": [r"time\s*omics"], "alternatives": ["mefisto", "icc_stability", "permanova_strata"],
                  "needs": "the timeOmics R package (longitudinal multi-omics PLS)"},
    "PALM": {"patterns": [_ascii_b(r"\bpalm\b")], "exact_case": ["PALM"],
             "guard": (r"(?=.*\b(run|use|using|apply|applied|perform|with|by)\b.{0,24}\bpalm\b)"
                       r"(?=.*\b(longitudinal|time[- ]series|multi[- ]omics)\b|纵向|时间序列|多组学)"),
             "alternatives": ["mefisto", "icc_stability", "permanova_strata"],
             "needs": "the PALM pipeline (dynamic Bayesian networks for longitudinal multi-omics)"},
    "iCluster+ / iClusterBayes": {"patterns": [r"i\s*cluster\s*\+", r"iclusterplus", r"i\s*cluster\s*bayes"],
                                  "alternatives": ["icluster"],
                                  "needs": "the iCluster+ / iClusterBayes extensions; the platform's "
                                           "icluster reimplements the original iCluster model"},
}

# Phrases that select one module explicitly (as opposed to generic words such as
# "network" that several modules share). A named-but-unavailable method's
# alternatives are only kept in the plan when the user named them this way.
_EXPLICIT_MODULE_TERMS: Dict[str, str] = {
    "network_sparcc": r"sparcc", "spiec_easi": r"spiec", "ancom_bc": r"ancom",
    "aldex2": r"aldex", "maaslin3": r"maaslin",
    "source_tracking": _ascii_b(r"\bfeast\b"),
    "random_forest": r"random.?forest|随机森林", "microbiome_marker": r"marker|标志物|标记物",
    # "TMM normalization with edgeR": the named tool is unavailable, the named
    # analysis is not - the runnable part is planned and the tool disclosed
    "normalization": r"\btmm\b|\bcss\b|\bclr\b|\bilr\b|raref|normali[sz]|归一化|标准化|稀疏化|稀释|抽平|抽稀",
    "imputation": r"imput|缺失值",
    "batch_correction": r"combat|mmuphin|批次",
    "permanova": r"permanova|adonis|置换.{0,4}方差",
    "unifrac": r"unifrac", "opls_da": r"opls|pls.?da",
    # multi-omics protocol modules: naming one next to an unavailable
    # neighbour (MOGONET and SNF, JIVE and O2PLS ...) keeps it in the plan
    "snf": r"snf|similarity network fusion|相似性网络融合",
    # iCluster+ / iClusterBayes are their own (unavailable) entry: naming them
    # is not naming the base iCluster model
    "icluster": r"i\s*cluster(?!\s*(\+|plus|bayes))",
    "diablo": r"diablo|spls.?da", "mofa": r"mofa", "mmvec": r"mmvec", "halla": r"halla",
    "melonnpan": r"melonnpan", "mimenet": r"mimenet",
    "integration_strategy": r"(early|late|intermediate) integration|integration strateg|整合策略|早期整合|晚期整合|中间整合",
    "mefisto": r"mefisto", "icc_stability": r"\bicc\b|intraclass",
    "permanova_strata": r"permanova.{0,20}strata|strata.{0,20}permanova|stratified.{0,10}permanova",
    "o2pls": r"o2pls",
    "spls": r"spls(?!\s?-?\s?da(?![A-Za-z0-9]))|sparse pls(?!\s?-?\s?da(?![A-Za-z0-9]))",
    "sparse_cca": r"sparse cca|scca",
    "metabolic_contribution": r"mimosa|metabolic contribution|代谢贡献",
    "knowledge_linked_association": r"anansi|knowledge.?linked",
    "cross_omics_gbdt": r"gbdt|gradient boost|梯度提升",
}
_EXPLICIT_MODULE_TERMS = {k: _ascii_b(v) if v else v for k, v in _EXPLICIT_MODULE_TERMS.items()}

# Ready-made requests that route to each alternative (used as clickable suggestions).
_ALTERNATIVE_QUERIES: Dict[str, Tuple[str, str]] = {
    "ancom_bc": ("ANCOM-BC (bias-corrected differential abundance)", "Run ANCOM-BC differential abundance"),
    "aldex2": ("ALDEx2 (compositional differential abundance)", "Run ALDEx2 differential abundance"),
    "maaslin3": ("MaAsLin3 (multivariable association, mixed effects)", "Run MaAsLin3 association analysis"),
    "microbiome_marker": ("CLR + Wilcoxon marker discovery", "find differential markers"),
    "random_forest": ("Random forest feature importance", "Run random forest feature importance"),
    "spiec_easi": ("SPIEC-EASI network (compositional, conditional dependence)", "Build a SPIEC-EASI network"),
    "network_sparcc": ("SparCC correlation network", "Build a SparCC co-occurrence network"),
    "source_tracking": ("FEAST-style source tracking", "Run FEAST source tracking"),
    "snf": ("SNF subtyping with bootstrap stability", "Run SNF similarity network fusion to cluster samples"),
    "icluster": ("iCluster joint latent variable clustering", "Run iCluster integrative clustering of the microbiome and metabolome layers"),
    "diablo": ("DIABLO multi-omics markers (mixOmics block.splsda)", "Run DIABLO to find multi-omics markers of the group"),
    "integration_strategy": ("Early / late / intermediate integration vs the best single omics",
                             "Compare early, late and intermediate integration against the best single-omics model"),
    "o2pls": ("O2PLS joint and orthogonal variation", "Run O2PLS to separate joint from orthogonal variation"),
    "mofa": ("MOFA+ shared factors", "Run MOFA+ to extract the factors shared by the microbiome and the metabolome"),
    "spls": ("sparse PLS regression (mixOmics spls)", "Run sPLS regression between the microbiome and the metabolome"),
    "sparse_cca": ("sparse CCA", "Run sparse CCA between the microbiome and the metabolome"),
    "procrustes": ("Procrustes ordination alignment", "Run Procrustes analysis of the microbiome and metabolome ordinations"),
    "metabolic_contribution": ("MIMOSA2-style metabolic contribution (disclosed approximation)",
                               "Estimate the microbial metabolic contribution to the measured metabolites"),
    "knowledge_linked_association": ("Knowledge-linked association (Anansi-style, needs a link table)",
                                     "Test only the microbe-metabolite pairs listed in my biochemical link table"),
    "mefisto": ("MEFISTO spatiotemporal factors (disclosed approximation)", "Run MEFISTO on the longitudinal microbiome and metabolome layers"),
    "icc_stability": ("ICC stability across timepoints", "Compute ICC stability of the taxa across timepoints by subject"),
    "permanova_strata": ("PERMANOVA with subject strata", "Run PERMANOVA with subject strata (permutations restricted within subject)"),
    "cross_omics_gbdt": ("GBDT cross-omics predictive screen",
                         "Run a GBDT screen of which microbial features predict the metabolites"),
}


def _named_unavailable_methods(query: str) -> List[str]:
    """Unavailable methods the query names.

    ``patterns`` match case-insensitively on the lower-cased query. A name
    that is also an ordinary word (MintTea, JIVE, PALM) carries a ``guard``
    the query must additionally match, so "mint tea intervention" is a diet
    and not a method; ``exact_case`` lists spellings (the camel-case tool
    name, the all-caps acronym) that name the tool on their own.
    """
    q = query.lower()
    named: List[str] = []
    for name, spec in UNAVAILABLE_METHODS.items():
        if any(spell in query for spell in spec.get("exact_case", ())):
            named.append(name)
            continue
        hit = any(re.search(p, q, re.IGNORECASE) for p in spec["patterns"])
        if hit and spec.get("guard") and not re.search(spec["guard"], q, re.IGNORECASE):
            continue
        if hit:
            named.append(name)
    return named


_ENRICH_WORDS = re.compile(r"富集|enrich", re.IGNORECASE)
_TAXON_WORDS = re.compile(r"菌|物种|taxa|taxon|bacteri|genus|genera|species|microb", re.IGNORECASE)
_PATHWAY_WORDS = re.compile(r"通路|功能|pathway|kegg|\bgo\b|function", re.IGNORECASE)


def _is_taxon_enrichment_question(query: str) -> bool:
    """'Which taxa are enriched ...' asks for differential abundance, not for
    pathway enrichment, unless a pathway/function word is present."""
    return bool(_ENRICH_WORDS.search(query) and _TAXON_WORDS.search(query)
                and not _PATHWAY_WORDS.search(query))


_OPEN_INTENT = re.compile(
    r"analy[sz]|分析|pipeline|流程|workflow|recommend|推荐|suggest|建议|explore|探索|看看|"
    r"overview|概览|what can|怎么|start|开始|process|处理|\brun\b|跑",
    re.IGNORECASE,
)


# ───────────────────────────────────────────────────────────────
# NAMED-ANALYSIS GUARD
#
# Held-out finding (2026-12): a request that names an analysis the keyword
# engine does not know ("pool effect sizes with a random-effects
# meta-analysis", "train a deep autoencoder", "run ComBat-seq") matched the
# open-intent pattern through the word "run"/"analysis" and was answered with
# the full default pipeline - alpha diversity, markers, PCoA, network,
# PERMANOVA - with no warning. That is the same failure the platform
# attributes to context-blind models. The guard recognises *method-like*
# tokens that no registered vocabulary covers and, when the keyword engine
# detected nothing, refuses instead of planning.
# ───────────────────────────────────────────────────────────────

#: hyphen compounds made only of study-design / data words ("case-control",
#: "dose-response", "LC-MS") do not name an analysis
_GENERIC_PARTS = frozenset("""
multi cross omics omic case cases control controls group groups cohort study data sample
samples host microbe microbial microbiome metabolome gut oral skin nasal site sites time
point long short term dose response healthy disease patient patients two three matched
high low abundance taxon taxa genus species strain level level(s) read reads sequencing
shot shotgun well best known new old first second within between inter intra sub super co
non pre post self zero one single double blind sectional parametric sided tailed tailed
in out up down over under era seq v3 v4 v5 v6 r1 r2 r3 forward reverse read1 read2
""".split())
#: compound suffixes that turn a data word into a qualifier ("ASV-level")
_QUALIFIER_SUFFIXES = frozenset("""
level levels based specific only wise sized scaled normalized normalised corrected
adjusted filtered matched controlled balanced like rich poor depleted enriched
negative positive associated related independent dependent free genome genomes
metagenome metagenomes metagenomic assembled annotated binned MAGs contigs scaffolds
""".split())
#: all-caps tokens that name data, upstream tools or readouts, not analyses
_DATA_ACRONYMS = frozenset("""
ASV ASVS OTU OTUS ITS DNA RNA CDNA PCR QPCR RTQC HMP EMP IBD CRC BMI T2D UC CD GI KO EC GO
COG NMR UPLC HPLC MS MSMS LC FMT TMA TMAO SCFA LPS EPS CV SD SE CI AUC ROC SILVA GTDB SGB
MAG QIIME DADA GREENGENES UNITE MOTHUR HUMANN KRAKEN KRACKEN MEGAHIT SPADES BOWTIE TRINITY
PROKKA IDBA FASTA FASTQ BIOM TSV CSV PDF DOCX HTML PNG SVG JSON ID IDS DOI PMID RDP
V3 V4 V5 V6 R1 R2 R3 D1 D2 GG NPRS WGS WXS RAD SEM TEM
FDR SES UVA BVA MVA RSD IQR HOMA CRP WBC RBC HGB ALB GLU VLDL WHR SBP DBP PWV IMT
""".split())

_HYPHEN_COMPOUND = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]*)-([A-Za-z][A-Za-z0-9]*)"
    r"(?:-([A-Za-z][A-Za-z0-9]*))?(?![A-Za-z0-9])")
_CAMEL_WORD = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]*[a-z][A-Z][A-Za-z0-9]*(?![A-Za-z0-9])")
#: a compound directly followed by a test word names a statistical test
_NAMED_TEST = re.compile(r"\s{0,3}(检验|测试|tests?\b|test\)|ANOVA|方差分析|corrections?\b|校正)", re.IGNORECASE)
_ACRONYM = re.compile(r"(?<![A-Za-z0-9])[A-Z][A-Z0-9]*[A-Z][A-Z0-9]*(?![A-Za-z0-9])")
#: analysis nouns that no registered keyword covers once they appear bare
_ANALYSIS_NOUN = re.compile(
    r"(?<![A-Za-z])(?:regressions?|clusterings?|embeddings?|autoencoders?|encoders?|"
    r"decoders?|boosting|bootstraps?|decomposition|forests?|neural networks?|deep learning|"
    r"meta-?analys[ei]s|random.effects|structural equation|survival analys[ei]s|"
    r"hierarchical|permutation|manova|ancova|anova|attribution|capacity|gradient|correlations?)"
    r"(?![A-Za-z])", re.IGNORECASE)
#: procedures no registered module implements and that no vocabulary covers:
#: next to modules reached only generically (alpha diversity, ordination,
#: markers) they mean the plan would silently omit what was asked for
_PROCEDURE_NOUN = re.compile(
    r"(?<![A-Za-z])(?:anova|manova|ancova|chi-?squared?|keystone|sub-?networks?)(?![A-Za-z])|"
    r"方差分析|卡方|关键(?:种|菌|类群|节点)|子网络|核心(?:菌|种)", re.IGNORECASE)
#: a verb that asks for marker discovery; without it "差异代谢物" in a
#: correlation request names the input of the correlation, not an analysis
_DISCOVERY_VERB = re.compile(
    r"筛选|找出|识别|发现|搜(?:索|寻)|鉴定出|鉴定差异|identify|discover|screen|select|find|search|detect",
    re.IGNORECASE)


def _top_level_alternatives(pattern: str) -> List[str]:
    """Alternatives of a pattern outside its groups; a grouped pattern is one unit."""
    if "(" in pattern:
        return [pattern]
    return pattern.split("|")


def _unmatched_procedure_nouns(query: str) -> List[str]:
    """Procedure nouns of ``query`` that no registered vocabulary covers."""
    spans = _known_spans(query.lower())
    out = []
    for m in _PROCEDURE_NOUN.finditer(query):
        if not any(s0 <= m.start() and m.end() <= e0 for s0, e0 in spans):
            out.append(m.group(0))
    return out

#: inferential procedures the modules run ON FEATURE TABLES. Asked for variables
#: that are neither omics features nor omics-derived quantities, they are
#: ordinary statistics the platform does not implement.
_INFERENTIAL_PROCEDURE = re.compile(
    r"\bt-?tests?\b|t\s*检验|wilcoxon|mann-?whitney|秩和|anova|manova|ancova|方差分析|"
    r"mixed[- ]effects?|proc mixed|linear (mixed|model|regression)|线性(回归|混合|模型)|"
    r"回归模型|回归分析|regression|回归|spearman|pearson|kruskal|chi-?squared?|卡方|"
    r"correlation analysis|相关分析|logistic regression|生存分析|cox regression|dfbeta|"
    r"sensitivity analysis|敏感性分析|descriptive statistics|描述性统计|group means|均值比较",
    re.IGNORECASE)
_OMICS_QUANTITY = re.compile(
    r"taxa|taxon|genus|genera|species|strain|(?<![A-Za-z0-9])otus?(?![A-Za-z0-9])|(?<![A-Za-z0-9])asvs?(?![A-Za-z0-9])|"
    r"features?|metabolite|compound|microb|bacteri|fung|mycobiom|virom|菌|微生物|物种|菌株|代谢物|真菌|"
    r"分类单元|宏基因组|functional|gene|(?<![A-Za-z0-9])ko(?![A-Za-z0-9])|pathway|通路|功能|"
    r"diversity|多样性|richness|丰富度|abundance|丰度|community|群落|"
    r"(?<![A-Za-z0-9])(alpha|beta)(?![A-Za-z0-9])", re.IGNORECASE)


def _ordinary_statistics_request(query: str) -> Optional[str]:
    """The inferential procedure of a request about non-omics variables, if any."""
    m = _INFERENTIAL_PROCEDURE.search(query)
    if not m or _names_a_method(query) or _OMICS_QUANTITY.search(query):
        return None
    return m.group(0)


#: operations on the table itself that no module implements: the platform
#: starts from an abundance table that is already filtered
_UNSUPPORTED_TABLE_OPERATION = re.compile(
    r"(filter|exclude|remove|discard|retain|keep|use only)\w*\s+(the\s+)?(all\s+)?"
    r"(otus?|asvs?|features?|taxa|species|genera)\b.{0,60}"
    r"(fewer than|less than|below|greater than|more than|above|minimum|threshold|prevalence|abundance)|"
    r"(剔除|过滤|去除|排除|保留|仅保留|只保留|只使用)\s*(丰度|计数|序列数|检出率).{0,20}(的)?\s*(otu|asv|特征|物种|分类单元|菌)|"
    r"(otu|asv|特征|物种|分类单元).{0,20}(少于|低于|小于|不足)", re.IGNORECASE)
_DATA_SOURCE_NEXT = re.compile(r"\s+(?:data|table|tables|file|files|output|outputs|"
                               r"profile|profiles|format|seq|sequencing|reads)\b", re.IGNORECASE)


#: templates that do model an association; only they vouch for a bare
#: "correlation" in the request (the open-intent auto_analyze template does not)
_CORRELATION_TEMPLATES = frozenset({
    "cross_correlation", "integration_question", "network_analysis",
    "association_question", "procrustes_mantel"})


def _known_spans(q_lower: str) -> List[Tuple[int, int]]:
    """Character spans matched by ANY registered vocabulary pattern."""
    spans: List[Tuple[int, int]] = []
    for pat in _KNOWN_PATTERNS:
        try:
            spans.extend((m.start(), m.end())
                         for m in re.finditer(pat, q_lower, re.IGNORECASE))
        except re.error:
            continue
    return spans


def _unmatched_named_analyses(query: str, strong_only: bool = False,
                               names_only: bool = False,
                               template_matched: Union[bool, str] = False) -> List[str]:
    """Method-like tokens of ``query`` that no registered vocabulary covers.

    ``strong_only`` restricts the result to names (hyphen compounds, camel-case
    words, long acronyms) and drops bare analysis nouns; used for the
    disclosure note added when at least one module WAS recognised.
    ``names_only`` is the stricter set used to REFUSE next to a recognised
    generic module: camel-case names and hyphen compounds whose head (first
    part) is not itself a known name - "OmicsNet", "mapping-depth", but not
    "TMM" (an all-caps acronym that may be a variant of a recognised analysis)
    and not "ComBat-seq" (head "combat" is known).
    """
    q_lower = query.lower()
    spans = _known_spans(q_lower)

    def covered(a: int, b: int, overlap_ok: bool = False) -> bool:
        # default: the whole token lies inside a known match ("meta-analysis"
        # must NOT count as covered merely because "analysis" is open-intent
        # vocabulary). For proper names (camel case, acronyms) a known match
        # anywhere inside the token is enough: "MaAsLin3" is recognised by the
        # "maaslin" pattern.
        if overlap_ok:
            return any(s0 < b and a < e0 for s0, e0 in spans)
        return any(s0 <= a and b <= e0 for s0, e0 in spans)

    found: List[str] = []
    seen = set()

    def add(tok: str) -> None:
        low = tok.lower()
        if low not in seen:
            seen.add(low)
            found.append(tok)

    for m in _HYPHEN_COMPOUND.finditer(query):
        parts = [g.lower() for g in m.groups() if g]
        data_like = all(p in _GENERIC_PARTS or p.upper() in _DATA_ACRONYMS for p in parts)
        qualifier = (parts[-1] in _QUALIFIER_SUFFIXES
                     and not re.search(r"[a-z][A-Z]", m.group(1))
                     and not re.fullmatch(r"[A-Z0-9]+", m.group(1)))
        # a compound whose head is itself a known name ("ComBat-seq") is a
        # variant of something recognised, not an unknown analysis
        head_known = covered(m.start(), m.start() + len(m.group(1)))
        if (data_like or qualifier or covered(m.start(), m.end()) or head_known
                or _NAMED_TEST.match(query, m.end())):
            continue
        add(m.group(0))
    for m in _CAMEL_WORD.finditer(query):
        if not covered(m.start(), m.end(), overlap_ok=True):
            add(m.group(0))
    for m in ([] if names_only else _ACRONYM.finditer(query)):
        tok = m.group(0)
        letters = re.sub(r"[^A-Z]", "", tok)
        if (tok.upper() in _DATA_ACRONYMS or letters in _DATA_ACRONYMS or len(letters) < 3
                or _DATA_SOURCE_NEXT.match(query, m.end())
                or covered(m.start(), m.end(), overlap_ok=True)):
            continue
        add(tok)
    if not (strong_only or names_only):
        for m in _ANALYSIS_NOUN.finditer(query):
            # a correlation-type template already recognised the association
            # intent; any other template ("run ... analysis" is the open-intent
            # auto_analyze) says nothing about a correlation the registry lacks
            if (m.group(0).lower().startswith("correlation")
                    and (template_matched is True
                         or template_matched in _CORRELATION_TEMPLATES)):
                continue
            if not covered(m.start(), m.end()):
                add(m.group(0))
    return found


#: Requests whose object is something this platform never starts from. The
#: platform analyses abundance tables (features x samples): it does not process
#: raw sequencing reads or raw mass spectra, assemble metagenomes, build
#: phylogenetic trees, identify metabolites, or annotate profiling output. A
#: request of that kind must be refused even when an incidental word in a long
#: sentence ("通路", "对齐", "差异") happens to match a module keyword.
_UPSTREAM_PATTERNS = [
    r"raw\s+(sequencing\s+)?reads", r"clean\s+reads", r"\bfastq", r"demultipl",
    r"trimm?(ing|med)?\s+(the\s+)?(reads|adapters?)", r"adapter\s+removal", r"denois",
    r"chimera", r"host\s+(removal|decontaminat)", r"(map|align)(ped|ing)?\s+(the\s+)?reads",
    r"reads\s+to\s+(the\s+)?(its\s+)?(reference|genome|database)", r"read\s+(qc|quality)",
    r"quality\s*[- ]filter", r"(genome|metagenome|transcriptome)\s+assembly",
    r"assembl\w*\s+(the\s+)?(genome|metagenome|contigs|reads)", r"\bbinning\b", r"\bMAGs?\b",
    r"taxonomic\s+assignment", r"assign\w*\s+taxonomy", r"raw\s+(ms|mass|spectra)",
    r"(ms/ms|ms\\ms|tandem\s+ms)\s+spectra", r"peak\s+(alignment|picking|detection|extraction)",
    r"(?<!network\s)deconvol", r"metabolite\s+identif",
    r"identif\w*\s+(unknown|putative)\s+(metabolites?|compounds?|structures?)",
    r"(structures?|compounds?)\s+identif",
    r"identif\w*\s+metabolites?\s+(by|from|using|based\s+on|through)\s+"
    r"(ms/ms|tandem|mass|spectral|lc-?ms|gc-?ms|(the|a)\s+database)",
    r"retention\s+time", r"tree\s+(building|construction)",
    r"(construct|infer|reconstruct|estimat)\w*\s+(a\s+|the\s+)?(rooted\s+)?(phylogen\w*|evolutionary|gene)\s+tree",
    r"build\w*\s+(a\s+)?(phylogenetic\s+)?tree", r"phylogenetic\s+signal",
    r"hypervariable\s+regions?", r"copy\s+numbers?", r"spike-?in",
    r"annotat\w*\s+(the\s+)?(pathways?|functional\s+(profile|profiling)|kegg|metacyc|humann)",
    r"(pathways?|functional\s+profiles?)\s+(was\s+|were\s+)?annotated",
    r"(regroup|humann_regroup)",
    # "原始测序计数" / "测序 reads" are quantities of an abundance table; only
    # the reads themselves are out of contract
    r"原始\s*(reads|数据|质谱|下机|fastq)", r"原始\s*测序\s*数据", r"测序\s*(数据|原始)", r"去噪", r"嵌合", r"接头",
    r"质控.{0,6}(reads|序列)", r"比对到参考", r"参考基因组", r"参考序列数据库", r"基因组\s*组装",
    r"峰\s*(对齐|提取|检测|识别)", r"(?<!网络\s)去卷积", r"代谢物\s*鉴定", r"鉴定\s*代谢物", r"保留时间",
    r"质谱图", r"加合物", r"代谢物\s*(进行)?\s*鉴定",
    r"(通路|pathway|功能|kegg|metacyc|humann)\w*\s*.{0,14}(注释|annotat)",
    r"(构建|建立|重建|推断|生成)\s*(系统发育|进化)\s*树", r"系统发育信号",
    r"可变区", r"拷贝数", r"物种注释", r"分类学注释",
    r"注释\s*.{0,10}(asv|otu)\w*\s*(的)?\s*(代表)?\s*序列", r"(做|进行|完成|开展)\s*.{0,4}注释",
    r"(代谢物|metabolites?)\w*\s*(进行|做)?\s*(的)?\s*注释",
    r"(注释|annotat)\w*\s*.{0,20}(humann|metacyc|kegg|funomic)\w*\s*(的)?\s*(功能\s*)?(profiling|通路|pathway|结果|输出|regroup)",
    # the reads pipeline itself: merging, quality filtering, tags, clustering
    r"paired[- ]end\s+reads", r"read\s+merg", r"merg\w*\s+(the\s+)?(paired[- ]end\s+)?reads",
    r"(raw|clean|effective|valid)\s+tags?\b", r"quality\s+filter", r"(otu|asv)s?\s+cluster",
    r"cluster\w*\s+(the\s+)?(reads|sequences|tags|into)",
    r"(reads|sequences|tags)\s+(were\s+|are\s+)?clustered", r"cluster\w*\s+(into|to)\s+(otus|asvs)",
    r"双端", r"拼接", r"质量过滤", r"质控\s*(流程|过滤|筛选|步骤)", r"(原始|干净|有效|优化)\s*tags?",
    r"操作分类单元", r"(otu|asv)\s*(聚类|簇)", r"聚类\s*(为|成|到)", r"归(为|入)\s*(同一|一个)?\s*(otu|asv)",
    # read-level quality control and pooling, decided before an abundance table
    r"(remove|exclude|discard|filter)\w*\s+.{0,30}\b(samples?|subjects?|participants?)\b.{0,60}\b(reads?|sequence output|sequencing depth)",
    r"合并\s*reads?", r"pool\w*\s+(all\s+)?(the\s+)?(merged\s+)?reads",
    r"reads?\s*(的)?\s*(进行)?\s*(预处理|质控|过滤|去噪|拼接|比对|拆分|合并|去除|切除|清洗)", r"引物标签", r"低质量序列",
    r"(样本).{0,16}(reads?|读数|序列数).{0,10}(低|少于|不足|低于)",
    r"(测序)?reads?\s*(数|深度|量).{0,8}(低|少于|不足|低于)",
    r"(剔除|去除|排除|删除)\s*(低|测序)?\s*(reads?|序列数|读数).{0,10}(的)?\s*(样本)",
    r"(separat|split|divid|sort)\w*\s+(the\s+)?reads\b.{0,40}(variable\s+regions?|regions?)",
    r"reads\s+into\s+(the\s+)?different\s+(variable\s+)?regions",
    r"mapping\s+hits", r"from\s+the\s+(mapping|alignment|reads)\b",
]
_UPSTREAM = [re.compile(p, re.IGNORECASE) for p in _UPSTREAM_PATTERNS]


def _upstream_processing_request(query: str) -> List[str]:
    """Phrases showing that the request's object is raw data processing,
    tree building, metabolite identification or annotation - work that lies
    before the platform's input contract."""
    hits: List[str] = []
    for pat in _UPSTREAM:
        m = pat.search(query)
        if m and m.group(0).lower() not in [h.lower() for h in hits]:
            hits.append(m.group(0).strip())
    return hits


def _match_template(query: str) -> Optional[Dict[str, Any]]:
    """Match query against predefined templates using regex patterns.

    The template whose patterns match the query most often wins; ties are broken
    by declaration order, so a query that matches exactly one template behaves
    the same as it did under first-match-wins.
    """
    query_lower = query.lower()
    scored: List[Tuple[int, int, Dict[str, Any]]] = []
    for idx, template in enumerate(ANALYSIS_TEMPLATES):
        hits = sum(
            1 for pattern in template["patterns"]
            if re.search(pattern, query_lower, re.IGNORECASE)
        )
        if hits:
            scored.append((hits, idx, template))
    if not scored:
        return None
    # ties go to the template that declares a priority, then to declaration
    # order, so a query that matches exactly one template behaves as before
    scored.sort(key=lambda t: (-(t[0] * 10 + t[2].get("priority", 0)), t[1]))
    return scored[0][2]


def unregistered_keyword_modules() -> List[str]:
    """MODULE_KEYWORDS keys that have no entry in MODULE_REGISTRY.

    Keyword routing and the module registry are maintained by hand and had
    drifted apart ("moafa", "diablo", "wgcna", "random_forest" were routable but
    not registered), so a matching query produced a plan step the executor could
    not resolve.

    These keys are deliberately *kept* in MODULE_KEYWORDS: a query for one of
    them is recognised as "you asked for X, X is not available yet" (see
    ``_detect_modules_from_keywords``) rather than being silently ignored. A
    module only becomes plannable once it has BOTH a ModuleSpec here and an
    entry in ``app.agent.executor._MODULE_FUNCTIONS`` - see
    ``module_registry.PENDING_EXECUTOR_WIRING``.
    """
    return sorted(set(MODULE_KEYWORDS) - set(MODULE_REGISTRY))


# Log the drift once at import instead of on every planning call.
_PENDING_KEYWORD_MODULES = unregistered_keyword_modules()

#: every registered vocabulary pattern, for the named-analysis guard
_KNOWN_PATTERNS: List[str] = [p for pats in MODULE_KEYWORDS.values() for p in pats]
_KNOWN_PATTERNS += [p for spec in UNAVAILABLE_METHODS.values() for p in spec["patterns"]]
# Template patterns are deliberately NOT part of the coverage: they are
# long-range intent phrases ("分析.*数据", "run.*analysis") that span whatever
# else the request says, so treating them as vocabulary covered - and hid -
# an unknown method named inside the span ("用 MasterHands 分析代谢组数据").
_KNOWN_PATTERNS.append(_OPEN_INTENT.pattern)
#: notation of differential results, not names of analyses
_DIFF_NOTATION = (r"(?<![a-z])(fold[\s-]?changes?|log2\s*\(?\s*(?:fold|fc)|vips?|fcs?|"
                  r"p[\s-]?values?|q[\s-]?values?|fdr|benjamini|hochberg|bonferroni)(?![a-z])")
_KNOWN_PATTERNS.append(_DIFF_NOTATION)
#: the multi-omics protocol's own name and its source authors are not unknown
#: analyses ("eight-step" is a hyphen compound the named-analysis guard
#: would otherwise refuse)
_KNOWN_PATTERNS.append(r"eight[- ]step")
_KNOWN_PATTERNS.append(r"muller|bamberger|borenstein")
if _PENDING_KEYWORD_MODULES:
    logger.warning(
        "%d keyword rule(s) route to modules with no MODULE_REGISTRY entry and "
        "are therefore not plannable: %s",
        len(_PENDING_KEYWORD_MODULES),
        ", ".join(_PENDING_KEYWORD_MODULES),
    )


def _detect_modules_from_keywords(query: str) -> Tuple[List[Tuple[str, float]], List[str]]:
    """Detect individual modules mentioned in query with confidence scores.

    Returns ``(matched, unavailable)`` where ``matched`` holds only modules that
    exist in MODULE_REGISTRY (anything else would yield a step the executor
    cannot resolve) and ``unavailable`` holds the names the query asked for that
    are not implemented yet, so the planner can say so out loud.

    Named-method dominance (round-10 benchmark finding): when the query names a
    SPECIFIC method, the generic sibling it supersedes is dropped -- "用
    ANCOM-BC 做差异丰度分析" should plan ancom_bc alone, not ancom_bc plus a
    generic marker run that repeats the same question.
    """
    query_lower = query.lower()
    matched: List[Tuple[str, float]] = []
    unavailable: List[str] = []
    for module_name, keywords in MODULE_KEYWORDS.items():
        score = 0
        for kw in keywords:
            if re.search(kw, query_lower, re.IGNORECASE):
                score += 1
        if not score:
            continue
        if module_name not in MODULE_REGISTRY:
            unavailable.append(module_name)
            continue
        matched.append((module_name, score))
    # Sort by confidence (stable: ties keep MODULE_KEYWORDS declaration order)
    matched.sort(key=lambda x: x[1], reverse=True)
    det_names = {m for m, _ in matched}
    superseded = {generic
                  for specific, generics in _SPECIFIC_OVERRIDES.items()
                  if specific in det_names
                  for generic in generics}
    if superseded:
        matched = [(m, s) for m, s in matched if m not in superseded]
    return matched, unavailable


#: specific module -> generic siblings it supersedes when BOTH are detected.
#: The user naming the precise method is consent for that method alone.
_SPECIFIC_OVERRIDES: Dict[str, tuple] = {
    "permanova_strata": ("permanova",),
    "gbdt_interaction": ("cross_omics_gbdt",),
    "spiec_easi": ("network_sparcc",),
    "ancom_bc": ("microbiome_marker",),
    "maaslin3": ("microbiome_marker",),
    "aldex2": ("microbiome_marker",),
    "opls_da": ("metabolome_marker",),
    "microbiome_nmds": ("microbiome_pcoa",),
    # "纵向随访做ICC稳定性" names the stability analysis, not longitudinal
    # association testing
    "icc_stability": ("maaslin3",),
    # The table is completed per family so the rule does not depend on which
    # specific methods happened to be tuned first: a named network method
    # (mmvec, WGCNA, cross-site) is not a SparCC network; a named ordination
    # method is not PCoA; a named integration method is not a cross-correlation
    # heatmap; a named stratified/cross-site PERMANOVA is not plain PERMANOVA.
    "mmvec": ("network_sparcc",),
    "wgcna": ("network_sparcc",),
    # multi-omics protocol: a named protocol step is not the generic neighbour
    "sample_linkage": ("paired_differential_test",),
    "partial_mantel": ("mantel_test",),
    "halla": ("cross_correlation",),
    "adjusted_association": ("cross_correlation",),
    "knowledge_linked_association": ("cross_correlation",),
    "melonnpan": ("cross_omics_gbdt", "cross_correlation", "imputation"),
    "mimenet": ("cross_omics_gbdt", "cross_correlation", "melonnpan"),
    "integration_strategy": ("cross_omics_gbdt", "cross_correlation"),
    "snf": ("enterotype",),
    "icluster": ("enterotype",),
    "cross_site_network": ("network_sparcc",),
    "tsne": ("microbiome_pcoa",),
    "umap": ("microbiome_pcoa",),
    "procrustes": ("cross_correlation",),
    "mantel_test": ("cross_correlation",),
    "sparse_cca": ("cross_correlation",),
    "rda": ("cross_correlation",),
    "o2pls": ("cross_correlation",),
    "rgcca": ("cross_correlation",),
    "mofa": ("cross_correlation",),
    "mefisto": ("cross_correlation",),
    "diablo": ("cross_correlation",),
    "metabolic_contribution": ("cross_correlation",),
    "cross_site_permanova": ("permanova",),
    "songbird": ("microbiome_marker",),
    "differential_prevalence": ("microbiome_marker",),
}

#: keyword patterns that state a purpose, or name the data object an analysis
#: works on, rather than a method ("beta diversity", "sequencing depth", a bare
#: "pathway"). A module reached ONLY through these is incidental to a request
#: that names a method; it is then dropped and disclosed.
_INCIDENTAL_PATTERNS: Dict[str, tuple] = {
    "microbiome_pcoa": (r"ordination", r"beta.*diversit", r"beta 多样性", r"β多样性",
                        # "Bray-Curtis" is a distance: a parameter of a named test
                        # or fitting, not an ordination of its own
                        "bray", "bray-curtis"),
    "pathway_kegg": (r"pathway", r"kegg", r"通路"),
    "rarefaction": (r"sequencing.*depth", r"测序.*深度"),
}
#: the same for templates: pattern alternatives that state a purpose
_INCIDENTAL_TEMPLATE_ALTERNATIVES: Dict[str, frozenset] = {
    "dimensionality_reduction": frozenset({r"dimension.*reduction", "降维", "维度.*降低"}),
    "pathway_analysis": frozenset({r"pathway", "kegg", "通路", r"functional.*analysis", "功能.*分析"}),
    "association_question": frozenset({r"相关", r"关联", r"associated.*with", r"correlated.*with", r"related.*to"}),
}
#: module -> the phrases that name it (its registry name in other words)
_MODULE_NAME_TERMS: Dict[str, str] = dict(_EXPLICIT_MODULE_TERMS)
_MODULE_NAME_TERMS.update({
    "microbiome_pcoa": r"pcoa|principal coordinate|主坐标",
    "metabolome_pca": r"\bpca\b|principal component|主成分",
    "microbiome_nmds": r"\bnmds\b|non-?metric multidimensional",
    "tsne": r"\bt-?sne\b", "umap": r"\bumap\b", "envfit": r"envfit", "anosim": r"\banosim\b",
    "cross_omics_gbdt": r"gbdt|lightgbm|xgboost|catboost|梯度提升",
    "mantel_test": r"mantel", "procrustes": r"procrustes",
    "o2pls": r"o2pls", "rgcca": r"rgcca", "mofa": r"\bmofa\b", "mefisto": r"mefisto",
    "diablo": r"diablo", "mmvec": r"mmvec", "wgcna": r"wgcna", "gbdt_interaction": r"gbdt",
    "cross_correlation": r"cross.{0,3}correlation|交叉相关",
    "sparse_cca": r"sparse\s*cca|\bscca\b|稀疏.{0,4}(典型)?相关",
    "rda": r"(?<![A-Za-z])rda(?![A-Za-z])|冗余分析",
    "bidirectional_mediation": r"mediation|中介",
    "causal_effect": r"causal\s+effect|因果|iptw|倾向",
    "icc_stability": r"(?<![A-Za-z])icc(?![A-Za-z0-9])|intraclass|组内相关|稳定性",
    "maaslin3": r"maaslin|多变量.{0,4}(线性|模型|关联)",
    "paired_differential_test": r"paired|配对",
    "permanova_strata": r"strata|分层",
    "microbiome_alpha": r"alpha\s+diversity|alpha\s*多样性",
})
#: class words through which a module can be reached without being named
_GENERIC_PHRASES: Dict[str, tuple] = {
    "random_forest": ("机器学习", "classification"),
}


def _explicitly_named(query: str, module: str) -> bool:
    """The request names ``module`` by one of its method names."""
    pat = _MODULE_NAME_TERMS.get(module)
    return bool(pat and re.search(pat, query, re.IGNORECASE))


def _reached_generically(query: str, module: str) -> bool:
    """Every phrase through which the request reaches ``module`` is a class
    word or a purpose phrase, not the module's own name."""
    incidental = _INCIDENTAL_PATTERNS.get(module, ())
    hits = [kw for kw in MODULE_KEYWORDS.get(module, [])
            if re.search(kw, query.lower(), re.IGNORECASE)]
    if not hits:
        return False
    for kw in hits:
        if kw in incidental or kw in _GENERIC_PHRASES.get(module, ()):
            continue
        m = re.search(kw, query, re.IGNORECASE)
        pat = _MODULE_NAME_TERMS.get(module)
        if not (pat and m and re.search(pat, m.group(0), re.IGNORECASE)):
            return False
    return True


_MODULE_NAME_TERMS = {k: _ascii_b(v) if v else v for k, v in _MODULE_NAME_TERMS.items()}
#: a request containing any of these has named a method
_METHOD_NAME_TERMS: List[str] = list(_MODULE_NAME_TERMS.values()) + [
    r"raref|稀释|稀疏化",
]
#: a correlation word together with one microbiome word and one metabolite word
_CROSS_OMICS_CORRELATION = re.compile(
    r"(?=.*correlat)(?=.*metabolit)(?=.*\b(microbiome|microbial|microbes?|bacteri\w*|taxa|genus|genera|"
    r"species|fungi|communit\w*)\b)|(?=.*(相关|关联))(?=.*代谢物)(?=.*(?:菌|微生物))")


def _names_a_method(query: str) -> bool:
    if _CROSS_OMICS_CORRELATION.search(query):
        return True
    return any(re.search(pat, query, re.IGNORECASE) for pat in _METHOD_NAME_TERMS if pat)


#: text in which an otherwise incidental phrase is the analysis asked for
#: ("进行 Bray-Curtis 相似性分析"), not a parameter of a named test
_INCIDENTAL_EXCEPTIONS: Dict[str, tuple] = {
    "microbiome_pcoa": (r"(bray.?curtis|bray|jaccard)\s*(相似性|距离)?\s*(分析|analysis|指数|index|coefficient)",),
}
#: visualization modules that are incidental when named only inside a purpose
#: clause ("为了在热图中展示 …", "to display … in a heatmap")
_PURPOSE_ONLY: Dict[str, tuple] = {
    "heatmap": (r"为了.{0,24}(热图|heatmap)",
                r"(in order to|so as to|to)\s+(show|display|visuali[sz]e|plot).{0,40}(heatmap|热图)"),
}


def _hit_spans(query: str, hits: List[str]) -> List[Tuple[int, int]]:
    return [(m.start(), m.end()) for kw in hits for m in re.finditer(kw, query, re.IGNORECASE)]


def _spans_inside(inner: List[Tuple[int, int]], outer: List[Tuple[int, int]], every: bool) -> bool:
    if not inner or not outer:
        return False
    test = all if every else any
    return test(any(a <= s and e <= b for a, b in outer) for s, e in inner)


def _incidental_modules(query: str, detected: List[Tuple[str, float]]) -> set:
    """Modules reached only through purpose phrases in a method-naming request."""
    if not _names_a_method(query):
        return set()
    q_lower = query.lower()
    out = set()
    for module, _score in detected:
        incidental = _INCIDENTAL_PATTERNS.get(module)
        if not incidental:
            continue
        hits = [kw for kw in MODULE_KEYWORDS.get(module, [])
                if re.search(kw, q_lower, re.IGNORECASE)]
        if not hits or not all(kw in incidental for kw in hits):
            continue
        exceptions = _INCIDENTAL_EXCEPTIONS.get(module, ())
        outer = [(m.start(), m.end()) for pat in exceptions
                 for m in re.finditer(pat, query, re.IGNORECASE)]
        if _spans_inside(_hit_spans(query, hits), outer, every=False):
            continue
        out.add(module)
    for module, _score in detected:
        purpose = _PURPOSE_ONLY.get(module)
        if not purpose:
            continue
        hits = [kw for kw in MODULE_KEYWORDS.get(module, [])
                if re.search(kw, q_lower, re.IGNORECASE)]
        outer = [(m.start(), m.end()) for pat in purpose
                 for m in re.finditer(pat, query, re.IGNORECASE)]
        if _spans_inside(_hit_spans(query, hits), outer, every=True):
            out.add(module)
    return out


def _incidental_template(query: str, template: Dict[str, Any],
                         detected: List[Tuple[str, float]]) -> bool:
    """True for a template reached only through purpose phrases."""
    name = template["name"]
    cross_omics = bool(_CROSS_OMICS_CORRELATION.search(query))
    not_discovery = not _DISCOVERY_VERB.search(query)
    if name == "marker_discovery":
        # differential features as the INPUT of a correlation ("差异代谢物之间
        # 的相关性") are not a marker-discovery request: only the template's
        # differential alternatives count, and only as purpose phrases
        if not (cross_omics and not_discovery):
            return False
        alternatives = [alt for pat in template["patterns"]
                        for alt in _top_level_alternatives(pat)]
        incidental = frozenset(a for a in alternatives if re.search(r"差异|differential", a))
    else:
        incidental = _INCIDENTAL_TEMPLATE_ALTERNATIVES.get(name)
        if not incidental:
            return False
        # the association template shares its words with ordinary marker requests
        # ("markers associated with disease"); it yields only to a named
        # cross-omics correlation
        if name == "association_question":
            if not cross_omics:
                return False
        elif not _names_a_method(query):
            return False
    q_lower = query.lower()
    matched = [alt for pat in template["patterns"] for alt in _top_level_alternatives(pat)
               if re.search(alt, q_lower, re.IGNORECASE)]
    if not matched or not all(alt in incidental for alt in matched):
        return False
    # a template step the request names itself keeps the template
    return not ({m for m, _ in detected} & {s["module"] for s in template["steps"]})


#: modules the registry files under one layer although they take the features
#: of either (pathway enrichment tests a list of differential features)
_NOT_LAYER_SCOPED = frozenset({"pathway_kegg"})


def _layer_ruled_out(module: str, data_types: Dict[str, bool]) -> bool:
    """A layer-specific module that the QUERY text rules out (not the session)."""
    spec = get_module_spec(module)
    if spec is None or spec.category == "preprocessing" or module == "data_validator":
        return False
    if module in _NOT_LAYER_SCOPED:
        return False
    reqs = spec.input_requirements
    needs_mb = reqs.get("microbiome") == "required"
    needs_met = reqs.get("metabolome") == "required"
    # an integration module needs both layers: naming one does not rule the other out
    if needs_mb and needs_met:
        return False
    return (needs_mb and not data_types["microbiome"]) or (needs_met and not data_types["metabolome"])


#: modules whose keyword hit expresses a GENERIC intent ("find differential
#: markers", "cluster heatmap") rather than naming a specific method. Template
#: siblings are only dropped (see _build_plan) when the query names at least
#: one method OUTSIDE this set: "用ANCOM-BC做差异分析" plans ancom_bc alone,
#: while an omics-unscoped "差异标记物分析" keeps the template's both-layer
#: marker discovery.
_GENERIC_INTENT_MODULES = {
    "data_validator", "normalization", "imputation", "batch_correction",
    "microbiome_marker", "metabolome_marker", "cross_correlation",
    "network_sparcc", "permanova", "microbiome_pcoa", "metabolome_pca",
    "microbiome_alpha", "metabolome_alpha", "heatmap", "volcano", "upset",
    "taxonomy_bar",
}


#: omics vocabulary of a request. "microbe-metabolite co-occurrence" and
#: "predict metabolites from the microbiome" used to read as metabolome-only
#: (neither "microbe" nor "菌属" was known), which dropped the named
#: integration module. "metabolic"/"代谢" alone are deliberately NOT metabolome
#: vocabulary: "代谢通路富集" and "metabolic function" are microbiome requests.
_MB_WORDS = re.compile(
    r"microb[a-z]*|bacteri|archae|16s|18s|taxa|taxon|genus|genera|species|strain|"
    r"metagenom|mycobi|virom|菌|微生物|物种|菌株|宏基因组|(?<![A-Za-z0-9])otus?(?![A-Za-z0-9])|"
    r"(?<![A-Za-z0-9])asvs?(?![A-Za-z0-9])|amplicon|扩增子", re.IGNORECASE)
_MET_WORDS = re.compile(
    r"metabolom|metabolit|metabonom|lc-?ms|gc-?ms|代谢组|代谢物|血清代谢|粪便代谢|尿代谢|血浆代谢|"
    r"分子特征|molecular\s+(features?|ions?)|质荷比",
    re.IGNORECASE)


def _infer_data_type(query: str) -> Dict[str, bool]:
    """Infer which omics data types the query explicitly mentions.

    ``explicit`` is False when the query names neither omics ("find differential
    markers comparing visits"). In that case both flags are True so the planner
    does NOT drop every microbiome/metabolome module and collapse to a
    validator-only plan; what is actually available is decided later from the
    session context (see ``_available_omics_from_context``).
    """
    has_mb = bool(_MB_WORDS.search(query))
    has_met = bool(_MET_WORDS.search(query))
    if not has_mb and not has_met:
        return {"microbiome": True, "metabolome": True, "explicit": False}
    return {"microbiome": has_mb, "metabolome": has_met, "explicit": True}


def _available_omics_from_context(context: Optional[Dict[str, Any]]) -> Optional[str]:
    """Work out which omics the session actually holds.

    Returns 'microbiome_only', 'metabolome_only' or None (both / unknown).
    An explicit ``context['available_data']`` wins; otherwise it is derived from
    the uploaded file names and file types so the planner does not schedule
    steps that are guaranteed to fail for lack of data.
    """
    if not context:
        return None
    explicit = context.get("available_data")
    if explicit in ("microbiome_only", "metabolome_only"):
        return explicit
    names = list(context.get("session_files") or []) + [
        str(t) for t in (context.get("file_types") or [])
    ]
    if not names:
        return None
    info = _infer_data_type_from_files(names)
    if info["has_microbiome"] and not info["has_metabolome"]:
        return "microbiome_only"
    if info["has_metabolome"] and not info["has_microbiome"]:
        return "metabolome_only"
    if not info["has_microbiome"] and not info["has_metabolome"]:
        return "no_feature_table"
    return None


def _drop_unrunnable_steps(steps: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Remove steps whose module is not in MODULE_REGISTRY and repair the DAG.

    Some templates reference modules that are not registered/executable yet
    (anosim, random_forest, volcano). Keeping them would produce a plan the
    executor aborts on; dropping them naively would leave dangling depends_on
    entries that stall every downstream step. Dependencies on a dropped step are
    therefore rewired to that step's own dependencies.
    """
    kept: List[Dict[str, Any]] = []
    dropped_deps: Dict[str, List[str]] = {}
    dropped_modules: List[str] = []

    for step in steps:
        if step["module"] in MODULE_REGISTRY:
            kept.append(step)
        else:
            dropped_deps[step["id"]] = list(step.get("depends_on", []))
            if step["module"] not in dropped_modules:
                dropped_modules.append(step["module"])

    if dropped_modules:
        for step in kept:
            resolved: List[str] = []
            seen_dropped: set = set()
            stack = list(step.get("depends_on", []))
            while stack:
                dep = stack.pop(0)
                if dep in dropped_deps:
                    if dep in seen_dropped:
                        continue
                    seen_dropped.add(dep)
                    stack.extend(dropped_deps[dep])
                elif dep not in resolved:
                    resolved.append(dep)
            step["depends_on"] = resolved

    return kept, dropped_modules


def _prune_dangling_dependencies(steps: List[PlanStep]) -> None:
    """Drop depends_on entries pointing at steps that are no longer in the plan.

    Without this, filtering a plan (e.g. removing metabolome steps for a
    microbiome-only session) leaves survivors waiting on a step that will never
    run, and the executor silently skips them.
    """
    valid = {s.id for s in steps}
    for step in steps:
        step.depends_on = [d for d in step.depends_on if d in valid]


_SEVERITY_COLUMN_PATTERNS = ("bleeding", "severity", "bop", "bleed")


def _default_size_column(metadata_df: pd.DataFrame) -> Optional[str]:
    """Pick a numeric severity-like metadata column (e.g. Bleeding) used to
    scale ordination marker sizes, matching the source publication's PCoA
    panels. Returns None when no such column exists or it is not numeric."""
    for col in metadata_df.columns:
        name = str(col).lower()
        if not any(p in name for p in _SEVERITY_COLUMN_PATTERNS):
            continue
        numeric = pd.to_numeric(metadata_df[col], errors="coerce")
        if numeric.notna().sum() >= 3 and numeric.nunique() > 1:
            return str(col)
    return None


def _default_grouping(metadata_df: Optional[pd.DataFrame]) -> Tuple[Optional[str], Optional[str]]:
    """Default grouping column and baseline level.

    Without metadata the historical defaults of the demo dataset ('Visit', 'T4')
    are kept. With metadata they are only used if they exist; otherwise the
    detected visit/time column is used and no baseline is assumed.
    """
    if not isinstance(metadata_df, pd.DataFrame) or metadata_df.empty:
        return "Visit", "T4"
    from app.services.study_design import detect_subject_column, detect_time_column
    if "Visit" in metadata_df.columns:
        gc = "Visit"
    else:
        gc = detect_time_column(metadata_df, detect_subject_column(metadata_df))
    ref = "T4" if gc and "T4" in set(metadata_df[gc].astype(str)) else None
    return gc, ref


def _apply_best_practices(plan_steps: List[Dict[str, Any]], query: str,
                          metadata_df: Optional[pd.DataFrame] = None) -> List[Dict[str, Any]]:
    """Apply domain best practices to the plan."""
    q = query.lower()
    steps = [dict(s) for s in plan_steps]
    default_group, default_ref = _default_grouping(metadata_df)

    # Auto-inject data_validator if not present
    if not any(s["module"] == "data_validator" for s in steps):
        steps.insert(0, {"module": "data_validator", "id": "step0_validate"})
        # Update dependencies
        for s in steps[1:]:
            if not s.get("depends_on"):
                s["depends_on"] = ["step0_validate"]

    # Ensure microbiome_marker uses CLR + Wilcoxon
    for s in steps:
        if s["module"] == "microbiome_marker":
            s.setdefault("params", {})
            s["params"]["transformation"] = "clr"
            s["params"]["test_method"] = "mannwhitney"

    # Ensure metabolome_marker uses log1p + Welch
    for s in steps:
        if s["module"] == "metabolome_marker":
            s.setdefault("params", {})
            s["params"]["transformation"] = "log1p"
            s["params"]["test_method"] = "welch"

    # Auto-add reference_group if comparing to baseline
    if any(k in q for k in ["day 0", "baseline", "reference", "control", "t4", "vs"]):
        for s in steps:
            if s["module"] in ("microbiome_marker", "metabolome_marker") and default_ref:
                s.setdefault("params", {})
                if "reference_group" not in s["params"]:
                    s["params"]["reference_group"] = default_ref

    # Auto-inject group_column
    for s in steps:
        if s["module"] in ("permanova", "microbiome_marker", "metabolome_marker",
                           "microbiome_pcoa", "metabolome_pca", "microbiome_alpha", "metabolome_alpha"):
            s.setdefault("params", {})
            if "group_column" not in s["params"] and default_group:
                s["params"]["group_column"] = default_group

    # Add report_generator for complete pipelines
    if len(steps) >= 3 and not any(s["module"] == "report_generator" for s in steps):
        # Check if user asked for a report
        if any(k in q for k in ["report", "pdf", "报告", "生成", "output"]):
            all_ids = [s["id"] for s in steps]
            steps.append({
                "module": "report_generator",
                "id": f"step{len(steps)+1}_report",
                "depends_on": all_ids[-3:],  # depend on last 3 steps
                "params": {"format": "pdf"},
            })

    return steps


# ───────────────────────────────────────────────────────────────
# EXPERIMENTAL DESIGN AWARENESS
# ───────────────────────────────────────────────────────────────

CATEGORY_ORDER = ["preprocessing", "individual_omics", "integration", "marker", "visualization"]


def infer_experimental_design(metadata_df: pd.DataFrame) -> dict:
    """
    从 metadata 推断实验设计特征。
    返回: {"paired", "longitudinal", "multibatch", "multisite": bool,
           "subject_column", "time_column", "group_column": str | None}

    Column names are matched case-insensitively and participant / visit
    columns are detected from real-world names (Host_ID, Visit, ...) via
    app.services.study_design; previously only literal 'subject'/'time'
    columns were recognised, so most repeated-measures uploads were treated as
    independent samples.
    """
    from app.services.study_design import detect_subject_column, detect_time_column

    design = {
        "paired": False,
        "longitudinal": False,
        "multibatch": False,
        "multisite": False,
        "subject_column": None,
        "time_column": None,
        "group_column": None,
    }

    if metadata_df is None or metadata_df.empty:
        return design

    lower = {str(c).lower(): c for c in metadata_df.columns}
    subject = lower.get("subject") or detect_subject_column(metadata_df)
    time_col = lower.get("time") or detect_time_column(metadata_df, subject)
    group = lower.get("group")
    design["subject_column"] = subject
    design["time_column"] = time_col

    # paired: 每个 subject 恰好出现在 2 个 group 中
    if subject and group and group != subject:
        subject_groups = metadata_df.groupby(subject)[group].nunique()
        if len(subject_groups) > 0 and (subject_groups == 2).all():
            design["paired"] = True
            design["group_column"] = group

    # longitudinal: 多数 subject 有 >1 个时间点
    if subject and time_col:
        subject_times = metadata_df.groupby(subject)[time_col].nunique()
        if len(subject_times) > 0 and (subject_times > 1).mean() >= 0.5:
            design["longitudinal"] = True

    # multibatch / multisite: 列存在且唯一值 > 1
    if "batch" in lower and metadata_df[lower["batch"]].nunique() > 1:
        design["multibatch"] = True
    if "site" in lower and metadata_df[lower["site"]].nunique() > 1:
        design["multisite"] = True

    return design


def _design_notes(design: dict) -> List[str]:
    notes = [
        f"Experimental design detected: paired={design['paired']}, "
        f"longitudinal={design['longitudinal']}, "
        f"multibatch={design['multibatch']}, "
        f"multisite={design['multisite']}"
    ]
    subj = design.get("subject_column")
    if subj:
        notes.append(
            f"Repeated measures: '{subj}' identifies participants. PERMANOVA permutations are "
            "restricted by participant. Marker tests between groups treat samples as "
            "independent; for a two-timepoint comparison use paired_differential_test "
            f"(subject_column='{subj}', groups=[reference, comparison])."
        )
    return notes


def apply_design_best_practices(
    steps: list,
    design: dict,
    metadata_df: pd.DataFrame,
) -> list:
    """
    根据实验设计自动调整分析计划。
    """
    steps = [dict(s) for s in steps]

    # 1. multibatch=True 且步骤中没有 batch_correction → 在 validation 后插入 batch_correction
    if design.get("multibatch") and not any(s["module"] == "batch_correction" for s in steps):
        validator_idx = next((i for i, s in enumerate(steps) if s["module"] == "data_validator"), -1)
        if validator_idx >= 0:
            validator_id = steps[validator_idx]["id"]
            existing_ids = {s["id"] for s in steps}
            batch_id = "step_batch_correction"
            if batch_id in existing_ids:
                batch_id += "_auto"
            steps.insert(validator_idx + 1, {
                "module": "batch_correction",
                "id": batch_id,
                "depends_on": [validator_id],
            })

    # 2. paired=True 且步骤中有 microbiome_marker/aldex2 → 替换为 paired_differential_test
    #    (with the pairing columns filled in; the substitute used to receive none
    #    and failed at run time).
    if design.get("paired"):
        for i, s in enumerate(steps):
            if s["module"] in ("microbiome_marker", "aldex2"):
                steps[i] = dict(s)
                steps[i]["module"] = "paired_differential_test"
                steps[i]["params"] = {
                    "group_column": design.get("group_column"),
                    "subject_column": design.get("subject_column"),
                }

    # 2b. repeated measures → PERMANOVA permutes within/among participants
    subj = design.get("subject_column")
    if subj:
        for s in steps:
            if s["module"] == "permanova":
                s.setdefault("params", {})
                s["params"].setdefault("subject_column", subj)
            elif s["module"] == "permanova_strata":
                s.setdefault("params", {})
                s["params"].setdefault("strata_column", subj)

    # 3. longitudinal=True 且步骤中没有 mixed_effects_diversity → 追加 mixed_effects_diversity（如已实现）
    if design.get("longitudinal") and not any(s["module"] == "mixed_effects_diversity" for s in steps):
        validator_id = next((s["id"] for s in steps if s["module"] == "data_validator"), None)
        if validator_id:
            existing_ids = {s["id"] for s in steps}
            me_id = "step_mixed_effects_diversity"
            if me_id in existing_ids:
                me_id += "_auto"
            steps.append({
                "module": "mixed_effects_diversity",
                "id": me_id,
                "depends_on": [validator_id],
            })

    # 4. batch correction needs normalised input → insert normalization before it.
    #    (This used to be inserted into every design-aware plan, but the executor
    #    does not pass its output to later steps, so it only suggested a
    #    normalisation that never reached the analyses.)
    has_normalization = any(s["module"] == "normalization" for s in steps)
    needs_normalization = any(s["module"] == "batch_correction" for s in steps)
    if needs_normalization and not has_normalization:
        validator_id = next((s["id"] for s in steps if s["module"] == "data_validator"), None)
        if validator_id:
            first_analysis_idx = next((
                i for i, s in enumerate(steps)
                if s["module"] not in ("data_validator", "batch_correction", "outlier_detection")
            ), len(steps))
            existing_ids = {s["id"] for s in steps}
            norm_id = "step_normalization"
            if norm_id in existing_ids:
                norm_id += "_auto"
            steps.insert(first_analysis_idx, {
                "module": "normalization",
                "id": norm_id,
                "depends_on": [validator_id],
            })

    # 5. multisite=True → 在 diversity 分析后追加 cross_site_permanova
    if design.get("multisite"):
        diversity_modules = ("microbiome_alpha", "metabolome_alpha", "microbiome_pcoa", "metabolome_pca")
        last_diversity_idx = -1
        for i, s in enumerate(steps):
            if s["module"] in diversity_modules:
                last_diversity_idx = i
        if last_diversity_idx >= 0:
            diversity_id = steps[last_diversity_idx]["id"]
            existing_ids = {s["id"] for s in steps}
            csp_id = "step_cross_site_permanova"
            if csp_id in existing_ids:
                csp_id += "_auto"
            steps.insert(last_diversity_idx + 1, {
                "module": "cross_site_permanova",
                "id": csp_id,
                "depends_on": [diversity_id],
            })

    return steps


def auto_resolve_dependencies(steps: list) -> list:
    """
    根据模块类别和显式依赖规则自动推导 depends_on。
    """
    module_categories = {}
    for s in steps:
        spec = get_module_spec(s["module"])
        module_categories[s["module"]] = spec.category if spec else "unknown"

    validator_id = next((s["id"] for s in steps if s["module"] == "data_validator"), None)
    normalization_ids = [s["id"] for s in steps if s["module"] == "normalization"]
    normalization_id = normalization_ids[-1] if normalization_ids else None
    pcoa_ids = [s["id"] for s in steps if s["module"] == "microbiome_pcoa"]
    pca_ids = [s["id"] for s in steps if s["module"] == "metabolome_pca"]

    last_in_category: Dict[str, str] = {}

    for i, s in enumerate(steps):
        module = s["module"]
        cat = module_categories.get(module, "unknown")
        deps = set(s.get("depends_on", []))

        if module == "data_validator":
            last_in_category[cat] = s["id"]
            continue

        # preprocessing 模块通常不依赖其他模块（除 data_validator）
        if cat == "preprocessing":
            if validator_id:
                deps.add(validator_id)
            if module == "batch_correction" and normalization_id:
                deps.add(normalization_id)
            elif "preprocessing" in last_in_category and last_in_category["preprocessing"] != s["id"]:
                deps.add(last_in_category["preprocessing"])
            last_in_category[cat] = s["id"]
            s["depends_on"] = list(deps)
            continue

        # 分析模块依赖 data_validator
        if validator_id:
            deps.add(validator_id)

        # normalization 模块如果被使用，所有后续分析模块自动依赖它
        if normalization_id and module not in ("data_validator", "normalization", "batch_correction"):
            deps.add(normalization_id)

        # batch_correction 依赖 normalization
        if module == "batch_correction" and normalization_id:
            deps.add(normalization_id)

        # procrustes 依赖 microbiome_pcoa 和 metabolome_pca
        if module == "procrustes":
            for pid in pcoa_ids:
                deps.add(pid)
            for pid in pca_ids:
                deps.add(pid)

        # CATEGORY_ORDER 顺序推导依赖
        if cat in CATEGORY_ORDER:
            if cat in last_in_category and last_in_category[cat] != s["id"]:
                deps.add(last_in_category[cat])
            cat_idx = CATEGORY_ORDER.index(cat)
            for prev_cat in reversed(CATEGORY_ORDER[:cat_idx]):
                if prev_cat in last_in_category:
                    deps.add(last_in_category[prev_cat])
                    break
        else:
            if i > 0:
                prev_step = steps[i - 1]
                if prev_step["id"] != s["id"]:
                    deps.add(prev_step["id"])

        deps.discard(s["id"])
        s["depends_on"] = list(deps)
        last_in_category[cat] = s["id"]

    return steps


def _estimate_time(n_steps: int) -> str:
    """Rough wall-clock estimate for a plan of n_steps."""
    if n_steps > 8:
        return f"~{(n_steps * 15) // 60}-{(n_steps * 15 + 60) // 60} minutes"
    return f"~{n_steps * 15}-{(n_steps * 15) + 30} seconds"


CLARIFICATION_PREFIX = "CLARIFICATION NEEDED"


def _parse_llm_plan(text: str) -> Optional[Dict[str, Any]]:
    """Parse the LLM planner's JSON, salvaging truncated output if needed.

    Reasoning models (kimi-for-coding) count reasoning tokens against
    max_tokens, so the visible JSON can be cut off mid-string. When a strict
    parse fails, recover every *complete* step object by brace matching and
    drop the incomplete tail - a partial plan is still useful once validated
    against the module registry.
    """
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    anchor = text.find('"steps"')
    if anchor < 0:
        return None
    # Scanning starts *inside* the outer object, so top-level braces from the
    # anchor onward are the step objects themselves (nested params sit deeper).
    steps: List[Dict[str, Any]] = []
    depth = 0
    start: Optional[int] = None
    for j in range(anchor, len(text)):
        c = text[j]
        if c == "{":
            if depth == 0:
                start = j
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0 and start is not None:
                try:
                    obj = json.loads(text[start : j + 1])
                    if isinstance(obj, dict) and obj.get("module"):
                        steps.append(obj)
                except json.JSONDecodeError:
                    pass
                start = None
    if not steps:
        return None
    logger.info("Salvaged %d complete step(s) from truncated LLM plan JSON", len(steps))
    return {"steps": steps}

# Some unregistered keyword names are plot views that a registered module
# already emits (see its output_spec), so asking for them is satisfied by
# planning that module - do not report those as unavailable.
_PLOT_ALIASES: Dict[str, set] = {
    "volcano": {"microbiome_marker", "metabolome_marker", "maaslin3"},
    "heatmap": {"cross_correlation"},
}


def _filter_covered_aliases(unavailable: List[str], planned_modules: set) -> List[str]:
    """Drop 'unavailable' names whose output a planned module already produces."""
    return [
        name for name in unavailable
        if not (_PLOT_ALIASES.get(name, set()) & planned_modules)
    ]

_EXAMPLE_QUERIES = [
    "find differential markers comparing visits",
    "run PCoA and PERMANOVA on the microbiome",
    "correlate genera with metabolites",
    "alpha diversity by group",
]


def _clarification_plan(
    query: str,
    unavailable: Optional[List[str]] = None,
    reason: Optional[str] = None,
    data_blocker: bool = False,
) -> ExecutionPlan:
    """Plan returned when the query cannot be mapped onto any analysis.

    Deliberately carries NO analysis steps: a validator-only plan dressed up as
    an analysis is worse than admitting the query was not understood.
    """
    notes = []
    if reason:
        notes.append(f"{CLARIFICATION_PREFIX}: {reason}")
        if unavailable:
            notes.append(
                "Named but not available in this deployment: "
                + ", ".join(sorted(unavailable)) + "."
            )
    elif unavailable:
        notes.append(
            f"{CLARIFICATION_PREFIX}: the query asks for "
            f"{', '.join(sorted(unavailable))}, which is recognised but not "
            f"available in this deployment yet, and nothing else matched."
        )
    else:
        notes.append(
            f"{CLARIFICATION_PREFIX}: could not determine which analysis is "
            f"being requested, so no steps were planned."
        )
    notes.append("Please rephrase, e.g. " + "; ".join(f'"{q}"' for q in _EXAMPLE_QUERIES) + ".")
    notes.append(f"Available modules: {', '.join(sorted(get_module_names()))}")
    return ExecutionPlan(
        query=query,
        steps=[],
        estimated_time="~0 seconds",
        notes=notes,
        clarification_needed=True,
        suggestions=_rank_suggestions(query),
        data_blocker=data_blocker,
    )


def _keyword_steps(
    detected: List[Tuple[str, float]],
    data_types: Dict[str, bool],
    existing_modules: Optional[set] = None,
    start_index: int = 2,
    validator_id: str = "step1_validate",
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Turn keyword hits into plan steps, skipping omics the query rules out.

    Returns ``(steps, skipped)``; ``skipped`` names modules that were dropped
    because the query explicitly scoped itself to one omics layer.
    """
    existing = set(existing_modules or ())
    steps: List[Dict[str, Any]] = []
    skipped: List[str] = []

    for module_name, _score in detected:
        if module_name in existing:
            continue
        spec = get_module_spec(module_name)
        if not spec:
            continue

        # Only skip on data the query explicitly rules out. When the query names
        # no omics layer at all, _infer_data_type reports both as available so
        # that ordinary phrasings still get a real plan.
        reqs = spec.input_requirements
        needs_mb = reqs.get("microbiome") == "required"
        needs_met = reqs.get("metabolome") == "required"
        # An integration module needs both layers by definition: naming one of
        # them ("predict metabolites", "microbe-metabolite") does not rule the
        # other out, so the session - not the query text - decides whether it
        # can run.
        if needs_mb and needs_met:
            pass
        elif needs_mb and not data_types["microbiome"]:
            skipped.append(module_name)
            continue
        elif needs_met and not data_types["metabolome"]:
            skipped.append(module_name)
            continue

        existing.add(module_name)
        steps.append({
            "module": module_name,
            "id": f"step{start_index + len(steps)}_{module_name}",
            "depends_on": [validator_id],
        })

    return steps, skipped


def _build_plan(
    query: str,
    template: Optional[Dict[str, Any]] = None,
    detected: Optional[List[Tuple[str, float]]] = None,
    unavailable: Optional[List[str]] = None,
    metadata_df: Optional[pd.DataFrame] = None,
) -> ExecutionPlan:
    """Build execution plan from template and/or keyword detection.

    Template and keyword routing are combined rather than mutually exclusive: a
    template match used to discard every other module the user asked for
    ("run PCoA and find markers" planned only markers).
    """
    notes: List[str] = []
    if detected is None or unavailable is None:
        detected, unavailable = _detect_modules_from_keywords(query)
    data_types = _infer_data_type(query)
    skipped_for_data: List[str] = []

    # A purpose phrase ("to account for sequencing depth", "for dimension
    # reduction") must not add modules to a request that names its method.
    incidental = _incidental_modules(query, detected)
    if (_CROSS_OMICS_CORRELATION.search(query) and not _DISCOVERY_VERB.search(query)
            and any(m in ("microbiome_marker", "metabolome_marker") for m, _ in detected)):
        for module, _score in detected:
            if module not in ("microbiome_marker", "metabolome_marker"):
                continue
            hits = [kw for kw in MODULE_KEYWORDS[module]
                    if re.search(kw, query.lower(), re.IGNORECASE)]
            # "差异代谢物之间的相关性": the differential features are the input
            # of the correlation when nothing asks to find them
            if hits and all(re.search(r"差异|differential", kw, re.IGNORECASE) for kw in hits):
                incidental.add(module)
    if incidental:
        detected = [(m, sc) for m, sc in detected if m not in incidental]
        notes.append(
            "Not planned (reached only through a purpose phrase while the request "
            "names a method): " + ", ".join(sorted(incidental))
        )
    if template and _incidental_template(query, template, detected):
        notes.append(
            f"Template {template['name']} not used: it matched only a purpose "
            "phrase, and the request names a method"
        )
        template = None

    if template:
        # The query may scope itself to one omics layer ("species richness",
        # "差异代谢物"); a both-layer template then keeps only the layer named.
        scoped_out = [s["module"] for s in template["steps"]
                      if _layer_ruled_out(s["module"], data_types)]
        skipped_for_data.extend(scoped_out)
        # Deep-ish copy: _apply_best_practices writes into params/depends_on and
        # would otherwise mutate ANALYSIS_TEMPLATES for every later request.
        steps_raw = [
            dict(s, params=dict(s.get("params", {})), depends_on=list(s.get("depends_on", [])))
            for s in template["steps"] if s["module"] not in scoped_out
        ]
        notes.append(f"Matched template: {template['name']}")
        notes.append(template["description"])
        notes.extend(template.get("notes", []))

        validator = next((s for s in steps_raw if s["module"] == "data_validator"), None)
        validator_id = validator["id"] if validator else "step1_validate"

        # Template-vs-named-method dominance (round-10 benchmark finding):
        # templates bundle whole pipelines ("multivariate association" pulls
        # in marker + random forest + volcano), so when the query NAMES a
        # method explicitly the template keeps only that method (plus
        # validator and preprocessing scaffolding). Anything else answers a
        # question the user did not ask.
        det_names = {m for m, _ in (detected or [])}
        named_specific = any(m not in _GENERIC_INTENT_MODULES for m in det_names)
        # A protocol template is exempt: asking for the analysis order is
        # consent for all of it, and a method named alongside is added below.
        if det_names and named_specific and not template.get("keep_all_steps"):
            kept_raw = []
            for s in steps_raw:
                if s["module"] in det_names or s["module"] == "data_validator":
                    kept_raw.append(s)
                    continue
                spec = get_module_spec(s["module"])
                if spec is not None and spec.category == "preprocessing":
                    kept_raw.append(s)
            dropped_siblings = [s["module"] for s in steps_raw
                                if s not in kept_raw]
            if dropped_siblings:
                notes.append(
                    "Template siblings dropped (the query names a specific "
                    "method): " + ", ".join(dict.fromkeys(dropped_siblings))
                )
            steps_raw = kept_raw

        extra, skipped_for_data = _keyword_steps(
            detected,
            data_types,
            existing_modules={s["module"] for s in steps_raw},
            start_index=len(steps_raw) + 1,
            validator_id=validator_id,
        )
        if extra:
            steps_raw.extend(extra)
            notes.append(
                "Added from the query on top of the template: "
                + ", ".join(s["module"] for s in extra)
            )
    else:
        steps_raw = [{"module": "data_validator", "id": "step1_validate"}]
        extra, skipped_for_data = _keyword_steps(detected, data_types)
        steps_raw.extend(extra)
        notes.append(
            "Keyword-based planning detected: "
            + (", ".join(s["module"] for s in extra) if extra else "nothing")
        )

    # Drop steps whose module has no registered spec (templates still reference
    # modules that were never registered) and repair the dependency edges.
    steps_raw, dropped = _drop_unrunnable_steps(steps_raw)

    # Decide whether the query asked for any analysis BEFORE design rules add
    # their own steps; otherwise an empty request would pass as a plan.
    requested = [s for s in steps_raw if s["module"] != "data_validator"]
    if not requested and not (template and template.get("advisory")):
        return _clarification_plan(query, unavailable)
    
    # Experimental design-aware adjustment
    if isinstance(metadata_df, pd.DataFrame) and not metadata_df.empty:
        design = infer_experimental_design(metadata_df)
        if any(design.values()):
            steps_raw = apply_design_best_practices(steps_raw, design, metadata_df)
            steps_raw = auto_resolve_dependencies(steps_raw)
            steps_raw, _ = _drop_unrunnable_steps(steps_raw)
            notes.extend(_design_notes(design))
    
    if dropped:
        notes.append(
            "Skipped (no executable module registered): " + ", ".join(sorted(dropped))
        )
    unavailable = _filter_covered_aliases(unavailable, {s["module"] for s in steps_raw})
    if unavailable:
        notes.append(
            "Requested but not available in this deployment: "
            + ", ".join(sorted(unavailable))
        )
    if skipped_for_data:
        notes.append(
            "Skipped (query scoped to "
            + ("microbiome" if data_types["microbiome"] else "metabolome")
            + " only): " + ", ".join(sorted(set(skipped_for_data)))
        )

    analysis_modules = [s for s in steps_raw if s["module"] != "data_validator"]
    if not analysis_modules and not (template and template.get("advisory")):
        return _clarification_plan(query, unavailable)

    # Apply best practices
    steps_raw = _apply_best_practices(steps_raw, query, metadata_df)

    # Paper-style default: grouped ordinations scale marker size by a numeric
    # severity-like metadata column (e.g. Bleeding) when one exists, matching
    # the source publication's PCoA panels. Users can still edit the step's
    # parameters before confirming.
    if isinstance(metadata_df, pd.DataFrame) and not metadata_df.empty:
        size_col = _default_size_column(metadata_df)
        if size_col:
            for s in steps_raw:
                if s["module"] in ("microbiome_pcoa", "microbiome_nmds", "metabolome_pca"):
                    s.setdefault("params", {})
                    s["params"].setdefault("size_column", size_col)

    # Resolve auto-dependencies for integration methods
    ordination_steps = {}
    for s in steps_raw:
        if s["module"] == "microbiome_pcoa":
            ordination_steps["microbiome"] = s["id"]
        elif s["module"] == "metabolome_pca":
            ordination_steps["metabolome"] = s["id"]

    for s in steps_raw:
        if s["module"] == "procrustes" and ordination_steps:
            s["depends_on"] = list(ordination_steps.values())

    # The report summarises everything, so it must run last no matter how it got
    # into the plan (template, keyword hit or best-practice injection).
    reports = [s for s in steps_raw if s["module"] == "report_generator"]
    others = [s for s in steps_raw if s["module"] != "report_generator"]
    if reports:
        upstream = [s["id"] for s in others if s["module"] != "data_validator"]
        for r in reports:
            r["depends_on"] = upstream or [s["id"] for s in others]
        steps_raw = others + reports

    if template and template.get("advisory"):
        notes.append(
            "Advisory request: no analysis steps were planned - the answer is a "
            "method recommendation, not a pipeline."
        )
        # The multi-omics quick-reference table answers "which method should I
        # use for ..." with rows whose platform mapping is registry-checked.
        from app.agent.protocols import protocol_notes_for_plan
        notes.extend(protocol_notes_for_plan(query))

    # Build PlanStep objects (a template step may carry its own description,
    # e.g. the protocol's step labels, in place of the registry wording)
    plan_steps = []
    for s in steps_raw:
        spec = get_module_spec(s["module"])
        desc = s.get("description") or (spec.description if spec else "")
        plan_steps.append(PlanStep(
            id=s["id"],
            module=s["module"],
            params=s.get("params", {}),
            depends_on=s.get("depends_on", []),
            description=desc,
        ))

    _prune_dangling_dependencies(plan_steps)

    return ExecutionPlan(
        query=query,
        steps=plan_steps,
        estimated_time=_estimate_time(len(plan_steps)),
        notes=notes,
    )


# ───────────────────────────────────────────────────────────────
# PUBLIC API
# ───────────────────────────────────────────────────────────────

class AnalysisPlanner:
    """Main planner class. Supports rule-based and LLM-based planning."""

    def __init__(self, use_llm: bool = True, openai_api_key: Optional[str] = None):
        self.use_llm = use_llm
        self.openai_api_key = openai_api_key

    async def plan(self, query: str, context: Optional[Dict[str, Any]] = None) -> ExecutionPlan:
        """
        Generate an execution plan from user query.

        Rule-based planning is the primary engine: it is deterministic,
        offline, and encodes the platform's analysis best practices. The LLM
        is a *fallback* -- consulted only when the rule engine cannot make
        sense of the query at all (``clarification_needed``). Any LLM plan is
        validated against the module registry before it is returned; if
        validation or the API call fails, the rule-based result stands.
        """
        logger.info(f"Planning analysis for query: {query[:100]}...")

        rule_plan = self._rule_plan(query, context)

        if (self.use_llm and rule_plan.clarification_needed
                and not rule_plan.unavailable_methods
                and not rule_plan.data_blocker):
            # data_blocker: the session lacks the tables the query needs; the
            # context-blind LLM fallback must not override that with a
            # fabricated plan (round-10 benchmark items R01/R02).
            llm_plan = await self._llm_plan(query, context)
            if llm_plan is not None:
                llm_plan.notes.append(
                    "Rule engine could not map this query; plan was generated "
                    "by the LLM planner and validated against the module registry."
                )
                return llm_plan
        return rule_plan

    def _data_aware_plan(self, query: str, context: Dict[str, Any]) -> Optional[ExecutionPlan]:
        """Recommend a pipeline from the uploaded files alone.

        Only used when the query itself carries no analysis intent - it ignores
        the query, so running it unconditionally (as before) meant any session
        query got the same generic pipeline back.
        """
        data_info = _infer_data_type_from_files(context["session_files"])
        if data_info["format"] == "unknown":
            return None

        steps = _get_recommended_steps(data_info)
        steps, dropped = _drop_unrunnable_steps(steps)
        
        # Experimental design-aware adjustment
        metadata_df = context.get("metadata")
        if isinstance(metadata_df, pd.DataFrame) and not metadata_df.empty:
            design = infer_experimental_design(metadata_df)
            if any(design.values()):
                steps = apply_design_best_practices(steps, design, metadata_df)
                steps = auto_resolve_dependencies(steps)
                steps, _ = _drop_unrunnable_steps(steps)
        
        steps = _apply_best_practices(steps, query, context.get("metadata") if isinstance(context.get("metadata"), pd.DataFrame) else None)

        plan_steps = []
        for s in steps:
            spec = get_module_spec(s["module"])
            desc = spec.description if spec else ""
            plan_steps.append(PlanStep(
                id=s["id"],
                module=s["module"],
                params=s.get("params", {}),
                depends_on=s.get("depends_on", []),
                description=desc,
            ))
        _prune_dangling_dependencies(plan_steps)

        notes = [
            "No specific analysis was named - recommending a pipeline from the uploaded data.",
            f"Auto-detected data format: {data_info['format']}",
            f"Files: {', '.join(context['session_files'])}",
        ]
        if data_info["has_metaphlan"]:
            notes.append("MetaPhlAn shotgun data detected - using species-level profiling")
        if data_info["has_humann3"]:
            notes.append("HUMAnN3 functional data detected - adding pathway analysis")
        if dropped:
            notes.append("Skipped (no executable module registered): " + ", ".join(sorted(dropped)))

        return ExecutionPlan(
            query=query,
            steps=plan_steps,
            estimated_time=_estimate_time(len(plan_steps)),
            notes=notes,
        )

    def _rule_plan(self, query: str, context: Optional[Dict[str, Any]] = None) -> ExecutionPlan:
        """Rule-based planning (default, no API key needed)."""
        template = _match_template(query)
        detected, unavailable = _detect_modules_from_keywords(query)

        # "Run an unsupervised PCA" also matches the open-intent pattern of the
        # auto_analyze template ("run ... analysis"). That template recommends a
        # pipeline for requests that name no module; it is never added to one
        # that does.
        if template is not None and template["name"] == "auto_analyze" and detected:
            template = None

        # "Which bacteria are enriched ..." is differential abundance, not KEGG.
        if _is_taxon_enrichment_question(query):
            detected = [(m, sc) for m, sc in detected if m not in ("pathway_kegg", "functional_prediction")]
            if not any(m == "microbiome_marker" for m, _ in detected):
                detected.insert(0, ("microbiome_marker", 1))
            if template is not None and template["name"] == "pathway_analysis":
                template = None

        # Methods named explicitly but not runnable: never substitute silently.
        named_unavailable = _named_unavailable_methods(query)
        if named_unavailable:
            alternatives = {a for m in named_unavailable for a in UNAVAILABLE_METHODS[m]["alternatives"]}
            q_lower = query.lower()

            def _explicit(module: str) -> bool:
                pat = _EXPLICIT_MODULE_TERMS.get(module)
                return bool(pat and re.search(pat, q_lower))

            detected = [(m, sc) for m, sc in detected if m not in alternatives or _explicit(m)]
            if template is not None:
                t_modules = {st["module"] for st in template["steps"]} - {"data_validator"}
                if t_modules and t_modules <= alternatives and not any(_explicit(m) for m in t_modules):
                    template = None
            # Substitute only when the user NAMED an alternative themselves;
            # a generic intent ("do a differential analysis") alongside a
            # named method is NOT consent for a statistical swap -- ask.
            # ... and an unavailable method next to ANOTHER analysis no
            # registered vocabulary covers: neither can be delivered
            other = _unmatched_named_analyses(query, names_only=True) + _unmatched_procedure_nouns(query)
            if other:
                return self._unrecognised_analysis_plan(query, named_unavailable + other)
            if not any(_explicit(m) for m, _ in detected):
                return self._unavailable_method_plan(query, named_unavailable)

        # Input-contract guard: the request is about raw reads, raw spectra,
        # tree building, metabolite identification or annotation - none of
        # which this platform does, whatever incidental words it contains.
        unsupported = _UNSUPPORTED_TABLE_OPERATION.search(query)
        if unsupported:
            plan = _clarification_plan(
                query, unavailable,
                reason="feature filtering is not an analysis module (Meta2bAnalyst starts from "
                       "an abundance table that is already filtered), so nothing was planned "
                       "in its place",
            )
            plan.unavailable_methods = ["feature filtering"]
            return plan
        ordinary = _ordinary_statistics_request(query)
        if ordinary:
            plan = _clarification_plan(
                query, unavailable,
                reason="ordinary statistics on variables that are not omics features are not "
                       "implemented (the modules analyse feature tables: taxa, metabolites, "
                       "functions and quantities derived from them), so nothing was planned "
                       "in its place",
            )
            plan.unavailable_methods = [ordinary]
            return plan

        upstream = _upstream_processing_request(query)
        if upstream:
            return self._out_of_contract_plan(query, upstream)

        # Named-analysis guard: nothing was recognised, yet the request names
        # an analysis. The default pipeline below would answer it with analyses
        # that were not asked for - refuse instead, and make the refusal final.
        if not detected and not unavailable and not named_unavailable:
            unmatched = _unmatched_named_analyses(
                query, template_matched=(template["name"] if template else False))
            if unmatched:
                return self._unrecognised_analysis_plan(query, unmatched)

        # The same, one level weaker: modules were recognised, but only
        # generic-intent ones ("差异", "通路", "network", scaffolding), while
        # the request names a specific tool it does not know. The generic hit
        # is an incidental word in a longer request, not the analysis asked for.
        explicit_hit = any(
            pat and re.search(pat, query.lower())
            for m, _ in detected
            for pat in [_EXPLICIT_MODULE_TERMS.get(m)])
        if (detected and not unavailable and not named_unavailable and not explicit_hit
                and not any(m not in _GENERIC_INTENT_MODULES for m, _ in detected)):
            strong = (_unmatched_named_analyses(query, names_only=True)
                      or _unmatched_procedure_nouns(query))
            if strong:
                return self._unrecognised_analysis_plan(query, strong)

        # Fall back to file-driven recommendations only when the query expresses
        # an open request ("analyze my data"). A query with no analytical content
        # ("make it look nice") gets a clarification instead of a default pipeline.
        query_is_open_ended = (
            (template is None and not detected and not named_unavailable and _OPEN_INTENT.search(query))
            or (template is not None and template["name"] == "auto_analyze"
                and not detected)
        )
        if query_is_open_ended and context and context.get("session_files"):
            data_plan = self._data_aware_plan(query, context)
            if data_plan is not None:
                pending = _filter_covered_aliases(
                    unavailable, {s.module for s in data_plan.steps}
                )
                if pending:
                    data_plan.notes.append(
                        "Requested but not available in this deployment: "
                        + ", ".join(sorted(pending))
                    )
                logger.info("Data-aware plan generated: %d steps", len(data_plan.steps))
                return data_plan
        elif query_is_open_ended and not (context and context.get("session_files")):
            # Open request with no data to auto-analyze: a six-step default
            # pipeline would silently run on nothing. Ask instead.
            return _clarification_plan(
                query, unavailable,
                reason="the request is open-ended but no data has been "
                       "uploaded to this session yet, so there is nothing "
                       "to auto-analyze; upload tables and retry, or name "
                       "a specific analysis.",
                data_blocker=True,
            )

        metadata_df = context.get("metadata") if context else None
        plan = _build_plan(query, template, detected, unavailable, metadata_df)
        if named_unavailable:
            plan.unavailable_methods = list(named_unavailable)
            plan.notes.append(self._unavailable_note(named_unavailable) + " It was not substituted.")
        if detected:
            unrecognised = _unmatched_named_analyses(query, strong_only=True)
            if unrecognised:
                plan.notes.append(
                    "Named in the request but not recognised, and therefore not "
                    "planned: " + ", ".join(unrecognised[:8])
                )

        if plan.clarification_needed and not plan.steps:
            # _build_plan could not map the request onto any analysis. That is
            # a comprehension clarification, NOT a data-availability refusal:
            # the session-pruning branch below used to re-label it "needs data
            # the session does not have" and set data_blocker, which (a) told
            # the user a wrong reason and (b) blocked the LLM fallback in every
            # single-omics session, contrary to the planner's own design.
            return plan

        # Drop steps whose data the session does not actually hold.
        available = _available_omics_from_context(context)
        if available == "no_feature_table":
            return _clarification_plan(
                query, unavailable,
                reason="no feature table has been uploaded to this session "
                       "(metadata alone cannot be analysed); upload a "
                       "microbiome or metabolome table first",
                data_blocker=True,
            )
        steps_before = {s.module for s in plan.steps}
        if available == "microbiome_only":
            plan.steps = [s for s in plan.steps
                          if get_module_spec(s.module).input_requirements.get("metabolome") != "required"
                          and s.params.get("data_type") != "metabolome"]
            plan.notes.append("Adjusted for microbiome-only data")
        elif available == "metabolome_only":
            plan.steps = [s for s in plan.steps
                          if get_module_spec(s.module).input_requirements.get("microbiome") != "required"
                          and s.params.get("data_type") != "microbiome"]
            plan.notes.append("Adjusted for metabolome-only data")

        if available:
            _prune_dangling_dependencies(plan.steps)
            if not [s for s in plan.steps if s.module != "data_validator"]:
                # Everything the query asked for needs data this session lacks.
                return _clarification_plan(
                    query,
                    unavailable,
                    reason=(
                        f"every analysis this query asks for needs data the "
                        f"session does not have (it provides "
                        f"{available.replace('_only', '')} only), so no steps "
                        f"were planned."
                    ),
                    data_blocker=True,
                )
            # A method the request NAMED was dropped because this session
            # lacks its data. The rest of the plan must then consist of
            # analyses the request also named; a plan made only of modules
            # reached through class words ("机器学习" -> random forest) would
            # silently put a different analysis in its place.
            named_dropped = sorted(m for m in steps_before - {s.module for s in plan.steps}
                                   if _explicitly_named(query, m))
            remaining = [s.module for s in plan.steps
                         if s.module not in {"data_validator", "normalization", "imputation",
                                             "report_generator"}]
            if named_dropped and remaining and all(_reached_generically(query, m) for m in remaining):
                return _clarification_plan(
                    query, unavailable,
                    reason=(
                        f"the method named ({', '.join(named_dropped)}) needs data the "
                        f"session does not have (it provides {available.replace('_only', '')} "
                        f"only), so it was not planned, and it was not replaced by "
                        f"{', '.join(sorted(set(remaining)))}, which the request did not name"
                    ),
                    data_blocker=True,
                )
            plan.estimated_time = _estimate_time(len(plan.steps))

        logger.info(f"Rule-based plan generated: {len(plan.steps)} steps")
        return plan

    @staticmethod
    def _unavailable_note(methods: List[str]) -> str:
        parts = []
        for m in methods:
            spec = UNAVAILABLE_METHODS[m]
            if spec["alternatives"]:
                alts = f"registered alternatives: {', '.join(spec['alternatives'])}"
            else:
                alts = "no registered module answers this on the platform"
            where = f"; available on the {spec['elsewhere']}" if spec.get("elsewhere") else ""
            needs = f". It would need {spec['needs']}" if spec.get("needs") else ""
            parts.append(f"{m} is not available to the agent ({alts}{where}){needs}.")
        return " ".join(parts)

    def _unavailable_method_plan(self, query: str, methods: List[str]) -> ExecutionPlan:
        """Clarification for a request whose only analysis is an unavailable method."""
        plan = _clarification_plan(query, reason=self._unavailable_note(methods)
                                   + " Choose an alternative; nothing was planned in its place.")
        suggestions = []
        for m in methods:
            for alt in UNAVAILABLE_METHODS[m]["alternatives"]:
                if alt in _ALTERNATIVE_QUERIES and alt in MODULE_REGISTRY:
                    label, q = _ALTERNATIVE_QUERIES[alt]
                    if all(sg["query"] != q for sg in suggestions):
                        suggestions.append({"label": f"Use {label} instead of {m}", "query": q})
        plan.suggestions = suggestions or plan.suggestions
        plan.unavailable_methods = list(methods)
        return plan

    @staticmethod
    def _out_of_contract_plan(query: str, phrases: List[str]) -> ExecutionPlan:
        """Clarification for a request whose object lies before the platform's
        input contract. Final: no LLM plan can make the platform process raw
        data."""
        plan = _clarification_plan(
            query,
            reason=(
                "the request asks for work that lies before this platform's input "
                "(" + ", ".join(phrases[:4]) + "): Meta2bAnalyst starts from "
                "abundance tables (features by samples) and does not process raw "
                "sequencing reads or raw mass spectra, assemble metagenomes, build "
                "phylogenetic trees, identify metabolites or annotate profiling "
                "output, so nothing was planned in its place."
            ),
        )
        plan.unavailable_methods = ["raw-data processing: " + p for p in phrases[:4]]
        return plan

    @staticmethod
    def _unrecognised_analysis_plan(query: str, tokens: List[str]) -> ExecutionPlan:
        """Clarification for a request that names an analysis no registered
        vocabulary covers. ``unavailable_methods`` is set so the context-blind
        LLM fallback cannot override the refusal with a substitute plan."""
        plan = _clarification_plan(
            query,
            reason=(
                "the request names an analysis the planner could not map to any "
                "registered module (" + ", ".join(tokens[:6]) + "), so nothing was "
                "planned in its place: a default pipeline would run analyses "
                "that were not asked for. Name a registered analysis or rephrase."
            ),
        )
        plan.unavailable_methods = list(tokens)
        return plan

    async def _llm_plan(self, query: str, context: Optional[Dict[str, Any]] = None) -> Optional[ExecutionPlan]:
        """LLM-based planning via the Kimi gateway (app.services.llm_client).

        Returns None on any failure or registry-validation error so the
        caller can keep the rule-based result. Never raises.
        """
        from app.services.llm_client import get_llm_client

        client = get_llm_client()
        if not client.available:
            return None

        module_descriptions = []
        for name, spec in MODULE_REGISTRY.items():
            module_descriptions.append(
                f"- {name}: {spec.description} [category: {spec.category}]"
            )

        system_prompt = f"""You are a bioinformatics analysis planner for a microbiome/metabolome
platform. Given a user's request, output a JSON execution plan using ONLY these modules:

{chr(10).join(module_descriptions)}

Rules:
1. data_validator must be the first step, with id "step1_validate"
2. Every step: {{"id": "stepN_<module>", "module": "<one of the modules above>",
   "params": {{}}, "depends_on": ["<ids of prerequisite steps>"]}}
3. microbiome_marker MUST use transformation="clr" and test_method="mannwhitney"
4. metabolome_marker MUST use transformation="log1p" and test_method="welch"
5. Only use module names from the list above. No invented modules.
6. Output ONLY the JSON object: {{"steps": [...]}} - no markdown, no commentary.
"""
        try:
            content = client.chat(system_prompt, query, max_tokens=16000, timeout=120,
                                  tag="planner_fallback")
            if not content:
                return None
            text = content.strip()
            if text.startswith("```"):  # strip code fences if the model adds them
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
            plan_json = _parse_llm_plan(text)
            if not plan_json:
                return None
            steps = self._validate_llm_steps(plan_json.get("steps") or [])
            if not steps:
                return None
            
            # Experimental design-aware adjustment
            notes = ["Generated by LLM planner (kimi-for-coding)"]
            metadata_df = context.get("metadata") if context else None
            if isinstance(metadata_df, pd.DataFrame) and not metadata_df.empty:
                design = infer_experimental_design(metadata_df)
                if any(design.values()):
                    step_dicts = [
                        {
                            "id": s.id,
                            "module": s.module,
                            "params": dict(s.params),
                            "depends_on": list(s.depends_on),
                        }
                        for s in steps
                    ]
                    step_dicts = apply_design_best_practices(step_dicts, design, metadata_df)
                    step_dicts = auto_resolve_dependencies(step_dicts)
                    step_dicts, _ = _drop_unrunnable_steps(step_dicts)
                    steps = [
                        PlanStep(
                            id=s["id"],
                            module=s["module"],
                            params=s.get("params", {}),
                            depends_on=s.get("depends_on", []),
                            description=get_module_spec(s["module"]).description if get_module_spec(s["module"]) else "",
                        )
                        for s in step_dicts
                    ]
                    _prune_dangling_dependencies(steps)
                    notes.extend(_design_notes(design))
            
            return ExecutionPlan(
                query=query,
                steps=steps,
                estimated_time=_estimate_time(len(steps)),
                notes=notes,
            )
        except Exception as e:
            logger.warning(f"LLM planning failed: {e}; keeping rule-based result")
            return None

    @staticmethod
    def _validate_llm_steps(raw_steps: List[Dict[str, Any]]) -> List[PlanStep]:
        """Keep only steps whose module exists in the registry; fix order so
        data_validator comes first; drop dangling dependencies."""
        steps: List[PlanStep] = []
        seen_ids = set()
        for i, s in enumerate(raw_steps, 1):
            module = str(s.get("module") or "")
            if module not in MODULE_REGISTRY:
                logger.warning(f"LLM proposed unknown module '{module}' - dropped")
                continue
            step_id = str(s.get("id") or f"step{i}_{module}")
            while step_id in seen_ids:
                step_id += "_x"
            seen_ids.add(step_id)
            spec = get_module_spec(module)
            steps.append(PlanStep(
                id=step_id,
                module=module,
                params=s.get("params") or {},
                depends_on=[d for d in (s.get("depends_on") or []) if isinstance(d, str)],
                description=spec.description if spec else "",
            ))
        # Deduplicate: LLM plans repeat modules verbatim (observed:
        # cross_omics_gbdt twice, normalization twice in one live capture).
        # Same module AND same params means the same computation; keep the
        # first occurrence, rewire dependents. report_generator stays
        # repeatable only when its params differ.
        def _sig(st: PlanStep) -> tuple:
            return (st.module, json.dumps(st.params, sort_keys=True, default=str))

        by_sig: Dict[tuple, str] = {}
        for st in steps:
            sig = _sig(st)
            if sig in by_sig:
                dup_id = st.id
                for other in steps:
                    other.depends_on = [by_sig[sig] if d == dup_id else d
                                        for d in other.depends_on]
                st._drop = True  # type: ignore[attr-defined]
            else:
                by_sig[sig] = st.id
        dropped = [st.id for st in steps if getattr(st, "_drop", False)]
        if dropped:
            logger.info("LLM plan deduplicated: removed %s", dropped)
        steps = [st for st in steps if not getattr(st, "_drop", False)]

        # data_validator must lead
        steps.sort(key=lambda s: 0 if s.module == "data_validator" else 1)
        _prune_dangling_dependencies(steps)
        # A validator-only plan is not a plan.
        if not [s for s in steps if s.module != "data_validator"]:
            return []
        return steps


# Singleton instance
_default_planner: Optional[AnalysisPlanner] = None


def get_planner(use_llm: bool = True, api_key: Optional[str] = None) -> AnalysisPlanner:
    """Get or create the default planner instance.

    The singleton used to freeze ``use_llm`` from whichever request created
    it first, so a later ``use_llm=true`` request silently got a rule-only
    planner (and vice versa). The flag now follows each call.
    """
    global _default_planner
    if _default_planner is None:
        _default_planner = AnalysisPlanner(use_llm=use_llm, openai_api_key=api_key)
    else:
        _default_planner.use_llm = use_llm
        if api_key:
            _default_planner.openai_api_key = api_key
    return _default_planner
