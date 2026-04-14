# 技术设计：Casdoor 统一认证

## 整体架构

```text
┌──────────┐
│   飞书   │  ← Casdoor 内置 Lark Provider
└────┬─────┘
     ▼
┌────────────────────────────────────────────┐
│                  Casdoor                   │
│  Docker + SQLite                           │
│  Organization: blade-hq                    │
│                                            │
│  OIDC discovery: /.well-known/openid-configuration
│  JWKS: 由 discovery 返回 jwks_uri           │
│                                            │
│  App: blade-agent                          │
│  App: skill-registry                       │
└───────────────┬────────────────────────────┘
                │
        Casdoor access token
        aud = OIDC_SHARED_RESOURCE_AUDIENCE
                │
     ┌──────────┴──────────┐
     ▼                     ▼
┌────────────┐      ┌──────────────┐
│blade-agent │      │skill-registry│
│OIDC Client │      │OIDC Client    │
│API Accepts │      │API Accepts    │
│shared aud  │      │shared aud     │
└────────────┘      └──────────────┘
```

关键点：

- Casdoor Application 的 `redirectUris` 指向两个后端的 callback 路径，而不是前端 `/auth/callback/...`
- blade-agent 的 OIDC 登录额外请求共享内部 API audience（`resource` 参数），这样同一个 Casdoor token 才能安全透传给 skill-registry
- skill-registry 仍可继续给自己的前端签发本地 session JWT；blade-agent 的 OIDC 登录则直接把 Casdoor access token 交给前端使用

## Token 验证原则

两个项目统一遵循以下原则：

1. 通过 Casdoor OIDC discovery 拉取 `issuer`、`jwks_uri` 等元数据
2. 缓存 discovery 结果和 JWKS，支持 TTL 失效与 `kid` miss 触发刷新
3. 只接受 `RS256`（或配置允许的 Casdoor JWT 算法）
4. 严格校验 `iss`、`aud`、`exp`、`nbf`、`sub`
5. 不使用 `verify_aud=False` 绕过 audience 校验
6. token 验证成功后，再在本地 DB 查找或创建用户

## S2S 技能发布主流程

```text
用户在 blade-agent 用 Casdoor 登录
  → blade-agent authorize 请求带 resource=OIDC_SHARED_RESOURCE_AUDIENCE
  → callback 返回 Casdoor access token 给前端
  → 前端后续调用 blade-agent API 都携带该 token
  → 调用 POST /api/sessions/{id}/skill-publish
  → blade-agent 直接转发原 Authorization header 给 skill-registry
  → skill-registry 用 discovery + JWKS 校验 token，且 aud 必须命中共享 audience
  → skill-registry 以 sub 作为统一用户标识落本地用户表
```

边界：

- 如果 blade-agent 当前是密码登录模式（Bearer 为本地 JWT），则不能把该 token 透传到 skill-registry
- 该场景下只有两种兼容方式：
  - skill-registry 未开启 OIDC（本地开发开放写入）
  - 或者用户改为 Casdoor 登录后再发布

## 一、Casdoor 部署配置

### Docker Compose

在 skill-registry 项目根目录新增 `docker-compose.casdoor.yml`：

```yaml
services:
  casdoor:
    image: casbin/casdoor:latest
    ports:
      - "8000:8000"
    volumes:
      - ./casdoor/app.conf:/conf/app.conf:ro
      - ./casdoor/init_data.json:/init_data.json:ro
      - casdoor_data:/data
    restart: unless-stopped

volumes:
  casdoor_data:
```

说明：

- 不使用 `casdoor-all-in-one` 来声称“内含 SQLite”；本方案明确以 `app.conf` 指定 SQLite
- `casdoor_data` 持久化 SQLite 文件

### `casdoor/app.conf`

以下只列出与本方案直接相关的关键项，其余项沿用 Casdoor 官方 `conf/app.conf` 默认值：

```ini
driverName = sqlite3
dataSourceName = file:/data/casdoor.db?cache=shared&_fk=1
origin = "http://localhost:8000"
initDataFile = "/init_data.json"
initDataNewOnly = true
```

### `casdoor/init_data.json`

`init_data.json` 不应手写成极简结构，必须以 Casdoor 官方 `init_data.json.template` 或从已配置实例导出的 JSON 为基准，再填入本项目需要的资源。

下面是与本方案相关的关键片段（示意用 `jsonc`，最终文件请以官方 template/export 生成）：

```jsonc
{
  "organizations": [
    {
      "owner": "admin",
      "name": "blade-hq",
      "displayName": "Blade HQ",
      "websiteUrl": "https://blade.example.com",
      "passwordType": "bcrypt"
    }
  ],
  "certs": [
    {
      "owner": "admin",
      "name": "cert-jwt",
      "displayName": "JWT Cert",
      "scope": "JWT",
      "type": "x509",
      "cryptoAlgorithm": "RS256",
      "bitSize": 4096
    }
  ],
  "providers": [
    {
      "owner": "admin",
      "name": "provider-lark",
      "displayName": "飞书登录",
      "category": "OAuth",
      "type": "Lark",
      "clientId": "<FEISHU_APP_ID>",
      "clientSecret": "<FEISHU_APP_SECRET>"
    }
  ],
  "applications": [
    {
      "owner": "admin",
      "name": "blade-agent",
      "displayName": "Blade Agent",
      "organization": "blade-hq",
      "clientId": "<CASDOOR_BLADE_AGENT_CLIENT_ID>",
      "clientSecret": "<CASDOOR_BLADE_AGENT_CLIENT_SECRET>",
      "cert": "admin/cert-jwt",
      "enablePassword": true,
      "enableSignUp": true,
      "providers": [
        {
          "name": "provider-lark",
          "canSignUp": true,
          "canSignIn": true,
          "canUnlink": false,
          "prompted": false,
          "alertType": "None"
        }
      ],
      "grantTypes": ["authorization_code", "refresh_token"],
      "redirectUris": [
        "http://localhost:<blade-agent-backend-port>/api/auth/oauth/casdoor/callback"
      ],
      "tokenFormat": "JWT-Standard"
    },
    {
      "owner": "admin",
      "name": "skill-registry",
      "displayName": "Skill Registry",
      "organization": "blade-hq",
      "clientId": "<CASDOOR_SKILL_REGISTRY_CLIENT_ID>",
      "clientSecret": "<CASDOOR_SKILL_REGISTRY_CLIENT_SECRET>",
      "cert": "admin/cert-jwt",
      "enablePassword": false,
      "enableSignUp": false,
      "providers": [
        {
          "name": "provider-lark",
          "canSignUp": false,
          "canSignIn": true,
          "canUnlink": false,
          "prompted": false,
          "alertType": "None"
        }
      ],
      "grantTypes": ["authorization_code", "refresh_token"],
      "redirectUris": [
        "http://localhost:<skill-registry-backend-port>/api/auth/oauth/casdoor/callback"
      ],
      "tokenFormat": "JWT-Standard"
    }
  ]
}
```

注意：

- `redirectUris` 必须写后端 callback URL，不是前端页面 URL
- `applications[].providers` 是对象数组，不是纯字符串数组
- `clientId` / `clientSecret` / `cert` / `grantTypes` / `tokenFormat` 都应在种子数据里明确

## 二、skill-registry 改造

### 配置变更 (`skill_registry/config.py`)

删除配置项：

- `feishu_app_id`, `feishu_app_secret`
- `blade_agent_url`, `blade_agent_client_id`, `blade_agent_client_secret`
- `service_secret`
- `api_key`

新增配置项：

```python
# OIDC (Casdoor)
oidc_issuer_url: str = ""                  # e.g. http://localhost:8000
oidc_client_id: str = ""
oidc_client_secret: str = ""
oidc_allowed_audiences: list[str] = []     # 至少包含 OIDC_SHARED_RESOURCE_AUDIENCE
oidc_jwks_cache_ttl_seconds: int = 300
```

实现细节：

- `oidc_allowed_audiences` 需要像现有 `oauth_allowed_redirect_origins` 一样支持逗号分隔或 JSON 数组解析
- `validate_auth_security()` 需要把“启用 OIDC 时必须显式配置 `jwt_secret` 且长度达标”的约束保留下来

保留：

- `jwt_secret`（skill-registry 自己给前端签发本地 session JWT）
- `auth_db_path`
- `oauth_tls_verify`
- `oauth_callback_base_url`
- `oauth_allowed_redirect_origins`

### 认证 Provider (`skill_registry/auth/providers.py`)

只保留一个 Casdoor Provider，使用 OIDC discovery：

```python
oauth.register(
    name="casdoor",
    client_id=settings.oidc_client_id,
    client_secret=settings.oidc_client_secret,
    server_metadata_url=f"{settings.oidc_issuer_url}/.well-known/openid-configuration",
    client_kwargs={"scope": "openid profile email"},
)
```

可选优化：

- 若只允许“飞书直达”，在 authorize 时传 `provider_hint=provider-lark`

### OAuth 路由 (`skill_registry/auth/routes.py`)

保留现有 `/api/auth/oauth/*` 路由形状，删除 Feishu / blade-agent 专用 `UserInfoMapper`，改为直接读取 OIDC 标准 claims：

```python
OAuthUserInfo(
    provider_user_id=str(userinfo["sub"]),
    username=str(
        userinfo.get("preferred_username")
        or userinfo.get("name")
        or userinfo["sub"]
    ),
    avatar_url=str(userinfo["picture"]) if userinfo.get("picture") else None,
)
```

其余流程保持：

- `authorize`：Casdoor 授权跳转
- `callback`：换 token / 取 userinfo / 同步本地用户 / 签发本地 session JWT / 重定向回前端

### 认证依赖 (`skill_registry/auth/deps.py`)

删除：

- `_verify_service_token()`
- `_matches_api_key()`

新增 Casdoor verifier，流程如下：

```python
async def require_write_access(request: Request) -> str | None:
    token = _extract_bearer_value(request)
    if token is not None:
        try:
            return get_current_user_id(request)  # skill-registry 本地 session JWT
        except HTTPException:
            pass

        casdoor_user_id = await _verify_casdoor_token(token)
        if casdoor_user_id is not None:
            return casdoor_user_id

    if not get_registered_providers():
        return None  # 无 OIDC 配置时保留本地开发开放模式

    raise HTTPException(status_code=401, detail="Unauthorized")
```

`_verify_casdoor_token()` 的要求：

- 从 discovery 读取 `issuer` 和 `jwks_uri`
- 内存缓存 discovery/JWKS
- `kid` 未命中时主动刷新 JWKS 再试一次
- `jwt.decode()` 必须要求并校验：
  - `algorithms=["RS256"]`
  - `issuer=discovery["issuer"]`
  - `audience=settings.oidc_allowed_audiences`
  - `options={"require": ["exp", "nbf", "iss", "sub", "aud"]}`

### 数据库 (`skill_registry/auth/db.py`)

保留现有表结构，避免一次性 destructive migration；但认证语义改成只认 `provider="casdoor"` + `provider_user_id=sub`。

新增：

```python
def ensure_casdoor_user(
    self,
    casdoor_sub: str,
    username: str,
    avatar_url: str | None = None,
) -> User:
    ...
```

同时调整：

- `find_or_create_oauth_user()` 去掉基于 `union_id` 的关联逻辑
- `OAuthUserInfo.union_id` 字段可先保留兼容，但不再写入/读取
- 历史 `union_id` 列保留即可，不需要阻塞本次改造

### 前端变更

`web/src/pages/LoginPage.tsx`

- `providerLabels` 改成 `{ casdoor: "使用统一登录" }`

`web/src/api/http.ts`

- 删除 `getStoredApiKey()` / `hasConfiguredApiKey()`
- 所有写接口只走登录态 token 或后端降级开放

`web/src/AuthContext.tsx`

- 删除 `hasLegacyAccess`
- `authEnabled` 仅由 `providers.length > 0` 决定

### `.env.example`

```env
# --- 认证 (OIDC via Casdoor) ---
SKILL_REGISTRY_OIDC_ISSUER_URL=http://localhost:8000
SKILL_REGISTRY_OIDC_CLIENT_ID=
SKILL_REGISTRY_OIDC_CLIENT_SECRET=
SKILL_REGISTRY_OIDC_ALLOWED_AUDIENCES=https://blade-hq.internal/api
SKILL_REGISTRY_OIDC_JWKS_CACHE_TTL_SECONDS=300
SKILL_REGISTRY_JWT_SECRET=
SKILL_REGISTRY_AUTH_DB_PATH=./data/auth.db
SKILL_REGISTRY_OAUTH_ALLOWED_REDIRECT_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
SKILL_REGISTRY_OAUTH_CALLBACK_BASE_URL=
SKILL_REGISTRY_OAUTH_TLS_VERIFY=true
```

## 三、blade-agent 改造

### 删除模块

- `server/src/blade_agent/server/oauth/provider/` — 删除整个 OAuth Provider 模块
- `app.py` 中删除 `oauth_provider.router`

### 保留并重写的模块

以下模块不应整体删除，而应复用现有路径改造成 Casdoor OIDC：

- `server/src/blade_agent/server/oauth/consumer/providers.py`
- `server/src/blade_agent/server/oauth/consumer/routes.py`
- `server/src/blade_agent/server/oauth/models.py`

原因：

- 当前前端已经依赖 `/api/auth/oauth/providers`
- 当前回调链路已经有 redirect_uri 校验、Session state 存储、`authorize_base_url` 响应格式
- 复用现有 consumer 路由的改造成本最低

### 配置变更

删除：

- `FEISHU_APP_ID`, `FEISHU_APP_SECRET`
- `OAUTH_CLIENTS`
- `SKILL_REGISTRY_SERVICE_SECRET`

新增：

```env
CASDOOR_ISSUER_URL=http://localhost:8000
CASDOOR_CLIENT_ID=
CASDOOR_CLIENT_SECRET=
CASDOOR_RESOURCE_AUDIENCE=https://blade-hq.internal/api
CASDOOR_JWKS_CACHE_TTL_SECONDS=300
```

保留：

- `JWT_SECRET`（密码登录模式仍使用本地 JWT）
- `DISABLE_PASSWORD_AUTH`
- `SKILL_REGISTRY_URL`
- `OAUTH_CALLBACK_BASE_URL`
- `OAUTH_ALLOWED_REDIRECT_ORIGINS`

### 认证依赖 (`server/src/blade_agent/server/deps.py`)

`get_current_user_id()` 与 `get_current_user_id_with_query_token()` 都要改成：

1. 先尝试本地 JWT（密码登录）
2. 再尝试 Casdoor JWT（OIDC 登录）

Casdoor JWT 验证要求：

- discovery + JWKS 缓存
- `audience=os.environ["CASDOOR_RESOURCE_AUDIENCE"]`
- 成功后 `ensure_casdoor_user(sub, username, avatar_url)`，让本地用户表与 session/ownership 逻辑继续工作

### 用户库 (`server/src/blade_agent/server/auth.py`)

保留：

- `create()` / `verify()` / `create_token()` / `verify_token()`（密码模式）

新增：

- `ensure_casdoor_user()`，语义与 skill-registry 对称
- `find_or_create_oauth_user()` 去掉 `union_id` 依赖，统一使用 `provider="casdoor"` + `provider_user_id=sub`

### OAuth Consumer (`server/src/blade_agent/server/oauth/consumer/*.py`)

#### `providers.py`

把 Feishu 直连改为注册 Casdoor OIDC Provider：

```python
oauth.register(
    name="casdoor",
    client_id=os.environ["CASDOOR_CLIENT_ID"],
    client_secret=os.environ["CASDOOR_CLIENT_SECRET"],
    server_metadata_url=f"{os.environ['CASDOOR_ISSUER_URL'].rstrip('/')}/.well-known/openid-configuration",
    client_kwargs={"scope": "openid profile email"},
)
```

#### `routes.py`

保留现有 `/api/auth/oauth/providers`、`/authorize`、`/callback` 三个路由。

关键改造：

- `providers` 返回值里 provider 名称变为 `casdoor`
- `authorize` 调 Casdoor 时增加：

```python
return await client.authorize_redirect(
    request,
    backend_callback,
    state=state,
    resource=os.environ["CASDOOR_RESOURCE_AUDIENCE"],
)
```

- `callback` 从 Casdoor 标准 claims 构造 `OAuthUserInfo`
- `callback` 成功后不再给 OIDC 登录重新签本地 JWT，而是直接把 Casdoor `access_token` 返回给前端
- `request.session["user_id"]` 仍可保留，继续支持浏览器态的短链路/session fallback

说明：

- `auth-store` 当前只保存一个 `token` 字段，直接存 Casdoor access token 即可，不需要新增后端 token 持久化
- 密码登录仍返回本地 JWT；因此前端 `token` 字段允许两种类型并由后端 verifier 区分

### 密码登录路由 (`server/src/blade_agent/server/routes/auth.py`)

`register` / `login` / `me` / `logout` 保持现状即可：

- 密码模式继续发本地 JWT
- `me` 通过升级后的 `get_current_user_id()` 同时兼容本地 JWT 与 Casdoor JWT

### 技能发布 (`server/src/blade_agent/server/routes/skill_data.py`)

`skill_publish()` 需要新增 `request: Request` 参数，并转发当前请求的 `Authorization` 头：

```python
auth_header = request.headers.get("Authorization", "").strip()
if _is_verified_casdoor_token(auth_header):
    headers = {"Authorization": auth_header}
else:
    headers = {}
    # 如果 registry 开启 OIDC，这里应该直接报错，而不是继续伪造 service token
```

规则：

- Bearer 为 Casdoor token：原样透传给 skill-registry
- Bearer 为本地 JWT：如果 skill-registry 开启 OIDC，返回 409/400，提示需要统一登录后再发布
- 不再生成 `blade-agent-service` JWT

### Socket.IO (`server/src/blade_agent/server/socketio_handlers.py`)

该文件当前直接调用 `verify_token()`，只认本地 JWT。

必须改为复用与 `deps.py` 相同的“本地 JWT / Casdoor JWT 双栈校验”逻辑，否则：

- OIDC 登录后 HTTP API 可用
- 但 WebSocket / 实时会话会直接鉴权失败

### 前端变更

`web/apps/web/src/pages/LoginPage.tsx`

- `OAUTH_PROVIDER_LABELS` 改为 `{ casdoor: "统一登录" }`

`web/apps/web/src/pages/OAuthCallbackPage.tsx`

- provider 展示名改为 `casdoor`

`web/packages/core/src/stores/auth-store.ts`

- 结构不需要改
- 现有 `setToken()` 已经可用，不需要新增方法
- `token` 既可能是本地 JWT，也可能是 Casdoor access token

## 四、Token 生命周期

### skill-registry Web 登录

```text
1. 前端 → /api/auth/oauth/casdoor/authorize
2. Casdoor 回调到 skill-registry 后端 callback
3. 后端用 code 换 token，读取 userinfo / id_token claims
4. 同步本地用户
5. skill-registry 给自己的前端签本地 session JWT（HS256）
6. 前端后续访问 skill-registry 时用本地 session JWT
```

### blade-agent 密码登录

```text
1. POST /api/auth/login
2. blade-agent 校验用户名密码
3. 返回本地 JWT（HS256）
```

### blade-agent Casdoor 登录

```text
1. 前端 → /api/auth/oauth/casdoor/authorize?resource=OIDC_SHARED_RESOURCE_AUDIENCE
2. Casdoor 回调到 blade-agent 后端 callback
3. 后端校验并同步本地用户
4. 后端把 Casdoor access token 原样回传前端
5. 前端后续访问 blade-agent API 时直接携带该 Casdoor token
```

### blade-agent → skill-registry 发布

```text
1. 前端持有的 Bearer token 为 Casdoor access token（aud=OIDC_SHARED_RESOURCE_AUDIENCE）
2. POST /api/sessions/{id}/skill-publish 时，该 token 先进入 blade-agent
3. blade-agent 本地验证 token，并复用同一 Authorization 头调用 skill-registry
4. skill-registry 验证相同 token，并将 sub 映射为本地用户
```

## 五、文件变更清单

### skill-registry（本项目）

| 文件 | 操作 | 说明 |
|------|------|------|
| `skill_registry/config.py` | 修改 | 删除 legacy auth 配置，新增 OIDC audience/JWKS 缓存配置 |
| `skill_registry/auth/providers.py` | 重写 | 只注册 Casdoor OIDC |
| `skill_registry/auth/routes.py` | 修改 | 删除 provider-specific mapper，改用 OIDC 标准 claims |
| `skill_registry/auth/deps.py` | 修改 | 删除 service token / API key，新增 discovery + JWKS 校验 |
| `skill_registry/auth/db.py` | 修改 | 增加 `ensure_casdoor_user()`，停止使用 `union_id` |
| `skill_registry/main.py` | 修改 | 启动时校验新的 OIDC 配置 |
| `skill_registry/routers/skills.py` | 修改 | `_require_api_key` 语义改为统一写权限校验 |
| `skill_registry/routers/resources.py` | 修改 | 同上 |
| `web/src/pages/LoginPage.tsx` | 修改 | provider label 改为 Casdoor |
| `web/src/api/http.ts` | 修改 | 删除 API Key 逻辑 |
| `web/src/AuthContext.tsx` | 修改 | 删除 `hasLegacyAccess` |
| `.env.example` | 修改 | 更新 OIDC 配置说明 |
| `tests/test_auth_oauth.py` | 重写 | 适配 Casdoor OIDC |
| `tests/test_auth_write_access.py` | 新增/修改 | 覆盖本地 JWT / Casdoor JWT / 无认证降级三种路径 |
| `docker-compose.casdoor.yml` | 新增 | Casdoor 部署 |
| `casdoor/app.conf` | 新增 | SQLite + initData 关键配置 |
| `casdoor/init_data.json` | 新增 | 基于官方 template/export 的种子数据 |

### blade-agent（`~/code-space/blade-agent`）

| 文件 | 操作 | 说明 |
|------|------|------|
| `server/src/blade_agent/server/oauth/provider/` | 删除 | 删除旧 OAuth Provider |
| `server/src/blade_agent/server/oauth/consumer/providers.py` | 重写 | Feishu 直连改为 Casdoor OIDC |
| `server/src/blade_agent/server/oauth/consumer/routes.py` | 修改 | `authorize` 增加 resource，`callback` 返回 Casdoor token |
| `server/src/blade_agent/server/oauth/models.py` | 微调 | `union_id` 保留兼容但不再依赖 |
| `server/src/blade_agent/server/auth.py` | 修改 | 新增 `ensure_casdoor_user()` |
| `server/src/blade_agent/server/deps.py` | 修改 | 本地 JWT / Casdoor JWT 双栈校验 |
| `server/src/blade_agent/server/routes/skill_data.py` | 修改 | 转发 Authorization，删除 service JWT 逻辑 |
| `server/src/blade_agent/server/socketio_handlers.py` | 修改 | WebSocket 也要支持 Casdoor JWT |
| `server/src/blade_agent/server/app.py` | 修改 | 保留 consumer router，删除 provider router |
| `web/apps/web/src/pages/LoginPage.tsx` | 修改 | provider label 改为 Casdoor |
| `web/apps/web/src/pages/OAuthCallbackPage.tsx` | 修改 | provider 展示名改为 Casdoor |
| `web/packages/core/src/stores/auth-store.ts` | 轻微修改或不变 | 继续复用单一 `token` 字段 |
| `.env.example` | 修改 | 增加 Casdoor 配置，删除 legacy provider 配置 |
| `tests/server/test_auth_oidc.py` | 新增/修改 | 覆盖本地 JWT / Casdoor JWT / Socket.IO 连接 |

## 六、风险与边界

### 风险

1. **Casdoor 单点故障**：未登录用户无法完成统一登录；已登录用户仍可依赖本地 session JWT（skill-registry）或已签发 Casdoor token（blade-agent）继续工作到 token 过期。
2. **Token 过期**：Casdoor access token 默认较短，blade-agent OIDC 登录态会自然过期；refresh token 自动续期不在本次范围。
3. **用户迁移**：两边历史 `provider=feishu` / `provider=blade-agent` / `union_id` 记录保留但不再新增，用户需要重新用 Casdoor 登录一次。
4. **共享 audience 的边界**：只有明确持有 `OIDC_SHARED_RESOURCE_AUDIENCE` 的 token 才能跨系统透传；如果未来拆分为更多后端，需要重新规划 audience，而不是继续扩大 allowlist。

### 不在范围内

- Refresh token 自动续期
- Casdoor RBAC / 细粒度权限控制
- 多 Organization / 多租户支持
- 用 token exchange 替代共享 resource audience
