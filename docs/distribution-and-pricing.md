# Meta2bAnalyst 分发与服务模式建议

> 2026-11-15 · 针对三个问题：① 是否用 Docker 分发；② HKU 内网如何分发给用户；③ LLM API 成本与是否收费。

---

## 1. 现状

- 单机 Docker Compose 栈：`frontend`(nginx, :8080/:80) + `backend`(FastAPI, :8000) + `worker`(Celery) + `redis`。
- 代码与 R 环境烘焙进镜像（`meta2banalyst-backend:local`，约 5–6 GB，含 Bioconductor R 包与 headless Chrome）；数据（SQLite、上传、日志）在 named volumes 中，升级镜像不丢数据。
- 多用户体系已就绪：登录鉴权、内置课堂账号（student01–10）、每用户存储配额、可选 nginx 共享口令门。
- LLM 相关功能（planner 开放请求、解读引擎、paper2agent）经 `KIMI_API_KEY`/`KIMI_BASE_URL` 注入；无 key 时规则引擎降级，核心分析功能完全不依赖 LLM。

**结论先行：是的，继续用 Docker 分发——但从「构建分发」转向「镜像分发」。**

## 2. 分发方案对比

| 方案 | 适合谁 | 优点 | 风险/成本 |
|---|---|---|---|
| A. 源码 + compose 自行构建 | 开发者、合作实验室 | 零基建 | 首次构建 30–60 min，R 编译对环境敏感，用户失败率高 |
| B. **预构建镜像 + compose（推荐）** | 所有自部署用户 | `docker compose pull && up -d` 五分钟跑起来；版本可回溯 | 需要镜像托管（见下） |
| C. 托管 SaaS（我们运维） | 无 IT 能力的用户 | 零安装 | 我们承担服务器、LLM 成本、数据合规责任，工作量最大 |
| D. Kubernetes | 规模化以后 | 弹性伸缩 | 现阶段过度工程 |

**推荐 B 为主线，C 为远期选项。**

### 镜像托管的三个选项

1. **GitHub Container Registry (ghcr.io)**：与仓库同权限体系，`docker buildx build --push`。私有镜像用户需 `docker login ghcr.io`；公开仓库可配公开镜像。
2. **离线安装包**：`docker save meta2banalyst-backend:local meta2banalyst-frontend:local | gzip > meta2banalyst-images.tar.gz` + compose 文件 + `.env` 模板，放 Zenodo/课题组网盘。适合完全内网/无 Docker Hub 权限的用户。镜像约 5–6 GB，gzip 后 ~3 GB。
3. Docker Hub 私有仓库：免费档只有 1 个私有库，不推荐。

### 架构注意（重要）

当前镜像在 Apple Silicon 上构建，是 **linux/arm64**（headless Chrome、R 包均为 arm64 二进制）。大多数实验室服务器是 x86_64，**分发前必须做双架构构建**：

```bash
docker buildx build --platform linux/amd64,linux/arm64 \
  -f docker/backend.Dockerfile -t ghcr.io/huangshilab/meta2banalyst-backend:v0.9.0 --push .
```

amd64 的 R 层会重新编译（跨架构 QEMU 下更慢），建议在有 x86 机器上或 CI（GitHub Actions 原生 amd64 runner）里构建。这也顺带回答了"代码更新如何到达用户"：打 tag → CI 构建双架构镜像 → 用户 `docker compose pull`。

## 3. HKU 内网分发

当前状态：内网用户通过 `http://<服务器IP>:8080`（或 :80）访问，登录后使用。

建议的演进路径：

1. **近期（够用）**：固定服务器内网 IP + `M2B_BIND_ADDR=0.0.0.0`，把 IP/端口写进 docs/student-guide.md 即可。已具备。
2. **体验优化**：请学院 IT 分配内网 DNS 名（如 `meta2b.dentistry.hku.hk`），比记 IP 友好；HTTPS 用内网 CA 或自签名证书（教学场景可接受），nginx 已有反判位置可加 `listen 443 ssl`。
3. **校外访问**：默认走 **HKU VPN**（合规、零改动）。若要公网直达，需要院系审批 + HTTPS + 强制登录（已有）+ 建议开启 `M2B_ACCESS_PASSWORD` 双门；不建议自己把端口暴露到公网而不经过 IT。
4. **对外用户（非 HKU）**：走方案 B 的自部署镜像，或远期 SaaS。

## 4. LLM 成本与收费

### 成本结构

LLM 只参与三件事：① 自然语言规划（有规则引擎兜底）；② 结果生物学解读（发送的是**统计摘要**而非原始数据）；③ paper2agent 的方法学提取与映射（发送的是**论文文本**）。

两点对用户和我们都重要：

- **隐私面较好**：默认设计上原始样本数据不离开服务器，发给 LLM 的是摘要和文献文本。这一点要写进文档，是卖点。
- **成本可估算**：以 moonshot-v1-8k 量级，一次 paper2agent 全流程（plan + 解读 + 报告润色）大约几万 token，单次成本在人民币几分到几角量级；课堂教学（30 学生 × 每人几次）一个月也就几十元。**成本大头不是单价而是"无上限调用"的风险。**

### 三种成本承担模式

| 模式 | 做法 | 适合 |
|---|---|---|
| **平台方承担 + 配额** | 统一 key 放在服务端；利用已有用户体系按用户限次/限速（如每日 20 次 LLM 调用） | HKU 内网、课堂教学——**推荐现状** |
| **BYOK（用户自带 key）** | 用户设置页填自己的 API key（Kimi/OpenAI 兼容端点），存服务端会话或浏览器 | 对外自部署用户——**推荐作为下一个功能** |
| **无 LLM 降级** | 不设 key：规则 planner + 模板化解读，paper2agent 退化为手动选模块 | 完全离线/高隐私场景，已实现 |

### 是否收费？

学术工具的现实路径：

- **软件本身**：建议保持开源免费（论文引用传播 + 社区贡献的价值远大于授权费；微生物组领域先例 QIIME 2/microbiomeAnalyst 均免费）。
- **我们托管的服务**：如果要提供免安装版，LLM + 服务器是真实成本，可以收。常见做法：免费档（每月 N 次 LLM 调用 + 基础分析）+ 机构订阅（课题组团建账号、更高配额、优先支持）。**但前提是用户量起来；现在收费只会挡住早期用户。**
- **自部署用户**：软件免费，LLM 用 BYOK，成本由用户与模型商结算——我们没有收费义务，也没有成本压力。

**一句话建议：现在不收费，把 BYOK 做出来，把"平台方配额"做成配置项；未来若提供托管版再按用量收费。**

## 5. 建议路线图

1. ✅ 单机 compose 内网部署（现状）
2. BYOK 设置项（前端设置页 + 后端按用户/会话存 key）——小功能，解锁对外分发
3. GitHub Actions 双架构构建 + ghcr 推送（v0.9.0 起）+ `docker-compose.pull.yml`（用户无需构建）
4. Zenodo 离线镜像包（配合论文发表，给 code availability 一个 DOI）
5. （远期）托管版 + 配额/订阅
