# 技术设计

## 架构概览

本次改造为 `skill_registry` 增加一套独立的认证模块，职责限定为：

1. 作为 OAuth Consumer 接入 `feishu` 与 `blade-agent`
2. 在本地保存用户与第三方身份映射
3. 对前端提供登录态查询与 OAuth 跳转/回调接口
4. 让现有写接口同时接受本地 JWT 与 API Key

不在本轮内扩展数据库资源权限、组织级 RBAC 或服务端会话登录。

```mermaid
graph TB
    subgraph "Frontend"
        Login["/login"]
        Callback["/auth/callback/:provider"]
        Guard["AuthGuard"]
        Layout["Layout + User Chip"]
    end

    subgraph "FastAPI"
        AuthRoutes["/api/auth/*"]
        ResourceRoutes["/resources + /skills 写接口"]
        Session["SessionMiddleware"]
        Providers["Authlib OAuth registry"]
        JWT["本地 JWT"]
        UserDB["sqlite auth db"]
    end

    subgraph "OAuth Providers"
        Feishu["Feishu OAuth"]
        Blade["blade-agent OAuth Provider"]
    end

    Login --> AuthRoutes
    Callback --> AuthRoutes
    AuthRoutes --> Session
    AuthRoutes --> Providers
    AuthRoutes --> UserDB
    AuthRoutes --> JWT
    ResourceRoutes --> JWT
    ResourceRoutes --> UserDB
    Providers --> Feishu
    Providers --> Blade
```

## 技术选型

| 组件 | 选型 | 原因 |
|------|------|------|
| OAuth 客户端 | `Authlib` Starlette client | 已被 `blade-agent` PR 验证，支持 state/session 处理 |
| 用户存储 | `sqlite3` 独立 `auth.db` | 与现有资源库隔离，结构简单 |
| 登录态 | 本地 JWT | 便于前端存储与 API 鉴权，兼容现有 Bearer 头 |
| OAuth state | `SessionMiddleware` | 最小化实现 CSRF 防护 |

## 需要修改的文件

### 后端新增

| 文件 | 说明 |
|------|------|
| `skill_registry/auth/__init__.py` | 认证模块导出 |
| `skill_registry/auth/db.py` | 本地用户库与 OAuth 关联逻辑 |
| `skill_registry/auth/jwt.py` | JWT 创建与校验 |
| `skill_registry/auth/providers.py` | Authlib provider 注册 |
| `skill_registry/auth/deps.py` | 鉴权依赖 |
| `skill_registry/auth/routes.py` | `/api/auth/*` 路由 |
| `tests/test_auth_oauth.py` | OAuth 与鉴权测试 |

### 后端修改

| 文件 | 修改内容 |
|------|----------|
| `skill_registry/config.py` | 新增 auth / oauth 配置 |
| `skill_registry/main.py` | 注册 auth router、SessionMiddleware、初始化用户库和 providers |
| `skill_registry/routers/skills.py` | 写接口依赖改为 JWT/API Key 兼容鉴权 |
| `skill_registry/routers/resources.py` | 写接口依赖改为 JWT/API Key 兼容鉴权 |
| `.env.example` | 新增 OAuth 配置示例 |
| `pyproject.toml` | 新增 `authlib`、`bcrypt`、`PyJWT` 依赖 |

### 前端新增

| 文件 | 说明 |
|------|------|
| `web/src/AuthContext.tsx` | 前端登录态管理 |
| `web/src/components/AuthGuard.tsx` | 路由守卫 |
| `web/src/pages/LoginPage.tsx` | OAuth 登录页 |
| `web/src/pages/OAuthCallbackPage.tsx` | OAuth 回调页 |
| `web/src/api/authClient.ts` | 认证相关 API |

### 前端修改

| 文件 | 修改内容 |
|------|----------|
| `web/src/App.tsx` | 新增登录/回调路由与受保护主壳 |
| `web/src/main.tsx` | 注入 `AuthProvider` |
| `web/src/api/http.ts` | Bearer token 注入与 API base 统一 |
| `web/src/api/client.ts` | Skill 相关写请求补认证头 |
| `web/src/api/resourceClient.ts` | 复用统一 API URL 解析 |
| `web/src/components/Layout.tsx` | 展示当前用户头像/名称与退出 |
| `web/vite.config.ts` | 增加 `/api/auth` 代理 |

## 后端设计

### 1. 配置模型

新增以下配置项：

```python
jwt_secret: str = "skill-registry-dev-secret"
auth_db_path: str = "./data/auth.db"
feishu_app_id: str = ""
feishu_app_secret: str = ""
blade_agent_url: str = ""
blade_agent_client_id: str = ""
blade_agent_client_secret: str = ""
oauth_allowed_redirect_origins: list[str] = []
oauth_callback_base_url: str = ""
```

说明：

- `oauth_allowed_redirect_origins` 用于生产环境白名单校验
- `oauth_callback_base_url` 用于前后端分离或反向代理场景，避免 `request.url_for()` 生成错误回调地址

### 2. 用户库

认证数据使用独立 SQLite 文件，不复用资源库。

```sql
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL DEFAULT '',
    avatar_url TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS oauth_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    provider_user_id TEXT NOT NULL,
    union_id TEXT,
    provider_username TEXT,
    avatar_url TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(provider, provider_user_id)
);
CREATE INDEX IF NOT EXISTS idx_oauth_accounts_user_id ON oauth_accounts(user_id);
CREATE INDEX IF NOT EXISTS idx_oauth_accounts_union_id ON oauth_accounts(union_id);
```

核心逻辑：

1. 先按 `(provider, provider_user_id)` 查找已绑定账号
2. 若无，则按 `union_id` 查找历史账号并复用本地用户
3. 若仍无，则创建新用户
4. 每次登录时刷新 `avatar_url` 与 `provider_username`

### 3. Provider 注册

在 `skill_registry/auth/providers.py` 中维护全局 `OAuth()` 实例和已启用 provider 列表。

注册规则：

- `feishu`：仅在 `feishu_app_id` 和 `feishu_app_secret` 都存在时注册
- `blade-agent`：仅在 `blade_agent_url`、`blade_agent_client_id`、`blade_agent_client_secret` 都存在时注册

`blade-agent` 注册时需要显式使用 `client_secret_post`，以匹配 PR 344 中 `/api/oauth/token` 的表单取参方式。

### 4. 路由设计

```text
GET  /api/auth/oauth/providers
GET  /api/auth/oauth/{provider}/authorize?redirect_uri=...
GET  /api/auth/oauth/{provider}/callback
GET  /api/auth/me
```

`authorize` 流程：

1. 校验 provider 是否存在
2. 校验 `redirect_uri`
3. 将 `{provider, state} -> redirect_uri` 存入 session
4. 调用 `client.authorize_redirect()` 跳转到 provider

`callback` 流程：

1. 从 session 取回原始 `redirect_uri`
2. 用 Authlib 完成 `code -> token`
3. 调用 `userinfo`
4. 将 provider 返回数据映射为统一 `OAuthUserInfo`
5. 生成本地用户与 JWT
6. 302 回前端 `redirect_uri?token=...`，失败则回 `redirect_uri?error=...`

`redirect_uri` 校验策略：

1. `localhost` / `127.0.0.1` 任意端口默认允许
2. 当前请求 `base_url` 对应 origin 默认允许
3. `oauth_allowed_redirect_origins` 白名单额外允许

### 5. JWT / API Key 共存策略

新增统一依赖 `require_write_access()`，用于替代当前 `_require_api_key()`：

1. 若 `Authorization: Bearer <jwt>` 可被本地 JWT 成功解析，则放行
2. 否则若 `Authorization` 匹配 API Key，则放行
3. 若未配置任何 provider 且未配置 API Key，保持兼容放行
4. 否则返回 401

说明：

- 该依赖只用于写接口
- `GET /api/auth/me` 仅接受本地 JWT，不接受 API Key

## 前端设计

### 1. 登录态模型

使用 `AuthContext` 维护：

```ts
type AuthUser = {
  id: string
  username: string
  avatar_url: string | null
}
```

状态：

- `token`
- `user`
- `providers`
- `loading`
- `authEnabled`

初始化行为：

1. 尝试从 `localStorage` 读取 token
2. 拉取 provider 列表
3. 若有 token，则请求 `/api/auth/me` 校验
4. 若无 provider，则认为前端认证关闭，允许进入主界面

### 2. 路由

```tsx
<Routes>
  <Route path="/login" element={<LoginPage />} />
  <Route path="/auth/callback/:provider" element={<OAuthCallbackPage />} />
  <Route element={<AuthGuard />}>
    <Route element={<AppShell />}>
      {/* 现有页面 */}
    </Route>
  </Route>
</Routes>
```

`AuthGuard` 规则：

1. 如果 `authEnabled=false`，直接放行
2. 如果已有有效 token，放行
3. 否则跳转 `/login?next=...`

### 3. 登录页

登录页只展示 OAuth 登录按钮，不新增密码表单。

按钮文案：

- `使用飞书登录`
- `使用 Blade Agent 登录`

点击后通过浏览器导航到：

```text
/api/auth/oauth/{provider}/authorize?redirect_uri={frontend_origin}/auth/callback/{provider}?next=...
```

### 4. 回调页

回调页负责：

1. 从 URL 读取 `token` / `error`
2. 成功时调用 `setToken(token)` 并跳转 `next`
3. 失败时展示错误并返回登录页

## 测试策略

1. `UserDB`：覆盖首次创建、重复登录、按 `union_id` 关联
2. OAuth 路由：覆盖 provider 列表、非法 redirect_uri、完整 callback 成功链路
3. 写接口鉴权：覆盖 JWT、API Key、兼容开放模式三种路径
4. 前端：本轮不补单测，使用 `npm run build` 做类型与构建验证

## 安全考虑

1. OAuth state 使用 `SessionMiddleware` 持久化，`same_site="lax"`
2. `redirect_uri` 限制 localhost / 同源 / 白名单，避免开放重定向
3. 前端只保存本地 JWT，不接触 OAuth client secret
4. 本轮不将 JWT 自动注入 HTML 或 cookie，降低 CSRF 面
