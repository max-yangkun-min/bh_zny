# 重构对应表：旧 skill_registry → Gitea 后端

> 本文档记录 `refactor/blade_hub_for_gitea` 分支的重构：把存储后端从「文件系统 +
> 自维护 SQLite 表」整体迁移到外部 Gitea 实例，并删除 Resource 子系统。
>
> 核心思路：Gitea 已经把 organization / repository / tag / release / fork /
> star / 用户 / 权限都实现好了，应用不再二次造轮子，退化为一层「业务编排 +
> 鉴权代理」。

> ⚠️ **架构已变更（`feat/provisioning-rewrite`）：Gitea 账号/PAT 经纪人已从 bh 迁到
> blade-oauth（bo）。** 现在由 bo 持 Gitea admin token，在**用户登录时** eager 建号+签 PAT、
> 加密落库，并在管理员后台提供撤销/重签。下游各 app 改向 **bo** 取 PAT：
> 服务间 `POST /api/v1/internal/gitea/pat`（`X-Internal-Secret` + `sub`），用户态
> `GET /api/v1/gitea/pat`。
> **bh 侧变化**：① 对外的 `GET /api/internal/gitea-credentials` 已**删除**；
> ② 配了 bo（`bo_internal_url`/`bo_internal_secret`）时，bh 读路径每次向 bo 取当前 PAT
> （bo 权威，撤销即时生效），bo 不可达才回退本地缓存；③ 未配 bo 时 bh 仍可用自带
> admin token 自建账号（fallback）。本文下面描述的"bh 充当统一 provisioning 单点"
> 为历史设计，仅在未接 bo 的退化模式下成立。

---

## 0. 一句话总览

| 维度 | 重构前 | 重构后 |
|---|---|---|
| Skill 存储 | 本地文件系统 `<org>/skills/<name>/versions/<ver>/` | Gitea repository |
| 版本管理 | `metadata.json` 自己维护 versions / latest / release | Gitea tag + release |
| 组织 | 目录名 + `dynamic_orgs` 表 | Gitea organization |
| 归属 | `skill_ownership` 表 | Gitea repo.owner |
| 安装/订阅 | `skill_installations` 表 | Gitea star |
| 复制 | 文件系统 `copytree` + `forked_from` 字段 | Gitea fork API（原生 parent 关系） |
| 搜索 | 本地 BM25 + embedding + jieba | Gitea `/repos/search` |
| 文件监听 | watchdog 扫描 | 无（按需实时拉 Gitea） |
| Resource 子系统 | datasource/tool/kb/agent/scenario + `tool_registry.db` | **整体删除** |
| 认证 | Casdoor 登录 | Casdoor 登录 **不变**，额外为每个用户在 Gitea 建账号 |
| 代码量 | — | 后端 -14600 行，前端 -7000 行 |

---

## 1. 核心概念对应

| 旧概念 | Gitea 概念 | 说明 |
|---|---|---|
| **Skill** | **Repository** | 一个 skill = 一个 Gitea repo。`id` = `{owner}/{name}` |
| **Org**（分类） | **Organization** | org 本质是 skill 的分类目录；preset org 启动时 bootstrap 建好 |
| **Skill 版本** | **Release（基于 tag）** | 用户在 Gitea 打 tag + 建 release；约定 `vX.Y.Z` |
| `metadata.json.latest` | 最新 release tag / 否则 default branch | 没发 release 时回落到 `main` HEAD |
| `metadata.json.release` | `is_latest=true` 的 release | Gitea 的 `/releases/latest` 取非 prerelease 最新一条 |
| `metadata.json.forked_from` | `repo.parent.full_name` | Gitea fork 原生维护，应用不再存这个字段 |
| **安装**（install） | **Star** | star = 订阅；agent 运行时只加载 starred skill |
| **卸载**（uninstall） | **Unstar** | 但带 `locked` topic 的 repo 拒绝 unstar |
| **Fork** | **Fork API** | 复制到用户个人 namespace；Gitea fork 不支持改名 |
| **Skill owner** | `repo.owner.login` | 不再有 `skill_ownership` 表 |
| **用户私有空间** | 用户的 Gitea personal namespace | 即 `{gitea_username}/*`，建账号时天然就有 |
| **preset / 精选** | repo topic `preset` | bootstrap 打 topic |
| **uninstall_disabled / 锁定** | repo topic `locked` | bootstrap 打 topic |
| **has_tools** | repo topic `has-tools` 或检测 `tools.py` 存在 | detail 端点信文件实际存在性优先 |
| **Resource**（datasource/tool/kb/agent/scenario） | — | **整体删除**，无对应 |

---

## 2. 认证与授权（方案 B）

> 决策：保留 Casdoor 登录链路不变；登录后由应用以 admin token 在 Gitea 里**自动
> 建对应账号 + 签 PAT**，之后该用户所有 Gitea 操作用他自己的 PAT，权限由 Gitea
> 真实判定。

### 三种 token

| Token | 持有者 | 用途 |
|---|---|---|
| **Casdoor JWT**（cookie `blade_token`） | 浏览器 | 证明用户身份 → 映射到 `users.id` |
| **Gitea admin token**（env `GITEA_ADMIN_TOKEN`） | 应用进程 | bootstrap 建 preset org/repo；新用户首登建 Gitea 账号 + 签 PAT；匿名读降级 |
| **Gitea user PAT**（Fernet 加密存 `oauth_accounts.gitea_pat_encrypted`） | 应用 DB | 所有「以用户身份」的 Gitea 操作 |

### 概念对应

| 旧概念 | 重构后 |
|---|---|
| Casdoor 登录 | 不变 |
| `users` 表 | 保留 |
| `oauth_accounts` 表 | 保留 + 新增 `gitea_username` / `gitea_pat_encrypted` 两列 |
| `registry.ensure_user_space()`（建文件系统私有目录） | 废弃——私有空间 = Gitea personal namespace |
| Casdoor 用户名 | 映射到 Gitea 用户名：email 前缀派生，冲突加随机后缀（`_slug_from_email`） |
| — | Gitea 用户 email：合成 `{user.id}@local.skill-registry`，避免邮箱唯一约束冲突 |

### provisioning 流程（`auth/gitea_provisioning.py`）

```
Casdoor 首登
  → ensure_casdoor_user (users + oauth_accounts 落库)
  → ensure_gitea_user:
      fast path: 已有 PAT → return
      否则:
        assert_encryption_ready()  # 没密钥不动远端，避免孤儿账号
        预占 gitea_username（UNIQUE INDEX 跨进程互斥）
        admin_create_user (admin token)
        admin_set_user_password → BasicAuth 签 PAT
          # Gitea /users/{name}/tokens 端点强制 BasicAuth，admin token 不接受
        Fernet 加密 PAT → set_gitea_pat
      失败回滚：删掉刚建的 Gitea 账号
```

---

## 3. 权限可见性对应

| 场景 | 旧实现 | 重构后 |
|---|---|---|
| 公开 skill 所有人可见 | 系统 org 目录 | preset org 下的 public repo |
| 私有 skill 仅本人 | 用户私有目录 `<user_id>/skills/` | 用户 personal namespace 下的 private repo |
| 登录用户能看到哪些 | `_visible_skills` 过滤 | 用 user PAT 调 Gitea，**Gitea 真实判定**（own + collab + org 成员） |
| 匿名能看到哪些 | 公开 org | admin token + service 层限制到 preset orgs（`_enforce_anonymous_org_allowlist`） |
| 写操作鉴权 | `require_write_access` | `require_skills_write`：拒匿名（401），登录用户走 PAT，Gitea 再判 403 |
| locked skill 不准卸载 | `skill_flags.json` + 后端校验 | 取 repo topics 含 `locked` → 403；topic 取失败 fail-closed 503 |

---

## 4. API 端点对应

### 保留（语义迁到 Gitea，URL 不变，前端无需改）

| 端点 | 旧实现 | 新实现 |
|---|---|---|
| `GET /skills/orgs` | `registry.org_map` | preset orgs + 用户 Gitea orgs + personal namespace |
| `GET /skills` | 文件系统扫描 | preset orgs 的 `list_repos_in_org` + 登录用户 `/user/repos`，去重 |
| `GET /skills/search` | BM25 + embedding | Gitea `/repos/search`（匿名按 preset org 逐个搜累加） |
| `GET /skills/{org}/{name}` | 读 metadata + SKILL.md | repo + latest release + SKILL.md（Contents API） |
| `GET /skills/{org}/{name}/versions` | metadata.versions | Gitea `/releases` |
| `GET /skills/{org}/{name}/versions/{ver}` | versions 目录 | 按 tag 读 Contents |
| `GET /skills/{org}/{name}/files` | `rglob` 本地目录 | Contents API 递归（带 max_files/max_dirs 上限 + truncated 标记） |
| `GET /skills/{org}/{name}/files/{path}` | 读本地文件 | Contents API（path 拒 `..`/空段/绝对路径） |
| `GET /skills/{org}/{name}/download` | 本地打 zip 流 | **后端 httpx 流式代理** Gitea archive（token 不进 URL） |
| `DELETE /skills/{org}/{name}` | `rmtree` + 删表 | Gitea `delete_repo`（权限交 Gitea） |
| `POST /skills/{org}/{name}/fork` | `copytree` + 记 `forked_from` | Gitea `fork` API（无 target_name 参数） |
| `POST /orgs` | 建目录 + `dynamic_orgs` | Gitea `create_org` |
| `DELETE /orgs/{name}` | `rmtree` + 删表 | Gitea `delete_org` |
| `GET /me/skills` | `skill_installations` 表 | Gitea `/user/starred` |
| `POST /me/skills/{org}/{name}/install` | 插表 | Gitea `star` |
| `DELETE /me/skills/{org}/{name}/install` | 删表 | Gitea `unstar`（locked 拒绝） |
| `GET /api/health` | skill_count + resource_counts + embedding | `gitea_configured` + `gitea_reachable` |

### 删除

| 端点 | 原因 |
|---|---|
| `POST /skills/{org}/{name}/versions/{ver}`（上传新版本） | 内容写入交给 Gitea（git push / Web 编辑） |
| `PUT /skills/{org}/{name}/release`（设正式版） | 发版在 Gitea Web 操作 |
| `/api/resources/*`（全部） | Resource 子系统删除 |
| `/api/templates/*` | Resource handler 模板 |
| `/api/me/resources/*` | Resource 安装 |

### 新增（service-to-service 内部接口）

| 端点 | 作用 |
|---|---|
| ~~`GET /api/internal/gitea-credentials`~~ | **已删除（`feat/provisioning-rewrite`）。** 经纪人迁到 bo：别的 app 改向 bo 取 PAT —— 服务间走 `POST {bo}/api/v1/internal/gitea/pat`（`X-Internal-Secret` + `sub`），返回 `{gitea_base_url, gitea_username, token}`。 |

> 详见 [auth-flow-login-to-gitea.md](./auth-flow-login-to-gitea.md)。

---

## 5. 数据库变化

### auth.db（保留）

| 表 | 变化 |
|---|---|
| `users` | 不变 |
| `oauth_accounts` | **+ `gitea_username` / `gitea_pat_encrypted` 两列**；`gitea_username` 上 partial UNIQUE INDEX |
| `skill_ownership` | 废弃（owner = Gitea repo.owner） |
| `skill_installations` | 废弃（= Gitea star） |
| `user_bootstrap` | 废弃 |
| `dynamic_orgs` | 废弃（= Gitea orgs） |

> 废弃的表在老库里数据保留（schema 不再 CREATE，read/write 方法已删），便于回滚。

### tool_registry.db（整库删除）

`resources` / `discovered_tools` / `resource_health_logs` / `resource_installations`
全部随 Resource 子系统删除。

---

## 6. 删除的模块/子系统

### 后端

| 路径 | 原因 |
|---|---|
| `routers/resources.py`、`handlers/`（5 类 handler） | Resource 子系统 |
| `resource_models.py` / `resource_schemas.py` / `resource_service.py` / `tool_models.py` | 同上 |
| `search/`（bm25/document/embedding/engine）、`embeddings/` | 退回 Gitea 原生搜索 |
| `watcher.py` | 不再扫文件系统 |
| `registry.py` / `metadata.py` / `parser.py`（旧版） | 文件系统存储逻辑 |
| `health_checker.py` | Resource 健康检查 |
| `database.py` | tool_registry.db ORM |
| `alembic/` | 不再需要 ORM migration |
| 依赖：`jieba` `rank-bm25` `watchdog` `openai` `mcp` `sqlmodel` `aiosqlite` 各种数据库驱动 `numpy` `alembic` `python-multipart` | 随上面模块删除 |

### 前端

| 路径 | 原因 |
|---|---|
| `Tool/DataSource/KnowledgeBase/Agent/Scenario` × `List/Register/Detail`（15 个页面） | Resource 子系统 |
| `UploadPage` | 不再做应用内上传/发版 |
| `FileEditor` / `MarkdownEditor` / `SaveVersionDialog` / `ConfigForm` | 不再做应用内编辑 |
| `api/resourceClient.ts` / `resourceTypes.ts` | Resource API |

### 新增模块

| 路径 | 作用 |
|---|---|
| `gitea/client.py` | Gitea REST API v1 异步封装（trust_env=False 不走系统代理） |
| `gitea/models.py` | Gitea 响应 Pydantic 模型 + `GiteaRepo.owner_login` 归一化 |
| `gitea/service.py` | Gitea entity → app DTO 映射、SKILL.md 解析、可见性逻辑 |
| `gitea/crypto.py` | Fernet 加密 PAT |
| `gitea/runtime.py` | GiteaClient 进程级单例 |
| `gitea/errors.py` | `GiteaError` / `GiteaNotFound` |
| `auth/gitea_provisioning.py` | Casdoor 登录 → 建 Gitea 账号 + 签 PAT |
| `bootstrap.py` | 启动期建 preset org / seed repo / topics |

---

## 7. 配置项变化

### 新增（env `SKILL_REGISTRY_` 前缀）

| 变量 | 作用 |
|---|---|
| `GITEA_BASE_URL` | Gitea 实例地址，如 `http://localhost:3000` |
| `GITEA_ADMIN_TOKEN` | admin PAT，用于 provisioning + bootstrap |
| `PAT_ENCRYPTION_KEY` | Fernet 密钥（44 字符 base64），加密用户 PAT |
| `PRESETS_YAML_PATH` | 预置清单路径，默认 `./configs/presets.yaml` |
| `GITEA_HTTP_TIMEOUT` | Gitea 调用超时，默认 10s |

### 废弃

`SKILL_PATHS` / `USER_SKILL_PATH` / `DB_PATH`（tool_registry）/ 所有 embedding/search/watcher/health_check 相关字段。`INTERNAL_API_SECRET`（连同 `GET /api/internal/gitea-credentials` 一并删除，经纪人已迁到 bo，见上文删除线条目）。

### 新增配置文件

`configs/presets.yaml`（示例见 `presets.yaml.example`）：

```yaml
preset_orgs:
  - name: official
    description: 官方维护的 skill
    visibility: public
    seed_repos:
      - name: hello-world
        topics: [preset, locked]
        source_dir: ./presets/official/hello-world
  - name: community
    visibility: public
```

---

## 8. 启动期 bootstrap

| 行为 | 说明 |
|---|---|
| 建 preset org | 已存在跳过 |
| 建 seed repo | 已存在整体跳过（不覆盖 Gitea 上的人工改动） |
| 推种子内容 | `source_dir` 下文件经 Contents API push 到 main；单文件 5MB 上限 |
| 打 topics | `preset` / `locked` / `has-tools`（tools.py 存在自动加） |
| 失败回滚 | seed 上传中途失败 → 删掉刚建的 repo，下次启动可重试 |
| Gitea 不可达 | log warning 但不阻塞启动 |

---

## 9. 决策记录（重构期间与需求方确认）

| # | 决策 | 选择 |
|---|---|---|
| 1 | 认证模型 | **方案 B**：保留 Casdoor，应用代用户在 Gitea 建账号 + 签 PAT |
| 2 | 版本语义 | main = 草稿；发布 = tag + release；有 release 返回 release，否则 main HEAD |
| 3 | 旧 release 是否保留 | **保留**（tag 不删，可回滚/对比） |
| 4 | 预置 skill 谁能改 | **只读**——普通用户改要先 fork；只有 admin 改原仓库 |
| 5 | Casdoor→Gitea 用户名 | email 前缀派生 + 冲突加后缀 |
| 6 | 安装语义 | **方案 ③**：star = 订阅，agent 只加载 starred |
| 7 | 搜索 | 退回 Gitea 原生 `/repos/search` |
| 8 | 应用内上传/发版/编辑 UI | **删除**——内容写入交给 Gitea Web / git push |
| 9 | 非内容属性（preset/locked/has-tools） | repo topics 承载 |
| 10 | Gitea 部署 | 当作外部既有服务，本次不规划 |

---

## 10. 跨 app 统一身份

多个 app 各自跑 provisioning 会导致同一个 Casdoor 用户在不同 app 映射到**不同
Gitea 账号**（用户名派生逻辑不一致 + 随机后缀 + 只查自己库）。

**当前缓解**：bh 通过 `GET /api/internal/gitea-credentials` 充当**统一 provisioning
单点**——别的 app 转发用户 JWT 来取 PAT，不自己建账号。全局只有 bh 一处做
`casdoor_sub → gitea 用户` 映射，从根上避免身份分裂。

**仍待办**：当前返回的是 bh 共享的同一把 PAT，吊销会互相影响；若要各 app 独立
吊销，需改为"按调用方现签独立 PAT + 缓存 per-app token"。

## 11. 已知 follow-up（本次未做）

- **数据迁移脚本**：把现有文件系统 skill 推到 Gitea（新部署起步，暂不做）
- **登录热路径异步化**：provisioning 跑在认证链路上，Gitea 慢会拖慢首登；短期用 10s timeout 缓解，长期改后台任务
- **Fernet key 轮换**：换 key 后老用户 PAT 解密失败；后续上 MultiFernet
- **`link_oauth` 账号合并**：改 user_id 时清空 Gitea 凭证（当前无账号合并功能）
- **细粒度协作权限**：私有 skill 邀请协作的 UI（当前仅 owner 可见）
- **download token**：已改后端流式代理，token 不进 URL；进一步可做短期签名 URL
- **org 团队授权（Phase 4 已实现）**：把同事加进 org 的 maintainers write team =
  对该 org 下所有 skill 有写权限。接口 GET/POST/DELETE `/orgs/{org}/members`，
  按 bh 用户名指定（内部映射到 Gitea 用户名）。下面几条是其遗留 follow-up：
  - **skill 入 org（新建时选归属，已实现）**：`POST /api/skills` 可传 org，建在该
    org 下；前端 UploadPage 有「归属」下拉。仍缺「把已有个人 skill 转入 org」
    （Gitea repo transfer，会改 id/owner，需处理 star/引用连带），后续按需补。
  - **can_author 只是「成员」不是「能建」**：org 选项的 can_author 来自
    list_my_orgs 成员关系，被加为维护者（非 owner）的人也会在归属下拉看到该 org，
    但真去建会被 Gitea 403（已优雅报错）。精确判定需逐 org 查 owner 权限，会给
    list_orgs 这个热点接口加 N 次调用，暂不做，接受提交时 403。
  - **maintainers 覆盖全 repo（含未来非 skill repo）**：write team 用
    `includes_all_repositories=true`，将来 org 里若有非 skill repo（软件产物等），
    维护者也会有写权限。要按 skill repo 隔离需逐 repo 挂 team，复杂度高，暂缓。
  - **stale PAT 只在登录时重签**：scope 升级靠下次登录触发 provisioning；持有有效
    session 的老用户在重新登录前仍用旧 scope PAT，调 org 接口会被 Gitea 403（映射
    成"非 owner"，有误导）。彻底解决需在 require_gitea_session 里按需重签或显式提示
    重新登录。新部署无存量，影响小。
  - **maintainers team 形状不校验**：`ensure_maintainers_team` 只按名字找，不校验已
    存在的同名 team 的 permission/units。若有人在 Gitea 手建了一个 read 级
    maintainers，加人会"成功"但对方无法 push。需 reconcile 或发现不符时报错。
  - **成员存在性探测**：`POST /members` 先按 bh 用户名做本地解析（404/409）再到
    owner 判权，非 owner 可借此探测某 bh 用户是否存在/已配发。本地查不暴露 Gitea
    身份、bh 用户名也非机密，列低优。彻底修需先判 owner 再解析。
- **write:organization 进了共享 PAT**：PAT 现含 write:organization，`/internal/
  gitea-credentials` 把同一把 PAT 发给内部调用方，使本只需 repo 权限的服务也拿到
  建 org / 管 team 的能力。与既有「per-app 独立 PAT」follow-up 同源，一并解决。
- **release「往回顶」**：`PUT /release` 现在是幂等创建——某 tag 没 release 就建，
  有了就当成功返回。但把更老的版本重新顶成 latest（v1、v2 都发过，再让 v1 当
  latest）不支持，因为 Gitea 按发布时间算 latest，没有显式 latest 指针 API。
  待实现：要么删旧 release 重建以改时间，要么 bh 自己存一个 release 指针。
- **上传 sync 全量重写**：`build_sync_operations` 对每个已存在路径都发 update，不比
  blob sha，内容没变也重写。300 文件只改 1 个仍发 300 个 op。规模上来后可算上传
  内容的 git blob sha，只对真正变化的文件发 update。
- **上传非原子的残留窗口**：已先查 tag 再改分支、并对写入产生的 commit sha 打 tag
  （而非对会被并发改动的 main）。但「改了分支后 create_tag 因非 409 原因失败」仍会
  留下未 tag 的 commit；并发同名上传也仍可能漏过预检查（靠 create_tag 的 409 兜底）。
  彻底原子需 per-repo 锁或乐观分支头校验。

---

## 12. 下一阶段设计（已讨论，待实现）

### 12.0 Gitea 命名约束（实测，设计前提）

| 对象 | 规则 | 中文 | 方括号 `[]` | 冒号 `:` |
|---|---|---|---|---|
| org slug (`username`) | AlphaDashDot：字母数字 `.` `_` `-` | ❌ 422 | ❌ | ❌ |
| repo 名 (`name`) | 同上 | ❌ 422 | ❌ 422 | ❌ |
| topic | 小写字母数字 + `-` | ❌ 422 | ❌ 422 | ❌ |
| org `full_name` | 自由文本 | ✅ | ✅ | ✅ |
| repo `description` | 自由文本（**已被占用**=skill 描述） | ✅ | ✅ | ✅ |
| repo `website` | 自由文本（空闲） | ✅ | ✅ | ✅ |

Gitea **没有** repo 级自定义属性（`/properties` → 404）。所以 repo 上能放中文的
自由槽只有 `description`（占用）和 `website`（空闲）。

### 12.1 org 语义重构 + skill 分类（点 1）

把现在混在一起的两个语义拆开：

- **org = 真组织**（团队/归属），不再当分类用。预置 skill 全收进**一个** org
  （slug 用英文如 `featured`，中文展示名放 org 的 `full_name`）。
  > 现有 `official`/`community` 是过渡形态，将来收敛到这个统一预置 org。
- **分类 = skill 的新属性**，承担原来 org 的"分类"语义。确认决策：
  - **单选**
  - **自由填**（owner 填中文），前端展示已有分类供选
  - **由 org owner 确认/修改**
  - 前端 **org 芽片 + 分类芽片两排都要**
- **分类存储（hack，已拍板"先这么存，之后再说"）**：
  - 中文分类值**直接存 repo 的 `website` 字段**
  - 好处：`website` 在 repo list/search 响应里就带回来，**按分类筛选零额外 API 调用**；owner 改分类 = 改一个字段，不碰文件历史
  - 代价：语义挪用（website 本意是主页）、只有这一个空槽（以后再要别的元数据就没位置）
  - 备选（之后可能换）：中文收敛成一份「分类词表」(slug↔中文) + repo 挂 ascii topic `category-<slug>`
  - 没有分类值的 skill（用户自传、website 空）→ 归"未分类"，owner 后补

### 12.2 repo 命名前缀（点 2）

Gitea 将来是整个产品的存储后端（不只 skill，还有 ba 软件工厂产物等），所以
skill repo 加前缀区分：

- repo 名格式：`skill--<拼音>`，例 `skill--fa_piao_bao_xiao`
  > 方括号 `[]` 只是记号，**不进真实名字**（Gitea 拒方括号）。
- 中文名 → **自动拼音转 slug**（引 `pypinyin` 之类），不让用户手填；重名加后缀
- 中文展示名来自 SKILL.md frontmatter `name`（已在用）+ repo `description`
- bh 列表/搜索**只显示 `skill--` 前缀的 repo**，忽略其他类型（软件等）
- 创建/fork 时自动加前缀；展示时剥掉
- 其他 repo 类型（软件等）：本期忽略，将来各自定前缀（如 `app--`），bh 白名单
  `skill--` 天然过滤掉
- **per-app 独立 PAT**：internal 接口当前返回共享 PAT，后续可改按调用方现签独立 token（见 §10）
- **搜索结果卡 org 显示**：搜索结果走 SearchResult，没带 org_display_name，卡片
  显示 org slug 而非 full_name（普通列表显示中文、搜索态显示 slug 不一致）。
  待修：SearchResult 加 org_display_name/org_is_mine，后端 search 复用 _org_display。
- **分类/org 展示的扫描缓存**：list_orgs 每个 preset org 一次 get_org 取 full_name；
  /categories 全量翻页扫 website。规模小无碍，量级上来后加短 TTL 缓存或独立索引。
- **存量无前缀 repo 迁移**：Phase 1 给 skill repo 加了 `skill--` 前缀，list/search
  只认带前缀的。若某个环境已有无前缀的旧 skill repo（`official/foo`），升级后会
  在 bh 里消失、且 bootstrap 可能新建 `skill--foo` 形成重复。本部署是全新起步无
  存量，未做迁移；将来对有存量的环境需要一次性 rename 脚本（`foo`→`skill--foo`）。
