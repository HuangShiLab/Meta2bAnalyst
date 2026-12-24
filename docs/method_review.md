# Meta2bAnalyst 多组学方法学版图综述（活文档）

> 维护协议（角色文件工作流 D）：按「数据预处理 → 单组学统计 → 跨组学关联 → 网络/中介/因果 → 可视化与报告」归纳；标注 ✅ 已覆盖 / 🟡 部分覆盖 / ❌ 缺失。每轮精读与检索后更新。
> 最近更新：2026-12-19（多组学协议轮：依据 Muller, Bamberger & Borenstein, *Nat Microbiol* 2026 及其中文导读；详见 [multiomics_protocol.md](multiomics_protocol.md)）。模块数：80（以 `MODULE_REGISTRY` 实测为准）。

## 1. 数据预处理

| 方法 | 平台模块 | 覆盖 | 备注 |
|---|---|---|---|
| 数据校验（格式/重复 ID/对齐） | data_validator | ✅ | 矩阵验证加固（2026-11-26） |
| 跨层样本对应核对（设计键配对） | sample_linkage | ✅ | 2026-12-19：八步协议第 1 步；两层 ID 不同时按个体 + 时间点 + 部位配对（`link_by`），重复键与未配对样本列出 |
| 标准化（TSS/CLR/log 等） | normalization | ✅ | |
| 缺失值插补 | imputation | ✅ | |
| 异常样本检测 | outlier_detection | ✅ | |
| 批次校正（ComBat 等） | batch_correction | ✅ | sva (R) |
| 低丰度/低方差过滤 | —（含于各模块前处理） | 🟡 | Gao 2026 的 IQR 方差过滤这类独立步骤未单列 |
| 逐层质控与批次关联 | omics_qc | ✅ | 2026-12-19：八步协议第 2 步；每层深度、稀疏度、低检出特征、缺失值、批次 PERMANOVA R²（阈值为启发式，全零距离明确报错） |
| 稀释/稀有化 | rarefaction | ✅ | |

## 2. 单组学统计

### 2.1 微生物组

| 方法 | 平台模块 | 覆盖 | 备注 |
|---|---|---|---|
| Alpha 多样性 | microbiome_alpha | ✅ | vegan |
| Beta 多样性排序（PCoA/NMDS/t-SNE/UMAP） | microbiome_pcoa, microbiome_nmds, tsne, umap | ✅ | |
| PERMANOVA（含分层） | permanova, permanova_strata | ✅ | |
| ANOSIM | anosim | ✅ | |
| UniFrac | unifrac | ✅ | |
| 差异丰度：CLR + Wilcoxon | microbiome_marker | ✅ | 2026-12-19 修复：CLR 之后又做了一次 `log1p`（小于 −1 无定义），含零的分类单元 p 值为 NaN；现直接在 CLR 上检验，零值用半最小非零值乘性替换（Martín-Fernandez 等 2003） |
| 差异丰度：ANCOM-BC | ancom_bc | ✅ | R ANCOMBC 2.8.1 已适配 |
| 差异丰度：DESeq2 / edgeR | r_analysis | ✅ | |
| 差异丰度：MaAsLin 3 | maaslin3 | ✅ | Nickols 2026 Nat Methods 为权威引用；abundance/prevalence 拆分呈现待增强（🟡） |
| 差异丰度：ALDEx2 / Songbird | aldex2, songbird | ✅ | 2026-12-25 更正：`aldex2` 是 ALDEx2-style 的 Python 检验（单次 CLR + t / Mann-Whitney / Kruskal，无 Dirichlet 抽样），结果标 `python::aldex2-style`——此前镜像里装有 R 包时被错标为 `R::ALDEx2`；相对丰度表的伪计数由 0.5 改为最小非零值的一半。同日：分组列有 ≥3 个水平时，接口原先忽略 `comparisons` 并静默改跑 Kruskal-Wallis（页面仍写 Welch t-test）——现在 `comparisons: [参照, 比较]` 生效，未指定时结果带 `statistics.test_note` 说明实际跑的检验；效应方向不再随元数据行序翻转；火山图中不显著的特征不再被标成 `up_*`。R 包 ALDEx2 只在配对差异检验的 `paired_aldex2` 里运行 |
| 差异患病率（贝叶斯） | differential_prevalence | ✅ | 共轭 beta-binomial 后验（DiPPER 思路） |
| 配对/纵向差检验 | paired_differential_test, icc_stability | ✅ | |
| 群落分型（enterotype） | enterotype | 🟡 | PAM+Jaccard/Bray-Curtis；JSD 距离、CH 选 k、新样本指派协议未支持（Gao 2026），需求池 P1 |
| **失调指数（MD-index）** | `dysbiosis_index` | ✅ | Gao 2026；第 2 轮上线（MW 双组筛选 + log 丰度比 + Box）。注意 dmi 模块是个体化指数，同名异物 |
| 功能预测 | functional_prediction, pathway_kegg | ✅ | pathway_kegg 2026-12 改为真实 KO→通路映射（需 KO 索引的功能表；分类单元表如实报错），不再伪造 KO 指派 |
| 菌株分析 | strain_analyzer | ✅ | |
| 溯源分析 | source_tracking | ✅ | |
| 个体化指数 | dmi | ✅ | Degree of Microbial Individuality |

### 2.2 代谢组

| 方法 | 平台模块 | 覆盖 | 备注 |
|---|---|---|---|
| 基础谱分析（PCA/alpha 类） | metabolome_pca, metabolome_alpha | ✅ | |
| 差异代谢物（t/Welch 系） | metabolome_marker | ✅ | |
| **OPLS-DA 标志物筛选（VIP）** | `opls_da` | ✅ | 代谢组学事实标准；第 3 轮上线（纯 Python NIPALS：R2Y/Q2Y + 置换检验 + VIP + S-plot，provenance 披露非 ropls） |
| 代谢物类别富集 | metabolite_class_enrichment | ✅ | 化学类别超几何富集 + BH（Zhang 2026）；无显著代谢物时如实返回“无可富集特征” |
| envfit 向量投影 | envfit | ✅ | vegan::envfit 式 |
| 样本量/功效估算 | power_analysis | ✅ | |

## 3. 跨组学关联

| 方法 | 平台模块 | 覆盖 | 备注 |
|---|---|---|---|
| 跨组学相关 | cross_correlation | ✅ | 2026-12-19 起支持 `link_by` 设计键配对 |
| 偏 Mantel / MRM | partial_mantel | ✅ | 2026-12-19：如实重实现（Legendre 2000；Legendre, Lapointe & Casgrain 1994）；协变量距离用 Gower |
| 协变量校正的关联（偏 Spearman / Kendall / OLS） | adjusted_association | ✅ | 2026-12-19：如实重实现；BH；顶层对的方差分配 |
| HAllA | halla | ✅ | 2026-12-19：如实重实现（Ghazi 等 2022，Bioinformatics 38(Suppl 1):i378–i385） |
| MelonnPan 式代谢物预测 | melonnpan | ✅ | 2026-12-19：in the style of（scikit-learn ElasticNetCV，重复交叉验证）；预测值 ≠ 测量值 |
| MiMeNet 式神经网络预测 | mimenet | ✅ | 2026-12-19：in the style of（scikit-learn MLPRegressor；不运行 Keras/TensorFlow 网络） |
| 逐层信号与单组学对照 | layer_association | ✅ | 2026-12-19：八步协议第 3 步；逐层 PERMANOVA R² + 单组学交叉验证 |
| Mantel / Procrustes | mantel_test, procrustes | ✅ | Mantel 用 skbio；Procrustes 为 PROTEST 式置换检验（如实重实现）；2026-12-19 起支持 `link_by` |
| 距离方差估计（per-site R²） | cross_site_permanova | ✅ | 与 Zhang 2026 PERMANOVA 方差分解对应 |
| **逐靶标 GBDT/LASSO 预测建模** | cross_omics_gbdt | ✅ | 嵌套 CV + 折内 Spearman 预选 + bootstrap R² CI，与 Zhang 2026 方法同构（可作验证基准） |
| **交互项 GBDT（协同效应）** | gbdt_interaction | ✅ | 第 5 轮上线：折内乘积交互（Spearman 对预筛 + 训练折中心化）+ 置换重要性三组分解（gut-only/oral-only/interaction），Zhang 2026 核心创新 |
| MOFA / MOFA+ | mofa | ✅ | 2026-12-19 接通 mofapy2（MOFA+，约 1 MB 依赖）；此前为“拼接 PCA”。无 mofapy2 时降级为联合 PCA 并明示。同日修复：两层按设计键配对（样本 ID 不同）时 mofapy2 按样本名匹配而把样本数看成两倍，现两层统一样本索引并说明配对方式 |
| DIABLO | diablo | ✅ | 2026-12-19 接通 mixOmics `block.splsda`（可调参）；无 R 时为明示的拼接 PLS-DA；R 调用在子进程中运行并带硬超时 |
| sPLS | spls | ✅ | 2026-12-19 新增：mixOmics `spls`，带 Q² 与稳定性；无 R 时如实报错 |
| O2PLS / sparse CCA | o2pls, sparse_cca | ✅ | 如实重实现；2026-12-19 起支持 `link_by` |
| RGCCA | rgcca | 🟡 | Python 多块 CCA 近似；R RGCCA 不在镜像内 |
| JIVE / CIA | — | ❌ | 未提供（O2PLS 是平台上离 JIVE 最近的亲属） |
| RDA | rda | ✅ | |
| mmvec | mmvec | ✅ | 2026-12-19 重建：此前实际跑 SVD 回退；现按 biocore/mmvec 模型用 NumPy 如实重实现（秩表、条件概率、留出检验）。原文仅 Morton 等 2019 *Nat Methods* 一篇 |
| WGCNA | wgcna | ✅ | 2026-12-19 接通 R `WGCNA::blockwiseModules`，并输出模块特征基因与另一层特征的关联；无 R 或 <15 样本时为明示的简化聚类；R 调用在子进程中运行并带硬超时 |
| 机制型整合（MIMOSA2 式代谢贡献） | metabolic_contribution | 🟡 | 明示的 v1 近似，非基因组尺度模型；完整 MIMOSA2 需要 AGORA（许可证待定） |
| 知识约束关联（Anansi 式） | knowledge_linked_association | ✅ | 2026-12-19：in the style of；不内置数据库，需用户提供菌—代谢物链接表 |
| 早期 / 晚期 / 中间整合对比 | integration_strategy | ✅ | 2026-12-19：同一套折上比较，只在超过最好的单组学模型时报告“有增益” |
| mefisto（时空因子） | mefisto | 🟡 | PCA + GAM 近似；R MOFA2/MEFISTO 不在镜像内，结果中明示 |
| 患者分型：SNF | snf | ✅ | 2026-12-19：如实重实现（与 SNFtool 源码核对）；bootstrap 稳定性 + 临床交叉表 |
| 患者分型：iCluster | icluster | ✅ | 2026-12-19：如实重实现（原始 iCluster 联合潜变量模型）；iCluster+ / iClusterBayes 未提供 |
| 跨部位一致性 | cross_site_concordance | ✅ | |
| 空间梯度 | spatial_gradient | ✅ | |

## 4. 网络 / 中介 / 因果

| 方法 | 平台模块 | 覆盖 | 备注 |
|---|---|---|---|
| SparCC 网络 | network_sparcc | ✅ | |
| SPIEC-EASI 网络 | spiec_easi | ✅ | R 包未装时降级（provenance 披露） |
| 跨组学网络 | cross_site_network | ✅ | |
| **中介分析（双向，bootstrap 间接效应）** | `bidirectional_mediation` | ✅ | Zhang 2026 核心方法；第 2 轮上线（纯 Python：Spearman 预筛→OLS a·b→百分位 bootstrap CI→BH-FDR；横断面非因果已在输出中披露） |
| 因果推断（效应估计） | causal_effect（IPTW backend ✅ 第 7 轮；CausalPFN backend 待评估） | ❌→🟡(立项) | **2026-12-01 决策更新（用户指示）**：纵向数据客户可做因果推断，分两线——①横断面/静态效应估计：CausalPFN（NeurIPS 2025，PFN 合成因果数据预训练 + in-context 摊销估计，无需先验 DAG、天然后验区间，低样本 tabular 优势契合组学），前置=容器补 PyTorch + 权重分发评估；②纵向时序因果：MSM/IPTW（g-methods，statsmodels 可实现）为主。两线均强制输出 ignorability/观测性假设披露 |

## 5. 可视化与报告

| 方法 | 平台模块 | 覆盖 | 备注 |
|---|---|---|---|
| 热图 / 火山图 / UpSet / 分类组成条图 | heatmap, volcano, upset, taxonomy_bar | ✅ | |
| PDF 报告（含失败披露） | report_generator | ✅ | headless Chrome 渲染 |
| Sankey 图（中介路径） | `bidirectional_mediation` 内置 | ✅ | 第 2 轮随中介模块一并上线（top-20 正向显著路径） |
| 验证实验计划（候选 → 验证方法 / 证伪条件） | validation_plan | ✅ | 2026-12-19：八步协议第 8 步；从已完成步骤的真实输出中提取候选 |

## 6. 多组学八步分析协议（2026-12-19）

依据 Muller, Bamberger & Borenstein（*Nat Microbiol* 2026）的中文导读，为“宏基因组 + 代谢组”建立八步顺序：样本对应 → 逐层质控 → 基础结果 → 整体关联 → 定位具体菌与代谢物 → 预测 / 分型 → 生物学知识 → 验证实验。交付物：4 个剧本（`multiomics_protocol_core` / `_prediction` / `_subtyping` / `_knowledge`）、规划器模板 `protocol_multiomics`、`GET /api/v1/agent/protocols`、`GET /api/v1/agent/method-selector`。完整的方法评估矩阵、速查表与“未提供”清单见 [multiomics_protocol.md](multiomics_protocol.md)。重复测量数据（同一个人多次取样）的协议级规则：按个体限制置换 / 留出，把样本当独立观测的模块按个体合并，单组学步骤注明；两套真实数据（261 个样本 / 38 人；446 对样本 / 106 人）上的证据运行见 [validation/multiomics_protocol](validation/multiomics_protocol/README.md)。

综述/导读提到而平台未提供的方法：MOGONET、MintTea、Cooperative learning、JIVE、CIA、AMON、Anansi 数据库、MMETHANE、MIntO、宏蛋白质基因组学、iCluster+ / iClusterBayes、Spectrum / I-SVVS / MANAclust / SNMF / NMFGOT、timeOmics、PALM。

## 缺口小结（→ 需求池）

- ~~P0：bidirectional_mediation ✅（第 2 轮）、dysbiosis_index ✅（第 2 轮）、opls_da ✅（第 3 轮）~~ **P0 已清空**
- ~~P1：gbdt_interaction、metabolite_class_enrichment、differential_prevalence、mimosa2~~（均已上线；mimosa 为明示近似）
- **待定（需你决定）**：是否引入 AGORA 参考模型以提供完整 MIMOSA2；enterotype JSD 增强；maaslin3 的真实 R 引擎
- **未提供**：见第 6 节清单
