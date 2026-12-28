# IBD 多组学示范数据（HMP2 / IBDMDB，横断面切片）

来源：**HMP2 / IBDMDB**（Integrative Human Microbiome Project，IBD 多组学数据库）。
Lloyd-Price J, Arze C, Ananthakrishnan AN, et al. *Multi-omics of the gut microbial ecosystem in
inflammatory bowel diseases.* Nature 2019;569(7758):655–662. DOI: 10.1038/s41586-019-1237-9（CC BY 4.0）。
数据自 ibdmdb.org 公开下载（Globus 直链，无需注册）；论文的数据声明不含 dbGaP 受控条目。

完整集合（纵向、四层以上组学、各层样本 ID 不同）在 `../collections/hmp2_ibdmdb_2019/`。
这里是浏览器一键示范用的**横断面切片**，由该目录的 `prepare_demo.py` 从集合里的 `data/` 文件生成。

## 切法

- 对每名受试者，取**第一个同时具有宏基因组（MGX）和代谢组（MBX）样本的访视**（同一 (Participant ID, week_num)
  在两层各恰有一个样本；技术重复的键不计）。得到 **106 名受试者，每人一个样本**：
  CD 50 / UC 30 / nonIBD 26；首个配对访视在第 0 周的 50 人，其余在第 1–39 周。
- 三个文件用**同一个样本 ID = Participant ID**（如 `C3001`），因此按样本 ID 直接对齐，无需设计键配对。
- 物种表只取 MetaPhlAn 谱里带 `|s__` 的 578 行（上游谱各级并存，全取会把同一丰度按级重复计入；
  每列合计 100，单位为相对丰度 %）。行名是完整谱系，如 `k__Bacteria|p__Bacillota|...|s__Faecalibacterium_prausnitzii`。
- 代谢表是上游“已鉴定代谢物按总丰度前 2000”的表（LC-MS 强度，原始量级，未取对数），
  行名是上游特征 ID（如 `HILp_QI17848`），**没有化合物名**；上游另有一份 61 个 C18n 代谢物的注释表
  （`C18n_Metabolites_ID_AfterPublication_2021-05-17.xlsx`）和 Metabolomics Workbench PR000639 可查名称。

| 文件 | 内容 | 形状 |
|---|---|---|
| `HMP2_species.tsv` | MetaPhlAn 物种相对丰度（features × samples） | 578 物种 × 106 样本 |
| `HMP2_metabolites.tsv` | 代谢物特征强度（features × samples） | 2,000 特征 × 106 样本 |
| `HMP2_metadata.tsv` | `#SampleID`、`diagnosis`、`week_num`、`site`、`age`、`sex`、`race`、`antibiotics`、`age_at_diagnosis` | 106 行 × 9 列 |

## 在平台上使用

- 首页 → Data Source → Example data → **IBD Multi-omics (HMP2)**，一键建会话并上传三个文件。
- 分组列 `diagnosis`（CD / UC / nonIBD；两组模块请显式指定参考水平 `nonIBD` 与病例组 `CD`），
  协变量 `sex`、`age`，批次列可用 `site`（测序中心：Cedars-Sinai / Cincinnati / MGH / MGH Pediatrics / Emory）。
- 适用剧本：`case_control_shotgun`、`metabolome_case_control`、`multiomics_protocol_core / _prediction /
  _subtyping / _knowledge`；`longitudinal_multiomics` 不适用（每人只有一个样本）。
- 需要纵向分析（重复测量、按个体留出、设计键配对）时请用完整集合。

## 已知限制

- 这是重复测量队列的“每人一个样本”切片，不是基线人群（一半受试者的样本取自第 1 周以后）；分组在个体内不变。
- 代谢物只有特征 ID，按名称归类（如 `metabolite_class_enrichment`）在这份数据上不可用，模块会如实说明。
- `age_at_diagnosis` 对 nonIBD（26 人）与 1 名患者为空；`age` 缺 1 人；`race` 106 人中 96 人为 White，
  `site`（测序中心）与 `diagnosis` 并不完全交叉（如 Emory 仅 4 人）：把 `site` 作协变量或批次时留意这一点。

## 复现

```bash
python sample_data/collections/hmp2_ibdmdb_2019/prepare_demo.py   # 重写本目录的三个文件
```

## 引用

Lloyd-Price J, Arze C, Ananthakrishnan AN, et al. Multi-omics of the gut microbial ecosystem in
inflammatory bowel diseases. Nature. 2019;569(7758):655–662.
