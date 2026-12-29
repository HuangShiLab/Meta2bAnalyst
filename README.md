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
| Upload | `/upload` | 上传自己的数据，或一键载入 7 个 demo 数据集（4 个来自 Huang mBio 2021，3 个来自公开标志性研究） |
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

页面上分四个标签，左边选分析类型与参数，右边点 **Run Analysis**：

| 标签 | 分析（页面上的名称） |
|---|---|
| Community Structure | Alpha Diversity、Beta Diversity（Bray-Curtis / Jaccard / Euclidean）、Composition、PERMANOVA（同时给出 ANOSIM）、Rarefaction、Taxonomy Bar、Core Microbiome |
| Differential Analysis | Wilcoxon rank-sum、t-test、ANCOM-BC（R）、LEfSe 与 MaAsLin3（Python 近似，须勾选 *Run the approximation anyway*）；Additional Plots：Generate Volcano Plot、Random Forest Importance |
| Network & Function | Correlation Network（SparCC / Pearson / Spearman）、KEGG Pathway Analysis（基于 KEGG REST 的真实 KO → 通路映射）、PICRUSt2 Functional Prediction（默认拒绝，见下） |
| Advanced Methods | Dimensionality Reduction（t-SNE / UMAP）、Hierarchical Clustering、Source Tracking (FEAST)（FEAST 式实现，非 FEAST R 包）、ALDEx2-style (Python)、Songbird、WGCNA（R）、Enterotype |

需要系统发育树的距离（UniFrac）没有提供——上传数据里没有树。PICRUSt2 功能预测默认拒绝：仓库里内置的参考表是演示用的手写表，
不是真实的 KO 参考；请在平台外运行 PICRUSt2 / HUMAnN，把得到的 KO 表作为“功能基因表”上传，再做 KEGG 通路富集。
DESeq2 与 edgeR 也在镜像里，但**只能经 API 调用**（`/analyze/differential`，`test_method: "deseq2"` / `"edger"`，需要原始计数），页面的下拉框没有列出；
传入页面或接口不认识的检验名会得到 400 与支持列表，而不是悄悄换成别的检验。

### 3. 功能基因与代谢组

- **功能基因表**（HUMAnN3 基因家族、KO 表）与**代谢组表**都作为特征表分析：PCA、PERMANOVA、差异分析等与菌群表共用同一套接口
- **KEGG 通路富集**：在 KO 表上做超几何（Fisher）检验，前景集是两组间差异的 KO（Wilcoxon，BH 校正）；通路映射在运行时取自 KEGG REST
- **代谢组**：Multi-omics 页的 Metabolome PCA（z-score）与 Marker Discovery（log1p + Welch t 检验）；OPLS-DA 与代谢物类别富集是 Agent 模块（`opls_da`、`metabolite_class_enrichment`）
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

同一批受试者在多个部位取样（或纵向多次取样）的数据，页面上的四个标签：

- **Cross-Site Comparison**：按部位的 PCoA、PERMANOVA (Site Effect)、部位两两比较（Pairwise Beta-Diversity）
- **Site-Specific Markers**：各部位相对参考部位的标志物（Wilcoxon vs reference site）
- **Temporal / Progression**：纵向 / 进展分析（需要时间列）
- **Cross-Site Network**：跨部位网络比较（Spearman）

Data Configuration 里选 Site Column、Subject Column、Time/Visit Column 与 Reference Site；只有单部位数据时，跨部位分析会拒绝并说明原因。

### 7. Agent 页

用一句话描述想做的分析，Agent 生成可编辑的分析计划并逐步执行。可用的 80 个模块分为五类：

| 类别 | 数量 | 例子 |
|---|---|---|
| 预处理 | 8 | 数据校验、归一化、缺失值填补、批次校正、离群检测、样本对应核对、各组学质控、功效分析 |
| 单组学 | 23 | alpha / beta 多样性、PCoA / NMDS、PERMANOVA（含按个体限制）、ANOSIM、SparCC 网络、WGCNA、t-SNE / UMAP、OPLS-DA、肠型、来源追踪、KEGG 富集 |
| 标志物发现 | 10 | ANCOM-BC、ALDEx2-style（模块 `aldex2`）、MaAsLin3、Songbird、Random Forest、配对差异检验、差异检出率 |
| 整合 | 31 | 见上表，另有多部位一致性、跨部位网络、空间梯度、中介分析、因果效应 |
| 可视化与报告 | 8 | 热图、火山图、物种柱状图、稀有曲线、UpSet、envfit、报告生成、验证计划 |

- **怎么用**：Agent 页需要先有数据——右上角 *Load demo dataset (7 datasets)…* 一键载入 demo（含 IBD、心脏代谢、CRC 三套公开数据），或先在 Upload 页上传。
  在输入框里用一句话描述目标（例：*Does community structure change across visits?*）→ **Send** 生成计划（可编辑）→ **Execute** 执行 → **Interpret** 解读
- **现成提示词**：输入框上方的 5 个按钮（Full pipeline demo、Community shifts across visits、Differential marker screen、Microbe–metabolite links、Clinical variable effects），点一下即填入
- **剧本（playbooks）**：点 **Playbooks** 打开 9 个剧本，不用写提示词——16S 病例对照、宏基因组病例对照、代谢组病例对照、配对干预、
  纵向多组学，以及八步协议的四个剧本（核心、预测、分型、知识）；每个剧本自动认出元数据里的分组与协变量列，核对后即可运行
- **从论文到计划**（*Plan from paper*）：上传论文 PDF，把它的分析流程重建成一份可确认的计划；已收录的论文使用事先保存的计划
- **配套接口**：方法选择速查表（`/agent/method-selector`）、知识库检索与论文卡片、结果解读、论文段落草稿
- **看得出引擎**：每步的统计卡片列出这一步的 `engine`、保真度（`fidelity`）与 `is_approximation`（模块声明了的话）；近似与重新实现不会被显示成原软件
- 大语言模型是可选的：没有配置时使用基于规则的规划器和模板化解读，所有分析模块照常可用

### 8. 结果导出

- **图表**：每个结果卡片右上角的 **PNG** / **SVG**（浏览器内渲染，2 倍分辨率）；分析页另有 **PDF**（单页）
- **数据表**：结果卡片旁的 **CSV**（大表用 *Chunked CSV*）；分析页当前使用的特征表可导出为 CSV / TSV / TXT / XLSX / JSON / BIOM
  （`POST /sessions/{id}/export` 返回 201 与 `download_url`，再 `GET` 该地址取文件）
- **报告**：Results 页的 **Download Report**（结果清单，文本）与 **Download Comprehensive Report (PDF)**（`POST /sessions/{id}/export/report`，直接返回 PDF）

### 9. 结果如实标注

- 每个结果带 `engine` 字段：`R::DESeq2`、`R::ANCOMBC`、`R::mixOmics::spls` 表示真的运行了该 R 包；`python-approx::…` 表示是近似
- 近似方法（LEfSe、MaAsLin3 等）需要显式勾选允许，结果顶部显示 *Python approximation — not the published method*
- 镜像里没有 R 包 `SpiecEasi`（Bioconductor 3.20 没有它的版本），Agent 的 `spiec_easi` 模块运行的是平台按 SPIEC-EASI 步骤写的 Python 实现
  （CLR + 邻域选择 / graphical lasso + StARS 稳定性选择），结果里 `engine: "python::spiec-easi"`、`r_engine_used: false`，方法速查表列为“重新实现”；
  按原方法报告时应写明用的是 Python 实现，而不是 SpiecEasi 软件包。它的 `method: "slr"` 只能由 R 包运行，没有 R 包时返回说明，不会改跑 graphical lasso
- 数据不支持的分析（缺分组列、缺个体列、单部位数据做跨部位分析……）返回 400 与一句可以据以行动的说明
- 特征数很大的表（例如全对的 SparCC / SpiecEasi / cross-omics 模型）按预算取方差最大的特征，结果里写明保留了哪些、按什么规则

---

## 快速开始

### 方式一：预构建镜像（推荐，几分钟）

Linux / macOS（amd64 / arm64），需已装 Docker（含 Compose v2）。一键安装脚本从 GHCR 拉取 `ghcr.io/huangshilab/meta2banalyst-backend` 与
`ghcr.io/huangshilab/meta2banalyst-frontend`，生成密钥并启动全部服务：

```bash
curl -fsSL https://raw.githubusercontent.com/HuangShiLab/Meta2bAnalyst/main/install.sh | bash
```

默认装到当前目录下的 `meta2banalyst/`，版本为 `latest`。常用选项：`--version v0.9.0`（装指定版本）、`--dir PATH`（安装目录）、
`--lan`（局域网可访问）、`--help`。升级：再运行同一条命令，数据在 Docker volume 中不丢。首次要下载约 2.7 GB（后端镜像含 R 与 Bioconductor）。
不能联网的机器改用 [Releases](https://github.com/HuangShiLab/Meta2bAnalyst/releases) 页的离线包（仅 linux/amd64，步骤见
[常见问题](#q-installsh-拉取镜像失败或很慢)），装好后与这里相同。就绪后打开 <http://localhost:8080>：

```bash
cd meta2banalyst
docker compose -f docker-compose.pull.yml --env-file .env ps     # backend 应为 healthy
curl -s http://localhost:8080/health                               # {"status":"healthy",...}
```

端口默认只绑定 `127.0.0.1`（仅本机；要让局域网访问，安装时加 `--lan`，或把 `.env` 里的 `M2B_BIND_ADDR` 改成 `0.0.0.0`）。
这种部署不公布 8000 端口：API 经 `http://localhost:8080/api/v1/…` 访问，没有 Swagger 页面。停止：`docker compose -f docker-compose.pull.yml --env-file .env down`
（保留数据）；连同数据库与上传文件一起删除：加 `-v`。

### 方式二：源码构建

Linux / macOS，需已装 Docker（含 Compose v2）与 Git：

```bash
git clone https://github.com/HuangShiLab/Meta2bAnalyst.git
cd Meta2bAnalyst
cp docker/.env.example docker/.env      # 模板；用编辑器打开它
openssl rand -hex 32                    # 把输出的字符串填到 docker/.env 的 AUTH_SECRET=
docker compose -f docker/docker-compose.yml up --build -d      # 或 bash docker/build.sh
```

`docker/.env` 里至少要有 `AUTH_SECRET`（不设则每次重启后所有人都要重新登录）；顺便填上 `ADMIN_PASSWORD` 会更省事，见下文“首次登录”。
首次构建要把 R / Bioconductor 包从源码编译，需要约 20 GB 可用磁盘（基础镜像 6.4 GB、构建缓存约 8 GB、后端镜像 11.4 GB）。
实测（2026-12-26，Apple M4 Max 16 核，Docker 分配 12 核，清空构建缓存）：后端镜像 14 分钟，其中 R 包约 12 分钟；前端镜像 20 秒。
下载 6.4 GB 基础镜像的时间另计，核数少的机器会更久。之后启动是秒级；只改了 Python 代码再构建约 1 分钟（R 各层走缓存）。
四个服务：`redis`、`backend`、`worker`、`frontend`。确认就绪后打开 <http://localhost:8080>：

```bash
docker compose -f docker/docker-compose.yml ps       # backend 应为 healthy
curl -s http://localhost:8080/health                  # {"status":"healthy",...}
```

前端同时绑定 8080 与 80 两个端口（默认都只在 `127.0.0.1`）。API 文档（Swagger UI）在 <http://localhost:8000/docs>——
只有源码构建的部署会公布后端的 8000 端口。停止：`docker compose -f docker/docker-compose.yml down`（保留数据）；
连同数据库与上传文件一起删除：`down -v`。

### 首次登录

平台默认要求登录。访客（登录页的 *Continue as guest*）只能浏览页面；载入 demo 数据集和上传数据都需要账号。

- **管理员**：第一个账号 `admin` 在用户表为空时创建，密码取 `.env` 里的 `ADMIN_PASSWORD`（建议部署前就填好，省得去日志里找）；
  没有设置时，后端启动日志里打印一次随机密码。源码构建：`docker compose -f docker/docker-compose.yml logs backend | grep -i admin`；
  预构建镜像（在安装目录里）：`docker compose -f docker-compose.pull.yml --env-file .env logs backend | grep -i admin`
- **课堂账号**：模板 `docker/.env.example` 里写的是 `SEED_STUDENT_ACCOUNTS=false`，所以按上面任一方式部署都**不会**创建 `student01`–`student10`。
  需要时在 `.env` 里改成 `true`，再让后端按新配置重建：源码构建执行 `docker compose -f docker/docker-compose.yml up -d`，
  预构建镜像在安装目录里执行 `docker compose -f docker-compose.pull.yml --env-file .env up -d`；
  密码是 `STUDENT_ACCOUNT_PASSWORD`，不填则为内置默认值 `Meta2b-2026`——课堂共用部署请务必改掉
- **给全班建账号**：除逐个创建外，可用 CSV 批量导入（每行 `username,password[,role][,quota_mb]`，密码至少 6 位）：
  `docker cp students.csv meta2banalyst-backend-1:/tmp/students.csv && docker exec meta2banalyst-backend-1 python /app/scripts/create_users.py /tmp/students.csv`
- **局域网访问**：端口默认只绑定 `127.0.0.1`（仅本机可访问）；要让局域网访问，在 `.env` 里设 `M2B_BIND_ADDR=0.0.0.0`
  （预构建镜像也可以在安装时加 `--lan`），并考虑再加一层 `M2B_ACCESS_PASSWORD`
- 登录后可在 My Data 页修改密码

### 配置

全部配置在 `.env` 里：源码构建是仓库的 `docker/.env`（模板：[docker/.env.example](docker/.env.example)；根目录的 `.env.example` 只是指向它的说明），
预构建镜像是安装目录下的 `.env`（安装脚本从同一个模板生成）。**密钥只写在这个文件里；仓库里的 `docker/.env` 已被 git 忽略。**

| 变量 | 作用 | 默认 |
|---|---|---|
| `AUTH_SECRET` | 登录令牌的签名密钥；不设则每次启动随机生成，重启后所有人需重新登录 | — |
| `ADMIN_PASSWORD` | 第一个管理员账号的密码（只在用户表为空时使用） | 随机，打印在日志 |
| `SEED_STUDENT_ACCOUNTS` / `STUDENT_ACCOUNT_PASSWORD` | 课堂账号 `student01`–`student10` | 模板里是 `false`（Compose 文件本身的缺省值是 `true`）/ 内置默认值 `Meta2b-2026` |
| `M2B_BIND_ADDR` | 绑定地址：`127.0.0.1` 仅本机，`0.0.0.0` 整个局域网 | `127.0.0.1` |
| `M2B_ACCESS_PASSWORD` / `M2B_ACCESS_USER` | 在逐用户登录之外再加一层站点口令（Nginx basic auth） | 空（关闭）/ `student` |
| `MCP_ACCESS_TOKEN` | MCP 接口的共享令牌（可选）。设了之后，除各用户自己的登录令牌外也接受它——它是**管理员**身份，只适合教师自己的客户端 | 空 |
| `KIMI_API_KEY` / `KIMI_BASE_URL` / `KIMI_MODEL` | 大语言模型（任意 OpenAI 兼容接口）；留空则不启用 | 空 |
| `LLM_PROVIDER` | 接口预设：`kimi`、`bigmodel`、`deepseek`、`openai`；`LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` 可覆盖 | `kimi` |
| `M2B_LLM_DAILY_QUOTA` | 每个用户每天的大语言模型调用次数；`0` 为不限 | 20 |
| `M2B_BLAS_THREADS` | 后端与 worker 各自的线性代数（BLAS）线程数。多个会话同时运行时若每个进程都按核数开线程会相互拖慢；单用户多核机器可调高 | 4 |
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

下面这条路线在部署好的栈上逐步验证过（示例数据是 Huang et al., mBio 2021 的牙龈纵向队列）。

**第 1 步：登录。** 打开 <http://localhost:8080>，用 `admin` 或课堂账号登录。首页是四个分析方向的入口卡片。

**第 2 步：载入数据。** 侧边栏进 **Upload**，在 *Data Source* 面板选一种来源：

- *Example Data*：四张卡片，点一下即载入——**Microbiome**（2 个文件）、**Metabolome**（2 个文件）、**Multi-omics**（4 个文件）、
  **Multi-site Multi-omics**（8 个文件）。平台会新建会话并上传全部文件；完成后出现绿色的 **Data Ready** 卡片，列出每个文件与类型
- *Upload Now*：① *What kind of data is this?* 勾选数据类型 → ② 选菌群表来自的管线（或 Generic）→ 可点 *Load example files for this pipeline*
  载入该管线的示例 → 选好自己的文件后点 **Upload & Use**
- *My Data*：以前传过的数据集，点名字即可复用，不重新上传

**第 3 步（可选）：检查、过滤、标准化。** Data Ready 卡片里点 *Data Inspection*：
页面标题 *Data Integrity Check*，显示样本数、特征数、测序量、稀疏度与 *Sample Name Matching*（例如 `261/261 matched`）；
底部 *Proceed to Filter* 进入过滤页，设好参数点 *Apply Filter*（应用之后 *Proceed to Normalize* 才可用）→ 标准化页 *Apply Normalization* → *Proceed to Analysis*（回到 Microbiome 页）。
这几步只针对菌群特征表，跳过也可以直接分析。

**第 4 步：分析。** Data Ready 卡片点 *Microbiome Analysis*（或侧边栏 Microbiome）。页面左侧 *Data Source* 的 *Current Session* 标签
列出当前会话的文件；在 *Analysis Parameters* 里选 **Analysis Sub-type** = Alpha Diversity、**Group Column** = `Group`，点 **Run Analysis**
（页面默认选中的检验是 Kruskal-Wallis；分组只有两组时，把 *Statistical Test* 改成 Wilcoxon rank-sum 更合适）。
按钮短暂变成 *Running...*，随后右侧出现结果卡片：*Alpha Diversity Boxplot*、**Statistics**（每个指数的检验方法与 p 值）、*Data Table*
（每个样本一行），右上角有 PNG / SVG / CSV / PDF。其他标签（Differential Analysis、Network & Function、Advanced Methods）同理；
Multi-omics、Multi-site、Strain 三个页面也是“选参数 → 点对应的 Run 按钮”。

想在同一个页面换一份数据：*Data Source* → *My Data* → 点另一个数据集的名字，再重新运行即可（重新确认数据后不会沿用上一份数据的结果）。

**第 5 步：自然语言（Agent 页）。** 右上角 *Load demo dataset (7 datasets)…* 载入 demo，或使用已上传的会话；
在输入框写一句话 → **Send** → 核对生成的计划 → **Execute** → **Interpret**。

**第 6 步：查看与导出。** 侧边栏 **Results** 列出本会话跑过的每个分析，每个结果可单独下载图表与表格，或点 *Download Report* /
*Download Comprehensive Report (PDF)*。

数据检查、过滤、标准化的细节见 [用户手册](docs/user_manual.md)；课堂上手把手的流程见 [学生指南](docs/student-guide.md)。

**样本名必须与元数据完全一致**（区分大小写）。全部对上时分析使用全部样本；只有一部分对上时会给出警告并用对上的样本；
一个都对不上时拒绝继续。统计检验需要每组有多个样本；株水平等分析对样本量的具体建议见[统计方法说明](#统计方法说明)。

---

## 支持的输入格式详解

### 上传页的数据类型

| 数据类型（页面上的名称） | API `file_type` | 内容 | 备注 |
|---|---|---|---|
| Microbiome abundance table | `microbiome`（通用写法 `feature_table`，以及 `biom` / `shared` / `metaphlan` / `humann3` 也按特征表读入） | 物种 / 属 / ASV / OTU 丰度表，行是特征、列是样本（或相反） | 计数或相对丰度 |
| Metabolome abundance table | `metabolome` | 代谢物丰度表 | |
| Functional gene table | `function` | KO 基因家族或通路丰度表（HUMAnN3 输出） | KEGG 富集需要 KO 表 |
| Strain abundance table | `strain` | Strain2bScan 输出的长表 | 列：`sample_id`、`species`、`strain`、`abundance` |
| Grouping metadata | `metadata` | 行是样本，列是变量；第一列是样本 ID | `#SampleID` / `sample_id` / `#NAME` 开头均可 |
| Taxonomy table | `taxonomy` | 特征 → 分类注释 | 随会话保存；当前分析结果里的特征名仍沿用特征表中的 ID |

多个部位各有一张表时（Multi-site 分析），每个部位的表和元数据各上传一次；列名像部位的元数据列（`site`、`Plaque` 等）会被自动认出。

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
| **Inverse Simpson** | Simpson 指数的倒数，直观易解释 | 与 Simpson 二选一 |
| **Chao1** | 基于稀有物种的丰富度估计 | 样本量较小时估计真实丰富度 |
| **Observed** | 实际观测到的特征（OTU / ASV / 物种）数量 | 直观丰富度 |
| **Pielou** | 均匀度指数（Shannon / ln(Richness)），范围 0–1 | 评估群落均匀程度 |
| **ACE** | 基于覆盖度的丰富度估计（简化实现），类似 Chao1 | 只能经 API 指定（`parameters.indices` 加 `"ace"`），页面的 Diversity Indices 没有列出 |

Microbiome 页的 Alpha Diversity 默认计算 Shannon、Simpson、Pielou（可再勾选 Inverse Simpson、Observed、Chao1）并按分组画箱线图；
分组间的检验在 *Statistical Test* 里选（t-test / Wilcoxon rank-sum / Kruskal-Wallis / ANOVA），页面默认选中的是 Kruskal-Wallis，两组数据请改选
Wilcoxon 或 t-test。接口不传 `indices` 时计算 Shannon、Simpson、Chao1、Observed、Pielou；不传 `test_method` 时后端按数据结构
（组数、正态性、方差齐性、有无个体列）自动选用合适的检验，并把推荐理由写在 `method_recommendation` 里。

### Beta 多样性

| 距离 | 说明 | 适用场景 |
|------|------|---------|
| **Bray-Curtis** | 最常用的生态学距离，考虑丰度差异，范围 0–1 | 默认推荐 |
| **Jaccard** | 只考虑特征存在 / 缺失，不考虑丰度 | 关注群落成员组成 |
| **Euclidean** | 欧氏距离，对异常值敏感 | 标准化后使用 |
| **Manhattan** | 曼哈顿距离，绝对差之和 | 对异常值较稳健（层次聚类） |
| **Aitchison** | 相对丰度 → 零值乘性替换 → CLR 后的欧氏距离 | 成分数据的 Ordination |

Microbiome 页的 Beta Diversity 提供 Bray-Curtis / Jaccard / Euclidean，PERMANOVA 与 ANOSIM 提供 Bray-Curtis / Jaccard，
层次聚类另有 Manhattan 与 Correlation；Multi-site 页的下拉框提供 Aitchison，Microbiome 页没有列出（可用 API 的 `metric: "aitchison"`）。
排布用 PCoA 或 NMDS；分组差异用 PERMANOVA 或 ANOSIM。同一受试者多次取样的数据，Agent 的 `permanova_strata` 模块按个体限制置换
（R `vegan::adonis2`）。UniFrac 没有提供：它需要系统发育树，而上传的数据里没有；请求它会得到说明，而不是别的距离冒充的结果。

### 差异分析

| 方法 | 类型 | 说明 | 适用场景 |
|------|------|------|---------|
| **Wilcoxon** | 非参数检验（Mann-Whitney U） | 两组比较，不假设分布 | 小样本、非正态分布，推荐默认 |
| **t-test** | 参数检验 | 两组比较，假设正态分布和方差齐性 | 大样本、近似正态分布 |
| **DESeq2** | 负二项广义线性模型（R） | 保守，控制 FDR；**只能经 API 调用**（`test_method: "deseq2"`） | 原始计数，严格控制假阳性 |
| **edgeR** | 负二项广义线性模型（R） | 较敏感，检验效能高；**只能经 API 调用**（`test_method: "edger"`） | 原始计数，探索性分析 |
| **ANCOM-BC** | 组成感知的差异检验（R） | 处理测序深度与组成偏差 | 属 / 种水平表 |
| **ALDEx2-style** | 单次 CLR + Welch t / Mann-Whitney（Python；没有 ALDEx2 的 Dirichlet 抽样，结果标注为近似，不可按 ALDEx2 报告） | 页面上，分组列有三个及以上水平时 Run 按钮保持禁用，直到选好参照组与比较组，或在 Test Method 里显式选 Kruskal-Wallis；接口参数 `comparisons: [参照, 比较]`（效应 = 比较组 − 参照组），不传时跑跨全部组的 Kruskal-Wallis 并在 `statistics.test_note` 里写明 | 小样本稳健；属 / 种水平表 |
| **MaAsLin3** | 多变量线性模型 | 镜像里没有 R 包 `maaslin3`：平台提供的是 Python 近似，需勾选允许，结果标注为近似 | 需要协变量校正 |
| **LEfSe** | — | 镜像里没有 R 包 `lefser`：平台的 Python 近似用 Kruskal-Wallis 筛选 + 标准化均差代替 LDA 效应量；需勾选允许，**不可按 LEfSe 报告** | 生物标志物发现，多组比较 |

真正的 ALDEx2（R）只在 Agent 的配对差异检验 `paired_aldex2` 里运行，需要原始计数。
**多组数据**：表中的差异丰度检验都是两组比较——分组列超过两个水平时，必须用 `comparisons` 指定要比较的两组（不指定会返回 400 并列出各组的名字），
逐对比较即可。跨全部组的 Kruskal-Wallis / ANOVA 没有作为差异丰度检验提供，只用于多样性指数（Alpha Diversity 的 *Statistical Test*）和 ALDEx2-style 的显式选项。

> **方法选择建议**
> - 两组比较，样本量 < 30：优先 Wilcoxon
> - 两组比较，样本量 ≥ 30：t-test 或 Wilcoxon 均可
> - 多组比较：差异丰度逐对比较（`comparisons`）；多样性指数上的多组比较用 Kruskal-Wallis 或 ANOVA
> - 属 / 种水平表、想控制组成偏差：ANCOM-BC
> - 原始计数，严格控制假阳性：DESeq2；高检验效能：edgeR（均经 API）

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
│   ├── scripts/              # 冒烟测试、示例数据生成、批量建账号等工具脚本
│   ├── tests/                # pytest 测试
│   └── requirements.txt
├── frontend/                 # React 19 + TypeScript + Vite 前端
│   ├── src/
│   │   ├── pages/            # 页面（上传、各分析页、Agent、结果……）
│   │   ├── components/       # UI 组件（shadcn/ui）与数据源选择器
│   │   ├── hooks/ stores/ services/ utils/
│   │   └── lib/demoDatasets.ts   # 7 个 demo 数据集的定义（文件在 public/examples/demo/）
│   ├── public/examples/      # 页面上一键载入的 demo 与各管线示例文件
│   └── e2e/                  # Playwright 端到端测试
├── docker/                   # Dockerfile、docker-compose.yml、.env.example、build.sh、Nginx 配置
├── sample_data/              # demo 数据集（7 个）与标志性研究样例库
│   ├── microbiome/ metabolome/ multi-omics/ multi-site-multi-omics/   # Huang mBio 2021
│   ├── hmp2-ibd-multi-omics/ crc-shotgun/ metacardis-cardiometabolic/   # 公开标志性研究的切片
│   └── collections/          # HMP2、MetaCardis、Thomas 2019、American Gut、EMP 等完整集合与获取说明
├── scripts/                  # 模块执行矩阵、接口检查、知识库挖掘等脚本
├── docs/                     # 用户手册、学生指南、API 指南、协议、方法综述、部署与交付设计、验证记录
│   └── validation/           # 样例数据上的模块矩阵与接口检查、多组学协议证据运行
├── .github/workflows/        # CI（后端测试、端到端）与 Release（构建并推送镜像）
├── install.sh                # 预构建镜像的一键安装
├── Makefile                  # make build / up / down / test / clean：上述命令的简写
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
| 可视化 | Plotly.js 3（react-plotly.js 4） | 交互式图表，可导出 PNG / SVG |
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

后端基于 FastAPI，OpenAPI 规范共 107 个操作：

- **Swagger UI**：<http://localhost:8000/docs>，ReDoc：<http://localhost:8000/redoc>（只有源码构建的部署公布 8000 端口）
- **接口地址**：源码构建的部署可用 `http://localhost:8000/api/v1/…` 或 `http://localhost:8080/api/v1/…`（经前端 Nginx 代理）；预构建镜像的部署只有后者
- 除登录、健康检查与文档外，所有接口都要带 `Authorization: Bearer <token>`

| 路由组 | 数量 | 内容 |
|---|---|---|
| `GET /`、`GET /health` | 2 | 服务信息与健康检查 |
| `/api/v1/auth` | 7 | 登录、当前用户与用量、修改密码、用户管理（管理员） |
| `/api/v1/sessions` | 5 | 会话的增删改查 |
| `/api/v1/sessions/{id}/upload*`、`/files`、`/api/v1/uploads/{id}/progress` | 5 | 上传（含分片）、进度、文件列表 |
| `/api/v1/sessions/{id}/inspect`、`/filter`、`/normalize`、`/metadata/columns` | 4 | 数据检查、过滤、标准化、元数据列 |
| `/api/v1/sessions/{id}/analyze/*` | 45 | 34 个通用分析 + 5 个多部位（`multisite-*`）+ 6 个株水平（`strain/*`） |
| `/api/v1/sessions/{id}/analysis*`、`/jobs/*` | 5 | 异步任务：创建、运行、查询；任务状态与结果 |
| `/api/v1/sessions/{id}/strain-analysis*`、`/strain-jobs/*` | 4 | 株水平的异步提交、运行、状态、结果 |
| `/api/v1/sessions/{id}/export*` | 3 | 导出数据 / 结果 / 报告与下载 |
| `/api/v1/agent/*` | 23 | 模块、计划、执行、剧本、协议、方法速查表、知识库、论文到计划、写作 |
| `/api/v1/workflows` | 4 | 工作流模板的保存、列表、读取与删除（每个模板属于保存它的账户） |

分析接口都是同一个模式——提交、轮询、取结果。下面的片段在部署好的栈上运行通过（在仓库根目录执行，用示例数据）：

```bash
TOKEN=$(curl -s -X POST http://localhost:8080/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"student01","password":"…"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
AUTH="Authorization: Bearer $TOKEN"
SID=$(curl -s -X POST http://localhost:8080/api/v1/sessions -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"name":"api example"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
curl -s -X POST http://localhost:8080/api/v1/sessions/$SID/upload -H "$AUTH" \
  -F "file=@sample_data/microbiome/Matched_microbes_abd_261.tsv" -F "file_type=microbiome" > /dev/null
curl -s -X POST http://localhost:8080/api/v1/sessions/$SID/upload -H "$AUTH" \
  -F "file=@sample_data/microbiome/Matched_metadata_261.tsv" -F "file_type=metadata" > /dev/null

JOB=$(curl -s -X POST http://localhost:8080/api/v1/sessions/$SID/analyze/alpha-diversity -H "$AUTH" \
  -H 'Content-Type: application/json' \
  -d '{"group_column":"Group","parameters":{"indices":["shannon"]}}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["job_id"])')
# 轮询到终态：success 或 completed 表示完成，failed 表示失败（原因在 message 里）
until curl -s http://localhost:8080/api/v1/sessions/$SID/jobs/$JOB/status -H "$AUTH" | grep -qE '"status": *"(success|completed|failed)"'; do
  sleep 2
done
curl -s http://localhost:8080/api/v1/sessions/$SID/jobs/$JOB/result -H "$AUTH" \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["result_data"]["statistics"])'

curl -s -X POST http://localhost:8080/api/v1/sessions/$SID/export/report -H "$AUTH" -o report.pdf   # PDF 报告，直接返回文件
curl -s -X DELETE http://localhost:8080/api/v1/sessions/$SID -H "$AUTH"                             # 204
```

数据不支持的分析返回 400 与一句可以据以行动的说明。例如分组列有三个以上水平、做两组检验却没指定比较对象时：
`Column 'Visit' has 7 groups (T1, T4, …); pairwise testing needs exactly 2. Set "comparisons" to the two groups you want to compare, e.g. "comparisons": ["T1", "T4"].`

逐个接口的参数、Python / cURL 示例与错误处理见 [docs/api_guide.md](docs/api_guide.md)。

### MCP 接口（给 AI 客户端）

平台的全部功能也以 MCP（Model Context Protocol）工具的形式提供给 AI 客户端（Claude Code、Kimi、Codex 等），端点在 `/mcp/`。它和网页一样需要身份：请求头带 `Authorization: Bearer <token>`，令牌是用户自己的登录令牌（My Data 页的 **Access token** 一栏可以复制；`POST /api/v1/auth/login` 的返回里也有），客户端因此只能看到该用户自己的会话；没有令牌的请求返回 401。配置方法见 [docs/mcp-student-guide.md](docs/mcp-student-guide.md)。

---

## 示例数据

### demo 数据集（Upload 页一键载入，文件在 `sample_data/`）

**来自 Huang et al., *mBio* 2021;12(2):e03281-20**（[doi:10.1128/mbio.03281-20](https://doi.org/10.1128/mbio.03281-20)，CC BY 4.0）的纵向牙龈多组学研究：

| 数据集 | 内容 | 形状 |
|---|---|---|
| Microbiome | 属水平丰度表 + 元数据（19 个临床 / 随访变量） | 45 × 261 |
| Metabolome | 代谢物丰度表 + 元数据（15 个变量） | 1125 × 261 |
| Multi-omics | 以上两张表 + 合并的元数据 | |
| Multi-site Multi-omics | 唾液 + 尿液：GTDB 物种表各一张、唾液正 / 负离子代谢组表各一张、各部位元数据（本仓库没有尿液代谢组，见该目录 README） | 101 名受试者 |

样本 ID 形如 `H3003_0`（受试者 + 就诊次）；可用的分组变量有 `Group`、`Visit`、`Plaque`、`Host_ID` 等。
多部位数据集的说明见 [sample_data/multi-site-multi-omics/README.md](sample_data/multi-site-multi-omics/README.md)。

**三个公开标志性研究的切片**（每套都由可复现的脚本从完整集合切出，README 写明切法、字段与已知限制）：

| 数据集 | 来源 | 内容 | 形状 |
|---|---|---|---|
| IBD Multi-omics (HMP2) | HMP2 / IBDMDB，Lloyd-Price et al. *Nature* 2019（CC BY 4.0） | 每名受试者首个两层都有的访视：MetaPhlAn 物种表 + 代谢组特征表 + 元数据（`diagnosis` CD / UC / nonIBD、`site`、`age`、`sex`） | 578 物种、2000 代谢特征 × 106 人 |
| Cardiometabolic Multi-omics (MetaCardis) | MetaCardis，Fromentin et al. *Nat Med* 2022（CC BY 4.0） | 物种表 + **有化合物名的**血清代谢物（1,212 个）+ 元数据（`status` HC / MMC / UMCC / IHD、`country`、`bmi`、`diabetes`、`crp` 等） | 729 物种、1212 代谢物 × 843 人 |
| CRC Shotgun (Thomas 2019) | Thomas et al. *Nat Med* 2019；表取自 Zenodo 11397775（CC-zero） | 物种相对丰度表 + 分组元数据（`Group` CRC / control） | 241 物种 × 193 样本 |

菌群里还有哪些公开多组学数据可用、各自的获取方式与限制，见综述 [docs/public_multiomics_datasets.md](docs/public_multiomics_datasets.md)
（82 个 DOI 逐条核实；含常见误引更正）。

### 各管线的示例文件

在 `backend/examples/`（见[上表](#各管线的示例文件backendexamples)），Upload 页每种管线都能一键载入对应的示例。

### 标志性研究样例库

`sample_data/collections/` 汇总了 HMP2（iHMP / IBDMDB）、American Gut、Earth Microbiome Project、Moving Pictures 等
公开研究的表格与获取说明，用于 Agent 的真实世界测试；说明见 [sample_data/collections/README.md](sample_data/collections/README.md)。

---

## 验证

- **后端测试**：`backend/tests/`（pytest），1,885 例——解析器、每个分析模块、接口契约与回归（2026-12-29，在后端镜像里挂入提交 `77251b4` 的代码按下面的命令运行：1,878 通过、7 跳过、0 失败——跳过的 7 例覆盖的是“没有 R / mixOmics / PMA 时的路径”：本机镜像有 R 与 mixOmics 而没有 PMA，这些路径不执行；GitHub Actions 的 runner 没有 R，R 相关测试在那里按跳过报告：1,841 通过、37 跳过，run 52469657985。其中 MCP 鉴权 11 例、会话访问守卫 5 例、SSE 帧 5 例、工作流归属 7 例、引擎可复现性 14 例、公开示范数据复检 13 例、SPIEC-EASI 的 StARS 规则 11 例、零假设校准说明 4 例、论文计划的 `built_with` 4 例、执行前修正预览 5 例、重试只改参考水平或协变量列表 2 例、单次分析接口把会话的元数据交给规划器 1 例、执行器为需要分组的模块补默认分组并拒绝无从补起的步骤 9 例、肠型模块的解释方差按全部正特征值之和计算 1 例、直连的通路分析接口在取不到 KEGG 映射表时以 400 说明而不是 500 1 例）
- **端到端测试**：`frontend/e2e/`（Playwright），在部署好的栈上逐页上传、运行、核对结果（含图片导出 PNG / SVG / PDF）。提交 `77251b4` 上：无密钥的一次性栈 73 例全部通过
  （上传页 9、分析页 56、剧本 2、论文计划 3、Workflow Builder 归属 1、MCP 访问 1、“我的数据”分页 1）；同一栈上 Paper2Agent 链与画布往返 8 例（7 通过，1 因无语言模型密钥跳过）；
  GitHub Actions 的 E2E（live stack）工作流 60 例——59 通过、1 跳过（同一例；run 52469657956，该工作流自此也运行“我的数据”分页一例）。同一工作流的 `round-trip-x86` 作业在 x86 runner 上重建两个镜像、启动栈并跑 `scripts/workflow_builder_equivalence.py`：9 个剧本保存再加载后计划与布局一致、三次运行统计量一致（93 步，最大相对差 0.0）；与 arm64 主机的记录逐主机比较，两台主机上都完成的 92 步里 73 步的统计量到最后一位相同，其余 19 步最大相对差 2.5 × 10⁻³（逐主机不保证相同，见论文）
- **样例数据全量复检**：80 个 Agent 模块 × 9 个示范数据集共 720 格——459 格完整产出，261 格如实拒绝（每格附可据以行动的说明），0 格崩溃或超时
  （2026-12-29，提交 `af2b053`，其中 `enterotype` 的 9 格在 `d275bdf` 上重跑后并入；与 `1bb3a27` 的记录相比 705 格逐位相同，15 格各有来源——`metabolome` 的 `omics_qc` 由完成变为拒绝，`enterotype` 与 `sparse_cca` 的结果按模块修正改变，见 CHANGELOG；
  2026-12-28 逐条读拒绝说明与完成结果时发现并修复了六处“看似完成”的缺陷）；分析页 74 个接口——58 个产出内容，16 个带说明拒绝（提交 `5932738`；其中 2bRAD-M 的通路富集一例是无网络容器里取不到 KEGG 映射表，接口以 400 说明原因与补救办法——此前这里是一个 500，检查脚本还把它记成“正常”，见 CHANGELOG），0 个错误；整表复跑对照（提交 `d275bdf`，映射不动）：720 格的状态、参数、说明原文与统计量逐位相同，只有运行秒数不同。记录见 [docs/validation/sample_data_modules/](docs/validation/sample_data_modules/)
- **多组学协议证据运行**：见 [docs/validation/multiomics_protocol/](docs/validation/multiomics_protocol/)
- **依赖版本**：镜像装的是构建当天的最新版（`requirements.txt` 不设上界）。2026-12-26 的全新构建：Python 3.12.3、R 4.4.2、scikit-learn 1.10.0、
  pandas 3.1.2、NumPy 2.5.5、SciPy 1.18.1、statsmodels 0.15.0、mofapy2 0.7.5；vegan 2.7-8、DESeq2 1.46.0、edgeR 4.4.2、ALDEx2 1.38.0、
  ANCOMBC 2.8.1、mixOmics 6.30.0、WGCNA 1.74、sva 3.54.0。写论文方法部分时以自己镜像里的版本为准：

  ```bash
  docker compose -f docker/docker-compose.yml exec backend pip list
  docker compose -f docker/docker-compose.yml exec backend Rscript -e 'print(installed.packages()[, "Version"])'
  ```

```bash
# 后端测试：在本机构建的镜像里跑（本机不用装 R，R 相关路径只能在容器内验证；约 8 分钟，等同 make test）
docker build -f docker/backend.Dockerfile -t meta2banalyst-backend:local .
docker run --rm -v "$PWD/backend/app:/app/app:ro" -v "$PWD/backend/tests:/app/tests:ro" -w /app \
  -e REDIS_URL=redis://127.0.0.1:1/0 -e CELERY_BROKER_URL=memory:// -e CELERY_RESULT_BACKEND=cache+memory:// \
  meta2banalyst-backend:local python -m pytest tests -q -p no:cacheprovider

# 端到端测试（需要开发栈在运行）
cd frontend && npm ci && E2E_BASE_URL=http://localhost:8080 npx playwright test \
  e2e/upload.spec.ts e2e/modules.spec.ts e2e/playbooks.spec.ts e2e/paper_saved_plan.spec.ts \
  e2e/paper2agent.spec.ts e2e/workflow_builder.spec.ts e2e/mcp_access.spec.ts --workers=1
```

---

## 常见问题（FAQ）

### Q: `install.sh` 拉取镜像失败或很慢？
A: 两个镜像共约 2.7 GB（后端镜像含 R 与 Bioconductor），从 `ghcr.io` 拉取，不需要登录。脚本在 *Pull failed* 处停下时，先确认这台机器能访问
`ghcr.io`（`curl -s -o /dev/null -w '%{http_code}\n' https://ghcr.io/v2/`：能连上时返回 `401`）；访问不了时改用[快速开始](#快速开始)的方式二从源码构建，
或者用离线包（仅 linux/amd64）：在能上网的机器上从 [Releases](https://github.com/HuangShiLab/Meta2bAnalyst/releases) 下载
`meta2banalyst-offline-vX.Y.Z.tar.gz.part*` 的**全部分卷**，拷到目标机器后合并、导入、安装：

```bash
cat meta2banalyst-offline-vX.Y.Z.tar.gz.part* > meta2banalyst-offline-vX.Y.Z.tar.gz
tar xzf meta2banalyst-offline-vX.Y.Z.tar.gz
docker load -i meta2banalyst-offline-vX.Y.Z/images.tar.gz
cd meta2banalyst-offline-vX.Y.Z && ./install.sh --offline
```

安装脚本按目录名确定版本，启动前确认三个镜像都已导入，全程不联网；之后的管理命令与[快速开始](#快速开始)的方式一相同，只是要在包目录里执行。
需要局域网访问时同样设置 `.env` 里的 `M2B_BIND_ADDR=0.0.0.0`，再 `docker compose -f docker-compose.pull.yml --env-file .env up -d`。

### Q: 首次构建中途失败（`no space left on device`，或拉取基础镜像超时）？
A: 首次构建需要约 20 GB 可用磁盘，空间不够会在编译 R 包时失败：清出空间（`docker system df` 查看占用）后重新运行同一条命令，
已完成的步骤会从缓存续上。基础镜像 `bioconductor/bioconductor_docker:RELEASE_3_20`（6.4 GB）从 Docker Hub 拉取，拉不动时给 Docker
配置镜像加速地址（Docker Desktop：*Settings → Docker Engine* 里的 `registry-mirrors`；Linux：`/etc/docker/daemon.json`），或按
[内网部署说明](docs/intranet-deployment.md)从镜像站拉取后重打标签，再重试。
构建成功后，构建缓存（约 8 GB）可用 `docker builder prune` 回收，代价是下次重建要重新编译 R 包。

### Q: 部署完没有 `student01` 这类课堂账号？
A: 模板 `docker/.env.example` 里写的是 `SEED_STUDENT_ACCOUNTS=false`，照模板部署不会创建课堂账号，这是有意的——公网机器上不应带着众人皆知的默认密码。
需要时把它改成 `true`，并设置自己的 `STUDENT_ACCOUNT_PASSWORD`，再让后端重建：源码构建执行 `docker compose -f docker/docker-compose.yml up -d`，
预构建镜像在安装目录里执行 `docker compose -f docker-compose.pull.yml --env-file .env up -d`。
密码留空时后端不会创建账号，并会在日志里说明原因（`docker compose … logs backend | grep STUDENT_ACCOUNT_PASSWORD`）。

### Q: 点了 “Continue as guest”，载入 demo 数据却失败？
A: 访客只能浏览页面。demo 数据集要装进一个属于你的会话里，所以需要一个账号——登录后再点 *Example Data*。

### Q: 打不开 <http://localhost:8000/docs>？
A: 只有用 `docker/docker-compose.yml` 从源码构建的部署会公布后端的 8000 端口。预构建镜像的部署里后端不对外，请直接访问
<http://localhost:8080>，接口本身照常经 `http://localhost:8080/api/v1/…` 调用。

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

会话、保存的工作流以及 Agent 与 MCP 接口都按用户隔离：一个登录用户看不到、也改不了别人的私有会话和工作流；访客只能使用共享的示例会话。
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
- 差异分析（DESeq2 / edgeR 经 API，ANCOM-BC）：使用原始计数或 TMM / RLE，**不要**预先做 CLR 转换；ALDEx2-style 页签自己加伪计数再做 CLR，同样不要预先转换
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
