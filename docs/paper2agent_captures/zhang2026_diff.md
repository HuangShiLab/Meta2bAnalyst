# Zhang 2026 plan-from-paper：live 捕获与手写 fixture 比对

- 捕获时间：2026-11-30
- 提供商：bigmodel glm-4.7（thinking disabled，`docs/ai_handoff.md` 第 5 轮 LLM 多提供商改造后）
- 输入：`docs/literature_pool/methods_fulltext/zhang2026_microbiome_methods.txt`（论文方法节全文）
- 原始输出：`zhang2026_live_glm47.json`（11.5 s，12 步）
- 手写 fixture：`backend/tests/fixtures/paper_plans/zhang2026_multisite.json`

## 结论

**闭环验证通过**：LLM 将论文 13 个方法学章节正确映射到平台模块，第 5 轮新模块
`gbdt_interaction` 被 live 选中（plan-from-paper 提示词目录守卫的实证）。

## 模块映射对照

| 论文方法节 | live（glm-4.7） | 手写（第 4/5 轮） | 处置 |
|---|---|---|---|
| NMDS 排序 | microbiome_nmds ✓ | microbiome_nmds ✓ | 一致 |
| 群落组成 | taxonomy_bar（+） | — | live 多出，保留在 live 版 |
| **距离方差估计（方法第 1 节）** | **cross_site_permanova ✓** | **—（遗漏）** | **吸收为 fixture step3b** |
| 代谢组 PCA | metabolome_pca ✓ | metabolome_pca ✓ | 一致 |
| 逐代谢物 GBDT | cross_omics_gbdt ✓（×2，验证队列复用） | cross_omics_gbdt ✓ | 一致（live 重复一次） |
| 相关网络 | cross_site_network ✓ | cross_correlation ✓ | 同一方法节的不同模块选择，两者皆合理 |
| KEGG 富集 | pathway_kegg（+） | — | live 多出 |
| **交互 GBDT（第 5 轮模块）** | **gbdt_interaction ✓** | gbdt_interaction ✓ | 一致（关键验证点） |
| **双向中介（第 2 轮模块）** | **bidirectional_mediation ✓** | bidirectional_mediation ✓ | 一致 |
| 报告 | report_generator ✓ | report_generator ✓ | 一致 |

## unmatched_analyses（live 版，与手写判断一致）

core microbiota 识别（core_members）、envfit PCA 双序图、验证队列 GBDT 复现
（R²>5% 判据）、HMDB 代谢物类别富集、差异调节代谢物分析等——均为平台真实
缺口（需求池 P1/P2 在册）。

## 差异要点

1. live 版 12 步 vs 手写 9 步（吸收 step3b 后）：live 多出的 taxonomy_bar /
   pathway_kegg 属论文流程的呈现性步骤，未吸收（手写 fixture 聚焦统计核心）。
2. live 把 cross_omics_gbdt 用了两次（主分析 + 验证队列语境）——合理的
   论文忠实映射，fixture 保留单次。
3. fixture 保留手写版为确定性回归基线：植入数据（中介链 + 交互信号）与步骤
   id 精确对齐，live 输出无法保证这种确定性。
