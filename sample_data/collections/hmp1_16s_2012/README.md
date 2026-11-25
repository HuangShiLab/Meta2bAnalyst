# HMP1 16S — Human Microbiome Project Consortium 2012, Nature

**Structure, function and diversity of the healthy human microbiome.**
Nature 486:207–214. DOI: 10.1038/nature11234. PMCID: PMC3564958.

## 研究设计

HMP 一期：242 名健康成人、15–18 个身体部位的 16S（V1–3/V3–5）与宏基因组，
建立健康人微生物组基线。多部位/健康基线研究的奠基之作。

## 数据获取（老 DACC 下载站已下线）

原 `downloads.hmpdacc.org` 域名已停止解析（NXDOMAIN）。当前可用途径：

1. **HMP 数据门户**：https://portal.hmpdacc.org/ —— 搜索 HMQCP（QIIME 处理的
   16S OTU 表），加入 data cart 后用 manifest + portal_client 下载
   （https://github.com/IGS/portal_client）。
2. **AWS S3**：`s3://hmpdcc/`（HMP 公共数据桶，需要 AWS CLI 访问）。
3. **Bioconductor**：`HMP16SData` 包（ExperimentHub），V13()/V35() 直接返回
   SummarizedExperiment。
4. 历史直链（已失效，仅存档）：`http://downloads.hmpdacc.org/data/HMQCP/otu_table_psn_v35.txt.gz`
   （V3–5 OTU 表）与 `v35_map_uniquebyPSN.txt.bz2`（元数据）。

> 本目录暂不含处理后的数据文件；待通过上述途径补齐 `otu_table_psn_v35.txt.gz`
> 与 `v35_map_uniquebyPSN.txt.bz2` 后即可上传平台（features×samples + metadata）。

## 平台测试建议（补齐数据后）

- 分组列 `HMPBODYSITE`（18 个部位）、个体列 `RSID`。
- 适用场景：多部位比较、核心微生物组、健康基线参考。

## paper/

- `HMP_Consortium_2012_Nature.fulltext.xml` / `.methods.txt`
  （注：Nature 2012 正文 Methods 很简略，完整方法在原文 Supplementary Information）。

## 引用

Human Microbiome Project Consortium. Structure, function and diversity of the
healthy human microbiome. Nature. 2012;486(7402):207-214.
