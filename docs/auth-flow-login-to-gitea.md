# 认证链路详解：从「点登录」到「bh 调 Gitea」

> 本文把一次完整的登录 + Gitea 操作拆开，带真实代码行号。涉及两个代码库：
> - **SDK**：`blade-auth-client`（仓库 `blade-hq/blade-oauth` 的 `sdk/python/`），
>   bh 与 ba 共用
> - **bh**：本仓库 `skill_registry/`
>
> 行号基于当前版本（SDK ≥0.4.6），升级 SDK 后可能漂移；以函数名为准。
>
> 配套阅读：SDK 自带 `sdk/python/docs/工作原理.md`（§1–§11 把 SDK 侧讲得更细）。

---

## 0. 三个凭证 + 三个角色

### 凭证

| 凭证 | 签发方 | 存哪 | 用途 |
|---|---|---|---|
| **Casdoor JWT** | Casdoor | 浏览器 cookie `blade_token` | 证明「你是谁」 |
| **Gitea admin token** | Gitea | bh 进程 env `GITEA_ADMIN_TOKEN` | bootstrap、给新用户建账号 + 签 PAT |
| **Gitea user PAT** | Gitea | bh 的 `auth.db`，Fernet 加密 | 以用户身份调 Gitea |

### 角色

```
┌──────────┐    ┌─────────────────────────┐    ┌──────────┐   ┌────────┐
│ 浏览器   │ ─► │ bh (FastAPI)            │ ─► │ Casdoor  │   │ Gitea  │
│          │    │ + blade-auth-client SDK │    │ (OIDC)   │   │        │
└──────────┘    └─────────────────────────┘    └──────────┘   └────────┘
```

### 前提配置

- bh 在 Casdoor 注册为应用 `skill-registry`，client_id `2e65...`，
  回调正则 `^http://[^/]+:8010/api/auth/oauth/casdoor/callback$`
- bh 启动时 `auth/setup.py` 构造
  `BladeAuth(config, provisioner=SkillRegistryProvisioner())`

---

## 阶段 1：点登录 → 跳 Casdoor

```
浏览器点"登录"（前端先从 GET /api/auth/oauth/providers 拿到 authorize_url）
  → GET /api/auth/oauth/casdoor/authorize
        ↓
SDK fastapi/router.py:124   @router.get(LOGIN_PATH) login()
    router.py:80            _store_state(next)
                            # 生成随机 state 存内存 dict，TTL 300s，防 CSRF
    router.py:157           _build_authorize_url(...)
                            # 按 deploy_mode 拼公开 Casdoor URL：
                            #   box    → {scheme}://{浏览器 Host}:{public_port}
                            #   server → public_endpoint
                            # 拼上 /login/oauth/authorize?client_id=2e65...
                            #   &redirect_uri=...&state=...
                            #   &scope=openid profile email&response_type=code
  ← 302 跳 Casdoor
```

**设计点**：box 模式下 `redirect_uri` 用当前请求的 `Host` header 拼，换 IP/域名
不用改 yaml（见 SDK 工作原理 §9）。

---

## 阶段 2：Casdoor 登录 → 回调换 token

```
浏览器在 Casdoor 输账号密码（osadmin/osadmin123，或 mock 页 dev/dev）
  ↓ Casdoor 验通过，生成一次性 code（不是 JWT）
  ← 302 回 /api/auth/oauth/casdoor/callback?code=xxx&state=xxx
        ↓
SDK router.py:206   @router.get(CALLBACK_PATH) callback()
    router.py:86    _consume_state(state)        # 弹出 state，过期/伪造 → 400
    router.py:213   oidc_client.exchange_code(code, redirect_uri)
                    # bh 后端用 client_id + client_secret 调 Casdoor
                    #   /api/login/oauth/access_token
                    # code 换成 access_token（一个 RS256 JWT）
                    # redirect_uri 必须和阶段 1 传的完全一致
    (verify)        TokenVerifier.verify(token)  # 验签，见阶段 4
    router.py:218   call_provision_user(provisioner, claims)
                    # ↑ 进 bh 的 SkillRegistryProvisioner —— 见阶段 3
    router.py:_apply_token_cookies → write_session_cookie
                    # Set-Cookie: blade_token=<JWT>; HttpOnly
  ← 302 回首页
```

**为什么先 code 再换 JWT**：JWT 走 URL 会被浏览器历史/Referer 看到；code 一次性、
短命、只能后端用 secret 兑换，安全得多。

---

## 阶段 3：provision —— bh 第一次认识用户（建 Gitea 账号就在这）

`call_provision_user` 调到 bh 实现的 provisioner：

```
skill_registry/auth/setup.py:32   provision_user(claims)
    setup.py:35   ensure_casdoor_user(claims.sub, username, picture)
                  # users + oauth_accounts 落库（按 casdoor sub 幂等）
                  # 首次 → 新建 user_id（如 b531ee9c2ca1）
    setup.py:48   ensure_gitea_user(user, claims, udb=get_user_db())
                    ↓
skill_registry/auth/gitea_provisioning.py:218   ensure_gitea_user
    :226   fast path：get_gitea_credentials(user.id) 已有 PAT → return
           # 老用户每次请求都走这，一次 indexed SELECT，秒回
    :229   async with _provision_lock:          # 进程内串行化首登
    :231     双检 get_gitea_credentials（并发同 user 的另一个请求可能刚建好）
    → _ensure_gitea_user_locked (:108):
        assert_encryption_ready()                # 没 Fernet 密钥就不动远端
                                                 # （避免建出账号但 PAT 存不下的孤儿）
        _allocate_username(base_slug)            # email 前缀派生用户名
                                                 # 冲突加随机后缀；reserve 走
                                                 # oauth_accounts.gitea_username
                                                 # 的 UNIQUE INDEX（跨进程互斥）
        :164   admin_create_user(admin_token)    # 用 admin token 建 Gitea 用户 "dev"
                                                 # email 用合成 {user.id}@local.skill-registry
        admin_set_user_password                  # 重置成 known random_pwd
        :191   create_access_token_for_user      # BasicAuth(dev, random_pwd) 签 PAT
                                                 # ← Gitea /users/{name}/tokens 端点
                                                 #   强制 BasicAuth，admin token 不接受
        encrypt_pat(pat)                         # Fernet 加密
        :212   set_gitea_pat(user.id, 密文)      # 落 oauth_accounts.gitea_pat_encrypted
        （若中途任一步失败 → 回滚删掉刚建的 Gitea 用户，下次重试）
```

⚠️ **这步同步发生在登录回调里**——Gitea 慢/不可达会拖慢首登（最多 10s timeout）。
已知 follow-up：将来改成登录后异步 provisioning。

---

## 阶段 4：之后每个受保护请求的验签（不再碰 Casdoor）

```
浏览器 GET /api/skills  带 Cookie: blade_token=<JWT>
        ↓
skill_registry/routers/skills.py:100   get_skills_access(request)
    skills.py:107   _resolve_current_user(request)
                      ↓
    skill_registry/auth/deps.py:57   _resolve_current_user
        deps.py:70   auth.verify(token)            # SDK TokenVerifier.verify
                     # 1. 取 JWKS（verifier/jwks_cache.py，缓存 300s；
                     #    kid 找不到触发一次强制刷新）
                     # 2. 验 alg=RS256 + exp 未过 + 签名（用 Casdoor 公钥）
                     # 3. ★ 不校 aud（SDK 0.2.0 起简化策略）
        deps.py:84   auth.provision(claims)        # 又跑一次 provision_user
                     # 但 ensure_gitea_user 走 fast path（已有 PAT），秒回
    → 拿到 User
```

**★ 这里是 SSO 的根**：验签只用 Casdoor 公钥本地完成，不查 Casdoor、不校 aud。
所以 ba 签发的 JWT，bh 也能验过（同一个 Casdoor 的同一对签名 key）。配合
cookie 同名 `blade_token` + localhost 同域（cookie 不区分端口），ba 登录后
打开 bh 会被静默登录 + 静默触发阶段 3 的 Gitea 注册。

> mock 模式同理成立：SDK 的 mock keypair 是**硬编码常量**
> （`mock/local_casdoor.py:_MOCK_PRIVATE_PEM`，0.4.2+），所有 mock 服务共用，
> 跨服务 JWT 默认互认。

---

## 阶段 5：bh 用 PAT 调 Gitea

```
skill_registry/routers/skills.py:109   get_gitea_credentials(user.id)
                                        # 取 (gitea_username, 加密 PAT)
    skills.py:113   decrypt_pat(encrypted)      # Fernet 解密 → 明文 PAT（仅内存）
    skills.py:117   return SkillsAccess(client, pat, user, gitea_username)
        ↓ 路由用 access.token (= user PAT) 调 Gitea
    skills.py:221/225/243/259  list_my_repos / list_repos_in_org(token=PAT)
        → Gitea 用这把 PAT 判断该用户对每个 repo 的可见性，
          自动隐藏没权限的私有仓库
```

- **登录用户**：用自己的 PAT 调 → Gitea 真实判权限
- **匿名**（无 cookie）：`get_skills_access` 走 `skills.py:128`，
  用 admin token + service 层限制只看 preset orgs
- **写操作**（fork/delete/star）：`require_skills_write` 拒匿名（401），
  登录用户走 PAT，Gitea 再判 403

---

## 全链路一图流

```
[点登录]
  → SDK /login: 存 state, 拼 authorize_url → 302 Casdoor

[Casdoor 输密码]
  → 302 /callback?code

[/callback]
  → exchange_code: code → JWT
  → TokenVerifier.verify (验签, 不校 aud)
  → provision_user:
       ensure_casdoor_user  (users + oauth_accounts)
       ensure_gitea_user    (admin token 建 Gitea 用户 + BasicAuth 签 PAT + Fernet 落库)
  → Set-Cookie: blade_token=JWT → 302 首页

[每个请求]
  → _resolve_current_user:
       auth.verify(cookie JWT)   ← SSO 根：本地验签, 不查 Casdoor
       auth.provision            ← fast path, 秒回
  → get_skills_access:
       解密 user PAT
  → 用 PAT 调 Gitea            ← Gitea 真实判权限
```

---

## 关键不变量

1. **PAT 永不出后端**：浏览器只见 Casdoor JWT；Gitea PAT 全程 bh 后端持有，
   连流式下载（`/skills/.../download`）都是后端用 PAT 拉 archive 再 stream 给浏览器，
   URL 不带 token。
2. **加密密钥缺失 = 不动远端**：`assert_encryption_ready()` 在建 Gitea 用户前先校验。
3. **跨进程互斥**：`oauth_accounts.gitea_username` UNIQUE INDEX + 进程内 asyncio.Lock。
4. **验签不查 Casdoor**：JWKS 本地缓存 300s，所以 Casdoor 短暂不可用不影响已登录用户。
5. **provision 每请求都跑但幂等**：`ensure_gitea_user` fast path 一次 SELECT 就返回。

---

## 跨 app 的已知坑（见 refactor-gitea-mapping.md §10）

多个 app 各自跑 provisioning 时，用户名派生逻辑不一致 + 随机后缀 + 只查自己库，
会导致同一个 Casdoor 用户在不同 app 映射到**不同 Gitea 账号**（身份分裂）。
解法：以 Casdoor `sub` 为锚做确定性派生，或让 bh 当统一 provisioning 服务，
别的 app 来取 PAT 而不自己建账号。本次未实现，记为 follow-up。
