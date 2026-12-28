# 菌群领域公开多组学数据综述（面向示范数据选型）

调研日期：2026-12-28。目的：回答“平台还能用哪些公开数据做示范”，重点是有**至少两层组学**（宏基因组 / 16S + 代谢组、
宿主组学、功能层）且**处理后表格可下载**的人体菌群数据集，并顺带盘点人群队列、纵向 / 干预、婴幼儿、非肠道部位与整理型资源。

**核实方式**：下列所有文献的 DOI 均经 Crossref REST API（DataCite 的经 DOI 内容协商）逐条解析，题录按 Crossref 登记原样记录（年份取登记年，与印刷刊期不同处已注明）；
ENA 登录号经 ENA Portal API 核对研究标题（标 ✔ 者为本次复核过）；论文数据声明（DA）与补充材料内容取自 PMC / Europe PMC 全文。
凡未能从一手来源确认的数字或事实一律标注 **未核实**。常见误引在第 8 节集中更正。

## 0. 结论

- **已接入为浏览器一键示范数据（3 套，见第 5 节）**：HMP2/IBDMDB（IBD，宏基因组 + 代谢组）、MetaCardis（心脏代谢病谱，
  宏基因组 + 有化合物名的血清代谢组）、Thomas 2019（CRC 宏基因组病例-对照）。
- **真正“公开 + 多层 + 处理后表可得”的人体数据集很少**：IBD 方向是 HMP2、PRISM、Ning 2023；心脏代谢方向是 MetaCardis、
  Karlsson 2013、Zeevi 2015、Tomofuji 2023；肿瘤方向是 Yachida 2019。其余绝大多数只有宏基因组一层。
- **“处理后表在出版社补充材料里、需要人工下载”** 是最常见的卡点（PRISM、Yachida、Karlsson、Zeevi、Hoyles 等）：
  nature.com / cell.com 对自动抓取返回 403；Europe PMC 的补充文件接口今天能取到 MetaCardis 的工作簿，但取不到 PRISM 的数据表。
- **受控或不可得**：IMI DIRECT（DTA 申请）、Dutch Microbiome Project（EGA 极简申请）、皮肤特应性皮炎（dbGaP）、
  MiBioGen 基因型（EGA）、CHILD 出生队列、自闭症 Chang 2024（按申请）。

## 1. 炎症性肠病（IBD）

| 数据集 | 设计 | 组学层 | 数据位置 | 处理后表 | 适配度 |
|---|---|---|---|---|---|
| **HMP2 / IBDMDB**（Lloyd-Price 2019） | 美国 5 中心，132 人一年纵向，CD / UC / nonIBD | 宏基因组、宏转录组、粪便代谢组（4 种 LC-MS）、宏蛋白组、病毒组、活检 16S、宿主转录组、外显子组、RRBS、血清抗体、钙卫蛋白 | ibdmdb.org → Globus 直链（无需注册）；SRA PRJNA398089 ✔（2,979 runs）；GEO GSE111889；Metabolomics Workbench PR000639；PRIDE PXD008675 | 有：合并物种表 tsv/biom、HUMAnN2 通路表、代谢组 biom（528 MB）+ 61 个 C18n 代谢物注释表、全量元数据 | **高（已接入）** |
| **PRISM**（Franzosa 2018） | MGH 前瞻注册队列，发现 155 + 验证 65，横断面粪便 | 宏基因组 + 粪便代谢组（>8,000 特征）+ 钙卫蛋白 | SRA PRJNA400072 ✔（220 runs）；代谢组 Metabolomics Workbench PR000677（论文声明，在线页未核实） | 有：Supplementary Datasets 2 / 4 / 6（代谢物、物种、酶），仅在 nature.com | 高（需人工下载补充表） |
| Ning 2023（中国队列 + 跨队列整合） | 自有队列宏基因组 208 人（138 IBD + 70 HC）、代谢组 171 人（130 IBD + 41 HC） | 宏基因组 + 代谢组 | NGDC PRJCA017408；MetaboLights MTBLS8713；Zenodo 10.5281/zenodo.8432120；Source Data | 有（Source Data / Zenodo） | 中–高（两层分存，需做一次 ID 对齐） |
| Schirmer 2024（PRISM 纵向 UC） | UC 纵向病程 | 宏基因组 + 血浆 + 粪便代谢组 | 论文页被拦，登录号未核实 | 未核实 | 中（待补） |
| LifeLines-DEEP IBD/IBS（Vich Vila 2018） | 荷兰，1,792 名 IBD/IBS vs 一般人群 | 仅宏基因组 | SRA PRJNA400072 ✔（Franzosa 声明涵盖） | SI（未核实） | 低（无代谢层） |
| RISK（Gevers 2014） | 28 中心儿科新发 CD | 16S（活检 / 粪便）、活检 WGS + MTX、宿主转录组、细胞因子；无代谢组 | ENA PRJEB13679 ✔（1,359 runs）、PRJEB13680 ✔ | SI OTU 表（未核实） | 低–中 |
| QMP（Vandeputte 2017） | 比利时人群 + IBD 子集 | 16S + 流式绝对计数 + 部分宏基因组 | 登录号未核实 | SI（未核） | 低–中 |
| POUCH（Contijoch 2019） | Mount Sinai，70 HC + 138 CD + 97 UC + 19 IPAA | 16S + 宏基因组 + 流式绝对计数；无代谢层 | SRA PRJNA413199 ✔（1,646 runs）；流式数据 Mendeley Data | 无合并代谢表 | 低–中 |
| Sinha 2020（IPAA 胆汁酸） | UC 储袋 vs FAP 储袋 | 宏基因组 + 粪便代谢组（胆汁酸） | cell.com 被拦，未核实 | 未核实 | 中（待补） |

要点：
- **IBDMDB 不是 dbGaP 受控数据**：Nature 2019 的数据声明只列 SRA / GEO / Metabolomics Workbench / PRIDE 与 ibdmdb.org，
  全程开放；论文 CC BY 4.0（Crossref 许可字段）。“HMP2 需要 dbGaP 申请”是常见误解。
- 两层样本 ID 的联通性已按元数据实测：MGX 与 MBX 共享 388 个 External ID；按 (Participant ID, week_num) 配对有 448 个键、
  来自 106 名受试者（其中 25 个键在 MGX 层是技术重复，配对时判为歧义）。
- 常被混淆的两篇：PRISM 的宏转录组出自 Schirmer 2018（HMP2 试点数据），不是 PRISM 主论文的一部分。

引用：
- Lloyd-Price J, Arze C, Ananthakrishnan AN, et al. Multi-omics of the gut microbial ecosystem in inflammatory bowel diseases. *Nature* 2019;569(7758):655–662. doi:10.1038/s41586-019-1237-9
- The Integrative HMP (iHMP) Research Network Consortium. The Integrative Human Microbiome Project. *Nature* 2019;569(7758):641–648. doi:10.1038/s41586-019-1238-8
- Franzosa EA, Sirota-Madi A, Avila-Pacheco J, et al. Gut microbiome structure and metabolic activity in inflammatory bowel disease. *Nat Microbiol* 2018;4(2):293–305. doi:10.1038/s41564-018-0306-4（Crossref 登记年 2018，2019 年 2 月刊；作者更正 doi:10.1038/s41564-019-0442-5）
- Schirmer M, Franzosa EA, Lloyd-Price J, et al. Dynamics of metatranscription in the inflammatory bowel disease gut microbiome. *Nat Microbiol* 2018;3(3):337–346. doi:10.1038/s41564-017-0089-z
- Ning L, Zhou Y-L, Sun H, et al. Microbiome and metabolome features in inflammatory bowel disease via multi-omics integration analyses across cohorts. *Nat Commun* 2023;14(1):7135. doi:10.1038/s41467-023-42788-0
- Schirmer M, Stražar M, Avila-Pacheco J, et al. Linking microbial genes to plasma and stool metabolites uncovers host-microbial interactions underlying ulcerative colitis disease course. *Cell Host Microbe* 2024;32(2):209–226.e7. doi:10.1016/j.chom.2023.12.013
- Vich Vila A, Imhann F, Collij V, et al. Gut microbiota composition and functional changes in inflammatory bowel disease and irritable bowel syndrome. *Sci Transl Med* 2018;10(472):eaap8914. doi:10.1126/scitranslmed.aap8914
- Gevers D, Kugathasan S, Denson LA, et al. The treatment-naive microbiome in new-onset Crohn's disease. *Cell Host Microbe* 2014;15(3):382–392. doi:10.1016/j.chom.2014.02.005
- Vandeputte D, Kathagen G, D'Hoe K, et al. Quantitative microbiome profiling links gut community variation to microbial load. *Nature* 2017;551(7681):507–511. doi:10.1038/nature24460
- Contijoch EJ, Britton GJ, Yang C, et al. Gut microbiota density influences host physiology and is shaped by host and microbial factors. *eLife* 2019;8:e40553. doi:10.7554/eLife.40553
- Sinha SR, Haileselassie Y, Nguyen LP, et al. Dysbiosis-induced secondary bile acid deficiency promotes intestinal inflammation. *Cell Host Microbe* 2020;27(4):659–670.e5. doi:10.1016/j.chom.2020.01.021
- Mars RAT, Yang Y, Ward T, et al. Longitudinal multi-omics reveals subset-specific mechanisms underlying irritable bowel syndrome. *Cell* 2020;182(6):1460–1473.e17. doi:10.1016/j.cell.2020.08.007（注意是 IBS）
- Mishra N, Aden K, Blase JI, et al. Longitudinal multi-omics analysis identifies early blood-based predictors of anti-TNF therapy response in inflammatory bowel disease. *Genome Med* 2022;14(1):110. doi:10.1186/s13073-022-01112-z

## 2. 其他疾病的病例-对照多组学

| 数据集 | 疾病 / 设计 | 组学层 | 数据位置 | 处理后表 | 适配度 |
|---|---|---|---|---|---|
| **MetaCardis**（Fromentin 2022） | 法国 / 丹麦 / 德国，HC / MMC / UMCC / IHD 横断面 | 宏基因组 + 血清 NMR、GC-MS、UPLC-MS/MS 代谢组 + 尿液 NMR + 临床 | ENA PRJEB37249 / 38742 / 41311 / 46098（论文 DA）；MetaboLights MTBLS3429；MassIVE MSV000088042 / 3 | **有**：Supplementary Tables 9–13 逐受试器伪名化表（Europe PMC 补充文件接口可得，58 MB 工作簿） | **高（已接入）** |
| Karlsson 2013 | 瑞典女性 T2D / 糖调节受损 / 正常 | 宏基因组 + 血清代谢组（代谢层明细未核实） | ENA PRJEB1786 ✔（ERP002469，145 runs） | SI Excel；curatedMetagenomicData `KarlssonFH_2013` | 高（代谢表需人工取 SI） |
| Zeevi 2015 | 以色列，个性化营养队列 + RCT | 宏基因组 + 餐后代谢组 + 连续血糖 | ENA PRJEB11532 ✔ | Cell 补充材料 | 中–高（需人工取补充表） |
| Tomofuji 2023 | 日本人群，GWAS n=524 | 宏基因组 + 宿主基因组 + 血浆代谢组 | 登录号未核实 | 补充材料（未核实） | 中 |
| Hoyles 2018 | 法国肥胖女性肝脂肪变 | 宏基因组 + 血清分子表型 | ENA 登录号未核实 | SI Excel | 中 |
| Yachida 2019 | 日本 CRC 分期（息肉 / 腺瘤 / 癌 / 健康） | 宏基因组 + 粪便代谢组 | DRA / MetaboBank 登录号未核实 | cMD `YachidaS_2019`；代谢表位置未核实 | 中–高（待补） |
| Qin 2012 | 中国 T2D MWAS | 宏基因组 | ENA PRJNA422434 ✔（SRP008047） | cMD `QinJ_2012` | 中 |
| Forslund 2015 | 欧洲 T2D + 二甲双胍再分析 | 宏基因组（代谢层未核实） | 再分析 ERP002469 / ERP002061 / ERP003612 / ERP004605 | SI | 中低 |
| Qin 2014 | 中国肝硬化 | 宏基因组（代谢层未核实） | ENA PRJEB6320 ✔、PRJEB6336 ✔（与论文对应关系未核实，无 run） | cMD `QinN_2014` | 中 |
| Zeller 2014 | 法 / 丹 / 奥 CRC 早期检测 | 宏基因组 + 16S | ENA PRJEB6070 ✔（ERP005534） | SI Dataset S1–S3；cMD `ZellerG_2014` | 中 |
| Feng 2015 | 中国 + 奥地利腺瘤-癌序列 | 宏基因组 | ENA PRJEB7774 ✔ | cMD `FengQ_2015` | 中 |
| Yu 2015 | 港 / 深 + 丹 / 奥 CRC | 宏基因组 | ENA PRJEB10878 ✔ | cMD `YuJ_2015`（对应未核实） | 中 |
| **Thomas 2019** | CRC 跨队列 meta 分析 | 宏基因组 | SRA SRP136711、ENA PRJEB27928、DDBJ DRA006684（论文 DA） | cMD `ThomasAM_2019_c`；Zenodo 11397775（CC-zero） | **高（已接入，单组学）** |
| Jie 2017 | 中国 ASCVD | 宏基因组 | ENA PRJEB21528 ✔（ERP023788，385 runs） | SI Data 1–8；cMD `JieZ_2017` | 中高 |
| Loomba 2017 | 美国 NAFLD 纤维化 | 宏基因组 | BioProject PRJNA373901 ✔ | cMD `LoombaR_2017` | 中 |
| Routy 2018 / Gopalakrishnan 2018 / Matson 2018 | 免疫治疗应答（NSCLC / RCC；黑色素瘤） | 宏基因组 / 16S + 应答结局 | ENA PRJEB22863 ✔；PRJEB22874 等 ✔；SRA SRP116709 | cMD `GopalakrishnanV_2018`、`MatsonV_2018` | 中（无代谢层） |
| Bedarf 2017 | 德国早期未治 PD | 宏基因组 + 病毒组 | ENA PRJEB17784 ✔（ERP019674） | cMD `BedarfJR_2017` | 中 |
| Kostic 2015 / Vatanen 2018（DIABIMMUNE） | 芬兰 / 爱沙尼亚 / 俄罗斯婴儿纵向 | 16S + 粪便 / 血清代谢组；shotgun | NCBI PRJNA497734 ✔（4,553 runs）+ DIABIMMUNE 门户 | cMD `KosticAD_2015`、`VatanenT_2016` | 中（纵向婴儿队列） |
| Zhang 2015 | 中国 RA（口腔 + 肠道） | 宏基因组 + 自身抗体 | 登录号未核实 | SI | 中低 |
| Zheng 2016 / Zheng 2019 | 抑郁症 / 精神分裂症（+ GF 小鼠） | 宏基因组 + 血清代谢组（2019 的代谢层未核实） | 登录号未核实 | SI | 中低 |
| de Groot 2017 | 荷兰新发 T1D | 仅 16S | 数据在论文 SI 内 | — | 低 |
| Blanton 2016 / Subramanian 2014 | 马拉维 / 孟加拉营养不良 | 16S + 血浆代谢组（Blanton）；仅 16S（Subramanian） | ENA PRJEB9853（指向未核实）；PRJEB5482 ✔ | SI | 中 / 低中 |
| Chang 2024 | 中国 ASD 儿童 | 16S + 血清氨基酸代谢组 | **不公开**（机构政策，按申请） | 无 | 低 |
| IMI DIRECT（Lyu 2025；Sharma 2024） | 欧洲 5 国前糖尿病 4 年纵向 | 宏基因组 + 血浆代谢组 + 宿主组学 | **受控**（DTA 申请，DIRECTdataaccess@dundee.ac.uk） | 论文内汇总 | 低 |

引用：
- Fromentin S, Forslund SK, Chechi K, et al. Microbiome and metabolome features of the cardiometabolic disease spectrum. *Nat Med* 2022;28(2):303–314. doi:10.1038/s41591-022-01688-4（CC BY 4.0）
- Karlsson FH, Tremaroli V, Nookaew I, et al. Gut metagenome in European women with normal, impaired and diabetic glucose control. *Nature* 2013;498(7452):99–103. doi:10.1038/nature12198
- Zeevi D, Korem T, Zmora N, et al. Personalized nutrition by prediction of glycemic responses. *Cell* 2015;163(5):1079–1094. doi:10.1016/j.cell.2015.11.001
- Tomofuji Y, Kishikawa T, Sonehara K, et al. Analysis of gut microbiome, host genetics, and plasma metabolites reveals gut microbiome-host interactions in the Japanese population. *Cell Rep* 2023;42(11):113324. doi:10.1016/j.celrep.2023.113324
- Hoyles L, Fernández-Real JM, Federici M, et al. Molecular phenomics and metagenomics of hepatic steatosis in non-diabetic obese women. *Nat Med* 2018;24(7):1070–1080. doi:10.1038/s41591-018-0061-3
- Yachida S, Mizutani S, Shiroma H, et al. Metagenomic and metabolomic analyses reveal distinct stage-specific phenotypes of the gut microbiota in colorectal cancer. *Nat Med* 2019;25(6):968–976. doi:10.1038/s41591-019-0458-7
- Qin J, Li Y, Cai Z, et al. A metagenome-wide association study of gut microbiota in type 2 diabetes. *Nature* 2012;490(7418):55–60. doi:10.1038/nature11450
- MetaHIT consortium, Forslund K, Hildebrand F, et al. Disentangling type 2 diabetes and metformin treatment signatures in the human gut microbiota. *Nature* 2015;528(7581):262–266. doi:10.1038/nature15766
- Qin N, Yang F, Li A, et al. Alterations of the human gut microbiome in liver cirrhosis. *Nature* 2014;513(7516):59–64. doi:10.1038/nature13568
- Zeller G, Tap J, Voigt AY, et al. Potential of fecal microbiota for early-stage detection of colorectal cancer. *Mol Syst Biol* 2014;10(11):MSB145645. doi:10.15252/msb.20145645
- Feng Q, Liang S, Jia H, et al. Gut microbiome development along the colorectal adenoma–carcinoma sequence. *Nat Commun* 2015;6:6528. doi:10.1038/ncomms7528
- Yu J, Feng Q, Wong SH, et al. Metagenomic analysis of faecal microbiome as a tool towards targeted non-invasive biomarkers for colorectal cancer. *Gut* 2015;66(1):70–78.（Crossref 登记年 2015，2017 年 1 月刊） doi:10.1136/gutjnl-2015-309800
- Thomas AM, Manghi P, Asnicar F, et al. Metagenomic analysis of colorectal cancer datasets identifies cross-cohort microbial diagnostic signatures and a link with choline degradation. *Nat Med* 2019;25(4):667–678. doi:10.1038/s41591-019-0405-7
- Jie Z, Xia H, Zhong SL, et al. The gut microbiome in atherosclerotic cardiovascular disease. *Nat Commun* 2017;8:845. doi:10.1038/s41467-017-00900-1
- Loomba R, Seguritan V, Li W, et al. Gut microbiome-based metagenomic signature for non-invasive detection of advanced fibrosis in human nonalcoholic fatty liver disease. *Cell Metab* 2017;25(5):1054–1062.e5. doi:10.1016/j.cmet.2017.04.001
- Routy B, Le Chatelier E, Derosa L, et al. Gut microbiome influences efficacy of PD-1–based immunotherapy against epithelial tumors. *Science* 2018;359(6371):91–97. doi:10.1126/science.aan3706
- Gopalakrishnan V, Spencer CN, Nezi L, et al. Gut microbiome modulates response to anti–PD-1 immunotherapy in melanoma patients. *Science* 2018;359(6371):97–103. doi:10.1126/science.aan4236
- Matson V, Fessler J, Bao R, et al. The commensal microbiome is associated with anti–PD-1 efficacy in metastatic melanoma patients. *Science* 2018;359(6371):104–108. doi:10.1126/science.aao3290
- Bedarf JR, Hildebrand F, Coelho LP, et al. Functional implications of microbial and viral gut metagenome changes in early stage L-DOPA-naïve Parkinson's disease patients. *Genome Med* 2017;9. doi:10.1186/s13073-017-0428-y
- Kostic AD, Gevers D, Siljander H, et al. The dynamics of the human infant gut microbiome in development and in progression toward type 1 diabetes. *Cell Host Microbe* 2015;17(2):260–273. doi:10.1016/j.chom.2015.01.001
- Vatanen T, Plichta DR, Somani J, et al. Genomic variation and strain-specific functional adaptation in the human gut microbiome during early life. *Nat Microbiol* 2018;4(3):470–479. doi:10.1038/s41564-018-0321-5
- Zhang X, Zhang D, Jia H, et al. The oral and gut microbiomes are perturbed in rheumatoid arthritis and partly normalized after treatment. *Nat Med* 2015;21(8):895–905. doi:10.1038/nm.3914
- Zheng P, Zeng B, Zhou C, et al. Gut microbiome remodeling induces depressive-like behaviors through a pathway mediated by the host's metabolism. *Mol Psychiatry* 2016;21(6):786–796. doi:10.1038/mp.2016.44
- Zheng P, Zeng B, Liu M, et al. Gut microbiome from patients with schizophrenia modulates the glutamate-glutamine-GABA cycle and schizophrenia-relevant behaviors in mice. *Sci Adv* 2019;5(2):eaau8317. doi:10.1126/sciadv.aau8317
- de Groot PF, Belzer C, Aydin Ö, et al. Distinct fecal and oral microbiota composition in human type 1 diabetes, an observational study. *PLoS One* 2017;12(12):e0188475. doi:10.1371/journal.pone.0188475
- Blanton LV, Charbonneau MR, Salih T, et al. Gut bacteria that prevent growth impairments transmitted by microbiota from malnourished children. *Science* 2016;351(6275):aad3311. doi:10.1126/science.aad3311
- Subramanian S, Huq S, Yatsunenko T, et al. Persistent gut microbiota immaturity in malnourished Bangladeshi children. *Nature* 2014;510(7505):417–421. doi:10.1038/nature13421
- Chang X, Zhang Y, Chen X, et al. Gut microbiome and serum amino acid metabolome alterations in autism spectrum disorder. *Sci Rep* 2024;14:4037. doi:10.1038/s41598-024-54717-2
- Lyu L, Fan Y, Vogt JK, et al. The dynamics of the gut microbiota in prediabetes during a four-year follow-up among European patients—an IMI-DIRECT prospective study. *Genome Med* 2025;17:78. doi:10.1186/s13073-025-01508-7
- Sharma S, Dong Q, Haid M, et al. Role of human plasma metabolites in prediabetes and type 2 diabetes from the IMI-DIRECT study. *Diabetologia* 2024;67(12):2804–2818. doi:10.1007/s00125-024-06282-6

## 3. 人群队列、纵向 / 干预、婴幼儿、非肠道部位

| 数据集 | 设计 | 组学层 | 数据位置 | 处理后表 | 适配度 |
|---|---|---|---|---|---|
| LifeLines-DEEP（Zhernakova 2016） | 荷兰 1,135 人深度测序 + 家系 | 宏基因组 + 宿主因素 + 细胞因子 | 登录号未核实 | 未见公开 | 低 |
| Dutch Microbiome Project（Gacesa 2022） | 荷兰 2,756 个家庭 8,208 人 | 宏基因组 + 241 个宿主 / 环境因素 | EGA EGAS00001005027（**极简申请**） | 随申请 | 低 |
| MiBioGen（Kurilshikov 2021） | 24 队列 18,340 人 GWAS | 16S 属水平 + 基因型 | EGA 受控；EN A PRJNA673102 ✔ | 未核实 | 低–中 |
| TwinsUK（Goodrich 2016；Xie 2016） | 英国双生子 | 16S / 宏基因组 + 基因型 | ENA PRJEB9576 ✔；GigaDB 10.5524/100253 | 部分（基因目录） | 中 |
| ZOE PREDICT-1（Berry 2020） | 英 / 美 1,002 人餐后监测 + 双生子 | 宏基因组 + 餐后代谢 / 血糖 + 基因型 | 受控 / 补充材料（未核实） | 补充材料 | 低–中 |
| FGFP（Falony 2016） | 比利时人群横断面 | 16S + 深度表型 | 登录号未核实 | 未见公开 | 低–中 |
| American Gut / Microsetta（McDonald 2018） | 公民科学 | 16S + 问卷 | Qiita（需账号） | BIOM / TSV | 中 |
| 广东 GGMP（He 2018） | 中国人群 16S 参考范围 | 16S | 未核实 | 未核实 | 低–中 |
| **Moving Pictures**（Caporaso 2011） | 2 人 × 3 部位每日采样约 6 个月 | 16S（+ 部分 shotgun） | ENA PRJEB19825 ✔；QIIME 2 教程元数据直链 | 元数据直链；特征表需生成 | 高（时间序列教学） |
| Johnson 2019 | 34 人 17 天每日采样 + 饮食记录 | 宏基因组 + 逐日饮食 | 登录号未核实 | 未核实 | 中 |
| David 2013 | 饮食切换干预 | 16S + 宏基因组 | MG-RAST 6248 | 经 MG-RAST | 中 |
| Bäckhed 2015 / Roswall 2021 | 瑞典婴儿 1 年 / 5 年轨迹 | 宏基因组 / 16S | ENA PRJEB6456 ✔ / 未核实 | 未核实 | 中 |
| ECAM（Bokulich 2016） | 美国婴儿纵向 + 抗生素暴露 | 16S + 宏基因组子集 | Qiita；ENA PRJEB14529 ✔ | Qiita（需账号） | 中 |
| CHILD（Azad 2013；Tun 2018；Arrieta 2015） | 加拿大出生队列 | 16S；Arrieta 2015 含粪便代谢组 | 受控 | 未核实 | 低–中 |
| 妊娠多部位（DiGiulio 2015） | 阴道 / 肠道 / 皮肤 / 口腔纵向 | 16S | BioProject PRJNA288562 ✔ | 未核实 | 中 |
| HMP1（Consortium 2012） | 健康人多部位基线 | 16S + 宏基因组 | hmpdacc.org；部分宿主数据 dbGaP | 部分公开 | 中 |
| 阴道早产（Fettweis 2019；France 2020） | 约 12,000 样本纵向 | 16S + 宏基因组 + 宏转录组 + 细胞因子 | BioProject PRJNA242473 ✔ 等 | 未核实 | 中 |
| 口腔牙周炎（Duran-Pinedo 2014） | 病例-对照宏转录组 | 宏转录组 | 登录号未核实 | 未核实 | 低–中 |
| 皮肤特应性皮炎（Kong 2012） | 儿童纵向 | 16S | dbGaP phs000266（**受控**） | — | 低 |
| EMP（Thompson 2017） | 全球生态 | 16S / ASV | ftp.microbio.me/emp/release1（开放） | BIOM + mapping（subset 2k 约 110 MB） | 中 |

引用：
- Zhernakova A, Kurilshikov A, Bonder MJ, et al. Population-based metagenomics analysis reveals markers for gut microbiome composition and diversity. *Science* 2016;352(6285):565–569. doi:10.1126/science.aad3369
- Gacesa R, Kurilshikov A, Vich Vila A, et al. Environmental factors shaping the gut microbiome in a Dutch population. *Nature* 2022;604(7907):732–739. doi:10.1038/s41586-022-04567-7
- Kurilshikov A, Medina-Gomez C, Bacigalupe R, et al. Large-scale association analyses identify host factors influencing human gut microbiome composition. *Nat Genet* 2021;53(2):156–165. doi:10.1038/s41588-020-00763-1
- Goodrich JK, Davenport ER, Beaumont M, et al. Genetic determinants of the gut microbiome in UK twins. *Cell Host Microbe* 2016;19(5):731–743. doi:10.1016/j.chom.2016.04.017
- Xie H, Guo R, Zhong H, et al. Shotgun metagenomics of 250 adult twins reveals genetic and environmental impacts on the gut microbiome. *Cell Syst* 2016;3(6):572–584.e3. doi:10.1016/j.cels.2016.10.004
- Berry SE, Valdes AM, Drew DA, et al. Human postprandial responses to food and potential for precision nutrition. *Nat Med* 2020;26(6):964–973. doi:10.1038/s41591-020-0934-0
- Bermingham KM, Linenberg I, Polidori L, et al. Effects of a personalized nutrition program on cardiometabolic health: a randomized controlled trial. *Nat Med* 2024;30(7):1888–1897. doi:10.1038/s41591-024-02951-6
- Falony G, Joossens M, Vieira-Silva S, et al. Population-level analysis of gut microbiome variation. *Science* 2016;352(6285):560–564. doi:10.1126/science.aad3503
- McDonald D, Hyde E, Debelius JW, et al. American gut: an open platform for citizen science microbiome research. *mSystems* 2018;3(3):e00031-18. doi:10.1128/mSystems.00031-18
- He Y, Wu W, Zheng HM, et al. Regional variation limits applications of healthy gut microbiome reference ranges and disease models. *Nat Med* 2018;24(10):1532–1535. doi:10.1038/s41591-018-0164-x
- Caporaso JG, Lauber CL, Costello EK, et al. Moving pictures of the human microbiome. *Genome Biol* 2011;12(5):R50. doi:10.1186/gb-2011-12-5-r50
- Johnson AJ, Vangay P, Al-Ghalith GA, et al. Daily sampling reveals personalized diet-microbiome associations in humans. *Cell Host Microbe* 2019;25(6):789–802.e5. doi:10.1016/j.chom.2019.05.005
- David LA, Maurice CF, Carmody RN, et al. Diet rapidly and reproducibly alters the human gut microbiome. *Nature* 2013;505(7484):559–563. doi:10.1038/nature12820
- Bäckhed F, Roswall J, Peng Y, et al. Dynamics and stabilization of the human gut microbiome during the first year of life. *Cell Host Microbe* 2015;17(5):690–703. doi:10.1016/j.chom.2015.04.004
- Roswall J, Olsson LM, Kovatcheva-Datchary P, et al. Developmental trajectory of the healthy human gut microbiota during the first 5 years of life. *Cell Host Microbe* 2021;29(5):765–776.e3. doi:10.1016/j.chom.2021.02.021
- Bokulich NA, Chung J, Battaglia T, et al. Antibiotics, birth mode, and diet shape microbiome maturation during early life. *Sci Transl Med* 2016;8(343). doi:10.1126/scitranslmed.aad7121
- Azad MB, Konya T, Maughan H, et al. Gut microbiota of healthy Canadian infants: profiles by mode of delivery and infant diet at 4 months. *CMAJ* 2013;185(5):385–394. doi:10.1503/cmaj.121189
- Tun HM, Bridgman SL, Chari R, et al. Roles of birth mode and infant gut microbiota in intergenerational transmission of overweight and obesity from mother to offspring. *JAMA Pediatr* 2018;172(4):368. doi:10.1001/jamapediatrics.2017.5535
- Arrieta MC, Stiemsma LT, Dimitriu PA, et al. Early infancy microbial and metabolic alterations affect risk of childhood asthma. *Sci Transl Med* 2015;7(307). doi:10.1126/scitranslmed.aab2271
- DiGiulio DB, Callahan BJ, McMurdie PJ, et al. Temporal and spatial variation of the human microbiota during pregnancy. *Proc Natl Acad Sci USA* 2015;112(35):11060–11065. doi:10.1073/pnas.1502875112
- Human Microbiome Project Consortium. Structure, function and diversity of the healthy human microbiome. *Nature* 2012;486(7402):207–214. doi:10.1038/nature11234
- Human Microbiome Project Consortium. A framework for human microbiome research. *Nature* 2012;486(7402):215–221. doi:10.1038/nature11209
- Fettweis JM, Serrano MG, Brooks JP, et al. The vaginal microbiome and preterm birth. *Nat Med* 2019;25(6):1012–1021. doi:10.1038/s41591-019-0450-2
- France MT, Ma B, Gajer P, et al. VALENCIA: a nearest centroid classification method for vaginal microbial communities based on composition. *Microbiome* 2020;8:166. doi:10.1186/s40168-020-00934-6
- Duran-Pinedo AE, Chen T, Teles R, et al. Community-wide transcriptome of the oral microbiome in subjects with and without periodontitis. *ISME J* 2014;8(8):1659–1672. doi:10.1038/ismej.2014.23
- Kong HH, Oh J, Deming C, et al. Temporal shifts in the skin microbiome associated with disease flares and treatment in children with atopic dermatitis. *Genome Res* 2012;22(5):850–859. doi:10.1101/gr.131029.111
- Thompson LR, Sanders JG, McDonald D, et al. A communal catalogue reveals Earth's multiscale microbial diversity. *Nature* 2017;551(7681):457–463. doi:10.1038/nature24621

## 4. 整理型资源与门户（分发处理后表格）

| 资源 | 内容 | 许可 / 访问 | 引用 |
|---|---|---|---|
| curatedMetagenomicData | 物种（MetaPhlAn）、基因家族 / 通路（HUMAnN）、marker 丰度 + 人工整理元数据；**不含代谢物**；R 导出 | Artistic-2.0；Bioconductor | Pasolli E, Truong DT, Malik F, et al. *PLoS Comput Biol* 2016;12(7):e1004977. doi:10.1371/journal.pcbi.1004977；包 doi:10.18129/B9.bioc.curatedMetagenomicData |
| MGnify | ENA 数据自动分析流水线（物种 / 功能 / AMR），API 与 TSV / BIOM | EBI 使用条款 | Richardson L, Allen B, Baldi G, et al. *Nucleic Acids Res* 2022;51(D1):D753–D759（2023 数据库期）. doi:10.1093/nar/gkac1080 |
| GMrepo | 人工整理的人体肠道宏基因组项目与疾病标记物 | 站点今日不可达 | Dai D, Zhu J, Sun C, et al. *Nucleic Acids Res* 2021;50(D1):D777–D784（2022 数据库期）. doi:10.1093/nar/gkab1019；Liu C, Wang X, Zhang Z, et al. *Nucleic Acids Res* 2025;54(D1):D734–D742（2026 数据库期）. doi:10.1093/nar/gkaf1190 |
| MicrobiomeDB | 16S 研究标准化分析 | 站点今日不可达 | Oliveira FS, Brestelli J, Cade S, et al. *Nucleic Acids Res* 2017;46(D1):D684–D691（2018 数据库期）. doi:10.1093/nar/gkx1027 |
| Qiita | AGP / Microsetta、ECAM、Moving Pictures、EMP 的处理表门户 | 需注册账号 | — |
| Enterosignatures | 属水平 → 5 种肠道签名 | Zenodo（记录号未核实） | Frioux C, Ansorge R, Özkurt E, et al. *Cell Host Microbe* 2023;31(7):1111–1125.e6. doi:10.1016/j.chom.2023.05.024 |
| GMWI 2 | 健康指数（工具，不是数据源） | 代码 / 权重 | Chang D, Gupta VK, Hur B, et al. *Nat Commun* 2024;15:7447. doi:10.1038/s41467-024-51651-9 |

## 5. 对本平台示范数据的结论

**已接入**（首页 → Data Source → Example data，一键建会话；每套都有切法脚本与 README）：

| 示范集 | 来源 | 内容 | 文件 |
|---|---|---|---|
| IBD Multi-omics (HMP2) | HMP2/IBDMDB | 106 人（CD 50 / UC 30 / nonIBD 26），每人首个两层都有的访视；578 物种 + 2,000 代谢特征（只有特征 ID） | `sample_data/hmp2-ibd-multi-omics/` |
| Cardiometabolic Multi-omics (MetaCardis) | MetaCardis | 843 人（HC 220 / MMC 239 / UMCC 124 / IHD 260）；729 物种 + 1,212 个**有名字的**血清代谢物（log 值按代谢物平移到非负）+ 临床 | `sample_data/metacardis-cardiometabolic/` |
| CRC Shotgun (Thomas 2019) | Thomas 2019 | 193 例（101 CRC / 92 对照），241 物种 | `sample_data/crc-shotgun/` |

**建议后续采集（按性价比）**：
1. **PRISM**（IBD，宏基因组 + 代谢组）：只需人工从 nature.com 下载 Supplementary Datasets 2 / 4 / 6 与样本表，即可做成第四套多组学示范；
2. **Yachida 2019**（CRC 宏基因组 + 粪便代谢组，日本）：同上，需人工取补充表；
3. **Karlsson 2013**（T2D 宏基因组 + 血清代谢组）：物种表可由 curatedMetagenomicData 导出，代谢表需取 SI；
4. **Zeevi 2015 / Tomofuji 2023**（个性化营养 / 日本三层队列）：补充表入口待核实；
5. **Moving Pictures**（时间序列教学）：按 QIIME 2 教程生成特征表即可，元数据已有直链；
6. curatedMetagenomicData 可批量导出任何研究的物种 + 元数据表，适合补“单组学宏基因组病例-对照”（Jie 2017、Zeller 2014、Feng 2015 等）。

**不建议**：受控访问（IMI DIRECT、DMP、皮肤、MiBioGen 基因型、CHILD）、不公开（Chang 2024）、仅 16S 且无独立数据登录（de Groot 2017）。

## 6. 本次顺带的发现

- 仓库内 Thomas 2019 数据集 README 曾把 DOI 写成 10.1038/s41591-019-0406-6（那是同期 Wirbel et al. 的论文），已更正为 10.1038/s41591-019-0405-7。
- MetaCardis 工作簿的缺失是整块面板缺失：992 名两层都有数据的参与者里 843 人代谢物齐全，入选后任何有名字的代谢物都无缺失。
- 两条流传的条目不存在：“Boktor/Sharon iPOP Nat Microbiol 2024 纵向 IBD 多组学”“Dohlman 2023 IBD 宿主-微生物多组学”（PubMed / Europe PMC / Crossref 均未检索到；Dohlman AB 的工作是癌症真菌组）。

## 7. 常见引用错误更正（均经 Crossref）

| 常见写法 | 实际 |
|---|---|
| Franzosa, *Nature Genetics* 2018 | Franzosa EA et al. *Nat Microbiol* 2018;4(2):293–305（2019 年 2 月刊），doi:10.1038/s41564-018-0306-4 |
| Vich Vila 2018, *Nat Microbiol* | *Sci Transl Med* 2018;10:eaap8914 |
| Vandeputte 2017, *Gut* | *Nature* 2017;551:507–511 |
| Schirmer 2018 宏转录组, *Cell Host Microbe* | *Nat Microbiol* 2018;3:337–346 |
| Blanton 2016, *Nature* | *Science* 2016;351:aad3311 |
| Gacesa 2022 (DMP), *Cell* | *Nature* 2022;604:732–739 |
| Johnson 2019, *Cell* | *Cell Host Microbe* 2019;25:789–802.e5 |
| Bäckhed 2015, *Cell Metabolism* | *Cell Host Microbe* 2015;17:690–703 |
| Azad 2013, *Gastroenterology* | *CMAJ* 2013;185:385–394 |
| Kurilshikov, *Nat Genet* 2017 | *Nat Genet* 2021;53:156–165 |
| Pasolli 2019 cMD, *Cell* | 资源论文为 *PLoS Comput Biol* 2016;12:e1004977 |
| Enterosignatures, van Rossum 2021 | Frioux C et al. *Cell Host Microbe* 2023;31:1111–1125.e6 |
| HMP1 16S 主论文 nature11212 | nature11209（nature11234 为 shotgun 主论文） |
| Falony 2016 aad3588 | aad3503 |
| Thomas 2019 doi:10.1038/s41591-019-0406-6 | doi:10.1038/s41591-019-0405-7（0406-6 是 Wirbel et al.） |
