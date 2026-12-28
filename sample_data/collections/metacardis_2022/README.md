# MetaCardis — Fromentin et al. 2022, Nature Medicine

**Microbiome and metabolome features of the cardiometabolic disease spectrum.**
Nat Med 28:303–314. DOI: 10.1038/s41591-022-01688-4. PMID 35177860, PMCID PMC8863577. 论文 CC BY 4.0。

## 研究设计

法国 / 丹麦 / 德国多中心横断面队列，健康对照（HC）、代谢匹配对照（MMC）、代谢不匹配对照（UMCC）与缺血性心脏病（IHD）
四个主组，每人有粪便宏基因组（MetaPhlAn/MGS 物种谱、KEGG 与 GMM 通路）与空腹血清代谢组（另有尿液代谢组与临床变量）。
公开数据里少见的“宏基因组 + 有化合物名的血清代谢组”同受试者配对数据。

## 数据位置

- 论文数据声明（调研记录）：原始测序 ENA PRJEB37249 / PRJEB38742 / PRJEB41311 / PRJEB46098；血清与尿液 NMR
  MetaboLights MTBLS3429；血清 GC-MS 与 UPLC-MS/MS MassIVE MSV000088042 / MSV000088043；处理后逐受试者表见
  Supplementary Tables 9–13。
- 补充材料工作簿 `41591_2022_1688_MOESM3_ESM.xlsx`（58 MB，**不入库**）：可从 Europe PMC 的补充文件接口取回
  `https://www.ebi.ac.uk/europepmc/webservices/rest/PMC8863577/supplementaryFiles`（返回一个 zip），
  解出该文件；sha256 `ce68279db4ce3c0c29a244ef6fb5ff712dcee3e6c3b5b33250174368b0c74248`。

## 本目录

- `prepare_demo.py`：从工作簿切出浏览器示范数据 `../../metacardis-cardiometabolic/`（843 人 × 物种 729 × 血清代谢物 1,212），
  切法与理由写在脚本文档和示范数据目录的 README 里。

```bash
python sample_data/collections/metacardis_2022/prepare_demo.py /path/to/41591_2022_1688_MOESM3_ESM.xlsx
```

## 引用

Fromentin S, Forslund SK, Chechi K, et al. Microbiome and metabolome features of the cardiometabolic disease
spectrum. Nature Medicine. 2022;28(2):303–314.
