# Skill / 场景 权限与可见性手册

> 适用范围：skill-registry 的 skill 与 resource（scenario / datasource / tool / knowledgebase 统一归入 resource）。本文档描述**后端契约**，前端按此渲染按钮和角标。

## 0. 核心原则

> **读免费，写看 owner，进我列表要"装"**

1. **看** = 全公开，不管谁拥有（catalog 透明，匿名就能逛）
2. **改/删** = 有 owner 只认 owner；无主（legacy）谁都行
3. **在 blade-agent 可见** = 必须在 `installations` 表里。自己上传/创建的**自动装**，所以默认可见

---

## 1. 三种归属

| 分类 | 判定依据 |
|---|---|
| **自己的** | `skill_ownership.owner_user_id == 当前 user_id` |
| **预设（无主）** | `skill_ownership` 表无记录（升级前的存量 / 降级模式创建的 / 从未被认领过） |
| **别人的** | `skill_ownership.owner_user_id != 当前 user_id` |

Resource（scenario）同理，对应字段是 `resources.owner_user_id`。

---

## 2. 权限矩阵（skill）

|  | 自己的 | 预设（无主） | 别人的 |
|---|---|---|---|
| **浏览公开目录 / 看详情 / 下载** | 匿可 · 登可 | 匿可 · 登可 | 匿可 · 登可 |
| **出现在 `/api/me/skills`**（= blade-agent 可见） | 登 + 已装 ※ | 登 + 已装 | 登 + 已装 |
| **安装 / 卸载** | 登 ✅ | 登 ✅ | 登 ✅ |
| **上传新版本 / 覆盖** | 登 ✅ | 登 ✅（**首个上传者成为 owner**） | 登 → **403** |
| **删除** | 登 ✅ | 登 ✅（任何登录者） | 登 → **403** |
| **设为正式版 / 编辑元数据** | 登 ✅ | 登 ✅ | 登 ✅（当前未做 owner-only，可按需收紧） |

※ 自己上传的会**自动安装**，所以一上传就可见；手动卸载后从个人列表消失，但 owner 身份保留。

## 3. 权限矩阵（场景 / resource）

完全对称：把"上传"换成"创建"，其余相同。

|  | 自己的 | 预设（无主） | 别人的 |
|---|---|---|---|
| **浏览 / 查看详情** | 匿可 · 登可 | 匿可 · 登可 | 匿可 · 登可 |
| **出现在 `/api/me/resources`** | 登 + 已装 | 登 + 已装 | 登 + 已装 |
| **安装 / 卸载** | 登 ✅ | 登 ✅ | 登 ✅ |
| **创建**（`POST /api/resources`） | 登 ✅ → 自动成 owner + 自动装 | — | — |
| **更新**（`PUT /api/resources/{id}`） | 登 ✅ | 登 ✅ | 登 ✅（当前未做 owner-only） |
| **删除** | 登 ✅ | 登 ✅ | 登 → **403** |
| **执行动作** | 登 ✅ | 登 ✅ | 登 ✅ |

> **FK Cascade**：删除 resource 时，`resource_installations` 里所有指向它的行由 DB 层自动清理（ON DELETE CASCADE）。skill 没有 FK，由应用层的 `UserDB.delete_skill_entry` 显式级联。

---

## 4. 端点速查

### Skill

| 端点 | 方法 | Auth | 说明 |
|---|---|---|---|
| `/api/skills` | GET | 可选 | 全量目录；带 token 时每项回填 `is_owner` / `is_installed` |
| `/api/skills/search?q=...` | GET | 可选 | 搜索 |
| `/api/skills/{org}/{name}` | GET | 可选 | 详情 |
| `/api/skills/{org}/{name}/versions` | GET | 可选 | 版本列表 |
| `/api/skills/{org}/{name}/download` | GET | 可选 | 下载 zip |
| `/api/skills/{org}/{name}/versions/{version}` | POST | 必须 | 上传：Claim-first 占 owner + 自动装 |
| `/api/skills/{org}/{name}/release` | PUT | 必须 | 设为正式版 |
| `/api/skills/{org}/{name}` | DELETE | 必须 | 删除：owner-only（有主时）；级联清 ownership + installations |
| `/api/me/skills` | GET | 必须 | 当前用户已安装的 skill（**blade-agent 入口**） |
| `/api/me/skills/{org}/{name}/install` | POST | 必须 | 安装（幂等） |
| `/api/me/skills/{org}/{name}/install` | DELETE | 必须 | 卸载（幂等） |

### Resource（scenario 等）

| 端点 | 方法 | Auth | 说明 |
|---|---|---|---|
| `/api/resources?type=scenario` | GET | 可选 | 列表；带 token 回填 flags |
| `/api/resources/{id}` | GET | 可选 | 详情，带 token 回填 flags |
| `/api/resources` | POST | 必须 | 创建：记 owner + 自动装 |
| `/api/resources/{id}` | PUT | 必须 | 更新 |
| `/api/resources/{id}` | DELETE | 必须 | 删除：owner-only（有主时）；FK CASCADE 清 installations |
| `/api/resources/{id}/actions/{action}` | POST | 必须 | 执行动作 |
| `/api/me/resources?type=scenario` | GET | 必须 | 当前用户已安装的 resource |
| `/api/me/resources/{id}/install` | POST | 必须 | 安装（幂等） |
| `/api/me/resources/{id}/install` | DELETE | 必须 | 卸载（幂等） |

---

## 5. 降级模式（未配置 OIDC）

若 `SKILL_REGISTRY_OIDC_*` 全部留空，`require_write_access` 在无 Bearer 时返回 `None`，**写操作免认证放行**；但：

- `/api/me/*` 端点仍然要求认证（`require_authenticated_user_id`），降级模式下都是 401
- Owner 检查仍生效：已有 owner 的 skill，无 token 请求 **DELETE 仍被 403**（不是降级就能绕开 owner）
- 匿名上传写入的 skill 不记录 owner，自动归入"预设"池

用于本地开发；生产部署必须开 OIDC。

---

## 6. 前端 UX 对照

### 卡片（列表视图）

| 状态 | 表现 |
|---|---|
| 匿名 · 任意归属 | 卡片默认样式 + 右下灰字「未安装」，无按钮 |
| 登录 · 未装 | 右下「安装」蓝按钮；点击 → **整卡水漫 900ms** → 变 emerald 边框 + ✓ |
| 登录 · 已装 | 右下「已安装」绿按钮 + emerald 边框 + ✓ 角标；点击立即卸载（无动画） |

### 详情页

| 状态 | 表现 |
|---|---|
| 匿名 | Header 有「未安装」灰徽章；action 区只有图标按钮（下载等），无 Install |
| 登录 · 未装 | Install 蓝文字按钮；点击 → **按钮内水漫** → 徽章翻绿 |
| 登录 · 已装 | 「已安装」绿按钮 + 「已安装」emerald 徽章 |

Action 区按钮规划：**Install 文字按钮（主操作）** + `|` 分隔线 + 4 个图标（设为正式版 `Tag` / 编辑 `Pencil` / 下载 `Download` / 删除 `Trash2`），图标 hover 有 tooltip。

---

## 7. 数据模型速查

### SQLite（`data/auth.db`，和 users 同库）

```sql
skill_ownership (
  org TEXT NOT NULL,
  skill_name TEXT NOT NULL,
  owner_user_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (org, skill_name)
);

skill_installations (
  user_id TEXT NOT NULL,
  org TEXT NOT NULL,
  skill_name TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (user_id, org, skill_name)
);
```

### SQLAlchemy（`data/tool_registry.db`，与 resource 主表同库）

```sql
-- 已有表加列
resources ADD COLUMN owner_user_id TEXT NULLABLE;

-- 新表
resource_installations (
  user_id TEXT NOT NULL,
  resource_id INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (user_id, resource_id),
  FOREIGN KEY (resource_id) REFERENCES resources(id) ON DELETE CASCADE
);
```

---

## 8. blade-agent 对接契约

```
用户在 blade-agent 用 Casdoor 登录 → 前端持 Casdoor access token
  → blade-agent 调 GET http://skill-registry/api/me/skills
     Authorization: Bearer <casdoor access token>
  → skill-registry: require_authenticated_user_id
     → 接受本地 session JWT（HS256）或 Casdoor access token（RS256 via JWKS）
     → 解 sub → find_or_create_oauth_user → 本地 user_id
     → list_installed_skills(user_id)
  → 返回 SkillListResponse
```

已有 Casdoor token passthrough 逻辑（见 `auth/deps.py::_verify_casdoor_token`）直接复用，零新代码。

---

## 9. 边界与"之后再看"

- 当前 PUT / 设为正式版未强制 owner-only，按需收紧
- 升级日用户的个人列表可能为空（只显示他自己上传的）——运营可提供"一键预装"工具
- 单一 skill 所有权转让：未做
- 批量安装整个类别：未做
- 预设（无主）长期消解路径：随时间逐步 claim 或重新归属
