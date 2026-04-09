# 需求文档

## 简介

为 `skill_registry` 增加 OAuth Consumer 能力，使其可以接入 `blade-agent` 作为 OAuth Provider，或直接接入飞书 OAuth，从而获得统一的用户身份信息（至少包含 `id`、`username`、`avatar_url`、`union_id`）。本轮目标是补齐最小可用登录闭环，同时保持现有 API Key 写接口兼容。

## 需求

### 需求 1 - OAuth Consumer 登录入口

**用户故事：** 作为 Skill Registry 用户，我想通过飞书或 Blade Agent 登录，以便复用现有身份并在系统内被识别。

#### 验收标准

1. 当后端配置了飞书或 Blade Agent OAuth 参数时，系统应该在 `GET /api/auth/oauth/providers` 中返回可用 provider 列表。
2. 当用户访问 `GET /api/auth/oauth/{provider}/authorize` 且提供合法 `redirect_uri` 时，Skill Registry 应该发起对应 provider 的 OAuth 授权流程。
3. 当 provider 回调 `GET /api/auth/oauth/{provider}/callback` 成功时，Skill Registry 应该创建或关联本地用户，并重定向回前端回调页且携带本地 JWT。
4. 当 provider 未配置或 provider 名称不存在时，系统应该返回 404。
5. 当 `redirect_uri` 非法或不受信任时，系统应该返回 400。

### 需求 2 - 本地用户身份模型

**用户故事：** 作为开发者，我想在 Skill Registry 本地保存 OAuth 用户与第三方身份的关联关系，以便后续使用统一身份能力。

#### 验收标准

1. 当用户首次通过 OAuth 登录时，系统应该创建本地用户，并保存第三方身份映射。
2. 当同一 provider 用户再次登录时，系统应该复用已存在的本地用户，而不是重复创建。
3. 当不同 provider 返回相同 `union_id` 时，系统应该将其关联到同一个本地用户。
4. 当用户再次通过 OAuth 登录且头像或昵称发生变化时，系统应该同步更新本地用户头像和第三方账号快照字段。
5. 系统应该至少持久化 `users` 与 `oauth_accounts` 两张表。

### 需求 3 - Blade Agent 与飞书双 Provider 支持

**用户故事：** 作为平台集成开发者，我希望 Skill Registry 既能直连飞书，也能接入 Blade Agent Provider，以便在不同部署环境下都能复用用户身份。

#### 验收标准

1. 当配置了 `SKILL_REGISTRY_FEISHU_APP_ID` 和 `SKILL_REGISTRY_FEISHU_APP_SECRET` 时，系统应该注册 `feishu` provider。
2. 当配置了 `SKILL_REGISTRY_BLADE_AGENT_URL`、`SKILL_REGISTRY_BLADE_AGENT_CLIENT_ID` 和 `SKILL_REGISTRY_BLADE_AGENT_CLIENT_SECRET` 时，系统应该注册 `blade-agent` provider。
3. 当通过 `blade-agent` provider 获取用户信息时，系统应该解析其 `id`、`username`、`avatar_url` 与可选 `union_id`。
4. 当通过 `feishu` provider 获取用户信息时，系统应该解析其 `open_id`、`name`、`picture` 与可选 `union_id`。

### 需求 4 - 前端登录闭环

**用户故事：** 作为终端用户，我希望在 Web 界面中完成 OAuth 登录、回调处理和身份展示，而不需要手工复制 token。

#### 验收标准

1. 当后端存在可用 OAuth provider 且当前用户未登录时，前端应该将用户引导到 `/login` 页面。
2. 当登录页加载成功时，页面应该动态展示已配置的 OAuth 登录按钮。
3. 当 OAuth 登录成功并回到 `/auth/callback/{provider}` 时，前端应该保存 token、拉取当前用户信息并跳转回原目标页面或首页。
4. 当 OAuth 登录失败时，前端应该在回调页或登录页展示可读错误信息。
5. 当用户已登录时，页面顶部应该展示用户信息，并提供退出登录操作。

### 需求 5 - 兼容现有 API Key 写操作

**用户故事：** 作为现有系统维护者，我希望新增 OAuth 登录后，现有依赖 API Key 的写接口和脚本不被破坏。

#### 验收标准

1. 当请求携带合法用户 JWT 时，受保护写接口应该允许访问。
2. 当请求未携带 JWT，但携带合法 API Key 时，受保护写接口也应该允许访问。
3. 当系统既未配置 OAuth provider，也未配置 API Key 时，系统应该保持当前“写接口默认开放”的兼容行为。
4. 当系统配置了 OAuth provider，但请求既没有合法 JWT 也没有合法 API Key 时，系统应该拒绝写接口访问。

## 非功能性要求

1. OAuth 流程必须使用 `state` 机制防止 CSRF。
2. 前端不应持有任何 OAuth client secret。
3. 现有 Skill/Resource 读接口和索引逻辑不应因本次改动出现行为回退。
4. 本轮不引入新的权限角色模型；“是否允许写”仅按 JWT / API Key / 兼容模式判定。
