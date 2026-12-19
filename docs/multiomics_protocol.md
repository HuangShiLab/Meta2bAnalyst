# 多组学整合：方法评估与八步分析协议

> **依据**：Muller E, Bamberger T, Borenstein E. *Navigating multi-omic integration methods for human microbiome research*. **Nature Microbiology** 11(5):1153–1167 (2026). doi:10.1038/s41564-026-02328-0；
> 以及这篇综述的中文导读《Nature Microbiology：宏基因组、代谢组、转录组如何放在一起分析？一篇综述讲清多组学整合的四条路线》（[WeChat](https://mp.weixin.qq.com/s/-89lybaKBenXYIemeAZeiQ)）。
> 最近更新：2026-12-19。机读版：`backend/app/agent/protocols/multiomics_muller2026.json`（`GET /api/v1/agent/protocols/multiomics_muller2026`）。

---

## 0. 一句话结论

综述及其导读里讨论的每个多组学方法，平台现在都给出一个明确的回答——**能用哪个模块、这个模块离已发表方法有多近、还是没做以及为什么**。在此基础上，为“宏基因组 + 代谢组”建立了一条八步分析协议：4 个可直接运行的剧本、1 个规划器模板、1 个方法选择接口。每个模块的结果里都写明它实际算的是什么（`engine` / `fidelity`）。

---

## 1. 来源与归属

三类内容必须分开看：

| 内容 | 出处 | 说明 |
|---|---|---|
| 四个研究问题（关联 / 疾病 / 分型 / 机制）、各方法的定义与适用条件、补充方法表 | **综述**（Muller, Bamberger & Borenstein 2026） | 平台引用综述时只引它实际讨论的内容 |
| 八步分析顺序、方法选择速查表（十行）、五类误判、各步“什么时候用”的经验表述 | **中文导读** | 综述正文按四个研究问题组织，**没有编号的“协议”**；八步顺序是导读作者结合综述给出的分析安排 |
| 每个方法对应的平台模块、保真度、资源需求、“未提供”清单、协变量自动识别等 | **Meta2bAnalyst** | 本文档与机读协议 |

这一归属在代码里也是强制的：服务文档串、注册表、协议 JSON 都把八步归给导读；评审阶段发现 10 个服务把它误写成“综述的 practical protocol”，已全部更正并加了测试。

---

## 2. 方法评估矩阵

保真度用四个词，含义固定（`backend/app/agent/module_registry.py` 的 `_METHOD_FIDELITY`）：

- **官方软件**：通过发表该方法的软件包运行（mixOmics、WGCNA、mofapy2、scikit-bio 的 Mantel / PERMANOVA、SciPy 的 Spearman）。
- **如实重实现**：按原论文的模型用 NumPy / Python 重写，不是原软件包。
- **in the style of**：按已发表的思路实现，带有平台自己的选择，不是已发表的方法本身。
- **近似**：用一个更简单的方法顶替这个名字，结果中明示。

### 2.1 关联：两层是否一起变化

| 方法 | 综述出处 | 平台模块 | 保真度 | 资源 | 结论 |
|---|---|---|---|---|---|
| Mantel test | Fig. 3 | `mantel_test` | 官方软件（`skbio.stats.distance.mantel`） | — | 可用 |
| 偏 Mantel / MRM | 综述未单列，协议第 4 步需要 | `partial_mantel` | 如实重实现（Legendre 2000；Legendre, Lapointe & Casgrain 1994） | CPU | 新增 |
| Procrustes | Fig. 3 | `procrustes` | 如实重实现（PROTEST 式置换检验 + `scipy.spatial.procrustes`） | — | 可用 |
| CCA / sparse CCA | Fig. 3、Fig. 4 | `sparse_cca` | 如实重实现（迭代软阈值） | — | 可用 |
| sPLS | 正文 | `spls` | 官方软件（mixOmics `spls`） | R + mixOmics（镜像内） | 新增 |
| 协惯量分析 CIA | 正文 | — | — | — | 未提供 |
| MOFA / MOFA+ | Fig. 3 | `mofa` | 官方软件（mofapy2 0.7.5，MOFA+） | mofapy2，约 1 MB，仅依赖 NumPy | **本轮接通真实引擎**；未安装 mofapy2 时降级为联合 PCA，结果中明示 |
| JIVE | Fig. 3 | `o2pls`（近亲） | — | — | JIVE 未提供；O2PLS 给出联合 / 正交变异分解 |
| 相关网络（Pearson / Spearman / Kendall） | Fig. 3 | `cross_correlation`、`adjusted_association` | 官方软件实现 / 如实重实现（偏相关） | CPU | `adjusted_association` 为新增 |
| WGCNA | Fig. 3 | `wgcna` | 官方软件（R `WGCNA::blockwiseModules`） | R + WGCNA（镜像内）；至少 15 个样本 | **本轮接通真实引擎**；无 R 或样本不足时为明示的简化聚类 |
| HAllA | Fig. 3 | `halla` | 如实重实现（分层聚类 + 置换 omnibus 检验） | CPU | 新增 |
| mmvec | Fig. 3 | `mmvec` | 如实重实现（按 biocore/mmvec 模型，仅 NumPy） | 仅 CPU | **本轮重建**（见第 3 节） |
| MelonnPan | 正文、导读 | `melonnpan` | in the style of（scikit-learn ElasticNetCV） | CPU | 新增 |
| MiMeNet | Fig. 3 | `mimenet` | in the style of（scikit-learn MLPRegressor；不运行已发表的 Keras/TensorFlow 网络） | CPU | 新增 |

### 2.2 疾病：哪一层与疾病有关，合并是否有益

| 方法 | 综述出处 | 平台模块 | 保真度 | 结论 |
|---|---|---|---|---|
| PERMANOVA | Fig. 4 | `permanova`、`permanova_strata` | 官方软件（skbio）/ R vegan `adonis2` | 可用 |
| D-MANOVA | Fig. 4 | `permanova` | — | 距离型 MANOVA 与 PERMANOVA 同族 |
| 单组学预测模型（对照） | 导读“问题二” | `layer_association` | in the style of | 新增：逐层 PERMANOVA R² + 单组学交叉验证，给出“必须超过的基线” |
| 早期 / 晚期 / 中间整合 | 导读第七节 | `integration_strategy` | in the style of | 新增：同一套交叉验证折上比较，只在超过最好的单组学模型时报告“有增益” |
| DIABLO | Fig. 4 | `diablo` | 官方软件（mixOmics `block.splsda`） | **本轮接通真实引擎**；无 R 时为明示的拼接 PLS-DA |
| sCCA | Fig. 4 | `sparse_cca` | 如实重实现 | 可用 |
| MintTea | Fig. 4 | — | — | 未提供（R 包，不在镜像内） |
| Cooperative learning | Fig. 4 | — | — | 未提供 |
| 多组学中介分析 | 正文 | `bidirectional_mediation` | 如实重实现 | 既有；输出明示只是关联模型，因果假设见第 5 节 |

### 2.3 分型：患者亚群

| 方法 | 综述出处 | 平台模块 | 保真度 | 结论 |
|---|---|---|---|---|
| SNF | Fig. 5 | `snf` | 如实重实现（与 CRAN SNFtool 源码逐项核对，融合网络最大差 1.4e-17） | 新增；bootstrap 稳定性 + 共识矩阵 + 临床交叉表 |
| iCluster | Fig. 5 | `icluster` | 如实重实现（原始 iCluster 联合潜变量模型） | 新增；iCluster+ / iClusterBayes 未提供 |
| MOGONET | Fig. 5 | — | — | 未提供（PyTorch + GPU） |
| Spectrum / I-SVVS / MANAclust / SNMF / NMFGOT | 正文“患者分型”一节 | — | — | 未提供 |

### 2.4 机制：从相关走向可检验的假设

| 方法 | 综述出处 | 平台模块 | 保真度 | 结论 |
|---|---|---|---|---|
| MIMOSA | Fig. 6 | `metabolic_contribution` | 近似（v1） | 完整 MIMOSA2 需要 AGORA 参考模型、种级 profile、KEGG 补缺；结果中明示为近似 |
| AMON | Fig. 6 | — | — | 未提供（需要基因组与代谢参考信息） |
| Anansi | Fig. 6 | `knowledge_linked_association` | in the style of | 新增；**不内置生化链接数据库**，需用户提供菌—代谢物链接表 |
| ORA / GSEA | Fig. 6 | `pathway_kegg`（ORA） | — | **本轮去掉伪造的 KO 指派**：运行时取真实 KO→通路映射；分类单元表如实报错；GSEA 未提供 |
| MMETHANE | Fig. 6 | — | — | 未提供 |
| 宏基因组校正的转录组（MIntO） | Fig. 6 | — | — | 未提供（需要宏转录组层） |
| 宏蛋白质基因组学 | Fig. 6 | — | — | 未提供 |

### 2.5 纵向

| 方法 | 综述出处 | 平台模块 | 保真度 | 结论 |
|---|---|---|---|---|
| timeOmics | 展望 | — | — | 未提供（R 包） |
| PALM | 展望 | — | — | 未提供（动态贝叶斯网络流程） |
| MEFISTO | 展望 | `mefisto` | 近似 | R MOFA2/MEFISTO 不在镜像内；现为 PCA + GAM 回退，结果中明示 |

综述的纵向一节针对的是“时间动态”方法（timeOmics、PALM、MEFISTO）；平台没有这些方法。但同一节提醒的问题——同一个体多次取样时样本不独立——平台现有的每个模块都会遇到，所以本轮把它做成了协议级的规则（见 §4 开头的“重复测量数据”）：按个体限制置换、按个体留出折、把样本当独立观测的模块改为每个个体一行。时间动态本身（轨迹、变化率、时间交互）仍是未提供。

### 2.6 本轮修复的“名不副实”

| 模块 | 本轮之前 | 现在 |
|---|---|---|
| `mmvec` | 镜像里实际跑 SVD 回退（torch 未安装），缺 P(代谢物 \| 微生物) 秩表 | 按官方模型用 NumPy 重建：偏置项、多项分布似然、计数加权训练对、留出预测检验、秩表 |
| `diablo` | 无稀疏性的拼接 PLS-DA；镜像装了 mixOmics 却从未调用 | mixOmics `block.splsda`，可调参，R 不可用时明示降级 |
| `wgcna` | TOM 聚类近似；R 包装而未用 | R `WGCNA::blockwiseModules`，并输出模块特征基因与另一层特征的关联 |
| `mofa` | “拼接 PCA” | mofapy2 的 MOFA+（新增强依赖 mofapy2，约 1 MB） |
| `pathway_kegg` | 在 agent 路径永远走 mock：伪造 KO 指派（`hash(feature)%100`） | 真实 KO→通路映射；非 KO 表如实报错；mock 仅限显式 `demo_mode` |

---

## 3. 需要额外资源的模块：评估

**依赖上限**：不引入重型依赖。本轮只新增 `mofapy2>=0.7.5`（约 1 MB，仅依赖 NumPy）；mixOmics、WGCNA 已在镜像内，只是接通。

| 方法 | 官方实现的要求 | 平台的做法 | 实测 |
|---|---|---|---|
| **mmvec** | 官方包绑定 TensorFlow ≤1.14 / Python 3.7 / 仅 x86；arm64 镜像装不上 | 按官方源码的模型用 NumPy 如实重实现，零新依赖 | 92 样本 × 300 菌 × 200 代谢物约 11 s；261 × 500 × 300（100 epochs）约 2.5 min（主机同时跑测试时测得）；默认预算 10 min，超出则报告“未收敛” |
| MOFA+ | Python 包 mofapy2（轻量） | 加入依赖；未安装时降级并明示 | 261 样本 × 450 特征、5 个因子约 0.8 s |
| DIABLO / sPLS | R + mixOmics | 已在镜像内，经 rpy2 调用；无 R 的 CI 环境走明示的回退 | DIABLO 含调参约 7 s |
| WGCNA | R + WGCNA，≥15 样本 | 已在镜像内 | 秒级到 1 min |
| MOGONET | PyTorch + GPU | 未提供 | — |
| MIMOSA2（完整） | AGORA 参考模型及其许可证、种级 profile、KEGG | 仅明示的近似；是否引入 AGORA 由你决定 | — |
| MelonnPan / MiMeNet | MelonnPan 官方为 R 包；MiMeNet 官方为 Keras/TensorFlow | scikit-learn 的同一类模型，in the style of | 300 样本 × 3000 菌 × 1000 代谢物：MelonnPan 约 3.4 min（修复前约 20 min），MiMeNet 约 2 s |

其他新增模块在同一规模（300 × 3000 × 1000）下的实测：HAllA 1.5 s，校正关联 1.5 s，整合策略 logistic 1.3 s / 随机森林 24 s，SNF 38 s，iCluster 40 s，知识约束关联 2 s。

---

## 4. 八步分析协议

每一步给出导读原文的目标、平台对应模块、决策点与常见误判。“决策点”里标“导读”的是导读原话，标“平台上”的是平台的实现方式。

**重复测量数据（同一个人多次取样）怎么走。** 这是贯穿八步的规则，只在元数据里给出个体列（剧本自动识别 Subject / Host_ID / Participant ID…）且个体确实重复时生效，三种处理都写进结果：

1. **会建模的模块用全部样本**：`permanova`、`layer_association` 按个体限制置换（个体间因子——如病例/对照——把同一个体的样本整体置换；个体内因子——如随访——只在个体内置换），`integration_strategy` 与 `layer_association` 的分类器按个体留出折。此前 PERMANOVA 把 261 个样本当 261 个独立观测，p = 0.003；按个体置换后 p = 0.146。
2. **把样本当独立观测的模块改为每个个体一行**：Mantel、Procrustes、偏 Mantel、MOFA+、DIABLO、sPLS、sparse CCA、RDA、O2PLS、交叉相关、校正关联、HAllA、MelonnPan、MiMeNet、mmvec、WGCNA、代谢贡献、知识约束关联、SNF、iCluster。每个特征取该个体全部样本的均值（两层各自平均，因此按设计键配对的数据不再需要配对），结果里记为 `subject_collapse`。理由见 §9.3：两层都按个体聚类时，Mantel 会把“个体差异”读成“两层相关”，合成数据上 30 个互不相关的个体 × 4 次重复就能得到 r = 0.19、p = 0.002。
3. **不在这两类里的单组学模块保留全部样本，但结果与解读里注明“样本不独立，p 值偏乐观”**：α 多样性、PCoA / PCA、`microbiome_marker`、`metabolome_marker` 等。

数值型且随时间变化的协变量（每次随访都测量的指标）取个体均值；分类型的从该步剔除并写明；分组在个体内变化（如按时间点分组）时这些模块不做合并，只给出告诫。

### 第 1 步：核对样本对应关系

- **目标（导读）**：每一层数据是否来自同一个人、同一时间点、相同或明确对应的样本类型？不同时间或不同组织的数据需要单独标注。
- **模块**：`sample_linkage`
- **平台上**：两层样本 ID 不同时（如 HMP2 按被试 + 周配对、ID 不同），用元数据里的设计键（个体、时间点、部位）配对，同一组设计键传给后面所有整合步骤（`link_by`）。重复的设计键、样本类型不符、无法配对的样本都列出来；配不上就是配不上，不硬配。
- **常见误判**：只按 ID 字符串精确匹配，两层 ID 不同的数据被全部丢掉；同一个体的不同时间点被当成同一个样本。

### 第 2 步：分别做每种组学的质量控制

- **目标（导读）**：微生物数据检查测序深度、宿主污染、低丰度特征；代谢组检查缺失值、仪器漂移、批次差异；宿主表达检查组织类型和测序批次。
- **模块**：`omics_qc`、`data_validator`、`outlier_detection`。“宿主表达”一项平台没有对应的层。
- **平台上**：有批次列时给出每层的批次关联（PERMANOVA R²）。两层被同一批次强烈影响时，后面的跨组学关联可能只是共同的批次差异——第 4、5 步要把批次作为协变量。阈值是启发式的，警告不是丢弃样本的规则。
- **常见误判**：只对一层做质控；把低丰度特征的噪声当成生物学信号。

### 第 3 步：做各组学的基础结果

- **目标（导读）**：分别展示菌群组成、代谢物变化、宿主相关变化及其与疾病的关系。这一步能判断哪一层最有信息量。
- **模块**：`microbiome_alpha`、`microbiome_pcoa`、`metabolome_pca`、`permanova`、`microbiome_marker`、`metabolome_marker`、`layer_association`
- **决策点（导读）**：先分别评价每套数据与疾病状态的关系，会比直接把所有变量拼在一起更容易解释；不同数据层对同一疾病的敏感程度可以不同。
- **平台上**：`layer_association` 给出每层的 PERMANOVA R² 与单组学交叉验证得分。只有一层与分组有关时，整合模型多半不会超过这一层；两层都无关时，先不要做多组学建模。
- **常见误判**：跳过单组学基线直接上整合模型；把 PERMANOVA 显著当成预测能力。
- **何时可跳过**：没有分组变量时只做组成与排序展示（核心剧本会自动跳过需要分组的步骤）。

### 第 4 步：检查整体跨组学关联

- **目标（导读）**：先用 Mantel、Procrustes 或 MOFA+ 等方法判断不同数据层是否存在共同变化。
- **模块**：`mantel_test`、`partial_mantel`、`procrustes`、`mofa`、`spls`、`sparse_cca`
- **决策点（导读）**：如果只是想判断“菌群和代谢组有没有整体关系”，优先考虑距离矩阵、Procrustes 或简单的多变量方法，没有必要第一步就训练复杂的神经网络。
- **平台上**：整体关联不显著时，逐对相关很难解释；整体关联显著、加入批次协变量后消失，说明它可能是批次造成的（`partial_mantel`）。MOFA+ 的因子要结合每层解释的方差来读。

### 第 5 步：定位具体菌和代谢物

- **目标（导读）**：用合适的回归和关联方法筛选候选关系，控制年龄、性别、药物、饮食、研究批次等因素，并做多重检验校正。
- **模块**：`cross_correlation`、`adjusted_association`、`halla`、`wgcna`、`mmvec`；预测类 `melonnpan`、`mimenet`
- **决策点（导读）**：测了 300 个菌和 1000 个代谢物，就可能产生 30 万组两两比较，即使完全没有真实生物学关系，也会出现不少看似显著的结果。相关性网络只能帮助筛选值得研究的联系。预测效果存在明显差异，尤其不能把预测值当成真正的实验测量值。
- **平台上**：先看校正协变量后还剩多少对（`adjusted_association`）；HAllA 减少检验次数；WGCNA 先把一起变化的代谢物归成模块再找跟踪它的菌；mmvec 给出的是条件概率秩表而不是 p 值。

### 第 6 步：决定是否做疾病预测或患者分型

- **目标（导读）**：预测疾病可比较单组学与整合模型；寻找亚群可考虑 SNF 或 iCluster。必须保留独立测试或稳定性验证。
- **模块**：`integration_strategy`、`diablo`、`mofa`；`snf`、`icluster`
- **决策点（导读）**：实际分析时，最重要的对照是：多组学模型是否真的超过表现最好的单组学模型。不能只比较“整合模型”与随机猜测，更不能在全部样本上筛完特征，再用同一批样本报告预测准确率。同样的数据，变换归一化方法或随机种子后，如果原来的 4 组突然变成 7 组，就需要谨慎；还应该检查是否有独立临床指标支持这些分组。
- **平台上**：`integration_strategy` 只在整合模型超过最好的单组学模型时报告“有增益”；`snf` / `icluster` 输出 bootstrap 稳定性，并说明这是在固定融合表示上重聚类得到的偏乐观下界，与临床分组的关联是同一队列内的关联，不是独立的亚型验证。

### 第 7 步：加入生物学知识

- **目标（导读）**：把候选菌的基因、代谢反应与实测代谢物连接起来，使用 MIMOSA、Anansi、通路数据库等提高解释深度。
- **模块**：`knowledge_linked_association`、`metabolic_contribution`、`pathway_kegg`、`metabolite_class_enrichment`、`wgcna`
- **决策点（导读）**：这些工具依赖 KEGG、BioCyc、HMDB 等数据库；数据库中的知识覆盖有限，但可以显著提高假设的可解释性。
- **平台上**：Anansi 式分析需要你提供菌—代谢物链接表；KEGG 通路富集需要 KO 索引的功能表（如 HUMAnN3），分类单元表会如实报错；完整的 MIMOSA2 需要 AGORA 参考模型，目前只有结果里明示的近似。知识约束只是让假设更可解释，不是证据本身。

### 第 8 步：安排验证实验

- **目标（导读）**：重点候选可通过分离培养、代谢物定量、菌株接种、基因功能实验或动物模型验证。
- **模块**：`validation_plan`、`report_generator`
- **平台上**：从已完成步骤的结果里汇总候选（菌—代谢物对、差异特征、可预测代谢物、亚群、多组学标志物、知识支持的链接），为每个候选写出建议的验证方法和能推翻它的观察。没有候选时如实说没有。

导读对整套流程的说明：**这套流程还可以根据研究目的删减。只想得到稳定预测标志物的项目，不一定需要开展完整代谢网络；主要探索机制的项目，则应该更重视基因组功能与实验验证。**

---

## 5. 五类误判与平台对策

| 误判（导读） | 导读的说明 | 平台对策 |
|---|---|---|
| 丰度是相对值 | 某一种菌占比上升，有时来自其他菌减少。相对丰度的相关性需要特别谨慎 | 微生物组一律先做 CLR；条件概率用 `mmvec` 而不是普通相关 |
| 数据维度远多于样本数 | 很容易在训练集上得到漂亮结果；应该降维、适当特征筛选，并在独立样本检查稳定性 | 所有预测类模块使用嵌套或重复交叉验证，特征筛选只在训练折内进行；`integration_strategy` 以最好的单组学模型为对照 |
| 多组学批次不一定相同 | 可能产生跨数据层的共同偏差，需要检查并控制批次 | `omics_qc` 检查每层的批次关联；`partial_mantel`、`adjusted_association` 把批次作为协变量 |
| 药物、饮食和疾病严重程度可能同时影响多层数据 | 5-ASA 研究中，受药物影响的代谢物差异约 29% 可由药物水平解释，约 19% 由菌群特征解释 | 关联分析校正用药、饮食与严重程度；`adjusted_association` 给出方差分配 |
| 统计中介分析仍需因果假设 | 仍要确认变量的时间顺序、潜在混杂以及生物学合理性 | `bidirectional_mediation` 的输出只是关联模型；中介结论需要时间顺序、混杂控制与实验验证 |
| 同一个人的多次取样不是独立样本（平台补充，非导读原文） | 261 个样本来自 38 个人时，有效样本量是 38；按 261 算的 p 值与“显著对数”都会偏乐观 | 见 §4 开头的三条规则：按个体置换 / 留出，横向模块按个体合并，其余步骤注明 |

---

## 6. 方法选择速查表

下表左三列是导读原文，右两列由平台补充。

| 想回答的问题 | 可以优先考虑的工具或方法 | 主要产出 | 平台可用模块 | 平台未提供 |
|---|---|---|---|---|
| 两组学整体相关吗？ | Mantel、Procrustes | 整体一致性与显著性 | `mantel_test`、`partial_mantel`、`procrustes`、`mofa` | — |
| 哪些菌与哪些代谢物相关？ | Spearman、HAllA、WGCNA | 候选关联与网络模块 | `cross_correlation`、`adjusted_association`、`halla`、`wgcna`、`mmvec` | — |
| 多组学共享什么变化？ | sPLS、CCA、MOFA+ | 共同变化因素 | `spls`、`sparse_cca`、`mofa`、`o2pls` | JIVE、CIA |
| 能用菌群预测代谢物吗？ | MelonnPan、mmvec、MiMeNet | 预测代谢物水平 | `melonnpan`、`mmvec`、`mimenet` | — |
| 哪类数据最能区分疾病？ | PERMANOVA、单组学预测模型 | 数据层贡献与对照 | `permanova`、`permanova_strata`、`layer_association` | — |
| 合并数据能提高疾病预测吗？ | 早期/晚期整合、DIABLO | 多组学模型与标志物 | `integration_strategy`、`diablo`、`mofa` | MintTea、Cooperative learning |
| 患者能分成不同亚型吗？ | SNF、iCluster、MOGONET | 样本亚群 | `snf`、`icluster` | MOGONET、iCluster+ / iClusterBayes |
| 微生物可能生产哪种代谢物？ | MIMOSA、AMON、Anansi | 有代谢知识支持的候选联系 | `metabolic_contribution`（近似）、`knowledge_linked_association`、`pathway_kegg`、`metabolite_class_enrichment` | 完整 MIMOSA2、AMON、Anansi 数据库、MMETHANE |
| DNA与RNA反映的活性有什么差别？ | MIntO、匹配基因目录分析 | 校正后的微生物表达变化 | — | MIntO、宏蛋白质基因组学 |
| 有多年或多时间点数据怎么办？ | timeOmics、MEFISTO | 时间动态与共同变化模式 | `mefisto`（近似）、`icc_stability`、`permanova_strata`、纵向多组学剧本 | timeOmics、PALM |

导读的原话仍然适用：**上述工具的适用条件还取决于样本量、缺失值、数据分布、计算资源和研究设计。表格是一个选型起点，不能替代实际的软件文档与方法验证。**

---

## 7. 未提供的方法及所需资源

| 方法 | 需要什么 |
|---|---|
| MOGONET | PyTorch 与 GPU 训练的图卷积多组学分类器 |
| MintTea | 重复抽样寻找稳定小型多组学模块的 R 包（Muller, Shiryan & Borenstein 2024） |
| Cooperative learning | 多视图协同学习回归（Ding 等 2022） |
| JIVE | R 包 r.jive（联合与个体变异分解）；O2PLS 是平台上最近的亲属 |
| CIA | 协惯量分析 |
| 完整 MIMOSA2 | AGORA 参考模型及其许可证、种级 profile、KEGG 补缺 |
| AMON | 宿主与微生物参考基因组及生化反应数据库 |
| Anansi 内置数据库 | 平台不内置；请提供链接表后用 `knowledge_linked_association` |
| MMETHANE | 结合微生物亲缘关系与代谢物化学结构的前馈神经网络 |
| MIntO、宏蛋白质基因组学 | 宏转录组 / 宏蛋白质组层，平台目前只有微生物组与代谢组 |
| iCluster+ / iClusterBayes | iCluster 的两个扩展；平台的 `icluster` 是原始 iCluster |
| Spectrum / I-SVVS / MANAclust / SNMF / NMFGOT | 综述提到的其他多视图聚类 |
| timeOmics、PALM | 纵向多组学的 R 包 / 动态贝叶斯网络流程 |

在 Agent 对话里点名这些方法，规划器会明确回答“未提供、需要什么”，不会偷偷换成别的方法；如果你同时点名了一个可用模块（如“用 MOGONET 和 SNF”），可用模块照常执行，未提供的照常说明。

---

## 8. 怎么用

### 8.1 四个剧本（Agent 页的剧本卡片）

| 剧本 | 覆盖 | 步骤数 |
|---|---|---|
| `multiomics_protocol_core` | 第 1–5 步 | 21 |
| `multiomics_protocol_prediction` | 第 6 步·预测 | 6 |
| `multiomics_protocol_subtyping` | 第 6 步·分型（含验证清单） | 5 |
| `multiomics_protocol_knowledge` | 第 7–8 步 | 8 |

实例化时的三个便利，全部写进 `corrections` 供确认页披露：

- **协变量自动识别**：元数据里像协变量的列（年龄、性别、BMI、批次、用药、饮食、吸烟、严重程度……）自动传给关联类模块；分组、个体、时间、部位、样本 ID 永远不会当协变量；缺失超过 20% 或在本次会话里恒为常数的列会被跳过并说明。可用 `column_mapping['covariate_columns'] = "Age,Sex"` 覆盖。
- **设计键 `link_by`**：两层样本 ID 不同时，由个体 [+ 时间点] [+ 部位] 组成；两层 ID 相同时不需要。键是否真能区分样本，在运行时对照两张表检查，有歧义就明确报错。
- **条件步骤**：会话里没有分组列时，需要分组的步骤自动跳过并列在 `skipped_steps` 里。
- **重复测量**：元数据里有个体列（Subject / Host_ID / Participant…）时，四个剧本把 `subject_column` 传给需要它的每一步（没有个体列时该参数不传入）：PERMANOVA、`layer_association`、`integration_strategy` 按个体置换或留出；Mantel、Procrustes、MOFA+、mmvec、WGCNA、交叉相关、HAllA、校正关联、DIABLO、SNF、iCluster 等由执行器改为每个个体一行（§4 开头）；单组学步骤得到“样本不独立”的告诫。
- **体重与样本重量**：`Plaque_weight`（斑块样本的重量）不会被当成体重协变量——`weight` / `height` / `waist` 只有在名字里没有其他限定词（`Weight`、`weight_kg`、`Body_weight`）时才算体格测量；被跳过的列及原因写在 `corrections` 里。

### 8.2 自然语言

在 Agent 对话里说“按八步协议分析宏基因组和代谢组”“Run the eight-step multi-omics protocol”“先检查整体关联，再定位具体的菌和代谢物”会得到第 1–5 步的计划；同一句话里点名的模块（如 mmvec）会**加在协议之上**，而不是替换掉协议。自己列步骤的请求（“第一步做 PCoA，第二步 PERMANOVA”）不会被当成协议。

方法选择类问题（“多组学分析应该用什么方法？”“which method should I use to check whether the microbiome predicts metabolites?”）走建议路径：不排分析步骤，计划说明里带上速查表对应行。

### 8.3 API

```bash
# 协议列表 / 详情（?runtime=true 时附带本部署可用的引擎）
curl -s "$BASE/api/v1/agent/protocols"
curl -s "$BASE/api/v1/agent/protocols/multiomics_muller2026"

# 方法选择：按问题匹配速查表，每行带模块、保真度、未提供项
curl -s "$BASE/api/v1/agent/method-selector?q=患者能分成不同亚型吗"
curl -s "$BASE/api/v1/agent/method-selector"          # 空 q 返回整张表
```

---

## 9. 验证记录

### 9.1 植入真值的合成数据

每个新模块都有一组“事先植入信号、看模块能否找回、噪声下是否保持沉默”的测试：偏 Mantel 与校正关联（混杂造成的关联在校正后消失）、HAllA（找回植入模块）、mmvec（秩表找回植入的菌—代谢物结构并优于经验共现）、MelonnPan / MiMeNet（可预测代谢物留出 r 高、噪声不报）、整合策略（只在两层都有信号时报告增益）、SNF / iCluster（找回植入亚型、噪声下稳定性低）、DIABLO / sPLS / WGCNA / MOFA+ 的真实 R 与 mofapy2 引擎（找回植入特征与模块）。测试文件见 `backend/tests/test_{sample_linkage,omics_qc,layer_association,partial_mantel,adjusted_association,halla,melonnpan,mimenet,integration_strategy,subtyping,knowledge_links,validation_plan,multiomics_engines,mmvec,marker_clr}.py`。

### 9.2 端到端

`backend/tests/test_playbooks.py` 用真实执行器回放 4 个剧本，覆盖两类数据：两层 ID 相同的重复测量数据（Huang mBio 式；12 人 × 2 周的 HMP2 式夹具另验证按个体合并），以及两层 ID 不同、只能靠设计键配对的数据（HMP2 式，一人一次取样的版本验证设计键配对本身）。

80 个注册模块的执行矩阵（`scripts/module_exec_matrix.py`）：76 个完成、4 个如实拒绝数据前提（缺链接表、非 KO 表、无已完成步骤、无种列），见同一目录的 `module_exec_matrix.json`。

真实数据上的证据运行（`scripts/protocol_evidence_run.py`，在后端镜像里用生产执行器跑）记录在 `docs/validation/multiomics_protocol/`，每个剧本一份 JSON：每一步的状态、耗时与关键数字，另附运行环境。两套数据 × 四个剧本共 80 步全部完成，没有失败步骤：

| 数据 | 样本 | 关键结果（按个体处理后） |
|---|---|---|
| Huang 2021 mBio（牙菌斑，45 属 × 1125 代谢物） | 261 个样本，38 人 × 5–7 次 | PERMANOVA 微生物 R² = 0.015（p = 0.146）、代谢物 R² = 0.015（p = 0.234），按个体置换；最佳单组学 AUC 0.57（95% 区间 0.45–0.64，38 人）；Mantel r = 0.47、Procrustes r = 0.44、偏 Mantel r = 0.30（校正年龄、性别、吸烟），均为 38 人、p ≤ 0.002；交叉相关 2,256 / 50,625 对 FDR < 0.05；校正关联 569 / 13,500；HAllA 0 对；整合模型不优于最佳单组学（−0.061，区间 −0.070 至 −0.053）；DIABLO 平衡准确率 0.58；SNF k = 2 稳定性 0.99，与临床分组无关（p = 0.10） |
| HMP2 / IBDMDB（粪便，578 种 × 2000 代谢物，只取种级行） | 446 对样本（设计键配对），106 人 × 1–8 次 | PERMANOVA 微生物 R² = 0.016（p = 0.29）、代谢物 R² = 0.022（p = 0.002），与综述对 iHMP 的描述一致（代谢物比微生物更能区分诊断）；Mantel r = −0.02（p = 0.71）；Procrustes p = 0.042；交叉相关 3,320 / 958,000 对；校正关联 59 / 90,000；HAllA 0 对；整合（中间整合）比最佳单组学高 0.027（平衡准确率 0.452 对 0.426）；DIABLO 0.44；SNF k = 3 稳定性 0.72 |

同一套数据在修复前后的差别（第一次证据运行 → 现在）：Huang 的 PERMANOVA p 由 0.003 变为 0.146，交叉相关显著对由 20,920 降为 2,256，校正关联由 5,434 降为 569，SNF 亚群与临床分组的关联由 p = 0.042 变为 p = 0.104；HMP2 的交叉相关显著对由 110,621 降为 3,320（此前把 446 个样本当成独立观测）。这些“显著”里有多少是真实信号，由 §9.3 的合成数据检验回答：没有真实关联时，旧做法照样报显著。

### 9.3 评审发现与修复

四路独立评审先写失败测试再修复，合计约 80 处缺陷（25 + 21 + 20 + 11），新增约 140 个回归测试。影响结论的主要几项：

| 位置 | 问题 | 影响 |
|---|---|---|
| `melonnpan`、`mimenet` | 切分前对整张代谢组表均值填补，并用填补值给留出样本打分 | 数据泄漏；修复后同一代谢物留出 r 由 0.352 变为 0.450 |
| `omics_qc`、`layer_association` | skbio 0.7.4 对全零距离矩阵返回 pseudo-F = NaN 但 p ≈ 0.01 | 曾报出“显著批次效应 / 检出信号”；现明确报错 |
| `subtyping.py`（iCluster） | lasso 阈值实际被放大 √n 倍 | 载荷随样本量变化；已修正 |
| `knowledge_links.py` | 背景里混入了链接对本身 | 统计量被拉向 0.5；已修正 |
| `validation_plan.py` | mmvec 排序方向弄反；多个模块的真实输出结构读不出候选 | 最好的对曾被排到最后；已按真实输出重写 |
| `r_mixomics.py` | keepX / keepY 只给一个时另一个被默认值覆盖或崩溃；`tune="false"` 被当成真值 | 调用者给的参数被悄悄改掉；已修正 |
| `multiomics_common.py` | `link_by="subject,week"` 被逐字符迭代；重复样本 ID 被静默展开 | 设计键静默丢失；已修正 |
| `melonnpan.py` | 文档称“几分钟”，实测约 20 min | 修复后约 3.4 min，并报告实测耗时 |

评审之外，端到端回放另外抓到并修复了 6 个已提交代码里的缺陷：

| 位置 | 问题 |
|---|---|
| 执行器 `mmvec` 绑定 | 表被转置了两次，经执行器运行时样本被当成特征，报“0 个共享样本” |
| `microbiome_marker`（CLR 路径） | CLR 之后又做了一次 `log1p`（小于 −1 无定义），含零的分类单元 p 值为 NaN，永远不会成为标志物；现直接在 CLR 上检验，零值用半最小非零值做乘性替换（Martín-Fernández 等 2003） |
| 执行器汇总步骤 | 同时存在报告与验证计划时互为依赖，整批无法调度 |
| 执行器 ID 型整合模块 | Mantel / Procrustes / 相关 / sparse CCA / O2PLS 不接收元数据，设计键配对对它们无效 |
| `mofa`（真实 mofapy2 引擎） | mofapy2 按**样本名**跨层匹配；两层用设计键配对（ID 不同）时它把 2n 个样本当成各只在一层出现，因子表行数是样本数的两倍而崩溃。镜像里没有 mofapy2，此前的全量测试只走过近似回退路径，是装上真实引擎后跑全量测试才暴露的；现两层统一样本索引，并写明配对方式（回归测试 `test_design_key_pairing_keeps_one_sample_set`） |
| R 调用（`r_wgcna`、`r_mixomics`） | 全量测试复跑时，`WGCNA::blockwiseModules` 在一张 50 特征的表上空转了 15 分钟以上的 CPU（同一测试单独运行约 1 秒即完成，未复现触发条件）。Python 无法中断 rpy2 里的 R，R 自己的 `setTimeLimit` 只在可中断检查点生效，卡在 C 代码里时不起作用，会把 worker 永久占住。现 WGCNA 与 mixOmics 的 R 调用都在**子进程**里运行并带硬超时（WGCNA：两个 R 阶段预算 + 120 秒；mixOmics：三个阶段预算 + 120 秒），超时即终止并报告到达的阶段；设 `M2B_R_IN_PROCESS=1` 可退回进程内调用。子进程的结果与进程内逐位一致（回归测试比对） |

真实数据的证据运行又暴露了下面几处，全部先写回归测试再修复：

| 位置 | 问题 | 现在的做法 |
|---|---|---|
| `multiomics_common.repeated_cv_scores`、`integration_strategy._build_folds` | 重复测量数据下“重复 5 次交叉验证”的每一折完全相同：`GroupKFold` 不打乱、按组的大小分配折，换个随机种子折不变，重复间的差异为 0，配对置信区间退化成一个点 | `group_safe_folds`：分类用打乱的 `StratifiedGroupKFold`（种子 = 种子 + 重复序号），回归用带抖动的均衡分配；回归测试 `test_group_safe_repeats_really_differ`、`test_repeats_really_differ_for_repeated_subjects` |
| `layer_association` | PERMANOVA 自由置换，261 个样本（38 人）当独立观测：p = 0.003，按个体置换后 p = 0.146；个体内因子（随访）在分类器里被“每人取第一个样本”去重后只剩一个类别，直接报错 | 有个体列且个体重复时按个体限制置换（复用 `AnalysisEngine.permanova` 的个体间 / 个体内方案）；个体内因子保留全部样本、按个体留出折；统计量里写明 `factor_scope`、`model_cv` |
| 执行器（`_collapse_repeated_subjects`） | Mantel、Procrustes、MOFA+、mmvec、交叉相关、HAllA、SNF 等把同一个体的多次取样当独立观测。合成数据：30 个互不相关的个体 × 4 次重复，两层之间没有任何关联，Mantel 却给出 r = 0.19、p = 0.002；按个体合并后 r = −0.005、p = 0.97。真实数据：HMP2 交叉相关的“显著对”由 110,621（448 个样本、全部 932 行分类单元）降为 3,320（106 人、578 个种级行） | 步骤带 `subject_column` 且个体重复时，这些模块拿到的是每个个体一行的表，结果里写明 `subject_collapse`，解读里加一条告诫；单组学模块只加告诫。规则见 §4 开头 |
| 剧本协变量自动识别 | `Plaque_weight`（斑块样本的重量）因含 `weight` 被当成体重协变量；它在个体内变化，又使偏 Mantel 与校正关联无法按个体合并 | 体格测量词只有在名字里没有其他限定词时才算协变量；随时间变化的数值协变量取个体均值，分类协变量从该步剔除并写明 |
| 进程内 R 调用（`r_analysis` 及自带 rpy2 引导的服务） | 执行矩阵并发运行时解释器崩溃（`R_Reprotect: only 0 protected items` / 无法初始化 JIT）。排查发现只有 `ancom_bc` 与 mixOmics 的进程内路径持有 `R_LOCK`；`batch_correction`、`imputation`、配对 ALDEx2、`permanenta_strata`、`mefisto`、`rgcca`、`spiec_easi` 与 `r_analysis` 自己的 DESeq2 / edgeR / LEfSe / vegan / ANCOMBC / MaAsLin3 入口都不持锁——同一计划里两个互相独立的 R 步骤并发执行时就会撞上。这是本轮之前就存在的隐患，协议剧本里只有两步 PERMANOVA 会在同一批并发 | 18 个进程内 R 入口全部由 `with_r_lock` 串行化（可重入，长调用会排队）；WGCNA 与 mixOmics 在子进程里；`tests/test_r_lock.py` 用静态扫描守住，新增的 R 入口不持锁就通不过测试 |
| MiMeNet、SNF / iCluster（小样本） | 训练折不足 11 个样本时 sklearn 拒绝早停、以一句裸错误终止；12 个样本时自助重抽样的可区分样本少于簇数，聚类报错 | 训练折不足 30 个样本时关闭早停、跑固定迭代并写明；无法聚类的重抽样跳过并计数（`n_resamples_skipped`），报告里说明 |
| `omics_qc` | MetaPhlAn 表每一级分类单元并存、每级各合计 100%，“文库大小”恒为 700；原样例说明写成“932 物种”“92 例配对” | 新增 `constant_total` 检查并在报告里说明；样例库 README 更正为 473 个共享设计键 / 448 对 / 106 人、各级行数 |

排查后确认**不是**缺陷的一项：`adjusted_association` 在 HMP2 的 300 × 300 对里 0 对显著——90,000 个检验的名义 p < 0.05 占 5.8%，符合零假设（同一批数据上交叉相关报出的 11 万对才是问题所在，见上表）。

**引用更正**：mmvec 条目里曾有一条不存在的引用（“Genome Biol 20:138, doi:10.1186/s13059-019-1709-6”，Crossref 与 doi.org 均 404）已删除，mmvec 只保留经核实的那一篇；文献库里两处错误 DOI（Cook 1977、Becht UMAP）已更正。计划初稿里列进“未提供”的 NEMO 在综述正文中查无此名，已从清单删除。

**知识库**：运行时方法库 `backend/app/knowledge/method_db.yaml` 从 21 条扩到 58 条（覆盖全部协议模块：前提、告诫、后续步骤、典型耗时），Agent 解读会为计划中的模块追加这些告诫。文献库 `docs/method_kb/method_kb.json` 从 161 条扩到 211 条，覆盖全部 80 个注册模块（见 `docs/method_kb/REPORT.md` 的 v3 一节）；新增 50 条的 DOI 逐条经 Crossref / DataCite 核实，综述本身挂在其方法表覆盖的 25 个模块下，每条的说明都对照综述原文与它的参考文献编号。同日对整个文献库做了审计：210 条 DOI 重新查询，0 处不符；改正 3 个错误 PMID（Mantel 1967 应为 6018555，2026-12-05 记录的 6018395 是另一篇文献；XGBoost 的 KDD 论文不在 PubMed，原记录指向一篇无关论文；Smouse 1986 的 DOI 检索命中了无关记录，已置空）；49 个已存 PDF 的首页标题与条目逐一吻合。六个协议步骤模块（样本对应、质控、分层比较、校正关联、整合策略、验证计划）没有单一的方法原始论文，文献库里只有应用类条目。

### 9.4 已知限制与待你决定的事项

- **AGORA 许可证**：是否引入 AGORA 参考模型以提供完整的 MIMOSA2，由你决定；目前是明示的近似。
- **协变量与填补在交叉验证之外拟合**：`layer_association`、`integration_strategy` 的协变量设计与代谢组均值填补在全部建模样本上拟合一次（无监督、已披露）；改成折内拟合会改变所有数值。
- **MRM 系数 p 值**：`partial_mantel` 的逐预测变量 p 值采用“固定其他矩阵、置换该预测变量”的方案（已在报告中说明）；你也可以要求改为响应矩阵置换方案。
- **MelonnPan 默认设置**：为把病态规模压到几分钟，默认 `l1_ratio` 网格为 (0.1, 0.5, 0.9)，菌数上限 500（取方差最大的，已披露）。
- **验证计划的层归属**：对不分层的差异模块（maaslin3、aldex2 等），候选是菌还是代谢物按行键推断，可能判错。
- **稳定性指标偏乐观**：SNF / iCluster 的 bootstrap 是在固定的融合 / 潜变量表示上重聚类；无结构数据上 k-means 的稳定性也可能偏高（均已披露）。
- **WGCNA 树状图**：模块颜色条与 scipy 树状图叶序只是外观上可能不完全对齐（名称—颜色—边的配对内部一致）。
- **BLAS 线程**：多代理并行时偏 Mantel 在 300 × 3000 × 1000 规模上最慢观察到 85 s；如接近超时，可给 worker 容器设置 `OPENBLAS_NUM_THREADS=1`。
- **单组学步骤不建模重复测量**：`microbiome_marker`、`metabolome_marker`、α 多样性等仍按样本计算，只在结果与解读里注明 p 值偏乐观；需要随机效应时用带 `random_effects` 的模块（如 `maaslin3`）。按个体合并只回答个体间的问题——“同一个人的菌与代谢物是否随时间一起变化”（个体内共变）没有专门的模块。
- **按个体合并会改变样本量**：38 人的研究合并后每一步只有 38 行，WGCNA、HAllA、MelonnPan 这类对样本量敏感的方法检验力很低（两套真实数据上 HAllA 都是 0 对，而 Huang 上按个体合并的 Mantel 仍然显著）；亚组级别有信号、逐对级别没有信号是常见的结果，不等于没有关联。
- **交叉相关的 p 值是 t 近似**：代谢物之间高度共线时，名义显著率可高于 5%（Huang 38 人：18.8% 的对 p < 0.05），应以 FDR 为准，并与 HAllA、校正关联的结果对照。

---

## 10. 参考文献

以下 DOI 均经 Crossref 逐条核实（2026-12-19）。

- Muller E, Bamberger T, Borenstein E. Navigating multi-omic integration methods for human microbiome research. *Nat Microbiol* 11:1153–1167 (2026). doi:10.1038/s41564-026-02328-0
- Morton JT, Aksenov AA, Nothias LF, et al. Learning representations of microbe-metabolite interactions. *Nat Methods* 16:1306–1314 (2019). doi:10.1038/s41592-019-0616-3
- Argelaguet R, Arnol D, Bredikhin D, et al. MOFA+: a statistical framework for comprehensive integration of multi-modal single-cell data. *Genome Biol* 21:111 (2020). doi:10.1186/s13059-020-02015-1
- Singh A, Shannon CP, Gautier B, et al. DIABLO: an integrative approach for identifying key molecular drivers from multi-omics assays. *Bioinformatics* 35:3055–3062 (2019). doi:10.1093/bioinformatics/bty1054
- Rohart F, Gautier B, Singh A, Lê Cao KA. mixOmics: an R package for 'omics feature selection and multiple data integration. *PLoS Comput Biol* 13:e1005752 (2017). doi:10.1371/journal.pcbi.1005752
- Lê Cao KA, Martin PGP, Robert-Granié C, Besse P. Sparse canonical methods for biological data integration: application to a cross-platform study. *BMC Bioinformatics* 10:34 (2009). doi:10.1186/1471-2105-10-34
- Langfelder P, Horvath S. WGCNA: an R package for weighted correlation network analysis. *BMC Bioinformatics* 9:559 (2008). doi:10.1186/1471-2105-9-559
- Legendre P. Comparison of permutation methods for the partial correlation and partial Mantel tests. *J Stat Comput Simul* 67:37–73 (2000). doi:10.1080/00949650008812035
- Legendre P, Lapointe FJ, Casgrain P. Modeling brain evolution from behavior: a permutational regression approach. *Evolution* 48:1487–1499 (1994). doi:10.1111/j.1558-5646.1994.tb02191.x
- Anderson MJ. A new method for non-parametric multivariate analysis of variance. *Austral Ecol* 26:32–46 (2001). doi:10.1111/j.1442-9993.2001.01070.pp.x
- Mantel N. The detection of disease clustering and a generalized regression approach. *Cancer Res* 27:209–220 (1967).
- Ghazi AR, Sucipto K, Rahnavard A, Franzosa EA, et al. High-sensitivity pattern discovery in large, paired multiomic datasets. *Bioinformatics* 38(Suppl 1):i378–i385 (2022). doi:10.1093/bioinformatics/btac232
- Mallick H, Franzosa EA, McIver LJ, et al. Predictive metabolomic profiling of microbial communities using amplicon or metagenomic sequences. *Nat Commun* 10:3136 (2019). doi:10.1038/s41467-019-10927-1
- Reiman D, Layden B, Dai Y. MiMeNet: exploring microbiome-metabolome relationships using neural networks. *PLoS Comput Biol* 17:e1009021 (2021). doi:10.1371/journal.pcbi.1009021
- Wang B, Mezlini AM, Demir F, et al. Similarity network fusion for aggregating data types on a genomic scale. *Nat Methods* 11:333–337 (2014). doi:10.1038/nmeth.2810
- Shen R, Olshen AB, Ladanyi M. Integrative clustering of multiple genomic data types using a joint latent variable model with application to breast and lung cancer subtype analysis. *Bioinformatics* 25:2906–2912 (2009). doi:10.1093/bioinformatics/btp543
- Mo Q, Wang S, Seshan VE, et al. Pattern discovery and cancer gene identification in integrated cancer genomic data. *PNAS* 110:4245–4250 (2013). doi:10.1073/pnas.1208949110
- Mo Q, Shen R, Guo C, et al. A fully Bayesian latent variable model for integrative clustering analysis of multi-type omics data. *Biostatistics* 19:71–86 (2018). doi:10.1093/biostatistics/kxx017
- Bastiaanssen TFS, Quinn TP, Cryan JF. Knowledge-based integration of multi-omic datasets with Anansi: annotation-based analysis of specific interactions. Preprint arXiv:2305.10832 (2023); the review cites this preprint. doi:10.48550/arXiv.2305.10832（DataCite 注册；无期刊版本）
- Martín-Fernández JA, Barceló-Vidal C, Pawlowsky-Glahn V. Dealing with zeros and missing values in compositional data sets using nonparametric imputation. *Math Geol* 35:253–278 (2003). doi:10.1023/A:1023866030544
- Noecker C, Eng A, Muller E, Borenstein E. MIMOSA2: a metabolic network-based tool for inferring mechanism-supported relationships in microbiome–metabolome data. *Bioinformatics* 38:1615–1623 (2022). doi:10.1093/bioinformatics/btac003（未提供模块，仅作对照）
- Muller E, Shiryan I, Borenstein E. Multi-omic integration of microbiome data for identifying disease-associated modules. *Nat Commun* 15:2621 (2024). doi:10.1038/s41467-024-46888-3（MintTea，未提供）
- Wang T, Shao W, Huang J, et al. MOGONET integrates multi-omics data using graph convolutional networks allowing patient classification and biomarker identification. *Nat Commun* 12:3445 (2021). doi:10.1038/s41467-021-23774-w（未提供）
- Lock EF, Hoadley KA, Marron JS, Nobel AB. Joint and individual variation explained (JIVE) for integrated analysis of multiple data types. *Ann Appl Stat* 7:523–542 (2013). doi:10.1214/12-AOAS597（未提供）
- Bodein A, Scott-Boyer MP, Perin O, et al. timeOmics: an R package for longitudinal multi-omics data integration. *Bioinformatics* 38:577–579 (2022). doi:10.1093/bioinformatics/btab664（未提供）
- Saenz C, Nigro E, Gunalan V, Arumugam M. MIntO: a modular and scalable pipeline for microbiome metagenomic and metatranscriptomic data integration. *Front Bioinform* 2:846922 (2022). doi:10.3389/fbinf.2022.846922（未提供）
- Shaffer M, Thurimella K, Quinn TP, et al. AMON: annotation of metabolite origins via networks to integrate microbiome and metabolome data. *BMC Bioinformatics* 20:614 (2019). doi:10.1186/s12859-019-3176-8（未提供）
- Dolédec S, Chessel D. Co-inertia analysis: an alternative method for studying species–environment relationships. *Freshw Biol* 31:277–294 (1994). doi:10.1111/j.1365-2427.1994.tb01741.x（CIA，未提供）
- Dawkins JJ, Gerber GK. MMETHANE: interpretable AI for predicting host status from microbial composition and metabolomics data. *Microbiome* 14:21 (2026，2025-12-08 在线发表). doi:10.1186/s40168-025-02270-z（未提供）
- Ruiz-Perez D, Lugo-Martinez J, Bourguignon N, et al. Dynamic Bayesian networks for integrating multi-omics time series microbiome data. *mSystems* 6(2):e01105-20 (2021). doi:10.1128/msystems.01105-20（PALM，未提供）
- Ding DY, Li S, Narasimhan B, Tibshirani R. Cooperative learning for multiview analysis. *PNAS* 119:e2202113119 (2022). doi:10.1073/pnas.2202113119（未提供）
- John CR, Watson D, Barnes MR, Pitzalis C, Lewis MJ. Spectrum: fast density-aware spectral clustering for single and multi-omic data. *Bioinformatics* 36:1159–1166 (2020). doi:10.1093/bioinformatics/btz704（未提供）
- Dang T, Fuji Y, Kumaishi K, et al. I-SVVS: integrative stochastic variational variable selection to explore joint patterns of multi-omics microbiome data. *Brief Bioinform* 26(3):bbaf132 (2025). doi:10.1093/bib/bbaf132（未提供）
- Tyler SR, Chun Y, Ribeiro VM, et al. Merged affinity network association clustering: joint multi-omic/clinical clustering to identify disease endotypes. *Cell Rep* 35:108975 (2021). doi:10.1016/j.celrep.2021.108975（MANAclust，未提供）
- Smouse PE, Long JC, Sokal RR. Multiple regression and correlation extensions of the Mantel test of matrix correspondence. *Syst Zool* 35:627–632 (1986). doi:10.2307/2413122（partial Mantel 与 MRM 的原始文献）
- Picard M, Scott-Boyer MP, Bodein A, Périn O, Droit A. Integration strategies of multi-omics data for machine learning analysis. *Comput Struct Biotechnol J* 19:3735–3746 (2021). doi:10.1016/j.csbj.2021.06.030（早期 / 混合 / 中间 / 晚期 / 分层整合的分类）
- Mehta RS, Mayers JR, Zhang Y, et al. Gut microbial metabolism of 5-ASA diminishes its clinical efficacy in inflammatory bowel disease. *Nat Med* 29:700–709 (2023). doi:10.1038/s41591-023-02217-7（综述引用的方差分解例子；体外酶学 + 独立队列验证的范本）
- Vujkovic-Cvijin I, Sklar J, Jiang L, et al. Host variables confound gut microbiota studies of human disease. *Nature* 587:448–454 (2020). doi:10.1038/s41586-020-2881-9（宿主变量混杂）
- Forslund SK, Chakaroun R, Zimmermann-Kogadeeva M, et al. Combinatorial, additive and dose-dependent drug–microbiome associations. *Nature* 600:500–505 (2021). doi:10.1038/s41586-021-04177-9（药物对菌群与代谢组的解释力）
- Lloyd-Price J, Arze C, Ananthakrishnan A, et al. Multi-omics of the gut microbial ecosystem in inflammatory bowel diseases. *Nature* 569:655–662 (2019). doi:10.1038/s41586-019-1237-9（iHMP / HMP2 设计；按层比较的例子）
- Bard JE, Nowak NJ, Buck MJ, Sinha S. Multimodal dimension reduction and subtype classification of head and neck squamous cell tumors. *Front Oncol* 12:892207 (2022). doi:10.3389/fonc.2022.892207（SNF 的多组学分型应用）
- 宏蛋白质基因组学（metaproteogenomics）：综述引用多篇文献（其 refs 11, 12, 174, 175），无单一方法论文，未列出。
