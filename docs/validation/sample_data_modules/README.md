# 样例数据上的模块矩阵与接口检查（2026-12-25，最终代码快照）

一次性容器里用**代码快照**运行（工作树边改边跑时子进程会读到写了一半的文件）；会话通过真实的上传接口建立（上传页的两个示例管线按页面实际发送的文件类型：`microbiome` / `metadata` / `function`）；每格按生产执行器运行（先 `data_validator`，再目标模块），子进程各自独立，单格 15 分钟上限；全矩阵一次连续跑完，各格合计 3308 秒。这是 2026-12-22 那一版记录之后、修掉一批“结果不对却没有任何提示”的缺陷（见 CHANGELOG 同日条目）之后的复检：跨部位模块在单部位会话上不再把疾病状态 / 分组当身体部位，而是拒绝；ALDEx2-style 指明实际跑的检验。与 2026-12-22 的记录相比，4 格由 complete 变为如实拒绝（2bRAD-M 与 Multi-site 两个会话上的 `cross_site_permanova` / `cross_site_network`：此前自动探测把列 `sex` / `Gender` 当成了部位），其余 476 格的状态不变。矩阵跑完后，代码又有改动的 36 格（跨部位模块与 `causal_effect` × 6 个数据集）在最终快照上重跑，下表取每格最新一次。

复现：`python scripts/sample_data_module_matrix.py drive --sample-data <sample_data> --work <dir> --out <dir> --examples-dir <backend/examples>`（容器内，环境变量见脚本头部）与 `python scripts/sample_data_endpoint_check.py --work <dir> --out <dir>/endpoints.json`。

## 每个数据集的结果

| 数据集 | complete | error（给出说明） | 其他 |
|---|---|---|---|
| Microbiome（Huang 2021：45 属 × 261 样本） | 43 | 37 | — |
| Metabolome（1125 代谢物 × 261 样本） | 24 | 56 | — |
| Multi-omics（二者 + 19 列元数据） | 74 | 6 | — |
| Multi-site（唾液 GTDB 5186 物种 × 101 + 四张代谢组表合并） | 67 | 13 | — |
| 上传页 2bRAD-M 示例（100 物种 × 30 + KO 表 50 × 30 + 元数据） | 68 | 12 | — |
| 上传页 HUMAnN3 示例（通路丰度 15 × 20 + 元数据） | 22 | 58 | — |
| **合计（480 格）** | 298 | 182 | — |

## 未完成的格，及原因

没有一格是崩溃或超时。下面每一格都返回了一句可据以行动的说明（原文见 `matrix.json` 的 `error` 字段）。

| 数据集 | 模块 | 原因（摘要） |
|---|---|---|
| 2brad-m-example | `cross_site_network` | 会话只有一个部位：元数据里没有部位列，或部位列只有一个水平（不再把取值少的列当成部位） |
| 2brad-m-example | `cross_site_permanova` | 会话只有一个部位：元数据里没有部位列，或部位列只有一个水平（不再把取值少的列当成部位） |
| 2brad-m-example | `dmi` | 元数据里没有受试者列 / 时间列 |
| 2brad-m-example | `functional_prediction` | PICRUSt2 参考表是演示用的手写表，默认拒绝 |
| 2brad-m-example | `icc_stability` | 元数据里没有受试者列 / 时间列 |
| 2brad-m-example | `knowledge_linked_association` | 需要用户提供菌–代谢物链接表 |
| 2brad-m-example | `mefisto` | 元数据里没有受试者列 / 时间列 |
| 2brad-m-example | `paired_differential_test` | 元数据里没有受试者列 / 时间列 |
| 2brad-m-example | `source_tracking` | 需要标明 source / sink 的元数据列 |
| 2brad-m-example | `spatial_gradient` | 单部位数据，没有部位列 |
| 2brad-m-example | `strain_analyzer` | 需要 Strain2bScan 输出 |
| 2brad-m-example | `unifrac` | UniFrac 需要系统发育树，默认拒绝 |
| humann3-page-example | `adjusted_association` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `aldex2` | 需要菌群表（会话没有） |
| humann3-page-example | `ancom_bc` | 需要菌群表（会话没有） |
| humann3-page-example | `anosim` | 需要菌群表（会话没有） |
| humann3-page-example | `bidirectional_mediation` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `causal_effect` | 结局 / 试点目标列不是数值（见原文） |
| humann3-page-example | `cross_correlation` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `cross_omics_gbdt` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `cross_site_concordance` | 分组标签随访视变化：需要个体固定的标签，或每人一次访视 |
| humann3-page-example | `cross_site_network` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `cross_site_permanova` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `diablo` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `dmi` | 需要菌群表（会话没有） |
| humann3-page-example | `dysbiosis_index` | 需要菌群表（会话没有） |
| humann3-page-example | `enterotype` | 需要菌群表（会话没有） |
| humann3-page-example | `functional_prediction` | 需要菌群表（会话没有） |
| humann3-page-example | `gbdt_interaction` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `halla` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `heatmap` | 需要菌群表（会话没有） |
| humann3-page-example | `icc_stability` | 需要菌群表（会话没有） |
| humann3-page-example | `icluster` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `integration_strategy` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `knowledge_linked_association` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `layer_association` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `maaslin3` | 需要菌群表（会话没有） |
| humann3-page-example | `mantel_test` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `mefisto` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `melonnpan` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `metabolic_contribution` | 需要菌群表（会话没有） |
| humann3-page-example | `microbiome_alpha` | 需要菌群表（会话没有） |
| humann3-page-example | `microbiome_marker` | 需要菌群表（会话没有） |
| humann3-page-example | `microbiome_nmds` | 需要菌群表（会话没有） |
| humann3-page-example | `microbiome_pcoa` | 需要菌群表（会话没有） |
| humann3-page-example | `mimenet` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `mmvec` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `mofa` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `network_sparcc` | 需要菌群表（会话没有） |
| humann3-page-example | `o2pls` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `paired_differential_test` | 需要菌群表（会话没有） |
| humann3-page-example | `partial_mantel` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `pathway_kegg` | 需要 KO 表（分类单元表 / 通路丰度表无法做 KO 富集） |
| humann3-page-example | `power_analysis` | 结局 / 试点目标列不是数值（见原文） |
| humann3-page-example | `procrustes` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `random_forest` | 需要菌群表（会话没有） |
| humann3-page-example | `rarefaction` | 需要菌群表（会话没有） |
| humann3-page-example | `rda` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `rgcca` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `snf` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `songbird` | 需要菌群表（会话没有） |
| humann3-page-example | `source_tracking` | 需要菌群表（会话没有） |
| humann3-page-example | `sparse_cca` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `spatial_gradient` | 需要菌群表（会话没有） |
| humann3-page-example | `spiec_easi` | 需要菌群表（会话没有） |
| humann3-page-example | `spls` | 需要两个组学层（会话只有一层） |
| humann3-page-example | `strain_analyzer` | 需要菌群表（会话没有） |
| humann3-page-example | `taxonomy_bar` | 需要菌群表（会话没有） |
| humann3-page-example | `unifrac` | 需要菌群表（会话没有） |
| humann3-page-example | `upset` | 需要菌群表（会话没有） |
| metabolome | `adjusted_association` | 需要两个组学层（会话只有一层） |
| metabolome | `aldex2` | 需要菌群表（会话没有） |
| metabolome | `ancom_bc` | 需要菌群表（会话没有） |
| metabolome | `anosim` | 需要菌群表（会话没有） |
| metabolome | `bidirectional_mediation` | 需要两个组学层（会话只有一层） |
| metabolome | `cross_correlation` | 需要两个组学层（会话只有一层） |
| metabolome | `cross_omics_gbdt` | 需要两个组学层（会话只有一层） |
| metabolome | `cross_site_concordance` | 需要菌群表（会话没有） |
| metabolome | `cross_site_network` | 需要两个组学层（会话只有一层） |
| metabolome | `cross_site_permanova` | 需要两个组学层（会话只有一层） |
| metabolome | `diablo` | 需要两个组学层（会话只有一层） |
| metabolome | `dmi` | 需要菌群表（会话没有） |
| metabolome | `dysbiosis_index` | 需要菌群表（会话没有） |
| metabolome | `enterotype` | 需要菌群表（会话没有） |
| metabolome | `functional_prediction` | 需要菌群表（会话没有） |
| metabolome | `gbdt_interaction` | 需要代谢组表（会话没有） |
| metabolome | `halla` | 需要两个组学层（会话只有一层） |
| metabolome | `heatmap` | 需要菌群表（会话没有） |
| metabolome | `icc_stability` | 需要菌群表（会话没有） |
| metabolome | `icluster` | 需要两个组学层（会话只有一层） |
| metabolome | `integration_strategy` | 需要两个组学层（会话只有一层） |
| metabolome | `knowledge_linked_association` | 需要两个组学层（会话只有一层） |
| metabolome | `layer_association` | 需要两个组学层（会话只有一层） |
| metabolome | `maaslin3` | 需要菌群表（会话没有） |
| metabolome | `mantel_test` | 需要两个组学层（会话只有一层） |
| metabolome | `mefisto` | 需要两个组学层（会话只有一层） |
| metabolome | `melonnpan` | 需要两个组学层（会话只有一层） |
| metabolome | `metabolic_contribution` | 需要菌群表（会话没有） |
| metabolome | `microbiome_alpha` | 需要菌群表（会话没有） |
| metabolome | `microbiome_marker` | 需要菌群表（会话没有） |
| metabolome | `microbiome_nmds` | 需要菌群表（会话没有） |
| metabolome | `microbiome_pcoa` | 需要菌群表（会话没有） |
| metabolome | `mimenet` | 需要两个组学层（会话只有一层） |
| metabolome | `mmvec` | 需要两个组学层（会话只有一层） |
| metabolome | `mofa` | 需要两个组学层（会话只有一层） |
| metabolome | `network_sparcc` | 需要菌群表（会话没有） |
| metabolome | `o2pls` | 需要两个组学层（会话只有一层） |
| metabolome | `paired_differential_test` | 需要菌群表（会话没有） |
| metabolome | `partial_mantel` | 需要两个组学层（会话只有一层） |
| metabolome | `pathway_kegg` | 需要 KO 表（分类单元表 / 通路丰度表无法做 KO 富集） |
| metabolome | `procrustes` | 需要两个组学层（会话只有一层） |
| metabolome | `random_forest` | 需要菌群表（会话没有） |
| metabolome | `rarefaction` | 需要菌群表（会话没有） |
| metabolome | `rda` | 需要两个组学层（会话只有一层） |
| metabolome | `rgcca` | 需要两个组学层（会话只有一层） |
| metabolome | `snf` | 需要两个组学层（会话只有一层） |
| metabolome | `songbird` | 需要菌群表（会话没有） |
| metabolome | `source_tracking` | 需要菌群表（会话没有） |
| metabolome | `sparse_cca` | 需要两个组学层（会话只有一层） |
| metabolome | `spatial_gradient` | 需要菌群表（会话没有） |
| metabolome | `spiec_easi` | 需要菌群表（会话没有） |
| metabolome | `spls` | 需要两个组学层（会话只有一层） |
| metabolome | `strain_analyzer` | 需要菌群表（会话没有） |
| metabolome | `taxonomy_bar` | 需要菌群表（会话没有） |
| metabolome | `unifrac` | 需要菌群表（会话没有） |
| metabolome | `upset` | 需要菌群表（会话没有） |
| microbiome | `adjusted_association` | 需要两个组学层（会话只有一层） |
| microbiome | `bidirectional_mediation` | 需要两个组学层（会话只有一层） |
| microbiome | `cross_correlation` | 需要两个组学层（会话只有一层） |
| microbiome | `cross_omics_gbdt` | 需要两个组学层（会话只有一层） |
| microbiome | `cross_site_network` | 需要两个组学层（会话只有一层） |
| microbiome | `cross_site_permanova` | 需要两个组学层（会话只有一层） |
| microbiome | `diablo` | 需要两个组学层（会话只有一层） |
| microbiome | `functional_prediction` | PICRUSt2 参考表是演示用的手写表，默认拒绝 |
| microbiome | `gbdt_interaction` | 需要代谢组表（会话没有） |
| microbiome | `halla` | 需要两个组学层（会话只有一层） |
| microbiome | `icluster` | 需要两个组学层（会话只有一层） |
| microbiome | `integration_strategy` | 需要两个组学层（会话只有一层） |
| microbiome | `knowledge_linked_association` | 需要两个组学层（会话只有一层） |
| microbiome | `layer_association` | 需要两个组学层（会话只有一层） |
| microbiome | `mantel_test` | 需要两个组学层（会话只有一层） |
| microbiome | `mefisto` | 需要两个组学层（会话只有一层） |
| microbiome | `melonnpan` | 需要两个组学层（会话只有一层） |
| microbiome | `metabolite_class_enrichment` | 需要代谢组表（会话没有） |
| microbiome | `metabolome_alpha` | 需要代谢组表（会话没有） |
| microbiome | `metabolome_marker` | 需要代谢组表（会话没有） |
| microbiome | `metabolome_pca` | 需要代谢组表（会话没有） |
| microbiome | `mimenet` | 需要两个组学层（会话只有一层） |
| microbiome | `mmvec` | 需要两个组学层（会话只有一层） |
| microbiome | `mofa` | 需要两个组学层（会话只有一层） |
| microbiome | `o2pls` | 需要两个组学层（会话只有一层） |
| microbiome | `opls_da` | 需要代谢组表（会话没有） |
| microbiome | `partial_mantel` | 需要两个组学层（会话只有一层） |
| microbiome | `pathway_kegg` | 需要 KO 表（分类单元表 / 通路丰度表无法做 KO 富集） |
| microbiome | `procrustes` | 需要两个组学层（会话只有一层） |
| microbiome | `rda` | 需要两个组学层（会话只有一层） |
| microbiome | `rgcca` | 需要两个组学层（会话只有一层） |
| microbiome | `snf` | 需要两个组学层（会话只有一层） |
| microbiome | `source_tracking` | 需要标明 source / sink 的元数据列 |
| microbiome | `sparse_cca` | 需要两个组学层（会话只有一层） |
| microbiome | `spls` | 需要两个组学层（会话只有一层） |
| microbiome | `strain_analyzer` | 需要 Strain2bScan 输出 |
| microbiome | `unifrac` | UniFrac 需要系统发育树，默认拒绝 |
| multi-omics | `functional_prediction` | PICRUSt2 参考表是演示用的手写表，默认拒绝 |
| multi-omics | `knowledge_linked_association` | 需要用户提供菌–代谢物链接表 |
| multi-omics | `pathway_kegg` | 需要 KO 表（分类单元表 / 通路丰度表无法做 KO 富集） |
| multi-omics | `source_tracking` | 需要标明 source / sink 的元数据列 |
| multi-omics | `strain_analyzer` | 需要 Strain2bScan 输出 |
| multi-omics | `unifrac` | UniFrac 需要系统发育树，默认拒绝 |
| multi-site-multi-omics | `cross_site_network` | 会话只有一个部位：元数据里没有部位列，或部位列只有一个水平（不再把取值少的列当成部位） |
| multi-site-multi-omics | `cross_site_permanova` | 会话只有一个部位：元数据里没有部位列，或部位列只有一个水平（不再把取值少的列当成部位） |
| multi-site-multi-omics | `dmi` | 元数据里没有受试者列 / 时间列 |
| multi-site-multi-omics | `functional_prediction` | PICRUSt2 参考表是演示用的手写表，默认拒绝 |
| multi-site-multi-omics | `gbdt_interaction` | 会话只有一个部位：元数据里没有部位列，或部位列只有一个水平（不再把取值少的列当成部位） |
| multi-site-multi-omics | `icc_stability` | 元数据里没有受试者列 / 时间列 |
| multi-site-multi-omics | `knowledge_linked_association` | 需要用户提供菌–代谢物链接表 |
| multi-site-multi-omics | `mefisto` | 元数据里没有受试者列 / 时间列 |
| multi-site-multi-omics | `paired_differential_test` | 元数据里没有受试者列 / 时间列 |
| multi-site-multi-omics | `pathway_kegg` | 需要 KO 表（分类单元表 / 通路丰度表无法做 KO 富集） |
| multi-site-multi-omics | `source_tracking` | 需要标明 source / sink 的元数据列 |
| multi-site-multi-omics | `strain_analyzer` | 需要 Strain2bScan 输出 |
| multi-site-multi-omics | `unifrac` | UniFrac 需要系统发育树，默认拒绝 |

## 耗时超过 60 秒的格

| 数据集 | 模块 | 秒 |
|---|---|---|
| multi-site-multi-omics | `sparse_cca` | 451 |
| microbiome | `spiec_easi` | 330 |
| multi-site-multi-omics | `bidirectional_mediation` | 318 |
| multi-omics | `spiec_easi` | 312 |
| multi-site-multi-omics | `mmvec` | 281 |
| multi-site-multi-omics | `rda` | 280 |
| multi-omics | `cross_omics_gbdt` | 172 |
| multi-site-multi-omics | `o2pls` | 142 |
| multi-site-multi-omics | `songbird` | 106 |
| multi-site-multi-omics | `cross_omics_gbdt` | 91 |
| multi-site-multi-omics | `spiec_easi` | 82 |
| 2brad-m-example | `spiec_easi` | 68 |
| multi-site-multi-omics | `ancom_bc` | 64 |
| multi-site-multi-omics | `melonnpan` | 60 |

## 结果里披露了特征上限的格

六个运行时间随特征数超线性增长的模块只看方差最大的若干特征（见 CHANGELOG）；结果的 `feature_selection` 字段与 warning 写明保留了多少、原有多少。

| 数据集 | 模块 | 秒 | warning（前 120 字符） |
|---|---|---|---|
| 2brad-m-example | `spiec_easi` | 68 | Feature cap: spiec_easi ran on the 60 of 100 microbiome features with the highest variance; its running time grows faste… |
| multi-site-multi-omics | `cross_omics_gbdt` | 91 | Feature cap: cross_omics_gbdt ran on the 244 of 5186 microbiome features with the highest variance among features presen… |
| multi-site-multi-omics | `songbird` | 106 | Feature cap: songbird ran on the 300 of 5186 microbiome features with the highest variance among features present in at … |
| multi-site-multi-omics | `sparse_cca` | 451 | Feature cap: sparse_cca ran on the 244 of 5186 microbiome features with the highest variance among features present in a… |
| multi-site-multi-omics | `spiec_easi` | 82 | Feature cap: spiec_easi ran on the 60 of 5186 microbiome features with the highest variance among features present in at… |
| multi-site-multi-omics | `spls` | 4 | Feature cap: spls ran on the 244 of 5186 microbiome features with the highest variance among features present in at leas… |

## 分析页接口（界面实际发送的请求体）

74 例：59 个返回内容，15 个按预期拒绝（均为数据前提不满足，返回 400 与说明），异常 0 个。详见 `endpoints.json`。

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
| humann3-page-example | `pathway` | 400 | pathway_kegg needs a KO-indexed functional table, but this table's rows are pathway ids (MetaCyc), e.g. UNMAPP… |

## 界面层

`frontend/e2e/modules.spec.ts` 54 / 54（含上传页两个示例管线与 KEGG 面板）、`playbooks.spec.ts` 2 / 2、`paper_saved_plan.spec.ts` 2 / 2、`upload.spec.ts` 9 / 9（开发栈，最终代码，2026-12-25）。
