# 实施计划

- [x] 1. 基础设施：SQLite 数据库 + Alembic 迁移 + 数据模型
  - 新增 `skill_registry/database.py`：async engine、session factory、WAL 模式
  - 新增 `skill_registry/tool_models.py`：ToolProvider、Tool、HealthCheckLog 三张表（SQLModel）
  - 新增 `skill_registry/tool_schemas.py`：API 请求/响应 Pydantic 模型
  - 配置 Alembic：`alembic.ini` + `alembic/` 目录 + 初始迁移脚本
  - 修改 `skill_registry/config.py`：新增 `db_path`、`health_check_interval`、`health_check_timeout`、`health_check_log_retain`
  - 修改 `pyproject.toml`：新增依赖
  - 新增 `tests/test_database.py`：数据库初始化、模型 CRUD 基本测试
  - _需求：需求 8_

- [x] 2. Provider 抽象层 + MCP Provider 实现
  - 新增 `skill_registry/providers/__init__.py`
  - 新增 `skill_registry/providers/base.py`：BaseProvider 抽象基类（discover_tools、health_check）
  - 新增 `skill_registry/providers/mcp.py`：使用官方 mcp SDK 实现 list_tools 和探活
  - 新增 `tests/test_provider_mcp.py`：mock MCP server 响应，测试工具发现和探活
  - _需求：需求 1_

- [x] 3. OpenAPI Provider 实现
  - 新增 `skill_registry/providers/openapi.py`：URL 智能处理、spec 拉取、paths 解析、工具生成
  - 新增 `tests/test_provider_openapi.py`：测试 URL 智能判断、spec 解析、工具提取、探活
  - _需求：需求 2_

- [x] 4. n8n Provider 实现
  - 新增 `skill_registry/providers/n8n.py`：webhook 注册、OPTIONS 探活、n8n API 探活
  - 新增 `tests/test_provider_n8n.py`：mock n8n API 和 webhook 响应
  - _需求：需求 3_

- [x] 5. Dify Provider 实现
  - 新增 `skill_registry/providers/dify.py`：API 元数据拉取、input schema 获取、探活
  - 新增 `tests/test_provider_dify.py`：mock Dify API 响应
  - _需求：需求 4_

- [x] 6. Tool Registry 核心逻辑 + API 路由
  - 新增 `skill_registry/tool_registry.py`：Provider CRUD、工具发现触发、URL 归一化
  - 新增 `skill_registry/routers/tools.py`：POST/GET/DELETE /tools/providers、POST refresh、POST upload-openapi
  - 修改 `skill_registry/main.py`：注册 tool router、lifespan 中初始化 DB
  - 新增 `tests/test_tool_api.py`：完整 API 端到端测试（注册、列表、详情、删除、刷新）
  - _需求：需求 1, 2, 3, 4, 7_

- [x] 7. 健康检查后台任务
  - 新增 `skill_registry/health_checker.py`：定时探活循环、per-provider 锁、日志记录与清理
  - 修改 `skill_registry/main.py`：lifespan 中启动/停止健康检查任务
  - 新增 `tests/test_health_checker.py`：测试定时探活、手动刷新、并发锁、日志记录
  - _需求：需求 6_

- [x] 8. 搜索引擎扩展：统一搜索 Skill + Tool
  - 新增 `skill_registry/search/document.py`：SearchDocument 数据类
  - 修改 `skill_registry/search/bm25.py`：接受 `list[SearchDocument]` 替代 `list[SkillInfo]`
  - 修改 `skill_registry/search/engine.py`：支持 Tool 文档索引、type 过滤
  - 修改 `skill_registry/models.py`：SearchResult 增加 `type`、`health_status` 字段（可选）
  - 修改 `skill_registry/routers/skills.py`：search API 增加 `type` 参数
  - 新增 `tests/test_tool_search.py`：Skill + Tool 混合搜索、type 过滤
  - _需求：需求 5_

- [x] 9. 前端：Tool 管理界面
  - 新增 `web/src/api/toolTypes.ts`：TypeScript 类型定义
  - 新增 `web/src/api/toolClient.ts`：Tool API 客户端
  - 新增 `web/src/pages/ToolListPage.tsx`：Provider 列表页（名称、类型、状态、工具数、最后检查时间）
  - 新增 `web/src/pages/ToolDetailPage.tsx`：Provider 详情页（工具列表、schema 展示、手动刷新）
  - 新增 `web/src/pages/ToolRegisterPage.tsx`：注册表单（动态字段根据 provider_type 切换）
  - 修改路由配置：新增 Tool 页面路由
  - 修改导航：新增 Tool 入口与 Skill 平级
  - _需求：需求 7_

- [x] 10. 前端：搜索增强
  - 修改 `web/src/api/types.ts`：SearchResult 增加 type、health_status
  - 修改 `web/src/components/SearchBar.tsx`：搜索结果增加类型标签和状态指示
  - _需求：需求 5_
