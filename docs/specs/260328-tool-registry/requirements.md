# 需求文档：Tool Registry — 多协议工具注册发现与探活

## 简介

在现有 Skill Registry 的基础上，扩展支持多种工具协议（MCP、HTTP/OpenAPI、n8n、Dify）的注册、发现和探活能力。Skill 和 Tool 是两类完全独立的实体：Skill 是可下载的代码包（SKILL.md + tools.py），Tool 是远程可调用的服务端点。本期聚焦"注册发现"模式，代理调用留给未来阶段。

## 背景

- 当前项目仅支持 Skill（SKILL.md 文件包）的注册、搜索和下载
- blade-agent 等消费端需要一站式发现和使用各类工具
- multi-agent 项目中已有 MCP Registry 和 OpenAPI 转工具的实现可参考
- 数据持久化从纯文件系统扩展到 SQLite（Tool 部分），Skill 部分保持不变

## 需求

### 需求 1 — MCP Server 注册

**用户故事：** 作为工具提供者，我想要注册我的 MCP Server，以便其他项目能发现并使用我提供的工具

#### 验收标准

1. 当用户提供 MCP Server 的 URL 和 transport 类型（streamable_http 或 SSE）时，系统应该保存注册信息并自动连接该 Server 执行 list_tools 拉取工具列表
2. 当 list_tools 成功时，系统应该将所有发现的工具（name、description、inputSchema）存储到数据库
3. 当 list_tools 失败时，系统应该将该 Server 标记为不健康状态，并返回错误信息给用户
4. 当用户注册时提供可选的 name、description、tags 字段时，系统应该使用这些信息作为 Server 级别的元数据
5. 当用户注册已存在的 URL 时，系统应该更新已有记录而非创建重复条目

### 需求 2 — HTTP/OpenAPI 工具注册

**用户故事：** 作为 API 提供者，我想要注册我的 API 服务地址，以便系统自动发现并将我的 API 端点注册为可搜索的工具

#### 验收标准

1. 当用户提供 URL 时，系统应该智能处理：如果 URL 已以 `openapi.json` 或 `openapi.yaml` 结尾，直接请求该 URL；否则自动拼接 `/openapi.json` 后请求。拉取成功后自动解析
2. 当自动拉取失败时，系统应该允许用户手动上传 openapi.json 或 openapi.yaml 文件作为 fallback
3. 当 OpenAPI 规范解析成功时，系统应该提取所有 path + method 组合，为每个操作生成一个工具条目
4. 当 OpenAPI 规范包含 operationId 时，系统应该使用 operationId 作为工具名称；否则应该根据 method + path 自动生成
5. 当 OpenAPI 规范包含 parameters 和 requestBody 定义时，系统应该将其转换为工具的 inputSchema
6. 当用户重新注册同一 base URL 时，系统应该重新拉取 OpenAPI 规范并更新工具列表（新增、修改、删除已不存在的端点）

### 需求 3 — n8n Workflow 注册

**用户故事：** 作为 n8n 用户，我想要将我的 workflow 注册为可发现的工具，以便其他系统能够调用它

#### 验收标准

1. 当用户手动注册 n8n workflow 时，系统应该接受以下信息：webhook URL、HTTP method、name、description，以及可选的 input schema 描述
2. 当注册信息中未提供 input schema 时，系统应该将该工具标记为"schema 未知"，搜索时仅依赖 name 和 description
3. 当用户提供 n8n 实例地址和 API key 时，系统应该能通过 n8n API 验证 webhook URL 的有效性（对应 workflow 是否存在且为 active 状态）

### 需求 4 — Dify App 注册

**用户故事：** 作为 Dify 用户，我想要将我的 Dify App 注册为可发现的工具，以便其他系统能够调用它

#### 验收标准

1. 当用户手动注册 Dify App 时，系统应该接受以下信息：Dify 实例地址、App API key、name、description
2. 当注册成功后，系统应该使用 API key 调用 `GET /v1/parameters` 获取输入表单 schema，并调用 `GET /v1/info` 获取 App 元信息
3. 当 Dify API 调用失败时，系统应该仍然保存注册信息，但标记为"元数据未同步"状态
4. 当 Dify App 的模式为 workflow 类型时，系统应该记录其支持 blocking 和 streaming 两种调用方式

### 需求 5 — 统一搜索

**用户故事：** 作为工具使用者，我想要通过关键词搜索所有已注册的工具（不论协议类型），以便快速找到我需要的工具

#### 验收标准

1. 系统应该提供统一的搜索 API，同时搜索 Skill 和所有类型的 Tool
2. 当用户搜索时，系统应该返回结果列表，每个结果包含：名称、描述、类型标签（skill / mcp / openapi / n8n / dify）、健康状态
3. 当搜索结果同时包含 Skill 和 Tool 时，系统应该支持按类型筛选
4. 系统应该对 Tool 的 name + description 建立搜索索引（BM25），与现有 Skill 搜索共享相同的搜索基础设施

### 需求 6 — 健康检查（探活）

**用户故事：** 作为平台管理员，我想要知道已注册的工具服务是否在线可用，以便及时发现故障

#### 验收标准

1. 系统应该后台定时对所有已注册的 Tool 执行健康检查（检查间隔可通过配置调整，默认 5 分钟）
2. 当对 MCP Server 执行健康检查时，系统应该尝试连接并执行 list_tools，成功则标记为 healthy
3. 当对 OpenAPI 工具执行健康检查时，系统应该对 base URL 发送 HTTP HEAD/GET 请求检查可达性
4. 当对 n8n workflow 执行健康检查时，如果已配置 n8n 实例信息，系统应该通过 n8n API 检查 workflow 是否 active；否则对 webhook URL 执行 HTTP 可达性检查
5. 当对 Dify App 执行健康检查时，系统应该调用 `GET /v1/info` 检查 App 是否可用
6. 当用户在前端手动触发刷新时，系统应该立即对指定 Tool 执行健康检查并返回最新状态
7. 系统应该记录每次健康检查的时间和结果，前端展示最后检查时间和当前状态

### 需求 7 — 前端 Tool 管理界面

**用户故事：** 作为用户，我想要在 Web 界面上注册、查看和管理各类工具

#### 验收标准

1. 系统应该在现有前端增加 Tool 管理入口，与 Skill 列表平级展示
2. 当用户进入 Tool 管理页面时，系统应该展示所有已注册 Tool 的列表，包含名称、类型、健康状态、工具数量、最后检查时间
3. 系统应该提供注册表单，根据选择的 Provider 类型（MCP / OpenAPI / n8n / Dify）动态展示对应的表单字段
4. 当用户点击某个 Tool Provider 时，系统应该展示其详情页，包含该 Provider 下所有工具的列表及其 schema 信息
5. 系统应该支持删除已注册的 Tool Provider
6. 系统应该支持用户手动触发单个 Provider 的健康检查刷新

### 需求 8 — 数据持久化

**用户故事：** 作为系统，需要将 Tool 注册信息持久化存储，重启后不丢失

#### 验收标准

1. 系统应该使用 SQLite 存储所有 Tool 相关数据（Provider 信息、工具列表、健康状态、探活记录）
2. 当系统启动时，应该自动执行数据库迁移确保 schema 是最新的
3. 当系统重启后，应该恢复所有已注册的 Tool Provider 及其工具列表
4. Skill 的存储方式保持不变（文件系统），不受 Tool 持久化方案影响
