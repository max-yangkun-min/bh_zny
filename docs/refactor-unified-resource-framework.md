# 统一资源管理框架重构文档

## 1. 背景与目标

### 1.1 重构前的问题

项目原有 4 套独立的资源管理系统，代码高度重复：

| 资源类型 | 模型文件 | 注册逻辑 | 路由文件 | 前端页面 |
|---------|---------|---------|---------|---------|
| DataSource | resource_models.py | resource_registry.py | routers/data_sources.py | 4 个页面 |
| KnowledgeBase | resource_models.py | resource_registry.py | routers/knowledge_bases.py | 3 个页面 |
| Tool | tool_models.py | tool_registry.py | routers/tools.py | 3 个页面 |
| Scenario | scenario_models.py | scenario_registry.py | routers/scenarios.py | 3 个页面 |

**痛点**：
- 新增一种资源类型需要改 5+ 个文件
- 4 套 CRUD 逻辑几乎完全相同但独立维护
- DataSource 的 17 种 driver 模板分散在前后端 3 处，不同步
- Tool 的健康检查和 DataSource 的连接测试本质相同但不共享代码
- 前端 4 套独立的 API 客户端和类型定义

### 1.2 重构目标

- **统一数据模型**：一张 `resources` 表存储所有资源
- **插件化 Handler**：新增资源类型只需 1 个文件 + 1 行 import
- **动态 Action 系统**：handler 自己声明能做什么，框架只做通用路由和后处理
- **模板即代码**：配置模板定义在 handler 中，前端通过 API 动态获取
- **统一 API**：前后端一套接口覆盖所有资源类型

---

## 2. 架构设计

### 2.1 整体架构

```
┌─────────────────────────────────────────────────────────────┐
│  Unified Router (/resources)                                │
│  CRUD + /actions/{action} + /templates                      │
├─────────────────────────────────────────────────────────────┤
│  Resource Service (resource_service.py)                     │
│  统一 CRUD、effect-driven 后处理                             │
├─────────────────────────────────────────────────────────────┤
│  Handler + Mixin 体系                                       │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐       │
│  │ MySQL    │ │ MCP Tool │ │ Dify KB  │ │ Scenario │       │
│  │ Redis    │ │ HTTP Tool│ │          │ │          │       │
│  │ S3 ...   │ │          │ │          │ │          │       │
│  └──────────┘ └──────────┘ └──────────┘ └──────────┘       │
├─────────────────────────────────────────────────────────────┤
│  Unified DB: resources 表 + discovered_tools + health_logs  │
└─────────────────────────────────────────────────────────────┘
```

### 2.2 数据库

合并 4 张旧表为 1 张 `resources` 表：

```sql
resources (
  id, type, subtype, driver, name, description, tags,
  config_json, secrets_json, extra_json,
  status, status_message, last_checked_at,
  created_at, updated_at,
  UNIQUE(type, subtype, driver, name)
)
```

子表：
- `discovered_tools` — 工具类型资源发现的 API 端点
- `resource_health_logs` — 健康检查日志

### 2.3 Handler 插件体系

每种资源由一个 Handler 类定义，通过 Mixin 组合能力：

```python
class MySQLHandler(ConnectionMixin, QueryMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "db"
    driver = "mysql"

    def config_fields(self) -> list[ConfigField]: ...
    async def test_connection(self, config, secrets) -> ActionResult: ...
    async def query(self, config, secrets, params) -> ActionResult: ...
```

### 2.4 动态 Action 系统

Handler 通过 Mixin 动态声明支持的 actions：

```
handler.list_actions() →
  [ActionDef(key="test_connection", group="connection", effects={update_status: True}),
   ActionDef(key="query", group="query", params_schema={...})]
```

框架通过 `ActionDef.effects` 决定后处理行为：

| Effect | 行为 |
|--------|------|
| `update_status` | 更新 status/status_message + 写 health log |
| `sync_tools` | 从 result.data["items"] 同步 discovered_tools |
| `update_extra` | 持久化 handler 对 extra dict 的修改 |
| `update_config` | 持久化 handler 对 config dict 的修改 |

---

## 3. API 设计

### 3.1 统一资源 API

| Method | Endpoint | 说明 |
|--------|----------|------|
| POST | `/resources` | 创建资源 |
| GET | `/resources?type=&subtype=&limit=&offset=` | 列表（分页+过滤） |
| GET | `/resources/{id}` | 详情（含 tools + health_logs） |
| PUT | `/resources/{id}` | 更新 |
| DELETE | `/resources/{id}` | 删除 |
| POST | `/resources/{id}/actions/{action}` | 执行 action |
| GET | `/templates` | 所有 handler 模板 |
| GET | `/templates/{type}/{subtype}?driver=` | 具体模板 |

### 3.2 请求/响应格式

**创建资源**：
```json
POST /resources
{
  "type": "datasource",
  "subtype": "db",
  "driver": "mysql",
  "name": "订单库",
  "config": {"host": "10.0.1.100", "port": 3306, "password": "xxx"}
}
```

**资源响应**：
```json
{
  "id": 1,
  "type": "datasource",
  "subtype": "db",
  "driver": "mysql",
  "name": "订单库",
  "config": {"host": "10.0.1.100", "port": 3306, "password": "xxx"},
  "status": "healthy",
  "capabilities": ["test_connection", "query", "get_schema"],
  "actions": [
    {"key": "test_connection", "label": "测试连接", "group": "connection", "params_schema": null},
    {"key": "query", "label": "执行查询", "group": "query", "params_schema": {"properties": {"sql": {...}}}}
  ]
}
```

**执行 action**：
```json
POST /resources/1/actions/test_connection
{"params": {}}

→ {"success": true, "message": "连接成功", "latency_ms": 42.0}
```

---

## 4. 可用 Mixin 列表

| Mixin | 贡献的 Actions | 典型使用者 |
|-------|---------------|-----------|
| `ConnectionMixin` | test_connection | 几乎所有 handler |
| `DiscoveryMixin` | discover | MCP, OpenAPI |
| `QueryMixin` | query, get_schema | MySQL（及未来其他 DB） |
| `EndpointMixin` | endpoint_test | OpenAPI |
| `SpecMixin` | upload_spec, get_spec | OpenAPI |
| `FileMixin` | list_files | S3（及未来其他文件型） |

---

## 5. 已注册 Handler 列表

### 数据源 (17 个)

| Driver | Subtype | 能力 |
|--------|---------|------|
| MySQL | db | test_connection, query, get_schema |
| PostgreSQL | db | test_connection |
| Redis | db | test_connection |
| MongoDB | db | test_connection |
| ClickHouse | db | test_connection |
| Doris | db | test_connection |
| Hive | db | test_connection |
| Elasticsearch | db | test_connection |
| S3 | file | test_connection, list_files |
| FTP/SFTP | file | test_connection |
| HDFS | file | test_connection |
| 本地目录 | file | test_connection |
| IMAP | email | test_connection |
| POP3 | email | test_connection |
| Kafka | mq | test_connection |
| RabbitMQ | mq | test_connection |
| RocketMQ | mq | test_connection |

### 工具 (2 个)

| Driver | Subtype | 能力 |
|--------|---------|------|
| MCP | mcp | test_connection, discover |
| HTTP/OpenAPI | http | test_connection, discover, upload_spec, get_spec, endpoint_test |

### 知识库 (1 个)

| Driver | Subtype | 能力 |
|--------|---------|------|
| Dify | dify | test_connection |

### 场景 (1 个)

| Driver | Subtype | 能力 |
|--------|---------|------|
| Default | scenario | 无（纯 CRUD） |

---

## 6. 新增资源类型指南

### 6.1 新增一种数据源（例如 ClickHouse）

**步骤 1**：创建 `skill_registry/handlers/datasource/clickhouse.py`

```python
from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler

class ClickHouseHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "db"
    driver = "clickhouse"
    display_name = "ClickHouse"
    description = "ClickHouse column-store database"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="host", label="Host", field_type="text", required=True),
            ConfigField(key="port", label="Port", field_type="number", default=9000),
            ConfigField(key="password", label="Password", field_type="password", secret=True),
        ]

    async def test_connection(self, config, secrets) -> ActionResult:
        # 实现连接测试...
        return ActionResult(success=True, message="连接成功")

register_handler(ClickHouseHandler())
```

**步骤 2**：在 `handlers/__init__.py` 的 `_auto_discover` 中加一行 import：
```python
from .datasource import clickhouse  # noqa: F401
```

**完成**。不需要改任何其他文件。

### 6.2 新增自定义 Action

在 handler 中添加一个方法 + 一个 `_xxx_actions` classmethod：

```python
class MySQLHandler(ConnectionMixin, QueryMixin, ResourceHandler):
    # 新增自定义 action
    @classmethod
    def _admin_actions(cls) -> list[ActionDef]:
        return [
            ActionDef(key="show_processlist", label="查看进程列表", group="admin"),
        ]

    async def show_processlist(self, config, secrets) -> ActionResult:
        # 实现...
        return ActionResult(success=True, message="OK", data={"processes": [...]})
```

### 6.3 新增一类全新的资源

例如新增 `agent` 类型：

1. 创建 `handlers/agent/` 目录和 `__init__.py`
2. 创建 handler 文件，`type_key = "agent"`
3. `handlers/__init__.py` 加 import
4. 前端 Layout.tsx 加导航 tab
5. 前端加 list/detail/register 页面（复用 `/resources?type=agent` API）

后端零额外改动，数据库零迁移。

---

## 7. 前端改动

### 7.1 API 层

- **统一客户端** (`resourceClient.ts`)：所有 CRUD 走 `/resources`，actions 走 `/resources/{id}/actions/{action}`
- **模板动态获取**：从 `/templates` API 获取，不再硬编码
- **统一类型** (`resourceTypes.ts`)：`ResourceItem`, `ResourceDetail`, `ActionDef`, `TemplateInfo`

### 7.2 页面功能

- **数据源注册**：3 步向导，driver 列表从 API 模板动态加载
- **工具注册**：3 步向导（选类型 → 基本信息 → 连接配置/上传 OpenAPI）
- **接口测试**：每个发现的 API 端点有"测试"按钮，可填参数发请求（类 Swagger）
- **敏感信息**：API 返回明文，前端默认掩码显示，小眼睛切换

---

## 8. 迁移说明

### 8.1 数据库迁移

Alembic migration `260403_000002_unify_resources_table.py` 自动执行：
1. 创建 `resources` 表
2. 从 data_sources/knowledge_bases/tool_providers/scenarios 迁移数据
3. 重建 discovered_tools 和 resource_health_logs（FK 改指向 resources）
4. 删除旧表

### 8.2 API 迁移

| 旧接口 | 新接口 |
|--------|--------|
| `POST /data-sources` | `POST /resources` body 加 `type:"datasource"` |
| `GET /data-sources` | `GET /resources?type=datasource` |
| `POST /data-sources/{id}/test` | `POST /resources/{id}/actions/test_connection` |
| `POST /tools/providers` | `POST /resources` body 加 `type:"tool"` |
| `POST /tools/providers/{id}/refresh` | `POST /resources/{id}/actions/discover` |
| `POST /knowledge-bases` | `POST /resources` body 加 `type:"knowledgebase"` |
| `POST /scenarios` | `POST /resources` body 加 `type:"scenario"` |

---

## 9. 测试覆盖

| 测试文件 | 覆盖范围 | 测试数 |
|---------|---------|--------|
| test_database.py | Resource/DiscoveredTool/HealthLog 模型 CRUD + 级联删除 | 7 |
| test_health_checker.py | 健康检查守护进程 | 7 |
| test_provider_mcp.py | MCP handler 发现/连接/健康检查 | 10 |
| test_provider_openapi.py | OpenAPI handler 解析/发现/上传 | 13 |
| test_resource_api.py | 统一 /resources API 全流程 | 18 |
| test_tool_api.py | 工具注册/发现/测试/删除 | 8 |
| test_tool_search.py | 搜索集成 | 7 |
| **合计** | | **70** |

---

## 10. 文件结构

```
skill_registry/
├── handlers/
│   ├── __init__.py          # Handler 注册表 + auto-discover
│   ├── base.py              # ResourceHandler 基类 + ActionDef + ConfigField
│   ├── mixins.py            # 6 个 Capability Mixin
│   ├── datasource/          # 17 个数据源 handler
│   │   ├── mysql.py
│   │   ├── redis.py
│   │   ├── kafka.py
│   │   └── ...
│   ├── tool/
│   │   ├── mcp.py           # MCP 工具 handler
│   │   └── openapi.py       # HTTP/OpenAPI 工具 handler
│   ├── knowledgebase/
│   │   └── dify.py          # Dify 知识库 handler
│   └── scenario/
│       └── default.py       # 场景 handler
├── resource_models.py       # Resource + DiscoveredTool + ResourceHealthLog
├── resource_schemas.py      # 统一请求/响应 schema
├── resource_service.py      # 统一 CRUD + action 分发 + effect 处理
├── routers/
│   ├── resources.py         # 统一 /resources 路由
│   └── skills.py            # Skills 路由（未改动）
├── health_checker.py        # 健康检查守护进程
├── search/                  # 搜索引擎（小改适配）
└── main.py                  # FastAPI 入口
```
