# HMP2 / IBDMDB — Lloyd-Price et al. 2019, Nature

**Multi-omics of the gut microbial ecosystem in inflammatory bowel diseases.**
Nature 569:655–662. DOI: 10.1038/s41586-019-1237-9. PMCID: PMC6650278.

## 研究设计

IBD（CD/UC）与非 IBD 对照约 132 名受试者，一年纵向随访，粪便宏基因组（MGX）、
代谢组（MBX）、转录组等多组学 + 临床元数据。是纵向多组学研究设计的标杆。

## data/ 内容

| 文件 | 内容 | 来源 |
|---|---|---|
| `taxonomic_profiles_3.tsv.gz` | MetaPhlAn3 分类谱（features×samples，1638 MGX 样本；932 行 = 界 3（另有 1 行 UNKNOWN）/ 门 15 / 纲 28 / 目 43 / 科 77 / 属 187 / 种 578，行名是完整谱系，**每个级各合计 100%**，故每列合计 700） | ibdmdb.org Globus `products/HMP2/MGX/2018-05-04/` |
| `HMP2_metabolomics_top2000.tsv.gz` | 代谢组丰度表（已鉴定代谢物按总丰度前 2000，546 MBX 样本） | 由 `HMP2_metabolomics.biom`（JSON biom 1.0）转换 |
| `hmp2_metadata_mgx_mbx.tsv` | MGX/MBX 样本元数据精简版（2184 行：diagnosis、week_num、Participant ID 等） | 由 `hmp2_metadata_2018-08-20.csv` 裁剪 |

- MGX 与 MBX 共同样本：**473 个 (Participant ID, week_num) 键、来自 106 名受试者**，其中 448 个键在两层各对应
  唯一一个样本（可直接配对）；另 25 个键同时对应两个 MGX 样本（技术重复），按设计键配对时被判为歧义而剔除
  （2026-12-19 按元数据实测更正，此前写作“92 例”是错的）。448 对样本来自 106 名受试者（每人 1–8 次，
  中位 4 次）：**这是重复测量数据**，分组列 `diagnosis` 在个体内不变；交叉关联类步骤应按个体合并
  （八步协议剧本在给出个体列时自动这样做），或使用按个体限制置换 / 按个体留出的模块。
- 物种级分析请只取带 `|s__` 的 578 行；上传表里各级并存，若不筛选，丰度会被逐级重复计入
  （`omics_qc` 会以“每个样本合计相同 = 700”提示）。另有 11 个样本只有界级读数（列合计 100）。
- 全量代谢组表（81k features × 546 样本，80MB gz）与原始 CSV 在 `../_raw/`。

## 上传前的必要整理（已在本目录处理好）

上游 IBDMDB 下载带有两个工具命名残留，直接上传会导致样本对不齐：

1. **MGX 表列名带 `_profile` 后缀**（`CSM5FZ3N_P_profile`），元数据 External ID 为 `CSM5FZ3N_P`。
2. **388 个生物样本 ID 同时用于 MGX 和 MBX 两行元数据**（同一 External ID 标了两个测定的样本）。
   平台的 `data_validate` 会将重复样本 ID 判为错误（重复索引使下游对齐行为未定义）。

本目录的 `hmp2_metadata_mgx_mbx.tsv` 已对重复 ID 加 `_MGX` / `_MBX` 后缀（2184 行全部唯一）。
运行 `python prepare_upload.py` 会生成与元数据完全对齐的上传表
（`hmp2_mgx_upload.tsv` / `hmp2_mbx_upload.tsv`，剥离 `_profile` 并同步加后缀），
用 `gzip` 压缩后亦可节省上传带宽（平台暂不支持 .gz 直接上传，请解压后上传）。

## 平台测试建议

- 上传 `hmp2_mgx_upload.tsv`（microbiome）+ `hmp2_mbx_upload.tsv`（metabolome）+
  `hmp2_metadata_mgx_mbx.tsv`（metadata）。
- 分组列 `diagnosis`（CD/UC/nonIBD，参考水平请显式指定 `nonIBD`——字母序默认会选到 CD），
  时间列 `week_num`，个体列 `Participant ID`。
- 适用剧本：`longitudinal_multiomics`、`case_control_shotgun`（MGX）、`metabolome_case_control`（MBX），
  以及八步协议剧本 `multiomics_protocol_core / _prediction / _subtyping / _knowledge`
  （两层样本 ID 不同，`link_by = [Participant ID, week_num]`；见 `docs/multiomics_protocol.md`）。
- 无映射实例化时 `diagnosis` 可自动捕捉（同义词表正对照）。

## 已验证（2026-11-26 矩阵实测）

- `case_control_shotgun` × MGX 上传表（1638 样本 × 932 行（各级分类单元并存），映射 `diagnosis` + 参考
  `nonIBD`）：13/13 步骤完成，含 R::ANCOMBC 差异分析（241 features tested）。
- `metabolome_case_control` × MBX 上传表（546 × 2000）：5/5 步骤完成。
- 无映射实例化自动捕捉 `group_column = diagnosis`（200 OK，同义词表正对照）。

## paper/

- `Lloyd-Price_2019_Nature.fulltext.xml`：PMC 全文 JATS XML（efetch）。
- `Lloyd-Price_2019_Nature.methods.txt`：已抽取的 Methods 纯文本，可直接粘贴进
  Agent 页 plan-from-paper 做重现测试。

## 引用

Lloyd-Price J, Arze C, Ananthakrishnan AN, et al. Multi-omics of the gut microbial
ecosystem in inflammatory bowel diseases. Nature. 2019;569(7758):655-662.
