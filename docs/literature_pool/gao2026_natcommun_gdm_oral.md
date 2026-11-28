# 文献卡片：Gao et al. 2026 — 口腔微生物调控缓解妊娠糖尿病高血糖

- **标题**：Oral microbiome modulation mitigates hyperglycemia exacerbation in gestational diabetes mellitus
- **期刊/日期**：Nature Communications，2026-07-03
- **DOI**：10.1038/s41467-026-74917-w · PMCID: PMC13469150（OA，Europe PMC 全文 XML 已核对）
- **作者**：Gao S, Yin N, Wei R, Li X, Cheng Q, Zhula A, Zhou W, Zhang Y, …, Wang（末位）
- **研究设计**：前瞻性观察队列（发现/验证/干预三队列，孕期 T1–T3 唾液 16S + 宏基因组 + 靶向/非靶向代谢组）+ 牙周炎小鼠模型 + RCT（DHA vs 安慰剂，n=40，功效分析预设样本量）
- **入池路径**：角色文件 P0 指定

## 方法学提取（Methods 全文已存档 /tmp/p0_paper2_methods.txt）

| 方法 | 输入 | 统计原理 | 实现 | 平台覆盖 |
|---|---|---|---|---|
| 16S 预处理 | V3-V4 双端 | QIIME2 + DADA2 + SILVA V138；<10000 reads 弃样；<5 counts/20% 样本 + IQR 低方差过滤 | QIIME2/DADA2 | 🟡 平台吃 ASV 表（上游自理），低丰度/IQR 过滤在 preprocessing |
| **MD-index（微生物失调指数）** | 属级相对丰度 | log(ΣGDM 富集属 / ΣGDM 减少属)，富集/减少由 Mann-Whitney P<0.05 定义 | 简单计算，无包 | ❌ **未注册**（注意：`dmi` 模块是 Degree of Microbial Individuality，同名异物） |
| **群落分型（SOM/POM 口腔型）** | 属级相对丰度 | Jensen-Shannon 距离 + PAM 聚类 + Calinski-Harabasz 选 k；外部样本按最近 JSD 指派 | cluster/fpc (R) | 🟡 enterotype 模块在（Jaccard/Bray-Curtis），**JSD 距离与新样本指派协议未支持** |
| 分型-疾病关联 | 分型标签 × GDM | Pearson 卡方 + 校正年龄/BMI/孕周的 logistic 回归敏感性分析 | stats (R) | 🟡 需用户自组 workflow |
| LEfSe 差异标志物 | 属/KEGG Enzyme/Pathway | log LDA ≥ 2.0, P ≤ 0.05 | lefser (R) / Python 近似 | ✅ microbiome_marker（lefse） |
| OPLS-DA 差异代谢物 | 唾液靶向代谢组 | ropls OPLS-DA：VIP>1 + MW P<0.1 + \|log2FC\|>0.5 | ropls (R) | ❌ **OPLS-DA 未注册**（代谢组标志物目前 t/Welch 系） |
| **MMvec 微生物-代谢物互作** | 口腔菌 × 唾液代谢物 | 神经网络条件共现概率 | mmvec (Python) | ✅ mmvec |
| Spearman 相关网络 | 口腔属 × 代谢物 | \|ρ\|>0.3 + 校正 P≤0.05 阈值建网 | corrplot (R) | ✅ cross_site_network |
| 宏基因组功能谱 | 唾液宏基因组 | KneadData + BWA + SAMtools → KEGG Gene/KO/EC/Pathway；eggNOG → GO | 上游流程 | 🟡 平台吃功能丰度表（pathway_kegg 可接） |
| DESeq2 + GSEA | 小鼠胰腺 RNA-seq | DESeq2 \|log2FC\|>0.5, padj≤0.05；clusterProfiler GSEA | DESeq2/clusterProfiler (R) | ✅ r_analysis 有 DESeq2（宿主转录组属边界外） |
| RCT 功效分析 | 预注册方案 | 双样本 t 检验 α=0.05 β=0.20 → n=20/组 | stats | ❌ 样本量/功效计算未注册（教学价值高） |

## 可落地新方法（登记需求池）

1. **dysbiosis_index（MD-index 失调指数）** — 两行核心计算，但需先跑组间差异定义富集/减少属列表。输入：丰度表 + 分组列；输出：每样本 MD-index + 组间比较。纯 Python。开发量 **S**。优先级 **P0**（口腔/肠道疾病论文高频出现，与 HuangShiLab 口腔方向直接相关）。
2. **opls_da（OPLS-DA 标志物筛选）** — 代谢组学的"标配"分析（VIP>1 三条件筛选）。依赖 R ropls（容器需装）或 Python 实现（pyopls/sklearn PLS 近似，需 provenance 标注）。开发量 **M**。优先级 **P0**。
3. **enterotype 增强：JSD 距离 + CH 指数选 k + 新样本最近距离指派** — 现有 enterotype 模块的距离/协议扩展。开发量 **S**。优先级 **P1**。
4. **power_analysis（样本量/功效估算）** — 两样本 t/秩和的功效计算小工具，面向 RCT/队列设计教学场景。开发量 **S**。优先级 **P2**。

## 已覆盖标注（更新 method_review.md 用）

MMvec、LEfSe、DESeq2、Spearman 网络、JSD→PAM 的群落分型主框架平台均可复现；本文可作为 **mmvec 模块的验证基准**（口腔菌 × 唾液代谢物，参数全默认即可复现）。

## 备注

-  microbiome-stratification 框架（先分型再关联疾病）比单一回归更稳健，是值得吸收的 playbook 设计模式：可考虑未来的「群落分型病例-对照」剧本（分型 → 卡方 → 分型内差异分析 → MD-index）。
- 一文贯穿 队列→动物→体外→RCT 四层证据，但只有队列部分是平台业务范围；paper2agent 遇到此类论文时 unmatched_analyses 应正确排出湿实验部分（可作 E2E 测试素材）。
