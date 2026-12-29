# Changelog

本项目遵循语义化版本。首个对外发布从 v0.9.0 开始。

## [Unreleased]

### 修复：“我的数据”只列出账号最早的一百个数据集，之后新建的在分析页上选不到；样例数据验收脚本不再留下会话（2026-12-29）

`GET /sessions` 每页最多返回一百个会话（按创建时间升序，带 `total`），而分析页的数据源选择器与账号页都只读一页：账号里攒到一百个数据集之后，新建的数据集在“我的数据”里永远不出现，
也就无法在分析页上切换过去。无密钥的一次性栈上正好撞上——样例数据验收脚本每跑一次留下十三个 `accept-*` 会话，从不清理，课堂账号攒满一百个后浏览器套件的“切换到另一个数据集”一例
超时（同一提交在托管的全新栈上全部通过）。现在前端按页读完全部会话（`listAllSessions`，两处共用），验收脚本在打印结果后删除自己创建的会话。
回归测试：`frontend/e2e/my_data_paging.spec.ts`（先建一百个会话再建一个带数据的，断言它出现在“我的数据”里并能选中；修复前失败）。

### 修复：直连的通路分析接口在服务器连不上 KEGG 时返回 500；接口检查把这次调用记成“正常”（2026-12-29）

`POST /sessions/{id}/analyze/pathway` 只把服务层的 `ValueError`（分类单元表、没有前景集）转成 400，而 KO→通路表取不到时服务层抛的是带原因与补救办法的
`RuntimeError`，于是逃出路由成为 500——页面上只剩“请求失败”。无网络的容器里重跑分析页接口检查（`scripts/sample_data_endpoint_check.py`，74 例）时，这一次调用
以异常形式回到检查脚本，脚本把“客户端抛异常”（状态记为 -1）落到最后的分支，按返回片段的长度判成了 `ok`：记录里写着 59 例正常，其实 58 例正常、这一例是错误。
现在路由把这类错误同样转成 400 并原样带出那句话；检查脚本把“路由抛出异常”单列为一种失败判定、对任何不是“产出内容”或“带说明的拒绝”的判定以非零退出，
并把这一例的预期写成“联网时产出内容，离线时以点名 KEGG 服务器的说明拒绝”。回归测试：`backend/tests/test_sample_data_refusals.py`
（`test_unreachable_kegg_is_refused_with_the_explanation_not_a_500`，修复前得到 500）。

### 修复：没有 `Visit` 列的数据集上，标记基因模块按示范数据的列分组而报错（2026-12-29）

样例数据验收在上一版上有一例失败（AGP 2018：“对菌群做alpha多样性分析”得不到结果），追下去是两处相连的缺陷。

其一在 `POST /agent/analyze`（一次完成规划与执行）：它构造规划上下文时只放了文件名与文件类型，没有像 `POST /agent/plan` 那样把会话的元数据表交给规划器。于是按实验设计调整计划的规则在这条路径上从不触发，分组列的默认值落到示范数据集的 `Visit`，在元数据没有这一列的会话上被执行器以“元数据列 'Visit' 未找到”拒绝。现在两处一致：规划器拿到元数据表，默认分组列只在该列存在时使用。

其二由此露出，并且界面走的 `POST /agent/plan` 路径同样有：规划器拿到元数据后，在既没有时间列、请求也没有点名分组列的数据集上（CRC 枪击测序表、尿液、Thomas CRC，元数据只有 `Group` 一类列）不再注入任何分组列；而执行器里标记基因、PERMANOVA 等模块的包装函数在没有分组列时写死回退到 `Visit`，模块于是报“Group column 'Visit' not found in metadata. Available columns: ['Group']”。现在执行器在归一化参数时补上这一步：必须分组才能运行的模块（PERMANOVA、两个标记基因模块、火山图、菌群失调指数、OPLS-DA、代谢物类别富集）若步骤没有写分组列，就取会话自己的分组——有时间列取时间列（与规划器的默认规则相同），否则取名字像分组变量的列——并以 `default_group` 记入修正；会话两者都没有时按预览的口吻拒绝该步骤。计划里写了分组列的步骤不受影响；可以不分组运行的模块（α 多样性、PCA/PCoA）不受影响；论文计划、剧本与画布计划里没有缺分组列的此类步骤。

回归测试：`backend/tests/test_analyze_plan_context.py`、`backend/tests/test_executor_default_group.py`；样例数据验收 13 例全部通过（12 例产出结果，1 例如实请求澄清）。

### 修复：肠型模块 PCoA 的解释方差按保留轴自身之和计算（2026-12-29）

`enterotype` 的 `variance_explained_pct` 以保留的两个轴的特征值之和为分母，于是任何正特征值多于两个的表上都报成 100%（示范数据：73.7% 与 26.3%）。现以全部正特征值之和（整个惯性）为分母，`_pcoa` 同时返回这个和。回归测试在 `backend/tests/test_p1_modules.py`（独立重算特征值核对）。由对验收矩阵已完成格的第二次盲读发现（两格被标记，核实为缺陷）。

### 修复：CI 在未装 rpy2 的运行器上收集测试失败；端到端规格有一个未用的导入（2026-12-29）

`b042eae` 新增的 `test_procrustes_vegan.py` 与 `test_sparse_cca_pma.py` 在模块顶层导入 rpy2，部署镜像里有 rpy2，GitHub 的 CI 运行器上没有，于是两次推送的 "Run backend tests" 在收集阶段报 `ModuleNotFoundError`；同一提交的 `workflow_builder_canvas_roundtrip.spec.ts` 导入了未使用的 `Locator` 类型，在 `oxlint --deny-warnings` 下告警。现在两个测试模块以 `pytest.importorskip("rpy2.robjects")` 开头（无 rpy2 时整模块跳过：镜像内模拟无 rpy2，收集成功、2 个模块跳过；镜像内有 rpy2 时 13 例通过、PMA 缺席的 5 例跳过），规格文件去掉了该导入（`oxlint --deny-warnings`：0 告警 0 错误）。不改应用代码。

### 修复：运行时执行与预览相同的缺列拒绝（2026-12-29）

`POST /agent/preview` 对"规范化后仍对不上任何元数据列"的分组 / 受试者 / 时间 / 位点等列参数预言拒绝，但 `/agent/execute` 并不做同样的检查，
于是模块自行容忍缺列：把逐份论文计划重放记录的每一步与预览逐步对比（论文的 `scripts/paper_plan_preview_vs_run.py`）发现，五步被预览拒绝却在运行中
**没有分组地跑完**（zhou2019 计划的 3 步 `group_column: insulin_resistance`、shibl2025 计划的 2 步 `obesity`），结果是另一个问题的答案且无任何提示。
现在执行器在运行每一步之前做同一检查、用同一句话拒绝（`_refuse_unresolved_columns`，不运行模块、不重试），与缺表检查相邻；`test_preview_corrections.py`
新增 2 例（运行拒绝预览所拒绝的且不调用模块；会话有该列时照常运行），`test_repair_loop.py` 与 `test_paper2agent_regression.py` 相应改为"模块未被调用、
错误文案以预览的句子开头"。

### 修复：Sparse CCA 报出大于 1 的"典型相关"，第二成分是伪影（2026-12-29）

第八轮盲审要求给只剩行为测试的 Sparse CCA 补参照测试；写测试时发现 `sparse_cca` 的旧实现最大化标准化后交叉协方差的内积（未白化的单位范数权重），
却把复合得分的内积当作"典型相关"报告——那是方差不为 1 的两个复合得分之间的协方差，60 个样本的模拟上为 1.59（相关系数不可能超过 1）；
去势（deflation）没有按复合得分的方差归一，第二成分报告 -1.59（按定义应不大于第一成分）。现在模块按知识库早已登记的方法（Witten, Tibshirani & Hastie 2009，
PMA 的 `CCA`）用 NumPy 如实重实现：列中心化并按样本标准差缩放；两组典型向量交替做软阈值的梯度更新并归一到单位 L2 范数，阈值由二分法找到，
使 L1 范数不超过 `sparsity * sqrt(p)`（即 PMA 的 penalty，默认 0.3 与 PMA 相同）；一个成分用 PMA 的办法（给两张表各追加一行 `sqrt(d)u`、`-sqrt(d)v`）去势；
成分的"相关"是两个复合得分的 Pearson 相关（PMA 的 `cors`）。结果的 `method`、`engine` 与 `validation` 字段写明它是什么、参照等价测试在哪里跑。
`backend/tests/test_sparse_cca_reference.py`（9 例）固定：无惩罚极限下等于标准化交叉协方差的奇异值分解（逐成分）、L1 界成立且解是交替更新
的不动点、种入的支持集被找回而稠密解铺开、结果自述方法与验证状态；`test_sparse_cca_pma.py`（5 例）在装有 PMA 的环境里要求与 `PMA::CCA`
的典型向量（相差不超过 1e-4）与相关（1e-5）一致——部署镜像不含 PMA，所以该测试在镜像里跳过；PMA 由此加入镜像的可选包
（`docker/install_r_packages.R`），记录见论文仓库。同轮给 Procrustes 补上对参照实现的比较：`test_procrustes_vegan.py`（4 例）把模块自己的置换矩阵
交给 `vegan::protest`，要求 m²、Procrustes 相关与置换 P 全同。

### 修复：重试会删掉会话其实有的协变量；四个模块静默丢弃缺失的协变量；数值分组列的参考水平对不上（2026-12-29）

论文仓库的 `scripts/retry_live.py` 在活栈上植入"参数指向本会话没有的列或水平"的失败来实测那一次重试，发现三处问题：
（1）`_plan_repair` 只看错误文案里有没有点到某个值——模块的错误在点名缺失的协变量之后常把元数据**有**的列也一并列出，
于是 `adjusted_association` 对 `covariates=['Age', 'no_such']` 的报错让重试把 `Age` 也删了；现在只删"被点到且会话确实没有"的成员
（参考水平同理：它是分组列的一个水平时不动）。(2) `multiomics_common.resolve_covariates` 只返回元数据里存在的列，缺失的协变量被
`partial_mantel`、`layer_association`、`integration_strategy`、`knowledge_linked_association` 悄悄丢掉，计划要求的校正没有做，结果里只是
少了一个协变量；现在缺一个就点名拒绝，由重试（带记录）过滤。(3) 执行器把参考水平按字符串对齐到分组列的水平（数值分组列的第一个水平是
`'-21'` 而不是 `-21`），而 `metabolomics_marker` 按原值比较，于是执行器选好的水平模块找不到、重试后再次失败；现在比较按字符串进行。
测试：`test_repair_loop.py` 新增 2 例（错误列出会话有的协变量时保留它；参考水平是列的一个水平时不删），`test_covariate_resolution.py` 2 例。

### 新增：浏览器测试覆盖画布自己的保存与加载路径（2026-12-29）

`e2e/workflow_builder_canvas_roundtrip.spec.ts`：在页面上拖砖、在参数面板键入参数、移动节点，用页面的 Save 保存（A），在新页面上用 Load 载入再保存（B），
比较两次提交的计划与布局逐字节相同；再做一次编辑（改一个参数、移一个节点、加一块砖）后保存（C），要求 C 恰等于 A 加上这次编辑；
可选地（`WF_RT_SESSIONS`）把载入的计划从页面的 Run 按钮在每个会话上运行两次并保留事件流（`WF_RT_OUT`）。画布本身不画连线：画出的计划各步没有依赖，测的就是这一点。

### 修复：失败后的那一次重试只改参考水平或协变量列表（2026-12-29）

执行器在一步因"参数指向本会话没有的列或水平"而失败时，会把点名的参数去掉或过滤后重跑一次。此前可去掉的参数除 `reference_group` 外还有 `case_group`、`site_a`、`site_b`，
而这三者定义的是比较本身：去掉 `case_group`，`dysbiosis_index` 会换一个组作参考分布、差异分析的 case/reference 方向可能反转；去掉 `site_a`/`site_b`，`gbdt_interaction` 会改用按字母排序的前两个位点。
结果是被换掉的问题被当作原问题作答并报告，违背该列表自身注释写下的原则（不改变一步所回答的科学问题）。现在可去掉的只有 `reference_group`（同一比较、换基线），可过滤的只有协变量列表；
case 水平与位点像分组、结局、处理列一样如实失败并点名。`backend/tests/test_repair_loop.py` 新增 2 例（case 水平、两个位点都不重试；两张安全列表即重试的全部范围）。

### 新增：确认之前显示执行器将对计划做的更正与拒绝（2026-12-29）

此前只有剧本实例化在卡片上显示列解析（"Column resolution: `group` → `Group`"）；自然语言计划和论文计划的更正由执行器在运行时做出，只写进事件流（`param_corrections`、`param_repairs`），
界面上看不到。现在 `POST /api/v1/agent/preview` 对一份计划逐步走 `/agent/execute` 的数据接线、参数规范化和缺表检查，在第一个模块之前停下（不运行、不写入）：每一步返回将要做的更正
（参数、原值、新值、方式）和它在本会话上将被拒绝的原因（缺某一层表；规范化后仍对不上任何元数据列的分组 / 受试者 / 时间列）。Agent 页在每份自然语言计划与论文计划的卡片上显示这一块
（`data-testid="correction-preview"`），运行中实际发生的更正与修复显示在结果上方（`run-corrections`）。模块内部失败后的至多一次修复无法预知，运行时记录。后端 5 例（预览与真实运行的更正逐项相同；
预览不运行任何模块、不留状态；缺表、缺列、未知模块三种拒绝；无元数据时不预测；端点经鉴权与会话归属检查，并加入 `test_session_access_guard.py` 的归属清单），浏览器 1 例固定卡片的文字。

### 新增：论文计划写明读它的模型与当时的注册表（2026-12-29）

paper-to-plan 的每份计划都带着 `built_with`：新读的计划记录模型名、服务商、日期和本部署注册表的模块数；已保存的计划记录保存日期、
当时记下的模型（手写的映射或未记录模型的计划为空）、完整的原因说明，以及**现在**注册表的模块数（保存时的注册表不重建）。Agent 页在计划
卡片上把这一行显示出来，已保存的计划还会写明"保存之后新增的模块不在计划里"。此前卡片的"Saved plan"只给日期，用户看不出一份计划比注册表旧多少。
`backend/tests/test_known_papers.py::TestBuiltWith` 4 例固定两种情况；`test_paper2agent_regression.py` 照常回放全部已保存计划。

### 修复：浏览器回归套件在一次没有发出请求的点击后等满十分钟（2026-12-29）

`e2e/modules.spec.ts` 的 `runModule` 点击后等的是**响应**；一次点击落在页面正要重绘的按钮上时，点击完成、请求没有发出，测试就等到超时
（2026-12-29 在 a4de855 上的一次证据运行里，Sparse CCA 一格等了 600 s，后端没有收到请求，单独重跑 1.9 min 通过，其后 24 例没有运行）。
现在等的是**请求**：20 s 内没有请求就再点一次（最多三次，日志记下），请求发出后才用该模块的完整预算等响应，所以慢模块不会被重复提交。

### 修复：两个模块的零假设校准只在论文里披露，结果页不说（2026-12-28）

平台的零假设模拟（`docs/validation/null_calibration.md`）早已发现：`differential_prevalence` 的逐特征值是 Jeffreys 先验下 beta-binomial 的
后验尾概率，在 0.05 处校准（零假设下 4.9% 低于 0.05）但整体分布不均匀（KS D = 0.10）；`metabolite_class_enrichment` 的超几何检验在特征很少时
是保守的（零假设下 2.0% 的类别 P 值低于 0.05，名义 5%）。两个模块都是已发表的原方法，不是近似，所以"引擎提示"从不为它们出现，用户在结果页
看不到任何说明。现在三处都写明：结果的 `statistics.calibration_note`（界面上的 `EngineNotice` 以同样的琥珀色提示显示，新增 `data-testid="calibration-note"`）、
注册表的约束（Workflow Builder 的模块面板可见）、方法库的 caution（`method_db.yaml`，并为 `differential_prevalence` 补了此前缺失的条目）。
`backend/tests/test_null_calibration_disclosure.py` 4 例固定这三处，数字与校准记录一致。

### 修复：SPIEC-EASI 的 Python 实现返回完全图，且在大样本上超时（2026-12-28）

矩阵把 `spiec_easi` 的每一格都记为“完成”，逐条读结果才发现它返回的是**完全图**：牙龈队列 45 个属 990 条可能的边全部选出，
MetaCardis（方差最大的 60 个物种）1770 条全部选出，而且边上的偏相关全为 0；MetaCardis 一格耗时 890 s，紧贴 15 分钟上限。修复后同一张表选出 39 条边、69 s。对照 SpiecEasi 与 pulsar 的源码
（`spiec-easi.R`、`SparseICov.R`、`mcPulsarSelect.R`）逐项核对后重写了 Python 实现（镜像里没有 SpiecEasi 包，这是每次运行用的引擎）：

- **StARS 的选点规则写错了。** 原来选“平均选中概率最大”的 λ，那正是路径最稠密的一端。现在是 pulsar/huge 的规则：每条边的选中频率 θ，
  不稳定度 = 4·Σθ(1−θ)/(p(p−1))，沿路径取累计最大值，选不稳定度首次达到阈值之前最稠密的 λ，再在全表上重拟合
- **λ 路径的尺度不对。** 原来按 sklearn 的 λ_max 又除了 2n，路径从未到达空图；现在是 SpiecEasi 的 λ_max = |cor| 的最大非对角元，
  对数等距到 λ_max·lambda_min_ratio，Lasso 的 alpha 直接等于 glmnet 的 lambda
- **其余步骤对齐参考实现**：clr(x+1)（原为 0.5 伪计数）；子样大小 10√n（n>144）否则 0.8n（原为 0.8n）；邻域系数按 OR 规则对称化
  （原全表重拟合用 AND）；偏相关用回归恒等式 sign(b_ij)·√(b_ij·b_ji)（原公式因对角元为 0 而全零）
- **耗时。** 每个节点一次热启动的 `lasso_path` 代替每个 λ 一次冷启动拟合（两者的解相同，有测试）；牙龈队列 330 s → 27 s，
  MetaCardis 890 s → 69 s
- **默认值**：`nlambda` 100 → 40（SpiecEasi 为 20；20 个点时牙龈队列的越界点落在前两个 λ 之间，选出空图，40 个点选出 12 条边），
  `lambda_min_ratio` 0.01 → 0.001（SpiecEasi 的默认），新增 `stars_threshold`（默认 0.05，即 spiec.easi 传给 pulsar 的值；pulsar 与 huge 推荐 0.1，
  也就是 StARS 论文的 β=0.05）与 `subsample_ratio`。相对丰度表在结果里收到“需要计数表”的提示；选中路径最稀疏点而网络为空时提示调阈值。
  R 引擎路径（镜像里不可用）同步把 `thresh` 传给 pulsar
- **graphical lasso 的失败不再伪装成空图**：子样拟合失败（含不收敛）的 λ 不会被选中，全表重拟合失败则报错

`backend/tests/test_spiec_easi_stars.py` 11 例：选点公式、不稳定度公式、子样规则、默认值、路径与冷拟合一致、植入边找回且网络稀疏
（6 条强植入边全部找回、精确率 ≥ 0.8、边数 ≤ 可能边数的一半）、失败报告、相对丰度提示、执行器传参。

### 修复：两处“看似完成”（2026-12-28）

- **数值尺度的披露。** MetaCardis 的血清代谢物是 log 值（按代谢物平移到非负），校验器此前对它一字不发，Bray-Curtis、加权 UniFrac 这类
  以丰度为输入的距离会把这些值当丰度算，结果取决于每个特征的缩放。现在校验器对“既不是计数也不是比例”的表给出警告（样本合计的范围、
  建议对变换后的强度用 Euclidean 或 Aitchison 距离）；百分数表各行合计为常数、对 Bray-Curtis 尺度不变，不提示。
- **报告润色的数字护栏。** 大语言模型润色论文章节时被要求“保留每个数字”，此前只靠提示词；现在程序比对规则草稿与润色稿的数字集合，
  草稿里的任一数字在润色稿中缺失或被改动，就保留规则草稿。

### 修复：线性代数线程超订让两格矩阵超时（2026-12-28）

矩阵在 MetaCardis（843 样本 × 729 物种 / 1,212 代谢物）上的 `sparse_cca` 与 `rda` 两格超过 15 分钟上限。剖析后原因不在算法：
NumPy 的 OpenBLAS 默认在每个进程里按核数开线程，四个矩阵容器同时在 16 核机器上运行，每次 SVD 从 0.18 s 变成 4 s。
同一台机器、同一份代码、线程限为 4 时全谱 SVD 0.18 s，`svds` 0.01 s。

- 部署：Compose 为后端与 worker 各设 `OPENBLAS_NUM_THREADS` / `OMP_NUM_THREADS` / `MKL_NUM_THREADS`，默认 4，
  `.env` 里以 `M2B_BLAS_THREADS` 调整（README 配置表有说明）；镜像本身也带同样的默认值
- 矩阵驱动：每格子进程的 BLAS 线程按 `M2B_BLAS_THREADS`（默认 4）设定
- `rda` 的置换检验顺带去掉每次置换的 QR：帽子矩阵只算一次，置换后的 H[i, j] = H[idx[i], idx[j]]，
  统计量逐位置相同（199 次置换最大差 2 × 10⁻¹⁶），每次置换只剩一次 gather 与 O(n²) 求和；`n_permutations: 0` 时返回
  无 p 值而不是 NaN

### 修复：公开示范数据的全量复检暴露的五处缺陷（2026-12-28）

把 9 套示范数据 × 80 个模块逐格跑过生产执行器（结果见 `docs/validation/sample_data_modules/`），进程零崩溃，但逐条读拒绝说明时发现
下面的缺陷。没有一处是样本数据“特殊”造成的，用户自己的数据同样会撞上。

- **`cross_site_permanova` 的模型 R² 少算 1/n。** 位点的解释力（cumulative R²）应为“模型平方和 / 总平方和”，代码却减去了
  “总平方和 / n”（把截距的平方和错当成这个数；对双中心化后的距离矩阵截距平方和为 0）。16 个样本的位点少报 0.0625。顺带修正三处与
  adonis2 不一致的地方：残差自由度按模型的秩计（共线的特征不再占掉自由度）；饱和模型里的项此前报出最小的 p 值（置换 F 与 NaN 比较恒为假），
  现在没有 F 也没有 p；累积模型此前在特征数 ≥ 样本数时除以零残差自由度崩溃（HMP2 一个 16 样本的位点），现在限定最多 n − 3 项并在结果里说明。
  置换方案改为 adonis2 的做法：对响应的样本标签做一组置换（距离矩阵的行列同时置换），所有项对全模型的残差检验。**新增等价测试**：
  同一组置换矩阵分别交给本实现与镜像里的 `vegan::adonis2(by = "terms")`，要求 R²、F、残差自由度、p 逐项相同。单特征筛选改为
  一次矩阵运算：106 个样本、6 个位点各 200 个特征、999 次置换的全流程 0.2 s（旧实现按单特征耗时外推约 270 s），261 个样本时
  单特征调用由 27 s 降到 0.4 s。另修一处：特征 ID 为整数时累积模型选列失败（KeyError）。结果里写明特征筛选是逐特征的
  PERMANOVA、p < 阈值、不做多重校正。注册表把它记为 reimplementation（vegan::adonis2，NumPy 实现）。
- **mixOmics 在近零方差特征上直接报错。** `diablo` 与 `spls`（R 引擎）在 HMP2 与 MetaCardis 的代谢表上失败：“There are features with
  zero variance in block …”（稀疏特征在某个训练折内恒为常数）。现在拟合前显式调用 `mixOmics::nearZeroVar` 移除这些特征（名称随结果返回，
  载荷补零对齐原表），报告中写明移除了哪些。
- **`rarefaction` 把百分数表当计数表。** 三套公开切片的物种表是相对丰度（百分数），模块答“Max depth too small (5)”——没有人能据此行动。
  现在：样本合计接近 1 的比例表走伪计数路径并在 `statistics.input_scale` 里说明；整数表按上传的计数运行；其余非整数表（如百分数）拒绝并说明
  需要计数表、或跳过稀释。
- **端到端测试的慢模块预算。** Sparse CCA 一例在机器有负载时超过 240 s 的统一预算（GitHub 的 x86 runner 上通过）；该例单独给 600 s。

`backend/tests/test_public_demo_fixes.py` 13 例覆盖以上各点（含与 vegan 的等价测试，无 R 的环境跳过；稀释曲线 3 例、数值尺度 2 例）。

### 新增：三套公开标志性研究的一键示范数据（2026-12-28）

Upload 页与 Agent 页的示范数据此前只有 Huang mBio 2021 一项研究的四个切法。现在另有三套来自公开研究的切片，每套都由可复现的脚本
从完整集合切出，README 写明切法、字段与已知限制：

- **IBD Multi-omics (HMP2)**：HMP2 / IBDMDB（Lloyd-Price 2019，CC BY 4.0）。106 名受试者（CD 50 / UC 30 / nonIBD 26），每人取第一个
  同时有宏基因组与代谢组样本的访视；578 个 MetaPhlAn 物种 + 2,000 个代谢特征（只有特征 ID）。`sample_data/collections/hmp2_ibdmdb_2019/prepare_demo.py`
- **Cardiometabolic Multi-omics (MetaCardis)**：MetaCardis（Fromentin 2022，CC BY 4.0），取自论文补充表 9 / 10 / 12。843 名参与者
  （HC 220 / MMC 239 / UMCC 124 / IHD 260）；729 个物种 + 1,212 个**有化合物名的**血清代谢物（上游为 log 值，按代谢物平移到非负，
  以满足平台“丰度非负”的校验）。`sample_data/collections/metacardis_2022/prepare_demo.py`
- **CRC Shotgun (Thomas 2019)**：193 例（101 CRC / 92 对照）× 241 个物种，表取自 Zenodo 11397775（CC-zero）
- MCP 的 `load_demo_dataset` 同样接受这三套；验收脚本、模块矩阵与后端镜像同步纳入
- 综述 [docs/public_multiomics_datasets.md](docs/public_multiomics_datasets.md)：菌群领域公开多组学数据的盘点（IBD、其他疾病、人群 / 纵向 /
  婴幼儿 / 非肠道、整理型资源），82 个 DOI 逐条核实，附常见误引更正

**数据诚信更正**

- 多部位示范里两个 `*_urin` 代谢组 CSV 的样本 ID 全是唾液样本（上游打包错误，此前只在 README 披露）。停止分发这两个文件，
  避免用户把唾液代谢组当尿液代谢组解释；示范数据说明、验收脚本、模块矩阵、MCP、镜像与端到端测试同步更新
- Thomas 2019 集合的 README 把 DOI 写成了同期 Wirbel et al. 的论文（10.1038/s41591-019-0406-6），更正为 10.1038/s41591-019-0405-7

### 修复：三个模块的随机性未播种（2026-12-28）

为论文核对“引擎可复现”这一表述时，审计了 services 与 agent 里每一处随机数调用：其余调用都带种子（sklearn 估计器、t-SNE、UMAP、
置换检验的 Generator），只有三处走 NumPy 的全局发生器——

- `sparse_cca` 的置换检验（`np.random.permutation`）与 SVD 失败时的随机起点：两次运行 P 值不同
- `rda_analysis` 的置换检验：同上
- `rgcca` 的 Python 实现每个成分的随机起点向量：两次运行载荷不同

现在三处都用带种子的 `Generator`（`random_state` 参数，默认 42）。`test_deterministic.py` 新增 4 例：三个模块各跑两次逐位相同，
以及一条源码级检查——services/agent 里不得再出现 `np.random.permutation` / `randn` / `rand` 等全局发生器调用（在修复前的代码上 4 例全部失败）。
配对检验的拒绝说明此前出现两个连续句点（“…first.. This table merges…”），已更正。

### 修复：执行流里含 NaN 的事件被页面丢弃；PCA 未播种使结果不可复现（2026-12-28）

为论文补“保存的工作流与原计划等价”的证据时发现（`scripts/workflow_builder_equivalence.py`，同一计划跑两次 + 保存读回再跑）：

- **SSE 事件含 `NaN` 时被浏览器静默丢弃。** `permanova_strata` 的方差表在残差行留下空值，`json.dumps` 把它写成裸 `NaN`，
  页面的 `JSON.parse` 拒绝该帧并按“解析失败忽略”处理——这一步在界面上永远不完成，统计与图都不出现。现在执行流的每一帧都经过
  `sanitize_json`，非有限数以 `null` 输出；往返检查按浏览器的方式严格解析（9 个剧本 0 帧不可解析）
- **PCA 未播种。** sklearn 对宽表少主成分的输入会选随机化 SVD，起取向量来自未播种的随机数发生器：同一份数据两次运行，
  Procrustes 的 m² 在小数第 9 位不同。9 处 `PCA(...)` 调用全部加上 `random_state`；新增源码级测试防止再出现未播种的 PCA
- 修复后 9 个剧本 × 3 次执行：计划与布局经保存读回逐位相同，每步结果与统计量在引擎重复与往返之间均逐位相同
- 测试：新增 `test_sse_json.py`（5 例）、`test_deterministic.py` 增加 2 例

### 修复：多用户部署下的三处访问控制缺口（2026-12-28）

全面巡检时发现，平台的多用户体系有三处没有闭环：会话按用户隔离，但工作流模板、Agent 接口和 MCP 接口绕开了同一套规则。

- **MCP 接口（`/mcp`）此前没有任何鉴权。** 它不在 `/api/` 下，登录闸门管不到它；nginx 又把它对外代理；服务器内部用自签的管理员令牌去调 REST 接口。
  任何能访问站点的人无需登录就能列出所有用户的会话、读取文件、运行分析、上传文件。现在 MCP 请求必须带
  `Authorization: Bearer <token>`：用户自己的登录令牌（工具以该用户身份运行，只能看到自己的会话），或部署者在
  `docker/.env` 里设置的 `MCP_ACCESS_TOKEN`（管理员身份，只适合教师自己的客户端）。没有令牌的请求返回 401 并说明怎么获取。
  Account 页新增 **Access token** 一栏（显示 / 复制）。未开启登录的部署行为不变
- **保存的工作流没有归属。** 表里没有 `user_id`，名称全局唯一：任何登录用户都能看到、按同名覆盖、删除别人的工作流。
  现在每个工作流属于保存它的账户（名称按账户唯一），其他账户看不到；此前保存的工作流成为共享模板，所有登录用户可见，只有管理员能删除；
  Load 菜单里共享模板标注 (shared)。老数据库在启动时自动迁移（表重建，原有行保留）
- **Agent 接口按请求体里的 `session_id` 越权。** 登录闸门只检查 `/sessions/{id}/…` 形式的路径，而 `/agent/plan`、`/agent/analyze`、
  `/agent/execute`、`/agent/recommend` 和剧本实例化接收的是请求体里的会话 id，不检查归属：任何登录用户（访客也可以）只要知道会话 id，
  就能在别人的私有会话上规划和运行分析。现在这些接口执行与会话路径相同的规则——他人的会话 403，访客 401
- 测试：新增 `test_mcp_server_auth.py`（11 例）、`test_session_access_guard.py`（5 例），`test_api_workflows.py` 增加归属与迁移测试（7 例）；
  端到端新增 Workflow Builder（保存、列出、另一账户不可见）与 MCP 访问两个用例，CI 运行
- 巡检脚本与现状对齐：`pipeline_smoke.py` 把通路富集（需要 KO 表）和来源追踪（需要 source / sink 列）的正确拒绝改为期望 400，
  此前它们被记为失败；`agent_functional_check.py` 不再写死 66 个模块，未配置 LLM 时把只有 LLM 才能完成的一项记为跳过；
  两个巡检脚本可用环境变量 `M2B_BASE_URL` 指向别的部署

### 精简：删掉没有调用方的代码，合并重复实现（2026-12-27）

把整个产品代码过了一遍（ruff、vulture、重复函数扫描），每一条候选都在全树——测试、脚本、文档、未跟踪目录、按字符串分发的调用——里确认没有引用之后才动手。
净删约 4,500 行，用户可见的行为没有变化；过程中发现并修掉两个真缺陷。

**后端（99 个文件，−2,217 行；产品代码 −1,805 行，测试 −412 行）**

- 删除没有任何调用方的代码：整个 `utils/session_manager.py`（224 行，两个路由文件只是导入了一个从不使用的实例）；
  `data_parser` 的 BIOM / mothur / 2bRAD 专用解析入口与中间结果读写；`data_processor` 里从未被调用的 6 个过滤与归一化函数；
  `data_validator` 的 `ValidationError` 与 3 个校验函数；`plotly_generator` 的 6 个绘图函数；`analysis_engine` 的分页特征表与 ANOVA；
  `r_analysis` 的通用脚本执行器与两个 legacy 入口；Agent 侧的 `_topological_sort`、`build_paper_from_history`、`_significance_badge`、
  `find_taxa_by_disease`、MCP 客户端无人调用的 `list_remote_tools` 及其缓存等，共 50 余个函数。其中一部分只剩自己的测试在用，测试一并删除
- 11 个模块各自复制的 `_sanitize_json`（每个约 20 行）改为共用 `multiomics_common.sanitize_json`；`api/routes/strain.py` 里复制的
  Celery 任务状态查询改为从 `analysis.py` 导入
- 清掉未使用的导入、被后导入遮蔽的导入、未使用的局部变量和空的 f 字符串；`analysis_engine.run_o2pls_analysis` 返回之后两行不可达的残留删除
- **有意的行为差别**：共用的 `sanitize_json` 比被替换的私有副本更严格——NaN / Inf 变为 `null`（以前原样留在结果里），字典键转为字符串，
  集合转为列表，pandas 时间戳转为 ISO 字符串

**修复：多部位纵向分析的“按时间 PERMANOVA”一直是空的。** `run_multisite_temporal` 用了没有导入的 `skbio_permanova`，
`NameError` 又被 `except: pass` 吞掉，结果里的 `permanova_time` 永远不存在。现在正常返回，失败会写日志；补了回归断言。

**前端（净删约 2,300 行；构建产物 11.1 MB → 6.5 MB，gzip 3.3 MB → 1.9 MB）**

- 删除 11 个从入口不可达的文件：被 Microbiome 页取代的 `pages/AnalysisSpecies.tsx`（1,069 行）、三个没有任何页面使用的“共享”组件
  （ParameterPanel / ResultPanel / UploadZone）、五个从未被引用的 UI 组件（collapsible / separator / table / textarea / toast）、
  `hooks/useUpload.ts`、`utils/formatters.ts`
- 删除从未被调用的 `useAnalysisHistory` / `useAnalysisPolling` / `usePagedResults` 和三个未使用的类型；
  `package.json` 里从未被导入的 `@radix-ui/react-alert-dialog`、`react-separator`、`react-toast` 移出
- 42 个形状相同的分析 API 包装函数（POST 后取 `response.data`，其中 21 个多一句控制台提示）合并为一个 `postAnalysis` 助手：
  参数类型与接口路径逐一核对不变；失败时的控制台提示现在 42 个都有
- 三个页面各复制一份的 `ParameterItem` 合并为一个共享组件
- **plotly.js 此前被打包了两份**：图表用的 `react-plotly.js` 加载 `dist/plotly`，图片导出另外加载 `dist/plotly.min.js`。
  导出改为加载同一份。浏览器实测 PNG / SVG / PDF 导出正常，并新增一条端到端用例守住它
- `downloadPDF` 只是把调用转给 `downloadFigurePdf`，还带着一个没人用的参数和一处不起作用的动态 import；删除，按钮直接调用后者

**测试**：后端 1,776 例（有 R：1,774 通过、2 跳过；屏蔽 R：1,743 通过、33 跳过）。端到端 69 例。

**有意保留**（有用或动它风险大于收益）：`api/routes/analysis.py` 里取值后未用的 `groups` / `df`——`get_dataframe` 的调用本身负责返回 404；
各处“只为探测 R 包是否可用”的导入；`agent_engine` 的 `_interp_*` / `_write_*` 族按名字动态分发，扫描工具看不到调用方但都在用；
`feature_requests.update_requirement_pool`（手工维护需求池的工具）；两个路由文件里相近但不同的处理函数没有合并。

**没有检查**：`scripts/`、`backend/scripts/` 里的科研与一次性脚本（手工运行的记录，不按死代码处理）；函数参数里“调用方从不传别的值”的选项；
R 代码路径的行为只靠既有的测试覆盖。

## [v0.9.0] - 2026-12-27

首个公开测试发布（public beta）。

### 平台

- 56 个注册分析模块：预处理、单组学、差异丰度、多组学整合、可视化
- 三条工作流获取路径：自然语言规划（LLM）、paper2agent（论文 PDF → 分析计划）、
  研究类型剧本（playbooks，5 个模板：纵向多组学 / 16S 病例-对照 / 宏基因组病例-对照 /
  代谢组病例-对照 / 配对干预 16S）
- 确定性参数归一化层：列名捕捉、参考/比较水平映射、数据层路由、矩阵方向校正
- 诚实失败执行语义：失败步骤显式报告原因、级联跳过、报告仍生成并披露
- 多用户体系：登录鉴权、每用户存储配额、可选课堂账号与 nginx 共享口令门
- LLM 可选：无 API key 时规则引擎 + 模板解读降级，核心分析不依赖 LLM

### 交付

- 预构建双架构镜像（amd64/arm64）发布至 GHCR，`install.sh` 一键安装/升级
- 离线安装包（气隙环境）与标志性研究样例库（HMP2/AGP/EMP/Thomas CRC 等 6 项）

### 质量

- 529 项后端测试 + 35 项计划回归测试 + 浏览器端 E2E
- 四篇标志性论文的 plan-from-paper 真实世界验证；剧本 × 数据集矩阵边界验证

---

以下为 2026-11-28 打出 v0.9.0 标签之后、正式发布之前的修正与改进（新的在前）。当时 arm64 后端镜像在 CI 里构建失败，这个版本实际上到 2026-12-27 才发布出来。

### 置换检验结果可复现：skbio 的统计量逐位一致（2026-12-27）

同一份数据、同一个种子，QC 模块的批次 PERMANOVA 一次报 p = 0.010、一次报 p = 0.020。CI 的无 R runner 上 `test_omics_qc::test_deterministic`
时过时不过，就是它。起初按“末位浮点噪声”处理——比较时加相对容差 10⁻⁹——之后屏蔽 R 重复 7 次仍失败 5 次：差异大到一次置换的计数。

- **根因**：skbio（0.7.4）在 PERMANOVA / Mantel / PERMDISP 里用 numba 的 `prange` 跨 OpenMP 线程归约统计量，哪一段先加取决于线程调度。
  同一个距离矩阵两次调用，pseudo-F 一个是 18.811494848435096、一个是 18.811494848435103。F 的末位一变，某个“与观测分组只差组顺序”的置换
  是否仍算“不小于观测值”就随之翻转，99 次置换里的计数在 0 与 1 之间变。**发布镜像里同样如此**：加载了 R 也一样（12 次调用出现两种 F、两种 p）。
  此前认为“有 R 时结果逐位一致”是错的，测试通过只是运气
- **修复**：新增 `services/deterministic.py` 的 `one_openmp_thread()`——用 `threadpoolctl` 把当前线程的 OpenMP 线程数限为 1，退出即恢复
  （进入与退出约 1 毫秒）。平台调用 skbio 置换检验的 5 处全部改在它里面运行：`omics_qc`、`layer_association`、`permanova_strata` 的 skbio 回退、
  `multisite_analysis`（4 处）、`cross_omics.mantel_test`。修复后三种环境（屏蔽 R；屏蔽 R 且 `OMP_NUM_THREADS=1`；有 R）各 12 次调用全部一致。
  单线程没有可测的代价：1000 个样本、999 次置换的 PERMANOVA 单线程 0.33 秒、12 线程 0.39 秒
- `multiomics_common.permutation_pvalue`（平台自己的置换 p 值）：与观测值相差在归约噪声以内（相对 10⁻¹²）的零分布统计量按平局计入，
  不再取决于求和顺序；超出这个范围的差异照常不计入
- `permanova_strata`（R 的 `adonis2` 与 skbio 回退两条路径）和多部位 PERMANOVA（`run_multisite_permanova`、`run_multisite_temporal`）
  此前根本没有设种子，每次运行的 p 值都不同。现在默认 `seed=42`，可传参覆盖
- `threadpoolctl` 写入 `requirements.txt`（它本来就随 scikit-learn 安装，平台现在直接调用它）
- 测试：新增 `test_deterministic.py` 12 例——统计量 10 次重复逐位相同、线程数在退出后恢复、5 处 skbio 调用都发生在单线程上下文里、
  三处设种子后两次运行一致、平局计入而真实差异不计入。把修复关掉再跑，同样的 10 次调用出现 3 种 (R², p)：回归测试抓得住。
  另新增 `test_same_result.py` 6 例；各模块“同一种子结果相同”的用例统一改用共享的 `tests/same_result.py::assert_same_result`
  （结构、键序、标签、计数精确相等，浮点相对 10⁻⁹；`test_layer_association` 里原有的同名助手移到这里）

**验证**：屏蔽 `rpy2`（复现 CI runner 的环境）把涉及这些模块的 38 个测试文件整文件重复跑 8 遍——每遍 885 通过、29 跳过、0 失败
（修复前 `test_omics_qc::test_deterministic` 7 遍里失败 5 遍）；同一环境下全量 1828 例——1795 通过、33 跳过；有 R 的镜像里按 README 的命令
全量——1826 通过、2 跳过。推送后 GitHub Actions 上 `CI`（无 R 的 runner：1795 通过、33 跳过）与 `E2E (live stack)` 均通过。

### 离线安装修复：按包内说明装不起来（2026-12-27）

照离线包 README 的 `./install.sh --offline` 安装，脚本在 `.env` 里留下 `M2B_VERSION=latest`，而包里的镜像只带 `v0.9.0` 标签：
Compose 去找 `:latest`——离线机器上拉取失败，联网机器上则悄悄下载 `latest` 而不是用包里的版本。这条路径此前没有端到端测过。

- `install.sh --offline`：版本取自包目录名（`meta2banalyst-offline-vX.Y.Z`），显式 `--version` 仍优先；启动前检查 Compose 解析出的每个镜像
  都已在本地，缺哪个就列出缺的和已导入的；以 `--pull never` 启动
- `Release` 工作流新增 `offline-install-check`：在一台全新的 amd64 runner 上（不是打包的那台）从 Release 下载本次的分卷、合并、`docker load`，
  再让 `docker compose up` 无法拉取的前提下运行 `./install.sh --offline`，直到 `/health` 返回 healthy
- README、QUICKSTART 与内网部署说明补上离线安装的具体步骤（下载全部分卷、`cat` 合并、`tar xzf`、`docker load`、`./install.sh --offline`）

**验证**：本机模拟离线环境（把 `docker compose up` 一律改成 `--pull never`，本机只有带 `v0.9.0` 标签的镜像）——修复前
`No such image: ghcr.io/huangshilab/meta2banalyst-backend:latest`；修复后照包内说明安装成功，`.env` 为 `M2B_VERSION=v0.9.0`，
`/health` 返回 healthy；重跑保留已有的 `.env`；要求一个没有导入的版本时列出缺少的镜像与已导入的镜像后退出。

### 发布流水线收尾与文档（2026-12-27）

- `Release` 工作流：离线镜像包超过 GitHub 单个附件 2 GiB 的上限（后端镜像压缩后约 2.7 GiB），v0.9.0 的首次发布在最后一步失败——镜像已发布，
  Release 草稿缺离线包。现在把离线包切成 1.5 GiB 的分卷上传，并附重组与导入说明
- `.env.example` 作为附件上传时会被 GitHub 改名为 `default.env.example`，改以 `env.example` 附上（离线包里仍是带点的原名）
- 新增 `workflow_dispatch` 的 `tag` 输入：在 main 上运行并指定 tag，即可用当前版本的工作流为已存在的 tag 发布或补完，
  不必移动 tag（`gh workflow run release.yml --ref main -f tag=vX.Y.Z`）
- 为已有 tag 重新发布时，创建 Release 的 action 会沿用已有的 Release、只替换附件，旧正文和旧附件都留着（v0.9.0 补完时正文里还是
  没有分卷说明的旧措辞，并多出一个被改名的 `default.env.example`）。新增一步把正文更新为本次的发布说明、删除不在清单里的旧附件；
  正文必须连同 `tag_name` 一起提交——不带它时 GitHub 会把草稿的标签重置成 `untagged-…` 占位符
- `install.sh`：生成的 `.env`（含 `AUTH_SECRET` 与可选的 API 密钥）权限改为仅本用户可读写
- 文档：README、QUICKSTART 与内网部署说明改为以预构建镜像的一键安装为首选方式（v0.9.0 镜像已发布，linux/amd64 与 linux/arm64），
  FAQ 增补拉取失败的排查
- 构建缓存命中时（同一提交再次发布）整个发布 14 分钟，其中 12 分钟是把 amd64 镜像打包上传；缓存没有命中时后端镜像 amd64 约 32 分钟、
  arm64 约 36–40 分钟

**验证**：按 README 的命令在本机以隔离的 Compose 项目实际安装 v0.9.0——含 2.7 GB 下载在内 5 分钟启动完成，重跑同一条命令即升级
（保留 `.env`，20 秒）；预构建栈上端到端 68 例全部通过；在后端镜像里（只挂入仓库的测试目录）跑后端全量 1810 例——
1808 通过、2 跳过。Release 草稿 `v0.9.0` 含离线包两卷（1.46 GiB + 1.25 GiB）与部署文件；为已有 Release 重新发布（第三次运行）全部步骤通过，
包括把 Release 收敛到本次的正文与附件清单。

### CI 与端到端工作流恢复通过（2026-12-26）

GitHub Actions 上 `CI` 自 12 月 14 日起、`E2E (live stack)` 自 12 月 19 日起每次推送都失败，而本地验证一直是绿的：本地在带 R 的镜像里
跑测试，CI 的 backend job 却在没有 R 的普通 runner 上直接跑 pytest；端到端另有三处问题。它们都不代表平台缺陷，只有 Songbird 那一条是
（见下一节，已修）。

- `E2E / 41-module regression`：CI 每次从零构建镜像，比本机更早撞上 scikit-learn 1.10——`POST /analyze/songbird` 返回 500。随适配层修复
- `E2E / paper2agent`：完整链路用例靠一段短文本探测“是否配置了 LLM”，但后端先检查文本长度再检查 LLM，探测于是在任何环境都回答
  “已配置”，CI 里真的去跑这条链路，5 分钟 × 3 次超时后失败（一次运行 54 分钟，其中 15 分钟耗在这里）。改为由上传后的回答决定：
  错误气泡写着 *LLM is not configured* 才跳过，其他错误照常失败；判据限定在错误气泡上，因为已保存计划的卡片也会提到 LLM 未配置，
  而那一种是可以继续执行的。在一个不带密钥的一次性栈上核对了两条路径：跳过路径 2 秒结束；非跳过路径拦截计划响应、执行走真实后端，
  从 *Confirm & Run* 到完成
- `CI / backend`：无 R 的 runner 上 2 个测试失败。经执行器跑 `spls` 的用例需要 R `mixOmics`（sPLS 没有近似实现），却没像同目录的引擎
  测试那样加 `needs_mixomics`——补上标记，并新增“没有 mixOmics 时”的用例（DIABLO / MOFA 以披露的近似完成，sPLS 一步失败并说明原因）；
  ALDEx2 “需要原始计数表”的用例在模块先检查 R 的顺序下走不到表检查——没有 R ALDEx2 时跳过
- `layer_association` 的两个“同一种子结果相同”用例要求浮点逐位相等，屏蔽 R 后重复 3 次每次都有失败——当时归因于“BLAS 多线程时求和顺序不同”
  并把比较改为结构相同、浮点在相对容差 10⁻⁹ 内相等。这个归因是错的：噪声来自 skbio 的 OpenMP 归约，容差也盖不住它翻转置换计数的那一部分，
  见上文“置换检验结果可复现”一节
- 用屏蔽 `rpy2` 的方式在本机镜像里复现了 runner 的环境：全量 1777 通过、33 跳过、0 失败（修复前 2 失败）

**验证**：有 R 的镜像里按 README 的命令 1810 例——1808 通过、2 跳过；工作流注释按现在的机制更正。

### 全新构建复核：按 README 的命令清空缓存重建镜像（2026-12-26）

此前所有验证用的镜像建于 2026-11-25，而 `requirements.txt` 不设上界，镜像装的是构建当天的最新版。这次清空构建缓存、按 README 的命令重建，
并在新镜像里不补装任何包跑全部测试。

**依赖**

- 新镜像解析到 scikit-learn 1.10.0（旧镜像 1.9.1），代码在它上面跑不起来：库在 1.8 把 `MDS(dissimilarity="precomputed")` 改名为 `metric`、
  布尔型 `metric` 改为 `metric_mds`，把 `LogisticRegression(penalty=…)` 并入 `l1_ratio` 并去掉 `n_jobs`，1.10 起不再接受旧写法。
  NMDS、系统发育排序、Python 的 PCoA 回退、多部位嵌入与 Songbird 全部报错，8 个测试失败。新增 `services/sklearn_compat.py`，
  按已安装版本的签名选择写法，调用处一律经它构造；1.9.1 与 1.10.0 上都跑通
- 依赖核对：`pip check` 无冲突，`requirements.txt` 30 项全部满足；必需的 R 包（vegan、DESeq2、edgeR、ALDEx2、WGCNA、sva、ANCOMBC、mixOmics
  及版本钉）全部在。可选包里 lefser（它依赖的 ggtree 与 CRAN 版 ggplot2 4.0.5 不兼容）、maaslin3、SpiecEasi 在 Bioconductor 3.20 下装不上，
  与 README 的说明一致
- `docker/install_r_packages.R` 把装不上的可选包报成 “installed but its namespace does not load: there is no package called …”，自相矛盾；
  现在区分“没装上”与“在盘上但加载失败”

**模块**

- `spiec_easi`：镜像里没有 R 包 SpiecEasi 时运行的是平台的 Python 实现，结果此前只用一个 `r_engine_used: false` 说明。现在结果带
  `engine`（`R::SpiecEasi` 或 `python::spiec-easi`），模块说明与方法速查表写明它不是 SpiecEasi 软件包
- `spiec_easi` 的 `method: "slr"` 只能由 R 包运行，Python 路径却把它——以及任何拼错的名字、大写的 `MB`——当作 graphical lasso 运行，
  并按请求的名字标注。现在拒绝并说明可选 `mb` / `glasso`；R 调用失败时 `slr` 不再落到 Python 路径
- Agent 页每一步只显示执行器筛出的摘要，而摘要把结果顶层的 `engine` / `is_approximation` 和多组学模块 `provenance` 记录里的
  `engine` / `fidelity` / `reference` 都筛掉了：只有把这些写进自己 `statistics` 的模块才在卡片上看得出引擎，其余的替身实现与原软件
  在界面上没有区别。现在这些字段一并进入摘要，模块自己写进 `statistics` 的值优先

**构建与文档**

- 实测（Apple M4 Max 16 核，Docker 分配 12 核）：清空构建缓存后后端镜像 14 分钟，其中 R 包约 12 分钟，前端镜像 20 秒，需要约 20 GB
  可用磁盘；只改 Python 代码再构建约 1 分钟，镜像齐全时 `up --build -d` 16 秒启动。README 与 QUICKSTART 原先写的“需要数 GB”偏少，
  据此更正，FAQ 增加首次构建失败（磁盘不足、拉不到基础镜像）的处置
- 根目录 `Makefile` 自最初的部署提交后没有更新过：改为装有 Compose v2 时用 `docker compose`；`make test` 改为在构建好的镜像里运行
  （此前要求主机上有装好 R 的虚拟环境）；`make clean` 不再执行全局的 `docker system prune -f`——它会删掉其他项目的镜像与构建缓存——
  只删除本项目的容器、网络与数据卷

**验证**：最终镜像（含上述全部改动）里按 README 的命令、不补装任何包跑后端全量测试 1809 例——1808 通过、1 跳过（该例只在 R 不可用时
运行）；用 README 的 `docker compose … up --build -d` 重建的栈上端到端 68 例全部通过。`make` 各目标以 `make -n` 干跑核对；安装脚本的新措辞
在真实构建日志里确认。`spiec_easi` 经线上 `/agent/execute` 核对：`slr` 与拼错的方法名返回带可选方法的 `step_error`，`mb` 的摘要带
`engine: python::spiec-easi`。适配层的 18 个测试另在旧镜像（scikit-learn 1.9.1）里跑通。

### 审查 README 与代码是否一致时修正的问题（2026-12-26）

把 README、QUICKSTART 与 `docs/api_guide.md` 的每一条说法对照代码，并在部署好的栈上逐条运行；核对中撞见的几处“看起来成功、其实不对”一并改掉。

**界面**

- 分析页上换一份数据（*My Data* / *Example Data*）后用相同参数再跑，显示的是上一份数据的结果：结果缓存只按“分析 + 参数”建键，不含会话。
  缓存键加入会话，重新确认数据时清空缓存（`hooks/useAnalysis.ts` 与四个分析页）
- 登录页写着 “demo datasets work without an account”，Upload 页写着访客可用 demo，而后端不允许访客建会话——点 demo 数据集
  只会静默失败（错误显示在另一个标签面板里）。两处文案改为如实说明；载入失败的原因现在也显示在 *Example Data* 面板内，访客看到的是“请先登录”
- demo 卡片把微生物组元数据写成“20 个变量”，实际 19 个

**接口**

- 差异分析接口收到不认识的 `test_method`（`"kruskal"`、`"ANOVA"`、拼错的名字）时跑的是 Mann-Whitney，结果却标着请求的那个名字。
  现在路由在创建任务前返回 400 并列出支持的检验；引擎自身对未知名字返回说明而不是回退，已知别名的大小写不敏感照旧
- 通用任务接口 `POST /sessions/{id}/analysis` 缺少或写错 `analysis_type` 时返回 500（数据库非空约束）；现在 422 并列出可排队的任务类型
- 预构建版 Compose 把未设置的 `STUDENT_ACCOUNT_PASSWORD` 作为空字符串传入，覆盖了内置默认值：打开课堂账号却不填密码，
  会建出 10 个空密码账号。后端在密码为空白时不再创建账号并说明原因；Compose 文件的缺省值与源码版对齐

**文档**

- README：安装顺序改为先给可用的源码构建，并如实注明预构建镜像尚未发布（`v0.9.0` 的发布构建在 arm64 镜像自检步骤失败）；
  课堂账号“默认开启”更正为模板里的 `false`；页面的标签与按钮名、DESeq2 / edgeR 只能经 API、差异分析没有跨全部多组的
  ANOVA / Kruskal-Wallis、图表导出格式、剧本入口、API 分组（107 个操作）逐一与代码对齐；新增逐步骤的上手指引与一段可直接运行的 API 示例
- `docs/api_guide.md` 重写：旧版列有 7 个并不存在的接口，且写着无需认证；新版每条命令都在部署好的栈上运行过
- QUICKSTART、学生指南、内网部署文档同步了上述更正

**验证**：后端 1769 例——1768 通过、1 跳过（该例只在 R 不可用时运行）；端到端 68 例全部通过；README 的 API 片段与
`docs/api_guide.md` 的 Python 示例逐字运行通过。这一节的验证在 2026-11-25 的镜像里完成（该镜像早于 `mofapy2`、`openpyxl` 进入
`requirements.txt`，测试容器里补装了这两个包）；同日按当前提交的全新构建见上一节。

### 拿一份候选示例数据把每个模块跑一遍之后修正的缺陷（2026-12-25）

为 Zhang et al. 2026（*Microbiome* 14:147）的发现队列组装了一份候选示例数据：Stanford iPOP 项目公开的肠道 / 鼻腔
16S 属水平表和血浆代谢组表，取三层齐全的 597 次访视（92 人）。**数据尚未入库**——公开表没有许可声明，能否再分发待确认。
用它把四个分析页的接口和 80 个 Agent 模块（单部位 + 血浆、合并两部位 + 血浆两种会话布局）逐个跑过，发现并修正：

**ALDEx2-style 页签与 `aldex2` 模块**（`services/aldex2.py`、`routes/analysis.py`、`Microbiome.tsx`）

- 结果被标成 `engine: R::ALDEx2`、`is_approximation: false`：路由按“镜像里装没装 R 包”填引擎字段，而这条路径从未调用过
  R 包。现在结果写 `python::aldex2-style`，带近似说明与报告指引；页签名、页面说明、README 一并更正
- 相对丰度表被加上 ALDEx2 给计数表用的伪计数 0.5：每个特征都被抬到 0.5 附近，组间 CLR 差缩小到千分位，于是“0 个显著
  特征”。现在计数表用 0.5，比例表用最小非零值的一半，所用值写进 `statistics.pseudocount`
- 分组列有三个及以上水平时，页面写着 “Welch t-test”，实际跑的是跨全部水平的 Kruskal-Wallis，接口把 `comparisons`
  字段直接丢掉（样例数据的默认分组列 `Visit` 有 7 个水平，页面的默认状态就会触发）。现在 `comparisons: [参照, 比较]`
  生效并只比较这两组（效应 = 比较组 − 参照组）；未指定时页面的 Run 按钮保持禁用并说明原因，Kruskal-Wallis 成为
  Test Method 里的显式选项；直接调接口时结果带 `statistics.test_note` 说明实际跑的检验
- 效应的方向跟着元数据的行序走。现在两组时按字母序定参照组，与其它成对检验的路由一致
- 火山图里“不显著但效应为正”的特征也被标成 `up_<组>` 并染成上调色（条件表达式的优先级写错）→ 只有显著特征带 `up_*`

**合并多部位的会话**（`multiomics_common.py`、`executor.py`、`cross_omics.py`、`mefisto.py`、`dysbiosis_index.py`）。
Multi-site 页要求的布局是一张 16S 表、样本 ID 带部位后缀（`S1_gut` / `S1_nasal`），代谢组表用访视 ID。所有按样本 ID
配对两层的模块在这类会话上都只说 “Only 0 samples are shared …” / “Need >=3 common samples, got 0” /
“No common samples across omics blocks”。

- 执行器的配对层和共用的 `align_layers` 现在认出这个布局，报错里说明两张表各是什么、样本级分析该用哪种会话、哪些模块
  （`cross_site_permanova` 等）按受试者配对。覆盖 Mantel / Procrustes / 交叉相关 / 稀疏 CCA / 中介，以及 HAllA、DIABLO、
  MelonnPan、MiMeNet、MOFA、mmvec、SNF / iCluster、整合策略、层关联、校正关联、偏 Mantel、MEFISTO、RGCCA；配对差异检验
  遇到“同一个体同一水平多个样本”时也说明这是合并表
- `bidirectional_mediation` 原先不经过配对层，报错只有 “got 0”；现在与其它模块同路
- `dysbiosis_index`：在合并表上做组间比较时，另一部位的行全是 0，会把部位内的差异稀释掉（肠道表 Healthy vs
  non-healthy 有 9 个属 p < 0.05，合并表 0 个）。筛选为空时报错说明这一点，筛选通过时结果带 `warning`；分组标签缺失
  的样本此前变成一个叫 “nan” 的组，现在剔除并计数

**部位列的识别**（Agent 的跨部位模块与 Multi-site 页；`multisite_analysis.py`、`executor.py`、`cross_site_omics.py`、
`routes/data.py`、`MultiSite.tsx`）

- Multi-site 页在唾液 + 尿液 demo 上把 **`Gender` 当成身体部位**：`/metadata/columns` 只读最新上传的那一份元数据，
  每部位一份元数据的会话里 `Position` 只剩 1 个水平，被下拉框排除，页面于是按“水平数最少的分类列”预选了性别；端到端测试
  一直这样跑并通过。接口现在读取会话的全部元数据文件（样本 ID 重复时以最新为准，与分析页的规则一致）；元数据里确实没有
  名字像部位的列时，页面保留预选，但在旁边明确标注“这是按水平数猜的，疾病状态 / 性别 / 处理组不是部位”
- Agent 的跨部位模块没传 `site_column` 时，自动探测按列名找不到，就退而取“第一个取值 2–10 个的列”。在 iPOP 的单部位会话上取到的是
  `Condition`（健康 / 感染 / 免疫 …）：`cross_site_permanova`、`cross_site_network`、`gbdt_interaction` 把疾病状态当成身体
  部位做了“跨部位”分析，结果里没有任何提示。现在只按列名识别（Site / body_site / location / cohort / region，或以 site
  结尾，与 Multi-site 页同一套词表），识别不到、或只找到一个部位时明确拒绝并列出元数据的列；Multi-site 页的接口不带
  `site_column` 时同样不再猜
- `cross_site_concordance` 把行折叠成“每个受试者一行”，标签取第一行。访视级别的分组列（iPOP 的 Healthy / Non-healthy
  在同一个人体内会变）会把同一个人的访视分进两组，再按第一行归组 → 遇到这种列直接拒绝，并说明两条出路（改用个体固定的
  属性，或限制为每人一次访视）；分组列 / 受试者列不在元数据里时按统一格式报错
- `cross_site_concordance` 在 Agent 里从未拿到代谢组层（注册为“可选”，而执行器只把必需的第二层交给模块），单部位会话上
  只剩菌群一层。现在会话里有代谢组时就一并交给它，于是“菌群层与代谢组层之间方向一致的差异特征”可以算

**`paired_aldex2`**（真正调用 R 包 ALDEx2 的配对检验）对任何表都先 `astype(int)`：相对丰度表的每个值都被截成 0，R 再以
`rownames(reads) cannot be empty` 报错。现在先检查配对样本的取值是否都是非负整数，不是就说明需要原始计数表、并指出相对丰度
该用 `paired_wilcoxon`。

**`causal_effect`**。处理变量有三个水平（IR / IS / Unknown）时只报“需要两个水平” → 现在用 `reference_level` +
`treated_level` 指定其中两个，其余行剔除并在 `assumptions` 里计数（`case_group` 只有确实是该列的一个水平时才当作
处理水平）。拼错的 `reference_level` 原先静默回退到第一个水平
（效应方向可能反过来）→ 拒绝。0 / 1 数值型的处理变量原先编码失败（“only 0 complete samples”）。

**`permanova_strata`**。协变量有缺失值时在 R 里以 `Error in na.fail.default(...)` 失败；不在元数据里的协变量被静默跳过
（跑的不是用户要的模型）；分组标签缺失的样本变成 “nan” 组。现在缺模型项取值的样本剔除并计数（`n_dropped_missing`、
`note`），未知的模型项或分组列直接拒绝并列出元数据的列。

**其它**

- 数据检查接口对相对丰度表、代谢组和功能表也报 “Total Reads / reads per sample”。现在按数值判定 `value_scale`
  （counts / relative_abundance / other），检查页据此显示 Total Reads 或 Column Sum
- 同一路径 `/analyze/metabolomics` 注册了两次（两份不同的请求模型），OpenAPI 里是重复操作 → 删掉旧的那份
- WGCNA / DIABLO 路由在服务自己回退到 Python 之后，仍按“装了 R 包”把结果改标为 `R::WGCNA` / `R::mixOmics` → 服务自己的
  引擎记录优先
- 模块缺列时的报错是 “Column 'None' not found” → 说明缺的是哪个参数、它需要什么、元数据里有哪些列
- 前端：`engine` / `is_approximation` / `approximation_note` / `reporting_guidance` 等溯源字段并入 `statistics`（此前只在
  顶层，页面的提示框读的是 `statistics`）；统计卡不再显示值为 null 的项
- 文档：README / QUICKSTART / MCP 学生指南 / 方法复核表里关于 ALDEx2 的描述更正；用户手册补检查页卡片的说明
- 测试：路由注册（无重复操作，文档列出的操作与注册的一致）、ALDEx2 溯源与对比组、合并部位的双表与单表模块、跨部位模块的
  部位列、多部位会话的元数据列清单、分层 PERMANOVA 的模型项、因果效应的处理水平、检查页的数值尺度各有专门用例；端到端
  多 4 个

**验证**。全量后端测试 1753 通过、2 跳过（本轮新增 70 个用例）；端到端 67 例全过，开发栈里课堂账号 0 个会话。样例数据
矩阵复检（80 模块 × 6 数据集）：298 格完整产出、182 格如实拒绝、0 格崩溃或超时，记录已更新；分析页 74 个接口 59 个
正常、15 个预期拒绝。候选数据集矩阵（80 模块 × 3 种会话布局）：185 格完整产出、54 格如实拒绝（都是上面这些说明）、
1 格超时——`spiec_easi` 在合并两部位的 1194 样本表上 25 分钟内没有跑完（单部位 597 样本 6.6 分钟），属计算量上限。

### README 重写，以及逐个实测示例文件后修正的一批缺陷（2026-12-24–25）

**文档**。`README.md` 按现状重写并去掉 Tag2bMap：页面一览、80 个 Agent 模块的分类、导出格式、107 个 API 操作、
各管线示例文件表、demo 数据集的来源（DOI 经 Crossref 核实）、`docker/.env` 配置表；FAQ 里并不存在的环境变量
（`MAX_UPLOAD_SIZE`、`SESSION_TTL_MINUTES`）换成实际的三项限额（`MAX_FILE_SIZE`、`MAX_UPLOAD_FILES`、`USER_QUOTA_MB`）；
过时的流程描述（“四个分析模块卡片 / 开始验证”）换成现在的 Upload → 分析页 / Agent → Results。`QUICKSTART.md`
同步重写（原文写着“本版本没有任何身份验证”，引用的示例文件也不在仓库里）。`docker/build.sh` 兼容只装了 Compose V2
插件的主机。README 里的每条事实都在仓库或运行中的栈上核对过，核对过程中发现了下面这些问题。

**两个用例从未运行**。`tests/test_example_pipelines.py` 的两个 HUMAnN3 用例被缩进到 `_error` 助手函数内部，pytest 从未
收集过（上一节的测试计数因此少了 2 个）。移回类内后通过；用 AST 扫描全部测试文件，没有同类问题。

**导出**（`routes/export.py`、`services/export_service.py`）

- 导出数据表时只查三个遗留的文件类型（`feature_table`、`filtered_feature_table`、`normalized_relative`），上传页存的
  `microbiome` 和各种 `normalized_*` 都查不到，所有真实会话都是 404 “No data file found to export”。既有测试上传的是
  遗留类型，所以一直是绿的。现在导出分析页当前使用的那张表（最新的过滤 / 标准化层，否则是上传的菌群 / 代谢组 / 功能表），
  方向与页面一致
- 下载接口忽略 `export_id`，一律返回目录里最新的文件：先生成 PDF 报告再下载某个结果，拿到的是报告。现在按
  `download_url` 里的文件名取；只给 `export_id` 时按类型和格式匹配；结果导出的 id 带任务号；文件名不能离开导出目录
- 不支持的格式返回 400 并列出支持的格式（此前 500）；`file_id` 与 `job_id` 必须属于本会话；镜像里没有 openpyxl 时，
  xlsx 导出说明缺什么、怎么补

**数据检查 / 过滤 / 标准化页**（`routes/data.py`）

- `/inspect` 自己查表，不认识代谢组表和功能表（Metabolome demo 与 HUMAnN3 示例返回 404），也不判方向（Mothur 共享文件
  显示成 30 × 100、100 个样本）。现在与分析页用同一张表、同一方向
- 过滤 / 标准化页对“样本在行”的表（Mothur；261 个样本的 demo 数据集）按错误的方向处理：“保留丰度最高的 10 个特征”
  实际保留了 10 个样本，派生表被转置存盘。现在先按元数据判定方向
- 这两页仍只针对菌群特征表：对代谢组 / 功能会话返回 404 并说明原因（派生表需要按层区分类型，另做）

**解析器**（`services/data_parser.py`）

- Mothur 共享文件返回“样本 × OTU”，与文档写的方向相反，上传响应把 100 个 OTU 计为样本 → 转置为 OTU × 样本
- Mothur 分类文件从来解析不了（读取器被以空的共享文件路径调用，上传时只留一条警告），列名还按位置硬编码成
  OTU / taxonomy / size，与 mothur 实际写出的 OTU / Size / Taxonomy 相反 → 单独读取，列按内容区分
- Strain2bScan 与 Meta2bMap 的读取器只认制表符：仓库自带的逗号分隔示例被读成 0 行、“样本”是列名 → 按表头判定
  分隔符；丰度列不是数字时拒绝并给出前几个值
- 上传页给用户自己的 `.shared` 文件打的类型是 `shared`，这个标签绕过了 Mothur 读取器 → 自动探测

**上传即拒**（`routes/upload.py`）。解析失败或解析出 0 行的文件此前照样入库并返回 201 “上传成功”，用户要到后面才
遇到 0 行的表或“找不到特征表”。现在返回 422 和原因，删掉已保存的副本，不计入配额。株水平表的上传响应按样本计数；
分类注释表不再把列名当作样本。

**界面**（`DataSourceSelector.tsx`、`Upload.tsx`、`e2e/upload.spec.ts`）。上传页的 *Data Inspection* 按钮指向不存在的
`/inspect`（空白页），端到端测试的正则没有锚定结尾，所以一直通过 → 改为 `/inspection`，测试改为锚定并核对页面内容。
上传失败时显示服务器给出的原因（此前是 axios 的 “Request failed with status code 422”）。端到端测试留下的会话：
`upload.spec.ts` 每次运行都新建会话而不删；`playbooks.spec.ts` 的清理读的是不存在的 `items` 键（列表接口返回的是
`sessions`），从未删过任何会话；`paper_saved_plan.spec.ts` 没有清理。现在三个 spec 共用 `e2e/helpers/sessions.ts`
（按创建时间与脚本起的会话名匹配），全套跑完课堂账号里是 0 个会话。此前这些运行在课堂账号里留下的 18 个 demo / 上传
会话已删除。

**worker**（`tasks/analysis_tasks.py`）。后台任务的表类型列表里没有 `function` / `humann3`，功能表会话只能靠磁盘回退
（取第一个能解析的非元数据文件）读到表 → 显式加入。

**发现、未改，需要你决定**

- GHCR 上 `huangshilab/meta2banalyst-backend` 匿名拉取返回 403（`-frontend` 公开，标签 `latest` 与 `v0.9.0`，
  amd64 / arm64）：仓库外的人跑 `install.sh` 会在拉后端镜像时失败，除非把这个包设为公开或改用源码构建。README 写明了这一点
- 仓库没有 Release，也没有开 Discussions：README 不再提 release 页面的离线包，也不再放 Discussions 链接
- 本机镜像 `meta2banalyst-backend:local` 构建于 11-25，早于 `requirements.txt` 加入 openpyxl 和 mofapy2；开发容器里
  这两个包是手工装的，全新构建的镜像会自带
- Tag2bMap 字样仍留在 `docs/user_manual.md`、界面提示（`DataSourceSelector.tsx`、`AnalysisStrain.tsx`）和向后兼容的
  `tag2bmap` 文件类型 / 示例文件里；仓库根目录还有二十多个报告、图片和评审记录文件
- 按会话 ID 取数的接口不校验会话属主（UUID 不可猜；管理员删除用户后其会话保留为共享会话），与现有设计一致

**验证**。全量后端测试 1683 通过、2 跳过（跳过的 xlsx 导出用例是因为本机旧镜像没有 openpyxl；在装了 openpyxl 的容器里
单独跑通）。新增测试 58 例（`test_export_routes.py`、`test_inspection_route.py`、`test_example_files.py`）：放到修复前的
代码上有 52 例失败，另外 4 例是对未变行为的守卫；修复后全部通过。端到端 63 例（`upload` 8、`modules` 51、`playbooks` 2、
`paper_saved_plan` 2）在开发栈上全部通过。开发栈上逐个把 `backend/examples/` 的每种管线按上传页实际发送的类型走了一遍
上传 → 检查 → 分析 → 导出（2bRAD-M、QIIME BIOM 与 TSV、Mothur 两种标签、MetaPhlAn、HUMAnN3、株水平），读不懂的文件
（纯文本、只有表头、二进制）确认被 422 拒绝且会话里不留文件。

### 样例数据全量复检：80 个 Agent 模块 × 6 个数据集、分析页 74 个接口（2026-12-21–22）

**做法**。`scripts/sample_data_module_matrix.py` 在一次性容器里用真实的上传接口装入四个 demo 数据集与上传页“使用示例数据”
装入的两个示例管线（2bRAD-M、HUMAnN3），按生产执行器（先 `data_validator`）逐格运行 80 个模块，每格一个子进程、
15 分钟上限；`scripts/sample_data_endpoint_check.py` 用分析页实际发送的请求体调用 74 个接口；界面层用
`frontend/e2e/modules.spec.ts`（51 例）在开发栈上逐个点击。矩阵与全量测试都跑在**代码快照**上——
在工作树上边改边跑时，子进程会读到写了一半的文件（首轮有 64 格因此作废：33 格因 validator 导入失败被跳过、31 格直接以 SyntaxError 崩溃）。

**看起来成功、其实不对的结果（本轮发现并修正）**

- **“UniFrac”和“Aitchison”其实是 Bray-Curtis**：`AnalysisEngine.beta_diversity` 对不认识的度量名静默回退
  Bray-Curtis，而结果仍写 `metric: "unifrac"`。Microbiome 页的 Beta Diversity / PERMANOVA / ANOSIM 都提供
  UniFrac 选项，Shibl 2025 的已保存计划里也有两步 `microbiome_pcoa` 用 UniFrac。现在：需要树的度量
  （unifrac / weighted_unifrac / …）抛出说明（没有树、为什么不能用、改用什么）；Aitchison 按定义实现
  （相对丰度、零值乘性替换、CLR 后的欧氏距离）；其他未知度量名拒绝；接口对分析抛出的 `ValueError`
  一律返回 400 与原句（此前 500）。界面去掉 UniFrac 选项
- **Agent 的 `unifrac` 模块**在一棵用名字相似度模拟的树上算距离（Huang 数据 152 秒），而 HTTP 接口早已拒绝它。
  与 `functional_prediction` 同样处理：默认拒绝并说明，`demo_mode=true` 才演示
- **LEfSe / MaAsLin3 在 worker 里静默跑近似**：同步路径要求 `allow_approximation`，但样本量超过 100 的会话
  都走 Celery 任务，任务里没有这道检查——界面上这两个方法的结果是近似，界面从不显示 `is_approximation`。
  现在任务里同样检查（`differential_task`）；`/analyze/lefse` 同样；LEfSe 的说明不再让人去装 R 包
  （仓库里的 `run_lefse` 永远是 Python 实现）。界面上选择这两个方法时出现琥珀色说明与勾选框
  （“Run the approximation anyway”），结果顶部显示 *Python approximation — not the published method*（`EngineNotice`）
- **失败的异步任务只显示 “Analysis job failed”**：状态接口对失败的任务返回空的 `message`。现在带出 worker 的原因
  （analysis.py 与 strain.py 两处）
- **`omics_qc` / `sample_linkage` 把代谢组叫成 microbiome**：没有菌群表的会话把代谢组作为 `df` 传入，两个服务写死
  `df` = microbiome——Huang 代谢组 demo 的 QC 报告写 “261 microbiome sample(s) x 1125 features”，统计键是
  `microbiome_*`，批次 PERMANOVA 还因此用了菌群的距离（TSS 后 Bray-Curtis）。新增 `layer1` / `layer2`，
  执行器按会话实际持有的表命名（代谢组；KO 表叫 `functional (KO)`），单层报告不再提到不存在的第二层
- **多位点页的参考位点是写死的 Oral / Gut / Skin / Nasal / Vaginal**：唾液 + 尿液 demo 里 `reference_site='Oral'`
  匹配不到任何样本，marker 分析“成功”返回 0 个显著特征。现在服务拒绝并列出部位列的实际取值；界面只能从这些取值里选
- **多位点页的受试者列 / 时间列默认落到元数据的第一列**（demo 上把 `Group` 同时当作受试者和时间），
  Differential Method / Comparison Mode / Correction / Venn、网络的 Analysis Type / Correlation Method
  这些控件从不随请求发送。现在：没有合适的列时选“none”并不发送；没有时间列时 Temporal 的运行按钮禁用并说明；
  装饰性控件换成一段说明该分析实际计算什么；Aitchison 距离在多位点服务里可用；轨迹图按时间而不是按 PC1 连线
- **合并的代谢组表保留重复特征名**（demo 的四张表有 473 个重名）：按特征取值时一次取回多行，
  `bidirectional_mediation` 与 `cross_site_network` 崩溃，DIABLO / MOFA 拒绝。合并时以 `[表名]` 区分重名；
  两个服务对重名给出说明
- **`metabolite_class_enrichment` 永远“无显著类”**：它从上游 marker 结果读 `group_results` 键，而 marker 发现写的是
  `comparisons`——同一个计划里刚找到 28 个差异代谢物，富集步骤却说没有可分类的输入。现在读实际写入的键
- **种级表上六个模块超过 15 分钟**：`spiec_easi`、`songbird`、`sparse_cca`、`spls`、`cross_omics_gbdt`、
  `cross_site_network` 的运行时间随特征数超线性增长（SPIEC-EASI 对每个子样本拟合 nlambda × p 个 Lasso；songbird 的
  Newton 步要解 (p × 类别数)² 的 Hessian；两个跨层模块逐对筛查所有特征对）。多位点 demo 的 5186 个物种上六格全部超时
  （`spls` 是 R 的时限）。执行器现在让它们只看方差最大的若干特征（在 ≥5% 样本中出现的特征里选）：`spiec_easi`
  （默认 60 个）与 `songbird`（300 个）在单表超过上限时缩减；另外四个逐对看所有特征对，只在特征对总数超过 6 万时缩减
  （每表最多 300 个，较小的表尽量保留整张，Huang 多组学 demo 的 45 × 1125 不受影响）；`params.max_features` 可改。
  结果的 `feature_selection` 字段与 warning 写明保留了多少、原有多少、按什么规则；同一张表上六格改为 1.6–64 秒完成
- **上传页的两个示例管线（`backend/examples`，“使用示例数据”）此前都跑不通**：
  - 表头以 `#NAME` 开头的表（2bRAD-M 的物种表与 KO 表）在解析时丢掉表头行——第一个物种成了列名、某个样本的数值成了
    特征名：100 个物种 × 30 个样本的表变成 83 个无名特征 × 29 个样本，所有分析页都拿它当菌群表算；
    QIIME 导出的 `#OTU ID` 表头同样受影响。现在表头行与第二行字段数相同时保留为表头，表头上方的注释行照旧跳过；
    元数据预览里的 `#SampleID` 表头同样修复（261 个样本的 Huang 元数据此前预览成 260 × 19，而分析读的是正确表）
  - 2bRAD-M 管线上传的 KO 表（文件类型 `function`）对 Agent 和 KEGG 页不可见：`pathway_kegg` 与 `/analyze/pathway`
    拿到的都是物种表，然后回答“需要 KO 表”。现在 Agent 的会话加载把 `function` 表当作第二层（KO 表叫
    `functional (KO)`），`pathway_kegg` 取会话里 KO 索引的那一层，KEGG 接口优先取 KO 表
  - KEGG 页只发送 `{method: "hypergeometric"}`，而富集分析需要前景集：即使在 KO 表上，页面得到的一律是
    “has no foreground set”。现在面板提供分组变量（多于两水平时再选两组），接口用 Wilcoxon 秩和检验（BH）取两组间
    差异的 KO 作为前景集并在结果里写明对比；没有 KO 差异时给出说明。结果里写明对比与检验
    （`foreground_source`），不再只写 `diff_result_data`。Agent 的 `pathway_kegg` 同样：计划里的差异步骤若跑在物种表上
    （此前只说“has no foreground set”），现在说明原因；给了 `group_column` 时自己按同一规则取差异 KO 作前景集
  - HUMAnN3 管线（通路丰度表 + 元数据）里没有任何页面认作特征表的文件：每个分析页 404，Agent 的每个模块被拒绝。
    现在 `function` 表是 `get_dataframe` 的最后回退，页面按特征表分析它；模块矩阵改为用这两个管线的真实上传内容
    （函数表按页面发送的 `function` 类型），不再用仓库里那张 UniRef90 基因家族表
- **ComBat-seq 把相对丰度截成整数**（唾液 GTDB 表每个样本列和为 1，截断后全零）：R 报
  “'counts' must contain at least one value”，Python 回退再崩在 `.replace`。现在对非整数表拒绝并提示改用
  `combat`；回退里的崩溃已修
- **`get_dataframe` 一类的“最新一张为准”**没有改动：按部位分开上传的会话在 Agent 里仍只读最新的一张菌群表。
  跨部位模块的拒绝语现在说明这一点并指向 Multi-site 页；`sample_data/multi-site-multi-omics/README.md` 记录了
  这份数据的用法与上游打包错误（两个 `*_urin` 代谢组 CSV 的样本 ID 全是唾液）

**崩溃变成说明**

- 会话缺少模块所需的表时，`metabolome_pca`、`diablo`、`mmvec`、`mofa`、`o2pls`、`rda`、`sparse_cca`、
  `opls_da`、`metabolome_alpha` 等以 `'NoneType' object has no attribute …` 崩溃：执行器统一用一句话拒绝
  （需要哪一层、会话有什么）
- `/analyze/pathway` 在属水平表上 500：现在是 400 与说明（需要 KO 表、如何上传 HUMAnN3 输出）
- 两组比较模块（`differential_prevalence`、`dysbiosis_index`、`opls_da`、`power_analysis` 的
  试点数据、`cross_site_concordance`）只支持两水平分组：多水平列上现在可以用 `case_group` / `reference_group` 指定其中
  两个（多位点 demo 的 `Group` 有 5 个等级）；未指定时说明需要指定
- `dmi` / `icc_stability` / `mefisto` / `paired_differential_test` 在计划没给列名时说 “Subject column 'None' not found”：
  现在说明需要什么、列出元数据列；菌株接口接受 `group_column` 作为 `group_var` 的同义词，并把可用列名写进错误
- `strain_analyzer` 在菌群表上说 “pass an explicit 'species' parameter”（没有这样的参数可传）：现在说明需要
  Strain2bScan 输出、如何上传
- `spatial_gradient` 在单部位数据上说 “Site column 'None' not found in metadata”；`causal_effect` 对非数值的结局列、
  `power_analysis` 对非数值的试点目标列分别说 “only 0 complete samples” 与 “could not convert string to float”：
  现在说明缺的是哪一列、它应当是什么，并列出元数据里的可用列
- `_run_cross_site_concordance` 在多水平分组上崩溃；PERMANOVA 分层的未知距离名静默回退欧氏距离，现在拒绝
- `gbdt_interaction`：两个部位之间没有共同受试者时（Huang 的每名受试者只采一个部位）说明原因并指向
  `target_column`；只找到一个部位时说明“按部位分开上传的会话只读最新一张”并指向 Multi-site 页

**界面**。Microbiome / Multi-site / Strain 页把点击处理包在 `inAlertOnly` 里（被拒绝的分析此前是一次未处理的
Promise 拒绝）；来源追踪改为选择元数据列；Multi-omics 页的分组列与参考组来自元数据
（此前的写死列表含不存在的 `Subject`，参考组还缺 T2 / T3）；E2E 的两个 spec 结束时删除自己创建的会话
（课堂账号 500 MB 的存储配额已被历次测试耗尽，demo 数据上传返回 413）

**测试**。新增 `tests/test_sample_data_refusals.py`（54）、`tests/test_layer_naming.py`（9）、
`tests/test_sample_data_fixes.py`（53）、`tests/test_example_pipelines.py`（18）；全量后端测试在最终代码快照上 1624 通过、1 跳过。E2E：`modules.spec.ts` 51 / 51（含“被拒绝与给出
说明”、“多位点 demo”与“上传页示例管线”用例）、`playbooks.spec.ts` 2 / 2、`paper_saved_plan.spec.ts` 2 / 2、`upload.spec.ts` 6 / 6。
接口检查 74 例：59 个返回内容、15 个按预期拒绝。模块矩阵见
`docs/validation/sample_data_modules/`。Huang 2021 已保存计划的回归从 11 / 11 变为 10 / 11：第 10 步
`functional_prediction` 现在是被说明的拒绝（冻结的 `m2b-*` 论文评估容器保持原行为）。

> 更正（2026-12-24）：上面 `tests/test_example_pipelines.py`（18）与全量 1624 通过是当时 pytest 实际收集并运行的数目；
> 该文件另有两个 HUMAnN3 用例因缩进进了助手函数而从未被收集。修正后该文件为 20 例，全量 1626 通过、1 跳过（见本节之上）。

### 论文复现：LLM 限流时的已保存计划与可操作的报错（2026-12-21）

**起因**：在 Agent 页上传 Zhang 等 2026（*Microbiome*，doi:10.1186/s40168-026-02405-w）的 PDF，等了约 100 秒后得到
“LLM analysis failed: LLM rate-limited (HTTP 429) after 3 backoff retries”。后端日志显示 BigModel glm-4.7 对这次调用的
4 次尝试（10 / 30 / 60 秒退避）全部返回 429；本地当日配额是 0/20，没有用；客户端不记录服务商的返回体，
所以原因（每分钟限额、并发上限还是余额）无从得知。

**LLM 客户端**（`services/llm_client.py`）

- 退避耗尽后抛出类型化的 `LLMRateLimited`（`RuntimeError` 子类，既有的 `except` 全部兼容），带 HTTP 状态、
  服务商返回体里的错误码与文字（`error.code` / `error.message`；API key 一律替换为 `[redacted]`，截断 240 字符）、
  `Retry-After`、重试次数与累计等待秒数
- 退避序列可配置：`LLM_RETRY_WAITS`（默认 `10,30,60`），每次等待带 ±20% 抖动；服务商的 `Retry-After` 优先，
  单次等待上限 120 秒
- 被拒绝的调用不计入当日配额：429 / 5xx 退避耗尽、其他 4xx、超时都退还 `_consume_daily_quota` 预留的那一次
  （此前二十次被限流的尝试会把用户锁到第二天）
- 冷却期：退避耗尽后，本进程在 `LLM_RATE_LIMIT_COOLDOWN` 秒内（默认 60，0 关闭；服务商给了更长的 `Retry-After`
  时取其长，上限 900）不再发请求，直接抛出同一个错误——用户重试、或 Agent 的规划 / 解读路径再调用时不必再等一轮
- HTTP 200 里的错误体（部分网关这样做）、非 JSON 响应、没有 `choices` 的响应：此前分别以 KeyError /
  JSONDecodeError / IndexError 的形式出现在 502 或 422 里，现在是带说明的 `LLMError`；200 里的 429 同样进入重试
- content 为分段数组（OpenAI content parts）时拼接为字符串

**已知论文的已保存计划**（`services/known_papers.py`，`knowledge/paper_plans/`）

- 五篇论文各一条记录（Huang 2021 mBio、Lloyd-Price 2019 Nature、Zhou 2019 Nature、Shibl 2025 bioRxiv、
  Zhang 2026 Microbiome）：DOI / PMID / PMCID 经 Crossref 与 Europe PMC 核实（2026-12-21）；步骤与
  `tests/fixtures/paper_plans/` 的回归夹具逐字一致；来源（哪天、哪个模型、如何生成）写在 `provenance` 里
- `plan_from_text`：LLM 不可用（未配置、限流或出错、无内容、当日配额用尽、输出不可用）时，若上传的文本对得上某篇
  已保存的论文，返回该计划，并在 `plan_provenance="saved_plan"`、`saved_plan`（DOI、保存日期、如何生成、为何回退、
  匹配方式）与 `plan.notes` 里说明；它仍然只是待确认的提案。LLM 正常时始终用新读的结果——已保存的计划比注册表旧，
  后来新增的模块不在里面
- 匹配只认论文自己的标识：标题（文本开头 2500 字符，只比字母和数字）、DOI / PMID / PMCID（首页 8000 字符内）；
  另一篇论文在参考文献里引用了已保存的论文，不会被误认
- 前端：回退时计划卡片开头写明“Saved plan — LLM 本次无法读这篇论文，这是平台为该论文保存的计划（保存日期、
  匹配方式），不是对上传文件的新读”

**接口**（`POST /api/v1/agent/plan-from-paper`）

- 服务商拒绝且没有已保存计划：`503` + `Retry-After`；说明里有服务商原话、建议等待的秒数、改用自然语言描述
  （规划会回退到规则 planner）、哪些论文有已保存计划、持续发生时需要 key 的所有者检查余额 / 配额 / 并发
- 当日 LLM 配额用尽：`429`（此前是误导性的 422 “LLM returned no content”）；未配置：`422`，并列出仍可用的已保存论文
- 成功响应新增 `plan_provenance`（`llm` / `saved_plan`）与 `saved_plan`

**测试**

- 新增 `test_known_papers.py`（39）：五条记录与回归夹具的步骤逐字一致且每一步都通过校验；按标题 / DOI / PMID / PMCID 匹配，
  引用了已保存论文的另一篇论文不被误认；LLM 未配置、限流、超时、无内容、乱码、非对象 JSON、无有效步骤七种失败下，已知论文
  都拿到已保存的计划，未知论文保持原有报错；当日配额用尽的说明与类型；接口层的 200（带来源说明）、503 + `Retry-After`、
  429、422、502
- `test_llm_client_retry.py` 6 → 28：退避序列与环境变量、抖动范围、`Retry-After` 上限、类型化错误与服务商原文、密钥永不出现在
  错误文本里、冷却期的开启 / 到期 / 延长 / 关闭、被拒绝的调用退还配额、HTTP 200 错误体 / 非 JSON / 无 `choices` / 分段 content
- 全量 1490 通过、1 跳过（在后端镜像内、装上真实 mofapy2 运行）
- 前端新增 `e2e/paper_saved_plan.spec.ts`（2）：拦截 plan-from-paper 的响应（不调用 LLM），在真实浏览器里确认
  “已保存计划”卡片写明来源且仍是待确认的提案、503 的说明完整显示；对开发栈运行 2/2 通过
- 用触发这次修复的那份 PDF（`s40168-026-02405-w.pdf`，2.9 MB）在后端容器内实测：抽取 24,029 字符、按标题匹配、
  返回 9 步已保存计划，全程没有网络调用

### 多组学整合模块与八步分析协议（2026-12-19）

依据 Muller, Bamberger & Borenstein, *Nat Microbiol* 2026;11:1153–1167 的方法评估，
并按中文导读的八步顺序（核对样本对应 → 各组学质控 → 基础结果 → 整体跨组学关联 →
定位具体菌与代谢物 → 预测 / 分型 → 生物学知识 → 验证实验）建立分析协议。
协议定义见 `docs/multiomics_protocol.md`。

**既有模块的保真修复**

- **mmvec**：此前镜像里实际跑的是 SVD 回退（torch 未安装）。现按 biocore/mmvec 源码用
  NumPy 如实重实现（多项分布似然、计数加权抽样、官方默认超参、留出样本检验），新增
  P(代谢物 | 微生物) 秩表、条件概率、与经验共现的秩一致性；删除一个经核实并不存在的
  引用（mmvec 原文只有 Morton 等 2019 一篇）；修复执行器把层表转置后传入导致
  "0 个共享样本"的缺陷
- **pathway_kegg**：agent 路径此前永远走 mock（哈希伪造 KO 指派且无守卫）。现经 KEGG REST
  取真实 KO→通路映射（带缓存），分类单元表如实拒绝；mock 仅保留在显式 `demo_mode` 并带来源标记
- **diablo / spls**：经 rpy2 接通镜像内已有的 mixOmics（`block.splsda` / `spls`，含调参）；
  无 R 时回落为明示的 PLS-DA 近似（spls 则如实报错）
- **wgcna**：接通镜像内已有的 R `WGCNA::blockwiseModules`，输出模块特征基因与另一层
  特征的关联（BH）；回退聚类结果带明示标记
- **mofa**：新增 mofapy2 引擎（真实 MOFA+，约 1 MB、仅依赖 NumPy；`requirements.txt`
  新增 `mofapy2>=0.7.5`）；未安装时回落为明示的 `python-approx::joint-PCA`。修复：两层按
  设计键配对（样本 ID 不同）时，按样本名匹配的 mofapy2 把样本数看成两倍——只有装上真实
  引擎跑全量测试才会暴露
- **microbiome_marker**：CLR 分支在 CLR 之后再做 log1p，对 CLR < −1 的样本产生 NaN
  p 值；改为乘性替换零值（Martín-Fernández 等 2003），并披露伪计数与无信号样本数
- **旧模块的样本配对**：mantel_test / procrustes / sparse_cca / rda / o2pls /
  cross_correlation / wgcna 新增 `link_by`，两层样本 ID 不同时按"被试 + 时间点 + 部位"
  设计键配对，配对结果随结果返回
- **执行器**：validation_plan 与 report_generator 同属汇总模块时的依赖环（"possible cycle"）；
  仅 ID 配对类模块拿不到元数据表；metabolite_class_enrichment 无显著代谢物时的状态
- **R 调用隔离**：WGCNA 与 mixOmics 的 R 调用改在子进程中运行并带硬超时（新增
  `services/r_isolated.py`）。起因是全量测试里 `WGCNA::blockwiseModules` 在一张 50 特征的表上
  空转了 15 分钟以上——Python 无法中断 rpy2 里的 R，R 自己的 `setTimeLimit` 卡在 C 代码里时
  不起作用；现在超时即终止并报告到达的阶段，`M2B_R_IN_PROCESS=1` 可退回进程内调用
- **重复测量（同一个人多次取样）**：真实数据回放（261 个样本来自 38 人）暴露出一类会直接改写结论的问题，
  逐项修复——
  - “重复 5 次交叉验证”在重复测量数据下每一折完全相同（`GroupKFold` 不打乱、按组的大小分配），重复间的差异为 0、
    配对置信区间退化成一个点；新增 `group_safe_folds`（打乱的 `StratifiedGroupKFold` / 带抖动的均衡分配）
  - `layer_association` 的 PERMANOVA 自由置换：261 个样本当独立观测时 p = 0.003，按个体置换后 p = 0.146。
    现有个体列且个体重复时按个体限制置换（个体间因子整体置换个体，个体内因子只在个体内置换）；个体内因子
    （如随访）在分类器里不再被“每人取第一个样本”去重成单一类别，而是保留全部样本、按个体留出折
  - Mantel、Procrustes、偏 Mantel、MOFA+、DIABLO、sPLS、sparse CCA、RDA、O2PLS、交叉相关、校正关联、HAllA、
    MelonnPan、MiMeNet、mmvec、WGCNA、代谢贡献、知识约束关联、SNF、iCluster 把同一个体的多次取样当独立观测。
    合成数据上 30 个互不相关的个体 × 4 次重复、两层之间没有任何关联，Mantel 却报 r = 0.19、p = 0.002；HMP2 的
    交叉相关在 448 个样本上报出 110,621 个“显著对”。步骤带 `subject_column` 且个体重复时，执行器现在交给这些模块
    的是**每个个体一行**的表（各特征在该个体全部样本上的均值；随时间变化的数值协变量取个体均值，分类协变量从该步
    剔除并写明；分组在个体内变化时不合并），结果里记为 `subject_collapse`。单组学模块（marker、α 多样性、排序等）
    保留全部样本，但在结果与解读里注明“样本不独立，p 值偏乐观”
  - `omics_qc` 新增 `constant_total`：每个样本合计相同时说明这张表已经是相对丰度（或各级分类单元并存），
    “文库大小”不是测序深度

**新增模块（14 个；注册表 66 → 80）**

- 第 1–3 步：`sample_linkage`（样本对应核对）、`omics_qc`（分层质控与批次关联）、
  `layer_association`（各层 PERMANOVA R² + 单组学交叉验证预测，给出最佳单组学基线）
- 第 4–5 步：`partial_mantel`（偏 Mantel + MRM）、`adjusted_association`（协变量校正的
  偏 Spearman / Kendall，BH）、`halla`（分层全对全关联检验，NumPy 重实现）、
  `melonnpan`（弹性网嵌套交叉验证）、`mimenet`（神经网络嵌套交叉验证）、`spls`
- 第 6 步：`integration_strategy`（早期 / 晚期 / 中间整合与最佳单组学同折比较，含配对检验）、
  `snf`（相似性网络融合 + bootstrap 稳定性）、`icluster`（原始 iCluster 联合潜变量模型）
- 第 7–8 步：`knowledge_linked_association`（Anansi 式知识约束关联，需用户提供链接表）、
  `validation_plan`（从上游结果汇总验证候选，不发明候选）
- 所有新模块均带 `engine` / 保真度披露与"预测值不是测量值"等告诫；四路独立评审
  （25 + 21 + 20 + 11 处缺陷）已修复，记录见协议文档 §9

**协议与方法速查表**

- `agent/protocols/multiomics_muller2026.json` + 加载器：八步各自的目的、模块、决策点、
  常见陷阱、何时可跳过；十行方法速查表逐行标注平台模块、保真度与"未提供"
- 归属说明：综述按四个研究问题组织方法，正文没有编号的协议；八步顺序、速查表与五类
  误判取自中文导读。协议 JSON、API、服务文档与知识库条目均按此表述
- 新接口：`GET /api/v1/agent/protocols`、`/protocols/{id}`（`?runtime=true` 附本机
  R / mixOmics / WGCNA / mofapy2 可用性）、`GET /method-selector?q=`
- 4 个协议剧本（核心 21 步、疾病预测 6 步、患者分型 5 步、生物学知识 8 步）：
  `multiomics_protocol_core / _prediction / _subtyping / _knowledge`；分组列缺失的条件
  步骤自动省略并在计划中说明；有个体列时按上面的重复测量规则处理（PERMANOVA 按个体限制置换、横向模块按个体合并、
  单组学步骤加告诫）
- 剧本角色扩展：`role_synonyms`（分组列的同义词匹配）、`covariate_columns` 自动识别
  （年龄 / 性别 / BMI / 药物 / 饮食 / 批次等，跳过常数列与缺失过多的列并披露；`weight` / `height` / `waist`
  只有在名字里没有其他限定词时才算体格测量——`Plaque_weight` 是斑块样本的重量，不再被当成体重）、
  `link_by` 列表角色
- 规划器：新增 `protocol_multiomics` 模板；方法选择类问题在计划说明中写入速查表行；
  MOGONET、MintTea、JIVE、CIA、MIMOSA2（完整版）、AMON、MMETHANE、MIntO、timeOmics、
  PALM、Cooperative learning 等 15 项如实报告"未提供 + 需要什么"，不再用相似名称的
  模块顶替

**知识库与文档**

- 运行时方法库 `method_db.yaml`：21 → 58 条（全部协议模块）；解读引擎为计划中的模块
  追加方法告诫与后续建议（最多 12 条）
- 文献库 `docs/method_kb/method_kb.json`：161 → 211 条，覆盖全部 80 个注册模块；新增条目
  逐条经 Crossref / DataCite 核实（标题、年份、作者团队），记录 PMID / PMCID 与 OA 状态；
  综述本身挂在其方法表覆盖的 25 个模块下，每条的说明均对照综述原文
- 文献库全量审计（同日）：210 条 DOI 重新查询（0 处不符）；155 个 PMID、103 个 PMCID
  逐一与 PubMed / Europe PMC 记录比对，改正 3 个错误 PMID（其中 2 个来自 2026-12-05 的
  构建：Mantel 1967 应为 PMID 6018555；XGBoost（KDD 2016）不在 PubMed，原记录指向一篇
  无关论文）；49 个已存 PDF 逐一核对首页标题，全部与条目一致；arXiv 版本在条目备注中标注
- 新增 `docs/multiomics_protocol.md`（评估矩阵、需额外资源的模块评估含 mmvec、八步协议、
  五类误判、速查表、未提供清单、重复测量规则、用法、验证记录与已核实 DOI 的参考文献）；
  更新 `docs/method_review.md`、`docs/user_manual.md`（10.6）、`docs/student-guide.md`、
  `README.md`（§5）
- 真实数据证据运行：新增 `scripts/protocol_evidence_run.py`，结果与说明在
  `docs/validation/multiomics_protocol/`（Huang 2021 mBio 261 个样本 / 38 人；HMP2 / IBDMDB 446 对样本 / 106 人，
  两层 ID 不同、按设计键配对）。两套数据 × 四个剧本共 80 步全部完成
- 样例库更正：`sample_data/collections/hmp2_ibdmdb_2019/README.md` 此前写“MGX 与 MBX 共同样本 92 例”，
  按元数据实测为 473 个共享设计键、448 对可配对样本、来自 106 名受试者；“932 物种”实为各级分类单元并存
  （界 3 + 1 行 UNKNOWN / 门 15 / 纲 28 / 目 43 / 科 77 / 属 187 / 种 578，每级各合计 100%）

**测试**

- 新增 `test_protocols.py`（59）、`test_marker_clr.py`（8）、14 个新模块的单元测试、
  `test_executor_subject_collapse.py`（19，重复测量的按个体合并与告诫）与 `test_r_lock.py`（3）；`test_playbooks.py`
  扩展为用真实执行器回放四个协议剧本（含“一人一次取样”与“重复测量”两种设计键夹具）；全量 1429 通过、1 跳过
  （在后端镜像内、装上真实 mofapy2 运行；镜像未装 mofapy2 时 MOFA+ 的测试走明示的近似回退路径）
- 真实数据回放发现的缺陷各有回归测试：`test_group_safe_repeats_really_differ`、
  `test_repeats_really_differ_for_repeated_subjects`（重复交叉验证的各次折必须不同）、
  `test_repeated_subjects_permanova_permutes_by_subject`（12 次零假设抽样里自由置换几乎每次报显著、
  整个体置换保持名义水平）、`test_within_subject_factor_*`、`test_mantel_on_repeated_samples_runs_per_subject`
  （30 个互不相关的个体 × 4 次重复：不合并时 p = 0.002，合并后 p = 0.97）
- 模块执行矩阵（`scripts/module_exec_matrix.py`，80 个模块各跑一次）：76 个完成、4 个如实拒绝（缺链接表、
  非 KO 表、无已完成步骤、无种列），记录在 `docs/validation/multiomics_protocol/module_exec_matrix.json`。
  矩阵改为串行执行，并从结果里读取引擎披露（21 个模块）。矩阵曾以线程池并发运行并使解释器崩溃
  （`R_Reprotect: only 0 protected items` / 无法初始化 JIT）：排查发现进程内 R 调用里只有 `ancom_bc` 与
  mixOmics 的进程内路径持有 `R_LOCK`，`batch_correction`、`imputation`、配对 ALDEx2、`permanenta_strata`、
  `mefisto`、`rgcca`、`spiec_easi` 以及 `r_analysis` 自己的入口（DESeq2、edgeR、LEfSe、vegan、ANCOMBC、MaAsLin3）
  都不持锁——同一计划里两个互相独立的 R 步骤并发执行时就会撞上。现全部 18 个进程内 R 入口由
  `with_r_lock` 串行化（可重入；WGCNA 与 mixOmics 在子进程里，不受影响），`tests/test_r_lock.py` 静态守住。矩阵顺带暴露并修复了两处小样本行为：MiMeNet 在训练折不足 30 个样本时关闭早停并说明
  （此前以 sklearn 的“validation set is too small”报错）；SNF / iCluster 的自助重抽样在可区分样本少于簇数时
  跳过并计数（此前以 sklearn 的“need more than k samples”报错）

### 声明-现实对账（作者自查第三轮，2026-12-05）

- **R 桥接双缺陷修复**：rpy2>=3.5 下 `localconverter` 会在调用返回时把 R 命名列表转成
  `OrderedDict`，`result_r.rx2(...)` 随即 AttributeError——`permanova_strata` 的 R 路径
  从未成功过，实际一直静默降级为 skbio Python 回退；新增 `r_analysis.r_list_get/r_py`
  双形态取值助手并修复 5 处调用点（permanova_strata、r_analysis PCoA、mefisto、rgcca、
  spiec_easi），4 个服务的 R 入口补 `ensure_rpy2_thread_context()`。执行器路径现报告
  `engine: R::vegan::adonis2`（修复前 R²=null、aov_table 为空）；新增
  `tests/test_permanova_r_engine.py` 钉死 R 引擎（无 R/vegan 环境自动跳过）
- **UniFrac 披露近似**：v1 不接受系统发育树输入，距离是在模拟特征树上的 UniFrac-式值；
  每个输出携带 `tree_provenance` 披露，注册表描述与约束同步标注（APPROX 类）；
  `run_nmds_analysis` 增加退化距离矩阵守卫（全零/非有限矩阵使 sklearn SMACOF 内部
  NaN 崩溃）；`tests/test_phylogenetic_disclosure.py` 3 项钉死
- **综合 PDF 报告嵌图修复**：报告生成器此前只识别 `plot_data` 单图键，新服务的
  `plots` 多图字典被静默丢弃（0 图嵌入）；现两种键都接受、每结果最多嵌 4 图，
  容器实测 7 页 3 图
- **导出修复**：`requirements.txt` 补 `openpyxl`（此前 API 提供 xlsx 但容器缺包 500）
- **模块执行矩阵**：`scripts/module_exec_matrix.py` 补因果/效能分析域参数并新增
  engine 披露捕获；63/66 完成 + 3 个具名前置条件错误，重冻结于论文仓
- 全量测试：699 通过 697（1 个已知 Redis LRU 环境失败，1 跳过）

### 交付

- `/health` 返回版本号；前端页脚自动显示运行版本与仓库链接（用户报障时可直接引用版本）
- 新增按用户每日 LLM 调用配额 `M2B_LLM_DAILY_QUOTA`（默认 20，0 为不限）：
  按用户/匿名桶计数，重启不丢；超限后 Agent 优雅降级为规则 planner 至次日——
  保护共享 key 部署（如内网教学实例）不被单用户超支
- 根 `.env.example` 统一为指向 `docker/.env.example` 的指针，消除双模板漂移

### 质量

- 新增 LLM 配额测试 5 例；e2e 新增页脚版本显示断言
