# 多部位多组学样例（唾液 + 尿液）

101 名受试者，每人在两个部位采样：唾液（样本 ID 形如 `u1_S_PC`）与尿液（`u7_U_PC`）；
分组 `S_N / S_PC / S_PCD / S_P / S_PD`（部位前缀 + 分级），每部位 5 组，人数 34 / 25 / 24 / 12 / 6。
受试者编号在两个部位之间一致（同一受试者的唾液与尿液分组、性别、年龄相同）。

| 文件 | 内容 | 形状 |
|---|---|---|
| `Saliva_microbiome_GTDB_abd.txt`、`Urine_microbiome_GTDB_abd.txt` | GTDB 物种相对丰度（每个样本列和为 1；前 7 列为分类层级） | 5186 物种 × 101 样本 |
| `metabolome_{pos,neg}_saliva_renamed.csv` | 唾液代谢组（正 / 负离子模式） | 1302 / 844 特征 × 101 样本 |
| `metabolome_{pos,neg}_urin_renamed.csv` | **见下方说明** | 1585 / 897 特征 × 101 样本 |
| `Saliva_metadata.txt`、`Urine_metadata.txt` | 分组、性别、年龄、部位 | 101 行 × 4 列 |

## 已知的数据问题

- **两个 `*_urin` 代谢组文件的样本 ID 全部是唾液样本（`*_S_*`）**，与唾液代谢组文件的样本 ID 集合完全相同：
  这是上游数据打包错误（仓库内早有记录），本仓库没有真正的尿液代谢组数据。因此合并后的代谢组层只有 101 个唾液样本。
- 元数据没有“受试者”列和“时间”列（受试者编号只出现在样本 ID 的前缀里），也没有分组的短名称。

## 在平台上使用

- **Multi-site 页**是这份数据的设计用途：页面上传**每个部位一张**菌群表和一份元数据后，该页会把它们合并
  （202 个样本，`Position` = S / U）。部位列选 `Position`，分组选 `Group` 或 `Gender`，参考位点从 `Position`
  的取值里选；受试者列和时间列选“none”（元数据里没有），Temporal 分析因此不可用。
- **Agent 与其他分析页**对按部位分开上传的会话只读取**最新上传**的那张菌群表和那份元数据（这里是唾液的 101 个样本），
  四张代谢组表会按样本合并（每张表先做总和归一化再按特征堆叠；不同表里同名的特征以 `[表名]` 区分）。
  所以 Agent 的跨部位模块（`cross_site_*`、`gbdt_interaction`）在这份数据上会说明“只找到一个部位”。
  需要在 Agent 里做跨部位分析时，请上传**一张**包含两个部位样本的合并表，并在元数据里给出部位列与受试者列。
- 唾液 GTDB 表是相对丰度：`batch_correction` 的 `combat_seq`（计数模型）会被拒绝，请用 `combat`。

## 复现检查

见 `scripts/sample_data_module_matrix.py`（80 个 Agent 模块）与 `scripts/sample_data_endpoint_check.py`（分析页接口），
结果汇总在 `docs/validation/sample_data_modules/`。
