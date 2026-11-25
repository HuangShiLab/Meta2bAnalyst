# Moving Pictures — Caporaso et al. 2011, Genome Biology

**Moving pictures of the human microbiome.**
Genome Biology 12:R50（即 QIIME 2 官方教程 "Moving Pictures" 数据集对应的研究）.
DOI: 10.1186/gb-2011-12-5-r50. PMCID: PMC3271711.

## 研究设计

两名受试者、四个部位（gut、tongue、左右手掌）、约 6 个月高频纵向采样，
其中一次采样紧邻抗生素使用。纵向/扰动响应 16S 研究的经典教学数据集
（QIIME 2 官方教程数据）。

## data/ 内容

| 文件 | 内容 |
|---|---|
| `sample_metadata.tsv` | 34 样本元数据（body-site、subject、days-since-experiment-start、reported-antibiotic-usage） |

**特征表不在本目录**：QIIME 2 教程的 `table.qza` 需从教程页动态生成链接获取，
或由教程原始 fastq 跑 dada2 重现（约 10 分钟）。推荐获取方式：

```
# QIIME 2 2024.10 教程（https://docs.qiime2.org/2024.10/tutorials/moving-pictures/）
# 页面中 table-dada2.qza / taxonomy.qza 的 download 链接由 JS 生成；
# 或用 qiime2 重跑：demux emp-single -> dada2 denoise-single（trim 120）。
```

若有 qza：`unzip table.qza` 取 `*/data/feature-table.biom`，再用
`biom convert --to-tsv` 导出 TSV 即可上传平台。

## 平台测试建议

- 分组列 `body-site`、个体列 `subject`、时间列 `days-since-experiment-start`。
- 适用剧本：`paired_intervention_16s`（抗生素扰动前后配对）或纵向分析。

## paper/

- `Caporaso_2011_GenomeBiol.fulltext.xml` / `.methods.txt`。

## 引用

Caporaso JG, Lauber CL, Costello EK, et al. Moving pictures of the human
microbiome. Genome Biol. 2011;12(5):R50.
