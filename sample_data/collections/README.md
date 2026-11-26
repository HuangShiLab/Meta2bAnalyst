# Meta2bAnalyst 标志性研究样例库（Landmark Study Collection）

为 AI-agent（paper2agent / playbook）真实世界测试整理的代表性微生物组研究集合。
每项研究一个目录：`data/` 存放可直接上传平台的表格 + 元数据，`paper/` 存放论文全文
（JATS XML）与已抽取的方法学纯文本（`*.methods.txt`，可直接粘贴到 Agent 页做
plan-from-paper 测试）。

## 覆盖的研究类型 → 平台分析场景

| 目录 | 研究 | 数据类型 | 研究设计 | 适用剧本/场景 |
|---|---|---|---|---|
| `hmp2_ibdmdb_2019/` | Lloyd-Price et al. 2019 Nature（iHMP/IBDMDB） | 宏基因组物种谱 + 代谢组 + 临床元数据 | IBD 纵向多组学队列 | `longitudinal_multiomics`、纵向/混合效应、多组学关联 |
| `agp_2018/` | McDonald et al. 2018 mSystems（American Gut） | 16S ASV 表 + 丰富问卷元数据 | 大规模人群横断面 | 人群分层、饮食/生活方式关联、多样性比较 |
| `emp_release1_2017/` | Thompson et al. 2017 Nature（Earth Microbiome） | 16S deblur 表（含 taxonomy）+ 元数据 | 环境微生物组 | 环境多样性、稀有生物圈、多生境比较 |
| `moving_pictures_2011/` | Caporaso et al. 2011 Genome Biol | 元数据（特征表获取见该目录 README） | 双人 4 部位纵向（抗生素扰动） | 配对/纵向 16S 教学样例 |
| `thomas2019_crc_shotgun/` | Thomas et al. 2019 Nat Med | 宏基因组物种丰度（CRC 病例-对照） | 跨队列病例-对照 meta 分析 | `case_control_shotgun`、生物标志物/ML |
| `hmp1_16s_2012/` | HMP Consortium 2012 Nature | 获取说明（见目录 README；DACC 老站已下线） | 健康人多部位 16S | 多部位/健康基线参考 |

## 剧本 × 数据集矩阵验证（2026-11-26 实测）

对样例库执行了一轮真实端到端验证（上传 → 实例化剧本 → SSE 执行 → 报告产物）：

| 数据集 | 剧本 | 列映射 | 结果 |
|---|---|---|---|
| HMP2 MGX（1638×932） | `case_control_shotgun` | `diagnosis`，参考 `nonIBD` | **13/13 完成**（含 R::ANCOMBC） |
| HMP2 MGX | `case_control_shotgun` | 无映射 | 自动捕捉 `diagnosis`（同义词正对照） |
| HMP2 MBX（546×2000） | `metabolome_case_control` | `diagnosis`，参考 `nonIBD` | **5/5 完成** |
| AGP 16S（2281×2000 ASV） | `case_control_16s` | `bmi_cat`，自动参考 Normal | **13/13 完成** |
| AGP 16S | `case_control_16s` | 无映射 | 422 诚实报错（列出可选列） |
| EMP 16S（976×5000 OTU） | `case_control_16s` | `empo_3`，参考 `Animal corpus` | **13/13 完成** |
| EMP 16S | `case_control_16s` | `empo_3`，默认参考 Aerosol | 11 完成 + marker 步骤诚实失败（参考水平在特征表无样本）+ 级联跳过 + 报告仍生成 |
| EMP 16S | `case_control_16s` | 无映射 | 422 诚实报错（75 列全列出） |
| EMP 16S | `longitudinal_multiomics` | — | 422 诚实报错（`collection_timestamp` 未被误捕捉为时间列） |
| AGP 16S | `paired_intervention_16s` | — | 422 诚实报错（无配对列） |

矩阵同时压出了并修复了一组真实缺陷：含逗号表头的 TSV 分隔符误判、元数据重复样本 ID
导致的下游谜之崩溃、跨组学零共享样本被误当错误、全失败时报告不产出、rpy2 线程池
ContextVar 导致 ANCOMBC 静默走 Python 兜底、ANCOMBC 2.8.1 API 漂移及其单列元数据 bug。

## 使用方式

1. 平台 Upload 页上传对应目录 `data/` 下的表格与元数据（列名已按平台习惯整理）。
2. Agent 页可直接粘贴 `paper/*.methods.txt` 全文，或用 playbook 卡片一键生成同类分析计划。
3. 大文件（原始 biom、全量元数据等）保存在 `_raw/`（已被 .gitignore 排除），
   用于再生产更细粒度的子集。

## 数据再生产

- 转换脚本与下载命令记录在各目录 README。
- EMP/AGP 原始 biom → TSV 依赖 `biom-format`（一次性 venv：`pip install biom-format`）。

## 许可与引用

所有数据均来自公开仓储（ibdmdb.org Globus、ftp.microbio.me、Zenodo、PMC）。
使用这些数据发表论文时请引用原始研究（见各目录 README 的引用信息）。
