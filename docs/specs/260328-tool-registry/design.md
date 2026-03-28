# 技术设计：Tool Registry — 多协议工具注册发现与探活

## 架构概览

在现有 Skill Registry 的 FastAPI 应用中新增 Tool 模块，与 Skill 完全独立。Tool 使用 SQLite 持久化（通过 SQLModel），Skill 保持文件系统不变。

```mermaid
graph TB
    subgraph "FastAPI App"
        SR[Skill Router<br>/skills/*]
        TR[Tool Router<br>/tools/*]
        SE[Search Engine<br>BM25 + Embedding]
        HC[Health Checker<br>后台定时任务]
    end

    subgraph "Storage"
        FS[文件系统<br>SKILL.md + metadata.json]
        DB[(SQLite<br>tool_providers + tools)]
    end

    subgraph "External Services"
        MCP[MCP Servers]
        OA[OpenAPI Services]
        N8N[n8n Instances]
        DIFY[Dify Instances]
    end

    SR --> FS
    TR --> DB
    SE --> FS
    SE --> DB
    HC --> MCP
    HC --> OA
    HC --> N8N
    HC --> DIFY
    TR --> MCP
    TR --> OA
    TR --> N8N
    TR --> DIFY
```

## 技术栈与选型

| 组件 | 选型 | 理由 |
|------|------|------|
| ORM | SQLModel | 已使用 Pydantic，SQLModel 天然兼容，轻量 |
| 数据库 | SQLite (aiosqlite) | 零部署依赖，单文件，适合当前规模 |
| 定时任务 | asyncio.Task | 内置于 FastAPI lifespan，无需额外依赖 |
| MCP 客户端 | mcp (官方 SDK) | 官方 Python SDK 已处理协议细节（JSON-RPC、SSE 事件流、会话管理） |
| OpenAPI 解析 | pyyaml + json | 已有 pyyaml 依赖，无需新增库。仅解析顶层 paths，不做深层 $ref 解析 |
| 数据库迁移 | Alembic | 多协议字段差异大，schema 演进确定性高，需要真正的迁移方案 |

### 新增依赖

```toml
# pyproject.toml 新增
"sqlmodel>=0.0.22",
"aiosqlite>=0.20",
"httpx>=0.27",
"mcp>=1.0",
"alembic>=1.14",
```

## 数据库设计

### 表结构

```mermaid
erDiagram
    tool_providers {
        int id PK
        string provider_type "mcp | openapi | n8n | dify"
        string name "用户自定义名称"
        string description "描述"
        string normalized_url "归一化后的服务地址 (UNIQUE with provider_type)"
        string config_json "协议特定配置(JSON，不含密钥)"
        string secrets_json "加密或脱敏的密钥信息"
        string openapi_spec_cache "OpenAPI 原文缓存（仅 openapi 类型）"
        string health_status "healthy | unhealthy | unknown"
        string health_message "最后一次探活的详细信息/错误"
        string last_checked_at "ISO timestamp"
        string tags "逗号分隔标签"
        string created_at
        string updated_at
    }

    tools {
        int id PK
        int provider_id FK
        string tool_key "Provider 内唯一标识 (UNIQUE with provider_id)"
        string name "工具名称"
        string description "工具描述"
        string input_schema_json "JSON Schema"
        string extra_json "协议特定额外信息"
        string created_at
        string updated_at
    }

    health_check_logs {
        int id PK
        int provider_id FK
        string status "healthy | unhealthy"
        string message "详细信息/错误原因"
        int latency_ms "探活耗时"
        string checked_at "ISO timestamp"
    }

    tool_providers ||--o{ tools : "has many"
    tool_providers ||--o{ health_check_logs : "has many"
```

### 唯一约束

- `tool_providers`: `UNIQUE(provider_type, normalized_url)` — 防止重复注册
- `tools`: `UNIQUE(provider_id, tool_key)` — Provider 内工具不重复
  - MCP: `tool_key` = 工具名
  - OpenAPI: `tool_key` = `{method}:{path}`
  - n8n/Dify: `tool_key` = `"default"`（1:1 关系）

### URL 归一化规则

注册时对 URL 进行归一化后存储到 `normalized_url`：
1. 转小写 host
2. 去除尾部 `/`
3. 去除默认端口（http:80, https:443）
4. 去除 query string 和 fragment
5. OpenAPI 特殊处理：如果以 `/openapi.json` 或 `/openapi.yaml` 结尾，剥离后缀存储 base URL

### `config_json` 各协议存储内容（不含密钥）

**MCP:**
```json
{ "transport": "streamable_http" }
```

**OpenAPI:**
```json
{ "openapi_url": "http://localhost:8000/openapi.json" }
```

**n8n:**
```json
{ "http_method": "POST", "instance_url": "https://n8n.example.com" }
```

**Dify:**
```json
{ "app_mode": "workflow", "response_modes": ["blocking", "streaming"] }
```

### `secrets_json` — 密钥单独存储

**n8n:** `{ "api_key": "..." }`
**Dify:** `{ "app_api_key": "app-xxx" }`

API 响应中密钥做 mask 处理（只显示前4后4位），日志中禁止打印此字段。

### `tools.extra_json` 各协议存储内容

**MCP Tool:** `{}` （MCP 工具信息已完整存储在 name/description/input_schema）

**OpenAPI Tool:**
```json
{
  "method": "POST",
  "path": "/api/users",
  "operation_id": "createUser"
}
```

**n8n Tool:** `{}` （n8n workflow 注册时整个 provider 就是一个工具）

**Dify Tool:** `{}` （同上，一个 Dify App 就是一个工具）

## 需要修改/新增的文件清单

### 后端（新增）

| 文件 | 说明 |
|------|------|
| `skill_registry/database.py` | SQLite 引擎初始化、session 管理 |
| `skill_registry/tool_models.py` | SQLModel 表定义（ToolProvider, Tool） |
| `skill_registry/tool_schemas.py` | API 请求/响应的 Pydantic 模型 |
| `skill_registry/providers/base.py` | BaseProvider 抽象基类 |
| `skill_registry/providers/mcp.py` | MCP 连接、list_tools、探活 |
| `skill_registry/providers/openapi.py` | OpenAPI 拉取、解析、探活 |
| `skill_registry/providers/n8n.py` | n8n webhook 验证、探活 |
| `skill_registry/providers/dify.py` | Dify API 元数据拉取、探活 |
| `skill_registry/tool_registry.py` | Tool CRUD 操作、Provider 管理 |
| `skill_registry/health_checker.py` | 后台定时健康检查任务 |
| `skill_registry/routers/tools.py` | Tool API 路由 |
| `tests/test_tool_registry.py` | Tool 注册的单元测试 |
| `tests/test_providers.py` | 各 Provider 的单元测试 |
| `tests/test_health_checker.py` | 健康检查的单元测试 |
| `tests/test_tool_search.py` | Tool 搜索的单元测试 |

### 后端（修改）

| 文件 | 修改内容 |
|------|----------|
| `skill_registry/main.py` | 注册 tool router、启动 DB 初始化和健康检查任务 |
| `skill_registry/config.py` | 新增 Tool 相关配置项 |
| `skill_registry/search/engine.py` | 搜索引擎增加 Tool 索引支持 |
| `skill_registry/search/bm25.py` | BM25 支持混合 Skill+Tool 文档 |
| `skill_registry/models.py` | SearchResult 增加 `type` 字段 |
| `pyproject.toml` | 新增依赖 |

### 前端（新增）

| 文件 | 说明 |
|------|------|
| `web/src/pages/ToolListPage.tsx` | Tool 列表页 |
| `web/src/pages/ToolDetailPage.tsx` | Tool Provider 详情页 |
| `web/src/pages/ToolRegisterPage.tsx` | Tool 注册页（动态表单） |
| `web/src/api/toolClient.ts` | Tool API 客户端 |
| `web/src/api/toolTypes.ts` | Tool TypeScript 类型 |

### 前端（修改）

| 文件 | 修改内容 |
|------|----------|
| `web/src/App.tsx` 或路由配置 | 新增 Tool 路由 |
| `web/src/components/SearchBar.tsx` | 搜索结果增加类型标签 |

## API 设计

### Tool Provider CRUD

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/tools/providers` | 注册 Provider（自动发现工具） |
| GET | `/tools/providers` | 列出所有 Provider |
| GET | `/tools/providers/{id}` | 获取 Provider 详情（含工具列表） |
| DELETE | `/tools/providers/{id}` | 删除 Provider |
| POST | `/tools/providers/{id}/refresh` | 手动刷新（探活 + 重新发现工具） |

### 注册请求体

```python
class RegisterProviderRequest(BaseModel):
    provider_type: Literal["mcp", "openapi", "n8n", "dify"]
    name: str
    description: str = ""
    url: str  # 各协议含义不同，见下文
    tags: list[str] = []
    config: dict = {}  # 协议特定配置

# url 含义：
# - mcp: MCP server URL (如 http://localhost:8001/mcp)
# - openapi: 服务地址或 openapi.json URL（智能判断）
# - n8n: webhook URL (如 https://n8n.example.com/webhook/abc)
# - dify: Dify 实例地址 (如 https://dify.example.com)

# config 协议特定字段：
# - mcp: { "transport": "streamable_http" | "sse" }
# - openapi: {}（如需手动上传则另走 /tools/providers/upload-openapi）
# - n8n: { "http_method": "POST", "instance_url": "...", "api_key": "..." }
# - dify: { "app_api_key": "app-xxx" }
```

### OpenAPI 文件上传（fallback）

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/tools/providers/{id}/upload-openapi` | 为已注册但拉取失败的 Provider 上传 OpenAPI 文件 |

上传流程：先通过 `POST /tools/providers` 注册（此时自动拉取失败，Provider 创建但工具列表为空），然后通过此接口上传文件补全工具列表。

### 统一搜索（扩展现有 API）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/skills/search?q=xxx&type=all` | 现有搜索 API 增加 type 参数 |

`type` 参数：`all`（默认）、`skill`、`tool`、`mcp`、`openapi`、`n8n`、`dify`

### 搜索结果扩展

```python
class SearchResult(BaseModel):
    id: str
    name: str
    description: str
    score: float
    type: str  # 新增：skill | mcp | openapi | n8n | dify
    health_status: str | None = None  # 新增：仅 tool 有
```

## Provider 抽象设计

```python
class BaseProvider(ABC):
    """各协议 Provider 的公共接口"""

    @abstractmethod
    async def discover_tools(self, provider: ToolProvider) -> list[DiscoveredTool]:
        """连接远程服务，发现并返回工具列表"""
        ...

    @abstractmethod
    async def health_check(self, provider: ToolProvider) -> bool:
        """检查服务是否健康"""
        ...
```

### 各 Provider 实现要点

**MCPProvider:**
- 使用官方 `mcp` Python SDK（`mcp.client`）连接 MCP server，避免自行实现协议细节
- streamable_http: 通过 SDK 的 `streamablehttp_client` 连接
- SSE: 通过 SDK 的 `sse_client` 连接
- 探活：执行 `tools/list` 成功即 healthy

**OpenAPIProvider:**
- URL 智能处理：判断是否以 `openapi.json`/`openapi.yaml` 结尾
  - 是 → 直接 GET 该 URL
  - 否 → GET `{url}/openapi.json`
- 解析 `paths` 下每个 `{path}/{method}` 生成工具
- 工具名：优先 `operationId`，否则 `{method}_{path_slug}`
- inputSchema：从 `parameters` + `requestBody` 组装
- 探活：对 openapi_url 发 GET 请求

**N8nProvider:**
- 注册时保存 webhook_url、http_method、name、description
- 一个 n8n workflow = 一个 tool（Provider 和 Tool 1:1）
- 如有 instance_url + api_key，探活时通过 n8n API 检查 workflow active 状态
- 无 API key 时，对 webhook_url 发 HTTP OPTIONS 请求检查可达性（避免 GET/POST 触发 workflow 执行）

**DifyProvider:**
- 注册时用 API key 调用 `GET {instance_url}/v1/info` 获取 app 元信息
- 调用 `GET {instance_url}/v1/parameters` 获取 input schema
- 一个 Dify App = 一个 tool（Provider 和 Tool 1:1）
- 探活：调用 `GET {instance_url}/v1/info`

## 健康检查设计

```python
class HealthChecker:
    def __init__(self, interval_seconds: int = 300):
        self._interval = interval_seconds
        self._task: asyncio.Task | None = None
        # 每个 provider_id 一把锁，防止同一 Provider 并发探活
        self._locks: dict[int, asyncio.Lock] = {}

    async def start(self):
        """在 FastAPI lifespan 中启动，先 sleep 再首次探活"""
        self._task = asyncio.create_task(self._loop())

    async def stop(self):
        if self._task:
            self._task.cancel()

    async def _loop(self):
        while True:
            await asyncio.sleep(self._interval)
            await self.check_all()

    async def check_all(self):
        """遍历所有 Provider 并发探活（每个 Provider 内串行）"""
        ...

    async def check_one(self, provider_id: int) -> HealthStatus:
        """检查单个 Provider（通过 per-provider lock 防止并发）"""
        lock = self._locks.setdefault(provider_id, asyncio.Lock())
        async with lock:
            # 执行探活、记录 health_check_logs、更新 provider 状态
            ...
```

### 关键设计决策

1. **启动不阻塞**：健康检查任务在 lifespan 中通过 `asyncio.create_task` 启动，首次探活在 `_interval` 秒后执行，不阻塞应用启动
2. **Per-provider 锁**：手动刷新和定时探活共享同一把 per-provider 锁，避免竞态
3. **探活日志**：每次探活结果写入 `health_check_logs` 表，保留最近 100 条/provider（定期清理旧记录）

## 搜索引擎扩展

引入统一的 `SearchDocument` 抽象，解耦搜索层与 Skill/Tool 的具体数据结构：

```python
@dataclass
class SearchDocument:
    """搜索引擎的统一文档模型"""
    id: str            # skill: "skill:org/name", tool: "tool:{provider_id}:{tool_key}"
    doc_type: str      # "skill" | "mcp" | "openapi" | "n8n" | "dify"
    name: str
    description: str
    text: str          # 用于索引的全文（skill 用 content，tool 用 name+description）
    health_status: str | None = None  # 仅 tool 有
```

### 索引策略

1. BM25Search 重构为接受 `list[SearchDocument]`，不再绑定 `SkillInfo`
2. Skill 文档由现有 registry callback 机制转换为 `SearchDocument` 后喂入
3. Tool 文档在以下时机更新（通过 `tool_registry` 模块主动调用搜索引擎）：
   - Provider 注册成功并发现工具后
   - 健康检查刷新工具列表后
   - Provider 删除时
4. 搜索时根据 `type` 参数过滤 `doc_type`

## 配置项新增

```python
# config.py 新增
db_path: str = "./data/tool_registry.db"  # SQLite 数据库路径
health_check_interval: int = 300  # 健康检查间隔（秒）
health_check_timeout: int = 10  # 单次探活超时（秒）
health_check_log_retain: int = 100  # 每个 Provider 保留的探活日志条数
```

## SQLite 配置

启动时对 SQLite 连接设置 WAL 模式，提升读写并发性能：
```python
# database.py
engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

@event.listens_for(engine.sync_engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()
```

## 测试策略

### 单元测试

1. **test_tool_registry.py** — Tool CRUD 操作
   - 注册各类型 Provider 并验证数据库记录
   - 删除 Provider 级联删除 tools
   - 重复 URL 注册覆盖更新

2. **test_providers.py** — 各 Provider 发现和探活逻辑
   - MCPProvider: mock httpx 响应，验证 tools/list JSON-RPC 解析
   - OpenAPIProvider: 用固定的 OpenAPI spec JSON 验证工具提取
   - OpenAPIProvider URL 智能处理: 有/无 `openapi.json` 后缀的 URL 都能正确处理
   - N8nProvider: mock n8n API 响应
   - DifyProvider: mock Dify API 响应

3. **test_health_checker.py** — 健康检查流程
   - 正常探活更新状态
   - 超时/失败标记 unhealthy
   - 手动刷新单个 Provider

4. **test_tool_search.py** — 统一搜索
   - Tool 被正确索引到 BM25
   - type 过滤正常工作
   - Skill + Tool 混合搜索结果排序正确

### 测试工具

- pytest + pytest-asyncio（异步测试）
- httpx mock / respx（HTTP 请求 mock）
- SQLite 内存数据库（`sqlite:///:memory:`）

## 安全考虑

1. **密钥分离存储**：密钥存储在独立的 `secrets_json` 列，与 `config_json` 分离。API 响应中 mask 处理（只显示前4后4位），日志中禁止打印密钥字段
2. **URL 验证**：注册时验证 URL 格式合法性，防止 SSRF（限制内网地址可作为后续增强）
3. **写操作鉴权**：复用现有 `_require_api_key` 机制
4. **OpenAPI 文件上传**：限制文件大小（10MB），防止超大 spec 文件

## Codex 审查中标注但本期不做的项

以下为 Codex 审查中提出但判断为过度设计或后续增强的内容：

1. **Tool 级健康状态**：当前仅支持 Provider 级健康状态。OpenAPI 部分端点下线但整体可达时，Provider 仍标记为 healthy。后续可增强为按 tool 探活
2. **OpenAPI 深层解析**（`$ref`/`allOf`/`oneOf`/循环引用）：本期仅做顶层解析，复杂 schema 以原始 JSON 存储在 `input_schema_json` 中，消费端自行解析
3. **OpenAPI 版本矩阵**：本期不区分 OpenAPI 3.0/3.1，均按 3.0 处理
4. **n8n/Dify 版本兼容**：本期不做版本检测，API 调用失败时统一标记为 unhealthy
