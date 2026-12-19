# Meta2bAnalyst 方法学文献知识库构建报告（method_kb）

执行日期：2026-12-05 ｜ 依据：`docs/zcode_method_kb_task.md`
权威模块清单：`backend/app/agent/module_registry.py::MODULE_REGISTRY`（共 **66** 个模块，只读未改动）

---

## 1. 总体结果

| 指标 | 数值 |
|---|---|
| 条目总数（method_kb.json） | **147** |
| 覆盖模块数 | **66 / 66（100%）** |
| 每模块 original 或 software 条目 ≥1 | **66 / 66 通过** |
| 条目类型分布 | original 67 / software 45 / application 35 |
| 带 DOI 条目 | 146（另 1 条 Mantel 1967 无 DOI，以 PMID 验证） |
| **DOI 验证通过率**（CrossRef 200，DataCite 兜底 1 条 arXiv） | **146/146 = 100%（≥95% 达标）** |
| 带 PMID / PMCID 条目 | 95 / 73（Europe PMC REST + PubMed esearch） |
| OA 全文 PDF 下载 | **40 条 oa_downloaded**（37 个唯一文件，3 条跨模块共享同一论文） |
| PDF 总量 / 完整性 | **147.4 MB，37/37 文件均以 `%PDF-` 开头且 >20 KB**（验收 E6 通过） |

OA 状态分布（验收标注字段）：

| oa_status | 条数 |
|---|---|
| oa_downloaded | 40 |
| oa_link_only（有 OA 链接但该网络环境下载失败） | 57 |
| paywalled_link_only（仅记录元数据，未抓取全文） | 49 |
| no_fulltext | 1（Mantel 1967，无 DOI 无全文渠道） |

合法边界执行情况：全程仅使用 CrossRef / PubMed E-utilities / Europe PMC REST / Unpaywall / DataCite / Zenodo 开放 API 与出版商公开 OA PDF 直链；未使用任何凭证或机构代理；付费墙文献只保留元数据。请求串行、同主机间隔 ≥1 s、失败最多 2 次指数退避重试。

## 2. 模块覆盖明细（每模块条目数：orig/software/app）

| 模块 | 条数 | 模块 | 条数 | 模块 | 条数 |
|---|---|---|---|---|---|
| data_validator | 1 (0/1/0) | microbiome_pcoa | 4 (2/0/2) | procrustes | 2 (1/0/1) |
| normalization | 5 (2/1/2) | microbiome_alpha | 6 (3/0/3) | mantel_test | 2 (1/0/1) |
| outlier_detection | 3 (2/0/1) | microbiome_nmds | 5 (3/0/2) | cross_site_permanova | 2 (1/0/1) |
| imputation | 3 (1/1/1) | metabolome_pca | 3 (2/0/1) | cross_omics_gbdt | 2 (1/1/0) |
| batch_correction | 4 (1/3/0) | metabolome_alpha | 2 (2/0/0) | gbdt_interaction | 1 (1/0/0) |
| power_analysis | 2 (1/0/1) | permanova | 3 (2/0/1) | cross_site_network | 1 (1/0/0) |
| tsne | 2 (0/2/0) | permanova_strata | 1 (1/0/0) | cross_site_concordance | 2 (2/0/0) |
| umap | 2 (1/0/1) | network_sparcc | 1 (0/1/0) | sparse_cca | 1 (0/1/0) |
| anosim | 2 (1/0/1) | pathway_kegg | 3 (1/2/0) | rda | 1 (1/0/0) |
| enterotype | 3 (1/0/2) | functional_prediction | 2 (0/2/0) | o2pls | 2 (1/0/1) |
| wgcna | 1 (0/1/0) | unifrac | 3 (2/1/0) | cross_correlation | 3 (2/0/1) |
| strain_analyzer | 2 (0/2/0) | source_tracking | 2 (1/1/0) | mofa | 2 (0/2/0) |
| dysbiosis_index | 1 (1/0/0) | dmi | 2 (1/0/1) | diablo | 2 (0/2/0) |
| icc_stability | 1 (1/0/0) | mefisto | 1 (0/1/0) | rgcca | 2 (1/1/0) |
| opls_da | 2 (1/1/0) | mmvec | 1 (0/1/0) | spiec_easi | 1 (0/1/0) |
| spatial_gradient | 2 (1/1/0) | causal_effect | 3 (2/0/1) | bidirectional_mediation | 3 (1/1/1) |
| rarefaction | 5 (3/1/1) | metabolite_class_enrichment | 2 (0/2/0) | metabolic_contribution | 1 (0/1/0) |
| microbiome_marker | 2 (1/0/1) | differential_prevalence | 2 (1/1/0) | maaslin3 | 5 (2/1/2) |
| metabolome_marker | 2 (1/1/0) | paired_differential_test | 2 (1/0/1) | random_forest | 2 (1/0/1) |
| aldex2 | 4 (1/1/2) | ancom_bc | 2 (1/1/0) | songbird | 1 (0/1/0) |
| taxonomy_bar | 3 (1/1/1) | heatmap | 2 (2/0/0) | upset | 2 (1/1/0) |
| volcano | 1 (0/1/0) | envfit | 1 (1/0/0) | report_generator | 1 (0/1/0) |

注：注册表中不存在的任务文件清单项（faith_pd、biplot、circos、correlogram_plot）按任务要求跳过；faith_pd 方法（Faith 1992）已收录在 unifrac 模块下。注册表实际含 66 项（比任务文件散文清单多出 network_sparcc、tsne、umap、wgcna、opls_da、power_analysis、report_generator 等，均按注册表覆盖）。

## 3. C 节基础统计方法（original + application 双条目，全部成对）

| 方法族 | original | application |
|---|---|---|
| Bray–Curtis 距离 | Bray & Curtis 1957 (10.2307/1942268) | Caporaso 2011 PNAS |
| β 多样性距离族（Jaccard/系数性质） | Jaccard 1912 + Gower & Legendre 1986 (10.1007/bf01896809) | Costello 2009 Science |
| PCoA / classical MDS | Gower 1966 | Lozupone 2007 AEM |
| NMDS | Kruskal 1964 | Buttigieg & Ramette 2014 FEMS Microbiol Ecol |
| robust PCA | Candès et al. 2011 JACM | Schloss 2026 mSystems（rAitchison PCA 评测） |
| Shannon 多样性 | Shannon 1948 | Yatsunenko 2012 Nature |
| Simpson 多样性 | Simpson 1949 | HMP Consortium 2012 Nature |
| Chao1 丰富度估计 | Colwell & Coddington 1994 Phil Trans B* | Hughes 2001 AEM |
| Wilcoxon rank-sum | Wilcoxon 1945 | Fernandes 2014（ALDEx2, CLR+秩检验） |
| Kruskal–Wallis | Kruskal & Wallis 1952 | Weiss 2017 Microbiome（非参数差异丰度基准） |
| paired Wilcoxon（signed-rank） | Wilcoxon 1945 | Dethlefsen & Relman PNAS |
| Benjamini–Hochberg FDR | Benjamini & Hochberg 1995 | Franzosa 2019 Nat Microbiol |
| Spearman/Pearson 相关 | Spearman 1904 + Pearson 1896 | Blacher 2019 Nature |
| 线性混合效应模型 | Laird & Ware 1982 | Mallick 2021（MaAsLin2 混合模型应用） |
| 广义线性模型 | Nelder & Wedderburn 1972 | Wirbel 2019 Nat Med |
| log-ratio 变换 | Aitchison 1982 | Gloor 2017 Front Microbiol |
| Bootstrap CI | Efron 1979 | Hughes 2001 AEM |
| 置换检验 | Ernst 2004 | Lozupone & Knight 2005（UniFrac 置换显著性） |

\* Chao 1984 原文（Scand J Stat 11:265–270）无注册 DOI/PMID，改用正式提出将 Chao1/Chao2 引入生物多样性估计的 Colwell & Coddington 1994，并在条目 notes 中注明。

## 4. 验收标准对照（任务 E 节）

1. `method_kb.json` 可 `json.load` 解析 — **通过**（147 条，schema 字段齐全）。
2. 每条记录 doi 或 pmid 至少其一 — **通过**（146 DOI + 1 PMID-only）；DOI 验证率 146/146 = **100%** ≥ 95%。
3. 66 模块每个 ≥1 条 original/software，覆盖率 **100%** — **通过**。
4. C 节方法全部 original+application 双条目 — **通过**（18/18 方法族成对）。
5. 汇总数字 — 见第 1、2 节；失败/放弃清单见第 5 节。
6. `pdfs/` 37 个文件全部 `%PDF-` 开头且 >20 KB（扫描 0 bad，无孤儿/缺失文件）— **通过**。

## 5. 失败/放弃清单（含原因）

**未收录条目（8 条，全部为可选 application/软件补充，不影响模块覆盖）：**

| 条目 | 原因 |
|---|---|
| vegan R 包（permstrata_vegan、envfit_vegan） | Zenodo/CrossRef 无官方可验证 DOI（检索命中的 Zenodo 记录为无关包）；两模块已由 Anderson/McArdle 与 Gower 原始文献覆盖 |
| metabolome_alpha 的应用文献 | 检索未找到可靠计算代谢物多样性指数的代表性论文（候选命中均为图表组件），放弃；模块保留 Hill 1973 + Pielou 1966 原始文献 |
| icc_stability 的应用文献 | 同上，无可靠 ICC-微生物组稳定性期刊论文命中 |
| cross_omics_gbdt / gbdt_interaction / sparse_cca / rda 的应用文献 | CrossRef 检索命中均为章节/图表/预印本噪声；模块保留 Friedman、Friedman & Popescu、Witten、van den Wollenberg 原始/软件条目 |

**特殊处理（非失败，但在阅读条目时需要知道）：**

- Mantel 1967（mantel_test 原始文献）：Cancer Res 27:209–220 无 CrossRef DOI（检索只能命中 2016 年纪念评论），按 PMID 验证收录，oa_status=no_fulltext。（2026-12-19 更正：当时记录的 PMID 6018395 是另一篇文献；Mantel 1967 的 PubMed 记录是 **PMID 6018555**，已改，见文末 v3 审计。）
- t-SNE 原始论文（van der Maaten & Hinton 2008, JMLR）无 DOI/PMID；以 Kobak & Berens 2019（Nat Commun）+ openTSNE（JOSS）作为可验证的 software 条目，notes 已注明。
- UMAP（McInnes et al. 2018）使用 DataCite DOI `10.48550/arXiv.1802.03426`（arXiv 官方 DOI，经 DataCite API 独立验证，全文自 arxiv.org 下载）。
- Jaccard 1901 原始文献（Bull Soc Vaudoise）无 DOI，采用 Jaccard 1912（New Phytologist，含 Jaccard 系数生态应用的原始可验证出处）。
- 平台自身在研论文（Zhang et al. Microbiome 2026、Gao 2026 protocol、Strain2bScan）无公开可验证 DOI，未列入条目；相关模块以已发表同方法文献支撑。
- DiPPER R 包在 CrossRef 无索引，differential_prevalence 改用 Hu & Satten 2021（Bioinformatics，LDM presence–absence 检验）作为可验证软件条目，notes 已注明。

## 6. DOI 修正记录（过程质量说明）

初稿 DOIs 中有 **19 处记忆偏差**在机检中被"CrossRef 返回标题与策展标题不符"审核捕获并逐一修正（证明仅 200 校验不足以保证指向正确论文，标题交叉核对是必要的）。代表性修正：ComBat（kxm030→kxj037）、PICRUSt1（nbt.2636→nbt.2676）、Gevers 2014（Cell→Cell Host & Microbe, chom.2014.02.005）、Pasolli（pcbi.1004778→1004977）、Hill（1934351→1934352）、Hurlbert（1934149→1934145）、DIABLO（Nat Commun 记忆→实际 Bioinformatics bty1054）、PICRUSt2（pcbi.1007729→实际 Nat Biotechnol s41587-020-0548-6）、MEFISTO（采用正式发表版 s41592-021-01343-9）、MOFA+（s13059-020-02015-1）、FEAST（s41592-019-0431-x）、MMUPHin（Genome Biology s13059-022-02753-4）、MIMOSA2（实际 Bioinformatics btac003）、Franzosa（s41564-018-0306-4）、Balances（实际 mSystems 00053-18）、Gower & Legendre（bf01894190→bf01896809）等。全部修正后以标题一致性 ≥0.55 的阈值复审通过，剩余低重合项均为同一论文的短标题/字符变体（如 XGBoost、Robust PCA?、ALDEx2 长标题）。

## 7. OA 下载与网络环境说明

- PDF 仅从返回 `200 + application/pdf` 且字节流以 `%PDF-` 开头、>20 KB 的主机获取；每条最多尝试 2 个候选链接。
- 实际成功主机（超出预检白名单）：journals.plos.org、arxiv.org、www.nature.com、academic.oup.com、microbiomejournal/genomebiology/bmcbioinformatics.biomedcentral.com、www.frontiersin.org、link.springer.com、jstatsoft.org、projecteuclid.org、escholarship.org 等出版社与机构知识库。
- 维持拒绝列表（按 2026-11-29 egress 测试结论）：europepmc.org（网络层 403）、pmc.ncbi.nlm.nih.gov（reCAPTCHA）、www.biorxiv.org（WAF 429）、www.medrxiv.org、www.ebi.ac.uk PDF 端点。
- 57 条 oa_link_only 的主要情形：OA 副本仅存在于被阻断主机（PMC/bioRxiv 镜像）、或出版商 OA 页面未提供直链 PDF、或返回 HTML 登录页；均保留 Unpaywall/EPMC 元数据链接供人工获取。
- CrossRef API 在本机偶发对真实 DOI 返回 404（重试后恢复）与个别镜像延迟；本任务以 DOI+标题双校验 + OpenAlex 抽查交叉确认，最终元数据可信。

## 8. 产出物清单

- `docs/method_kb/method_kb.json` — 147 条结构化条目（schema 见任务 D 节）
- `docs/method_kb/pdfs/` — 37 个 OA 全文 PDF（147.4 MB，命名 `<doi_safe>.pdf`）
- `docs/method_kb/REPORT.md` — 本报告
- `docs/method_kb/tools/curated_entries.json` — 人工策展底稿（含检索提示）
- `docs/method_kb/tools/build_kb.py` — 验证/富集/下载流水线（可重复运行，带 cache）
- `docs/method_kb/tools/{cache.json, overrides.json, failures.json, stats.json, report_data.py, full_run*.log}` — 过程工件

主会话可直接 `git add docs/method_kb/`（本任务未执行任何 git 操作；未改动 backend/、frontend/、meta2banalyst-paper/）。


---

## v2 supplement (2026-12-05 evening) — HMP/EMP team priority additions

Per user directive, 16S/shotgun methodology papers from the Rob Knight, Curtis
Huttenhower and Eric Alm labs plus HMP/EMP consortium leaders/collaborators were
prioritized. **14 new verified entries** (147 -> 161 total; module coverage stays
66/66 = 100%):

- Knight-lab/EMP: EMP catalogue (Nature 2017, 10.1038/nature24621), Deblur
  (mSystems 2017), EMPeror (GigaScience 2013), supervised-classification
  founding paper (Knights FEMS Microbiol Rev 2011), Moving Pictures
  (Genome Biol 2011), Greengenes (AEM 2006, Hugenholtz lineage)
- Huttenhower/Segata (bioBakery lineage): HUMAnN (Nat Methods 2018), MetaPhlAn
  (Nat Methods 2012), LEfSe (Genome Biol 2011), MinPath (PLoS Comput Biol 2009),
  ShortBRED (PLoS Comput Biol 2015), curatedMetagenomicData (Cell 2019)
- HMP consortia: iHMP (Nature 2019)
- Collaborator ecosystem: DADA2 (Nat Methods 2016, Holmes lab — QIIME2 default)

Notes:
- Curator-side DOI errors were caught by the verification gate (wrong DOIs from
  memory for EMP/HUMAnN/ShortBRED/EMPeror/Knights and two paraphrased titles
  were rejected on first pass and re-curated via CrossRef bibliographic search;
  the existing KB entry for PICRUSt original 10.1038/nbt.2676 was re-confirmed
  correct against CrossRef).
- Duplicate guards (lowercase-DOI + normalized-title similarity >= 0.9) blocked
  re-adding StrainPhlAn and SPIEC-EASI, which were already present with
  verified DOIs.
- Entry modules remapped where a task-file category name ('preprocessing') was
  mistakenly used as a module id (Deblur/DADA2 -> data_validator).

**Acceptance recheck (E1-E6)**: json.load OK; 161 entries; every entry has doi
or pmid; DOI verification 160/160; module coverage 66/66; C-section
pairs unchanged; PDF integrity: 40 files, 0 bad.


## v2 PDF repair result

Second pass retried all oa_link_only entries against every candidate URL
(EuropePMC styles + Unpaywall locations) instead of the first-match-only logic.
**6 additional PDFs downloaded**: iHMP (nature.com), EMP catalogue (nature.com,
11.6MB), LEfSe + Moving Pictures (genomebiology.biomedcentral.com), MinPath +
ShortBRED (journals.plos.org). Totals now: **46 PDFs / 182MB,
0 bad files**; oa_status: {'oa_link_only': 64, 'oa_downloaded': 46, 'paywalled_link_only': 50, 'no_fulltext': 1}. academic.oup.com and cell.com article-pdf
paths returned 403 on plain GETs (bot-gated) — those remain oa_link_only.


## v3 protocol-round additions and audit (2026-12-19)

Scope: the multi-omics protocol round (Muller, Bamberger & Borenstein, Nat.
Microbiol 2026) raised the registry from 66 to **80 modules**. `tools/merge_protocol.py`
(+ `tools/protocol_additions.json`, log in `tools/merge_protocol_run.log`) added
**50 entries** with the same pipeline as `merge_hmp_emp.py`: CrossRef verify
(title similarity, year ±1, author team present; DataCite + arXiv API for the
one arXiv DOI) → PubMed esearch by DOI → Europe PMC PMCID → Unpaywall → PDF
attempt from friendly hosts only (≤ 2 candidate links). Dedupe key is
(module, lowercase DOI), so one paper can sit under several modules with
module-specific notes.

- **14 modules gained their first entries**: sample_linkage, omics_qc,
  layer_association, partial_mantel, adjusted_association, halla, melonnpan,
  mimenet, integration_strategy, snf, icluster, knowledge_linked_association,
  validation_plan, spls. Further entries: mixOmics under spls; the CLR
  zero-handling paper (Martín-Fernández 2003) under microbiome_marker.
- **The review itself (10.1038/s41564-026-02328-0) is filed under the 25
  modules its method table maps to the platform** (o2pls and icc_stability
  are in that table but are not named in the review, so they get no entry).
  Each of the 25 notes carries a statement checked against the review's text
  with the review's reference number, plus the attribution rule: the review
  organises methods by research question and defines no step-wise protocol;
  the eight-step order comes from a reading guide to it.
- Application references were taken from the review's own citations where it
  gives one (iHMP for "which omic associates with the phenotype"; the 5-ASA
  variance decomposition; host variables and drugs as confounders; the
  integration-strategy taxonomy; the SNF and iCluster application papers).
- iCluster+ and iClusterBayes are recorded as *not implemented* (the notes say
  so); the iClusterBayes entry keeps the issue year 2018 and notes the 2017
  online date.

Totals after the merge: **211 entries / 80 modules (= every registry module)**;
types original 79 / software 56 / application 76; DOI 210 (167 unique), all
`doi_verified`; PMID 155; PMCID 103; oa_status oa_downloaded 55 (49 unique
files, 211.3 MB, all start with `%PDF-` and exceed 20 KB) / oa_link_only 75 /
paywalled_link_only 80 / no_fulltext 1. Stored OA PDFs are not always the
publisher's version: the v1 cache shows five journal papers taken from arxiv.org
(besides UMAP, whose DOI is the arXiv one; file names still follow the entry
DOI) and several author-manuscript or repository copies, and the v3
Cooperative learning PDF is the arXiv version too; every arXiv copy of a
journal paper is now labelled in its entry's notes. A content check
with `pdftotext` found the entry's title words on the first two pages of all
49 stored files. The review itself is paywalled: metadata only, as for every
paywalled paper.

**Audit of the whole file (same day).** Every DOI was looked up again at
CrossRef/DataCite (210 entries: title similarity ≥ 0.6 and year within ±1,
**0 mismatches**); every PMID was compared with its PubMed record title and
every PMCID with its Europe PMC record (title + PMID). The audit found **three
wrong PMIDs, two of them from the 2026-12-05 build**, and they were corrected:

| module | paper | was | now | note |
|---|---|---|---|---|
| mantel_test | Mantel 1967 | PMID 6018395 | PMID **6018555** | 6018395 is "Growth in children with congenital heart disease" (J Pediatr 1967); the line in §1 above was corrected too, as were `tools/overrides.json` and `tools/curated_entries.json` |
| cross_omics_gbdt | XGBoost (KDD 2016) | PMID 37350911, PMC10283085 | none | those belong to an unrelated AMIA 2023 paper; the KDD paper is not indexed in PubMed (its stored PDF is the right paper, the arXiv version) |
| partial_mantel | Smouse 1986 | PMID 39721027 | none | a DOI search can return an unrelated record; the merge script now keeps a PMID only when the PubMed title matches |

Coverage caveat: six protocol-step modules have application entries only, no
original or software paper, because no single canonical method paper exists
for them (omics_qc, sample_linkage, layer_association, adjusted_association,
integration_strategy, validation_plan). The v1 rule "≥1 original/software
entry per module" therefore holds for 74 of 80 modules.
