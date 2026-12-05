# Meta2bAnalyst 交付设计（Delivery Design）

> 2026-11-27 · 在 [distribution-and-pricing.md](distribution-and-pricing.md)（策略层结论：镜像分发为主线）基础上，
> 定义具体的交付物、版本化、安装/升级体验与发布流程。本文档是实施依据，改动交付形态时先改这里。

---

## 1. 用户画像与交付矩阵

| 画像 | 典型环境 | 交付物 | 安装命令 |
|---|---|---|---|
| **A. HKU 内网用户**（学生、合作者） | 浏览器 | 我们运维的内网实例 | 无需安装，`http://<内网IP>:8080` |
| **B. 外部实验室自部署**（主要增长面） | 一台有 Docker 的 Linux 服务器/工作站 | 预构建镜像 + `docker-compose.pull.yml` + `.env.example` + `install.sh` | `curl -fsSL .../install.sh \| bash` |
| **C. 离线/气隙环境**（医院、企业内网） | 无法访问 ghcr | 离线镜像包（`docker save` tarball + compose + 安装脚本） | `tar xzf` 后 `./install.sh --offline` |
| **D. 开发者/贡献者** | 本机源码 | git clone + `docker/build.sh`（现状） | 见 README |

设计原则：**B 是主战场**，一切安装体验为 B 优化；C 复用 B 的产物打包；A 就是我们自己的服务器，与 B 用同一套 compose 保证「我们跑的就是用户跑的」。

## 2. 交付物清单（每次 release 产出）

| 产物 | 位置 | 说明 |
|---|---|---|
| `ghcr.io/huangshilab/meta2banalyst-backend:vX.Y.Z` (+`:latest`) | GHCR，双架构 amd64/arm64 | 后端 + Celery worker 共用镜像（含 R/Bioconductor/headless Chrome） |
| `ghcr.io/huangshilab/meta2banalyst-frontend:vX.Y.Z` (+`:latest`) | GHCR，双架构 | nginx + 前端静态产物 |
| `docker-compose.pull.yml` | 仓库 `docker/`，release 资产 | 纯拉取部署，无 build 上下文 |
| `.env.example` | `docker/`，release 资产 | 全部可配项带注释 |
| `install.sh` | 仓库根，release 资产 | 一键安装/升级（见 §4） |
| `meta2banalyst-offline-vX.Y.Z.tar.gz` | release 资产 + Zenodo | 离线包：两镜像 tar + compose + env + install.sh（`--offline`） |
| `sample-data-collections.tar.gz` | release 资产（可选下载） | 标志性研究样例库，独立于主安装（镜像内不烘焙，控制镜像体积） |
| `CHANGELOG.md` | 仓库根 | 面向用户的变更说明（不只是 commit 列表） |
| `LICENSE` | 仓库根 | **待决策**（见 §7） |

## 3. 版本化策略

- **语义化版本**：`vMAJOR.MINOR.PATCH`；首个对外发布 `v0.9.0`（论文投稿时），论文接收 + 公开仓库时 `v1.0.0`。
- **镜像标签**：每个 tag 构建 `:vX.Y.Z` 与 `:latest`；compose 默认锁 `:latest` 并在 `.env` 里支持 `M2B_VERSION=vX.Y.Z` 钉版。
- **git tag 即发布**：`git tag v0.9.0 && git push --tags` 触发 GitHub Actions 构建双架构镜像并推送 GHCR、生成离线包草稿 release。**人不手动推镜像。**
- **兼容性承诺**：v0.x 期间数据库 schema 变更必须带迁移脚本且向后兼容一个 minor 版本；named volume（`db_data`/`uploads_data`/`logs_data`）跨升级永不丢数据。
- 后端 `/api/v1/health` 返回版本号，前端页脚显示，方便用户报问题时报版本。

## 4. 首次安装体验设计（B 类用户）

目标：**5 分钟、一条命令、不要求懂 Docker。**

`install.sh` 流程（幂等，重复执行即升级）：

```
1. 检查 docker 与 compose 插件（缺失则给出官方安装链接并退出）
2. 创建/进入 ./meta2banalyst 目录
3. 下载 compose.pull.yml 与 .env.example（指定 --version 时拉对应 tag，默认 latest）
4. 首次运行：生成 .env —— AUTH_SECRET 用 openssl 随机生成；交互询问可选 KIMI_API_KEY（可跳过=无 LLM 降级模式）；询问是否开放局域网访问（M2B_BIND_ADDR）
5. docker compose pull && up -d
6. 等待健康检查通过，打印：
   - 访问地址（自动探测本机 IP）
   - 管理员初始密码查看命令（docker compose logs backend | grep admin）
   - 样例数据下载指引
```

升级体验：`./install.sh` 再跑一遍即可（pull 新镜像 → 重建容器 → volume 保留数据）。
回滚：`.env` 里把 `M2B_VERSION` 改回旧 tag 再跑 `install.sh`。

## 5. LLM 配置的三种交付形态

| 形态 | 配置位置 | 状态 |
|---|---|---|
| 平台方统一 key + 配额 | `.env` 的 `KIMI_API_KEY`（现状） | ✅ 已实现（A 类内网实例用） |
| **BYOK**：部署者在 `.env` 配自己的 key | 同上，文档化即可——自部署用户天然是 BYOK | ✅ 已实现，需写进用户文档 |
| 最终用户级 BYOK（每用户设置页填 key） | 前端设置 + 后端按用户加密存储 | ⏳ 待开发（A 类实例上让学生用自己 key 时才需要；优先级低于论文） |
| 无 LLM 降级 | 不填 key | ✅ 已实现（规则 planner + 模板解读） |

配额防超支（A 类实例）：✅ 已实现——后端按用户（含匿名桶）计 LLM 调用次数，每日上限环境变量 `M2B_LLM_DAILY_QUOTA`（默认 20，0 为不限），计数从 `llm_usage.jsonl` 惰性播种（重启不丢），超限后 Agent 降级为规则 planner 至次日（`backend/app/services/llm_client.py`）。

## 6. 发布流程（Release Checklist）

1. 全量测试绿（CI backend + frontend + e2e）
2. 更新 `CHANGELOG.md`、版本号（`backend/app/main.py` 与 `frontend/package.json`）
3. `git tag vX.Y.Z && git push --tags`
4. Actions 自动：构建 amd64+arm64 镜像 → 推 GHCR → 生成离线包 → 建 draft release
5. 人工：检查 draft release 资产、写 release notes、发布
6. 内网服务器升级：`./install.sh` 重跑
7. 论文接收后：离线包传 Zenodo 拿 DOI，写进 Data Availability

> 注意：GitHub Actions 的 amd64 runner 上构建 arm64 走 QEMU，R 包编译会非常慢（可能 1–3 小时）。
> 若不可接受，备选方案：arm64 镜像在课题组 Mac Studio 上本地构建后 `docker buildx --push`（同一 tag 多架构 manifest 合并）。

## 7. 决策记录（2026-11-28 已拍板）

1. **LICENSE：MIT**（已添加到仓库根；主要用户是外部用户，最大化传播）。
2. **GHCR 镜像可见性**：仓库已公开。GHCR 包首次推送后默认为 private，需在
   GitHub 包设置里改为 public（Settings → Packages → Change visibility），
   改后外部用户可匿名 `docker pull`。
3. **收费**：软件 MIT 免费；LLM 走 BYOK（部署者自备 key，与模型商自行结算）；
   我们不收费；远期若做托管 SaaS 再按用量收费。
4. **首个版本**：v0.9.0（2026-11-28，论文投稿期 public beta）；论文接收时 v1.0.0。
5. **遥测**：暂不做（学术用户敏感；未来如需则显式 opt-in）。
