# Thomas et al. 2019, Nature Medicine — CRC 跨队列宏基因组

**Metagenomic analysis of colorectal cancer datasets identifies cross-cohort
microbial diagnostic signatures and a link with choline degradation.**
Nat Med 25:667–678. DOI: 10.1038/s41591-019-0405-7. PMCID: PMC9533319（作者稿）。
（2026-12-28 更正：此前写的 10.1038/s41591-019-0406-6 是同期 Wirbel et al. 的论文，经 Crossref 核实。）

## 研究设计

跨 5 个公开队列的结直肠癌（CRC）宏基因组 meta 分析，MetaPhlAn3 物种谱，
病例-对照设计 + 跨队列机器学习。宏基因组病例-对照/生物标志物研究的标杆。

## data/ 内容

| 文件 | 内容 |
|---|---|
| `thomas_species_abundance.tsv` | 物种相对丰度表（241 物种 × 193 样本，features×samples，平台可直接上传） |
| `thomas_metadata.tsv` | 元数据（sample_id + Group: CRC/control） |
| `RA_ThomasAM_species.csv` | 原始转置格式（samples×species，来源存档） |

- 来源：Zenodo 11397775（chopin2 教程数据），该表由 curatedMetagenomicData
  的 ThomasAM_2018a / ThomasAM_2018b / ThomasAM_2019_a 三个 CRC 队列合并而成
  （101 CRC + 92 control，MetaPhlAn3 物种级相对丰度）。
- 说明：这是论文的**分析用表**（训练/验证用合并队列），适合复现
  "CRC vs control 的跨队列物种信号"。
- 这两个文件（原样拷贝）也是浏览器里的示范数据集 `crc-shotgun`（首页 → Data Source → Example data）。

## 平台测试建议

- 上传 `thomas_species_abundance.tsv`（feature_table）+ `thomas_metadata.tsv`（metadata）。
- 分组列 `Group`（CRC vs control）。
- 适用剧本：`case_control_shotgun`（差异丰度 + 生物标志物/分类器）。

## paper/

- `Thomas_2019_NatMed.fulltext.xml` / `.methods.txt`（作者稿全文）。

## 引用

Thomas AM, Manghi P, Asnicar F, et al. Metagenomic analysis of colorectal cancer
datasets identifies cross-cohort microbial diagnostic signatures and a link with
choline degradation. Nat Med. 2019;25(4):667-678.
