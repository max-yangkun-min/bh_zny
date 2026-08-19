# blade-hub 线上部署改造 · 阶段一（配置机制，不改地址）

依据 `products/platform/260817-online-deployment.md`（RFC v2.1）阶段一：把地址从代码里抽出来，
行为零变化。本文只覆盖 blade-hub。

## 需求

- 建立唯一查表入口，内部/公开两个投影，按**用途**选投影。
- 删除所有地址推导（host 改写、端口拼接、`request.base_url` 回退）。
- 删除旧地址变量，不保留 fallback。
- 浏览器通过 `/config.json` 自定位取公开表，不经构建期烤入。

## 现状盘点

| 现变量 | 用途 | 新契约 |
|---|---|---|
| `BLADE_HUB_GITEA_BASE_URL` | 后端调 Gitea API | 内部 `gitea`（可选，决定 runtime_mode） |
| `BLADE_HUB_BO_INTERNAL_URL` | 后端调 bo 取 PAT / 探活 | 内部 `oauth` |
| `BLADE_HUB_LICENSE_URL`（回退 bo_internal_url） | 后端调 bo 校验 license | 内部 `oauth`（同一服务，两变量合一） |
| `BLADE_HUB_BLADE_OS_BASE_URL` | 后端调 blade-os 部署 | 内部 `os`（可选） |
| `BLADE_HUB_SELF_PUBLIC_BASE_URL`（回退 request.base_url） | 给 blade-os 回拉归档的自身地址 | 内部 `hub`，**取消回退** |
| `BLADE_HUB_BLADE_AGENT_URL` | 下发前端，浏览器跳转 BA | 公开 `agent` |
| `BLADE_HUB_BLADE_OS_PUBLIC_BASE_URL`（回退 host+端口推导） | 前端「上传镜像」跳转 | 公开 `os`，**取消推导** |

## 设计

`blade_hub/endpoints.py` —— 唯一入口，成对暴露：

- 内部投影，读 env `BLADE_SERVICE_<NAME>_URL`
  - `service_url(name) -> str`，缺失抛 `ServiceNotConfigured`
  - `optional_service_url(name) -> str | None`
- 公开投影，读 `BLADE_ENDPOINTS_FILE`（默认 `/etc/blade/endpoints.json`）
  - `load_public_endpoints() -> dict[str, str]`
  - `public_service_url(name) -> str | None`

服务名全展开：`os` `hub` `agent` `oauth` `llmGateway` `gitea` `tile`。

公开表文件缺失时**默认不投影**（fail closed）：只有 `BLADE_ENV` 显式写成
`dev`/`development`/`local`/`test` 才允许临时用内部表顶替，并打一行开发警告。
未设置、或写成 `prod`/`online` 之类，一律按生产处理。

这条比 RFC 原文的「非生产才投影」更严：判据把关的是「内部地址会不会被发到浏览器」，
不能让漏配一个环境变量就把它打开。代价是本地开发要多设一个 `BLADE_ENV=dev`，
不设时日志会明确告诉你怎么开。

表里的值在边界上校验必须是带 scheme 与 host 的绝对 http(s) URL，非法值一律当「未配置」。
只查非空是不够的：`agent.example.com` 这种漏 scheme 的值能通过非空检查，却会在下游
拼成坏链，或让调用方悄悄回退到内部地址。

服务表变量不是 Settings 字段（无 `BLADE_HUB_` 前缀、跨组件共用命名），pydantic 读 `.env`
只填字段、不回写环境，所以 `endpoints.py` 自己从 `.env` 补读这几个键（真实环境变量优先），
让 `.env` 的既有开发习惯继续成立。

`GET /config.json` 由 FastAPI 直出（bh 自己 serve 前端，没有独立静态服务器），
`Cache-Control: no-store`。入口 HTML 的 no-store 已由 `_SPAStaticFiles` 处理。

前端 `web/src/api/endpoints.ts`：`new URL("config.json", document.baseURI)` 自定位取表，
`serviceUrl(name)` 查表。自有 API 继续走相对路径（`buildApiUrl`），不查表。

## 缺失语义

- Gitea 未配 → 沿用现有 local 模式（行为不变）。
- oauth 未配 → 委托 PAT / license 门维持现有「未配置」分支。
- os 内部未配 → 部署端点 503（现有行为）；os 公开未配 → 前端隐藏「上传镜像」跳转。
- hub 内部未配 → 部署时明确失败，**不再**用 `request.base_url` 顶上去。
- agent 公开未配 → 前端隐藏编辑/对话/AI 辅助入口（现有行为）。

## 不做

HTTPS、证书、反向代理、issuer/Cookie/CORS 调整、子域名、软件工厂产物动态域名 —— 均属阶段二/三。
compose 服务 ID 与网络别名（bh/ba/bo/bos）不改。

**OAuth YAML 仍是独立的地址来源**：`configs/oauth_config.*.yaml` 里的 `internal_endpoint` /
`public_endpoint`（含 box 模式按 request host + `public_port` 的推导）由 blade-auth-client SDK
消费、由 `bd` 渲染，不在本次范围内——它要跟 issuer 对齐一起做（阶段二），且跨 bh/bd/SDK 三方。
后果是当前 `services.oauth` 公开投影在 bh 侧暂无消费者，登录链路仍走 YAML。

## 部署前置

升级前部署器须：

1. 渲染 `/opt/blade/endpoints.json`，只读挂载为 `/etc/blade/endpoints.json`；
2. 注入 `BLADE_SERVICE_*_URL`（值先照抄现有 IP:port）；
3. 生产**不要**设 `BLADE_ENV=dev|development|local|test`（默认即 fail closed；
   本仓库的 license fail-close 守卫另外要求生产设 `BLADE_ENV=production`）。

缺 1 → 用户可见入口一律隐藏；缺 2 → 对应后端功能明确未配置。
