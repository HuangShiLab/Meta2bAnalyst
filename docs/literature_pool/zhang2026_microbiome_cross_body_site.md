# 文献卡片：Zhang et al. 2026 — 跨身体部位微生物互作影响血浆代谢组

- **标题**：Cross-body site microbial interactions influence the human plasma metabolome
- **期刊/日期**：Microbiome，2026-04-09
- **DOI**：10.1186/s40168-026-02405-w · PMCID: PMC13181886（OA，Europe PMC 全文 XML 已核对）
- **作者**：Zhang J, Jiang C, Zhou X, Gao P, Wong S, Snyder M, Shen X（末位：Shen X）
- **研究设计**：发现队列 n=108（肠/口/鼻/皮四部位宏基因组 + 血浆 LC-MS/MS 814 代谢物）+ 2 个独立验证队列（n=200 肠+口、n=127 肠）
- **入池路径**：角色文件 P0 指定

## 方法学提取（Methods 全文已存档 /tmp/p0_paper1_methods.txt）

| 方法 | 输入 | 统计原理 | 实现 | 平台覆盖 |
|---|---|---|---|---|
| NMDS 排序 | 属级相对丰度 | Bray-Curtis + phyloseq ordinate | phyloseq (R) | ✅ microbiome_nmds |
| 核心微生物鉴定 | 四部位属级丰度 | 部位内 >10% 患病率过滤 + 相对丰度 | microbiomedataset (R) | ✅（预处理后 taxonomy_bar 可呈现） |
| 距离矩阵方差估计 | 部位距离矩阵 × 代谢组 | 重采样 PERMANOVA + bootstrap 95% CI + 置换零分布 | vegan (R) | ✅ cross_site_permanova |
| PCA + envfit 菌属向量投影 | 协变量校正后代谢组 | vegan::envfit，999 置换 | vegan (R) | 🟡 metabolome_pca 有，envfit 投影无 |
| **逐代谢物 GBDT 方差分解** | 属级丰度 → 单代谢物 | 严格嵌套 CV（折内 Spearman 预选 \|ρ\|≥0.3 & P<0.05）、50 树/lr 0.01、100 次 bootstrap × 10 折 CV、held-out R² + 95% CI、单样本 t 检验 R²>0 | sklearn/scipy | ✅ cross_omics_gbdt（参数结构高度一致） |
| LASSO 对照模型 | 同上 | 嵌套 5 折 CV 选 λ，100 次置换经验 P + FDR | glmnet (R) | ✅ cross_omics_gbdt（含 LASSO 模式） |
| 微生物-代谢物相关网络 | 属级 × 代谢物 | Spearman（\|ρ\|≥0.3, P<0.05）+ igraph 中心性 | igraph/ggraph (R) | ✅ cross_site_network |
| 代谢物类别富集 | R²>5% 显著代谢物 | HMDB 类别注释 + 超几何检验 | 自定义 (R) | ❌ **未注册** |
| 代谢通路富集 | 同上 | HMDB pathway + enrich_hmdb | metpath/Tidymass2 (R) | 🟡 pathway_kegg 面向微生物通路 |
| **GBDT 跨部位交互项模型** | 口×肠属级丰度 | 折内构造交互特征（乘积，Spearman>0.3 预筛），置换重要性分解 gut-only/oral-only/交互三组贡献 + CI | sklearn | 🟡 cross_omics_gbdt 无交互项变体 |
| **双向中介分析** | 口→肠→代谢物 与 肠→口→代谢物 | Spearman 预筛三联体 → mediation 包双线性模型（校正年龄/性别/BMI/族裔）→ 1000 次非参 bootstrap 间接效应 → FDR | mediation (R) | ❌ **未注册** |
| 组间 R² 差火山图（IR vs IS） | 分组 GBDT R² | 分组建模 → ΔR² + FDR + \|ΔR²\|>10% | 自定义 | 🟡 volcano 模块在，ΔR² 流程无 |

## 可落地新方法（登记需求池）

1. **bidirectional_mediation（双向中介分析）** — 本文核心创新。三联体预筛 + mediation 包 + bootstrap 间接效应 + FDR；双向对比数量本身即结论（41 vs 7）。依赖 R mediation 包。开发量 M。优先级 P0。
2. **gbdt_interaction（跨组学/部位交互项 GBDT）** — cross_omics_gbdt 的交互项扩展：折内乘积特征 + 置换重要性方差分解（gut-only / oral-only / interaction）。纯 Python 可扩展。开发量 M。优先级 P1。
3. **metabolite_class_enrichment（代谢物类别富集）** — HMDB 类别 + 超几何检验，输入为显著代谢物列表。开发量 S。优先级 P1。

## 已覆盖标注（更新 method_review.md 用）

cross_omics_gbdt 与本文 GBDT 方法参数结构几乎同构（嵌套 CV、折内 Spearman 预选、bootstrap R² CI）——本文可作为该模块的**验证基准论文**：814 代谢物 × 108 样本的设计可用来压测模块产出。

## 备注

- 验证策略可借鉴：发现队列建模 → 独立队列 R²>5% 阈值复现（而非仅靠相关显著性）。
- 横断面中介分析的解释边界作者写得很克制（"associations consistent with a given ordering rather than causal directionality"），平台报告文案应沿用此表述。
