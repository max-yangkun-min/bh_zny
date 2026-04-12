# Reflection

## 结论

- 本次 Casdoor 统一认证的主方向是对的，核心链路已经收敛到 `Casdoor OIDC + 本地用户映射 + 共享 audience token 透传`，没有看到反向引入 legacy `service secret` / `OAuth Provider` / `API Key` 的回退。
- 真正值得修的不是“大重构”，而是边界收口：回调错误泄漏、Socket.IO 鉴权健壮性、以及 scope creep。
- 我按“只改当前 diff 已涉及文件”的约束处理了问题；没有扩散到 diff 外模块。

## 已修复问题

### 1. 回调错误直接透传到前端 URL

- 现象：`skill_registry/auth/routes.py` 和 `blade-agent/server/src/blade_agent/server/oauth/consumer/routes.py` 在 callback 失败时直接把 `str(exc)` 放进 `?error=...`。
- 问题：这会把上游 OAuth/OIDC 异常细节直接暴露给浏览器，属于不必要的信息泄漏；前端还会原样展示该字符串。
- 修复：
  - `skill-registry@15f3824` `fix(auth): sanitize oidc callback errors`
  - `blade-agent@d24d074` `fix(auth): sanitize oidc callback errors`
- 结果：前端只收到稳定的用户可读错误文案，详细异常留在服务端日志。

### 2. Socket.IO 鉴权对异常输入不够稳健

- 现象：`blade-agent/server/src/blade_agent/server/socketio_handlers.py` 的 `connect()` 之前直接依赖 token 验证逻辑，没有先校验 `auth` 结构和 `token` 类型。
- 问题：恶意或异常客户端如果传入非字符串 token，鉴权路径可能直接抛异常；同时 WebSocket 认证也应与 HTTP 一样走“本地 JWT / Casdoor JWT 双栈解析”。
- 修复：
  - `blade-agent@df4b619` `fix(auth): unify socketio token verification`
- 结果：Socket.IO 现在先校验载荷形状，再复用统一认证解析逻辑；异常输入会被干净拒绝，而不是打成 500。

### 3. 超出需求范围的改动

- 现象：
  - `blade-agent/.claude/skills/dev/SKILL.md` 的 prompt/workflow 改动与 D-01 ~ D-08 无关，属于本次认证实现之外的流程文档漂移。
  - `skill-registry` 工作区里还出现过 4 个无关 import 清理（`mysql.py`、`registry.py`、`resource_service.py`、`utils.py`），这类噪音会放大 review 面积。
- 修复：
  - `blade-agent@b0510cc` `chore(dev-skill): drop auth-unrelated edits`
  - `skill-registry` 的 4 处 import 漂移已在工作区直接回退；因为它们没有形成当前分支上的独立提交，所以没有额外 commit。
- 结果：最终 diff 更聚焦统一认证本身，review 面更干净。

## D-01 ~ D-08 核对

### D-01 Casdoor 用 SQLite，Docker 单容器

- 结论：基本符合。
- 依据：文档与 `.env.example` 已按 Casdoor 方案收敛；当前 review 范围内没有看到回退到外部 DB 或多服务认证编排的代码。
- 边界：`casdoor/app.conf`、`docker-compose.casdoor.yml`、`casdoor/init_data.json` 目前是未跟踪文件，不在 `git diff main` 内，无法做提交级审计。

### D-02 两个 App 同一 Organization

- 结论：设计上符合，代码层面无法完全验证。
- 依据：requirements/design 明确要求同组织 SSO，当前应用代码也按统一 issuer / shared audience 在实现。
- 边界：Organization 真值仍在 Casdoor seed 数据里，当前 diff 无法直接核实最终 JSON。

### D-03 Token 格式 JWT-Standard（RS256）

- 结论：符合。
- 依据：`skill_registry/auth/deps.py` 与 `blade-agent/server/src/blade_agent/server/auth.py` 都只接受 `RS256`。

### D-04 discovery + JWKS 本地验证，严格校验 issuer/audience

- 结论：符合。
- 依据：
  - 两端都走 discovery + JWKS。
  - 两端都要求并校验 `iss`、`aud`、`exp`、`nbf`、`sub`。
  - 没有再出现 `verify_aud=False` 一类绕过。

### D-05 S2S 仅透传共享 audience 的用户 token

- 结论：符合。
- 依据：
  - `blade-agent/server/src/blade_agent/server/routes/skill_data.py` 只在 Casdoor 登录态下透传 `Authorization`。
  - 本地 JWT 模式下不再伪造 service token。
  - 当前 diff 中也没有 `SKILL_REGISTRY_SERVICE_SECRET` 的残留实现。

### D-06 保留密码登录作为开发模式

- 结论：符合。
- 依据：
  - blade-agent 仍保留本地用户名/密码登录。
  - `DISABLE_PASSWORD_AUTH=true` 时会强制要求完整 Casdoor 配置，避免出现“既没有密码登录，也没有统一登录”的半失效状态。

### D-07 skill-registry 保留无认证降级模式

- 结论：符合。
- 依据：`require_write_access()` 在未注册 OIDC provider 时仍保留开放写入，满足本地开发降级。
- 备注：这个能力现在只与“是否启用 OIDC”相关，不再与 API Key / service secret 混杂。

### D-08 `init_data.json` 以官方 template / 导出文件为准

- 结论：当前 diff 无法完全验证。
- 依据：requirements/design 明确写了这个决策。
- 风险：`init_data.json` 目前不在 `git diff main` 中，所以我无法确认最终提交版本是否真的基于官方 template/export，而不是只在文档里这么写。

## 架构与代码质量复盘

### 做对的部分

- 两个项目都把“本地用户表”降级成统一身份的投影层，而不是继续拿它做跨系统身份桥接。
- blade-agent 的 HTTP API、技能发布、Socket.IO 三条鉴权路径已经开始朝同一套认证语义收敛，方向正确。
- skill-registry 的写权限判断明显比旧方案简单：本地 session JWT、Casdoor JWT、无 OIDC 降级，三条路径足够清晰。

### 需要继续警惕的点

- Casdoor seed 数据仍然游离在未跟踪文件里，D-01 / D-02 / D-08 的最终正确性强依赖这部分落地质量。
- 两个前端的 callback 页面都会展示 `error` 参数；这次已经把后端输出收紧了，但如果后续又改回直接透传异常，风险会立刻复发。
- 当前实现允许“密码登录”和“统一登录”并存，这符合 D-06，但也意味着后续任何新接口都必须明确自己接受哪一类 token，不能隐式放行。

## 最终验证

- `skill-registry`: `uv run pytest tests/test_auth_oauth.py tests/test_resource_api.py tests/test_tool_api.py`
- `blade-agent`: `uv run pytest tests/test_oauth.py tests/test_server_socketio_handlers.py`

## 最终判断

- 在当前 diff 范围内，统一认证方案已经满足 D-03 ~ D-07。
- D-01 / D-02 / D-08 的真实落地还依赖未纳入 `git diff main` 的 Casdoor 配置与种子数据，这部分我只能给“文档方向正确，提交证据不足”的结论。
- 已经识别出的实现级问题都已直接修复；剩余风险主要集中在未跟踪的 Casdoor 基础设施文件，而不在后端认证代码本身。
