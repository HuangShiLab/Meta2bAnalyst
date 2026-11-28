# 文献卡片：Nickols et al. 2026 — MaAsLin 3（Nature Methods）

- **标题**：MaAsLin 3: refining and extending generalized multivariable linear models for meta-omic association discovery
- **期刊/日期**：Nature Methods 23:554–564，2026-01-15（OA）
- **DOI**：10.1038/s41592-025-02923-9 · PMID: 41540124 · PMCID: PMC12982127
- **作者**：Nickols WA, Kuntz T, Shen J, Maharjan S, Mallick H, Franzosa EA, Thompson KN, Nearing JT, Huttenhower C
- **入池路径**：工作流 C 发散检索，锚点作者 **Huttenhower**（HMP2/HMP1 文献池论文的资深作者）
- **类型**：方法学论文（可复用统计框架 + R 包 biobakery/maaslin3）

## 方法学提取（摘要 + 官方教程核对）

| 方法 | 输入 | 统计原理 | 实现 | 平台覆盖 |
|---|---|---|---|---|
| 丰度关联模型 | 特征表 × 元数据 | 广义线性模型（GLM 公式解析），支持随机效应/交互/有序预测变量 | maaslin3 (R) | ✅ maaslin3 模块 |
| **患病率（presence/absence）关联** | 同上 | 与丰度模型联合检验：同一特征同时报丰度效应与患病率效应（IBDMDB 复现中 77% 关联来自患病率而非丰度） | maaslin3 (R) | 🟡 平台 maaslin3 模块透传包能力，但结果呈现是否区分 abundance/prevalence 需核对 |
| 组成性校正 | 同上 | 实验法（qPCR/spike-in 绝对定量）或计算法（total abundance scaling / median comparison） | maaslin3 (R) | 🟡 同上 |
| 对比检验 | 同上 | 有序预测变量 contrast tests + ANOVA 式组间检验 | maaslin3 (R) multcomp | 🟡 参数面未暴露 |

## 对平台的意义

- 本文是平台 **maaslin3 模块的权威引用**，方法学综述中该模块标注 ✅（已覆盖，引用本文）。
- 论文核心信息："77% 的关联体现在患病率而非丰度" —— 支持未来在报告/解读文案中引导用户关注 prevalence 信号。
- 可落地增强（登记需求池）：**maaslin3 结果呈现拆分 abundance/prevalence 两类关联 + contrast test 参数暴露**。开发量 S。优先级 P2。

## 备注

- 合成 + 真实数据基准显示优于主流差异丰度方法；可作为平台差异丰度方法选择引导（recommend 端点）的依据之一。
