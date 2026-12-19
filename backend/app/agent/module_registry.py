"""
Agent Module Registry
=====================
Registers all available analysis modules with their metadata,
parameters, constraints, and I/O specifications.
This registry enables the Agent Planner to discover and compose
analysis workflows dynamically.
"""
from typing import Dict, Any, List, Callable, Optional
from dataclasses import dataclass, field


@dataclass
class ModuleSpec:
    """Specification for a single analysis module."""
    name: str
    description: str
    category: str  # 'preprocessing', 'individual_omics', 'integration', 'marker', 'visualization'
    input_requirements: Dict[str, Any]
    parameters: Dict[str, Any]
    output_spec: Dict[str, str]
    constraints: List[str] = field(default_factory=list)
    depends_on: List[str] = field(default_factory=list)  # module names that should typically precede this


# ───────────────────────────────────────────────────────────────
# REGISTRATION CONTRACT
# ───────────────────────────────────────────────────────────────
#
# A module is only usable by the Agent when it has BOTH:
#   1. a ModuleSpec in MODULE_REGISTRY (below), and
#   2. an entry in app.agent.executor._MODULE_FUNCTIONS.
#
# Registering a spec without the executor mapping produces plans whose steps
# die with "Unknown module" at run time, which is worse than not offering the
# module at all (tests/test_agent_executor.py::test_all_modules_have_functions
# guards this). app.agent.planner.MODULE_KEYWORDS can therefore route to more
# names than are registered; the planner tells the user those are unavailable
# rather than emitting an unrunnable step
# (see planner.unregistered_keyword_modules()).
#
# PENDING_EXECUTOR_WIRING lists the keyword-routable modules that already have
# a real service behind them and are waiting only on the executor mapping.
# Add the executor entry FIRST, then move the module into MODULE_REGISTRY.
#
# 2026-08-15: all previously pending modules (aldex2, anosim, diablo,
# enterotype, heatmap, mofa, random_forest, rarefaction, songbird,
# source_tracking, strain_analyzer, taxonomy_bar, unifrac, upset, volcano,
# wgcna) are now wired in executor._MODULE_FUNCTIONS and registered below.
# 'upset' required a new service (app.services.upset_plot); 'volcano' is a
# plot view over microbiome marker discovery. Keep this list empty.
PENDING_EXECUTOR_WIRING: Dict[str, str] = {}


# ───────────────────────────────────────────────────────────────
# MODULE REGISTRY
# ───────────────────────────────────────────────────────────────

MODULE_REGISTRY: Dict[str, ModuleSpec] = {
    # ── Data Validation ─────────────────────────────────────────
    "data_validator": ModuleSpec(
        name="data_validator",
        description="Validate data format, check dimensions, detect missing values, verify sample-metabolite alignment",
        category="preprocessing",
        input_requirements={"microbiome": "optional", "metabolome": "optional", "metadata": "optional"},
        parameters={},
        output_spec={"report": "dict", "valid": "bool"},
        constraints=["Must run before any analysis module"],
    ),

    "normalization": ModuleSpec(
        name="normalization",
        description="Unified normalization entry: TSS/CSS/CLR/ILR/TMM/Rarefaction for microbiome; z-score/Pareto/Quantile/Sum/log1p for metabolome",
        category="preprocessing",
        input_requirements={"data": "required"},
        parameters={
            "data_type": {"type": "enum", "options": ["microbiome", "metabolome"]},
            "method": {"type": "enum", "options": ["tss", "css", "clr", "ilr", "tmm", "rarefaction", "none", "zscore", "pareto", "quantile", "sum", "log1p"]},
            "reference_samples": {"type": "array", "default": None},
        },
        output_spec={"normalized_matrix": "dataframe", "scaling_factors": "dict", "plot_data": "plotly"},
        constraints=["Must run before any analysis that requires standardized data"],
    ),

    "outlier_detection": ModuleSpec(
        name="outlier_detection",
        description="Aitchison distance / Mahalanobis PCA / Isolation Forest / Cook's distance outlier detection",
        category="preprocessing",
        input_requirements={"data": "required", "metadata": "optional"},
        parameters={
            "method": {"type": "enum", "options": ["aitchison", "mahalanobis_pca", "isolation_forest", "cooks_distance"], "default": "aitchison"},
            "group_column": {"type": "string", "default": None},
            "threshold": {"type": "float", "default": 0.05},
        },
        output_spec={"outlier_flags": "dataframe", "plot_data": "plotly", "report": "dict"},
    ),

    # ── Individual Omics: Microbiome ────────────────────────────
    "microbiome_pcoa": ModuleSpec(
        name="microbiome_pcoa",
        description="Principal Coordinate Analysis of microbiome composition using Bray-Curtis or UniFrac distances",
        category="individual_omics",
        input_requirements={"microbiome": "required", "metadata": "optional"},
        parameters={
            "distance_metric": {"type": "enum", "options": ["braycurtis", "unweighted_unifrac", "weighted_unifrac"], "default": "braycurtis"},
            "ordination_method": {"type": "enum", "options": ["pcoa", "nmds"], "default": "pcoa"},
            "group_column": {"type": "string", "default": "Visit"},
        },
        output_spec={"plot_data": "plotly", "coordinates": "dataframe", "eigenvalues": "array"},
        constraints=["Requires microbiome count/abundance matrix (samples × taxa)"],
    ),

    "microbiome_alpha": ModuleSpec(
        name="microbiome_alpha",
        description="Alpha diversity analysis for microbiome (richness, Shannon, Simpson, Pielou, inverse Simpson)",
        category="individual_omics",
        input_requirements={"microbiome": "required", "metadata": "optional"},
        parameters={
            "metrics": {"type": "array", "options": ["richness", "shannon", "simpson", "pielou", "inverse_simpson"], "default": ["shannon", "simpson"]},
            "group_column": {"type": "string", "default": "Visit"},
        },
        output_spec={"plot_data": "plotly", "diversity_table": "dataframe"},
    ),

    "microbiome_nmds": ModuleSpec(
        name="microbiome_nmds",
        description="Non-metric Multidimensional Scaling for microbiome community structure",
        category="individual_omics",
        input_requirements={"microbiome": "required", "metadata": "optional"},
        parameters={
            "distance_metric": {"type": "enum", "options": ["braycurtis", "jaccard"], "default": "braycurtis"},
            "n_components": {"type": "int", "default": 2, "range": [2, 3]},
            "group_column": {"type": "string", "default": "Visit"},
        },
        output_spec={"plot_data": "plotly", "stress": "float"},
    ),

    # ── Individual Omics: Metabolome ────────────────────────────
    "metabolome_pca": ModuleSpec(
        name="metabolome_pca",
        description="Principal Component Analysis of metabolite intensities with z-score, log, or CLR transformation",
        category="individual_omics",
        input_requirements={"metabolome": "required", "metadata": "optional"},
        parameters={
            "transformation": {"type": "enum", "options": ["zscore", "log", "log1p", "clr", "none"], "default": "zscore"},
            "n_components": {"type": "int", "default": 10, "range": [2, 50]},
            "group_column": {"type": "string", "default": "Visit"},
        },
        output_spec={"plot_data": "plotly", "explained_variance": "array", "loadings": "dataframe"},
        constraints=["zscore recommended for most metabolomics data"],
    ),

    "metabolome_alpha": ModuleSpec(
        name="metabolome_alpha",
        description="Alpha diversity analysis for metabolome (metabolite richness, Shannon, Simpson, Pielou)",
        category="individual_omics",
        input_requirements={"metabolome": "required", "metadata": "optional"},
        parameters={
            "metrics": {"type": "array", "options": ["richness", "shannon", "simpson", "pielou", "inverse_simpson"], "default": ["richness", "shannon"]},
            "group_column": {"type": "string", "default": "Visit"},
        },
        output_spec={"plot_data": "plotly", "diversity_table": "dataframe"},
    ),

    # ── Statistical Testing ─────────────────────────────────────
    "permanova": ModuleSpec(
        name="permanova",
        description="Permutational Multivariate Analysis of Variance to test metadata effects on community/metabolic composition",
        category="individual_omics",
        input_requirements={"data": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "default": "Visit"},
            "distance_metric": {"type": "enum", "options": ["braycurtis", "euclidean"], "default": "braycurtis"},
            "permutations": {"type": "int", "default": 999},
            "data_type": {"type": "enum", "options": ["microbiome", "metabolome"], "default": "microbiome"},
            "subject_column": {"type": "string", "default": None},
        },
        output_spec={"statistics": "dict", "significant_variables": "list"},
        constraints=[
            "Requires both data matrix and metadata with grouping variable",
            "Repeated measures: set subject_column so permutations respect participants",
        ],
    ),

    # ── Marker Discovery ────────────────────────────────────────
    "microbiome_marker": ModuleSpec(
        name="microbiome_marker",
        description="Differential abundance analysis for microbiome using CLR transformation + Wilcoxon rank-sum test (compositionally appropriate)",
        category="marker",
        input_requirements={"microbiome": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "default": "Visit"},
            "reference_group": {"type": "string", "default": "T4"},
            "transformation": {"type": "enum", "options": ["clr"], "default": "clr"},
            "test_method": {"type": "enum", "options": ["mannwhitney"], "default": "mannwhitney"},
            "pvalue_threshold": {"type": "float", "default": 0.05, "range": [0.001, 0.1]},
            "fc_threshold": {"type": "float", "default": 1.5, "range": [1.2, 4.0]},
        },
        output_spec={"volcano_plot": "plotly", "significant_features": "dataframe", "statistics": "dict"},
        constraints=[
            "MUST use CLR transformation for compositional microbiome data",
            "MUST use Wilcoxon rank-sum (Mann-Whitney U) test - t-test is inappropriate for compositional data",
            "Reference group must exist in the grouping variable",
        ],
    ),

    "metabolome_marker": ModuleSpec(
        name="metabolome_marker",
        description="Differential metabolite analysis using log1p transformation + Welch t-test",
        category="marker",
        input_requirements={"metabolome": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "default": "Visit"},
            "reference_group": {"type": "string", "default": "T4"},
            "transformation": {"type": "enum", "options": ["log1p", "log", "zscore"], "default": "log1p"},
            "test_method": {"type": "enum", "options": ["welch", "ttest", "mannwhitney"], "default": "welch"},
            "pvalue_threshold": {"type": "float", "default": 0.05, "range": [0.001, 0.1]},
            "fc_threshold": {"type": "float", "default": 1.5, "range": [1.2, 4.0]},
        },
        output_spec={"volcano_plot": "plotly", "significant_features": "dataframe", "statistics": "dict"},
        constraints=["log1p + Welch t-test recommended for metabolomics intensity data"],
    ),

    # ── Multi-omics Integration ─────────────────────────────────
    "procrustes": ModuleSpec(
        name="procrustes",
        description="Procrustes analysis to align and compare microbiome and metabolome ordinations",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required", "metadata": "optional"},
        parameters={
            "group_column": {"type": "string", "default": "Visit"},
            "procrustes_method": {"type": "enum", "options": ["pcoa", "pca", "raw"], "default": "pcoa"},
            "procrustes_metric_1": {"type": "enum", "options": ["braycurtis", "jaccard", "euclidean"], "default": "braycurtis"},
            "procrustes_metric_2": {"type": "enum", "options": ["euclidean", "braycurtis"], "default": "euclidean"},
            "n_permutations": {"type": "int", "default": 999},
        },
        output_spec={"plot_data": "plotly", "m2": "float", "procrustes_r": "float", "pvalue": "float"},
        constraints=["Requires both microbiome and metabolome data"],
        depends_on=["microbiome_pcoa", "metabolome_pca"],
    ),

    "mantel_test": ModuleSpec(
        name="mantel_test",
        description="Mantel test to correlate microbiome and metabolome distance matrices",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required"},
        parameters={
            "microbiome_metric": {"type": "enum", "options": ["braycurtis"], "default": "braycurtis"},
            "metabolome_metric": {"type": "enum", "options": ["braycurtis", "euclidean"], "default": "braycurtis"},
            "permutations": {"type": "int", "default": 999},
        },
        output_spec={"correlation": "float", "pvalue": "float", "plot_data": "plotly"},
        constraints=["More robust than Procrustes - does not require dimensionality reduction"],
        depends_on=[],
    ),

    # ── Cross-site / cross-omics (Zhang et al., Microbiome 2026) ──────────

    "cross_site_permanova": ModuleSpec(
        name="cross_site_permanova",
        description="Distance-based variance estimation: per-site microbiome explanatory power (cumulative R2) over a target omics layer, via univariate feature PERMANOVA screen + multivariable model (adonis2-style)",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required", "metadata": "required"},
        parameters={
            "site_column": {"type": "string", "default": None, "description": "Metadata column with body site (auto-detected if omitted)"},
            "subject_column": {"type": "string", "default": None, "description": "Metadata column with subject id (auto-detected if omitted)"},
            "p_threshold": {"type": "float", "default": 0.05},
            "n_permutations": {"type": "int", "default": 999},
            "max_features_per_site": {"type": "int", "default": 200},
        },
        output_spec={"sites": "dict of per-site cumulative_r2 + per-feature results"},
        constraints=["Longitudinal repeats are collapsed to per-subject means before testing"],
        depends_on=[],
    ),

    "cross_omics_gbdt": ModuleSpec(
        name="cross_omics_gbdt",
        description="Per-target GBDT/LASSO predictive screen with nested CV, in-fold Spearman feature pre-selection, bootstrap R2 distribution with 95% CI and feature reproducibility - identifies which microbial features carry cross-omics associations",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required"},
        parameters={
            "method": {"type": "enum", "options": ["gbdt", "lasso"], "default": "gbdt"},
            "site": {"type": "string", "default": None, "description": "Restrict predictors to one body site"},
            "r_threshold": {"type": "float", "default": 0.3},
            "p_threshold": {"type": "float", "default": 0.05},
            "n_bootstrap": {"type": "int", "default": 20},
            "cv_folds": {"type": "int", "default": 5},
        },
        output_spec={"results": "per-target mean_r2, ci95, t_padj, top_features with reproducibility"},
        constraints=["Feature selection happens inside each training fold - no leakage"],
        depends_on=[],
    ),

    "gbdt_interaction": ModuleSpec(
        name="gbdt_interaction",
        description="Cross-layer interaction GBDT (Zhang 2026 'GBDT with interaction factors'): builds product interaction features between two feature layers inside each training fold (variance pre-selection + Spearman-correlated pairs only), then decomposes per-target predictive contribution into layer-A-only / layer-B-only / interaction groups via permutation importance over repeated CV with CIs",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required", "metadata": "optional"},
        parameters={
            "target_column": {"type": "string", "default": None,
                              "description": "Numeric metadata column to predict (interacts microbiome x metabolome features); default: metabolome targets predicted from two body sites of the microbiome table"},
            "site_a": {"type": "string", "default": None, "description": "First body site (default: first sorted site)"},
            "site_b": {"type": "string", "default": None, "description": "Second body site (default: second sorted site)"},
            "site_column": {"type": "string", "default": None},
            "subject_column": {"type": "string", "default": None},
            "top_features_per_site": {"type": "int", "default": 10,
                                      "description": "0 disables the in-fold variance pre-selection"},
            "interaction_r_threshold": {"type": "float", "default": 0.3},
            "max_interactions": {"type": "int", "default": 50},
            "cv_folds": {"type": "int", "default": 5},
            "n_repeats": {"type": "int", "default": 5},
            "n_permutations": {"type": "int", "default": 3},
            "n_targets": {"type": "int", "default": 10},
            "n_estimators": {"type": "int", "default": 50},
            "learning_rate": {"type": "float", "default": 0.01},
            "min_samples_leaf": {"type": "int", "default": 8},
        },
        output_spec={"results": "per-target mean_r2/ci95/t_padj + group_share (a_only/b_only/interaction) + top_interactions",
                     "plot_data": "stacked importance-share bar chart"},
        constraints=["Feature pre-selection, interaction construction and model fitting happen inside training folds only - no leakage",
                     "Permutation importance computed on held-out folds, summed per group (not raw tree importances)",
                     "One-sided t-test on held-out R2 > 0",
                     "Variance pre-selection assumes comparable feature scales within a layer; set top_features_per_site=0 for heterogenous layers"],
        depends_on=[],
    ),

    "cross_site_network": ModuleSpec(
        name="cross_site_network",
        description="Spearman correlation network between each body site's features and target omics features, with hub detection (degree/betweenness) and shared-target identification across sites",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required", "metadata": "required"},
        parameters={
            "r_threshold": {"type": "float", "default": 0.3},
            "p_threshold": {"type": "float", "default": 0.05},
            "top_hubs": {"type": "int", "default": 5},
        },
        output_spec={"site_hubs": "dict", "shared_targets": "list", "n_edges": "int"},
        constraints=["FDR correction applied within each site"],
        depends_on=[],
    ),

    "cross_site_concordance": ModuleSpec(
        name="cross_site_concordance",
        description="Find features disease-associated in the SAME direction across multiple body sites/omics layers (per-layer Mann-Whitney + FDR, concordance = significant in >= min_sites layers with same sign)",
        category="integration",
        input_requirements={"microbiome": "required", "metadata": "required", "metabolome": "optional"},
        parameters={
            "group_column": {"type": "string", "required": True, "description": "Two-level metadata column (e.g. disease status)"},
            "min_sites": {"type": "int", "default": 2},
            "p_threshold": {"type": "float", "default": 0.05},
        },
        output_spec={"concordant_features": "list with layers, directions, concordant_direction flag"},
        constraints=["Requires exactly two groups in group_column"],
        depends_on=[],
    ),

    "sparse_cca": ModuleSpec(
        name="sparse_cca",
        description="Sparse Canonical Correlation Analysis to find sparse linear combinations of taxa and metabolites maximizing cross-correlation",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required"},
        parameters={
            "n_components": {"type": "int", "default": 2, "range": [1, 5]},
            "sparsity_x": {"type": "float", "default": 0.3, "range": [0.0, 1.0]},
            "sparsity_y": {"type": "float", "default": 0.3, "range": [0.0, 1.0]},
        },
        output_spec={"plot_data": "plotly", "correlations": "array", "loadings": "dict"},
    ),

    "rda": ModuleSpec(
        name="rda",
        description="Redundancy Analysis to model metabolome as a linear function of microbiome composition",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required"},
        parameters={
            "n_components": {"type": "int", "default": 2, "range": [1, 5]},
            "scale": {"type": "bool", "default": True},
        },
        output_spec={"plot_data": "plotly", "constrained_variance": "float", "pseudo_f": "float"},
    ),

    "o2pls": ModuleSpec(
        name="o2pls",
        description="O2PLS to separate joint variation (shared) from orthogonal variation (unique to each omics) and residual noise",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required"},
        parameters={
            "n_joint": {"type": "int", "default": 2, "range": [1, 5]},
            "n_ortho_x": {"type": "int", "default": 1, "range": [0, 3]},
            "n_ortho_y": {"type": "int", "default": 1, "range": [0, 3]},
        },
        output_spec={"plot_data": "plotly", "joint_variance_x": "float", "joint_variance_y": "float"},
    ),

    "cross_correlation": ModuleSpec(
        name="cross_correlation",
        description="Spearman rank correlation between bacterial genera and metabolites",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required", "metadata": "optional"},
        parameters={
            "method": {"type": "enum", "options": ["spearman", "pearson"], "default": "spearman"},
            "top_n_genera": {"type": "int", "default": 15, "range": [5, 50]},
            "top_n_metabolites": {"type": "int", "default": 20, "range": [5, 100]},
        },
        output_spec={"heatmap": "plotly", "significant_pairs": "dataframe", "correlation_matrix": "dataframe"},
    ),

    # ── Network Analysis ────────────────────────────────────────
    "network_sparcc": ModuleSpec(
        name="network_sparcc",
        description="SparCC correlation network for microbiome taxa, accounting for compositional effects",
        category="individual_omics",
        input_requirements={"microbiome": "required"},
        parameters={
            "threshold": {"type": "float", "default": 0.3, "range": [0.1, 0.8]},
            "permutations": {"type": "int", "default": 100},
        },
        output_spec={"network_data": "dict", "adjacency_matrix": "dataframe"},
    ),

    # ── Functional Analysis ─────────────────────────────────────
    "pathway_kegg": ModuleSpec(
        name="pathway_kegg",
        description="KEGG pathway over-representation analysis of differential KOs against the real KO-pathway map; needs a KO-indexed functional table (for example HUMAnN3 KO gene families) and a differential step on it -- a taxon abundance table is refused",
        category="individual_omics",
        # Executor data wiring only knows microbiome/metabolome/metadata/data;
        # "features" meant no dataframe was ever passed and the step died with
        # "missing required positional argument: 'df'".
        input_requirements={"microbiome": "required"},
        parameters={
            "pathway_db": {"type": "enum", "options": ["KEGG"], "default": "KEGG", "description": "MetaCyc is not implemented and is refused"},
            "pvalue_threshold": {"type": "float", "default": 0.05},
            "top_n_plot": {"type": "int", "default": 15},
            "significant_features": {"type": "list", "default": None, "description": "foreground KOs when no differential step of the plan supplies them"},
            "refresh_map": {"type": "bool", "default": False, "description": "fetch the KO-pathway map again"},
            "demo_mode": {"type": "bool", "default": False, "description": "built-in demo map with a pseudo-random KO assignment; results are flagged as a demo"},
        },
        output_spec={"enrichment_table": "dataframe", "plots": "plotly"},
        constraints=[
            "Features must be KOs (K#####); taxon tables cannot be mapped to KEGG pathways without functional inference",
            "Needs a foreground KO set from a differential step, significant_features or diff_result_data",
            "Needs network access to rest.kegg.jp once (cached on disk for 30 days)",
        ],
        depends_on=["data_validator"],
    ),

    "functional_prediction": ModuleSpec(
        name="functional_prediction",
        description="PICRUSt2 functional prediction from 16S rRNA gene sequencing data",
        category="individual_omics",
        input_requirements={"microbiome": "required"},
        parameters={
            "database": {"type": "enum", "options": ["KEGG", "COG", "EC"], "default": "KEGG"},
        },
        output_spec={"function_table": "dataframe", "pathway_abundance": "dataframe"},
    ),

    # ── Advanced Methods ────────────────────────────────────────
    "tsne": ModuleSpec(
        name="tsne",
        description="t-SNE dimensionality reduction for visualization",
        category="individual_omics",
        input_requirements={"data": "required"},
        parameters={
            "n_components": {"type": "int", "default": 2, "options": [2, 3]},
            "perplexity": {"type": "float", "default": 30.0, "range": [5, 100]},
            "data_type": {"type": "enum", "options": ["microbiome", "metabolome"], "default": "microbiome"},
        },
        output_spec={"plot_data": "plotly", "embeddings": "dataframe"},
    ),

    "umap": ModuleSpec(
        name="umap",
        description="UMAP dimensionality reduction for visualization",
        category="individual_omics",
        input_requirements={"data": "required"},
        parameters={
            "n_components": {"type": "int", "default": 2, "options": [2, 3]},
            "n_neighbors": {"type": "int", "default": 15, "range": [2, 100]},
            "min_dist": {"type": "float", "default": 0.1, "range": [0.0, 1.0]},
            "data_type": {"type": "enum", "options": ["microbiome", "metabolome"], "default": "microbiome"},
        },
        output_spec={"plot_data": "plotly", "embeddings": "dataframe"},
    ),

    "maaslin3": ModuleSpec(
        name="maaslin3",
        description="MaAsLin3-style multivariate association analysis with mixed-effects models; joint abundance and prevalence (logistic presence/absence) families with per-family BH-FDR (pure-Python implementation, not the R biobakery package)",
        category="marker",
        input_requirements={"microbiome": "required", "metadata": "required"},
        parameters={
            "fixed_effects": {"type": "array", "default": ["Visit"]},
            "random_effects": {"type": "array", "default": []},
            "normalization": {"type": "enum", "options": ["TSS", "CLR", "NONE"], "default": "TSS"},
        },
        output_spec={"significant_associations": "dataframe", "volcano_plot": "plotly"},
    ),

    # ── Community Statistics & ML ───────────────────────────────
    "anosim": ModuleSpec(
        name="anosim",
        description="Analysis of Similarities to test whether groups differ in community composition",
        category="individual_omics",
        input_requirements={"microbiome": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "default": "Visit"},
            "distance_metric": {"type": "enum", "options": ["braycurtis", "jaccard"], "default": "braycurtis"},
            "n_permutations": {"type": "int", "default": 999},
        },
        output_spec={"statistics": "dict", "r_statistic": "float", "pvalue": "float"},
        constraints=["Requires metadata with at least 2 groups"],
    ),

    "random_forest": ModuleSpec(
        name="random_forest",
        description="Random Forest classification with feature importance to identify discriminative taxa/features",
        category="marker",
        input_requirements={"microbiome": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "default": "Visit"},
            "n_estimators": {"type": "int", "default": 500, "range": [50, 2000]},
        },
        output_spec={"feature_importance": "dataframe", "accuracy": "float", "plot_data": "plotly"},
        constraints=["Requires metadata with a grouping variable"],
    ),

    "aldex2": ModuleSpec(
        name="aldex2",
        description="ALDEx2-style differential abundance: CLR transform + Welch t-test / Mann-Whitney / Kruskal-Wallis with effect sizes",
        category="marker",
        input_requirements={"microbiome": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "default": "Visit"},
            "test_method": {"type": "enum", "options": ["welch", "mannwhitney", "kruskal"], "default": "welch"},
            "effect_threshold": {"type": "float", "default": 1.0},
            "pvalue_threshold": {"type": "float", "default": 0.05},
        },
        output_spec={"volcano_plot": "plotly", "significant_features": "dataframe", "statistics": "dict"},
    ),

    "songbird": ModuleSpec(
        name="songbird",
        description="Songbird-style multinomial regression differential abundance with rank-based feature comparisons",
        category="marker",
        input_requirements={"microbiome": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "default": "Visit"},
            "epochs": {"type": "int", "default": 1000},
            "top_n": {"type": "int", "default": 50},
        },
        output_spec={"rankings": "dataframe", "plot_data": "plotly", "statistics": "dict"},
    ),

    "enterotype": ModuleSpec(
        name="enterotype",
        description="Enterotype clustering (PAM/K-means on Jaccard, Bray-Curtis or Jensen-Shannon distances) with PCoA visualisation; optional automatic k by Calinski-Harabasz scan (Gao 2026 protocol) and medoid-based new-sample assignment protocol",
        category="individual_omics",
        input_requirements={"microbiome": "required", "metadata": "optional"},
        parameters={
            "n_clusters": {"type": "int", "default": 3, "range": [2, 10]},
            "distance_metric": {"type": "enum", "options": ["jaccard", "braycurtis", "jsd"], "default": "jaccard"},
            "clustering_method": {"type": "enum", "options": ["pam", "kmeans", "auto"], "default": "pam"},
            "group_column": {"type": "string", "default": "Visit"},
        },
        output_spec={"plot_data": "plotly", "cluster_assignments": "dataframe", "statistics": "dict"},
    ),

    # ── Visualisation ───────────────────────────────────────────
    "rarefaction": ModuleSpec(
        name="rarefaction",
        description="Rarefaction curves to assess sequencing depth sufficiency per sample or group",
        category="visualization",
        input_requirements={"microbiome": "required", "metadata": "optional"},
        parameters={
            "group_column": {"type": "string", "default": None},
            "metrics": {"type": "array", "default": ["observed", "shannon"]},
            "max_depth": {"type": "int", "default": None},
            "steps": {"type": "int", "default": 20},
            "iterations": {"type": "int", "default": 10},
        },
        output_spec={"plot_data": "plotly", "curves": "dataframe"},
    ),

    "taxonomy_bar": ModuleSpec(
        name="taxonomy_bar",
        description="Stacked bar chart of community composition at phylum/genus/species level",
        category="visualization",
        input_requirements={"microbiome": "required", "metadata": "optional"},
        parameters={
            "group_column": {"type": "string", "default": None},
            "tax_level": {"type": "enum", "options": ["phylum", "genus", "species"], "default": "genus"},
            "top_n": {"type": "int", "default": 15, "range": [5, 50]},
        },
        output_spec={"plot_data": "plotly", "composition_table": "dataframe"},
    ),

    "heatmap": ModuleSpec(
        name="heatmap",
        description="Clustered heatmap of the top variable features across samples",
        category="visualization",
        input_requirements={"microbiome": "required", "metadata": "optional"},
        parameters={
            "top_n": {"type": "int", "default": 50, "range": [10, 200]},
            "normalize": {"type": "enum", "options": ["zscore", "log", "none"], "default": "zscore"},
            "group_column": {"type": "string", "default": None},
        },
        output_spec={"plot_data": "plotly"},
    ),

    "volcano": ModuleSpec(
        name="volcano",
        description="Volcano plot of differential abundance (effect size vs significance) from marker discovery",
        category="visualization",
        input_requirements={"data": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "default": "Visit"},
            "reference_group": {"type": "string", "default": "T4"},
            "pvalue_threshold": {"type": "float", "default": 0.05},
            "fc_threshold": {"type": "float", "default": 1.5},
        },
        output_spec={"plot_data": "plotly", "significant_features": "dataframe"},
        depends_on=[],
    ),

    "upset": ModuleSpec(
        name="upset",
        description="UpSet plot of feature-set intersections across groups (shared vs group-specific prevalent features)",
        category="visualization",
        input_requirements={"microbiome": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "default": "Visit"},
            "prevalence_threshold": {"type": "float", "default": 0.25, "range": [0.0, 1.0]},
            "top_n": {"type": "int", "default": 20},
        },
        output_spec={"plot_data": "plotly", "intersections": "dataframe", "set_sizes": "dict"},
    ),

    # ── Integration (additional) ────────────────────────────────
    "mofa": ModuleSpec(
        name="mofa",
        description="MOFA+ style multi-omics factor analysis extracting latent factors shared across microbiome and metabolome",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required", "metadata": "optional"},
        parameters={
            "n_factors": {"type": "int", "default": 5, "range": [2, 15]},
            "group_column": {"type": "string", "default": "Visit"},
        },
        output_spec={"plot_data": "plotly", "factors": "dataframe", "variance_explained": "dict"},
    ),

    "diablo": ModuleSpec(
        name="diablo",
        description="DIABLO-style supervised integration (sparse PLS-DA) discriminating groups from combined omics blocks",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "default": "Visit"},
            "n_components": {"type": "int", "default": 2, "range": [2, 5]},
        },
        output_spec={"plot_data": "plotly", "loadings": "dict", "classification": "dict"},
    ),

    # ── Network / Phylogenetic / Strain / Source ────────────────
    "wgcna": ModuleSpec(
        name="wgcna",
        description="WGCNA-style co-occurrence module detection with module-trait correlation",
        category="individual_omics",
        input_requirements={"data": "required", "metadata": "optional"},
        parameters={
            "power": {"type": "int", "default": 6, "range": [1, 20]},
            "min_module_size": {"type": "int", "default": 10},
            "merge_cut_height": {"type": "float", "default": 0.25},
        },
        output_spec={"plot_data": "plotly", "modules": "dataframe", "statistics": "dict"},
    ),

    "unifrac": ModuleSpec(
        name="unifrac",
        description="UniFrac-style phylogenetic diversity (DISCLOSED APPROXIMATION: distances computed on a simulated feature dendrogram because no phylogeny input is accepted in v1): weighted/unweighted UniFrac-formula distances, Faith's-PD analogue, NMDS and PERMANOVA",
        category="individual_omics",
        input_requirements={"microbiome": "required", "metadata": "optional"},
        parameters={
            "weighted": {"type": "bool", "default": True},
            "group_column": {"type": "string", "default": "Visit"},
            "n_permutations": {"type": "int", "default": 999},
        },
        output_spec={"plot_data": "plotly", "distance_matrix": "dataframe", "faith_pd": "dataframe"},
            constraints=[
            "Simulated feature dendrogram (no phylogeny input in v1) -- disclosed in every output as tree_provenance",
        ],
    ),

    "strain_analyzer": ModuleSpec(
        name="strain_analyzer",
        description="Strain-level profiling for a target species from Strain2bScan output (ANI/coverage filtered)",
        category="individual_omics",
        input_requirements={"microbiome": "required"},
        parameters={
            "species": {"type": "string", "default": None},
            "min_ani": {"type": "float", "default": 95.0},
            "min_coverage": {"type": "float", "default": 0.8},
        },
        output_spec={"strain_profile": "dict", "strain_count": "int"},
        constraints=["Requires Strain2bScan-format strain table; picks the most recorded species when none is named"],
    ),

    "source_tracking": ModuleSpec(
        name="source_tracking",
        description="Source tracking (FEAST-style NNLS/EM) estimating source contributions to sink samples",
        category="individual_omics",
        input_requirements={"microbiome": "required", "metadata": "optional"},
        parameters={
            "source_column": {"type": "string", "default": "source_type"},
            "method": {"type": "enum", "options": ["nnls", "em"], "default": "nnls"},
        },
        output_spec={"plot_data": "plotly", "source_proportions": "dataframe"},
    ),

    # ── Preprocessing (R-dependent) ───────────────────────────
    "batch_correction": ModuleSpec(
        name="batch_correction",
        description="ComBat-seq/ComBat/MMUPHin batch effect correction with biological covariate preservation",
        category="preprocessing",
        input_requirements={"data": "required", "metadata": "required"},
        parameters={
            "batch_column": {"type": "string", "required": True},
            "biological_covariates": {"type": "array", "default": []},
            "method": {"type": "enum", "options": ["combat_seq", "combat", "mmuphin"], "default": "combat_seq"},
            "data_type": {"type": "enum", "options": ["microbiome", "metabolome"]},
        },
        output_spec={"corrected_matrix": "dataframe", "combat_params": "dict", "plot_data": "plotly"},
        constraints=["Requires metadata with batch_column"],
        depends_on=["data_validator"],
    ),

    "imputation": ModuleSpec(
        name="imputation",
        description="KNN/random forest/QRILC/half-min/min missing value imputation for MNAR and MAR",
        category="preprocessing",
        input_requirements={"data": "required"},
        parameters={
            "method": {"type": "enum", "options": ["knn", "rf", "qrilc", "half_min", "min"], "default": "knn"},
            "missing_threshold": {"type": "float", "default": 0.5, "range": [0.1, 0.9]},
            "data_type": {"type": "enum", "options": ["microbiome", "metabolome"]},
        },
        output_spec={"imputed_matrix": "dataframe", "imputation_summary": "dict", "plot_data": "plotly"},
        constraints=["Features with missing rate > threshold are removed"],
        depends_on=["data_validator"],
    ),

    # ── Advanced Statistical Tests ──────────────────────────────
    "paired_differential_test": ModuleSpec(
        name="paired_differential_test",
        description="Paired differential abundance test for before-after or matched designs (Wilcoxon signed-rank or ALDEx2)",
        category="marker",
        input_requirements={"microbiome": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "required": True},
            "subject_column": {"type": "string", "required": True},
            "method": {"type": "enum", "options": ["paired_wilcoxon", "paired_aldex2"], "default": "paired_wilcoxon"},
            "transformation": {"type": "enum", "options": ["clr", "ilr", "none"], "default": "clr"},
            "pvalue_threshold": {"type": "float", "default": 0.05},
            "groups": {"type": "array", "default": None,
                       "description": "[reference, comparison] levels; required when group_column has >2 levels"},
            "allow_approximation": {"type": "bool", "default": False},
        },
        output_spec={"significant_features": "dataframe", "results": "dataframe",
                     "volcano_plot": "plotly", "statistics": "dict"},
        constraints=["Two levels of group_column (choose them with groups) and subject_column for pairing; "
                     "subjects without both levels are dropped and counted"],
        depends_on=["data_validator"],
    ),

    "ancom_bc": ModuleSpec(
        name="ancom_bc",
        description="ANCOM-BC: bias-corrected differential abundance with covariate adjustment and multi-group support",
        category="marker",
        input_requirements={"microbiome": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "required": True},
            "covariates": {"type": "array", "default": []},
            "random_effects": {"type": "string", "default": None},
            "pvalue_threshold": {"type": "float", "default": 0.05},
        },
        output_spec={"significant_features": "dataframe", "volcano_plot": "plotly", "sensitivity_plot": "plotly"},
        constraints=["Requires raw count matrix (not normalized)"],
        depends_on=["data_validator"],
    ),

    "permanova_strata": ModuleSpec(
        name="permanova_strata",
        description="PERMANOVA with strata for paired or block designs (adonis2), supporting multiple covariates",
        category="individual_omics",
        input_requirements={"data": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "required": True},
            "strata_column": {"type": "string", "default": None},
            "covariates": {"type": "array", "default": []},
            "distance_metric": {"type": "enum", "options": ["braycurtis", "euclidean", "unweighted_unifrac", "weighted_unifrac", "jaccard"]},
            "n_permutations": {"type": "int", "default": 999},
        },
        output_spec={"statistics": "dict", "significant_variables": "list", "plot_data": "plotly"},
        constraints=["strata_column enables paired/block design correction"],
        depends_on=["data_validator"],
    ),

    # ── Phase 3: Multi-omics Integration ──────────────────────
    "rgcca": ModuleSpec(
        name="rgcca",
        description="Regularized Generalized CCA for >2 omics blocks with design matrix and sparse variable selection",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required"},
        parameters={
            "blocks": {"type": "dict", "description": "{'microbiome': df1, 'metabolome': df2, ...}"},
            "design_matrix": {"type": "array", "default": None},
            "sparsity": {"type": "bool", "default": True},
            "n_components": {"type": "int", "default": 2, "range": [1, 10]},
        },
        output_spec={"components": "dict", "loadings": "dict", "plot_data": "plotly", "circos": "plotly"},
        constraints=["Requires >=2 omics blocks with aligned samples"],
        depends_on=["data_validator"],
    ),

    "mefisto": ModuleSpec(
        name="mefisto",
        description="MEFISTO: Spatiotemporal extension of MOFA+ for longitudinal multi-omics with continuous covariates",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required", "metadata": "required"},
        parameters={
            "time_column": {"type": "string", "required": True},
            "subject_column": {"type": "string", "required": True},
            "n_factors": {"type": "int", "default": 5},
            "smoothness": {"type": "float", "default": 0.5},
        },
        output_spec={"factors": "dataframe", "time_trends": "plotly", "variance_explained": "dict"},
        constraints=["Requires longitudinal design with time_column and subject_column"],
        depends_on=["data_validator"],
    ),

    "mmvec": ModuleSpec(
        name="mmvec",
        description="mmvec: microbe-metabolite conditional co-occurrence probabilities P(metabolite | microbe) with rank table, embeddings and a held-out prediction check (NumPy reimplementation of the biocore/mmvec model)",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required", "metadata": "optional"},
        parameters={
            "latent_dim": {"type": "int", "default": 3, "range": [1, 20], "description": "official default 3; rule of thumb: at least 10x more samples than latent dims"},
            "epochs": {"type": "int", "default": 100, "range": [1, 10000]},
            "batch_size": {"type": "int", "default": 50},
            "learning_rate": {"type": "float", "default": 0.001},
            "min_feature_count": {"type": "int", "default": 10, "description": "drop microbes seen in fewer samples"},
            "n_test": {"type": "int", "default": 5, "description": "held-out samples for the prediction check"},
            "training_column": {"type": "string", "default": None, "description": "metadata column labelling samples 'Train'"},
            "random_state": {"type": "int", "default": 42},
            "max_minutes": {"type": "float", "default": 10, "description": "wall-clock training budget"},
            "link_by": {"type": "list", "default": None, "description": "metadata columns pairing samples across layers when their IDs differ (e.g. subject, timepoint)"},
        },
        output_spec={"ranks": "dataframe", "conditional_prob": "dataframe", "embeddings_u": "dataframe", "embeddings_v": "dataframe", "statistics": "dict", "plot_data": "plotly"},
        constraints=[
            "Requires non-negative abundances or intensities in both layers on shared samples",
            "Ranks are co-occurrence hypotheses, not production or consumption",
            "Reimplementation of the biocore/mmvec model in NumPy; the TensorFlow package cannot run in this image",
        ],
        depends_on=["data_validator"],
    ),

    # ── Phase 3: Network Inference ──────────────────────────────
    "spiec_easi": ModuleSpec(
        name="spiec_easi",
        description="SPIEC-EASI: Sparse Inverse Covariance Estimation for ecological association inference (CLR + glasso/MB + StARS)",
        category="individual_omics",
        input_requirements={"microbiome": "required"},
        parameters={
            "method": {"type": "enum", "options": ["glasso", "mb", "slr"], "default": "mb"},
            "lambda_min_ratio": {"type": "float", "default": 0.01},
            "nlambda": {"type": "int", "default": 100},
            "rep_num": {"type": "int", "default": 20},
        },
        output_spec={"adjacency_matrix": "dataframe", "network_data": "dict", "stability_scores": "array", "plot_data": "plotly"},
        constraints=["Infers conditional dependencies, not marginal correlations"],
        depends_on=["data_validator"],
    ),

    # ── Phase 4: Multi-site Analysis ────────────────────────────
    "spatial_gradient": ModuleSpec(
        name="spatial_gradient",
        description="Distance-decay curves, Mantel correlograms, and gradient forest for anatomical site gradients",
        category="integration",
        input_requirements={"microbiome": "required", "metadata": "required"},
        parameters={
            "site_column": {"type": "string", "required": True},
            "spatial_distance_matrix": {"type": "array", "default": None},
            "method": {"type": "enum", "options": ["distance_decay", "mantel_correlogram", "gradient_forest"]},
        },
        output_spec={"decay_plot": "plotly", "correlogram_plot": "plotly", "gradient_importance": "dataframe"},
        constraints=["Requires multi-site data with site_column or explicit distance matrix"],
        depends_on=["data_validator"],
    ),

    "dmi": ModuleSpec(
        name="dmi",
        description="DMI (Degree of Microbial Individuality): Quantify per-taxon individual specificity from longitudinal paired distances",
        category="individual_omics",
        input_requirements={"microbiome": "required", "metadata": "required"},
        parameters={
            "subject_column": {"type": "string", "required": True},
            "time_column": {"type": "string", "default": None},
            "n_bootstrap": {"type": "int", "default": 20},
        },
        output_spec={"dmi_values": "dataframe", "bootstrap_ci": "dataframe", "plot_data": "plotly"},
        constraints=["Requires longitudinal data with repeated measures per subject"],
        depends_on=["data_validator"],
    ),

    "icc_stability": ModuleSpec(
        name="icc_stability",
        description="Intraclass Correlation Coefficient for microbiome temporal stability: decomposes variance into between-subject and within-subject components",
        category="individual_omics",
        input_requirements={"microbiome": "required", "metadata": "required"},
        parameters={
            "subject_column": {"type": "string", "required": True},
            "time_column": {"type": "string", "default": None},
            "transformation": {"type": "enum", "options": ["clr", "log", "sqrt", "asinh", "none"], "default": "clr"},
        },
        output_spec={"icc_values": "dataframe", "stability_grade": "dict", "plot_data": "plotly"},
        constraints=["Requires >=2 timepoints per subject"],
        depends_on=["data_validator"],
    ),

    # ── Dysbiosis index & mediation (P0 requirement pool) ──────

    "causal_effect": ModuleSpec(
        name="causal_effect",
        description="Causal effect estimation (ATE) of a binary exposure on a numeric outcome via stabilized IPTW: logistic propensity model, truncation-disclosed stabilized weights, weighted-MSM outcome stage (WLS/HC1, or subject-clustered sandwich SEs for longitudinal repeated measures), covariate-balance (SMD Love-plot) and propensity-overlap diagnostics, mandatory ignorability/positivity/SUTVA disclosure",
        category="integration",
        input_requirements={"metadata": "required"},
        parameters={
            "treatment_column": {"type": "string", "required": True,
                                 "description": "Two-level exposure/treatment column"},
            "outcome_column": {"type": "string", "required": True,
                               "description": "Numeric outcome column"},
            "covariate_columns": {"type": "list", "default": None,
                                  "description": "Confounder adjustment set; default: all usable columns except treatment/outcome/ID-like"},
            "subject_column": {"type": "string", "default": None,
                               "description": "Subject ID for longitudinal repeated measures (clustered sandwich SEs)"},
            "reference_level": {"type": "string", "default": None,
                                "description": "Reference (untreated) level; first sorted level if omitted"},
            "weight_truncate_quantile": {"type": "float", "default": 0.99},
        },
        output_spec={"estimate": "ATE/se/ci95/pvalue", "weights": "ESS/quantiles/truncation",
                     "balance_table": "per-confounder SMD before/after",
                     "ps_overlap": "histogram data", "plot_data": "plotly",
                     "assumptions": "mandatory causal-assumption disclosure"},
        constraints=["Binary treatment only (v1)",
                     "Ignorability / positivity / SUTVA are assumptions, not tests -- shipped with every result",
                     "Longitudinal tables use a pooled single-PS marginal model (cumulative MSM refinement pending)",
                     "CausalPFN backend pending PyTorch + weight-license review"],
        depends_on=[],
    ),

    "metabolite_class_enrichment": ModuleSpec(
        name="metabolite_class_enrichment",
        description="Chemical-class over-representation among significant metabolites: hypergeometric test + BH-FDR + fold enrichment against the experiment's detected universe, classes from rule-based + curated annotation of chemical names (HMDB-superclass vocabulary), annotation coverage always disclosed",
        category="marker",
        input_requirements={"metabolome": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "required": True},
            "reference_group": {"type": "string", "default": None},
            "pvalue_threshold": {"type": "float", "default": 0.05},
            "fc_threshold": {"type": "float", "default": 1.5},
            "significant_features": {"type": "list", "default": None,
                                     "description": "precomputed significant metabolite names; an internal log1p+Welch differential test runs when omitted"},
            "annotation": {"type": "dict", "default": None,
                           "description": "feature name -> class override mapping (e.g. curated HMDB)"},
        },
        output_spec={"enrichment_table": "per-class k/M/fold/p/q rows",
                     "annotation_coverage": "mapped/total disclosure",
                     "plot_data": "plotly",
                     "provenance": "mandatory implementation disclosure"},
        constraints=["Class annotation is rule-based v1 on chemical names (not HMDB-ID lookup)",
                    "Enrichment runs on the classifiable subset; unmapped features are listed, never hidden"],
    ),

    "differential_prevalence": ModuleSpec(
        name="differential_prevalence",
        description="Group difference in feature PREVALENCE (detected vs not-detected): conjugate beta-binomial posterior (Jeffreys prior) per group, Monte-Carlo posterior of the between-group difference with median/95% CrI and BH-FDR; DiPPER-style pure-Python implementation",
        category="marker",
        input_requirements={"data": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "required": True},
            "presence_threshold": {"type": "float", "default": 0.0,
                                   "description": "abundance above this counts as detected"},
            "fdr_alpha": {"type": "float", "default": 0.05},
        },
        output_spec={"table": "per-feature prevalence/diff/CrI/q rows",
                     "statistics": "summary", "plot_data": "plotly",
                     "provenance": "mandatory implementation disclosure"},
        constraints=["Exactly two group levels (v1)",
                    "No covariate adjustment or random effects (v1) -- NOT the R DiPPER package"],
    ),

    "metabolic_contribution": ModuleSpec(
        name="metabolic_contribution",
        description="MIMOSA2-STYLE microbial metabolic contribution (v1 approximation): curated source-documented capacity model (KO entries where annotation is solid, genus-level priors otherwise) folded with the community profile into per-metabolite contribution potential, tested against the measured metabolome (Spearman + BH-FDR) with per-taxon attribution; NOT genome-scale modeling (no FBA/AGORA2)",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "optional"},
        parameters={
            "min_abs_r": {"type": "float", "default": 0.25,
                          "description": "|Spearman r| threshold for 'microbially explained'"},
        },
        output_spec={"table": "per-metabolite potential/correlation rows",
                     "contributors": "per-metabolite top sources",
                     "plot_data": "plotly", "provenance": "mandatory disclosure"},
        constraints=["Full MIMOSA2 (AGORA2/KEGG reference models) blocked on licensing review -- this is the platform-side approximation",
                     "Capacity table covers only the disclosed metabolite classes"],
    ),

    "envfit": ModuleSpec(
        name="envfit",
        description="Environmental vector fitting on a Bray-Curtis PCoA (vegan::envfit-style): per numeric metadata variable the multiple-R2 on the ordination coordinates with permutation p-values, categorical factors as level centroids, significant vectors drawn as overlay arrows",
        category="visualization",
        input_requirements={"data": "required", "metadata": "required"},
        parameters={
            "variables": {"type": "list", "default": None,
                          "description": "numeric metadata columns to fit; all suitable ones when omitted"},
            "n_components": {"type": "int", "default": 2},
            "n_permutations": {"type": "int", "default": 999},
        },
        output_spec={"vectors": "variable/R2/p/direction rows",
                     "factor_centroids": "level positions",
                     "plot_data": "plotly", "provenance": "disclosure"},
        constraints=["Pure-Python linear formulation of envfit, not the R implementation"],
    ),

    "power_analysis": ModuleSpec(
        name="power_analysis",
        description="Sample-size / power analysis for a two-group design (teaching support, Gao 2026 RCT): Cohen's d + alpha + target power -> required n per group via statsmodels, or d derived from uploaded pilot data; ships a power-vs-cohort curve",
        category="preprocessing",
        input_requirements={"metadata": "optional"},
        parameters={
            "effect_size": {"type": "float", "default": None,
                            "description": "Cohen's d; derived from pilot data when omitted"},
            "alpha": {"type": "float", "default": 0.05},
            "target_power": {"type": "float", "default": 0.8},
            "n_per_group": {"type": "int", "default": None,
                            "description": "give n to compute achieved power instead"},
            "pilot_target_column": {"type": "string", "default": None},
            "pilot_group_column": {"type": "string", "default": None},
        },
        output_spec={"required_n_per_group": "int", "power_curve": "list",
                     "plot_data": "plotly", "provenance": "disclosure"},
        constraints=["Two-sample t-test framework v1; proportions/ANOVA/survival out of scope"],
    ),

    "dysbiosis_index": ModuleSpec(
        name="dysbiosis_index",
        description="Microbial Dysbiosis index (MD-index): screens case-enriched vs case-depleted features (Mann-Whitney), then computes per-sample log ratio of enriched to depleted relative abundance",
        category="individual_omics",
        input_requirements={"microbiome": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "required": True},
            "case_group": {"type": "string", "default": None, "description": "Level treated as case; auto-picked vs reference if omitted"},
            "reference_group": {"type": "string", "default": None, "description": "Reference level; second level if omitted"},
            "pvalue_threshold": {"type": "float", "default": 0.05},
            "min_prevalence": {"type": "float", "default": 0.1},
        },
        output_spec={"index_table": "dataframe", "plot_data": "plotly", "statistics": "dict"},
        constraints=["Two-group designs; uses relative abundances (TSS applied internally)"],
        depends_on=["data_validator"],
    ),

    "opls_da": ModuleSpec(
        name="opls_da",
        description="OPLS-DA for two-group supervised discrimination: predictive + Y-orthogonal components, k-fold R2Y/Q2Y, permutation test, VIP and S-plot",
        category="individual_omics",
        input_requirements={"metabolome": "required", "metadata": "required"},
        parameters={
            "group_column": {"type": "string", "required": True},
            "case_group": {"type": "string", "default": None},
            "reference_group": {"type": "string", "default": None},
            "scaling": {"type": "enum", "options": ["pareto", "uv", "center"], "default": "pareto"},
            "n_orthogonal": {"type": "int", "default": 2},
            "cv_folds": {"type": "int", "default": 7},
            "n_permutations": {"type": "int", "default": 200},
            "data_type": {"type": "enum", "options": ["microbiome", "metabolome"], "default": "metabolome",
                          "description": "Route to metabolome layer for the standard chemometrics use case"},
        },
        output_spec={"score_table": "dataframe", "vip_table": "dataframe", "splot_table": "dataframe",
                     "plot_data": "plotly", "vip_plot": "plotly", "splot_plot": "plotly", "statistics": "dict"},
        constraints=[
            "Two-group designs only",
            "In-house NIPALS implementation (no ropls); provenance disclosed in output statistics",
        ],
        depends_on=["data_validator"],
    ),

    "bidirectional_mediation": ModuleSpec(
        name="bidirectional_mediation",
        description="Bidirectional mediation screen between two omics layers and an outcome: Spearman triplet pre-screen, OLS a*b indirect effect with bootstrap CI in both directions, BH-FDR + CI-excludes-0 significance, Sankey of top forward paths",
        category="integration",
        input_requirements={"microbiome": "required", "metabolome": "required", "metadata": "required"},
        parameters={
            "outcome_column": {"type": "string", "required": True, "description": "Metadata column with the continuous/binary outcome"},
            "covariates": {"type": "array", "default": []},
            "screen_threshold": {"type": "float", "default": 0.05},
            "n_bootstrap": {"type": "int", "default": 500},
            "fdr_threshold": {"type": "float", "default": 0.05},
            "max_triplets": {"type": "int", "default": 50},
        },
        output_spec={"mediation_table": "dataframe", "significant_table": "dataframe", "sankey_plot": "plotly", "statistics": "dict"},
        constraints=[
            "Cross-sectional mediation is associational, not causal - interpret direction labels as modelling choices, not mechanism",
            "Triplet pre-screen capped by max_triplets to bound compute",
        ],
        depends_on=["data_validator"],
    ),

    # ── Report Generation ───────────────────────────────────────
    "report_generator": ModuleSpec(        name="report_generator",
        description="Combine all analysis results into a unified PDF or HTML report with figures and tables",
        category="visualization",
        input_requirements={"results": "required"},
        parameters={
            "format": {"type": "enum", "options": ["pdf", "html", "markdown"], "default": "pdf"},
            "title": {"type": "string", "default": "Multi-omics Analysis Report"},
            "include_methods": {"type": "bool", "default": True},
        },
        output_spec={"report_path": "string", "report_url": "string"},
        depends_on=[],
    ),
}


def get_module_spec(name: str) -> Optional[ModuleSpec]:
    """Get module specification by name."""
    return MODULE_REGISTRY.get(name)


def list_modules(category: Optional[str] = None) -> List[ModuleSpec]:
    """List all modules, optionally filtered by category."""
    if category:
        return [m for m in MODULE_REGISTRY.values() if m.category == category]
    return list(MODULE_REGISTRY.values())


def get_module_names() -> List[str]:
    """Get all registered module names."""
    return list(MODULE_REGISTRY.keys())
