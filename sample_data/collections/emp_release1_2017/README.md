# Earth Microbiome Project release 1 — Thompson et al. 2017, Nature

**A communal catalogue reveals Earth's multiscale microbial diversity.**
Nature 551:457–463. DOI: 10.1038/nature24621. PMCID: PMC6192678.

## 研究设计

全球 27,000+ 环境样本的 16S V4 deblur 目录（EMP release 1），覆盖土壤、水体、
动植物宿主等全生境类型。环境微生物组与多样性研究的标杆。

## data/ 内容

| 文件 | 内容 |
|---|---|
| `emp_qiime_mapping_subset_2k.tsv` | 官方 2000 样本随机子集元数据（QIIME 格式，首列 `#SampleID`，含 `empo_1/2/3` 生境分类列） |
| `emp_deblur_150bp_subset_2k_rare5000.tsv.gz` | 对应 deblur 150bp 表（抽平至 5000 reads；976 样本达标 × 91364 OTU，含 Greengenes taxonomy 列） |

- 抽平后不足 5000 reads 的样本被官方剔除，故样本数 976 < 2000。
- 原始 biom 在 `../_raw/`（HDF5 biom，转换依赖 `biom-format`）。

## 平台测试建议

- 上传 TSV.gz（feature_table，注意最后一列是 taxonomy）+ 元数据（metadata）。
- 分组列示例：`empo_3`（生境类型）、`empo_1`（host-associated vs free-living）。
- 适用场景：环境多样性比较、核心微生物组、稀有类群。

## 获取命令（再生产）

```
curl -O http://ftp.microbio.me/emp/release1/mapping_files/emp_qiime_mapping_subset_2k.tsv
curl -O http://ftp.microbio.me/emp/release1/otu_tables/deblur/emp_deblur_150bp.subset_2k.rare_5000.biom
```

## paper/

- `Thompson_2017_Nature.fulltext.xml` / `.methods.txt`。

## 引用

Thompson LR, Sanders JG, McDonald D, et al. A communal catalogue reveals Earth's
multiscale microbial diversity. Nature. 2017;551(7680):457-463.
