# Changelog

本项目遵循语义化版本。首个对外发布从 v0.9.0 开始。

## [Unreleased]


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

## [v0.9.0] - 2026-11-28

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
