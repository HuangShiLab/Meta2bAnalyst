# Meta2bAnalyst — 试用指南（Docker）

面向**第一次把平台跑起来的人**：在自己机器上用 Docker 启动，用示例数据走一遍，知道哪些现象是设计如此。
完整的功能说明见 [README](README.md)，逐页操作见[用户手册](docs/user_manual.md)。

---

## 1. 前置条件

- Docker Desktop（或 Docker Engine）+ Docker Compose v2（`docker compose` 子命令）
- 用预构建镜像（推荐）：能访问 `ghcr.io`，几分钟装好，首次下载约 2.7 GB
- 从源码构建：约 20 GB 可用磁盘（基础镜像 6.4 GB、构建缓存约 8 GB、后端镜像 11.4 GB）；R 包从源码编译，首次构建在一台 16 核的
  Apple Silicon Mac 上实测 14 分钟（前端镜像 20 秒），核数少的机器更久

## 2. 启动

预构建镜像（Linux / macOS，amd64 / arm64）：

```bash
curl -fsSL https://raw.githubusercontent.com/HuangShiLab/Meta2bAnalyst/main/install.sh | bash
cd meta2banalyst            # 装到当前目录下；--version v0.9.0 装指定版本，--help 看全部选项
```

不能联网的机器（内网机房）用 Release 页的离线包（仅 linux/amd64）：下载 `meta2banalyst-offline-vX.Y.Z.tar.gz.part*` 的全部分卷，
`cat` 合并、`tar xzf` 解开、`docker load -i …/images.tar.gz` 导入后，在包目录里运行 `./install.sh --offline`；详见 README 的常见问题。

或从源码构建：

```bash
git clone https://github.com/HuangShiLab/Meta2bAnalyst.git
cd Meta2bAnalyst
cp docker/.env.example docker/.env        # 填 AUTH_SECRET（openssl rand -hex 32）与 ADMIN_PASSWORD
docker compose -f docker/docker-compose.yml up --build -d
```

打开 <http://localhost:8080>。后端就绪的标志是 `backend` 为 healthy（源码构建：`docker compose -f docker/docker-compose.yml ps`；
预构建镜像：`docker compose -f docker-compose.pull.yml --env-file .env ps`），或 `curl -s http://localhost:8080/health` 返回 `{"status":"healthy",…}`。
API 文档在 <http://localhost:8000/docs>（只有从源码构建的部署会公布 8000 端口）。

预构建镜像的管理员随机密码在首次启动的后端日志里：`docker compose -f docker-compose.pull.yml --env-file .env logs backend | grep -i -A2 admin`。

端口默认只绑定 `127.0.0.1`，只有本机能访问（源码构建同时绑定 8080 与 80 两个端口）。要让局域网访问：预构建镜像在安装时加 `--lan`，
源码构建在 `docker/.env` 里设 `M2B_BIND_ADDR=0.0.0.0`。

停止与清数据（预构建镜像把 `-f` 后面换成 `docker-compose.pull.yml --env-file .env`）：

```bash
docker compose -f docker/docker-compose.yml down       # 停止，保留数据
docker compose -f docker/docker-compose.yml down -v    # 连同数据库与上传文件一起删除
```

## 3. 登录

平台默认要求登录（`AUTH_REQUIRED`）。访客（*Continue as guest*）只能浏览页面，载入 demo 或上传数据都需要账号。

| 账号 | 来源 |
|---|---|
| `admin` | 用户表为空时创建；密码是 `.env` 里的 `ADMIN_PASSWORD`，没设则是启动日志里打印一次的随机密码：源码构建 `docker compose -f docker/docker-compose.yml logs backend \| grep -i admin`，预构建镜像在安装目录里 `docker compose -f docker-compose.pull.yml --env-file .env logs backend \| grep -i admin` |
| `student01`–`student10` | 课堂账号，仅在 `SEED_STUDENT_ACCOUNTS=true` 时创建。**模板里是 `false`**，所以照上面的步骤部署没有这些账号；需要时在 `.env` 里改成 `true` 并设 `STUDENT_ACCOUNT_PASSWORD`（不填则为内置默认 `Meta2b-2026`），再让后端重建：源码构建 `docker compose -f docker/docker-compose.yml up -d`，预构建镜像在安装目录里 `docker compose -f docker-compose.pull.yml --env-file .env up -d` |

首次登录后请修改密码（My Data 页）。

## 4. 用示例数据走一遍

**最快**：登录后进 Upload 页 → *Example Data* 标签 → 点一个 demo 数据集，平台会新建会话并上传全部文件，随后出现绿色的 *Data Ready* 卡片：

| 数据集 | 内容 | 形状 |
|---|---|---|
| Microbiome | 属水平丰度表 + 元数据（Huang et al., mBio 2021） | 45 × 261 |
| Metabolome | 代谢物丰度表 + 元数据 | 1125 × 261 |
| Multi-omics | 以上两张表 + 合并的元数据 | |
| Multi-site Multi-omics | 唾液 + 尿液，各一张物种表、四张代谢组表、各部位元数据 | 101 名受试者 |

**跑一个分析**：*Data Ready* 卡片点 *Microbiome Analysis* → 在 *Analysis Parameters* 里选 Analysis Sub-type = Alpha Diversity、Group Column = `Group` → **Run Analysis** →
右侧出现 *Alpha Diversity Boxplot*、*Statistics*（各指数的检验方法与 p 值）与 *Data Table*，右上角可下载 PNG / SVG / CSV / PDF。

**按管线试**：Upload 页 → *Upload Now* → 选管线（2bRAD-M / QIIME 2 / BIOM / Mothur / MetaPhlAn / HUMAnN3）→ *Load example files for this pipeline* → *Upload & Use*。示例文件在 `backend/examples/`。

上传完成后：

- *Microbiome Analysis* 进入物种水平分析页；
- *Data Inspection* 查看数据检查（样本是否与元数据对上、每个样本的测序量、稀疏度），再依次进入过滤与标准化页。

## 5. 自检

后端日志（预构建镜像把 `-f` 后面换成 `docker-compose.pull.yml --env-file .env`）：

```bash
docker compose -f docker/docker-compose.yml logs backend --tail 200
```

后端测试（在镜像里跑，本机不需要 R）。源码构建后在本机构建的镜像里跑：

```bash
docker build -f docker/backend.Dockerfile -t meta2banalyst-backend:local .
docker run --rm -v "$PWD/backend/app:/app/app:ro" -v "$PWD/backend/tests:/app/tests:ro" -w /app \
  -e REDIS_URL=redis://127.0.0.1:1/0 -e CELERY_BROKER_URL=memory:// -e CELERY_RESULT_BACKEND=cache+memory:// \
  meta2banalyst-backend:local python -m pytest tests -q -p no:cacheprovider
```

用预构建镜像时不必构建：把仓库里的测试挂进已发布的镜像（测试目录要对应镜像的版本，例如先 `git checkout v0.9.0`）：

```bash
docker run --rm -v "$PWD/backend/tests:/app/tests:ro" -w /app \
  -e REDIS_URL=redis://127.0.0.1:1/0 -e CELERY_BROKER_URL=memory:// -e CELERY_RESULT_BACKEND=cache+memory:// \
  ghcr.io/huangshilab/meta2banalyst-backend:v0.9.0 python -m pytest tests -q -p no:cacheprovider
```

端到端测试（需要平台在运行，源码构建或预构建镜像都可以；**不要**对配置了真实大语言模型密钥的栈运行 `paper2agent.spec.ts`）：

```bash
cd frontend && npm ci && E2E_BASE_URL=http://localhost:8080 npx playwright test \
  e2e/upload.spec.ts e2e/modules.spec.ts e2e/playbooks.spec.ts e2e/paper_saved_plan.spec.ts --workers=1
```

## 6. 请留意这些行为（都是有意为之）

| 现象 | 原因 |
|---|---|
| 上传返回 **422**，提示 *Could not read … was not added to the session* | 文件读不懂（不是表格、只有表头、编码错误）或数据类型选错；文件不会进入会话，改正后重传 |
| 差异分析对多组变量返回 **400**，要求指定 `comparisons` | 不默认“取前两组”静默比较；请显式指定，如 `"comparisons": ["T4","T9"]` |
| UniFrac / PICRUSt2 功能预测返回 **400** | 分别需要系统发育树和真实的 KO 参考表，上传数据里都没有；默认停用并说明替代做法 |
| 结果里有 `is_approximation: true` | 该结果来自 Python 近似而非原始实现，**不可以按原方法名报告**（LEfSe、MaAsLin3） |
| 结果里有 `engine` 字段 | `R::DESeq2` 表示真的跑了 R 包；`python-approx::*` 表示是近似；`python::spiec-easi` 表示按 SPIEC-EASI 步骤写的 Python 实现（镜像里没有 R 包 SpiecEasi） |
| 分析返回 400 和一段说明 | 数据不支持这项分析（缺分组列、缺受试者列、需要两层而只有一层……）；说明里写了需要什么 |
| 用 Jaccard 距离做肠型分析报错 | 有些数据每个样本都含全部特征，Jaccard 距离全为 0；换 Bray-Curtis |

本镜像内置 R，所以 DESeq2 / edgeR / ANCOM-BC / WGCNA / mixOmics 是真实执行的（可在结果的 `engine` 字段确认）。Microbiome 页的 **ALDEx2-style** 页签是例外：它是平台自己的检验（Python：单次 CLR + t 检验），不调用 R 包，结果标 `python::aldex2-style` 并显示近似提示；分组列有三个及以上水平（如样例数据的 `Visit`）时，页面的 Run 按钮保持禁用，直到你选好参照组和比较组，或在 Test Method 里显式选 Kruskal-Wallis；需要真正的 ALDEx2 时用 Agent 的配对差异检验（`paired_aldex2`，需要原始计数）。

## 7. Agent 页

- 大语言模型是可选的：`docker/.env` 里不填密钥时，Agent 使用基于规则的规划器和模板化解读，所有分析模块照常可用。
  填入任意 OpenAI 兼容接口的密钥（`KIMI_API_KEY` / `KIMI_BASE_URL` / `KIMI_MODEL`，或 `LLM_PROVIDER` 预设）后启用自然语言规划与解读
- 每个用户每天的大语言模型调用次数默认 20 次（`M2B_LLM_DAILY_QUOTA`）；用完后当天退回规则规划器
- 生成的论文段落里凡是 `[方括号]` 的字段都是平台无法知道的实验事实，必须自己填；伦理声明不会自动生成
- “从论文到计划”需要论文 PDF；已收录的论文使用事先保存的计划，不调用大语言模型接口

## 8. 报 bug 时请附上

```bash
docker compose -f docker/docker-compose.yml logs backend --tail 200 > backend.log
```

连同触发问题的步骤（上传的文件类型、所在页面、填写的参数）一起提交到 [GitHub Issues](https://github.com/HuangShiLab/Meta2bAnalyst/issues)。
**不要**附上 `docker/.env` 或任何密钥。

---

## 附：不用 Docker 的本地开发

```bash
# 后端
cd backend && python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload           # http://localhost:8000

# 前端（Node 22）
cd frontend && npm ci && npm run dev    # http://localhost:5173
```

这种方式**不装 R**，DESeq2 等需要 R 包的方法会返回 400 说明未安装——这是预期行为，不是 bug。
