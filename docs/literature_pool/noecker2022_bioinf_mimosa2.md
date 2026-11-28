# 文献卡片：Noecker et al. 2022 — MIMOSA2（机制型微生物组-代谢组整合）

- **标题**：MIMOSA2: a metabolic network-based tool for inferring mechanism-supported relationships in microbiome-metabolome data
- **期刊/日期**：Bioinformatics 38(6)，2022-01（PMC8896604，OA）
- **DOI**：10.1093/bioinformatics/btac003（以 PMC 页核对）· 软件：R 包 + Web 应用（borensteinlab.com/software_MIMOSA2.html）
- **作者**：Noecker C 等（Borenstein lab）
- **入池路径**：工作流 C 发散检索，Muller et al. 2026 Nature 综述（"Navigating multi-omic integration methods"）引用链 → 知识驱动整合方法代表
- **类型**：方法学论文（可复用流程 + R 包）

## 方法学提取

| 步骤 | 内容 |
|---|---|
| 输入 | 配对微生物组（16S ASV / KEGG KO 丰度）+ 代谢组；参考库 AGORA / KEGG / Greengenes+PICRUSt |
| 1. 群落代谢模型 | 微生物特征映射到参考反应数据库 |
| 2. CMP 打分 | 逐（代谢物 × 物种 × 样本）计算 community metabolic potential：合成反应基因丰度×化学计量系数 − 利用反应 |
| 3. 关联检验 | 总 CMP × 实测代谢物浓度跨样本回归（默认 rank-based 稳健回归 Rfit，可选 OLS）；F 检验 P<0.1 判定"微生物支配"代谢物 |
| 4. 贡献者分解 | 对显著代谢物，把模型解释的方差分解到各物种（OLS：协方差分解；rank：置换重要性） |
| 输出 | 微生物支配代谢物列表 + 每个代谢物的物种/基因贡献者排序 |

## 与平台现有整合模块的差异

平台现有 cross_correlation / mmvec / cross_site_network 是**统计关联**（无机制先验）；MIMOSA2 是**机制约束整合**——只报告代谢网络支持的关联，特异性更高（论文模拟 benchmark 显示精确度优于 MelonnPan 等预测型方法）。二者互补：统计关联广撒网，MIMOSA2 给机制假设。

## 可落地（登记需求池）

- **mimosa2（机制型微生物-代谢物整合）**：R 包现成，输入为平台已有的特征表 + 代谢表 + KEGG 注释。依赖：MIMOSA2 R 包 + AGORA/KEGG 参考数据（体积中等，需随镜像分发或首次下载）。开发量 **L**（参考库数据管理是主要成本）。优先级 **P1**。
- 局限需在文档明示：不覆盖宿主代谢、不含调控/通量边界、可逆反应信息丢失。

## 备注

- 2026 年仍被高水平综述列为知识驱动整合的代表方法；与 Shen lab 的 metpath 富集是不同层面（机制归属 vs 富集）。
