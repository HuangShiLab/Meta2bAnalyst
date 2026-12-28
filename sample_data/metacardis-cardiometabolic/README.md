# 心脏代谢病谱多组学示范数据（MetaCardis）

来源：**MetaCardis** 队列。Fromentin S, Forslund SK, Chechi K, et al. *Microbiome and metabolome features of the
cardiometabolic disease spectrum.* Nature Medicine 2022;28(2):303–314. DOI: 10.1038/s41591-022-01688-4（CC BY 4.0；
PMID 35177860，PMCID PMC8863577）。数据取自论文补充材料的工作簿（Supplementary Tables 9 / 10 / 12），见
`../collections/metacardis_2022/`（下载地址、文件校验值与切法脚本 `prepare_demo.py`）。

这是法国、丹麦、德国三国的多中心横断面队列：健康对照（HC）、代谢匹配对照（MMC）、代谢不匹配对照（UMCC）与
缺血性心脏病（IHD），每人都做了粪便宏基因组与血清代谢组。它是公开数据里少见的“宏基因组 + **有化合物名的**血清代谢组 +
临床变量”同受试者配对的成套数据。

## 切法（`collections/metacardis_2022/prepare_demo.py`）

- 工作簿的四个主组 HC275 / MMC372 / UMCC222 / IHD372；其中 154 人同时列在 MMC372 与 UMCC222 下（组学行完全相同），
  每人只保留一行并记为 `MMC`。IHD 亚型（CIHD158 / ACS112 / HF102）与第二个 MMC 集（MMC269）都是主组人员的重复，不再单列。
- 保留同时有物种谱、且 1,212 个有名字的血清代谢物全部有值的人：**843 人**（HC 220 / MMC 239 / UMCC 124 / IHD 260）。
  工作簿的缺失是整块面板缺失——这 843 人入选后，任何有名字的代谢物都没有缺失；301 个未命名 `X-` 特征不纳入。
- 物种表是 Table 10 的 MGS 基因计数，按样本归一化为 100（原表不是相对丰度），729 个分类单元，行名如
  `Escherichia.coli_CAG00011`。三张表的样本 ID 都是受试者 ID（如 `x14MCx2088`）；两张组学表是 features × samples。
- 血清代谢物来自 Table 12 的 **log 转化值**（不是原始强度），列名即化合物名（如 `choline`）。平台的校验器要求丰度非负，
  所以每个代谢物按自身的最小值平移到 0（取值 0–14.25）：同一代谢物内部等于原 log 值加一个常数，按特征标准化
  （z-score、Pareto 等）后的结果与直接用 log 值相同；需要原始 log 值请用工作簿。

| 文件 | 内容 | 形状 |
|---|---|---|
| `MetaCardis_species.tsv` | 粪便宏基因组物种相对丰度（features × samples） | 729 × 843 |
| `MetaCardis_serum_metabolites.tsv` | 血清代谢物（log 转化；features × samples） | 1,212 × 843 |
| `MetaCardis_metadata.tsv` | `#SampleID`、`status`、`age`、`sex`、`country`、`bmi`、`diabetes`、`hba1c`、`crp`、`triglycerides`、`adiponectin`、`systolic_bp`、`diastolic_bp`、`physical_activity` | 843 行 × 14 列 |

## 在平台上使用

- 首页 → Data Source → Example data → **Cardiometabolic Multi-omics (MetaCardis)**，一键建会话并上传三个文件。
- 分组列 `status`（四组；两组模块请显式指定参考水平 `HC` 与病例组 `IHD`），协变量 `age`、`sex`、`bmi`、`diabetes`，
  批次列 `country`（France / Danemark / Germany；上游拼写如此）。数值结局可用 `crp`、`hba1c`、`triglycerides` 等。
- 适用剧本：`case_control_shotgun`、`metabolome_case_control`、`multiomics_protocol_core / _prediction / _subtyping / _knowledge`。
  代谢物有名字，按名称归类的模块（如 `metabolite_class_enrichment`）在这份数据上可用。

## 已知限制

- `physical_activity` 缺 183 人、`bmi` 缺 8 人、`hba1c` 缺 15 人、血压各缺 17 人等（共 248 个空单元）；需要这些列的模块会说明缺失。
- 这是“两层都完整”的子集（843 / 992 名两层都有数据的参与者），不是全队列；UMCC 组较小（124 人）。
- 代谢物是平移后的 log 值，不是强度：不要把它们当作原始强度解释；以非负丰度模型为前提的模块（如 CLR）在代谢层上属于“可用但不贴合”，结果表会披露所用变换。
- 原始数据（ENA PRJEB37249 等四个登录号；MetaboLights MTBLS3429；MassIVE MSV000088042 / MSV000088043）不在本仓库。

## 引用

Fromentin S, Forslund SK, Chechi K, et al. Microbiome and metabolome features of the cardiometabolic disease
spectrum. Nat Med. 2022;28(2):303–314.
