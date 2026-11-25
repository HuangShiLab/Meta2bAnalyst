# American Gut Project — McDonald et al. 2018, mSystems

**American Gut: an Open Platform for Citizen Science Microbiome Research.**
mSystems 3(3):e00031-18. DOI: 10.1128/mSystems.00031-18. PMCID: PMC5954204.

## 研究设计

万人级公民科学人群队列，16S V4 deblur 150nt ASV + 详尽问卷元数据
（饮食、生活方式、疾病史、BMI、年龄等）。人群横断面/分层研究的标杆。

## data/ 内容

| 文件 | 内容 |
|---|---|
| `agp_healthy_fecal_metadata.tsv` | 健康粪样子集元数据（2281 样本 × 18 列；按论文健康标准筛选：20–69 岁、BMI 18.5–30、无 IBD/糖尿病、近一年未用抗生素） |
| `agp_healthy_fecal_asv.tsv.gz` | 对应 ASV 表（按流行度前 2000 ASV × 2281 样本，抽平至 10000 reads 版本） |
| `data_dictionary.csv` | 元数据全列字典 |

- 注意：deblur ASV 表不含 taxonomy 注释（QIITA 处理特点），适合做多样性、
  分组比较、ML；分类组成图需要另配 taxonomy 映射。
- 全量 10k 子集（29069 ASV × 5095 样本）与全量元数据在 `../_raw/`。

## 平台测试建议

- 上传 `agp_healthy_fecal_asv.tsv.gz`（feature_table）+ `agp_healthy_fecal_metadata.tsv`（metadata）。
- 分组列示例：`diet_type`、`bmi_cat`、`age_cat`、`sex`、`alcohol_consumption`。
- 适用剧本：`case_control_16s`（任选二分类问卷列做组间比较）。

## 获取命令（再生产）

```
# 元数据与字典
curl -O http://ftp.microbio.me/AmericanGut/manuscript-package/10000/ag_map_with_alpha.txt
curl -O http://ftp.microbio.me/AmericanGut/manuscript-package/data_dictionary.csv
# ASV 表（biom）
curl -O http://ftp.microbio.me/AmericanGut/manuscript-package/10000/deblur_125nt_no_blooms_rare.biom
```

## paper/

- `McDonald_2018_mSystems.fulltext.xml` / `.methods.txt`。

## 引用

McDonald D, Hyde E, Debelius JW, et al. American Gut: an Open Platform for
Citizen Science Microbiome Research. mSystems. 2018;3(3):e00031-18.
