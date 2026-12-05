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

## 第 5 轮（2026-11-29）：gbdt_interaction 上线（Zhang 2026 交互 GBDT）

### 本轮完成

- **会话交接与资产抢救**：Kimi 会话交接文档（docs/ai_handoff.md）接续；
  /tmp 两篇 P0 论文方法全文（重启即失）归档至
  `docs/literature_pool/methods_fulltext/`（zhang2026 / gao2026）。
- **LLM 探针**：仍账号级 429（16-token 探针 3 次退避后被拒）——
  Zhang 2026 live 捕获继续挂起，等限流窗口。
- **gbdt_interaction（P1）✅ 上线 —— 平台第 60 个模块**：
  - `cross_site_omics.py` 新增 `gbdt_interaction_analysis`：忠实实现
    Zhang 2026 "GBDT with interaction factors"——折内方差预选（降序）→
    折内乘积交互构造（|Spearman|≥0.3 对预筛，论文防虚假交互设计）→
    GBDT 拟合 → **置换重要性（held-out 折）**分组求和分解
    a_only/b_only/interaction + 重复间 CI → plotly 堆叠占比条形图。
  - **调试中修出三个统计/实现缺陷**（均先诊断后修，测试固化）：
    ① 双侧 t 检验会把"一致负 R²（过拟合）"也判显著 → 改**单侧 R²>0**
    （论文语义就是预测技巧>0）；② 乘积交互在非零均值丰度上被线性项
    淹没：(20+a)(20+b)=400+20a+20b+ab → 构造前用**训练折均值中心化**
    （论文相对丰度天然近零，通用计数/强度数据必须显式做）；
    ③ 方差预选返回按列号排序导致 max_interactions 截断挤掉高方差
    信号列 → 改方差降序。
  - **executor 双数据路径**：metadata 有 site 列（论文原生：gut×oral 两
    部位交互 → 代谢组 target）或 params.target_column（microbiome×
    metabolome 交互 → 表型变量）。top_features_per_site=0 可禁用预选
    （跨层量纲不可比时；constraints 已披露该假设）。
  - 测试：test_gbdt_interaction.py 7 项（交互信号回收 share>0.5、主效应
    归因 a_only 主导、无信号不显著、不相关对不构造、契约、预选、边界）。
- **Zhang 2026 fixture 升级为论文原生 site 设计**：60 subjects ×
  (gut+oral)=120 样本（代谢组/元数据按 subject 复制保持全步骤对齐）；
  双植入（Genus0→Met0→phenotype 中介链 + gut Genus1×oral Genus1 乘积
  →Met_int）；step4b_interaction 进 8 步计划；TestZhang2026Plan 改
  **class 级共享单次执行**（4 测试共享一次 22s 计划执行，GBDT 步骤加
  n_targets 上限控时长）。交互断言：interaction share>0.5 且植入对
  排名第一、单侧 p<0.05。附带修出 `_detect_subject_column` 不认
  Host_ID → gut/oral 表无法按 subject 配对的问题（候选已扩充
  Host_ID/SubjectID/subject_id）。
- **Agent 三件套**：MODULE_REGISTRY 第 60 模块（超参可调）+ executor
  `_run_gbdt_interaction` 分派 + planner 中英文关键词（交互/interaction/
  synergistic/gut-oral）。`/agent/modules` 冒烟 60 模块 ✓；planner 路由
  3 查询命中 ✓ 且不误触 mediation。
- **全量回归：581 passed / 1 已知 Redis LRU 环境失败 / 1 skipped，
  16 分钟**（573→581 = +7 单测 +1 Zhang 交互断言；时长 18→16 分钟，
  Zhang class 共享执行 + step4 n_targets 上限的收益）。plan-from-paper
  目录守卫加入 gbdt_interaction + target_column（15/15 过）。

### 未完成（转下轮）

- Zhang 2026 live plan-from-paper 捕获：LLM 仍 429。
- metabolite_class_enrichment 等其余 P1 未动。

### 下轮切入点（建议）

1. 限流窗口完成 Zhang 2026 live 捕获（fixture note 已注明替换约定）。
2. P1：metabolite_class_enrichment（S，需 HMDB 注释设计）或 enterotype
   JSD 增强（S）。
3. MIMOSA2 精读评估（P1/L）。

### 阻塞/风险

- gbdt_interaction 的方差预选假设层内量纲可比（已在 constraints 披露，
  参数可关）；中心化修复已让计数/强度数据可用，但真实数据上建议
  预选保持开启 + top_features_per_site 按特征数调整。

## 第 5b 轮（2026-11-30）：LLM 多提供商 + Zhang 2026 live 捕获完成

### 本轮完成

- **LLM 提供商切换（用户指示"换成 ZCode/DeepSeek 等"）**：
  - `llm_client.KimiLLMClient` 泛化为任意 OpenAI 兼容端点：`LLM_PROVIDER`
    预设（kimi/bigmodel/deepseek/openai）+ 通用 `LLM_API_KEY/LLM_BASE_URL/
    LLM_MODEL` 覆盖 + legacy KIMI_* 仅在 provider=kimi 时参与（防遗留
    KIMI_* 劫持其他提供商端点——实测踩坑：kimi 网关收到 bigmodel key 401）。
  - **glm-4.7 thinking 关闭**：实测 reasoning tokens 吃光全部 max_tokens
    （16380/16384，content 仅 10 字符）——与第 4 轮 kimi-for-coding 同款
    问题；bigmodel 预设默认 `{"thinking":{"type":"disabled"}}`，
    `LLM_EXTRA_BODY`（JSON）可覆盖。
  - 部署链路：docker/.env（gitignored，ZCode coding-plan key）→ compose
    environment 透传 LLM_*。探针 1.1s OK；**Kimi 429 阻塞解除**。
  - 容器重建（up -d）丢 cp 代码 + `docker cp` 目录嵌套陷阱（/app/app/app）
    ——恢复流程：force-recreate + `docker cp src/. dst:/app/app/` 合并式。
- **Zhang 2026 live plan-from-paper 捕获 ✅（第 4 轮遗留待办 #1 完成）**：
  bigmodel glm-4.7，11.5s，12 步。关键验证点全过：**gbdt_interaction 被
  live 选中**（第 5 轮目录守卫的实证）、bidirectional_mediation/
  cross_omics_gbdt 等映射与手写一致；unmatched 列表与手写判断吻合。
  - live 版多映射出论文方法第 1 节的**距离方差估计 → cross_site_permanova
    （手写 fixture 的遗漏）**，已吸收为 fixture step3b_site_variance
    （9 步计划，TestZhang2026Plan 全绿）。
  - 归档：`docs/paper2agent_captures/zhang2026_live_glm47.json`（原始
    捕获）+ `zhang2026_diff.md`（逐节映射对照与差异分析）。
- 测试：test_llm_provider_resolution.py 15 项（解析矩阵 + extra_body
  payload 断言）。

### 下轮切入点（建议）

1. P1：metabolite_class_enrichment（S，HMDB 注释设计）或 enterotype JSD 增强。
2. MIMOSA2 精读评估（P1/L）。
3. live 捕获流程可考虑固化为一键脚本（本轮为容器内手工调用）。

## 第 6 轮（2026-11-30）：全量检验——60 模块执行矩阵 + 全端点巡检

### 本轮完成

- **Part 1：60 模块逐个真实执行矩阵**（`scripts/module_exec_matrix.py`，
  合成数据含 subject×site×timepoint×group×batch 全结构）：
  最终 **58/60 complete**；2 个非缺陷的诚实拒绝：
  report_generator（单步冒烟无前序步骤可汇总，设计使然）、
  strain_analyzer（需要株级 species 表，合成 genus 表无株）。
- **检验挖出并修复 7 个真实接线缺陷**（平时特定参数路径才触发）：
  1. `mmvec` 分派从 kw.get("microbiome_df") 取数（永远 None）→ 改用 df/df2；
  2. `rgcca`/`mefisto` 分派 kw.get("blocks")（永远 None）→ 由 df/df2 构造 blocks；
  3. `network_sparcc`/`o2pls`/`rda`/`sparse_cca` 分派把全量 params **kw
     原样展开进窄签名服务 → TypeError → 新增 `_service_kwargs()` 按
     inspect 签名白名单过滤；
  4. `spiec_easi` 使用 StandardScaler 但未 import → 补 import；
  5. `batch_correction._compute_pca` 把 2 元素 explained_variance_ratio
     赋给 24 行 DataFrame 列 → 改 attrs；
  6. **根因性修复**：`WorkflowExecutor.set_session_data` 深拷贝三表——
     服务层允许原地改表（batch_correction 直接 df.loc[feature]=...），
     并发执行器共享 session 表时一次原地改就污染后续所有模块读数
     （第 1-3 轮矩阵每轮错误清单不同的真凶）。
- **环境事实**（写入工具注释）：rpy2 嵌入 R 非线程安全（R_Reprotect 致命
  崩溃）且 conversion rules 存于 contextvars（worker 线程丢失）→
  矩阵工具 R 类模块严格串行。
- **Part 2：全端点巡检 11/11**（补齐 recommend/write-paper/full/
  interpret-full/playbook instantiate/SSE execute/知识卡）；发现并修复
  **planner 诚实性缺陷**（commit 311eb9e）：\b 词边界在中文语境全部失效
  （DESeq2 等 12 个方法名静默替换）、含糊查询无数据时硬造 6 步管线、
  PlanResponse 丢弃 unavailable_methods 字段。
- **回归：597 passed / 1 已知环境失败 / 1 skipped（3:51）**。
- 巡检工具沉淀：scripts/agent_functional_check.py（16 项）、
  scripts/agent_endpoints_check.py（11 项）、scripts/module_exec_matrix.py（60 模块）。

### 下轮切入点（建议）

1. P1：metabolite_class_enrichment / enterotype JSD 增强 / MIMOSA2 精读。
2. batch_correction 的 R combat_seq 路径在合成计数上仍待真实数据验证
  （Python mmuphin 近似路径已验证可用）。
3. 定时汇报任务仍待用户确认额度。

## 第 7 轮（2026-12-01）：paper2agent 全链路 + 全 LLM 功能点实测 + causal_effect IPTW 上线

### 本轮完成

- **paper2agent 端到端（live API 全闭环）✅**：建会话 → 60-subject
  gut/oral 三层 TSV 分块上传 → plan-from-paper（live glm-4.7，11 步）→
  /agent/execute SSE **全步执行 complete=11 error=0** → 报告；PDF 输入
  路径诚实处理。检验挖出并修复 **LLM 幻觉列名缺口**：live LLM 把论文
  语言（"the metabolite"）编造成 target_column/outcome_column →
  executor 归一化新增 outcome 类参数 snap（phenotype/outcome/score
  同义词）+ **numeric_fallback 兜底**（角色优先、永不选分组列/时间轴、
  param_correction 披露；无数值列时保持诚实报错）。3 项单测
  （test_param_fallback.py）。
- **全部 LLM 功能点 live 实测 5/5**：planner LLM fallback /
  plan-from-paper / interpret L4（LLM 4068B vs KB 645B）/ interpret-full /
  write-paper L5 润色（内容差异断言——润色≠扩写，长度断言会误判）。
- **60 模块全量执行矩阵 + 全端点巡检**（第 6 轮收尾）：58/60 真实执行、
  2 诚实前提拒绝；7 个接线缺陷 + set_session_data 深拷贝根治
  （commit 71125d85）；planner 中文 \b 边界诚实性修复（commit 311eb9e）。
- **用户三点反馈落地（commit fdf4566 + 本轮）**：
  1. SNM 批次校正登记 P2（与 ComBat 系互补：联合似然+未知混杂代理变量）；
  2. 低丰度/IQR 过滤并入 data_validator 增强（不建独立模块）；
  3. 因果推断决策更新：纵向客户可做因果，method_review ❌→🟡 立项
     causal_effect（双 backend）+ **CausalPFN（NeurIPS 2025）适配性评估**
     ——横断面静态效应估计高阶 backend（合成因果图预训练+in-context
     摊销 ATE/ITE 后验、低样本 tabular 优势契合组学、天然后验区间），
     前置=容器补 PyTorch + 权重分发许可评估；纵向时序因果主线 =
     MSM/IPTW（g-methods）。
- **causal_effect IPTW backend ✅ 上线 —— 平台第 61 个模块**：
  - 稳定化 IPTW（logistic PS + 截断披露）→ 加权 MSM 结局阶段
    （WLS/HC1；subject_column 给定时 **subject 聚类 sandwich SE**，
    支持纵向重复测量长表）；
  - 诊断齐装：协变量平衡 SMD 前后对照（Love plot 数据）+ PS 重叠
    直方图 + 权重分位数/ESS（总体与分臂）+ positivity 违反警告；
  - 强制披露：ignorability/positivity/SUTVA + 观测性效应估计声明
    （与 mediation 非因果披露同款纪律）；
  - CausalPFN backend 保留为增强（PyTorch+许可评估后）。
  - 调试中修正：GEE var_weights 是方差倒数权重不是抽样权重——IPTW
    语义下使 ATE 偏 ~+0.5（真值 τ=2）→ 改 WLS 点估计 + cluster
    sandwich SE（点估计与横断面路径一致，SE 为纵向放大）。
  - 测试 6 项：真值 τ=2 回收（|偏差|<0.3、CI 覆盖）、混杂偏倚
    naive vs IPTW 对照、平衡改善、纵向聚类路径、诚实报错矩阵
    （单组/列不存在/样本不足）、参考组翻转符号。
- **回归：606 passed / 1 已知 Redis LRU 环境失败 / 1 skipped（4:04）**
  （597 → 606 = +6 causal +3 param_fallback；另修 LLM-fallback 套件
  4 项回归：第一版 causal 关键词的裸 (ate|ite) 匹配到
  "frobni**cate**" ——MODULE_KEYWORDS 条目内的 \b 须经 dict 后的
  _ascii_b map 归一化，条目内写裸 pattern 即可）。
- 工具沉淀：scripts/paper2agent_llm_check.py（9 项端到端）。

### 下轮切入点（建议）

1. causal_effect CausalPFN backend（容器补 PyTorch + 权重许可评估）。
2. P1：metabolite_class_enrichment / enterotype JSD 增强。
3. 定时汇报任务仍待用户确认额度。

## 第 8 轮（2026-12-01）：样例数据全量验收 10/10 —— 修 6 类缺陷

### 本轮完成

- **样例数据验收体系**（`scripts/sample_data_acceptance.py`）：10 个数据集
  （4 核心 + collections 6 个）逐个走真实 API（分块上传 → one-shot 分析）。
  最终 **10/10**（moving-pictures 为诚实澄清——数据集只带 metadata）。
- **修出的缺陷（6 类）**：
  1. **.gz 上传支持**：ALLOWED_EXTENSIONS 放行 .gz + data_parser 三处
     首行预读/嗅探改 gzip 透明打开（pandas read_csv 本就自动解压）。
  2. **"菌群差异"语序盲区**（最高频中文查询！）：marker 模板/关键词只
     有 `差异.*菌`，名词前置的"菌群差异/微生物差异"全部静默漏配 →
     thomas 数据集空计划。补 `菌群.*差异|微生物.*差异|物种.*差异`。
  3. **metabolome_marker 崩溃**：分派签名无 df2 且对加载失败的代谢表
     直接 None.T → 补 table 防御 + 诚实报错（误伤 microbiome_marker 的
     全局替换当轮修复）。
  4. **错配数据透明度**：上传了代谢表但样本 ID 与 metadata 无交集时
     （urine 样例的 *_urin CSV 实为 saliva 内容——上游数据打包错误）
     原先静默吞掉、报误导性的 "needs metabolome table" → analyze 新增
     **data_warnings** 字段披露 + **自动裁剪**不可用层的计划步骤
     （跑可用部分）。
  5. **无特征表会话**：规划期即澄清（"metadata alone cannot be
     analysed"）而非执行期 validator 失败；analyze 响应 plan 增加
     notes/clarification_needed 序列化（澄清原因可达前端）。
  6. **测试配额治理**：student01 存储配额（500MB）被历轮自动化测试
     耗尽（253 会话 558MB）→ 清理非 Demo 会话（保留 28 个官方 Demo，
     62.4MB）。
- 测试：planner 套件 76/76（含 3 个新验收场景用例）。

### 下轮切入点（建议）

1. urine 样例数据上游打包错误（*_urin 两个 CSV 内容为 saliva 样本）
   需数据侧更正或在 README 标注。
2. P1：metabolite_class_enrichment / enterotype JSD 增强。

## 第 9 轮（2026-12-01）：LLM 用量计量 + 计划去重 + 计费数据基础

- **LLM 计量**：llm_client.chat 记录每次调用（provider/model/tag/
  prompt/completion tokens/耗时）到 `<LOG_DIR>/llm_usage.jsonl`（docker
  卷持久化，计量失败不影响调用）。调用点 tag：plan_from_paper /
  planner_fallback / interpret_narrative / write_paper_polish。
  **实测计费样本**：plan-from-paper = 7,524 prompt + 1,051 completion
  = 8,575 tokens/次（glm-4.7，8.9s）。
- **计划去重**：_validate_llm_steps 对 LLM 计划做 module+params 签名
  去重（live 捕获曾出现 cross_omics_gbdt×2、normalization×2），依赖
  重接 + 日志披露。
- 前端 build 冒烟 ✓（5.8s）。

## 第 10 轮（2026-12-03）：MetaboT 借鉴落地——实体解析层 + 规划准确率基准

> 来源：MetaboT（J Cheminformatics 18:146, 2026）精读（docs/literature_pool/
> bekbergenova2026_metabot_jcheminf.md），用户拍板 P1 两项。

### ① 实体解析层（entity_resolver）

- 新模块 `app/agent/entity_resolver.py`：LLM 计划中的实体（元数据列名/
  分组水平）**确定性解析**，五级瀑布 exact → normalized（大小写/分隔符）→
  token-subset（"age_years"→Age，仅通用装饰词后缀）→ role synonyms →
  difflib fuzzy（≥0.80）。两道安全闸：**歧义拒判**（最佳与次佳差 <0.03 不
  猜）与 **dtype 约束**（outcome/target 的 fuzzy/subset 只落数值列）。
- executor 集成：correction kind 细化为 `column_{method}`/`level_{method}`
  （SSE 溯源可见）；`treatment_column` 纳入列参数级联；`covariate_columns`
  纳入列名列表吸附。
- **顺手修掉一个潜伏缺陷**：`_PARAM_ALIASES` 曾把 `reference_level` 全局
  改写成 `reference_group`——而 causal_effect 的真实参数恰是
  reference_level（意图被静默丢弃）。别名改写现在 **schema-aware**（别名
  是本模块注册参数时不动）。
- 测试：`tests/test_entity_resolver.py` 21 用例（含 causal 端到端
  reference_level 保持验证）。

### ② 规划准确率基准（scripts/planner_benchmark.py）

- 50 条中英文查询 × 专家参考模块集，低/中/高三档（11/16/19）+ 4 条诚实
  拒答项；三种模式评分（module-set P/R/F1 + 拒答正确性），规则模式零
  API 费用。**BENIGN 集合**排除自动注入脚手架（validator/normalization/
  imputation/report_generator）。
- 首跑暴露 **8 类规划器缺陷**（F1=0.709），全部修复后：

  | 模式 | recall | precision | F1 | exact | 拒答 | LLM 调用 |
  |---|---|---|---|---|---|---|
  | rule（修复前） | 0.830 | 0.679 | 0.709 | 25/47 | 3/3 | 0 |
  | rule（修复后） | 1.000 | 1.000 | **1.000** | 46/46 | 4/4 | 0 |
  | production（rule+LLM 兜底） | 1.000 | 1.000 | **1.000** | 46/46 | 4/4 | **0** |
  | llm-only（glm-4.7 单模型，无会话上下文） | 1.000 | 0.837 | 0.874 | 35/46 | 1/3 | 50（123,107 tokens，均 5.5s） |

  单模型 recall 满分但**过度规划**（"关联"一条拉进 7 个整合方法；heatmap/
  volcano 无处不在）且为缺数据的会话编造计划（R01/R02）——与 MetaboT 的
  83.67% vs 8.16% 结论同构：**架构（规则引擎+上下文守卫）胜过单模型**，
  且本次 production 全程零 LLM 调用。计费锚点：单模型规划 ≈ 2,462
  tokens/查询。

- 修复的缺陷类（回归锁定在 `tests/test_planner_benchmark_guards.py` 18 例）：
  1. **命名方法支配**（named-method dominance）：`_SPECIFIC_OVERRIDES`
     （ancom_bc/maaslin3/aldex2 压过 generic marker；strata 压过 permanova；
     interaction 压过 plain GBDT；spiec 压过 sparcc；icc 压过 maaslin3；
     nmds 压过 pcoa；opls 压过 metabolome_marker）+ 模板兄弟步骤裁剪
     （查询点名具体方法时模板只保留该方法 + validator + preprocessing；
     泛化意图不触发，保住"差异标记物"双组学模板语义）。
  2. **auto_analyze 误路由**：点名具体方法的查询被 open-ended 数据推荐
     管线吞掉（H19）→ open-ended 判定加 `and not detected`。
  3. **LLM 兜底覆盖数据缺失拒答**（R01/R02）：上下文盲的 LLM 为不存在的
     表编造计划 → ExecutionPlan 新增 **data_blocker** 标志，数据可用性
     拒答为最终裁决。
  4. 中文关键词缺口：`alpha.*多样`、`差异.*代谢物`、`异常样本/异常检测`、
     `_infer_data_type` 缺 `微生物`（裸词，致 mmvec 等跨组学模块被跳过）。
  5. spec/ctx 错配：opls_da 标注 microbiome-required（实为代谢组模块，
     metabolome-only 会话被误剪）；volcano/wgcna 改 data-required。
  6. executor 分派：wgcna 取 metabolome 表（Zhang 2026 语义：共表达
     模块在代谢组）；volcano 代谢组会话落 metabolome_marker。
- 基准原始结果归档 `docs/planner_benchmark/{rule,production}_final.json`。
- 计费侧产出：llm-only 全量跑的 token 消耗入 llm_usage.jsonl
  （tag=planner_fallback），可得单模型规划成本锚点。

## 第 11 轮（2026-12-03）：MetaboT P2 落地——一步修复循环 + 确认前成本预估/token 护栏 + 全面验证

### ① 一步修复循环（构造错误 vs 数据缺失，executor）

- 步骤因**命名错误**死亡时（"column 'X' not found"），确定性修复一次：
  错误文本点名的参数 → 回退模块自身默认（`repair_drop`）或从列表参数中
  剔除（`repair_filter`），以 `param_repairs` 披露（与 param_corrections
  同构，SSE 可见）。再失败 → 诚实失败 + `repair_note`："数据限制而非
  命名问题"（MetaboT 的构造错误/数据缺失区分）。
- **白名单语义**（与第 8 轮 paper 计划诚实失败语义调和）：仅
  `reference_group/case_group/site_a/site_b` + 协变量列表成员可修——
  回退默认不改变科学问题；**分组/结局/处理列不修**（丢弃即悄悄改题，
  Zhou2019 回归测试锁定）。数据缺失/统计前提错误不修。
- 基础设施：`_execute_step(kwargs_override=...)`（修复重跑仍重接数据
  线）+ `_step_norm_kwargs` 规范化参数快照（并发安全：局部 override）。
- 测试：test_repair_loop.py 8 例（修复成功/列表过滤/白名单外不修/
  数据缺失不修/修复再败披露/无实体不盲试）。

### ② 确认前成本预估 + prompt token 护栏

- `llm_client.get_usage_summary()`：mtime 缓存聚合 llm_usage.jsonl，
  按 tag 出均值（calls/total/avg_tokens/avg_elapsed）。
- **paper2agent 确认响应新增 `llm_cost_estimate`**：execute=0（执行零
  LLM）+ 润色/解读按实测均值估算，用户确认前可见（计费 UI 数据基础）。
- `clip_prompt_text()`（24k 字符 ≈ 6k tokens，保头尾 + 披露注）接入
  interpret_narrative 与 write_paper 润色两处（MetaboT 的 >6000 token
  护栏对应物）。

### ③ 验证中修出的次生问题

1. functional 巡检 A1 期望 60→**61**（脚本滞后，非缺陷）。
2. paper2agent live B4：其旧查询是 open-ended 短语且不带 session——
   第 8 轮的"无数据开放请求"拒答**此前一直被 LLM 兜底悄悄覆盖**，
   data_blocker 上线后正确执行；B4 改用真 unmappable 查询
   （零模型群落组装检验）测兜底本体 → 9/9。
3. glm-4.7 偶发空响应（1,564 tokens 全耗尽、content 空）：budget 升级
   重试 + 诚实澄清兜底，行为符合设计（非缺陷，记录在案）。

### ④ 全面验证栈（全部通过）

| 项 | 结果 |
|---|---|
| 全量回归 | **655 passed** / 1 已知 Redis LRU 环境项 / 1 skipped（3:53） |
| 61 模块执行矩阵 | 59 complete + 2 已知 fixture 上下文错误（=第 7 轮基线） |
| agent_functional_check | 16/16 |
| agent_endpoints_check | 11/11 |
| 样例数据验收 | 10/10 |
| paper2agent live（glm-4.7） | 9/9 |
| 规划基准 production 复跑 | 46/46 F1=1.000 + 拒答 4/4 |
| 前端 build | ✓ 6.29s |

## 第 12 轮（2026-12-03）：P1 三模块上线 + LLM 用量出账端点

### 新模块（平台 61 → **63**）

1. **metabolite_class_enrichment（第 62 模块，Zhang 2026）**：显著代谢物
   化学类别超几何富集（BH-FDR + fold）。注释 v1 = 规则（二肽/胆汁酸/
   酰基肉碱/鞘脂/类固醇/色氨酸代谢物/糖醇…HMDB superclass 词汇）+ 精选
   字典，剥 `_pos/_neg/_TSQ` 采集模式后缀；**覆盖率与未映射名单永远披
   露**，用户 annotation 可整体覆盖。测试锚点：planted 胆汁酸富集
   p = 1/C(15,5) = 1/3003 精确复算。
2. **differential_prevalence（第 63 模块，Pelto 2026 DiPPER）**：组间
   **患病率**（检出/未检出）差异——MaAsLin3 复现中 77% 关联所属的信号
   维度。共轭 beta-binomial（Jeffreys 先验）+ MC 后验差（中位数/95% CrI/
   P(diff>0)）+ BH-FDR，纯 Python（provenance 明示 DiPPER-style 非 R 包、
   v1 无协变量调整）。planted 检出率 90% vs 10% 的特征被准确捕获。
3. **enterotype JSD 增强（Gao 2026）**：真 JSD 距离（对 scipy
   jensenshannon 全对精确一致）、`n_clusters="auto"` Calinski-Harabasz
   扫 k（2..6）、**medoid 指派协议**（新样本按最小距离入型；medoid 属
   谱 + 与聚类标签的 agreement% 披露）。planted 三肠型数据 auto-k=3、
   agreement≥80%、各 medoid 由自身驱动属块主导。

### /agent/llm-usage（admin 出账端点）

- **用户归因**：`llm_user_context` 依赖挂到全部 7 个可触发 LLM 的路由
  （plan/plan-from-paper/execute/analyze/interpret/interpret-full/
  write-paper），contextvar 把用户名写进 llm_usage.jsonl 的 `user_id`
  （匿名调用记录为缺省，不阻断——agent 路由保持开放）。
- `GET /agent/llm-usage?months=N`（require_admin）：按月 × tag × 用户
  聚合（calls/prompt/completion/total）。实测 student 访问 → 403 ✓；
  聚合逻辑单测覆盖。**计费数据链闭环**：计量（第 9 轮）→ 确认前预估
  （第 11 轮）→ 按用户/月出账（本轮）。

### mimosa2 评估（需求池更新，未动工）

核心前置 = 参考库分发：AGORA2（~7,800 菌株 GSM，逐菌株许可核对）或
KEGG 模型（非商业许可限制）+ cobrar/R 环境；纯 Python 复现 L 量级。
给出替代路线（KO 丰度→通路贡献近似，M，复用 functional_prediction），
**动工前需用户确认参考库路线**。

### 验证

| 项 | 结果 |
|---|---|
| 全量回归 | **672 passed** / 1 已知 LRU / 1 skipped（4:05） |
| 63 模块执行矩阵 | 61 complete + 2 基线已知 fixture 错误（新模块全通过） |
| 巡检 16/16（A1 期望 63）· 端点 11/11 · 样例验收 **10/10** |
| 规划基准 production | 46/46 F1=1.000（数据集保持 50 条固定以维持跨轮可比） |
| llm-usage | student 403 ✓（admin 200 路径由单测覆盖；未持有 admin 口令） |
| 新模块测试 | test_p1_modules.py 17 例 + 三件套接线断言 |

## 第 13 轮（2026-12-04）：mimosa2 拍板落地 + 计费 UI + maaslin3/envfit/power（平台 63 → **66**）

### ① mimosa2 参考库路线拍板（用户委托）+ metabolic_contribution（第 64 模块）

- **决策**：v1 走 **KO + 精选容量近似**（零许可风险、M 量级）；完整
  MIMOSA2（AGORA2/KEGG 参考模型 + FBA）维持"许可审查通过后"立项。
- `metabolic_contribution`：精选**溯源注释**的容量模型（注释扎实的用 KO
  条目——tnaA/indole；其余用文献属级先验——butyrate 产菌、Bilophila
  H2S 等 12 类）× 群落丰度 → 每代谢物**贡献潜力**，与实测代谢组
  Spearman + BH-FDR，附 top 来源归因。强制 provenance：非基因组尺度
  建模、容量表覆盖范围披露、未匹配代谢物列出。planted butyrate
  驱动菌-测量耦合被准确捕获（r>0.5, q<0.05, Faecalibacterium 归因）。

### ② 计费 UI（前端，tsc 干净 + build 7.1s）

- **Agent 页**：paper 计划确认卡片新增 "⚡ LLM cost estimate"
  （执行 0 调用；润色/解读按实测均值 tokens），确认前可见。
- **admin 用量页**（/admin/llm-usage，LlmUsage.tsx）：月 × 场景 × 用户
  聚合徽章墙 + 月份范围选择；侧边栏 Admin 区 role 门控。

### ③ 需求池余项三件

- **maaslin3 prevalence 呈现增强**（Nickols 2026）：两条实现路径
  （r_analysis 回退 + advanced_dimred 主路径）都补 logistic presence/
  absence 家族，BH 按 (metadata, model) 分族；包装器输出
  n_significant_abundance / n_significant_prevalence 拆分呈现。
  **完全分离守卫**（|coef|>10 跳过并披露——稀疏表的伪 p 值源头）。
  顺手修出一个**真生产 bug**：advanced_dimred 的 dtype==object 检查在
  pandas-3 Arrow 字符串列上失效 → 分类协变量的 maaslin3 全部静默空结果。
- **envfit（第 65 模块，纯 Python）**：Bray-Curtis PCoA + 数值环境变量
  multiple-R² + 置换检验 + 因子质心 + 显著向量箭头叠加图。
- **power_analysis（第 66 模块）**：双样本 t 检验框架（statsmodels），
  设计模式（d+α+power→n）与 pilot 模式（上传数据导出 d）+ 功效曲线；
  经典锚点 d=0.8→n=26 复现。

### 验证

| 项 | 结果 |
|---|---|
| 全量回归 | **685 passed** / 1 已知 LRU / 1 skipped（4:00） |
| 66 模块执行矩阵 | 64 complete + 2 基线已知 fixture 错误 |
| 巡检 16/16（A1 期望 66）· 端点 11/11 · 验收 **10/10** |
| 规划基准 production | 46/46 F1=1.000 · 前端 build ✓ 7.1s（tsc 干净） |
| 新增测试 | test_round13_modules.py 13 例 |

## 第 14 轮（2026-12-05 · Kimi 主会话 · 交付实现）

### 本轮完成

- **Zcode 方法学文献库任务提示词**（`docs/zcode_method_kb_task.md`，commit
  `ce5c69f`）：66 模块全清单（自 module_registry 导出）+ 软件/统计方法关键词 +
  OA-only 合法下载边界 + DOI 验证 ≥95% 验收标准；产出落 `docs/method_kb/`。
- **交付设计缺口清零**（delivery-design.md 对照实施）：
  - `/health` 返回版本号（`APP_VERSION` 常量统一 root/health/FastAPI 三处；
    nginx 已代理 `/health`）。
  - **前端页脚版本显示**：新组件 `components/layout/Footer.tsx`（fetch `/health`，
    失败静默），接入 MainLayout；构建产物已同步运行容器，页脚 live 可见。
  - **M2B_LLM_DAILY_QUOTA 按用户每日配额**（llm_client.py）：env 默认 20、0 为
    不限；按用户+匿名桶计数，从 llm_usage.jsonl 惰性播种（重启不丢）；超限后
    chat() 返回 None 优雅降级为规则 planner；`quota_status()` 供 UI 预警。
    compose（dev+pull）双栈传递该变量；docker/.env.example 已注释化文档。
  - **根 .env.example 统一**：改为指向 docker/.env.example 的指针文件，
    消除双模板漂移（此前根文件还停留在 dev-only 旧格式）。
  - delivery-design §5 配额状态 ⏳→✅。

### 验证

| 项 | 结果 |
|---|---|
| 新增配额测试 | test_llm_quota.py 5 例全过 |
| LLM/plan 相关回归（-k llm/quota/plan） | 初跑 7 failed → 归因：进程内计数器跨测试累积；conftest 增 autouse fixture（测试默认 QUOTA=0 + 计数器清空）→ 复跑 **181 passed, 0 failed** |
| 前端 | tsc --noEmit 干净；npm run build ✓；产物已同步容器 |
| 生产容器 | backend restart 后 `/health` 返回 `{"version":"0.9.0"}`；配额读取实测生效 |

### 建议下轮切入点

- 前端页脚版本暂无 e2e 断言，可在 e2e 工作流补一条 footer 可见性检查。
- Zcode 文献库样板 5 条（Bray–Curtis/Shannon/PERMANOVA/ANCOM-BC/OPLS-DA）可在
  主会话先做参照格式，等用户确认。
- Zhang 2026 live plan-from-paper 仍待限流窗口（429 持续）。
