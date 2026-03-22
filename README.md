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

通过环境变量或 `.env` 文件配置（前缀 `SKILL_REGISTRY_`），详见 `.env.example`。

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `SKILL_PATHS` | `["./data/skills"]` | skill 目录路径列表（JSON 数组） |
| `HOST` | `0.0.0.0` | 监听地址 |
| `PORT` | `8000` | 监听端口 |
| `EMBEDDING_PROVIDER` | `none` | Embedding 模式：`none` / `local` / `openai` |
| `EMBEDDING_MODEL` | `BAAI/bge-small-zh-v1.5` | 本地 Embedding 模型路径 |
| `BM25_WEIGHT` | `0.4` | BM25 搜索权重 |
| `EMBEDDING_WEIGHT` | `0.6` | Embedding 搜索权重 |
| `SIMILARITY_THRESHOLD` | `0.9` | 发布时相似度检查阈值（0 禁用） |
| `API_KEY` | 空 | 写操作 API Key（空则不鉴权） |
| `USE_POLLING` | `false` | 文件监听使用轮询模式 |
| `DEBOUNCE_MS` | `500` | 文件变化去抖时间（毫秒） |
| `CORS_ORIGINS` | `["http://localhost:5173", ...]` | CORS 允许的源 |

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
