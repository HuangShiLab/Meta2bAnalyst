# Meta2bAnalyst

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**面向微生物组研究的一站式下游分析平台**：从数据上传、预处理、统计分析到结果导出与报告生成，全部在浏览器里完成。
覆盖物种水平、功能基因、代谢组、株水平、多组学整合与多部位分析，并内置一个可用自然语言驱动的分析 Agent（80 个模块）。
每个结果都写明实际计算它的引擎；平台做不到的事，会直接说明原因，而不是给出一个看起来成功的近似值。

| 想了解 | 看 |
|---|---|
| 装起来用 | [快速开始](#快速开始) · [QUICKSTART.md](QUICKSTART.md) |
| 支持什么数据 | [数据兼容性](#1-数据兼容性) · [支持的输入格式详解](#支持的输入格式详解) |
| 能做哪些分析 | [核心功能](#核心功能) · [统计方法说明](#统计方法说明) |
| 怎么用 | [使用指南](#使用指南) · [用户手册](docs/user_manual.md) · [学生指南](docs/student-guide.md) |
| 写脚本调用 | [API](#api) · [docs/api_guide.md](docs/api_guide.md) |
| 结果可不可信 | [结果如实标注](#9-结果如实标注) · [验证](#验证) |
| 改了什么 | [CHANGELOG.md](CHANGELOG.md) |

---

## 项目简介

Meta2bAnalyst 由黄世实验室（Huang Shi Lab, The University of Hong Kong）开发，最初服务于 2bRAD 工具族的下游分析，
现在同样直接接受 QIIME 2 / BIOM、Mothur、MetaPhlAn、HUMAnN 的输出和任何通用的 TSV / CSV 丰度表。
平台默认要求登录，可用 Docker 部署在本机、局域网或内网；数据保存在部署者自己的服务器上。
可选接入一个大语言模型（OpenAI 兼容接口），用于自然语言规划、结果解读和“从论文到分析计划”；不接也能完整使用所有分析模块。

> **2bRAD 工具族**：上游输入来自 [2bRAD-M](https://github.com/shihuang047/2bRAD-M)（Sun, Huang et al., *Genome Biology* 2022;23:36，[doi:10.1186/s13059-021-02576-9](https://doi.org/10.1186/s13059-021-02576-9)）
> 及其 Rust 实现 [Fast2bRAD-M](https://github.com/HuangShiLab/Fast2bRAD-M)（种水平结果）和 [Strain2bScan](https://github.com/HuangShiLab/Strain2bScan)（株水平结果）。
> 标签映射工具 [Meta2bMap](https://github.com/HuangShiLab/Meta2bMap) 随 Fast2bRAD-M 分发；它的输出表带 `ani` / `coverage` 列，按株水平表上传即可。

---

## 核心功能

### 页面一览

| 页面 | 路径 | 内容 |
|---|---|---|
| Home | `/` | 入口：四个分析方向的卡片与支持的数据格式 |
| Upload | `/upload` | 上传自己的数据，或一键载入 4 个 demo 数据集 |
| Microbiome | `/microbiome` | 物种水平：多样性、组成、差异、网络与功能、进阶分析 |
| Multi-omics | `/multi-omics` | 代谢组 PCA / 标志物与多组学整合 |
| Multi-site | `/multi-site` | 多部位比较、部位特异标志物、时间分析、跨部位网络 |
| Strain | `/strain` | 株水平组成、多样性、差异、共现网络 |
| Agent | `/agent` | 自然语言 → 分析计划 → 执行 → 解读与写作；剧本；从论文生成计划 |
| Workflow Builder | `/workflow-builder` | 把模块拖成工作流并运行 |
| Results | `/results` | 历史结果：图表、统计量表、数据表，下载 PNG / SVG / CSV / 报告 |
| My Data | `/account` | 我的会话（可删除）、存储用量、修改密码 |
| LLM Usage | `/admin/llm-usage` | 管理员：大语言模型调用统计 |

上传完成后，点 **Data Inspection** 进入数据检查页（`/inspection`），再依次进入过滤（`/filter`）与标准化（`/normalize`）；
这三个页面不在侧边栏里。它们针对的是**菌群特征表**：代谢组表与功能表不需要经过它们，用到这些表的分析会自己做所需的变换
（例如代谢组 PCA 先做 z-score，标志物发现先做 log1p）。

### 1. 数据兼容性

- **上传页识别的管线**：Generic TSV/CSV、2bRAD-M、QIIME 2 / BIOM、Mothur、MetaPhlAn、HUMAnN3；除 Generic 外的五种都附带可一键载入的示例文件
- **数据类型**：菌群丰度表、代谢组丰度表、功能基因表（KO 基因家族或通路丰度）、株水平表（Strain2bScan 输出）、分组元数据、分类注释表
- **表头**：普通表头，以及 `#NAME`、`#OTU ID`、`#SampleID` 开头的表头（2bRAD-M、QIIME 导出）都能识别
- **方向**：样本在行或在列都可以，平台用元数据里的样本 ID 判定方向
- **数值**：计数或相对丰度均可；基于计数的模型（DESeq2、edgeR、ANCOM-BC）需要原始计数；ALDEx2-style 页签两者都能跑（它自己选伪计数）
- **即时反馈**：读不懂的文件（不是表格、只有表头、编码错误）在上传时就被拒绝（HTTP 422）并说明原因，不会进入会话
- **限额**：单文件 100 MB、每个会话 10 个文件、每个账号 500 MB（见 [常见问题](#常见问题faq)）

### 2. 物种水平分析（Microbiome 页）

| 分组 | 分析 |
|---|---|
| Community | Alpha Diversity、Beta Diversity（Bray-Curtis / Jaccard / Euclidean）、Composition、PERMANOVA、Rarefaction、Taxonomy Bar、Core Microbiome |
| Differential | Wilcoxon、t-test、ANCOM-BC（R）、LEfSe 与 MaAsLin3（Python 近似，需勾选允许） |
| Network & Function | 相关网络（SparCC / Pearson / Spearman）、KEGG Pathway Analysis（基于 KEGG REST 的真实 KO → 通路映射）、PICRUSt2 Functional Prediction（默认拒绝，见下） |
| Advanced | Dimensionality Reduction（t-SNE / UMAP）、Hierarchical Clustering、Source Tracking（FEAST 式实现，非 FEAST R 包）、ALDEx2-style（Python 的 CLR + t / Mann-Whitney 检验，不是 R 包；结果标注为近似；分组列有三个及以上水平时须选参照组与比较组，或显式选跨全部组的 Kruskal-Wallis）、Songbird、WGCNA（R）、Enterotype |
| Additional Plots | Volcano、Random Forest |

需要系统发育树的距离（UniFrac）没有提供——上传数据里没有树。PICRUSt2 功能预测默认拒绝：仓库里内置的参考表是演示用的手写表，
不是真实的 KO 参考；请在平台外运行 PICRUSt2 / HUMAnN，把得到的 KO 表作为“功能基因表”上传，再做 KEGG 通路富集。

### 3. 功能基因与代谢组

- **功能基因表**（HUMAnN3 基因家族、KO 表）与**代谢组表**都作为特征表分析：PCA、PERMANOVA、差异分析等与菌群表共用同一套接口
- **KEGG 通路富集**：在 KO 表上做超几何（Fisher）检验，前景集是两组间差异的 KO（Wilcoxon，BH 校正）；通路映射在运行时取自 KEGG REST
- **代谢组**：Metabolome PCA（z-score）、Marker Discovery（log1p + Welch t 检验）、OPLS-DA、代谢物类别富集
- 上传的是通路丰度表（行是通路 ID）而不是 KO 表时，KEGG 富集会说明并提示用 `humann_regroup_table` 重新分组

### 4. 株水平分析 ⭐

输入 Strain2bScan 输出（长表：`sample_id`、`species`、`strain`、`abundance`）。

- **Composition**：每个物种的株水平组成谱
- **Diversity**：Strain Richness、Strain Alpha Diversity、Strain Dominance Index
- **Differential**：组间株组成差异检验（含火山图）；Strain Replacement Score 量化组间株替换程度
- **Network**：株共现 / 互斥网络

### 5. 多组学整合

**Multi-omics 页**（菌群表 + 代谢组表）：

| 标签 | 分析 |
|---|---|
| Individual Omics | Microbiome PCoA（Bray-Curtis）、Metabolome PCA（z-score）、PERMANOVA、Marker Discovery（代谢组：log1p + Welch t；菌群：CLR + Wilcoxon） |
| Integration | Procrustes、Mantel Test、Sparse CCA、RDA、O2PLS、MOFA+（mofapy2）、DIABLO（mixOmics `block.splsda`） |
| Feature-level | Cross-omics Correlation Heatmap |

**Agent 的 31 个整合模块**按下面的协议组织。

#### 宏基因组 + 代谢组的八步分析协议

依据 Muller, Bamberger & Borenstein（*Nature Microbiology* 2026）的中文导读，Agent 页提供 4 个可直接运行的协议剧本：
**样本对应 → 逐层质控 → 基础结果 → 整体关联 → 定位具体菌与代谢物 → 预测 / 分型 → 生物学知识 → 验证实验**。

| 想回答的问题 | 平台模块 | 保真度 |
|---|---|---|
| 两组学整体相关吗？ | `mantel_test`、`partial_mantel`、`procrustes`、`mofa`（mofapy2 / MOFA+） | 官方软件 / 如实重实现 |
| 哪些菌与哪些代谢物相关？ | `adjusted_association`、`halla`、`wgcna`（R WGCNA）、`mmvec`（NumPy 重实现） | 如实重实现 / 官方软件 |
| 多组学共享什么变化？ | `spls`（mixOmics）、`sparse_cca`、`mofa`、`o2pls` | 官方软件 / 如实重实现 |
| 能用菌群预测代谢物吗？ | `melonnpan`、`mimenet`、`mmvec` | in the style of / 如实重实现 |
| 哪类数据最能区分疾病？合并后更好吗？ | `layer_association`、`integration_strategy`、`diablo`（mixOmics block.splsda） | in the style of / 官方软件 |
| 患者能分成不同亚型吗？ | `snf`、`icluster`（含 bootstrap 稳定性） | 如实重实现 |
| 微生物可能生产哪种代谢物？ | `metabolic_contribution`（近似）、`knowledge_linked_association`、`pathway_kegg` | 近似 / in the style of |

每个结果都写明实际计算它的引擎与保真度；综述提到但平台未提供的方法（MOGONET、MintTea、JIVE、AMON、MIntO、timeOmics 等）在
`GET /api/v1/agent/method-selector` 里连同“需要什么”一并列出。两层样本 ID 不同时按设计键（个体 + 时间点 + 部位）配对，
协变量（年龄、性别、批次、用药……）在剧本里自动识别并可覆盖。同一个人多次取样的数据在元数据里给出个体列时，
PERMANOVA 按个体限制置换、预测类模块按个体留出折，Mantel / MOFA+ / mmvec / HAllA / 分型等把样本当独立观测的模块
自动改为每个个体一行并在结果里写明——261 个样本来自 38 人时，有效样本量是 38。完整评估矩阵、协议各步的决策点与
五类误判见 [docs/multiomics_protocol.md](docs/multiomics_protocol.md)，真实数据上的证据运行见
[docs/validation/multiomics_protocol/](docs/validation/multiomics_protocol/)。

### 6. 多部位分析（Multi-site 页）

同一批受试者在多个部位取样（或纵向多次取样）的数据：

- **Cross-Site Comparison**：按部位的 PCoA 与 PERMANOVA
- **Site-Specific Markers**：各部位相对参考部位的标志物
- **Temporal**：纵向 / 进展分析（需要时间列）
- **Cross-Site Network**：跨部位网络比较

### 7. Agent 页

用一句话描述想做的分析，Agent 生成可编辑的分析计划并逐步执行。可用的 80 个模块分为五类：

| 类别 | 数量 | 例子 |
|---|---|---|
| 预处理 | 8 | 数据校验、归一化、缺失值填补、批次校正、离群检测、样本对应核对、各组学质控、功效分析 |
| 单组学 | 23 | alpha / beta 多样性、PCoA / NMDS、PERMANOVA（含按个体限制）、ANOSIM、SparCC 网络、WGCNA、t-SNE / UMAP、OPLS-DA、肠型、来源追踪、KEGG 富集 |
| 标志物发现 | 10 | ANCOM-BC、ALDEx2-style（模块 `aldex2`）、MaAsLin3、Songbird、Random Forest、配对差异检验、差异检出率 |
| 整合 | 31 | 见上表，另有多部位一致性、跨部位网络、空间梯度、中介分析、因果效应 |
| 可视化与报告 | 8 | 热图、火山图、物种柱状图、稀有曲线、UpSet、envfit、报告生成、验证计划 |

- **剧本（playbooks）**：不用写提示词，从既定研究类型出发——16S 病例对照、宏基因组病例对照、代谢组病例对照、配对干预、
  纵向多组学，以及八步协议的四个剧本（核心、预测、分型、知识）；每个剧本在 Agent 页是一张卡片，点开选好列即可运行
- **从论文到计划**：上传论文 PDF，把它的分析流程重建成一份可确认的计划；已收录的论文使用事先保存的计划
- **配套接口**：方法选择速查表（`/agent/method-selector`）、知识库检索与论文卡片、结果解读、论文段落草稿
- 大语言模型是可选的：没有配置时使用基于规则的规划器和模板化解读，所有分析模块照常可用

### 8. 结果导出

- **图表**：PNG、SVG、JPEG（Plotly.js，可设分辨率）
- **数据表**：CSV；分析页当前使用的特征表可导出为 CSV / TSV / XLSX / JSON / BIOM（`POST /sessions/{id}/export`）
- **报告**：Results 页的结果清单（文本）；完整 PDF 报告（`POST /sessions/{id}/export/report`）

### 9. 结果如实标注

- 每个结果带 `engine` 字段：`R::DESeq2`、`R::ANCOMBC`、`R::mixOmics::spls` 表示真的运行了该 R 包；`python-approx::…` 表示是近似
- 近似方法（LEfSe、MaAsLin3 等）需要显式勾选允许，结果顶部显示 *Python approximation — not the published method*
- 数据不支持的分析（缺分组列、缺个体列、单部位数据做跨部位分析……）返回 400 与一句可以据以行动的说明
- 特征数很大的表（例如全对的 SparCC / SpiecEasi / cross-omics 模型）按预算取方差最大的特征，结果里写明保留了哪些、按什么规则

---

## 快速开始

### 方式一：预构建镜像

Linux / macOS，需已装 Docker（含 Compose）：

```bash
curl -fsSL https://raw.githubusercontent.com/HuangShiLab/Meta2bAnalyst/main/install.sh | bash
```

脚本会生成密钥、从 GHCR 拉取 `huangshilab/meta2banalyst-backend` 与 `huangshilab/meta2banalyst-frontend`（amd64 / arm64）并启动全部服务，
完成后访问 <http://localhost:8080>。升级再跑一遍同一命令即可，数据在 Docker volume 中不丢。
`--offline` 使用已 `docker load` 进本机的镜像；`--help` 查看全部选项（安装目录、绑定地址等）。
如果镜像拉取被拒绝（私有仓库或尚未发布），请改用下面的源码构建。交付设计详见 [docs/delivery-design.md](docs/delivery-design.md)。

### 方式二：源码构建

```bash
git clone https://github.com/HuangShiLab/Meta2bAnalyst.git
cd Meta2bAnalyst
cp docker/.env.example docker/.env     # 至少填 AUTH_SECRET：openssl rand -hex 32
docker compose -f docker/docker-compose.yml up --build -d      # 或 bash docker/build.sh
```

首次构建需要较长时间（R / Bioconductor 包从源码编译，视机器而定，通常数十分钟），之后启动是秒级。四个服务：`redis`、`backend`、`worker`、`frontend`。
API 文档在 <http://localhost:8000/docs>。

### 首次登录

- 平台默认要求登录。第一个管理员账号 `admin` 在用户表为空时创建：密码取 `docker/.env` 里的 `ADMIN_PASSWORD`；
  没有设置时，后端启动日志里打印一次随机密码：
  `docker compose -f docker/docker-compose.yml logs backend | grep -i admin`
- `SEED_STUDENT_ACCOUNTS=true`（默认）会创建课堂账号 `student01`–`student10`，密码由 `STUDENT_ACCOUNT_PASSWORD` 设置；
  首次登录后请修改
- 端口默认只绑定 `127.0.0.1`（仅本机可访问）；要让局域网访问，在 `docker/.env` 里设 `M2B_BIND_ADDR=0.0.0.0`，
  并考虑再加一层 `M2B_ACCESS_PASSWORD`

### 配置

全部配置在 `docker/.env`（模板：[docker/.env.example](docker/.env.example)；根目录的 `.env.example` 只是指向它的说明）。**密钥只写在这个文件里，它已被 git 忽略。**

| 变量 | 作用 | 默认 |
|---|---|---|
| `AUTH_SECRET` | 登录令牌的签名密钥；不设则每次启动随机生成，重启后所有人需重新登录 | — |
| `ADMIN_PASSWORD` | 第一个管理员账号的密码（只在用户表为空时使用） | 随机，打印在日志 |
| `SEED_STUDENT_ACCOUNTS` / `STUDENT_ACCOUNT_PASSWORD` | 课堂账号 `student01`–`student10` | `true` / 内置默认值 |
| `M2B_BIND_ADDR` | 绑定地址：`127.0.0.1` 仅本机，`0.0.0.0` 整个局域网 | `127.0.0.1` |
| `M2B_ACCESS_PASSWORD` / `M2B_ACCESS_USER` | 在逐用户登录之外再加一层站点口令（Nginx basic auth） | 空（关闭） |
| `KIMI_API_KEY` / `KIMI_BASE_URL` / `KIMI_MODEL` | 大语言模型（任意 OpenAI 兼容接口）；留空则不启用 | 空 |
| `LLM_PROVIDER` | 接口预设：`kimi`、`bigmodel`、`deepseek`、`openai`；`LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` 可覆盖 | `kimi` |
| `M2B_LLM_DAILY_QUOTA` | 每个用户每天的大语言模型调用次数；`0` 为不限 | 20 |
| `LLM_RETRY_WAITS` / `LLM_RATE_LIMIT_COOLDOWN` | 接口返回 429 / 5xx 时的重试间隔与冷却时间（秒） | `10,30,60` / 60 |
| `M2B_VERSION` / `M2B_REGISTRY` | 预构建镜像的标签与仓库（`install.sh` 方式） | `latest` / `ghcr.io/huangshilab` |

### 本地开发（不用 Docker）

```bash
# 后端（终端 1）
cd backend
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000      # http://localhost:8000

# 前端（终端 2，Node 22）
cd frontend
npm install
npm run dev                                     # http://localhost:5173，/api 代理到 8000
```

这种方式不装 R：需要 R 包的方法（DESeq2、edgeR、ANCOM-BC、WGCNA、mixOmics 等）会返回 400 并说明未安装，这是预期行为。

---

## 使用指南

1. **登录后进入 Upload 页**。两种起步方式：
   - *Upload Now*：选管线（或 Generic），为每个文件选数据类型，上传；
   - *Example Data*：点一下载入 demo 数据集——**Microbiome**、**Metabolome**、**Multi-omics**（Huang et al., mBio 2021 的 261 个样本）、**Multi-site Multi-omics**（唾液 + 尿液）
2. **（可选）数据检查 → 过滤 → 标准化**：上传完成后点 *Data Inspection* 查看样本是否与元数据对上、各样本测序量与稀疏度，
   需要时再过滤低丰度特征、做标准化。这几步只针对菌群特征表；跳过它们也可以直接分析
3. **进入分析页**（Microbiome / Multi-omics / Multi-site / Strain），当前会话里的表会自动带出；选分组变量和参数，点运行。
   大表的分析由后台 worker 执行，页面上显示进度
4. **或进入 Agent 页**：用自然语言描述，或从剧本卡片开始
5. **在 Results 页查看与导出**

数据检查、过滤、标准化的细节见 [用户手册](docs/user_manual.md)；课堂上手把手的流程见 [学生指南](docs/student-guide.md)。

**样本名必须与元数据完全一致**（区分大小写）。全部对上时分析使用全部样本；只有一部分对上时会给出警告并用对上的样本；
一个都对不上时拒绝继续。统计检验需要每组有多个样本；株水平等分析对样本量的具体建议见[统计方法说明](#统计方法说明)。

---

## 支持的输入格式详解

### 上传页的数据类型

| 数据类型 | 内容 | 备注 |
|---|---|---|
| Microbiome abundance table | 物种 / 属 / ASV / OTU 丰度表，行是特征、列是样本（或相反） | 计数或相对丰度 |
| Metabolome abundance table | 代谢物丰度表 | |
| Functional gene table | KO 基因家族或通路丰度表（HUMAnN3 输出） | KEGG 富集需要 KO 表 |
| Strain abundance table | Strain2bScan 输出的长表 | 列：`sample_id`、`species`、`strain`、`abundance` |
| Grouping metadata | 行是样本，列是变量；第一列是样本 ID | `#SampleID` / `sample_id` / `#NAME` 开头均可 |
| Taxonomy table | 特征 → 分类注释 | 随会话保存；当前分析结果里的特征名仍沿用特征表中的 ID |

### 各管线的示例文件（`backend/examples/`）

| 管线 | 文件 | 内容 |
|---|---|---|
| 2bRAD-M | `2brad_m_species.csv` | 100 个物种 × 30 个样本（`#NAME` 表头） |
| | `2brad_m_function.csv` | 50 个 KO × 30 个样本 |
| | `metadata_gut.csv` | 30 个样本 × 4 个变量（`group`、`age`、`sex`、`bmi`；Control / Treatment 各 15） |
| QIIME 2 / BIOM | `qiime_feature_table.biom` | 100 个 ASV × 30 个样本（BIOM JSON） |
| | `qiime_feature_table.tsv`、`qiime_feature_table.csv` | 同一张表的 TSV / CSV 版本 |
| | `qiime_taxonomy.tsv`、`qiime_metadata.csv` | 分类注释、元数据 |
| Mothur | `mothur_otu_table.shared` | 100 个 OTU × 30 个样本 |
| | `mothur_otu_taxonomy.taxonomy` | 100 条注释（OTU、Size、Taxonomy） |
| | `mothur_metadata.csv` | 元数据 |
| MetaPhlAn | `metaphlan_abundance.tsv` | 19 个分类单元 × 20 个样本 |
| | `metaphlan_metadata.tsv` | 元数据 |
| HUMAnN3 | `humann3_genefamilies.tsv` | 10 个基因家族 × 20 个样本 |
| | `humann3_pathabundance.tsv` | 15 条通路 × 20 个样本 |
| | `humann3_metadata.tsv` | 元数据 |
| 株水平 | `strain2bscan_output.csv` | 653 条记录：30 个样本、5 个物种的株组成 |

### 特征表

- 第一行是样本名（或以 `#NAME`、`#OTU ID` 开头），第一列是特征名（OTU / ASV / 物种名 / KO 编号 / 代谢物名）
- 值为非负数值
- 示例：

```csv
#NAME,Sample1,Sample2,Sample3
OTU_1,100,150,80
OTU_2,50,0,120
```

### 元数据

- 首行是变量名，第一列是样本 ID（与特征表的样本名完全一致，区分大小写）
- 分组变量、协变量、受试者 ID、时间点、部位各占一列；列名能自解释（如 `group`、`age`、`sex`、`subject`、`timepoint`、`site`），Agent 的剧本会自动识别它们
- 示例：

```csv
#SampleID,group,age,sex,site
Sample1,Control,30,F,SiteA
Sample2,Treatment,41,M,SiteA
Sample3,Control,35,F,SiteB
```

---

## 统计方法说明

### Alpha 多样性

| 指标 | 说明 | 适用场景 |
|------|------|---------|
| **Shannon** | 丰富度和均匀度综合指数，值越高多样性越高 | 通用指标，推荐默认使用 |
| **Simpson** | 优势度指数，值越高优势种越明显 | 关注群落优势度 |
| **Chao1** | 基于稀有物种的丰富度估计 | 样本量较小时估计真实丰富度 |
| **ACE** | 基于覆盖度的丰富度估计，类似 Chao1 | 样本量较小时 |
| **Observed** | 实际观测到的特征（OTU / ASV / 物种）数量 | 直观丰富度 |
| **Pielou** | 均匀度指数（Shannon / ln(Richness)），范围 0–1 | 评估群落均匀程度 |

### Beta 多样性

| 距离 | 说明 | 适用场景 |
|------|------|---------|
| **Bray-Curtis** | 最常用的生态学距离，考虑丰度差异，范围 0–1 | 默认推荐 |
| **Jaccard** | 只考虑特征存在 / 缺失，不考虑丰度 | 关注群落成员组成 |
| **Euclidean** | 欧氏距离，对异常值敏感 | 标准化后使用 |
| **Manhattan** | 曼哈顿距离，绝对差之和 | 对异常值较稳健（层次聚类） |
| **Aitchison** | 相对丰度 → 零值乘性替换 → CLR 后的欧氏距离 | 成分数据的 Ordination |

Microbiome 页的 Beta Diversity 面板提供 Bray-Curtis / Jaccard / Euclidean，PERMANOVA 与 ANOSIM 提供 Bray-Curtis / Jaccard，
层次聚类另有 Manhattan；Aitchison 由分析引擎实现，可通过 API（`metric: "aitchison"`）使用，页面的下拉框暂未列出。
排布用 PCoA 或 NMDS；分组差异用 PERMANOVA 或 ANOSIM。同一受试者多次取样的数据，Agent 的 `permanova_strata` 模块按个体限制置换
（R `vegan::adonis2`）。UniFrac 没有提供：它需要系统发育树，而上传的数据里没有。

### 差异分析

| 方法 | 类型 | 说明 | 适用场景 |
|------|------|------|---------|
| **Wilcoxon** | 非参数检验 | 两组比较，不假设分布 | 小样本、非正态分布，推荐默认 |
| **t-test** | 参数检验 | 两组比较，假设正态分布和方差齐性 | 大样本、近似正态分布 |
| **ANOVA / Kruskal-Wallis** | 参数 / 非参数 | 多组比较 | 大样本 / 小样本 |
| **DESeq2** | 负二项广义线性模型（R） | 保守，控制 FDR | 原始计数，严格控制假阳性 |
| **edgeR** | 负二项广义线性模型（R） | 较敏感，检验效能高 | 原始计数，探索性分析 |
| **ANCOM-BC** | 组成感知的差异检验（R） | 处理测序深度与组成偏差 | 属 / 种水平表 |
| **ALDEx2-style** | 单次 CLR + Welch t / Mann-Whitney（Python；没有 ALDEx2 的 Dirichlet 抽样，结果标注为近似）。分组列有三个及以上水平时指定参照组与比较组（接口参数 `comparisons: [参照, 比较]`，效应 = 比较组 − 参照组），或显式选跨全部组的 Kruskal-Wallis——不会悄悄换检验。真正的 ALDEx2（R）只在 Agent 的配对差异检验 `paired_aldex2` 里运行，需要原始计数 | 小样本稳健 | 属 / 种水平表 |
| **MaAsLin3** | 多变量线性模型 | 镜像里没有 R 包 `maaslin3`：平台提供的是 Python 近似，需勾选允许，结果标注为近似 | 需要协变量校正 |
| **LEfSe** | — | 镜像里没有 R 包 `lefser`：平台的 Python 近似用 Kruskal-Wallis 筛选 + 标准化均差代替 LDA 效应量；需勾选允许，**不可按 LEfSe 报告** | 生物标志物发现，多组比较 |

> **方法选择建议**
> - 两组比较，样本量 < 30：优先 Wilcoxon
> - 两组比较，样本量 ≥ 30：t-test 或 Wilcoxon 均可
> - 多组比较，探索性：Kruskal-Wallis + 事后检验
> - 属 / 种水平表、想控制组成偏差：ANCOM-BC
> - 原始计数，严格控制假阳性：DESeq2；高检验效能：edgeR

### 株水平统计 ⭐

| 指标 | 说明 | 计算方式 |
|------|------|---------|
| **Strain Richness** | 每个物种检测到的株数量 | 物种内不同株的计数 |
| **Strain Alpha Diversity** | 物种内株的多样性 | Shannon / Simpson 指数应用于株组成 |
| **Strain Dominance Index** | 某株在物种内的优势程度 | 该株丰度 / 物种总丰度 |
| **Strain Replacement Score** | 组间株组成替换程度 | 1 − 组间株组成的 Jaccard 相似度 |
| **Strain Co-occurrence Network** | 株共现 / 互斥网络 | 基于株丰度的相关性构建网络 |

株水平分析建议每组至少 10 个样本，每个核心物种至少检出 3 个株。

---

## 项目结构

```
Meta2bAnalyst/
├── backend/                  # FastAPI 后端
│   ├── app/
│   │   ├── api/routes/       # auth、sessions、upload、data、analysis、agent、multisite、strain、export、workflows
│   │   ├── agent/            # Agent：规划器、执行器、模块注册表、剧本、协议、知识库
│   │   ├── services/         # 分析实现（Python；经 rpy2 调用 R）
│   │   ├── tasks/            # Celery 任务（大表的异步分析）
│   │   ├── config.py         # 配置（环境变量）
│   │   └── main.py           # 应用入口与路由注册
│   ├── examples/             # 各管线的示例文件
│   ├── scripts/              # 冒烟测试、示例数据生成等工具脚本
│   ├── tests/                # pytest 测试
│   └── requirements.txt
├── frontend/                 # React 19 + TypeScript + Vite 前端
│   ├── src/
│   │   ├── pages/            # 页面（上传、各分析页、Agent、结果……）
│   │   ├── components/       # UI 组件（shadcn/ui）与数据源选择器
│   │   ├── hooks/ stores/ services/ utils/
│   │   └── lib/demoDatasets.ts   # 4 个 demo 数据集的定义
│   ├── e2e/                  # Playwright 端到端测试
│   └── nginx.conf            # 开发用
├── docker/                   # Dockerfile、docker-compose.yml、.env.example、build.sh、Nginx 配置
├── sample_data/              # demo 数据集（4 个）与标志性研究样例库
│   ├── microbiome/ metabolome/ multi-omics/ multi-site-multi-omics/
│   └── collections/          # HMP2、American Gut、EMP 等公开数据的获取说明
├── scripts/                  # 模块执行矩阵、接口检查、知识库挖掘等脚本
├── docs/                     # 用户手册、学生指南、API 指南、协议、方法综述、部署与交付设计、验证记录
│   └── validation/           # 样例数据上的模块矩阵与接口检查、多组学协议证据运行
├── install.sh                # 预构建镜像的一键安装
├── CHANGELOG.md
├── CONTRIBUTING.md
├── QUICKSTART.md
└── README.md                 # 本文件
```

---

## 技术栈

| 组件 | 技术 | 说明 |
|------|------|------|
| 前端框架 | React 19 + TypeScript | 函数组件 + Hooks，类型安全 |
| 构建工具 | Vite 8 | 开发服务器与生产打包 |
| 路由 / 状态 | React Router 7 · Zustand 5 | |
| UI 组件 | Tailwind CSS + shadcn/ui | |
| 可视化 | Plotly.js 3（react-plotly.js 4） | 交互式图表，可导出 PNG / SVG / JPEG |
| 端到端测试 | Playwright | 在部署好的栈上逐页点击 |
| 后端框架 | Python 3.12 · FastAPI | 异步 API，自动生成 OpenAPI 文档 |
| 数据库 | SQLAlchemy + SQLite（默认） | `DATABASE_URL` 可指向 PostgreSQL |
| 队列 | Redis + Celery | 大表的异步分析 |
| 数据处理 | Pandas · NumPy · SciPy · scikit-learn · statsmodels · biom-format | |
| R | R 4.4（Bioconductor 3.20）经 rpy2 | DESeq2、edgeR、vegan、ANCOMBC、ALDEx2、WGCNA、mixOmics、sva、phyloseq 等 |
| 多组学模型 | mofapy2（MOFA+）、NumPy / SciPy 实现 | mmvec、HAllA、SNF、iCluster、MelonnPan、MiMeNet 等为如实重实现并如实标注 |
| 大语言模型 | 任意 OpenAI 兼容接口（可选） | 规划、解读、从论文到计划 |
| 部署 | Docker Compose + Nginx | 四个服务；镜像含 R / Bioconductor |

---

## API

后端基于 FastAPI 生成 OpenAPI 规范（107 个操作）：

- **Swagger UI**：<http://localhost:8000/docs>
- **ReDoc**：<http://localhost:8000/redoc>

| 路由组 | 数量 | 内容 |
|---|---|---|
| `/api/v1/auth` | 7 | 登录、当前用户与用量、修改密码、用户管理 |
| `/api/v1/sessions` | 5 | 会话的增删改查 |
| `/api/v1/sessions/{id}/upload`、`/files` | 5 | 上传（含分片）、进度、文件列表 |
| `/api/v1/sessions/{id}/inspect`、`/filter`、`/normalize` | 4 | 数据检查、过滤、标准化、元数据列 |
| `/api/v1/sessions/{id}/analyze/*` | 39 | 各分析接口与任务状态 / 结果 |
| `/api/v1/sessions/{id}/analyze/strain/*` | 10 | 株水平分析 |
| `/api/v1/sessions/{id}/analyze/multisite-*` | 5 | 多部位分析 |
| `/api/v1/sessions/{id}/export*` | 3 | 导出数据 / 结果 / 报告与下载 |
| `/api/v1/agent/*` | 23 | 模块、计划、执行、剧本、协议、方法速查表、知识库、论文到计划、写作 |
| `/api/v1/workflows` | 4 | 工作流的保存与读取 |

最常用的几条：

```text
POST /api/v1/auth/login                          # 换取令牌
POST /api/v1/sessions                            # 创建会话
POST /api/v1/sessions/{id}/upload                # 上传文件（file_type + file）
GET  /api/v1/sessions/{id}/inspect               # 数据检查
POST /api/v1/sessions/{id}/analyze/alpha-diversity
GET  /api/v1/sessions/{id}/jobs/{job_id}/result
POST /api/v1/sessions/{id}/export                # {"format": "csv"} 导出当前特征表
POST /api/v1/sessions/{id}/export/report         # PDF 报告
```

完整说明与 Python / cURL 示例见 [docs/api_guide.md](docs/api_guide.md)。

---

## 示例数据

### demo 数据集（Upload 页一键载入，文件在 `sample_data/`）

来自 Huang et al., *mBio* 2021;12(2):e03281-20（[doi:10.1128/mbio.03281-20](https://doi.org/10.1128/mbio.03281-20)，CC BY 4.0）的纵向牙龈多组学研究：

| 数据集 | 内容 | 形状 |
|---|---|---|
| Microbiome | 属水平丰度表 + 元数据（19 个临床 / 随访变量） | 45 × 261 |
| Metabolome | 代谢物丰度表 + 元数据（15 个变量） | 1125 × 261 |
| Multi-omics | 以上两张表 + 合并的元数据 | |
| Multi-site Multi-omics | 唾液 + 尿液：GTDB 物种表各一张、正 / 负离子代谢组表各两张、各部位元数据 | 101 名受试者 |

样本 ID 形如 `H3003_0`（受试者 + 就诊次）；可用的分组变量有 `Group`、`Visit`、`Plaque`、`Host_ID` 等。
多部位数据集的说明见 [sample_data/multi-site-multi-omics/README.md](sample_data/multi-site-multi-omics/README.md)。

### 各管线的示例文件

在 `backend/examples/`（见[上表](#各管线的示例文件backendexamples)），Upload 页每种管线都能一键载入对应的示例。

### 标志性研究样例库

`sample_data/collections/` 汇总了 HMP2（iHMP / IBDMDB）、American Gut、Earth Microbiome Project、Moving Pictures 等
公开研究的表格与获取说明，用于 Agent 的真实世界测试；说明见 [sample_data/collections/README.md](sample_data/collections/README.md)。

---

## 验证

- **后端测试**：`backend/tests/`（pytest），1755 例——解析器、每个分析模块、接口契约与回归（2026-12-25：1753 通过、2 跳过）
- **端到端测试**：`frontend/e2e/`（Playwright），在部署好的栈上逐页上传、运行、核对结果，共 67 例
- **样例数据全量复检**：80 个 Agent 模块 × 6 个数据集共 480 格——298 格完整产出，182 格如实拒绝（每格附可据以行动的说明），0 格崩溃或超时（2026-12-25 复检：此前“完整”的 4 格其实把性别当成了身体部位，现为如实拒绝）；
  分析页 74 个接口——59 个正常，15 个预期拒绝，0 个错误。记录见 [docs/validation/sample_data_modules/](docs/validation/sample_data_modules/)
- **多组学协议证据运行**：见 [docs/validation/multiomics_protocol/](docs/validation/multiomics_protocol/)

```bash
# 后端测试：在本机构建的镜像里跑（本机不用装 R，R 相关路径只能在容器内验证）
docker build -f docker/backend.Dockerfile -t meta2banalyst-backend:local .
docker run --rm -v "$PWD/backend/app:/app/app:ro" -v "$PWD/backend/tests:/app/tests:ro" -w /app \
  -e REDIS_URL=redis://127.0.0.1:1/0 -e CELERY_BROKER_URL=memory:// -e CELERY_RESULT_BACKEND=cache+memory:// \
  meta2banalyst-backend:local python -m pytest tests -q -p no:cacheprovider

# 端到端测试（需要开发栈在运行）
cd frontend && npm ci && E2E_BASE_URL=http://localhost:8080 npx playwright test \
  e2e/upload.spec.ts e2e/modules.spec.ts e2e/playbooks.spec.ts e2e/paper_saved_plan.spec.ts --workers=1
```

---

## 常见问题（FAQ）

### Q: 上传文件大小限制是多少？
A: 默认单文件最大 100 MB（`MAX_FILE_SIZE`，单位字节）、每个会话最多 10 个文件（`MAX_UPLOAD_FILES`）、每个账号 500 MB 存储配额（`USER_QUOTA_MB`）。
源码部署时这三个值可用环境变量覆盖，例如 `MAX_FILE_SIZE=209715200` 把单文件上限提到 200 MB。
Docker Compose 部署时 `MAX_FILE_SIZE` 写在 `docker/docker-compose.yml` 的 `environment` 里（它优先于 `.env`），另外两个变量需要自行加到该文件的 `environment` 中才会传入容器。

### Q: 上传被拒绝，提示“Could not read …”，怎么办？
A: 平台读不懂这个文件：它不是表格、只有表头、编码不是 UTF-8，或者数据类型选错了（例如把 Strain2bScan 的表选成了菌群丰度表）。
核对数据类型，或先用对应管线的示例文件走一遍。被拒绝的文件不会进入会话。

### Q: 支持哪些浏览器？
A: 界面在 Chrome（Chromium）上经过端到端测试；Firefox、Safari、Edge 应当可用，但没有做过系统测试。

### Q: 我的数据安全吗？
A: 分析计算都在您自己的服务器或 Docker 容器里完成，不上传到任何云端服务。两处例外：
- **KEGG 通路富集**在运行时从 KEGG 的公开接口（`rest.kegg.jp`）下载 KO → 通路映射表并缓存到本地——只读取公开数据，不发送你的数据；
  完全离线的部署在缓存为空时，这项分析会说明拿不到映射
- **大语言模型**（可选）：只有在配置了密钥时，Agent 页的规划、解读和“从论文到计划”才会把提示词（可能包含列名、统计摘要）发送给所配置的接口；
  不配置密钥则不联网

会话与文件由用户在 My Data 页删除；管理员删除用户时，该用户的会话保留为共享会话。

### Q: 为什么样本名匹配失败？
A: 常见原因：
1. 大小写不一致（如 `Sample1` vs `sample1`）——系统区分大小写
2. 额外空格或不可见字符（如 `Sample1 ` vs `Sample1`）——建议清理样本名
3. 特征表与元数据样本顺序不同——系统按名字匹配，顺序无关
4. 元数据包含特征表里没有的样本——只有对上的样本会进入分析，并给出警告

### Q: 标准化方法和分析类型如何搭配？
A: 过滤 / 标准化页里的方法：
- Alpha / Beta 多样性：TSS 或 CSS
- 差异分析（DESeq2 / edgeR / ANCOM-BC）：使用原始计数或 TMM / RLE，**不要**预先做 CLR 转换；ALDEx2-style 页签自己加伪计数再做 CLR，同样不要预先转换
- 机器学习 / 聚类：TSS、CSS 或 CLR
- 相关性 / 网络分析：CLR 转换

Scaling（TSS / CSS / UQ / rarefaction）与 Transformation（CLR / RLE / TMM）互斥，每次只能选一种。
不经过这些页也可以：各分析页与 Agent 模块会按需要自行变换（例如 Multi-omics 页的标志物发现先做 CLR，代谢组 PCA 先做 z-score）。

### Q: 结果里的 `engine` / “Python approximation” 是什么意思？
A: `engine` 写明实际计算该结果的软件：`R::…` 是对应的 R 包，`python::…` 是 Python 实现，`python-approx::…` 是近似。
带 *Python approximation — not the published method* 横幅的结果（LEfSe、MaAsLin3 等）不是原方法，论文里不能按原方法名报告。

### Q: 分析返回 400 和一段说明，是出错了吗？
A: 多数情况是数据不支持这项分析（缺分组列、缺受试者列、单部位数据做跨部位分析、需要两层数据而会话只有一层……）。
说明里会写需要什么；按说明补上列或数据后重试。

### Q: 大表很慢怎么办？
A: 超过 1000 个特征或 100 个样本的分析（且后台 worker 在线时）自动交给 worker。全对建模的模块（SparCC / SpiecEasi、cross-omics 模型等）按预算只取方差最大的特征，
结果里写明保留了哪些特征、按什么规则。

### Q: 如何引用 Meta2bAnalyst？
A: 软件论文尚未发表。在此之前，请引用本仓库并注明使用的版本或提交号：
> Huang Shi Lab (2026). Meta2bAnalyst: a one-stop downstream analysis platform for microbiome data. https://github.com/HuangShiLab/Meta2bAnalyst

方法学引用（按实际使用的方法）包括：2bRAD-M（Sun, Huang et al., *Genome Biology* 2022;23:36）与各统计方法的原始文献，
见 [docs/method_review.md](docs/method_review.md)。论文发表后此处会补充引用信息。

---

## 贡献指南

欢迎为 Meta2bAnalyst 贡献代码、文档、示例数据或问题反馈！详细的贡献流程、代码规范、开发环境搭建和 Pull Request 指南请参阅 [CONTRIBUTING.md](CONTRIBUTING.md)。

简要流程：
1. Fork 本仓库
2. 创建功能分支（`git checkout -b feature/your-feature`）
3. 提交更改（`git commit -m 'feat: add some feature'`）
4. 推送分支（`git push origin feature/your-feature`）
5. 创建 Pull Request

---

## 许可证

本项目采用 [MIT License](LICENSE) 开源许可证。

Copyright © 2026 Huang Shi Lab, The University of Hong Kong.

---

## 联系我们

- 问题反馈与功能建议：[GitHub Issues](https://github.com/HuangShiLab/Meta2bAnalyst/issues)
- 部署到内网、镜像获取与其他事宜：见 [docs/intranet-deployment.md](docs/intranet-deployment.md) 与 [docs/distribution-and-pricing.md](docs/distribution-and-pricing.md)
