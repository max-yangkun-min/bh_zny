# Blade Hub

Skill 注册中心服务。扫描指定目录下的 `SKILL.md` 文件，提供搜索、查询、版本管理、上传、下载等 HTTP API。

## 特性

- **多组织支持** - 同时管理多个组织的 skill，通过 `org/skill_name` 命名空间隔离
- **版本管理** - 每个 skill 支持多版本，可指定 release 版本
- **中文搜索** - jieba 分词 + BM25 全量打分，可选 Embedding 语义搜索（本地模型或远程 API）
- **候选过滤搜索** - 支持在指定候选集内搜索，归一化基于候选集内分数分布
- **实时更新** - watchdog 递归监听 skills 目录，文件变化自动更新索引
- **上传发布** - 通过 API 上传 zip 包创建新版本，自动创建 skill 目录
- **一键下载** - 将 skill 文件夹打包为 zip 下载
- **Web 前端** - 内置 React 前端，支持组织筛选、搜索、版本浏览

## 快速开始

```bash
# 使用 uv（推荐）
uv sync
cp .env.example .env  # 编辑配置
uv run python -m blade_hub

# 或使用 pip
pip install -e .
cp .env.example .env
python -m blade_hub
```

也可通过命令行参数指定 skill 路径：

```bash
uv run python -m blade_hub --paths ./data/org_a/skills ./data/org_b/skills
```

### 本地统一登录

`blade_hub` 在没有 `configs/oauth_config.yaml` 时会自动禁用认证，方便单独开发和只读调试。需要与 Blade Agent 联调统一登录时，只启动一套 Casdoor：使用 `/Users/4paradigm/github/blade-agent/docker-compose.casdoor.yml`，不要同时启动本仓库的 Casdoor。

```bash
# 1. 在 blade-agent 仓库启动共享 Casdoor
cd /Users/4paradigm/github/blade-agent
CASDOOR_MACHINE_IP=localhost uv run python scripts/render_casdoor_bootstrap.py
docker compose -f docker-compose.casdoor.yml up -d

# 2. 在 blade_hub 仓库启用本地 OAuth 模板
cd /Users/4paradigm/github/blade_hub
OAUTH_CONFIG_YAML_PATH=configs/oauth_config.local.yaml uv run python -m blade_hub
```

共享 Casdoor 默认监听 `http://localhost:9000`，预置用户为 `admin / blade123` 和 `user / blade123`。OAuth callback 始终走后端端口：Blade Agent 使用 `8020`，Blade Hub 使用 `8010`；前端开发端口 `5927/6173` 不需要写进 Casdoor。

本仓库的 `docker-compose.casdoor.yml` 只适合单独调试 Blade Hub。两项目联调时如果各自启动一套 Casdoor，即使用户名密码相同，也不是同一个登录系统。

## 目录结构

每个 skill 路径须指向名为 `skills` 的目录，其父目录名作为组织名：

```
data/
├── org_a/
│   └── skills/          ← BLADE_HUB_SKILL_PATHS 中的路径
│       ├── skill-foo/
│       │   ├── metadata.json
│       │   └── versions/
│       │       └── 1.0.0/
│       │           └── SKILL.md
│       └── skill-bar/
└── org_b/
    └── skills/
        └── ...
```

## API

| 接口 | 说明 |
|------|------|
| `GET /skills?limit=100&offset=0&org=xxx` | 列出 skill（支持分页和组织过滤） |
| `GET /skills/search?q=关键词&limit=10&candidates=id1&candidates=id2` | 搜索 skill（可选候选集过滤） |
| `GET /skills/orgs` | 列出所有组织 |
| `GET /skills/{org}/{name}` | 获取 skill 详情 |
| `GET /skills/{org}/{name}/versions` | 列出版本 |
| `GET /skills/{org}/{name}/versions/{version}` | 获取指定版本详情 |
| `POST /skills/{org}/{name}/versions/{version}` | 上传新版本（zip） |
| `PUT /skills/{org}/{name}/release` | 设置 release 版本 |
| `GET /skills/{org}/{name}/files` | 列出文件 |
| `GET /skills/{org}/{name}/files/{path}` | 读取文件内容 |
| `GET /skills/{org}/{name}/download` | 下载 skill（zip） |
| `GET /health` | 健康检查 |

## 配置

通过环境变量或 `.env` 文件配置，详见 `.env.example`。除 `OAUTH_CONFIG_YAML_PATH` 外，后端配置均使用 `BLADE_HUB_` 前缀。

**服务地址不在这张表里**——它们走服务表（一张表、两个投影，见
[线上部署改造 · 阶段一](docs/online-deployment-phase1.md)）：

| 变量 / 文件 | 投影 | 说明 |
|------|------|------|
| `BLADE_SERVICE_GITEA_URL` | 内部 | Gitea 地址；配了=gitea 模式，留空=本地文件夹模式 |
| `BLADE_SERVICE_OAUTH_URL` | 内部 | blade-oauth 内网地址：委托取 PAT、license 门、公开配置与托管资源 |
| `BLADE_SERVICE_OS_URL` | 内部 | blade-os 内网地址 + 部署能力总开关；空=solution 部署端点 503 |
| `BLADE_SERVICE_HUB_URL` | 内部 | 本服务的内网地址，blade-os 据此回拉方案归档；部署时缺则 503 |
| `BLADE_ENDPOINTS_FILE` | 公开 | 公开服务表路径，默认 `/etc/blade/endpoints.json`；经 `GET /config.json` 下发给浏览器（`no-store`）。模板见 `configs/endpoints.example.json` |

公开表提供 `services.agent`（技能编辑 / 方案对话 / 资源 AI 辅助入口，空=全隐藏）与
`services.os`（「上传镜像」跳转，空=隐藏）。表里的值必须是带 scheme 与 host 的绝对
http(s) URL，非法值当「未配置」。

缺公开表文件时**默认不投影**：只有显式 `BLADE_ENV=dev|development|local|test` 才允许
临时用内部表顶替（并打一行开发警告）。未设或写成 `prod`/`online` 一律按生产处理。

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `BLADE_HUB_HOST` | `0.0.0.0` | 监听地址 |
| `BLADE_HUB_PORT` | `8010` | 监听端口 |
| `BLADE_HUB_CORS_ORIGINS` | `["http://localhost:5173", ...]` | 前端 CORS 允许源（JSON 数组或逗号分隔）。跨域调用使用具体协议、域名和端口，通配符 `*` 会被忽略。 |
| `BLADE_ENABLE_API_DOCS` | 关闭 | 在进程环境或 `.env` 设为 `true` 并重启可开放 Swagger、ReDoc 和 OpenAPI JSON。用 `/api/health` 和 `/api/ready` 做探测。 |
| `BLADE_HUB_MAX_FILE_READ_BYTES` | `3145728` | 网页预览单文件正文的上限（3MB；不限制下载） |
| `BLADE_HUB_AUTH_DB_PATH` | `./data/auth.db` | 用户 / oauth 账号 / 加密 PAT 库 |
| `BLADE_HUB_RESOURCES_DB_PATH` | `./data/resources.db` | 用户私有 resource 元数据 + 凭据库 |
| `OAUTH_CONFIG_YAML_PATH` | `./configs/oauth_config.yaml` | blade-auth-client OAuth YAML（**无前缀**）；文件不存在则 auth 禁用 |
| `BLADE_HUB_GITEA_ADMIN_TOKEN` | 空 | Gitea site-admin token：bootstrap 预置、匿名浏览兜底、自建模式建号签 PAT |
| `BLADE_HUB_GITEA_HTTP_TIMEOUT` | `10` | Gitea 请求超时（秒） |
| `BLADE_HUB_PAT_ENCRYPTION_KEY` | 空 | 加密落库用户 Gitea PAT 的 Fernet 密钥；gitea 模式必配 |
| `BLADE_HUB_PRESETS_YAML_PATH` | `./configs/presets.yaml` | 预置 org/skill 清单；文件不存在则跳过 bootstrap |
| `BLADE_HUB_BO_INTERNAL_SECRET` | 空 | 调 bo 内部接口的共享密钥（X-Internal-Secret）；与 `BLADE_SERVICE_OAUTH_URL` 同配才启用委托模式 |
| `BLADE_HUB_LICENSE_SERVICE_TOKEN` | 空 | blade-oauth 服务间 key；用于 license 校验与 Hub Logo，OAuth 侧需 `license:read, asset:read` |
| `BLADE_HUB_BLADE_OS_SERVICE_TOKEN` | 空 | blade-os service token（Bearer） |
| `BLADE_HUB_BLADE_OS_HTTP_TIMEOUT` | `15` | blade-os 请求超时（秒） |
| `BLADE_HUB_LOCAL_DATA_PATH` | `./data/local` | 本地文件夹模式根目录（skills/ + solutions/） |
| `BLADE_HUB_APP_VERSION` | 空 | 镜像版本号（CI 由 git tag 注入），侧边栏展示 |

Hub 通过 `BLADE_SERVICE_OAUTH_URL` 实时查询 bo 的 `hub.company_skill.manage` 和
`hub.pool_featured.manage` 动作权限。部署时将 `BLADE_HUB_LICENSE_SERVICE_TOKEN` 对应的
服务 Key 绑定到 bo 中的 `blade-hub` 应用，并在现有 scopes 之外授予
`authorization:check` 和 `authorization:publish:hub`。旧版 bo 缺少授权接口时，Hub
会自动沿用原有的令牌角色和组织目录判定。新版 bo 拒绝服务 Key 时，相关管理权限关闭。

前端生产产物一律打同源 `/api`（FastAPI 同源托管 + 反代），不再有 build 时的 API 前缀变量。dev 联调用 shell 或 `web/.env` 设置代理目标（这些 `VITE_` 变量不进生产 bundle）：

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `VITE_API_TARGET` | `http://localhost:${BLADE_HUB_PORT:-8010}` | Vite dev server `/api` 与 `/config.json` 代理目标（仅 dev） |

## 搜索机制

1. BM25 和 Embedding 分别对全部 skill 全量打分
2. 如指定 `candidates`，先过滤到候选集
3. 各自 min-max 归一化到 [0, 1]
4. 加权合并：`score = bm25_weight × bm25 + embedding_weight × embedding`
5. 按合并分数降序取 top_k 返回
