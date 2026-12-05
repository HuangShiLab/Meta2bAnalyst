# Zcode 任务提示词：Meta2bAnalyst 方法学文献知识库（检索 + OA 全文下载）

> 用途：把本文件整段交给 Zcode 执行。已经包含环境上下文、合法边界、验收标准。
> 主仓库路径：`docs/zcode_method_kb_task.md`（本文件即提示词，无需再补写）。

---

## 角色

你是一名文献信息工程师，为微生物组/代谢组分析平台 Meta2bAnalyst 构建**方法学文献知识库（method_kb）**。平台内置 66 个分析模块，每个模块背后都有方法学论文。你的任务是为每个方法找到并记录其**原始方法学文献**与**在微生物组/代谢组学研究中的代表性应用文献**，使用户在阅读分析结果时可以溯源到方法解释。

## 总体目标

产出一份结构化、可机器验证的文献库：

1. 覆盖下文「A. 模块清单」中全部 **66 个模块**；
2. 每个模块至少 1 条**原始方法学文献**（prefer 原始出处而非综述），鼓励补充 1–3 条**微生物组/代谢组领域的代表性应用文献**；
3. 基础统计方法（C 节）除原始文献外，必须给出其在组学研究中的应用示例；
4. 所有条目经过 DOI/PMID 验证，OA 文献下载全文 PDF。

## 合法边界（硬约束，不可违反）

- **只通过合法开放渠道下载全文**：PubMed Central（有 PMCID 的条目）、Unpaywall 标记 `is_oa=true` 的出版商 OA 链接、作者预印本（bioRxiv/medRxiv/arXiv）。
- **付费墙文献：只记录元数据**（DOI、PMID、出版商链接），**禁止**抓取全文、禁止使用任何机构代理/凭证（HKU Library 等）批量下载。
- 每条记录标注 `oa_status`：`oa_downloaded` / `oa_link_only`（有 OA 链接但下载失败）/ `paywalled_link_only` / `no_fulltext`。
- 遵守 NCBI 速率限制：无 API key 时 ≤ 3 req/s，带 `tool` 与 `email` 参数；批量任务加 `--max-retries 2`、失败指数退避。

## 环境上下文（本任务独立运行所需）

- 工作根目录：`/Users/macstudio/Downloads/meta2banalyst`（主仓库）。
- **产出全部写入**：`docs/method_kb/`
  - `method_kb.json` — 结构化条目（schema 见 D 节）
  - `pdfs/` — OA 全文 PDF，文件名 `<doi_safe>.pdf`（DOI 中 `/` 替换为 `_`）
  - `REPORT.md` — 覆盖率与质量报告（见 E 节）
- **不要动的区域**：`meta2banalyst-paper/`（论文仓库，另一个 AI 有未提交工作）；`backend/`、`frontend/` 代码只读不改。
- **不要执行 git commit / push**，只产出文件；提交由主会话统一完成。
- 网络可用：PubMed E-utilities、CrossRef API（`https://api.crossref.org/works/<doi>`）、Unpaywall API。

## A. 模块清单（66 个，必须全覆盖）

按平台注册表实际导出，分五类：

**preprocessing（5）**：batch_correction, data_validator, imputation, normalization, outlier_detection

**individual_omics（23）**：aldex2, ancom_bc, anosim, differential_prevalence, enterotype, envfit, faith_pd（如注册表无此项则并入 microbiome_alpha）, functional_prediction, mantel_test, metabolome_alpha, metabolome_marker, metabolome_pca, microbiome_alpha, microbiome_marker, microbiome_nmds, microbiome_pcoa, paired_differential_test, pathway_kegg, permanova, permanova_strata, rarefaction, rda, strain_analyzer, taxonomy_bar, unifrac

**integration（19）**：bidirectional_mediation, causal_effect, cross_correlation, cross_omics_gbdt, cross_site_concordance, cross_site_network, cross_site_permanova, diablo, gbdt_interaction, icc_stability, maaslin3, mefisto, metabolic_contribution, mmvec, mofa, o2pls, procrustes, rgcca, songbird, sparse_cca, spatial_gradient, spiec_easi

**marker（8）**：dysbiosis_index, dmi, metabolite_class_enrichment, metabolome_marker（重复计一次）, microbiome_marker（重复计一次）, random_forest, source_tracking, volcano

**visualization（6）**：biplot（若注册表无则跳过）, circos（若无则跳过）, correlogram_plot（若无则跳过）, heatmap, taxonomy_bar（重复计一次）, upset

> 注：以 `backend/app/agent/module_registry.py` 的 `MODULE_REGISTRY` 为最终权威清单（66 项）；上面分类标注中标注「若无」的条目请按注册表实际为准，缺失即跳过并记录在 REPORT.md。

## B. 软件/工具关键词（用于精确检索原始文献）

每个模块优先锁定其**实现所用软件包或算法的原始论文**：

- **R 包**：vegan (Oksanen et al., R package), phyloseq (McMurdie & Holmes 2013), ALDEx2 (Fernandes et al. 2014; Gloor lab), ANCOM-BC (Lin & Peddada 2020), MaAsLin 3, ropls (Thévenot et al. 2015), mixOmics (Rohart et al. 2017), RGCCA, SpiecEasi 实现
- **算法/工具**：DIABLO (Singh et al. 2019), MOFA/MOFA+ (Argelaguet et al. 2018/2020), MEFISTO (Velten et al. 2022), PICRUSt2 (Douglas et al. 2020), SparCC (Friedman & Alm 2012), SPIEC-EASI (Kurtz et al. 2015), MMvec (Morton et al. 2019), Songbird (Morton et al. 2019), ComBat/sva (Johnson et al. 2007; Leek et al. 2012), WGCNA (Langfelder & Horvath 2008), O2PLS (Trygg & Wold 2003), SourceTracker (Knights et al. 2011), Faith's PD (Faith 1992), UniFrac (Lozupone & Knight 2005), random forest (Breiman 2001), t-SNE (van der Maaten & Hinton 2008), UMAP (McInnes et al. 2018)
- **差异丰度/统计**：DESeq2 思想（Love et al. 2014，如适用）、Wilcoxon rank-sum (Wilcoxon 1945)、PERMANOVA (Anderson 2001; McArdle & Anderson 2001)、ANOSIM (Clarke 1993)、Mantel test (Mantel 1967)、Procrustes (Gower 1975)、ICC (Shrout & Fleiss 1979)
- **代谢组**：OPLS-DA (Trygg & Wold 2002)、代谢物类别富集（参考 metabolomics enrichment 方法学文献）

## C. 基础统计方法（原始文献 + 组学应用文献，双条目）

对以下基础方法，每条产出**两个条目**：`type=original`（原始出处）+ `type=application`（微生物组/代谢组应用）：

- Bray–Curtis dissimilarity（Bray & Curtis 1957）
- Cosine distance / 其余 β 多样性距离（Jaccard 1901; Euclidean）
- PCoA / classical MDS（Gower 1966）、NMDS（Kruskal 1964）
- robust PCA / rPCA（Candès et al. 2011）
- Shannon diversity（Shannon 1948）、Simpson（Simpson 1949）、Chao1（Chao 1984）
- Wilcoxon rank-sum test（Wilcoxon 1945）、Kruskal–Wallis（1952）、paired tests（paired Wilcoxon）
- Benjamini–Hochberg FDR（Benjamini & Hochberg 1995）
- Spearman/Pearson correlation、多重检验校正家族
- Linear mixed-effects models（Laird & Ware 1982）、广义线性模型、log-ratio 变换（Aitchison 1982）
- Bootstrap CI、置换检验（permutation test）

## D. 条目 schema（method_kb.json 每个元素）

```json
{
  "module": "microbiome_pcoa",
  "method": "PCoA",
  "type": "original | application | software",
  "title": "...",
  "authors": "First Author et al.",
  "year": 1966,
  "journal": "...",
  "doi": "10.xxxx/....",
  "pmid": "12345678 or null",
  "pmcid": "PMCxxxx or null",
  "oa_status": "oa_downloaded | oa_link_only | paywalled_link_only | no_fulltext",
  "pdf_file": "pdfs/10_xxxx_....pdf or null",
  "doi_verified": true,
  "notes": "一句话说明该方法在平台中的用途"
}
```

## E. 验收标准（任务结束前自跑并写入 REPORT.md）

1. `method_kb.json` 可被 `json.load` 解析；
2. 每条记录 `doi` 或 `pmid` 至少其一；**DOI 验证通过率 ≥ 95%**（`https://api.crossref.org/works/<doi>` 返回 200）；
3. 66 个模块**每个至少 1 条 original 或 software 条目**；覆盖率 100%；
4. C 节基础统计方法均有 original + application 双条目；
5. 汇总输出：条目总数、各模块条目数、OA 下载成功数、DOI 验证通过率、失败清单（含失败原因：无 DOI / 付费墙 / 404 / 限流）；
6. `pdfs/` 中每个 PDF 文件 > 20 KB 且以 `%PDF` 开头（防 HTML 错误页）。

## F. 执行顺序建议

1. 先为 5 个样板方法产出条目并自验：Bray–Curtis (1957)、Shannon (1948)、PERMANOVA (Anderson 2001)、ANCOM-BC (Lin & Peddada 2020)、OPLS-DA (Trygg & Wold 2002)；
2. 样板格式自检通过后，再批量跑剩余模块；
3. 完成后输出 REPORT.md 并打印汇总数字。

## G. 禁止事项汇总

- 不抓付费墙全文、不用机构凭证；
- 不改 `backend/`、`frontend/`、`meta2banalyst-paper/`；
- 不做 git 操作；
- 不臆造 DOI——查不到就记 `no_fulltext` 并在 notes 说明。
