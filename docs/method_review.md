# Meta2bAnalyst 多组学方法学版图综述（活文档）

> 维护协议（角色文件工作流 D）：按「数据预处理 → 单组学统计 → 跨组学关联 → 网络/中介/因果 → 可视化与报告」归纳；标注 ✅ 已覆盖 / 🟡 部分覆盖 / ❌ 缺失。每轮精读与检索后更新。
> 最近更新：2026-11-29（第 1 轮）。模块数：56（以 `MODULE_REGISTRY` 实测为准）。

## 1. 数据预处理

| 方法 | 平台模块 | 覆盖 | 备注 |
|---|---|---|---|
| 数据校验（格式/重复 ID/对齐） | data_validator | ✅ | 矩阵验证加固（2026-11-26） |
| 标准化（TSS/CLR/log 等） | normalization | ✅ | |
| 缺失值插补 | imputation | ✅ | |
| 异常样本检测 | outlier_detection | ✅ | |
| 批次校正（ComBat 等） | batch_correction | ✅ | sva (R) |
| 低丰度/低方差过滤 | —（含于各模块前处理） | 🟡 | Gao 2026 的 IQR 方差过滤这类独立步骤未单列 |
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
| 差异丰度：LEfSe | microbiome_marker | ✅ | Python 近似（provenance 已披露） |
| 差异丰度：ANCOM-BC | ancom_bc | ✅ | R ANCOMBC 2.8.1 已适配 |
| 差异丰度：DESeq2 / edgeR | r_analysis | ✅ | |
| 差异丰度：MaAsLin 3 | maaslin3 | ✅ | Nickols 2026 Nat Methods 为权威引用；abundance/prevalence 拆分呈现待增强（🟡） |
| 差异丰度：ALDEx2 / Songbird | aldex2, songbird | ✅ | |
| **差异患病率（贝叶斯）** | — | ❌ | DiPPER（Pelto 2026），需求池 P1 |
| 配对/纵向差检验 | paired_differential_test, icc_stability | ✅ | |
| 群落分型（enterotype） | enterotype | 🟡 | PAM+Jaccard/Bray-Curtis；JSD 距离、CH 选 k、新样本指派协议未支持（Gao 2026），需求池 P1 |
| **失调指数（MD-index）** | `dysbiosis_index` | ✅ | Gao 2026；第 2 轮上线（MW 双组筛选 + log 丰度比 + Box）。注意 dmi 模块是个体化指数，同名异物 |
| 功能预测 | functional_prediction, pathway_kegg | ✅ | |
| 菌株分析 | strain_analyzer | ✅ | |
| 溯源分析 | source_tracking | ✅ | |
| 个体化指数 | dmi | ✅ | Degree of Microbial Individuality |

### 2.2 代谢组

| 方法 | 平台模块 | 覆盖 | 备注 |
|---|---|---|---|
| 基础谱分析（PCA/alpha 类） | metabolome_pca, metabolome_alpha | ✅ | |
| 差异代谢物（t/Welch 系） | metabolome_marker | ✅ | |
| **OPLS-DA 标志物筛选（VIP）** | `opls_da` | ✅ | 代谢组学事实标准；第 3 轮上线（纯 Python NIPALS：R2Y/Q2Y + 置换检验 + VIP + S-plot，provenance 披露非 ropls） |
| 代谢物类别/通路富集 | pathway_kegg（微生物通路向） | 🟡 | HMDB 类别超几何富集（Zhang 2026）未注册，需求池 P1 |
| envfit 向量投影 | — | ❌ | PCA 上叠加环境/菌属向量（vegan::envfit），增强可视化，需求池 P2 |
| 样本量/功效估算 | — | ❌ | 教学设计辅助，需求池 P2 |

## 3. 跨组学关联

| 方法 | 平台模块 | 覆盖 | 备注 |
|---|---|---|---|
| 跨组学相关 | cross_correlation | ✅ | |
| Mantel / Procrustes | mantel_test, procrustes | ✅ | |
| 距离方差估计（per-site R²） | cross_site_permanova | ✅ | 与 Zhang 2026 PERMANOVA 方差分解对应 |
| **逐靶标 GBDT/LASSO 预测建模** | cross_omics_gbdt | ✅ | 嵌套 CV + 折内 Spearman 预选 + bootstrap R² CI，与 Zhang 2026 方法同构（可作验证基准） |
| **交互项 GBDT（协同效应）** | gbdt_interaction | ✅ | 第 5 轮上线：折内乘积交互（Spearman 对预筛 + 训练折中心化）+ 置换重要性三组分解（gut-only/oral-only/interaction），Zhang 2026 核心创新 |
| MOFA / DIABLO / O2PLS / sparse CCA / RGCCA | mofa, diablo, o2pls, sparse_cca, rgcca | ✅ | |
| RDA | rda | ✅ | |
| mmvec | mmvec | ✅ | Gao 2026 可作验证基准 |
| WGCNA | wgcna | ✅ | |
| **机制型整合（MIMOSA2，CMP 打分）** | — | ❌ | 知识驱动整合代表方法，需求池 P1（L） |
| mefisto（时空因子） | mefisto | ✅ | |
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

## 本轮缺口小结（→ 需求池）

- ~~P0：bidirectional_mediation ✅（第 2 轮）、dysbiosis_index ✅（第 2 轮）、opls_da ✅（第 3 轮）~~ **P0 已清空**
- **P1**：gbdt_interaction、metabolite_class_enrichment、differential_prevalence、mimosa2、enterotype JSD 增强
- **P2**：envfit 投影、power_analysis、maaslin3 prevalence 呈现增强
