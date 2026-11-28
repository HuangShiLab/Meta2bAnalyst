# 文献卡片：Pelto et al. 2026 — DiPPER（贝叶斯差异患病率分析）

- **标题**：DiPPER: A Bayesian approach to differential prevalence analysis with applications in microbiome studies
- **发表**：arXiv:2602.05938v2（2025-10-29 初版，2026 修订）；Bioconductor 包已上线（devel）
- **作者**：Pelto J, Auranen K, Kujala JV, Lahti L
- **入池路径**：工作流 C 发散检索，Lahti 团队（其 2025 Briefings in Bioinformatics 基准论文"Elementary methods provide more replicable results"出现在同一检索链）
- **类型**：方法学论文（可复用流程 + R 包 DiPPER）

## 方法学提取（摘要级，全文未精读）

- **任务**：差异**患病率**（differential prevalence）——组间"检出/未检出"模式的差异，与差异丰度互补。MaAsLin 3 的 IBDMDB 复现提示 77% 关联来自患病率，该信号维度独立成立。
- **原理**：贝叶斯二项/ Beta 建模患病率差异，给出后验效应量与可信区间；对稀疏、低测序深度数据比频率派检验更稳。
- **输入**：特征表（counts 或 presence/absence）+ 分组变量；**输出**：每特征患病率差的后验估计 + 区间 + 显著性。
- **实现**：R/Bioconductor DiPPER 包。

## 可落地（登记需求池）

- **differential_prevalence（差异患病率分析）**：与 ancom_bc/maaslin3 的丰度视角互补；可作为 microbiome_marker 的可选 test_method 或独立模块。依赖 R DiPPER（Bioconductor devel，镜像需安装）。开发量 **M**。优先级 **P1**。
- 与 maaslin3 prevalence 输出的关系：MaAsLin3 已能做 prevalence 关联，DiPPER 是专门的贝叶斯单变量版本，更轻、更易解释。二者可共存（专用 vs 多变量框架）。

## 备注

- 同团队 BIB 2025 基准结论"简单方法可复现性更好"对平台推荐策略有参考价值：recommend 端点在样本量小/效应不明时应倾向推荐 Mann-Whitney 类基础方法。
