# 样例数据上的模块矩阵与接口检查（2026-12-29）

一次性容器里用**提交快照**运行（`git archive` 出的代码树，只读挂载；工作树边改边跑时子进程会读到写了一半的文件）；会话通过真实的上传接口建立（上传页的两个示例管线按页面实际发送的文件类型：`microbiome` / `metadata` / `function`）；每格按生产执行器运行（先 `data_validator`，再目标模块），子进程各自独立，单格 15 分钟上限。9 个数据集 × 80 个 Agent 模块共 720 格；记录于提交 `af2b053`（其中 `enterotype` 的 9 格在提交 `d275bdf` 上重跑后并入；MetaCardis 容器在空载机器上运行过两遍，第一遍与五个矩阵容器、后端套件和浏览器套件同时运行，`melonnpan` 超时、`mmvec` 在时间预算处停下；第二遍即本记录，78 格与第一遍逐位相同）。

与上一份记录（提交 `2fa30d0` 所带的、取自 `1bb3a27` 的记录）相比，705 格的状态、说明文字、参数与结果逐位相同（不计耗时）；不同之处共 15 格，各有来源：`metabolome` 的 `omics_qc` 由完成变为拒绝（执行器现在拒绝步骤点名而会话没有的元数据列——这里是把示范队列的 `Plaque` 映射到了只有 `Group` / `Visit` 等列的会话上——此前该模块悄悄丢掉这一列继续运行）；`crc-shotgun` 的 `batch_correction` 与 `causal_effect` 两格的拒绝说明换成执行器的那一句；`sparse_cca` 的 5 个完成格结果改变（模块改为 PMA 的 `CCA` 的 NumPy 实现，与 R 包逐项相同，见 CHANGELOG）；`enterotype` 的 7 个完成格结果改变（解释方差改为按全部正特征值之和计算——此前两个保留轴恒为 100%——由对完成格的第二次盲读发现，见 CHANGELOG）。本记录没有崩溃或超时的格。同软件整表复跑对照（提交 `d275bdf`，第一套映射原样不动）：720 格的状态、参数、说明原文与每项统计量逐位相同，只有运行秒数不同（`melonnpan`、`mimenet` 8 格的 `runtime_seconds`）。

三套公开数据上拒绝的原因主要是：单层会话上的两层模块（CRC 切片只有宏基因组），以及需要受试者 / 时间 / 身体部位列的模块在横断面或单部位切片上拒绝。MetaCardis 的代谢表是平移到非负的 log 值，距离类模块在其上能完成，但 Bray-Curtis、加权 UniFrac 会把这些值当丰度算——校验器现在对这类既非计数也非比例的表给出警告并建议 Euclidean 或 Aitchison 距离。

2026-12-28 逐条读拒绝与完成说明时发现并已修复的缺陷（提交 42a1c58 … 2c27487，各带测试）：`cross_site_permanova` 的位点解释力少算 1/n、饱和模型除零、置换方案与 vegan::adonis2 不一致（现有与 adonis2 逐项相同的等价测试）；`diablo` / `spls` 的 R 引擎在近零方差特征上报错（现拟合前移除）；`rarefaction` 把百分数表当计数表（现按尺度分流并说明）；四个协变量模块对会话没有的列悄悄丢列（现拒绝并点名）；`metabolome_marker` 对数值分组列的参考水平找不到（现为字符串）。2026-12-29 对已完成格的两次盲读（一次读 Multi-omics 的 74 格，一次读九个数据集分层抽样的 90 格）发现并已修复一处：`enterotype` 的解释方差按保留轴自身之和计算。

复现：`python scripts/sample_data_module_matrix.py drive --sample-data <sample_data> --work <dir> --out <dir> --examples-dir <backend/examples>`（容器内，环境变量见脚本头部）与 `python scripts/sample_data_endpoint_check.py --work <dir> --out <dir>/endpoints.json`。

## 每个数据集的结果

| 数据集 | complete | error（给出说明） | 其他 |
|---|---|---|---|
| Microbiome（Huang 2021：45 属 × 261 样本） | 43 | 37 | — |
| Metabolome（1125 代谢物 × 261 样本） | 23 | 57 | — |
| Multi-omics（二者 + 19 列元数据） | 74 | 6 | — |
| Multi-site（唾液 + 尿液 GTDB 5186 物种 × 101 + 唾液代谢组两张表合并） | 67 | 13 | — |
| HMP2/IBDMDB 公开切片（578 物种 × 106 + 2000 代谢物特征 × 106；CD 50 / UC 30 / nonIBD 26） | 64 | 16 | — |
| MetaCardis 公开切片（729 物种 × 843 + 1212 命名血清代谢物 × 843；HC / MMC / UMCC / IHD） | 65 | 15 | — |
| Thomas 2019 公开切片（241 物种 × 193 宏基因组；CRC / 对照） | 34 | 46 | — |
| 上传页 2bRAD-M 示例（100 物种 × 30 + KO 表 50 × 30 + 元数据） | 67 | 13 | — |
| 上传页 HUMAnN3 示例（通路丰度 15 × 20 + 元数据） | 22 | 58 | — |
| **合计（720 格）** | 459 | 261 | — |

## 未完成的格，及原因

没有一格是崩溃或超时。下面每一格都返回了一句可据以行动的说明（原文见 `matrix.json` 的 `error` 字段）。

| 数据集 | 模块 | 原因（摘要） |
|---|---|---|
| 2brad-m-example | `cross_site_network` | cross_site_network compares body sites, and nothing in this session's metadata names the body site (looked for a column called Site, body_site, locati… |
| 2brad-m-example | `cross_site_permanova` | cross_site_permanova compares body sites, and nothing in this session's metadata names the body site (looked for a column called Site, body_site, loca… |
| 2brad-m-example | `dmi` | dmi needs a metadata column naming the individual each sample comes from, so that within- and between-subject distances can be compared (pass subject_… |
| 2brad-m-example | `functional_prediction` | functional_prediction is not available as a prediction: its KO reference is a small hand-written table for a few gut genera, not the PICRUSt2 referenc… |
| 2brad-m-example | `icc_stability` | icc_stability needs a metadata column naming the individual each sample comes from, so that repeated samples can be compared within a subject (pass su… |
| 2brad-m-example | `knowledge_linked_association` | no prior-knowledge links were supplied. This platform ships no biochemical database, so nothing can be matched without them: pass `links` as a list of… |
| 2brad-m-example | `mefisto` | mefisto needs a metadata column with the timepoint of each sample, so that a temporal factor can be fitted (pass time_column); no time_column was give… |
| 2brad-m-example | `paired_differential_test` | paired_differential_test needs a metadata column naming the individual each sample comes from, so that samples can be paired across the two conditions… |
| 2brad-m-example | `pathway_kegg` | KEGG REST request failed (https://rest.kegg.jp/link/pathway/ko): <urlopen error [Errno -3] Temporary failure in name resolution>. Pathway enrichment n… |
| 2brad-m-example | `source_tracking` | source_tracking returned an error: source tracking needs to know which samples are sources and which are sinks: the metadata has no column 'source_typ… |
| 2brad-m-example | `spatial_gradient` | spatial_gradient needs a metadata column naming the body site each sample comes from, so that community differences can be related to the distances be… |
| 2brad-m-example | `strain_analyzer` | strain_analyzer needs a Strain2bScan strain table (one row per strain x sample with species, ANI and coverage columns; upload it with file type 'strai… |
| 2brad-m-example | `unifrac` | unifrac is not available as a phylogenetic distance: it needs a tree, and no phylogeny is attached to this session -- the module would simulate one fr… |
| crc-shotgun | `adjusted_association` | adjusted_association needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `batch_correction` | metadata column 'Gender' not found; the session's metadata holds: Group |
| crc-shotgun | `bidirectional_mediation` | bidirectional_mediation needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `causal_effect` | metadata column 'Age', 'Gender' not found; the session's metadata holds: Group |
| crc-shotgun | `cross_correlation` | cross_correlation needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `cross_omics_gbdt` | cross_omics_gbdt needs a target omics (metabolome) table |
| crc-shotgun | `cross_site_concordance` | cross_site_concordance compares layers (body sites, or the microbiome and the metabolome) and this session has 1 (microbiome). Name the body-site colu… |
| crc-shotgun | `cross_site_network` | cross_site_network needs a target omics (metabolome) table |
| crc-shotgun | `cross_site_permanova` | cross_site_permanova needs a target omics (metabolome) table |
| crc-shotgun | `diablo` | diablo needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `dmi` | dmi needs a metadata column naming the individual each sample comes from, so that within- and between-subject distances can be compared (pass subject_… |
| crc-shotgun | `functional_prediction` | functional_prediction is not available as a prediction: its KO reference is a small hand-written table for a few gut genera, not the PICRUSt2 referenc… |
| crc-shotgun | `gbdt_interaction` | gbdt_interaction needs a target omics (metabolome) table, or params.target_column for a metadata target |
| crc-shotgun | `halla` | halla needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `icc_stability` | icc_stability needs a metadata column naming the individual each sample comes from, so that repeated samples can be compared within a subject (pass su… |
| crc-shotgun | `icluster` | icluster needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `integration_strategy` | integration_strategy needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `knowledge_linked_association` | knowledge_linked_association needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `layer_association` | layer_association needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `mantel_test` | mantel_test needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `mefisto` | mefisto needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `melonnpan` | melonnpan needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `metabolite_class_enrichment` | metabolite_class_enrichment needs a metabolome table; this session has only a microbiome table |
| crc-shotgun | `metabolome_alpha` | metabolome_alpha needs a metabolome table; this session has only a microbiome table |
| crc-shotgun | `metabolome_marker` | metabolome_marker needs a metabolome table; this session has only a microbiome table |
| crc-shotgun | `metabolome_pca` | metabolome_pca needs a metabolome table; this session has only a microbiome table |
| crc-shotgun | `mimenet` | mimenet needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `mmvec` | mmvec needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `mofa` | mofa needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `o2pls` | o2pls needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `opls_da` | opls_da needs a metabolome table; this session has only a microbiome table |
| crc-shotgun | `paired_differential_test` | paired_differential_test needs a metadata column naming the individual each sample comes from, so that samples can be paired across the two conditions… |
| crc-shotgun | `partial_mantel` | partial_mantel needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `pathway_kegg` | pathway_kegg needs a KO-indexed functional table, but only 0 of 241 features look like KOs (K#####); e.g. s__Absiella_dolichum, s__Acidaminococcus_int… |
| crc-shotgun | `power_analysis` | power_analysis: pilot target column 'Age' not found (available: ['Group']) |
| crc-shotgun | `procrustes` | procrustes needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `rarefaction` | rarefaction needs count data, but this table holds relative abundances (non-integer values; sample totals between 5.2 and 100.0). Upload the count tab… |
| crc-shotgun | `rda` | rda needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `rgcca` | rgcca needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `snf` | snf needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `source_tracking` | source_tracking returned an error: source tracking needs to know which samples are sources and which are sinks: the metadata has no column 'source_typ… |
| crc-shotgun | `sparse_cca` | sparse_cca needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `spatial_gradient` | spatial_gradient needs a metadata column naming the body site each sample comes from, so that community differences can be related to the distances be… |
| crc-shotgun | `spls` | spls needs both omics layers; this session has only a microbiome table |
| crc-shotgun | `strain_analyzer` | strain_analyzer needs a Strain2bScan strain table (one row per strain x sample with species, ANI and coverage columns; upload it with file type 'strai… |
| crc-shotgun | `unifrac` | unifrac is not available as a phylogenetic distance: it needs a tree, and no phylogeny is attached to this session -- the module would simulate one fr… |
| hmp2-ibd-multi-omics | `causal_effect` | This solver needs samples of at least 2 classes in the data, but the data contains only one class: 1 |
| hmp2-ibd-multi-omics | `dmi` | dmi needs a metadata column naming the individual each sample comes from, so that within- and between-subject distances can be compared (pass subject_… |
| hmp2-ibd-multi-omics | `dysbiosis_index` | screen found increased=0, depleted=18 features at p<0.05; MD-index needs both sets — loosen pvalue_threshold or check group separation |
| hmp2-ibd-multi-omics | `functional_prediction` | functional_prediction is not available as a prediction: its KO reference is a small hand-written table for a few gut genera, not the PICRUSt2 referenc… |
| hmp2-ibd-multi-omics | `gbdt_interaction` | gbdt_interaction crosses site 'Cedars-Sinai' with site 'Cincinnati' at subject level, but only 0 subject(s) have samples from both sites and the targe… |
| hmp2-ibd-multi-omics | `icc_stability` | icc_stability needs a metadata column naming the individual each sample comes from, so that repeated samples can be compared within a subject (pass su… |
| hmp2-ibd-multi-omics | `knowledge_linked_association` | no prior-knowledge links were supplied. This platform ships no biochemical database, so nothing can be matched without them: pass `links` as a list of… |
| hmp2-ibd-multi-omics | `mefisto` | mefisto needs a metadata column with the timepoint of each sample, so that a temporal factor can be fitted (pass time_column); no time_column was give… |
| hmp2-ibd-multi-omics | `metabolite_class_enrichment` | too few classifiable metabolites for enrichment (0 significant / 0 background mapped); provide an annotation mapping or use HMDB-style identifiers |
| hmp2-ibd-multi-omics | `paired_differential_test` | paired_differential_test needs a metadata column naming the individual each sample comes from, so that samples can be paired across the two conditions… |
| hmp2-ibd-multi-omics | `pathway_kegg` | pathway_kegg needs a KO-indexed functional table, but only 0 of 578 features look like KOs (K#####); e.g. k__Archaea\|p__Euryarchaeota\|c__Methanobact… |
| hmp2-ibd-multi-omics | `rarefaction` | rarefaction needs count data, but this table holds relative abundances (non-integer values; sample totals between 100.0 and 100.0). Upload the count t… |
| hmp2-ibd-multi-omics | `source_tracking` | source_tracking returned an error: source tracking needs to know which samples are sources and which are sinks: the metadata has no column 'source_typ… |
| hmp2-ibd-multi-omics | `spatial_gradient` | spatial_gradient needs a metadata column naming the body site each sample comes from, so that community differences can be related to the distances be… |
| hmp2-ibd-multi-omics | `strain_analyzer` | strain_analyzer needs a Strain2bScan strain table (one row per strain x sample with species, ANI and coverage columns; upload it with file type 'strai… |
| hmp2-ibd-multi-omics | `unifrac` | unifrac is not available as a phylogenetic distance: it needs a tree, and no phylogeny is attached to this session -- the module would simulate one fr… |
| humann3-page-example | `adjusted_association` | adjusted_association needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `aldex2` | aldex2 needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `ancom_bc` | ancom_bc needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `anosim` | anosim needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `bidirectional_mediation` | bidirectional_mediation needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `causal_effect` | outcome_column 'Bleeding' is not numeric (values such as Yes, No): the causal effect is a difference in the mean of a numeric outcome between treatmen… |
| humann3-page-example | `cross_correlation` | cross_correlation needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `cross_omics_gbdt` | cross_omics_gbdt needs a target omics (metabolome) table |
| humann3-page-example | `cross_site_concordance` | cross_site_concordance compares groups of participants, and 'Bleeding' takes different values within 2 of 10 participants (e.g. Subject P04: No, Yes):… |
| humann3-page-example | `cross_site_network` | cross_site_network needs a target omics (metabolome) table |
| humann3-page-example | `cross_site_permanova` | cross_site_permanova needs a target omics (metabolome) table |
| humann3-page-example | `diablo` | diablo needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `dmi` | dmi needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `dysbiosis_index` | dysbiosis_index needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `enterotype` | enterotype needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `functional_prediction` | functional_prediction needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `gbdt_interaction` | gbdt_interaction needs a target omics (metabolome) table, or params.target_column for a metadata target |
| humann3-page-example | `halla` | halla needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `heatmap` | heatmap needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `icc_stability` | icc_stability needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `icluster` | icluster needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `integration_strategy` | integration_strategy needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `knowledge_linked_association` | knowledge_linked_association needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `layer_association` | layer_association needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `maaslin3` | maaslin3 needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `mantel_test` | mantel_test needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `mefisto` | mefisto needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `melonnpan` | melonnpan needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `metabolic_contribution` | metabolic_contribution needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `microbiome_alpha` | microbiome_alpha needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `microbiome_marker` | microbiome_marker needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `microbiome_nmds` | microbiome_nmds needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `microbiome_pcoa` | microbiome_pcoa needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `mimenet` | mimenet needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `mmvec` | mmvec needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `mofa` | mofa needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `network_sparcc` | network_sparcc needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `o2pls` | o2pls needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `paired_differential_test` | paired_differential_test needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `partial_mantel` | partial_mantel needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `pathway_kegg` | pathway_kegg needs a KO-indexed functional table, but this table's rows are pathway ids (MetaCyc), e.g. UNMAPPED, UNINTEGRATED, GLYCOLYSIS, PENTOSE_PH… |
| humann3-page-example | `power_analysis` | power_analysis: pilot target column 'Bleeding' is not numeric (values such as Yes, No); the pilot effect size is a difference in means. Pass a numeric… |
| humann3-page-example | `procrustes` | procrustes needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `random_forest` | random_forest needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `rarefaction` | rarefaction needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `rda` | rda needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `rgcca` | rgcca needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `snf` | snf needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `songbird` | songbird needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `source_tracking` | source_tracking needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `sparse_cca` | sparse_cca needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `spatial_gradient` | spatial_gradient needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `spiec_easi` | spiec_easi needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `spls` | spls needs both omics layers; this session has only a functional (pathway) table |
| humann3-page-example | `strain_analyzer` | strain_analyzer needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `taxonomy_bar` | taxonomy_bar needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `unifrac` | unifrac needs a microbiome table; this session has only a functional (pathway) table |
| humann3-page-example | `upset` | upset needs a microbiome table; this session has only a functional (pathway) table |
| metabolome | `adjusted_association` | adjusted_association needs both omics layers; this session has only a metabolome table |
| metabolome | `aldex2` | aldex2 needs a microbiome table; this session has only a metabolome table |
| metabolome | `ancom_bc` | ancom_bc needs a microbiome table; this session has only a metabolome table |
| metabolome | `anosim` | anosim needs a microbiome table; this session has only a metabolome table |
| metabolome | `bidirectional_mediation` | bidirectional_mediation needs both omics layers; this session has only a metabolome table |
| metabolome | `cross_correlation` | cross_correlation needs both omics layers; this session has only a metabolome table |
| metabolome | `cross_omics_gbdt` | cross_omics_gbdt needs a target omics (metabolome) table |
| metabolome | `cross_site_concordance` | cross_site_concordance compares layers (body sites, or the microbiome and the metabolome) and this session has 1 (metabolome). Name the body-site colu… |
| metabolome | `cross_site_network` | cross_site_network needs a target omics (metabolome) table |
| metabolome | `cross_site_permanova` | cross_site_permanova needs a target omics (metabolome) table |
| metabolome | `diablo` | diablo needs both omics layers; this session has only a metabolome table |
| metabolome | `dmi` | dmi needs a microbiome table; this session has only a metabolome table |
| metabolome | `dysbiosis_index` | dysbiosis_index needs a microbiome table; this session has only a metabolome table |
| metabolome | `enterotype` | enterotype needs a microbiome table; this session has only a metabolome table |
| metabolome | `functional_prediction` | functional_prediction needs a microbiome table; this session has only a metabolome table |
| metabolome | `gbdt_interaction` | gbdt_interaction with target_column needs a second feature layer (metabolome table) |
| metabolome | `halla` | halla needs both omics layers; this session has only a metabolome table |
| metabolome | `heatmap` | heatmap needs a microbiome table; this session has only a metabolome table |
| metabolome | `icc_stability` | icc_stability needs a microbiome table; this session has only a metabolome table |
| metabolome | `icluster` | icluster needs both omics layers; this session has only a metabolome table |
| metabolome | `integration_strategy` | integration_strategy needs both omics layers; this session has only a metabolome table |
| metabolome | `knowledge_linked_association` | knowledge_linked_association needs both omics layers; this session has only a metabolome table |
| metabolome | `layer_association` | layer_association needs both omics layers; this session has only a metabolome table |
| metabolome | `maaslin3` | maaslin3 needs a microbiome table; this session has only a metabolome table |
| metabolome | `mantel_test` | mantel_test needs both omics layers; this session has only a metabolome table |
| metabolome | `mefisto` | mefisto needs both omics layers; this session has only a metabolome table |
| metabolome | `melonnpan` | melonnpan needs both omics layers; this session has only a metabolome table |
| metabolome | `metabolic_contribution` | metabolic_contribution needs a microbiome table; this session has only a metabolome table |
| metabolome | `microbiome_alpha` | microbiome_alpha needs a microbiome table; this session has only a metabolome table |
| metabolome | `microbiome_marker` | microbiome_marker needs a microbiome table; this session has only a metabolome table |
| metabolome | `microbiome_nmds` | microbiome_nmds needs a microbiome table; this session has only a metabolome table |
| metabolome | `microbiome_pcoa` | microbiome_pcoa needs a microbiome table; this session has only a metabolome table |
| metabolome | `mimenet` | mimenet needs both omics layers; this session has only a metabolome table |
| metabolome | `mmvec` | mmvec needs both omics layers; this session has only a metabolome table |
| metabolome | `mofa` | mofa needs both omics layers; this session has only a metabolome table |
| metabolome | `network_sparcc` | network_sparcc needs a microbiome table; this session has only a metabolome table |
| metabolome | `o2pls` | o2pls needs both omics layers; this session has only a metabolome table |
| metabolome | `omics_qc` | metadata column 'Plaque' not found; the session's metadata holds: Group, Visit, Host_ID, Timepoint, Bleeding, Mazza, Halimeter, Age, Gender, Smoking, … |
| metabolome | `paired_differential_test` | paired_differential_test needs a microbiome table; this session has only a metabolome table |
| metabolome | `partial_mantel` | partial_mantel needs both omics layers; this session has only a metabolome table |
| metabolome | `pathway_kegg` | pathway_kegg needs a KO-indexed functional table, but only 0 of 1125 features look like KOs (K#####); e.g. Pantothenic.Acid_TSQ, Xanthine_neg, X2.keto… |
| metabolome | `procrustes` | procrustes needs both omics layers; this session has only a metabolome table |
| metabolome | `random_forest` | random_forest needs a microbiome table; this session has only a metabolome table |
| metabolome | `rarefaction` | rarefaction needs a microbiome table; this session has only a metabolome table |
| metabolome | `rda` | rda needs both omics layers; this session has only a metabolome table |
| metabolome | `rgcca` | rgcca needs both omics layers; this session has only a metabolome table |
| metabolome | `snf` | snf needs both omics layers; this session has only a metabolome table |
| metabolome | `songbird` | songbird needs a microbiome table; this session has only a metabolome table |
| metabolome | `source_tracking` | source_tracking needs a microbiome table; this session has only a metabolome table |
| metabolome | `sparse_cca` | sparse_cca needs both omics layers; this session has only a metabolome table |
| metabolome | `spatial_gradient` | spatial_gradient needs a microbiome table; this session has only a metabolome table |
| metabolome | `spiec_easi` | spiec_easi needs a microbiome table; this session has only a metabolome table |
| metabolome | `spls` | spls needs both omics layers; this session has only a metabolome table |
| metabolome | `strain_analyzer` | strain_analyzer needs a microbiome table; this session has only a metabolome table |
| metabolome | `taxonomy_bar` | taxonomy_bar needs a microbiome table; this session has only a metabolome table |
| metabolome | `unifrac` | unifrac needs a microbiome table; this session has only a metabolome table |
| metabolome | `upset` | upset needs a microbiome table; this session has only a metabolome table |
| metacardis-cardiometabolic | `cross_site_network` | cross_site_network compares body sites, and nothing in this session's metadata names the body site (looked for a column called Site, body_site, locati… |
| metacardis-cardiometabolic | `cross_site_permanova` | cross_site_permanova compares body sites, and nothing in this session's metadata names the body site (looked for a column called Site, body_site, loca… |
| metacardis-cardiometabolic | `dmi` | dmi needs a metadata column naming the individual each sample comes from, so that within- and between-subject distances can be compared (pass subject_… |
| metacardis-cardiometabolic | `functional_prediction` | functional_prediction is not available as a prediction: its KO reference is a small hand-written table for a few gut genera, not the PICRUSt2 referenc… |
| metacardis-cardiometabolic | `gbdt_interaction` | gbdt_interaction needs >= 2 body sites to cross, found ['all'] in site_column None; or pass params.target_column. A session uploaded as one table per … |
| metacardis-cardiometabolic | `icc_stability` | icc_stability needs a metadata column naming the individual each sample comes from, so that repeated samples can be compared within a subject (pass su… |
| metacardis-cardiometabolic | `knowledge_linked_association` | no prior-knowledge links were supplied. This platform ships no biochemical database, so nothing can be matched without them: pass `links` as a list of… |
| metacardis-cardiometabolic | `mefisto` | mefisto needs a metadata column with the timepoint of each sample, so that a temporal factor can be fitted (pass time_column); no time_column was give… |
| metacardis-cardiometabolic | `paired_differential_test` | paired_differential_test needs a metadata column naming the individual each sample comes from, so that samples can be paired across the two conditions… |
| metacardis-cardiometabolic | `pathway_kegg` | pathway_kegg needs a KO-indexed functional table, but only 0 of 729 features look like KOs (K#####); e.g. Blastocystis.sp..subtype.3_CAG00002, Clostri… |
| metacardis-cardiometabolic | `rarefaction` | rarefaction needs count data, but this table holds relative abundances (non-integer values; sample totals between 100.0 and 100.0). Upload the count t… |
| metacardis-cardiometabolic | `source_tracking` | source_tracking returned an error: source tracking needs to know which samples are sources and which are sinks: the metadata has no column 'source_typ… |
| metacardis-cardiometabolic | `spatial_gradient` | spatial_gradient needs a metadata column naming the body site each sample comes from, so that community differences can be related to the distances be… |
| metacardis-cardiometabolic | `strain_analyzer` | strain_analyzer needs a Strain2bScan strain table (one row per strain x sample with species, ANI and coverage columns; upload it with file type 'strai… |
| metacardis-cardiometabolic | `unifrac` | unifrac is not available as a phylogenetic distance: it needs a tree, and no phylogeny is attached to this session -- the module would simulate one fr… |
| microbiome | `adjusted_association` | adjusted_association needs both omics layers; this session has only a microbiome table |
| microbiome | `bidirectional_mediation` | bidirectional_mediation needs both omics layers; this session has only a microbiome table |
| microbiome | `cross_correlation` | cross_correlation needs both omics layers; this session has only a microbiome table |
| microbiome | `cross_omics_gbdt` | cross_omics_gbdt needs a target omics (metabolome) table |
| microbiome | `cross_site_network` | cross_site_network needs a target omics (metabolome) table |
| microbiome | `cross_site_permanova` | cross_site_permanova needs a target omics (metabolome) table |
| microbiome | `diablo` | diablo needs both omics layers; this session has only a microbiome table |
| microbiome | `functional_prediction` | functional_prediction is not available as a prediction: its KO reference is a small hand-written table for a few gut genera, not the PICRUSt2 referenc… |
| microbiome | `gbdt_interaction` | gbdt_interaction with target_column needs a second feature layer (metabolome table) |
| microbiome | `halla` | halla needs both omics layers; this session has only a microbiome table |
| microbiome | `icluster` | icluster needs both omics layers; this session has only a microbiome table |
| microbiome | `integration_strategy` | integration_strategy needs both omics layers; this session has only a microbiome table |
| microbiome | `knowledge_linked_association` | knowledge_linked_association needs both omics layers; this session has only a microbiome table |
| microbiome | `layer_association` | layer_association needs both omics layers; this session has only a microbiome table |
| microbiome | `mantel_test` | mantel_test needs both omics layers; this session has only a microbiome table |
| microbiome | `mefisto` | mefisto needs both omics layers; this session has only a microbiome table |
| microbiome | `melonnpan` | melonnpan needs both omics layers; this session has only a microbiome table |
| microbiome | `metabolite_class_enrichment` | metabolite_class_enrichment needs a metabolome table; this session has only a microbiome table |
| microbiome | `metabolome_alpha` | metabolome_alpha needs a metabolome table; this session has only a microbiome table |
| microbiome | `metabolome_marker` | metabolome_marker needs a metabolome table; this session has only a microbiome table |
| microbiome | `metabolome_pca` | metabolome_pca needs a metabolome table; this session has only a microbiome table |
| microbiome | `mimenet` | mimenet needs both omics layers; this session has only a microbiome table |
| microbiome | `mmvec` | mmvec needs both omics layers; this session has only a microbiome table |
| microbiome | `mofa` | mofa needs both omics layers; this session has only a microbiome table |
| microbiome | `o2pls` | o2pls needs both omics layers; this session has only a microbiome table |
| microbiome | `opls_da` | opls_da needs a metabolome table; this session has only a microbiome table |
| microbiome | `partial_mantel` | partial_mantel needs both omics layers; this session has only a microbiome table |
| microbiome | `pathway_kegg` | pathway_kegg needs a KO-indexed functional table, but only 0 of 45 features look like KOs (K#####); e.g. Vei_Selenomonas., Lep_Leptotrichia., Pre_Prev… |
| microbiome | `procrustes` | procrustes needs both omics layers; this session has only a microbiome table |
| microbiome | `rda` | rda needs both omics layers; this session has only a microbiome table |
| microbiome | `rgcca` | rgcca needs both omics layers; this session has only a microbiome table |
| microbiome | `snf` | snf needs both omics layers; this session has only a microbiome table |
| microbiome | `source_tracking` | source_tracking returned an error: source tracking needs to know which samples are sources and which are sinks: the metadata has no column 'source_typ… |
| microbiome | `sparse_cca` | sparse_cca needs both omics layers; this session has only a microbiome table |
| microbiome | `spls` | spls needs both omics layers; this session has only a microbiome table |
| microbiome | `strain_analyzer` | strain_analyzer needs a Strain2bScan strain table (one row per strain x sample with species, ANI and coverage columns; upload it with file type 'strai… |
| microbiome | `unifrac` | unifrac is not available as a phylogenetic distance: it needs a tree, and no phylogeny is attached to this session -- the module would simulate one fr… |
| multi-omics | `functional_prediction` | functional_prediction is not available as a prediction: its KO reference is a small hand-written table for a few gut genera, not the PICRUSt2 referenc… |
| multi-omics | `knowledge_linked_association` | no prior-knowledge links were supplied. This platform ships no biochemical database, so nothing can be matched without them: pass `links` as a list of… |
| multi-omics | `pathway_kegg` | pathway_kegg needs a KO-indexed functional table, but only 0 of 45 features look like KOs (K#####); e.g. Vei_Selenomonas., Lep_Leptotrichia., Pre_Prev… |
| multi-omics | `source_tracking` | source_tracking returned an error: source tracking needs to know which samples are sources and which are sinks: the metadata has no column 'source_typ… |
| multi-omics | `strain_analyzer` | strain_analyzer needs a Strain2bScan strain table (one row per strain x sample with species, ANI and coverage columns; upload it with file type 'strai… |
| multi-omics | `unifrac` | unifrac is not available as a phylogenetic distance: it needs a tree, and no phylogeny is attached to this session -- the module would simulate one fr… |
| multi-site-multi-omics | `cross_site_network` | cross_site_network compares body sites, but the site column 'Position' holds a single level for these samples (S); it needs >= 2. A session uploaded a… |
| multi-site-multi-omics | `cross_site_permanova` | cross_site_permanova compares body sites, but the site column 'Position' holds a single level for these samples (S); it needs >= 2. A session uploaded… |
| multi-site-multi-omics | `dmi` | dmi needs a metadata column naming the individual each sample comes from, so that within- and between-subject distances can be compared (pass subject_… |
| multi-site-multi-omics | `functional_prediction` | functional_prediction is not available as a prediction: its KO reference is a small hand-written table for a few gut genera, not the PICRUSt2 referenc… |
| multi-site-multi-omics | `gbdt_interaction` | gbdt_interaction needs >= 2 body sites to cross, found ['S'] in site_column 'Position'; or pass params.target_column. A session uploaded as one table … |
| multi-site-multi-omics | `icc_stability` | icc_stability needs a metadata column naming the individual each sample comes from, so that repeated samples can be compared within a subject (pass su… |
| multi-site-multi-omics | `knowledge_linked_association` | no prior-knowledge links were supplied. This platform ships no biochemical database, so nothing can be matched without them: pass `links` as a list of… |
| multi-site-multi-omics | `mefisto` | mefisto needs a metadata column with the timepoint of each sample, so that a temporal factor can be fitted (pass time_column); no time_column was give… |
| multi-site-multi-omics | `paired_differential_test` | paired_differential_test needs a metadata column naming the individual each sample comes from, so that samples can be paired across the two conditions… |
| multi-site-multi-omics | `pathway_kegg` | pathway_kegg needs a KO-indexed functional table, but only 0 of 5186 features look like KOs (K#####); e.g. 13_2_20CM_66_19_sp021817875, 14_2_sp9105777… |
| multi-site-multi-omics | `source_tracking` | source_tracking returned an error: source tracking needs to know which samples are sources and which are sinks: the metadata has no column 'source_typ… |
| multi-site-multi-omics | `strain_analyzer` | strain_analyzer needs a Strain2bScan strain table (one row per strain x sample with species, ANI and coverage columns; upload it with file type 'strai… |
| multi-site-multi-omics | `unifrac` | unifrac is not available as a phylogenetic distance: it needs a tree, and no phylogeny is attached to this session -- the module would simulate one fr… |

## 耗时超过 60 秒的格

| 数据集 | 模块 | 秒 |
|---|---|---|
| metacardis-cardiometabolic | `melonnpan` | 438 |
| metacardis-cardiometabolic | `mmvec` | 412 |
| multi-site-multi-omics | `mmvec` | 405 |
| multi-omics | `cross_omics_gbdt` | 324 |
| multi-site-multi-omics | `bidirectional_mediation` | 255 |
| multi-site-multi-omics | `melonnpan` | 206 |
| multi-site-multi-omics | `cross_omics_gbdt` | 154 |
| metacardis-cardiometabolic | `cross_omics_gbdt` | 136 |
| metacardis-cardiometabolic | `bidirectional_mediation` | 133 |
| hmp2-ibd-multi-omics | `cross_omics_gbdt` | 130 |
| hmp2-ibd-multi-omics | `melonnpan` | 124 |
| multi-omics | `sparse_cca` | 108 |
| multi-site-multi-omics | `ancom_bc` | 103 |
| metacardis-cardiometabolic | `spiec_easi` | 90 |
| hmp2-ibd-multi-omics | `sparse_cca` | 84 |
| hmp2-ibd-multi-omics | `spiec_easi` | 83 |
| multi-site-multi-omics | `mofa` | 68 |
| multi-site-multi-omics | `o2pls` | 68 |
| metacardis-cardiometabolic | `ancom_bc` | 68 |

## 结果里披露了特征上限的格

六个运行时间随特征数超线性增长的模块只看方差最大的若干特征（见 CHANGELOG）；结果的 `feature_selection` 字段与 warning 写明保留了多少、原有多少。

| 数据集 | 模块 | 秒 | warning（前 120 字符） |
|---|---|---|---|
| 2brad-m-example | `spiec_easi` | 7 | Feature cap: spiec_easi ran on the 60 of 100 microbiome features with the highest variance; its running time grows faste… |
| crc-shotgun | `spiec_easi` | 54 | SpiecEasi adds 1 to every value before the CLR, which assumes a count table; this table holds non-integer values, not co… |
| hmp2-ibd-multi-omics | `cross_omics_gbdt` | 130 | Feature cap: cross_omics_gbdt ran on the 164 of 578 microbiome features with the highest variance among features present… |
| hmp2-ibd-multi-omics | `cross_site_network` | 37 | Feature cap: cross_site_network ran on the 164 of 578 microbiome features with the highest variance among features prese… |
| hmp2-ibd-multi-omics | `songbird` | 6 | Feature cap: songbird ran on the 164 of 578 microbiome features with the highest variance among features present in at l… |
| hmp2-ibd-multi-omics | `sparse_cca` | 84 | Feature cap: sparse_cca ran on the 164 of 578 microbiome features with the highest variance among features present in at… |
| hmp2-ibd-multi-omics | `spiec_easi` | 83 | SpiecEasi adds 1 to every value before the CLR, which assumes a count table; this table holds non-integer values, not co… |
| hmp2-ibd-multi-omics | `spls` | 14 | Feature cap: spls ran on the 164 of 578 microbiome features with the highest variance among features present in at least… |
| metacardis-cardiometabolic | `cross_omics_gbdt` | 136 | Feature cap: cross_omics_gbdt ran on the 244 of 729 microbiome features with the highest variance among features present… |
| metacardis-cardiometabolic | `songbird` | 1 | Feature cap: songbird ran on the 300 of 729 microbiome features with the highest variance among features present in at l… |
| metacardis-cardiometabolic | `sparse_cca` | 32 | Feature cap: sparse_cca ran on the 244 of 729 microbiome features with the highest variance among features present in at… |
| metacardis-cardiometabolic | `spiec_easi` | 90 | SpiecEasi adds 1 to every value before the CLR, which assumes a count table; this table holds non-integer values, not co… |
| metacardis-cardiometabolic | `spls` | 18 | Feature cap: spls ran on the 244 of 729 microbiome features with the highest variance among features present in at least… |
| microbiome | `songbird` | 2 | Repeated measures: the 261 samples come from 38 subjects (5-7 samples per subject). this module treats samples as indepe… |
| multi-omics | `cross_site_network` | 24 | Repeated measures: the 261 samples come from 38 subjects (5-7 samples per subject). this module treats samples as indepe… |
| multi-omics | `songbird` | 2 | Repeated measures: the 261 samples come from 38 subjects (5-7 samples per subject). this module treats samples as indepe… |
| multi-omics | `sparse_cca` | 108 | Repeated measures: the 261 samples come from 38 subjects (5-7 samples per subject). This step ran on one row per subject… |
| multi-omics | `spls` | 37 | Repeated measures: the 261 samples come from 38 subjects (5-7 samples per subject). This step ran on one row per subject… |
| multi-site-multi-omics | `cross_omics_gbdt` | 154 | Feature cap: cross_omics_gbdt ran on the 244 of 5186 microbiome features with the highest variance among features presen… |
| multi-site-multi-omics | `songbird` | 3 | Feature cap: songbird ran on the 300 of 5186 microbiome features with the highest variance among features present in at … |
| multi-site-multi-omics | `sparse_cca` | 41 | Feature cap: sparse_cca ran on the 244 of 5186 microbiome features with the highest variance among features present in a… |
| multi-site-multi-omics | `spiec_easi` | 48 | SpiecEasi adds 1 to every value before the CLR, which assumes a count table; this table holds non-integer values, not co… |
| multi-site-multi-omics | `spls` | 6 | Feature cap: spls ran on the 244 of 5186 microbiome features with the highest variance among features present in at leas… |

## 分析页接口（界面实际发送的请求体）

74 例：58 个产出内容，16 个带说明拒绝（数据前提不满足，或无网络容器里取不到 KEGG 映射表；返回 400 与说明），异常 0 个（提交 `5932738`；检查脚本把“路由抛出异常”记为失败并以非零退出）。详见 `endpoints.json`。

| 数据集 | 接口 | 结果 | 说明（拒绝时） |
|---|---|---|---|
| microbiome | `differential` | 400 | 'lefse' is not available as the published method on this server: LEfSe itself is not implemented on this serve… |
| microbiome | `differential` | 400 | 'maaslin3' requires the R package 'maaslin3', which is not installed on this server, so the published method c… |
| microbiome | `lefse` | 400 | 'lefse' is not available as the published method on this server: LEfSe itself is not implemented on this serve… |
| microbiome | `phylogenetic` | 400 | 'UniFrac/Faith PD' is not available: the phylogenetic distances are simulated from taxonomic name string simil… |
| microbiome | `pcoa` | 400 | distance metric 'unifrac' cannot be computed from a feature table: UniFrac and Faith's PD need a phylogenetic … |
| microbiome | `permanova` | 400 | distance metric 'weighted_unifrac' cannot be computed from a feature table: UniFrac and Faith's PD need a phyl… |
| microbiome | `pathway` | 400 | pathway_kegg needs a KO-indexed functional table, but only 0 of 45 features look like KOs (K#####); e.g. Vei_S… |
| microbiome | `functional-prediction` | 400 | 'PICRUSt2/Tax4Fun' is not available: the KO reference database is a small mock table hard-coded in app/service… |
| microbiome | `source-tracking` | 400 | source tracking needs to know which samples are sources and which are sinks: the metadata has no column 'sourc… |
| multi-site-multi-omics | `multisite-temporal` | 400 | subject_column 'Subject' not found in metadata. Available columns: Group, Gender, Age, Position… |
| multi-site-multi-omics | `multisite-temporal` | 400 | Multi-site temporal failed: No time column found.… |
| multi-site-multi-omics | `multisite-markers` | 400 | Multi-site markers failed: reference_site 'Oral' is not a site in column 'Position'; sites: U, S. Pick the ref… |
| multi-site-multi-omics | `multisite-pcoa` | 400 | site_column 'Site' not found in metadata. Available columns: Group, Gender, Age, Position… |
| strain | `strain/differential` | 400 | Strain differential analysis needs the metadata column that names the groups: pass parameters.group_var (group… |
| 2brad-m-example | `pathway` | 400 | KEGG REST request failed (https://rest.kegg.jp/link/pathway/ko): <urlopen error [Errno -3] Temporary failure i… |
| humann3-page-example | `pathway` | 400 | pathway_kegg needs a KO-indexed functional table, but this table's rows are pathway ids (MetaCyc), e.g. UNMAPP… |

## 界面层

界面层的端到端规格（Playwright）在提交 `77251b4` 上于无密钥的一次性栈运行：73 例全部通过（上传页 9、分析页 56、剧本 2、论文计划 3、Workflow Builder 归属 1、MCP 访问 1、“我的数据”分页 1），另有 Paper2Agent 链与画布往返 8 例（7 通过，1 因无语言模型密钥跳过）；GitHub Actions 的 E2E 工作流 59 通过、1 跳过（run 52469657956），其 x86 作业上 9 个剧本的保存—加载—运行与 arm64 主机的记录逐主机比较：两台主机上都完成的 92 步中 73 步统计量到最后一位相同，其余 19 步最大相对差 2.5 × 10⁻³。“我的数据”分页一例：先建一百个会话再建一个带数据的，断言它出现在“我的数据”里并能选中（此前界面只读列表的第一页，见 CHANGELOG）。
