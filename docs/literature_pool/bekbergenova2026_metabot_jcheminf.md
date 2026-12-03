# 文献卡片：Bekbergenova et al. 2026 — MetaboT（LLM 多智能体代谢组知识图谱问答）

- **标题**：MetaboT: an LLM-based multi-agent framework for interactive analysis of mass spectrometry metabolomics knowledge graphs
- **发表**：J Cheminformatics 18:146（2026-07-24），DOI 10.1186/s13321-026-01257-8，CC-BY 开放获取
- **作者**：Bekbergenova M, Pradi L, Navet B, Tysinger E 等（蔚蓝海岸大学/CNRS、安特卫普大学、MIT、日内瓦大学；MetaboLinkAI 计划，8 机构）
- **入池路径**：用户提供链接（2026-12-03，"近期类似论文，看看有没有借鉴方面"）
- **类型**：软件/平台论文（与我们同类的 LLM-agent 分析平台，非统计方法）

## 系统概要

自然语言 → SPARQL 查询（质谱代谢组知识图谱 ENPKG）。6 个专职 Agent（Entry / Validator / Supervisor / KG / SPARQL Query Runner / Interpreter）+ 11 个确定性工具（ChemicalResolver-FAISS、SMILESResolver-GNPS API、TargetResolver-ChEMBL、TaxonResolver-Wikidata SPARQL 等），LangChain+LangGraph 编排，LLM 后端可配置（GPT-4o → 现默认 GPT-5.5）。

## 关键结果（数字）

- **准确率**：多智能体 GPT-4o **83.67%** vs 单次直问 GPT-4o **8.16%**（10 倍）；高复杂度 78.95% vs **0%**；弱模型 GPT-4o mini 仅 12.24%（模型容量主导）。
- **失败剖析**：单次直问失败中 **96%（43/45）** 是"生造属性/用自由文本标签代替已解析的规范标识符"——即幻觉标识符是头号失败模式。
- **成本透明**：每问 5–8 次 LLM 调用，≈**22,240 tokens ≈ $0.06**；耗时 10–80s。
- **评估方法学**：50 题专家基准（自然语言 + 参考答案），低/中/高三档复杂度（11/19/20），LLM-as-judge + 人工复核；发布可复用基准 + Zenodo 归档评估版本（v1.0-evaluation）+ 公开 web 演示器（含无 API key 的 canned 演示模式）。

## 值得借鉴的设计（→ 需求池"平台工程借鉴"区）

1. **规划准确率基准**：我们已有执行矩阵（60 模块）与样例验收（10 数据集），但缺"50 条自然语言 × 参考计划"的**规划器准确率基准**。借其三档复杂度 + 自动评分（模块集合精确率/召回率）+ 按模型分列出数（glm-4.7/deepseek/kimi）——同时服务于多模型选型与计费分层。
2. **实体解析层（不信参数记忆）**：其核心反幻觉手段=LLM 永不自己产出标识符，一律由确定性工具对权威源解析。我们已有 `_COLUMN_SYNONYMS` 列名吸附 + numeric_fallback（第 8 轮），但仅覆盖数值结局列；可升级为全实体（列名/分组水平值/特征 ID）精确→归一化→模糊三级解析 + param_correction 溯源披露。
3. **一步修复循环**：失败时区分"构造错误"vs"数据真缺"——重生成一次，再失败则诚实披露数据缺口。我们 failed_steps 目前只报错；可加单次确定性参数修复重试（带错误上下文）。
4. **确认前成本预估 + token 预算护栏**：其 >6000 tokens 抑制正文、改发文件路径。我们 llm_usage.jsonl（第 9 轮）已有数据，可在 paper2agent 确认步骤显示预估 token/费用。
5. **发布纪律**：评估版本归档（Zenodo tag）、可复用基准、无 key 演示模式——供我们论文/发布阶段照做。

## 对我们现有架构的印证（不抄架构，只借模式）

- 我们的"计划-确认-确定性执行器 + `_render_module_list()` 目录注入 prompt"与其 "schema provision"（Turtle schema 进 prompt）同构，同样是反幻觉关键。
- 其多智能体每问 5–8 次调用（22k tokens/$0.06）vs 我们 plan-from-paper **单次调用 8,575 tokens（≈¥0.01–0.05）**：单调用 + 确定性校验的架构在同等接地收益下成本约 1/10。**结论：不迁移 LangGraph 多智能体，只吸收上述模式。**
- 其弱模型崩塌（12%）印证计费分层须按场景网关：规划/论文解析用大模型，润色可用廉价模型。

## 与需求池既有条目的联动

- 代谢物实体落地（HMDB/KEGG ID 解析，供解释层接地）→ 长期方向，与 metabolite_class_enrichment（P1）共用以 HMDB 注释表为起点的落地路径。
