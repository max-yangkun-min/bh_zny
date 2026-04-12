# Review

## 结论

- 设计文档已修正后可落地；原稿存在多处高风险偏差，已直接改入 `requirements.md` / `design.md`
- `verify_aud=False` 的 S2S 透传方案不可接受；已改为 blade-agent 请求共享内部 API audience（Casdoor `resource` 参数），两个后端都严格校验 `iss` / `aud` / `exp` / `nbf` / `sub`
- Casdoor Application 的 `redirectUris` 原先写成前端 `/auth/callback/...` 不可行；已改为两个后端的 `/api/auth/oauth/casdoor/callback`
- `init_data.json` 原示例不符合 Casdoor 官方 template 形状；已改为基于官方 `init_data.json.template` / 导出结构，并补齐 `clientId` / `clientSecret` / `cert` / `providers[]` / `grantTypes` / `tokenFormat`
- `casdoor-all-in-one:latest` + “内含 SQLite” 的写法不准确；已改为 `casbin/casdoor:latest` + `app.conf` 显式配置 SQLite
- blade-agent 不应删除整个 OAuth Consumer 并把 OIDC 路由搬进 `routes/auth.py`；复用现有 `oauth/consumer/*` 路径改造成本最低，已据此修正文档
- blade-agent 的 OIDC 登录不能只保留本地 JWT 而不保留 Casdoor token；已改为 OIDC callback 直接把 Casdoor access token 返回前端，password 模式继续使用本地 JWT
- `server/src/blade_agent/server/routes/skill_data.py` 原设计遗漏了从入站请求转发 `Authorization`；已补充为直接透传已验证的 Casdoor token，删除 service JWT 方案
- `server/src/blade_agent/server/socketio_handlers.py` 原设计遗漏；若不改，OIDC 登录后 WebSocket 会失效，已补入文件变更清单
- blade-agent 侧 `OAUTH_CALLBACK_BASE_URL` / `OAUTH_ALLOWED_REDIRECT_ORIGINS` 仍然需要，原稿误删；已改正
- skill-registry 侧 `oidc_allowed_audiences` 需要新增列表解析逻辑与配置校验，已写入设计

## 仍需按设计实现的代码点

- skill-registry：`config.py`, `auth/providers.py`, `auth/routes.py`, `auth/deps.py`, `auth/db.py`, `main.py`, `routers/skills.py`, `routers/resources.py`, `web/src/api/http.ts`, `web/src/AuthContext.tsx`, `web/src/pages/LoginPage.tsx`
- blade-agent：`oauth/provider/` 删除，`oauth/consumer/providers.py`, `oauth/consumer/routes.py`, `auth.py`, `deps.py`, `routes/skill_data.py`, `socketio_handlers.py`, `app.py`, `web/apps/web/src/pages/LoginPage.tsx`, `web/apps/web/src/pages/OAuthCallbackPage.tsx`

## 2026-04-12 硬审追加

### 已修复问题

- [高] `blade-agent/server/src/blade_agent/server/oauth/consumer/routes.py`：`/api/auth/oauth/casdoor/authorize` 允许调用方覆盖 `resource`，可请求任意 audience 的 Casdoor token；已固定为 `CASDOOR_RESOURCE_AUDIENCE`，并拒绝 override。commit: `blade-agent@392281e`
- [高] `skill_registry/config.py`、`blade-agent/server/src/blade_agent/server/auth.py`、`blade-agent/server/src/blade_agent/server/app.py`：OIDC / Casdoor 半配置会静默退化到开放写入或无 OIDC 登录；已改为 fail-fast，且在禁用密码登录时强制要求完整 Casdoor 配置。commit: `skill-registry@33f3fa1`, `blade-agent@392281e`
- [中] `skill_registry/auth/deps.py`、`blade-agent/server/src/blade_agent/server/auth.py`：OIDC discovery 缓存刷新存在并发穿透，TTL 过期时会重复打 discovery；已串行化刷新并补并发回归测试。commit: `skill-registry@33f3fa1`, `blade-agent@392281e`
- [中] `.env.example`（两个仓库）：Casdoor issuer 示例仍指向 `http://localhost:8000`，与 `docker-compose.casdoor.yml`/`casdoor/app.conf` 暴露的 `http://localhost:9000` 不一致；已修正。commit: `skill-registry@758256e`, `blade-agent@7d3fd5a`
- [低] `skill_registry/auth/routes.py`、`skill_registry/auth/deps.py`：Casdoor 用户名 fallback 未包含 `email`，与 blade-agent 不对称；已补齐，避免同一 `sub` 在两个系统里落出不同本地用户名。commit: `skill-registry@33f3fa1`

### 验证

- `skill-registry`: `uv run pytest tests/test_auth_oauth.py`
- `skill-registry`: `uv run pytest tests/test_resource_api.py`
- `blade-agent`: `uv run pytest tests/test_oauth.py`
- `blade-agent`: `uv run pytest tests/test_server_socketio_handlers.py`
