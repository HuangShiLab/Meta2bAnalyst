# Meta2bAnalyst 工作交接（2026-11-29，方法学 Agent 第 1–5 轮后）

> 本文档面向接手继续工作的 AI / 开发者。读完这份 + `docs/agent_state.md` 即可接续。
> 最新状态以 git main 分支为准。

## 0. 项目一句话

Meta2bAnalyst：多组学（微生物组×代谢组）AI-agent 分析平台，FastAPI 后端 +
React 前端 + Docker Compose 部署；核心特色是 paper2agent（上传论文 PDF/方法文本
→ LLM 映射到平台模块 → 用户确认 → 在真实数据上执行 → 出图表和报告）。

- 仓库：`/Users/macstudio/Downloads/meta2banalyst`（GitHub: HuangShiLab/Meta2bAnalyst，公开，main 分支）
- 后端运行中：`http://localhost:8080/api/v1`（docker compose，容器名 meta2banalyst-backend-1）
- 测试账号：student01 / Meta2b-2026；登录 `POST /auth/login` 返回字段 `token`
- Agent 模块数：**61**（`GET /agent/modules` 可查）

## 1. 已完成的 4 轮工作

### 第 1 轮（commit c2ee48c + b5bf3f0）
- 建立方法学侦察体系：`docs/agent_state.md`（每轮记录）、`docs/requirement_pool.md`
  （11 条需求）、`docs/method_review.md`（60+ 方法覆盖版图）、`docs/literature_pool/`（5 张文献卡）
- 工作流 A 上线：paper2agent 的 unmatched_analyses 可一键提交为用户需求
  （`backend/app/services/feature_requests.py` + `POST /agent/feature-requests` +
  `scripts/aggregate_feature_requests.py` 聚合成需求池标记区）

### 第 2 轮（commit 8dd2885）—— 两个 P0 模块
- `dysbiosis_index`（MD-index，Gao 2026）：MW 双组筛选富集/减少特征 → log 丰度比指数；
  参考组自动识别（control/healthy 启发式，显式标签优先）
- `bidirectional_mediation`（Zhang 2026 核心方法）：Spearman 三联体预筛（上限 50）→
  双向 OLS a·b + bootstrap CI（默认 500 次）→ BH-FDR + CI 不含 0 双条件 → Sankey；
  横断面非因果披露写在 statistics.interpretation
- 各 7 项测试，含已知真值信号回收

### 第 3 轮（commit fe5177a）—— P0 清空
- `opls_da`（Gao 2026 代谢组事实标准）：容器 R 无 ropls → 纯 Python NIPALS 实现
  （Trygg & Wold 2002），provenance 披露非 ropls；R2Y/Q2Y + 置换检验 + VIP + S-plot
- 11 项测试：植入分离 R2Y>0.7/Q2Y>0.5/置换 p<0.1，无信号不显著（防过拟合误报）

### 第 4 轮（commit 31bc292）—— paper2agent 闭环验证
- **llm_client 429 退避重试**：Retry-After 头优先，否则 10/30/60s 有界退避
  （仅 429/5xx，独立计数）；持续限流诚实报错。6 项单测（test_llm_client_retry.py）
- **Zhang 2026 固化进 CI 回归**：`backend/tests/fixtures/paper_plans/zhang2026_multisite.json`
  （13 章节 → 7 步计划），`TestZhang2026Plan` 3 项真实执行：中介步骤在植入
  genus→metabolite→phenotype 链上回收显著正向路径；GBDT/相关网络/报告全通
- plan-from-paper 目录守卫：LLM 提示词模块目录必须含三个新模块（防回归弄丢）

### 第 5 轮 —— gbdt_interaction 上线（平台第 60 模块）
- `cross_site_omics.gbdt_interaction_analysis`：Zhang 2026 "GBDT with
  interaction factors"——折内方差预选（降序）+ 乘积交互（Spearman≥0.3 对预筛 +
  **训练折中心化**，防非零均值线性项淹没交互项）+ 置换重要性三组分解
  （a_only/b_only/interaction + CI）+ **单侧 R²>0 t 检验**（双侧会把一致负 R²
  误判显著）。executor 双路径：site 列拆 gut×oral→代谢组（论文原生）或
  target_column 表型建模。`_detect_subject_column` 候选扩充 Host_ID 等。
- Zhang fixture 升级：60 subjects×(gut+oral)=120 样本论文原生设计，8 步计划，
  TestZhang2026Plan 改 class 级共享单次执行；7 项新单测。
- 测试基线更新与遗留事项见 `docs/agent_state.md` 第 5 轮记录。

### 第 5b 轮 —— LLM 多提供商 + live 捕获
- `llm_client` 泛化：`LLM_PROVIDER` 预设（kimi/**bigmodel**/deepseek/openai）
  + 通用 `LLM_*` 变量 + `LLM_EXTRA_BODY`；legacy KIMI_* 仅 provider=kimi 时
  生效。bigmodel 预设默认关 thinking（glm-4.7 reasoning 会吃光 max_tokens）。
  当前生效：**glm-4.7 @ open.bigmodel.cn**（key 在 docker/.env，gitignored）。
  切回 Kimi：docker/.env 改 `LLM_PROVIDER=kimi` 后 `docker compose up -d backend`。
- Zhang 2026 live 捕获完成（12 步，gbdt_interaction 被正确选中），fixture
  吸收 live 发现升为 9 步；捕获与比对归档 `docs/paper2agent_captures/`。
- **注意**：`up -d` 重建容器会丢所有 cp 进去的代码——恢复用
  `docker compose up -d --force-recreate backend` 后
  `docker cp backend/app/. meta2banalyst-backend-1:/app/app/`（合并式，
  不要 `cp backend/app backend:/app/app`，会嵌套成 /app/app/app）。

## 2. 测试基线

- **573 passed / 1 failed（已知 Redis LRU 环境用例 test_lru_cache_eviction，与代码无关）/ 1 skipped**
- 全量约 18 分钟（paper2agent 回归 GBDT 密集）；可分层优化（加 slow 标记）——未做
- 跑法：见 §4 命令

## 3. 进行中 / 待办（按优先级）

1. ~~Zhang 2026 live plan-from-paper 捕获~~ **✅ 第 5b 轮完成**（LLM 换
   bigmodel glm-4.7 后 11.5s 捕获；12 步全映射，含 gbdt_interaction；
   详见 `docs/paper2agent_captures/zhang2026_diff.md`，fixture 已吸收
   live 发现的 cross_site_permanova 步骤成为 9 步版）。
2. **每 2 天进展汇报定时任务**：已向用户说明会消耗 API 额度，**等用户确认**后创建
   （local_conversation，低峰时段，默认停用）。
3. **P1 候选**：metabolite_class_enrichment（需 HMDB 注释）、
   differential_prevalence、mimosa2（先精读全文评估 AGORA/KEGG 参考库分发成本）、
   enterotype JSD 增强
4. GHCR 包公开性：v0.9.0 分发前置，待用户在 GitHub 包设置操作

## 4. 环境操作要点（重要，踩过坑）

```bash
# compose 命令必须加此前缀（避免本机 KIMI_* 环境变量污染）
env -u KIMI_BASE_URL -u KIMI_MODEL -u KIMI_API_KEY docker compose -f docker/docker-compose.yml <cmd>

# 容器内代码不是挂载的！改完代码必须 cp 进去再重启
... cp backend/app/services/xxx.py backend:/app/app/services/xxx.py
... cp backend/tests/test_xxx.py backend:/app/tests/test_xxx.py
... restart backend && sleep 8

# 测试（容器内跑；全量 ~18min 超过前台 300s 上限，用 nohup 后台 + 查日志）
... exec -T backend python -m pytest tests/test_xxx.py -q
... exec -T backend sh -c 'nohup python -m pytest tests/ -q > /tmp/full_regression.log 2>&1 &'

# ⚠️ cp 服务代码后必须 restart backend：pytest/探针是 exec 新进程能看到新代码，
# 而 uvicorn 是常驻进程，不重启就一直跑旧代码（巡检踩过：API 层 plan-from-paper
# 一直 422 截断，restart 后 10s 成功）。docker cp 目录必须用合并式
# `docker cp src/. dst:/app/app/`；up -d 重建会丢全部 cp 的代码与 /app/tests。

# API 层功能巡检（16 项，覆盖目录/规划/paper2agent/端到端，可重复用）
python3 scripts/agent_functional_check.py

# 前端改动后必须验证
cd frontend && npm run lint && npm run build
```

- 容器有 R 4.4.2 + ANCOMBC + maaslin3 + mixOmics；**无 ropls、MMUPHin、RGCCA、SpiecEasi、PyTorch**
  （对应模块有降级路径，provenance 披露）
- 数据朝向契约：session 表是 **features×samples**；samples×features 的服务在 executor 里用 `df.T`；
  `data_type="metabolome"` 参数可让单层模块路由到代谢组层
- 模块上线三件套（缺一不可）：`MODULE_REGISTRY` 条目 + `executor._MODULE_FUNCTIONS` 分派 +
  `planner.MODULE_KEYWORDS` 中英文关键词；双组比较模块加进 `_REFERENCE_MODULES`

## 5. 关键文件地图

| 用途 | 路径 |
|---|---|
| 每轮工作记录（接手先读） | `docs/agent_state.md` |
| 需求池（P0 已清空，P1×5 P2×3） | `docs/requirement_pool.md` |
| 方法覆盖版图 | `docs/method_review.md` |
| 文献卡片（Zhang/Gao 两篇 P0 精读） | `docs/literature_pool/` |
| 模块注册表 | `backend/app/agent/module_registry.py` |
| 执行器分派 + 参数归一化 | `backend/app/agent/executor.py` |
| 关键词路由 | `backend/app/agent/planner.py` |
| paper2agent 核心 | `backend/app/services/paper_to_plan.py` |
| paper2agent CI 回归 + 论文 fixtures | `backend/tests/test_paper2agent_regression.py`、`backend/tests/fixtures/paper_plans/` |
| Zhang 2026 方法全文（/tmp，重启即失，尽快归档） | `/tmp/p0_paper1_methods.txt`（Gao: p0_paper2） |

## 6. 自主授权规则（用户已确认，接手者继承）

- 全流程自主执行（精读/登记/设计/开发/测试/文档），**禁止中途请示**，轮末统一中文汇报
- 优先级：①高频用户缺口 ②P0 论文方法落地 ③method_review ❌ 空白 ④发表相关工程质量
- 唯一暂停情形：不可恢复操作（删数据/重置库/force-push）、真实用户数据或生产变更、
  需要真实账号/密钥/**付费资源**（定时任务消耗 API 额度即属此类——必须等用户确认）
- 角色全文已固化为 skill：`meta2banalyst-methodology`

## 7. 论文叙事素材（写 manuscript 可用）

- 59 模块 × 关键词路由 × paper2agent 闭环；Zhang 2026 13 章节→7 步自动串联+真实执行
- CI 回归 5 篇论文 fixtures（huang2021/lloydprice2019/zhou2019/shibl2025/zhang2026）
- unmatched_analyses → 用户需求池的反馈飞轮（工作流 A）是差异化卖点
- 中介分析非因果披露、opls_da 自研实现 provenance——方法学严谨性叙事
