# HMP2 / IBDMDB — Lloyd-Price et al. 2019, Nature

**Multi-omics of the gut microbial ecosystem in inflammatory bowel diseases.**
Nature 569:655–662. DOI: 10.1038/s41586-019-1237-9. PMCID: PMC6650278.

## 研究设计

IBD（CD/UC）与非 IBD 对照约 132 名受试者，一年纵向随访，粪便宏基因组（MGX）、
代谢组（MBX）、转录组等多组学 + 临床元数据。是纵向多组学研究设计的标杆。

## data/ 内容

| 文件 | 内容 | 来源 |
|---|---|---|
| `taxonomic_profiles_3.tsv.gz` | MetaPhlAn3 物种谱（features×samples，1638 MGX 样本） | ibdmdb.org Globus `products/HMP2/MGX/2018-05-04/` |
| `HMP2_metabolomics_top2000.tsv.gz` | 代谢组丰度表（已鉴定代谢物按总丰度前 2000，546 MBX 样本） | 由 `HMP2_metabolomics.biom`（JSON biom 1.0）转换 |
| `hmp2_metadata_mgx_mbx.tsv` | MGX/MBX 样本元数据精简版（2184 行：diagnosis、week_num、Participant ID 等） | 由 `hmp2_metadata_2018-08-20.csv` 裁剪 |

- MGX 与 MBX 共同样本：92 例（可直接做多组学关联/配对分析）。
- 全量代谢组表（81k features × 546 样本，80MB gz）与原始 CSV 在 `../_raw/`。

## 平台测试建议

- 上传 `taxonomic_profiles_3.tsv.gz`（feature_table）+ `hmp2_metadata_mgx_mbx.tsv`（metadata）+
  `HMP2_metabolomics_top2000.tsv.gz`（metabolome）。
- 分组列 `diagnosis`（CD/UC/nonIBD），时间列 `week_num`，个体列 `Participant ID`。
- 适用剧本：`longitudinal_multiomics`。

## paper/

- `Lloyd-Price_2019_Nature.fulltext.xml`：PMC 全文 JATS XML（efetch）。
- `Lloyd-Price_2019_Nature.methods.txt`：已抽取的 Methods 纯文本，可直接粘贴进
  Agent 页 plan-from-paper 做重现测试。

## 引用

Lloyd-Price J, Arze C, Ananthakrishnan AN, et al. Multi-omics of the gut microbial
ecosystem in inflammatory bowel diseases. Nature. 2019;569(7758):655-662.
