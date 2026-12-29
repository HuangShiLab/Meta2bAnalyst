# Changelog

本项目遵循语义化版本。首个对外发布从 v0.9.0 开始。

## [Unreleased]

### 修复：运行时执行与预览相同的缺列拒绝（2026-12-29）

`POST /agent/preview` 对"规范化后仍对不上任何元数据列"的分组 / 受试者 / 时间 / 位点等列参数预言拒绝，但 `/agent/execute` 并不做同样的检查，
于是模块自行容忍缺列：把逐份论文计划重放记录的每一步与预览逐步对比（论文的 `scripts/paper_plan_preview_vs_run.py`）发现，五步被预览拒绝却在运行中
**没有分组地跑完**（zhou2019 计划的 3 步 `group_column: insulin_resistance`、shibl2025 计划的 2 步 `obesity`），结果是另一个问题的答案且无任何提示。
现在执行器在运行每一步之前做同一检查、用同一句话拒绝（`_refuse_unresolved_columns`，不运行模块、不重试），与缺表检查相邻；`test_preview_corrections.py`
新增 2 例（运行拒绝预览所拒绝的且不调用模块；会话有该列时照常运行），`test_repair_loop.py` 与 `test_paper2agent_regression.py` 相应改为"模块未被调用、
错误文案以预览的句子开头"。

