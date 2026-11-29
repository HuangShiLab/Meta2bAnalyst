# 方法学侦察 Agent — 运行状态

> 每轮结束更新：本轮完成事项、新增需求条目、建议下轮切入点。

## 第 1 轮（2026-11-29）

### 本轮完成

- **状态初始化**：agent_state.md / requirement_pool.md / method_review.md / literature_pool/ 四个资产文件建立。
- **工作流 A（一次性开发任务）✅ 验收通过**：unmatched_analyses「提交需求」机制上线——
  前端确认卡引导文案 + 提交按钮（Agent.tsx）；后端 `POST /agent/feature-requests`
  记录结构化 JSONL（用户/时间戳/分析名/组学类型）；`scripts/aggregate_feature_requests.py`
  按频次聚合进需求池标记区。8 项单测通过；student01 实测提交 → 日志 → 需求池全链路验证。commit `b5bf3f0`。
- **工作流 B：P0 两篇精读完成**（各产出文献卡片 + 方法覆盖对照）：
  - Zhang 2026 Microbiome（跨部位微生物互作 × 血浆代谢组；PMC13181886 全文核对）
    → 新需求：bidirectional_mediation(P0)、gbdt_interaction(P1)、metabolite_class_enrichment(P1)
  - Gao 2026 Nat Commun（GDM 口腔微生物；PMC13469150 全文核对）
    → 新需求：dysbiosis_index(P0)、opls_da(P0)、enterotype JSD 增强(P1)、power_analysis(P2)
- **工作流 C：发散检索一轮**：
  - 锚点作者：Huttenhower、Shen X、Knight、Segata、Caporaso（文献池 6+2 篇）
  - 关键词：multi-omics integration / microbiome metabolome association / differential abundance / benchmark
  - 命中 8 篇，收录 3 篇（MaAsLin 3 · MIMOSA2 · DiPPER，均建卡），拒收 5 篇
    （LLM 基准 1、文献计量综述 2、纯应用 2）
  - 新需求：differential_prevalence(P1)、mimosa2(P1/L)、maaslin3 prevalence 增强(P2)
- **工作流 D**：method_review.md 初版（5 大类 60+ 方法，56 个已注册模块逐一标注 ✅/🟡/❌）；
  选出下一轮开发候选：dysbiosis_index + bidirectional_mediation（方案待确认）。

### 新增需求条目：11 个（P0×3、P1×5、P2×3，详见 requirement_pool.md 主表）

### 重要发现（影响平台叙事）

1. `cross_omics_gbdt` 与 Zhang 2026 的 GBDT 方法参数结构几乎同构 —— 该文可作模块验证基准。
2. MaAsLin 3 论文（Nickols 2026 Nat Methods）：IBDMDB 中 77% 关联来自**患病率**而非丰度 ——
   差异患病率是独立的信号维度，平台目前仅在 maaslin3 里隐含支持。
3. `dmi` 模块（Degree of Microbial Individuality）与 MD-index 同名异物，文档中已标注防混淆。

### 下轮切入点（建议）

1. **等确认**：dysbiosis_index + bidirectional_mediation 的实现方案（技术路线/接口/测试数据）——已备好，待用户拍板后动工。
2. P0 已清空，下一轮可从工作流 C 新收录的 3 篇中选 MIMOSA2 做全文精读（L 级开发量，先评估参考库分发成本）。
3. 把 Zhang 2026 的 unmatched_analyses 实测一遍 paper2agent（双向中介应被正确列入 unmatched，验证工作流 A 的真实数据入口）。

### 阻塞/风险

- DiPPER 仅在 Bioconductor devel，镜像安装需评估稳定性。
- MIMOSA2 的 AGORA/KEGG 参考库体积与许可需确认后再定分发方式。

## 第 2 轮（2026-11-29）

### 本轮完成

- **角色与自主授权固化**：角色文件 + 「总体目标与自主授权」写入托管 Skill
  `meta2banalyst-methodology`，后续轮次自动继承。
- **dysbiosis_index（P0）✅ 上线**：
  - `backend/app/services/dysbiosis_index.py`：Mann-Whitney 双组筛选富集/减少特征
    （P<0.05、min_prevalence=0.1）→ 相对丰度 log(Σ富集/Σ减少) MD-index → 组间 MW + plotly Box。
  - 参考组自动识别：显式 case/reference 优先，否则匹配 control/healthy/normal/hc/baseline/neg
    关键词，兜底字母序首级（首轮测试暴露字母序把 "case" 误判为参考，已修正并补测试）。
- **bidirectional_mediation（P0）✅ 上线**：
  - `backend/app/services/mediation_analysis.py`：Spearman 三联体预筛（三对 P<0.05，
    max_triplets=50 截断）→ 正/反双向 OLS a·b 间接效应 + numpy 自助法
    （n_bootstrap=500，百分位 CI，上限 _MAX_BOOT=5000）→ BH-FDR + CI 不含 0 双条件判显著
    → plotly Sankey（top-20 正向）。
  - 横断面非因果的解读边界写进 `statistics.interpretation`；df2 缺失/结局缺失诚实报错。
- **Agent 接线完成**：MODULE_REGISTRY 双 ModuleSpec（58 模块）、executor._MODULE_FUNCTIONS
  双分派、planner MODULE_KEYWORDS 中英文关键词路由、`dysbiosis_index` 进 _REFERENCE_MODULES
  （参考水平自动捕捉）。
- **测试**：test_dysbiosis_index.py（7 项，含已知真值富集/减少特征回收）+
  test_mediation_analysis.py（7 项，含已知 X→M→Y 链条正向显著回收）。
  新测试 14/14 通过；全量回归 551 passed / 1 已知 Redis LRU 环境失败 / 1 skipped（与基线一致）。
- **文档同步**：requirement_pool.md 主表两条 P0 → 已上线；method_review.md 两处 ❌ → ✅
  （Sankey 行一并勾选）；API /agent/modules 冒烟确认两个模块可见。

### 新增需求条目：0（本轮为落地轮）

### 下轮切入点（建议）

1. **opls_da（P0/M）**：代谢组事实标准；ropls（R）或 Python 近似需 provenance 标注。
2. 用 Zhang 2026 实测 paper2agent：双向中介上线后应不再进 unmatched_analyses，
   转为验证 plan-from-paper 能把 mediation 步骤正确串联（工作流 A→B 闭环验证）。
3. MIMOSA2 全文精读，评估 AGORA/KEGG 参考库分发成本（P1/L）。

### 阻塞/风险

- 中介分析为横断面关联推断，已在输出披露；论文中需明确表述避免因果过度声明。
- GHCR 包公开性仍待用户在 GitHub 包设置里确认（v0.9.0 分发前置）。

## 第 3 轮（2026-11-29）

### 本轮完成

- **opls_da（最后一个 P0）✅ 上线 —— 需求池 P0 全部清空**：
  - 技术路线决策：容器 R 4.4.2 无 ropls（有 mixOmics，但其无 OPLS-DA）→
    采用纯 Python NIPALS 实现（Trygg & Wold 2002 算法逐行对应），
    provenance 写入 `statistics.provenance` 明确披露非 ropls。
  - `backend/app/services/opls_da.py`：1 预测成分 + ≤2 个 Y-正交成分；
    Pareto/UV/center 三种标度（Pareto 为代谢组默认）；k-fold R2Y/Q2Y；
    Q2Y 置换检验（默认 200 次，上限 2000）；VIP（单预测成分简化式）；
    S-plot（协方差 vs 相关性）；得分图/VIP 条形图/S-plot 三联 plotly 输出。
  - 参考组识别复用 dysbiosis_index 的 control/healthy 启发式；显式标签优先。
  - 零方差特征剔除并披露数量；分层 CV 折数按小组样本数自动收缩。
- **Agent 接线**：MODULE_REGISTRY 第 59 个模块（data_type 参数支持路由到代谢组层）、
  executor 分派（df.T → samples×features）、planner 中英文关键词、_REFERENCE_MODULES。
- **测试**：test_opls_da.py 11 项全过——植入分离数据 R2Y>0.7/Q2Y>0.5/置换 p<0.1、
  8 个植入判别特征 ≥6 个进 VIP top-8、无信号数据 Q2Y 低且置换不显著（防过拟合误报）。
  全量回归 **562 passed** / 1 已知 Redis LRU 环境失败 / 1 skipped。
- **文档同步**：requirement_pool 主表 P0 全部 ✅；method_review OPLS-DA ❌ → ✅；
  API /agent/modules 冒烟确认。

### 新增需求条目：0（落地轮）

### 下轮切入点（建议）

1. **paper2agent 闭环验证**（建议优先）：用 Zhang 2026 实测 plan-from-paper——
   双向中介上线后应不再进 unmatched_analyses，验证「文献方法 → 平台模块」串联正确性
   （工作流 A→B 闭环，直接服务论文叙事）。
2. P1 开发：gbdt_interaction（Zhang 2026 交互 GBDT，与既有 cross_omics_gbdt 同构扩展）。
3. MIMOSA2 全文精读，评估 AGORA/KEGG 参考库分发成本（P1/L）。

### 阻塞/风险

- opls_da 为自研 NIPALS 实现：已用合成数据验证统计性质，但发表关键分析建议
  与 ropls 交叉核对（provenance 已写明）；后续若容器补装 ropls 可加 R 后端切换。

## 第 4 轮（2026-11-29）：paper2agent 闭环验证

### 本轮完成

- **llm_client 429 退避重试（实测暴露的健壮性缺口）**：实测 Zhang 2026 plan-from-paper
  时 LLM 端点持续 429，原 chat() 无重试直接 502。新增：Retry-After 头优先 +
  10/30/60s 有界退避（429/5xx，上限 3 次，独立计数不挤占 budget 重试），
  持续限流时诚实报错而非静默返回 None。6 项单测全过（test_llm_client_retry.py）。
- **确定性闭环验证（不依赖 live LLM）✅**：
  - test_plan_from_paper.py 新增 2 项：`_render_module_list()` 目录必须包含
    bidirectional_mediation/dysbiosis_index/opls_da 及其参数契约（防回归把模块弄丢）；
    Zhang 风格 LLM 响应中 mediation 步骤必须 validate 成可执行计划步。
  - Zhang 2026 固化进 paper2agent CI 回归：`fixtures/paper_plans/zhang2026_multisite.json`
    （13 个方法学章节 → 7 步计划；core microbiota、HMDB 富集、envfit、验证队列等
    无模块章节明确记为 unmatched），TestZhang2026Plan 3 项**真实执行**全过——
    中介步骤在植入 g__Genus0→Met0→phenotype 链的数据上完成并**回收显著正向路径**，
    输出含横断面非因果披露；GBDT/相关网络步骤完成；7 步全账（failed=0）+ PDF 报告生成。
  - 调试中确认两个数据设计要点（已写入测试注释）：①中介 forward 效应要求结局依赖
    中介变量（Y→X→M 方向不可识别）；②data_validator 拒绝负值，植入信号需加偏移。
- **全量回归：573 passed / 1 已知 Redis LRU 环境失败 / 1 skipped**（562+11 新增）。
  注意：套件总时长已升至 ~18 min，paper2agent 回归（GBDT 密集）是主要耗时项，
  后续可考虑给重计算步骤加 pytest slow 标记分层。

### 未完成（转下轮/定时任务）

- **Zhang 2026 live plan-from-paper**：LLM 端点 429 持续（本机会话与后端共用账号额度），
  有界退避后仍被限流。fixture 已按「预期映射」手写并在 note 中标注，待限流窗口
  （如夜间）捕获真实 LLM 输出替换，并核对与预期映射的差异。
- 每 2 天进展汇报定时任务：待用户确认额度消耗后创建。

### 下轮切入点（建议）

1. 限流窗口完成 Zhang 2026 live 捕获，替换 fixture note（闭环验证最终一环）。
2. P1 开发：gbdt_interaction（Zhang 2026 交互 GBDT）。
3. MIMOSA2 全文精读（P1/L，先评估参考库分发成本）。
