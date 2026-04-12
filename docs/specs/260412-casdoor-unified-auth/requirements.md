# 统一认证改造：Casdoor 作为中心 IdP

## 背景

当前 skill-registry 同时支持 4 种认证方式（Feishu OAuth、blade-agent OAuth、Service Token、API Key），blade-agent 既是 OAuth Consumer（接飞书）又是 OAuth Provider（给 skill-registry 用）。这导致：

- 认证逻辑复杂，两个项目各自维护独立的用户表，身份难以统一
- 新增系统需要在多处配置密钥和关联关系
- Service Token 用 shared secret 签名，每增一个系统就多一组密钥

## 目标

引入 Casdoor 作为统一的 OIDC Identity Provider，所有系统（blade-agent、skill-registry、未来系统）都变成纯 OIDC Client。

## 需求

### R-01：统一登录入口

- 所有系统的用户登录统一由 Casdoor 处理
- Casdoor 对接飞书（Lark）OAuth，未来可扩展 GitHub、Google 等
- blade-agent 保留密码登录作为开发模式（通过环境变量 `DISABLE_PASSWORD_AUTH` 控制，生产环境关闭）

### R-02：跨系统身份统一

- 用户在 blade-agent 和 skill-registry 中使用同一个 Casdoor user ID
- 在 blade-agent 中发布技能到 skill-registry 时，身份无缝传递
- 不再需要 union_id 或 shared secret 来关联身份

### R-03：简化 skill-registry 认证

- skill-registry 只接受 Casdoor OIDC 一种认证方式
- 去掉：Feishu 直连、blade-agent OAuth Provider、Service Token、API Key
- 保留降级模式：无 OIDC 配置时所有写操作开放（本地开发用）

### R-04：简化 blade-agent 认证

- 去掉 OAuth Provider 角色（不再给 skill-registry 当 IdP）
- 去掉 Feishu OAuth Consumer（飞书登录由 Casdoor 处理）
- 保留密码登录（开发模式）+ 新增 Casdoor OIDC 登录

### R-05：SSO 体验

- 用户在 blade-agent 登录后访问 skill-registry 无需再次登录（Casdoor 同组织 SSO）

### R-06：S2S 技能发布

- blade-agent 发布技能时，只透传面向内部 API audience 的 Casdoor access token 给 skill-registry
- skill-registry 通过 Casdoor OIDC discovery 暴露的 `jwks_uri` 本地验证 token，无需网络回调
- 两端必须严格校验 `iss`、`aud`、`exp`、`nbf`、`sub`，不能通过关闭 audience 校验放行
- 不再需要 `SKILL_REGISTRY_SERVICE_SECRET`
- blade-agent 处于密码登录（本地 JWT）模式时，不保证跨系统身份透传；仅在 skill-registry 关闭 OIDC 校验的本地开发场景下兼容

### R-07：Casdoor 基础设施

- Docker Compose 部署，使用 SQLite（轻量）
- 注册两个 Application（blade-agent、skill-registry）在同一 Organization 下
- `init_data.json` 必须基于 Casdoor 官方 `init_data.json.template` 或导出结果生成，不能手写极简 JSON 结构
- Casdoor Application 的 `redirectUris` 必须指向两个后端的 OAuth callback 路径，而不是前端 `/auth/callback/...`

## 关键决策

| 编号 | 决策 | 理由 |
|------|------|------|
| D-01 | Casdoor 用 SQLite，Docker 单容器 | 轻量，无额外 DB 依赖 |
| D-02 | 两个 App 同一 Organization | 自动 SSO |
| D-03 | Token 格式 JWT-Standard（RS256） | 标准 OIDC claims，JWKS 可验证 |
| D-04 | OIDC discovery + JWKS 本地验证，严格校验 issuer/audience | 性能好，且不会为了兼容性牺牲安全性 |
| D-05 | S2S 仅透传面向共享内部 API audience 的用户 token | 去掉 shared secret，同时保留严格 audience 校验 |
| D-06 | 保留密码登录作为开发模式 | 开发环境不依赖 Casdoor |
| D-07 | skill-registry 保留无认证降级模式 | 本地开发兼容 |
| D-08 | `init_data.json` 以官方 template / 导出文件为准 | 避免因字段缺失导致初始化后对象不可用 |

## 非目标

- 不迁移已有用户数据（用户重新用 Casdoor 登录即可自动创建）
- 不实现 RBAC 权限控制（当前两个系统都没有细粒度权限）
- 不改变 skill-registry 的技能数据模型
