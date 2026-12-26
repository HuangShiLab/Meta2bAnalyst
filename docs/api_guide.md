# Meta2bAnalyst API 使用指南

面向用脚本调用 Meta2bAnalyst 后端的用户：登录 → 建会话 → 上传 → 分析 → 取结果 → 导出。
下面每条命令都在部署好的栈上逐条运行过（2026-12-26）；参数名以运行中后端的 OpenAPI 为准。

---

## 目录

1. [API 概述](#1-api-概述)
2. [认证](#2-认证)
3. [会话](#3-会话)
4. [上传](#4-上传)
5. [检查、过滤、标准化](#5-检查过滤标准化)
6. [分析](#6-分析)
7. [导出](#7-导出)
8. [Agent](#8-agent)
9. [工作流](#9-工作流)
10. [完整 Python 示例](#10-完整-python-示例)
11. [错误处理](#11-错误处理)

---

## 1. API 概述

| 项目 | 说明 |
|---|---|
| API 前缀 | `/api/v1` |
| 源码构建的部署 | `http://localhost:8000/api/v1/…`（后端直接公布 8000 端口）或 `http://localhost:8080/api/v1/…`（经前端 Nginx 代理） |
| 预构建镜像的部署 | 只有 `http://localhost:8080/api/v1/…`（后端端口不公布） |
| 交互式文档 | Swagger UI <http://localhost:8000/docs>、ReDoc <http://localhost:8000/redoc>、规范 `http://localhost:8000/openapi.json`——仅源码构建的部署 |
| 健康检查 | `GET /health` → `{"status":"healthy","service":"meta2banalyst-api","version":"…"}` |
| 请求 / 响应 | JSON；上传用 `multipart/form-data` |
| 规模 | 107 个操作：认证 7、会话 5、异步分析任务 5、上传 5、检查 / 过滤 / 标准化 4、分析 45、株水平异步任务 4、导出 3、Agent 23、工作流 4、根与健康检查 2 |

### HTTP 状态码

| 状态码 | 含义 |
|---|---|
| 200 / 201 / 204 | 成功 / 已创建（会话、上传、分析任务、导出）/ 已删除 |
| 400 | 分析拒绝输入（缺分组列、需要两层数据、未知的检验名……），`detail` 里是一句可以据以行动的说明 |
| 401 / 403 | 未登录或令牌失效 / 访问他人的私有会话 |
| 404 | 会话、任务或文件不存在 |
| 413 | 超出配额或单文件上限（单文件 100 MB、每账号 500 MB） |
| 422 | 请求体不合要求；上传时也表示文件读不懂（见[上传](#4-上传)） |

---

## 2. 认证

除登录、健康检查和文档外，所有接口都要在请求头带令牌：`Authorization: Bearer <token>`。
不带令牌的访客只能读取无主的共享会话，不能建会话或上传。

```bash
# 换取令牌
curl -s -X POST http://localhost:8080/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"student01","password":"…"}'
# → {"token":"…","user":{"username":"student01","role":"student",…}}

TOKEN=<上一步的 token>

# 当前用户与存储用量
curl -s http://localhost:8080/api/v1/auth/me -H "Authorization: Bearer $TOKEN"
curl -s http://localhost:8080/api/v1/auth/me/usage -H "Authorization: Bearer $TOKEN"
# → {"used_bytes":…,"quota_mb":500,"session_count":…}
```

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/auth/login` | `{"username","password"}` → `{"token","user"}`；密码错返回 401 |
| GET | `/auth/me` | 当前用户 |
| GET | `/auth/me/usage` | 存储用量与配额 |
| POST | `/auth/change-password` | `{"old_password","new_password"}`（新密码至少 6 位） |
| GET / POST | `/auth/users` | 管理员：列出 / 创建用户（`{"username","password"[,"role","quota_mb"]}`） |
| DELETE | `/auth/users/{user_id}` | 管理员：删除用户；其会话保留为共享会话 |

---

## 3. 会话

一个会话（session）装一次分析所需的全部文件。上传前必须先建会话。

```bash
curl -s -X POST http://localhost:8080/api/v1/sessions \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"my first session"}'
# → {"id":"3dabebef-…","name":"my first session","status":…,"file_count":0,…}（201）

SID=<上一步的 id>
curl -s "http://localhost:8080/api/v1/sessions?skip=0&limit=100" -H "Authorization: Bearer $TOKEN"
# → {"sessions":[…],"total":N}

curl -s http://localhost:8080/api/v1/sessions/$SID -H "Authorization: Bearer $TOKEN"
curl -s -X PUT http://localhost:8080/api/v1/sessions/$SID -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"name":"renamed"}'
curl -s -X DELETE http://localhost:8080/api/v1/sessions/$SID -H "Authorization: Bearer $TOKEN"   # → 204，连同文件一起删除
```

| 方法 | 路径 | 说明 |
|---|---|---|
| POST / GET | `/sessions` | 创建 / 列出自己的会话（`skip`、`limit` 分页） |
| GET / PUT / DELETE | `/sessions/{id}` | 读取 / 改名与描述 / 删除 |

---

## 4. 上传

每个文件一次 `multipart/form-data` 请求，带 `file` 与 `file_type`。

```bash
curl -s -X POST http://localhost:8080/api/v1/sessions/$SID/upload \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@Matched_microbes_abd_261.tsv" -F "file_type=microbiome"
# → {"file_id":…,"file_type":"microbiome","original_name":…,"row_count":45,"column_count":261,"sample_count":261,…}（201）
```

| `file_type` | 内容 |
|---|---|
| `microbiome`（或 `feature_table`；`biom` / `shared` / `metaphlan` / `humann3` 也按特征表读入） | 菌群或任意特征的丰度表 |
| `metabolome` | 代谢物丰度表 |
| `function` | 功能基因表（KO 基因家族或通路） |
| `strain` | Strain2bScan 输出的长表（`sample_id`、`species`、`strain`、`abundance`） |
| `metadata` | 分组元数据（第一列样本 ID） |
| `taxonomy` | 分类注释表 |

- **方向**：样本在行或在列都可以，平台用元数据里的样本 ID 判定；多部位数据每个部位的表和元数据各传一次
- **读不懂的文件当场拒绝（422）**，不进入会话：
  `{"detail":"Could not read 'junk.tsv' as a microbiome table: the file parsed to a table with 0 rows. The file was not added to the session. …"}`
- 限额：单文件 100 MB、每个会话 10 个文件、每个账号 500 MB
- 已上传的文件：`GET /sessions/{id}/files` → `{"files":[…]}`

大文件可分片：`POST /sessions/{id}/upload-chunk`（`chunk`、`upload_id`、`chunk_index`、`total_chunks`、`file_type`、`original_filename`）
→ `POST /sessions/{id}/upload-chunk-complete`；进度 `GET /api/v1/uploads/{upload_id}/progress`。

---

## 5. 检查、过滤、标准化

```bash
# 数据检查：维度、样本名、测序量、稀疏度
curl -s http://localhost:8080/api/v1/sessions/$SID/inspect -H "Authorization: Bearer $TOKEN"
# → {"session_id":…,"file_id":…,"sample_count":261,"feature_count":45,"sample_names":[…],"summary":{"value_scale":…,"mean_reads_per_sample":…,"sparsity":…}}

# 元数据的列名与样本 ID
curl -s http://localhost:8080/api/v1/sessions/$SID/metadata/columns -H "Authorization: Bearer $TOKEN"

# 过滤（只保留在至少 5 个样本中出现的特征）
curl -s -X POST http://localhost:8080/api/v1/sessions/$SID/filter -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"min_samples":5}'
# → {"row_count_before":45,"row_count_after":…,"samples_removed":…,"features_removed":…,"status":"success"}

# 标准化
curl -s -X POST http://localhost:8080/api/v1/sessions/$SID/normalize -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"method":"relative"}'
```

| 参数 | 过滤 `/filter` | 标准化 `/normalize` |
|---|---|---|
| 低丰度 | `min_samples`（默认 1）、`min_abundance`、`abundance_method`（`prevalence` / `mean` / `median`） | — |
| 低方差 | `variance_remove_ratio`（0–1）、`variance_based`（`iqr` / `sd` / `cv`） | — |
| 其他 | `max_features`、`sample_filter`、`feature_filter` | `method`（`relative` / `tss` / `css` / `tmm` / `rarefaction`）、`target_depth`（rarefaction）、`log_transform` |

这几步只作用于菌群特征表；各分析接口自己会做所需的变换，跳过它们也可以。

---

## 6. 分析

### 统一的模式：提交 → 轮询 → 取结果

每个 `/analyze/*` 接口都是 `POST`，请求体形如：

```json
{"group_column": "Group", "parameters": {"…": "…"}, "comparisons": ["T1", "T4"], "reference_group": null}
```

响应是 **201 + 任务对象**（小表同步算完时 `status` 已是终态，大表交给后台 worker）：

```json
{"job_id": 710, "job_type": "alpha", "status": "pending", "parameters": {…}, "result_data": null, …}
```

```bash
# 提交 Alpha 多样性（按 Group 分组，Shannon 与 Chao1）
curl -s -X POST http://localhost:8080/api/v1/sessions/$SID/analyze/alpha-diversity \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"group_column":"Group","parameters":{"indices":["shannon","chao1"]}}'

JOB=<返回的 job_id>

# 轮询状态：pending / running 时继续等
curl -s http://localhost:8080/api/v1/sessions/$SID/jobs/$JOB/status -H "Authorization: Bearer $TOKEN"
# → {"job_id":710,"status":"success",…}   失败时 {"status":"failed","message":"…原因…"}

# 取结果
curl -s http://localhost:8080/api/v1/sessions/$SID/jobs/$JOB/result -H "Authorization: Bearer $TOKEN" -o result.json
```

- **终态**：`success` 或 `completed` 表示完成（任务由 worker 执行时状态取自 Celery，写作 `success`；同步完成或结果已落库时写作 `completed`），`failed` 表示失败，原因在 `message` 里
- **结果**：`result_data`（统计量 `statistics`、逐样本或逐特征的表 `data` / `all_features`、`engine` 等来源信息）、`plot_data`（Plotly 图）、`download_url`
- **异步阈值**：超过 1000 个特征或 100 个样本的表交给后台 worker（worker 不在线时回退为同步执行）
- **如实拒绝**：数据不支持的分析返回 400（同步路径）或任务 `failed`（worker 路径），说明里写需要什么。例如
  `{"detail":"Metadata with valid group_column is required"}`、
  `{"detail":"Column 'Visit' has 7 groups (T1, …); pairwise testing needs exactly 2. Set `comparisons` to the two groups you want to compare, e.g. \"comparisons\": [\"T1\", \"T4\"]."}`

### 各分析接口与专有参数

| 接口（`POST /sessions/{id}/analyze/…`） | `parameters` 里常见的键 |
|---|---|
| `alpha-diversity` | `indices`（默认 `shannon`、`simpson`、`chao1`、`observed`、`pielou`；另有 `inversesimpson`、`ace`）、`test_method`、`subject_column`；顶层 `group_column` |
| `beta-diversity`、`pcoa`、`nmds` | `metric`（`braycurtis`、`jaccard`、`euclidean`、`manhattan`、`aitchison`；`unifrac` 会被拒绝：没有系统发育树） |
| `permanova`、`anosim` | `metric`、`n_permutations`、`subject_column`（同一受试者多次取样时按个体限制置换） |
| `differential` | `test_method`：`ttest`、`wilcoxon`（=`mannwhitney`）、`deseq2`、`edger`、`ancombc`、`lefse`、`maaslin3`（大小写不敏感）；未知的名字返回 400 与支持列表。两组以上用顶层 `comparisons: [参照, 比较]`；LEfSe / MaAsLin3 需要 `allow_approximation: true` |
| `random-forest`、`lefse`、`heatmap`、`network`、`correlation`、`pathway`、`functional-prediction`、`phylogenetic`、`hierarchical-clustering`、`advanced-dimred`、`source-tracking`、`rarefaction`、`taxonomy-bar`、`core-microbiome`、`library-size`、`stacked-bar` | 见 Swagger UI 里各接口的字段说明 |
| `metabolomics`、`cross-omics`、`sparse-cca`、`rda`、`o2pls`、`mofa`、`diablo`、`aldex2`、`songbird`、`enterotype`、`wgcna` | 同上；`aldex2` 顶层 `comparisons` 指定两组 |
| `multisite-pcoa`、`multisite-permanova`、`multisite-markers`、`multisite-temporal`、`multisite-network-compare` | 多部位分析；页面对应 Multi-site |
| `strain/composition`、`strain/alpha`、`strain/beta`、`strain/differential`、`strain/dominance`、`strain/replacement` | 株水平（同步风格：201 + 结果） |

差异分析的三种结局（同一份数据）：

```text
POST …/analyze/differential  {"group_column":"Visit","parameters":{"test_method":"wilcoxon"}}
  → 400  Column 'Visit' has 7 groups …; pairwise testing needs exactly 2. Set `comparisons` …
POST …/analyze/differential  {"group_column":"Visit","comparisons":["T1","T4"],"parameters":{"test_method":"wilcoxon"}}
  → 201  job（成功后 result_data.group1 = "T1"，group2 = "T4"）
POST …/analyze/differential  {"group_column":"Group","parameters":{"test_method":"kruskal"}}
  → 400  Unknown differential test_method 'kruskal'. Supported: t-test, wilcoxon (Mann-Whitney), deseq2, edger, ancombc, lefse, maaslin3. …
```

### 通用的任务接口（旧式，供队列式调用）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/sessions/{id}/analysis` | `{"analysis_type":"alpha",…}` 入队；`analysis_type` 必须是能运行的任务类型（`alpha`、`beta`、`differential`、`pcoa`、`nmds`、`heatmap`、`permanova`、`anosim`、`lefse`、`random_forest`、`network`、`correlation`、`pathway`、`metabolomics`、`sparse_cca`、`rda`、`o2pls`），否则 422 |
| POST | `/sessions/{id}/analysis/{job_id}/run` | 运行入队的任务 |
| GET | `/sessions/{id}/analysis/{job_id}` | 任务状态 |
| GET | `/sessions/{id}/jobs/{job_id}/status`、`/result` | 状态 / 结果 |
| POST / GET | `/sessions/{id}/strain-analysis`、`/strain-analysis/{job_id}/run`、`/strain-jobs/{job_id}/status`、`/result` | 株水平的异步提交、运行、状态、结果（`analysis_type`：`strain_profile`、`strain_comparison`、`strain_pcoa`、`ani_matrix`、`phylogeny`） |

---

## 7. 导出

```bash
# 导出当前特征表：201 + download_url，再 GET 取文件
curl -s -X POST http://localhost:8080/api/v1/sessions/$SID/export \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"format":"csv"}'
# → {"export_id":"…_data_csv","export_type":"data","format":"csv","file_size":40061,
#    "download_url":"/api/v1/sessions/<id>/export/download?export_id=…_data_csv&file=data_export.csv","status":"success"}

curl -s "http://localhost:8080$DOWNLOAD_URL" -H "Authorization: Bearer $TOKEN" -o data_export.csv

# 完整 PDF 报告：直接返回 PDF（application/pdf）
curl -s -X POST http://localhost:8080/api/v1/sessions/$SID/export/report \
  -H "Authorization: Bearer $TOKEN" -o report.pdf
```

| `export_type` | `format` | 说明 |
|---|---|---|
| `data`（默认） | `csv`、`tsv`、`txt`、`xlsx`、`json`、`biom` | 当前特征表；`file_id` 指定某个文件 |
| `metadata` | 同上 | 元数据 |
| `result` | `csv`（默认）、`json` 等 | 某个任务的结果（`job_id`） |
| `report` | `pdf` | 报告；也可以直接用 `POST /sessions/{id}/export/report`（无请求体） |

`data` / `metadata` / `report` 的格式与类型不匹配时返回 400 并列出支持的格式。
图表的 PNG / SVG 不经后端：页面上的下载按钮在浏览器里渲染；`export_type: "plot"` 是给自带图数据的调用方用的（要在 `parameters` 里提供图数据），只传 `job_id` 不会成功。

---

## 8. Agent

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/agent/modules` | 80 个模块，按五类分组：`{"modules":[…],"categories":…,"total":80}` |
| GET | `/agent/playbooks`、`/agent/playbooks/{id}` | 9 个剧本 |
| POST | `/agent/playbooks/{id}/instantiate` | `{"session_id":…,"column_mapping":{…}}` → 按元数据实例化剧本：`plan`、`resolved_roles`（认出的分组 / 协变量列）、`corrections`、`skipped_steps`、`next_step` |
| GET | `/agent/templates`、`/agent/protocols`、`/agent/protocols/{id}`、`/agent/method-selector` | 模板、八步协议、方法选择速查表 |
| POST | `/agent/plan` | `{"query":…,"session_id":…,"use_llm":false}` → 计划（`steps`、`notes`、`suggestions`、`unavailable_methods`） |
| POST | `/agent/execute` | `{"session_id":…,"plan":…}` → **SSE 事件流**（`text/event-stream`）：`plan_accepted`、`step_start`、`step_complete` / `step_error`、`complete` |
| POST | `/agent/analyze` | 一步完成：`{"query":…,"session_id":…,"use_llm":false}` → 计划与各步结果 |
| POST | `/agent/interpret`、`/agent/write-paper`、`/agent/write-paper/full`、`/agent/plan-from-paper` | 解读、论文段落草稿、从论文到计划 |
| GET | `/agent/knowledge/search`、`/agent/knowledge/paper-cards`、`/agent/knowledge/paper-cards/{pmid}` | 知识库 |

`use_llm`：未配置大语言模型、或显式传 `false` 时用基于规则的规划器，不产生外部调用。规则规划器在没有点名分组列时会沿用默认分组列（有 `Visit` 用 `Visit`，否则用检测到的时间列）——执行前请核对计划里每一步的 `group_column`。

```bash
curl -s -X POST http://localhost:8080/api/v1/agent/plan -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"query\":\"Shannon alpha diversity by Group\",\"session_id\":\"$SID\",\"use_llm\":false}" > plan.json
curl -s -N -X POST http://localhost:8080/api/v1/agent/execute -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"session_id\":\"$SID\",\"plan\":$(cat plan.json)}"
```

---

## 9. 工作流

Workflow Builder 页保存的计划。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET / POST | `/workflows` | 列出自己的 / 保存 `{"name":…,"plan":{…}[,"description":…,"layout":[…]]}` |
| GET / DELETE | `/workflows/{id}` | 读取 / 删除 |

---

## 10. 完整 Python 示例

只用标准库；在部署好的栈上逐行运行通过。

```python
import json
import time
import urllib.error
import urllib.request
import uuid

BASE = "http://localhost:8080"        # 源码构建的部署也可以用 http://localhost:8000
API = f"{BASE}/api/v1"


def call(method, path, token=None, body=None, raw=None, content_type=None, timeout=300):
    """返回 (status, data)。4xx / 5xx 不抛异常，交给调用方按 detail 处理。"""
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(API + path, method=method, data=data)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if content_type:
        req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def upload(token, sid, file_type, path):
    """multipart/form-data：file + file_type。"""
    boundary = uuid.uuid4().hex
    name = path.rsplit("/", 1)[-1]
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file_type\"\r\n\r\n{file_type}\r\n"
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode() + open(path, "rb").read() + f"\r\n--{boundary}--\r\n".encode()
    status, data = call("POST", f"/sessions/{sid}/upload", token, raw=body,
                        content_type=f"multipart/form-data; boundary={boundary}")
    assert status == 201, (status, data)


def download(token, url):
    """download_url 已经是相对站点的路径（以 /api/v1 开头），不要再拼 API 前缀。"""
    req = urllib.request.Request(BASE + url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def wait_for_job(token, sid, job_id, timeout=600):
    """轮询到终态：success / completed 为完成，failed 为失败。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, data = call("GET", f"/sessions/{sid}/jobs/{job_id}/status", token)
        state = json.loads(data)["status"]
        if state in ("success", "completed"):
            return json.loads(call("GET", f"/sessions/{sid}/jobs/{job_id}/result", token)[1])
        if state == "failed":
            raise RuntimeError(json.loads(data).get("message") or "analysis failed")
        time.sleep(2)
    raise TimeoutError(f"job {job_id} did not finish in {timeout}s")


# 1. 登录
status, data = call("POST", "/auth/login", body={"username": "student01", "password": "…"})
assert status == 200, data
token = json.loads(data)["token"]

# 2. 建会话
sid = json.loads(call("POST", "/sessions", token, {"name": "api example"})[1])["id"]
try:
    # 3. 上传菌群表与元数据（先传哪个都可以）
    upload(token, sid, "microbiome", "Matched_microbes_abd_261.tsv")
    upload(token, sid, "metadata", "Matched_metadata_261.tsv")

    # 4. 数据检查
    status, data = call("GET", f"/sessions/{sid}/inspect", token)
    print(json.loads(data)["sample_count"], "samples")          # 261

    # 5. Alpha 多样性（按 Group 分组）
    status, data = call("POST", f"/sessions/{sid}/analyze/alpha-diversity", token,
                        {"group_column": "Group", "parameters": {"indices": ["shannon", "chao1"]}})
    assert status == 201, data
    result = wait_for_job(token, sid, json.loads(data)["job_id"])
    print(result["result_data"]["statistics"]["shannon_pvalue"])  # 0.0157…

    # 6. 差异分析：两组直接比较
    status, data = call("POST", f"/sessions/{sid}/analyze/differential", token,
                        {"group_column": "Group", "parameters": {"test_method": "wilcoxon"}})
    assert status == 201, data
    diff = wait_for_job(token, sid, json.loads(data)["job_id"])
    print(diff["result_data"]["group1"], "vs", diff["result_data"]["group2"])

    # 7. 导出特征表（201 + download_url）
    status, data = call("POST", f"/sessions/{sid}/export", token, {"format": "csv"})
    assert status == 201, data
    status, blob = download(token, json.loads(data)["download_url"])
    assert status == 200 and blob.startswith(b"Microbes,")

    # 8. PDF 报告（直接返回文件）
    status, pdf = call("POST", f"/sessions/{sid}/export/report", token)
    assert status == 200 and pdf.startswith(b"%PDF")
finally:
    call("DELETE", f"/sessions/{sid}", token)                  # 204
```

---

## 11. 错误处理

| 现象 | 含义 | 怎么办 |
|---|---|---|
| 401 `Not authenticated` | 令牌无效或过期（后端重启且未设 `AUTH_SECRET` 会令全部令牌失效） | 重新登录 |
| 401 `Sign in to upload or modify your own data` | 以访客身份建会话或上传 | 先登录 |
| 403 `You do not have access to this session` | 访问他人的私有会话 | 用自己的会话 |
| 404 `Session … not found` | 会话 ID 不对，或已被删除 | 核对 `$SID` |
| 413 | 超出单文件上限或账号配额（500 MB） | 删掉不用的会话（My Data 页或 `DELETE /sessions/{id}`） |
| 422 `Could not read '…' … The file was not added to the session` | 文件读不懂，或数据类型选错 | 按 `detail` 里的提示改正后重传 |
| 400 + 一句说明 | 数据不支持这项分析 | 按 `detail` 补上列、指定 `comparisons`，或换一个分析 |
| 任务 `failed`，`message` 有原因 | worker 路径上的同一类拒绝 | 同上 |
| 500 | 后端内部错误 | `docker compose -f docker/docker-compose.yml logs backend --tail 200`，并到 [Issues](https://github.com/HuangShiLab/Meta2bAnalyst/issues) 报告 |

报问题时请附上触发的步骤（接口、请求体、文件类型），**不要**附上 `docker/.env` 或任何密钥。
