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
