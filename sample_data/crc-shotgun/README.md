# CRC 宏基因组示范数据（Thomas 2019）

来源：**Thomas AM, Manghi P, Asnicar F, et al.** *Metagenomic analysis of colorectal cancer datasets
identifies cross-cohort microbial diagnostic signatures and a link with choline degradation.*
Nature Medicine 2019;25(4):667–678. DOI: 10.1038/s41591-019-0405-7.

这两个文件是 `../collections/thomas2019_crc_shotgun/data/` 里两张表的原样拷贝：该表由 curatedMetagenomicData 的
ThomasAM_2018a / ThomasAM_2018b / ThomasAM_2019_a 三个 CRC 队列合并而成（101 CRC + 92 对照，MetaPhlAn3 物种级
相对丰度），取自 Zenodo 记录 11397775（Cumbo 等，chopin2 教程数据，CC-zero）。
论文的全文（作者稿）与 Methods 在集合目录的 `paper/` 下。

| 文件 | 内容 | 形状 |
|---|---|---|
| `thomas_species_abundance.tsv` | 物种相对丰度（features × samples；行名如 `s__Faecalibacterium_prausnitzii`） | 241 物种 × 193 样本 |
| `thomas_metadata.tsv` | `sample_id`、`Group`（CRC / control） | 193 行 × 2 列 |

## 在平台上使用

- 首页 → Data Source → Example data → **CRC Shotgun (Thomas 2019)**，一键建会话并上传两个文件。
- 分组列 `Group`（CRC vs control）。适用剧本：`case_control_shotgun`（差异丰度 + 标志物/分类器）。
- 元数据只有分组一列：需要协变量、批次、时间或数值结局的模块会如实说明缺什么。

## 已知限制

- 三个来源队列的标签没有保留在这张表里（只有合并后的 `Group`），无法在此数据上复现论文的“跨队列”验证。
- 这是单组学（宏基因组）数据，多组学整合模块不在其适用范围内。

## 引用

Thomas AM, Manghi P, Asnicar F, et al. Metagenomic analysis of colorectal cancer datasets identifies
cross-cohort microbial diagnostic signatures and a link with choline degradation. Nat Med. 2019;25(4):667–678.
