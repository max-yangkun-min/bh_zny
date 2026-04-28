# Skill Registry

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
uv run python -m skill_registry

# 或使用 pip
pip install -e .
cp .env.example .env
python -m skill_registry
```

也可通过命令行参数指定 skill 路径：

```bash
uv run python -m skill_registry --paths ./data/org_a/skills ./data/org_b/skills
```

### 本地统一登录

`skill_registry` 在没有 `configs/oauth_config.yaml` 时会自动禁用认证，方便单独开发和只读调试。需要与 Blade Agent 联调统一登录时，只启动一套 Casdoor：使用 `/Users/4paradigm/github/blade-agent/docker-compose.casdoor.yml`，不要同时启动本仓库的 Casdoor。

```bash
# 1. 在 blade-agent 仓库启动共享 Casdoor
cd /Users/4paradigm/github/blade-agent
CASDOOR_MACHINE_IP=localhost uv run python scripts/render_casdoor_bootstrap.py
docker compose -f docker-compose.casdoor.yml up -d

# 2. 在 skill_registry 仓库启用本地 OAuth 模板
cd /Users/4paradigm/github/skill_registry
OAUTH_CONFIG_YAML_PATH=configs/oauth_config.local.yaml uv run python -m skill_registry
```

共享 Casdoor 默认监听 `http://localhost:9000`，预置用户为 `admin / blade123` 和 `user / blade123`。OAuth callback 始终走后端端口：Blade Agent 使用 `8020`，Skill Registry 使用 `8010`；前端开发端口 `5927/6173` 不需要写进 Casdoor。

本仓库的 `docker-compose.casdoor.yml` 只适合单独调试 Skill Registry。两项目联调时如果各自启动一套 Casdoor，即使用户名密码相同，也不是同一个登录系统。

## 目录结构

每个 skill 路径须指向名为 `skills` 的目录，其父目录名作为组织名：

```
data/
├── org_a/
│   └── skills/          ← SKILL_REGISTRY_SKILL_PATHS 中的路径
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

通过环境变量或 `.env` 文件配置，详见 `.env.example`。除 `OAUTH_CONFIG_YAML_PATH` 外，后端配置均使用 `SKILL_REGISTRY_` 前缀。

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `SKILL_REGISTRY_SKILL_PATHS` | `["./data/skills"]` | skill 目录路径列表（JSON 数组） |
| `SKILL_REGISTRY_USER_SKILL_PATH` | `./data/users` | 用户私有 skill 根目录 |
| `SKILL_REGISTRY_HOST` | `0.0.0.0` | 监听地址 |
| `SKILL_REGISTRY_PORT` | `8010` | 监听端口 |
| `SKILL_REGISTRY_EMBEDDING_PROVIDER` | `none` | Embedding 模式：`none` / `local` / `openai` |
| `SKILL_REGISTRY_EMBEDDING_MODEL` | `BAAI/bge-small-zh-v1.5` | 本地 Embedding 模型路径 |
| `SKILL_REGISTRY_OPENAI_API_KEY` | 空 | OpenAI 兼容 Embedding API Key |
| `SKILL_REGISTRY_OPENAI_BASE_URL` | 空 | OpenAI 兼容 API Base URL |
| `SKILL_REGISTRY_OPENAI_EMBEDDING_MODEL` | `text-embedding-3-small` | OpenAI 兼容 Embedding 模型名 |
| `SKILL_REGISTRY_BM25_WEIGHT` | `0.4` | BM25 搜索权重 |
| `SKILL_REGISTRY_EMBEDDING_WEIGHT` | `0.6` | Embedding 搜索权重 |
| `SKILL_REGISTRY_SIMILARITY_THRESHOLD` | `0.9` | 发布时相似度检查阈值（0 禁用） |
| `SKILL_REGISTRY_SIMILARITY_CHECK_STRICT` | `false` | 相似度检查失败时是否阻止发布 |
| `SKILL_REGISTRY_INCREMENTAL_EMBEDDING` | `true` | 是否增量更新 Embedding 索引 |
| `SKILL_REGISTRY_USE_POLLING` | `false` | 文件监听使用轮询模式 |
| `SKILL_REGISTRY_DEBOUNCE_MS` | `500` | 文件变化去抖时间（毫秒） |
| `SKILL_REGISTRY_CORS_ORIGINS` | `["http://localhost:5173", ...]` | CORS 允许的源（JSON 数组或逗号分隔） |
| `SKILL_REGISTRY_AUTH_DB_PATH` | `./data/auth.db` | 用户与授权关系 SQLite 数据库 |
| `OAUTH_CONFIG_YAML_PATH` | `./configs/oauth_config.yaml` | blade-auth-client OAuth YAML 配置路径 |
| `SKILL_REGISTRY_MAX_UPLOAD_BYTES` | `52428800` | 单次上传 zip 最大字节数 |
| `SKILL_REGISTRY_MAX_ZIP_FILES` | `500` | 上传 zip 最大文件数 |
| `SKILL_REGISTRY_MAX_ZIP_UNCOMPRESSED_BYTES` | `209715200` | 上传 zip 解压后最大总字节数 |
| `SKILL_REGISTRY_MAX_FILE_READ_BYTES` | `2097152` | API 读取普通文件最大字节数 |
| `SKILL_REGISTRY_MAX_SKILL_MD_BYTES` | `1048576` | 解析 `SKILL.md` 最大字节数 |
| `SKILL_REGISTRY_DB_PATH` | `./data/tool_registry.db` | 资源/工具注册中心 SQLite 数据库 |
| `SKILL_REGISTRY_HEALTH_CHECK_INTERVAL` | `300` | 资源健康检查间隔（秒） |
| `SKILL_REGISTRY_HEALTH_CHECK_TIMEOUT` | `10` | 单次健康检查超时（秒） |
| `SKILL_REGISTRY_HEALTH_CHECK_LOG_RETAIN` | `100` | 每个资源保留的健康检查日志条数 |

前端开发配置不要放在仓库根目录 `.env`，避免被后端 Settings 当作未知字段读取。需要时可通过 shell 或 `web/.env` 设置：

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `VITE_API_TARGET` | `http://localhost:${SKILL_REGISTRY_PORT:-8010}` | Vite dev server `/api` 代理目标 |
| `VITE_API_BASE_URL` | 空 | 前端构建产物运行时请求的 API 前缀；为空表示同源 |

Embedding 支持三种模式：
- `none` - 纯 BM25（默认，无需额外依赖）
- `local` - 本地模型（需安装 `uv sync --extra local-embedding` 或 `pip install -e ".[local-embedding]"`）
- `openai` - OpenAI 兼容 API（需安装 `uv sync --extra openai` 或 `pip install -e ".[openai]"`）

## 搜索机制

1. BM25 和 Embedding 分别对全部 skill 全量打分
2. 如指定 `candidates`，先过滤到候选集
3. 各自 min-max 归一化到 [0, 1]
4. 加权合并：`score = bm25_weight × bm25 + embedding_weight × embedding`
5. 按合并分数降序取 top_k 返回
