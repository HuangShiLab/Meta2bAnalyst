# Meta2bAnalyst 模块开发需求池

> 核心资产，持续追加。条目去重后登记；状态机：待评审 → 待开发 → 开发中 → 已上线。
> 两个来源：① 文献驱动（工作流 B/C，下方主表）；② 用户反馈缺口（工作流 A，文末自动聚合区）。
> 最近更新：2026-12-03（第 12 轮：P1 三模块上线 + mimosa2 评估完成）。

## 文献驱动缺口（主表）

| 方法名 | 来源论文 | 组学类型 | 输入 | 输出 | 依赖工具包 | 预估开发量 | 优先级 | 状态 |
|---|---|---|---|---|---|---|---|---|
| bidirectional_mediation | Zhang 2026 Microbiome (10.1186/s40168-026-02405-w) | 微生物组×代谢组 | 两层丰度表 + 元数据协变量 | 中介三联体列表（间接效应+bootstrap CI+FDR）+ Sankey 图 | R mediation | M | **P0** | ✅ 已上线（第 2 轮；Spearman 预筛+OLS a·b+numpy bootstrap，纯 Python 实现） |
| dysbiosis_index (MD-index) | Gao 2026 Nat Commun (10.1038/s41467-026-74917-w) | 微生物组 | 丰度表 + 分组列 | 每样本失调指数 + 组间比较 | 无（纯 Python） | S | **P0** | ✅ 已上线（第 2 轮；含参考组名自动识别） |
| opls_da | Gao 2026 Nat Commun（代谢组事实标准） | 代谢组 | 代谢表 + 分组列 | VIP/载荷 + 得分图 + 三条件标志物列表 | R ropls（或 Python 近似需标注） | M | **P0** | ✅ 已上线（第 3 轮；容器无 ropls → 纯 Python NIPALS 实现，provenance 已披露） |
| gbdt_interaction | Zhang 2026 Microbiome | 跨组学 | 两层丰度表 | 交互贡献方差分解（gut-only/oral-only/interaction + CI） | sklearn（扩 cross_omics_gbdt） | M | P1 | ✅ 已上线（第 5 轮；折内乘积交互 + Spearman 对预筛 + 训练折中心化 + 置换重要性分组分解 + 单侧 R²>0 t 检验；gut×oral→代谢组 与 microbiome×metabolome→表型 双路径） |
| metabolite_class_enrichment | Zhang 2026 Microbiome | 代谢组 | 代谢表 + 元数据（或预计算显著列表） | 类别富集表（超几何+BH-FDR+fold，覆盖率披露） | 无（规则+字典注释 v1，用户 annotation 可覆盖） | S | P1 | ✅ 已上线（第 12 轮，平台第 62 模块；分类器对齐实测 p=1/C(15,5)） |
| differential_prevalence | Pelto 2026 (arXiv:2602.05938) | 微生物组 | 特征表 + 分组列 | 患病率差后验（beta-binomial Jeffreys + MC 95% CrI + BH-FDR） | 无（纯 Python，DiPPER-style 披露非 R 包） | M | P1 | ✅ 已上线（第 12 轮，平台第 63 模块） |
| mimosa2 | Noecker 2022 Bioinformatics (PMC8896604) | 微生物组×代谢组 | 特征表(+KEGG 注释) + 代谢表 | 微生物支配代谢物 + 物种贡献者 | R MIMOSA2 + AGORA/KEGG 参考库 | L | P1 | 🟡 评估完成（第 12 轮）：MIMOSA2 核心是"群落代谢能力模型（AGORA/KEGG 基因组尺度模型）→ CMP 代谢物贡献打分"，**参考库分发是硬前置**——AGORA2（~7,800 菌株 GSM，许可需逐菌株核对）或 KEGG 模型（非商业许可限制），容器需另装 cobrar/R 环境；纯 Python 复现（分数规划）为 L 量级。建议维持 P1 但排在 metabolite_class_enrichment/differential_prevalence 之后，先行项：①确认部署许可路线（AGORA2 vs KEGG vs 自带精简库）②或降级做"ko 丰度→通路贡献"近似版（M，复用现有 functional_prediction 的 KEGG 映射）。**维持待评审，动工前需用户确认参考库路线** |
| enterotype JSD 增强 | Gao 2026 Nat Commun | 微生物组 | 丰度表 | JSD 距离（对齐 scipy 精确）+ n_clusters="auto" CH 扫描 + medoid 指派协议（agreement 披露） | 扩 enterotype 模块 | S | P1 | ✅ 已上线（第 12 轮） |
| envfit 投影 | Zhang 2026 Microbiome | 可视化 | 特征表 + 元数据 | PCoA 向量叠加（R²+置换检验+质心+箭头图） | 无（纯 Python） | S | P2 | ✅ 已上线（第 13 轮，第 65 模块） |
| power_analysis | Gao 2026 Nat Commun（RCT 设计教学） | 通用 | 效应量或 pilot 数据 | 需要的每组样本量 + 功效曲线 | statsmodels | S | P2 | ✅ 已上线（第 13 轮，第 66 模块；d=0.8→n=26 锚点） |
| maaslin3 prevalence 呈现增强 | Nickols 2026 Nat Methods (10.1038/s41592-025-02923-9) | 微生物组 | 现有 maaslin3 输出 | abundance/prevalence 双家族（logistic presence/absence + 分族 BH + 完全分离守卫） | statsmodels | S | P2 | ✅ 已上线（第 13 轮；顺带修复 Arrow str dtype 致分类协变量空结果的真 bug） |
| SNM 批次校正（代理变量法） | 用户反馈（2026-11-28，工作流 A） | 微生物组 | 特征表 + 元数据（批次+生物协变量） | 联合似然代理变量归一化后的矩阵 | R snm 或 Python 复现 | M | P2 | 待评审（与 batch_correction 的 ComBat/ComBat_seq 方法学互补：SNM 联合建模未知混杂） |
| causal_effect（因果效应估计，双后端） | CausalPFN (Balazadeh et al., NeurIPS 2025) + MSM/IPTW 传统路线 | 跨组学 | treatment/分组 + 结局 + 协变量（纵向可加 subject/time） | ATE + 区间 + 平衡诊断 + 权重诊断 + 因果假设披露 | statsmodels IPTW（零新依赖）；CausalPFN（PyTorch 权重）待评估 | M→L | P2 | 🟡 IPTW backend 已上线（第 7 轮，平台第 61 模块：稳定化 IPTW + 截断披露 + subject 聚类 sandwich SE + Love plot/PS 重叠诊断）；CausalPFN backend 待 PyTorch+许可评估 |
| data_validator 增强：低丰度/IQR 过滤单列 | Gao 2026 Nat Commun（方法第 1 节） | 微生物组 | 特征表 + 元数据 | 独立的 pre-filter 报告步骤（过滤前后维度/丰度留存率披露） | 无（纯 Python） | S | P2 | 待评审（并入 data_validator 增强，不建独立模块——用户确认 2026-12-01） |

## 平台工程借鉴（非统计模块，源自 MetaboT 精读 2026-12-03）

> 来源：Bekbergenova et al., J Cheminformatics 18:146 (2026)，LLM 多智能体代谢组 KG 问答平台
> （83.67% vs 单次直问 8.16%；详见 docs/literature_pool/bekbergenova2026_metabot_jcheminf.md）。
> 借模式不借架构：其多智能体每问 5–8 次调用（≈22k tokens/$0.06），
> 我们单次调用 + 确定性校验成本约 1/10，维持现有架构。

| 借鉴项 | 现状/差距 | 开发量 | 优先级 | 状态 |
|---|---|---|---|---|
| 规划准确率基准（50 条中英文查询 × 参考计划，三档复杂度，自动评分，按模型分列） | scripts/planner_benchmark.py；首跑 F1=0.709 暴露 8 类缺陷 → 修复后 rule/production 双 **1.000**（46/46 + 拒答 4/4）；缺陷锁定 18 例 guard 测试 | M | **P1** | ✅ 已上线（第 10 轮；llm-only 单模型对比数据见 docs/planner_benchmark/） |
| 实体解析层（列名/分组水平/特征 ID：精确→归一化→模糊三级 + param_correction 溯源） | app/agent/entity_resolver.py 五级瀑布 + 歧义拒判 + dtype 约束；correction kind 细化溯源；顺带修复 causal reference_level 别名吞噬缺陷 | S-M | **P1** | ✅ 已上线（第 10 轮，21 测试） |
| 一步修复循环（失败步骤带错误上下文重解析一次，再失败诚实披露"数据真缺"） | 白名单修复（reference/site + 协变量过滤）+ repair 披露；分组/结局列保持诚实失败（Zhou 回归锁定） | S | P2 | ✅ 已上线（第 11 轮，8 测试） |
| 确认前成本预估（paper2agent 确认步骤显示预估 token/费用）+ 大结果 token 护栏 | plan-from-paper 响应含 llm_cost_estimate（实测均值）；interpret/润色接 24k 字符护栏 | S | P2 | ✅ 已上线（第 11 轮） |
| 代谢物实体落地（HMDB/KEGG ID 解析供解释层接地） | 解释层现为 KB 规则文本 | L | P3 | 待评审（与 metabolite_class_enrichment 共用 HMDB 注释表） |
| 发布纪律（评估版本 tag 归档 + 可复用基准 + 无 key 演示模式） | 论文/发布阶段执行 | S | P3 | 流程备忘 |

## 覆盖确认（不进需求池，仅 method_review.md 标注）

- MaAsLin 3 主框架 → 平台 `maaslin3` 模块 ✅（Nickols 2026 为权威引用）
- 逐靶标 GBDT 方差建模 → `cross_omics_gbdt` ✅（Zhang 2026 可作验证基准）
- mmvec → `mmvec` 模块 ✅（Gao 2026 可作验证基准）

## 本轮开发候选（工作流 D）

~~第 2 轮候选 dysbiosis_index、bidirectional_mediation~~ 与 ~~第 3 轮候选 opls_da~~ 均已上线。**P0 已清空。**

下一轮候选（P1）：metabolite_class_enrichment、differential_prevalence、
mimosa2（需先精读全文评估参考库分发成本）、enterotype JSD 增强。
（gbdt_interaction 已于第 5 轮上线并从候选移除）
实现方案（技术路线 + 接口设计 + 测试数据）将在动工前单独提交确认。

## 用户反馈缺口（paper2agent unmatched_analyses 提交）

> 此区由 `scripts/aggregate_feature_requests.py` 自动重写（标记内勿手改）。
> 下方首批条目为 2026-11-29 机制验收测试提交（student01），证明链路可用；
> 其中"SparCC 网络分析"平台实际已覆盖（network_sparcc），提示 LLM 偶有误判——
> 聚合时应人工复核后再进主表。

<!-- user-gap:begin -->

共 2 次提交，2 个去重条目。（自动生成于 2026-11-28，由 `scripts/aggregate_feature_requests.py` 更新）

| 排名 | 用户请求的分析 | 频次 | 用户数 | 组学类型 | 最近请求 |
|---|---|---|---|---|---|
| 1 | SparCC 网络分析 | 1 | 1 | microbiome | 2026-11-28 |
| 2 | SNM 批次校正 | 1 | 1 | — | 2026-11-28 |

<!-- user-gap:end -->
