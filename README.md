# Skill Registry

Skill 注册中心服务。扫描指定目录下的 `SKILL.md` 文件，提供搜索、查询、下载三个 HTTP API。

## 特性

- **中文搜索** - jieba 分词 + BM25，可选 Embedding 语义搜索（本地模型或远程 API）
- **实时更新** - watchdog 监听文件变化，自动更新索引
- **一键下载** - 将 skill 文件夹打包为 zip 下载

## 快速开始

```bash
pip install -e .
cp .env.example .env  # 编辑配置
python -m skill_registry
```

## API

| 接口 | 说明 |
|------|------|
| `GET /skills/search?q=关键词&limit=10` | 搜索 skill |
| `GET /skills/{id}` | 获取 skill 详情 |
| `GET /skills/{id}/download` | 下载 skill（zip） |
| `GET /health` | 健康检查 |

## 配置

通过环境变量或 `.env` 文件配置，详见 `.env.example`。

Embedding 支持三种模式：
- `none` - 纯 BM25（默认，无需额外依赖）
- `local` - 本地模型（需安装 `pip install -e ".[local-embedding]"`）
- `openai` - OpenAI 兼容 API（需安装 `pip install -e ".[openai]"`）
