# 旧版数据迁移 + 数据架构代（generation）机制 — 设计文档

> 状态：设计稿（待评审）
> 关联重构：#143 `refactor: skill 存储后端切到 Gitea`（数据 V1 → V2 的分水岭）

## ⚠️ 现实修正（2026-06-12，实地排查 box12/45/48/124.174.7.90 后）

最初设计假设旧数据是"一个 /legacy 目录，含 skill 文件 + auth.db + tool_registry.db"。
**实地排查推翻了这个假设**，三条硬事实：

1. **DB 默认就丢了。** V1 部署里 `auth.db`、`tool_registry.db`、`users/`（私有 skill）落在
   **容器内没挂出来的 `/app/data`**（bd 模板把 `SKILL_REGISTRY_DATA_DIR=/data` 当持久化，
   但 v0.2.x 的 app 根本没有 `data_dir` 字段，env 是 no-op；DB 默认 `./data` = `/app/data`，
   而 compose 只挂 `/data`）。客户重建容器（尤其部署新版停旧容器）即焚。**所以
   skill_ownership / 私有 skill / resource 默认当全丢。**
2. **能仰仗的只剩宿主 `/data` 上的 skill 文件 + bd 种子产物**（`SHA256SUMS`、`skill_flags.json`）。
   用户发到共享 org 的 skill 文件**在宿主盘、能扛容器焚毁**；其归属（owner 行）随 auth.db 丢。
3. **识别"用户 skill vs 预置"改靠 SHA256SUMS 差集**（不在 bd 种子清单 = 用户发布），不再硬
   依赖 auth.db.skill_ownership。box12 实测验证：用户发布的 `投标编辑`/`投标文件生成`
   SHA256SUMS 命中 0 行，预置命中 N 行，干净可分。

对设计的影响（已落到代码）：
- 扫描器（2.2）：owner 行优先，**无 auth.db 时用 SHA256SUMS/skill_flags 差集**识别用户 skill。
- resource：`/legacy` 默认没有 tool_registry.db → 只能**趁旧服务活着**用免鉴权 API 抢救
  （`scripts/rescue_v1_resources.py`；v0.2.x 的 `GET /api/resources` 免鉴权且 secret 明文）。
- bd 自动挂载（2.1）**前提部分失效**：没法自动挂一个易丢的容器内目录；抢救是手动且时间敏感
  的 `docker cp`，对已升级的盒子已来不及。

## 0. 背景与一句话目标

这次重构把 skill 的存储从**本地文件系统**整个搬到了**外部 Gitea**，DB 只剩很薄的一层。这是一次**不兼容的数据架构变更**——我们把重构前称为 **数据架构 V1**，重构后称为 **数据架构 V2**。

| | 数据 V1（重构前，≤0.2.10） | 数据 V2（重构后，≥0.3.8） |
|---|---|---|
| Skill 内容 | 本地文件 `data/{org}/skills/{name}/versions/{ver}/SKILL.md` + `metadata.json` | Gitea repo（`skill--{name}`），版本=git commit |
| 用户私有 skill | `data/users/{user_id}/skills/...` | Gitea 个人 namespace repo |
| 所有权 | `auth.db` 的 `skill_ownership` 表 | Gitea `repo.owner` |
| 安装/star | `auth.db` 的 `skill_installations` 表 | Gitea repo stars（star==install） |
| org/team | `auth.db` 的 `dynamic_orgs` 表 | Gitea orgs/teams |
| resource | `tool_registry.db` 的 `resources` 表 | `resources.db` 的 `resources` 表 |
| skill 读取路径 | `SkillRegistry.scan_all()` 扫盘 + 内存索引 | 直接查 Gitea API（**扫盘读取器已删除**） |

**本文档要解决三件事：**
1. **让 V2 程序能发现并迁移 V1 旧数据**（部署侧自动挂载 + 应用侧扫描器 + 前端自助迁移面板）。
2. **种下"数据架构代"标记**，让 V2→V3 及以后的升级自动化，不再重演"程序不知道自己面对哪代数据"的瞎眼。
3. 明确边界、坑、和已拍板的简化决策。

---

## 1. 关键事实（来自代码核实，非假设）

- **V2 在 gitea 模式下没有任何"从文件系统读 skill 来 serve"的活路径**——老的 `SkillRegistry.scan_all` / `skill_dir_for_id` 在重构里删了。磁盘→应用的唯一桥梁是 `bootstrap.py` 的预置播种器（读 `presets.yaml` 的 `source_dir` → push 进 Gitea）。所以**"挂上旧数据就能直接读"不存在；旧数据要可见，只能写进 Gitea = 迁移本身。**
- **`auth.db` / `resources.db` 在 gitea、local 两种模式下都无条件打开**（`main.py:37-41`，在 mode 判断之前）。→ 数据架构代标记放 DB 是安全的。
- **旧 resource 可能全是 `owner_user_id = NULL`（全局无主）**——实测本地老库 8 条全无主。→ resource 没有可靠的"按人归属"，迁移时全列给用户自选。
- **旧架构允许用户把 skill 发布进"公共/共享 org"**（v0.2.10 `routers/skills.py:423` 上传端点）：不能发进别人私有空间、不能覆盖预置，但能在共享 org 下创建新 skill 并**自动认领所有权**（写 `skill_ownership`）。→ **用户的 skill 不只在 `data/users/*` 下，也可能散在共享 org 目录里**；区分"用户 skill"与"预置"只能靠 `skill_ownership` 有没有 owner 行（`is_preset = owner_user_id is None`）。
- **真·生产旧数据不一定在新机器上**（实测 box 45 上没有 128 用户的 `data/users` / `tool_registry.db`）。→ 迁移前需把旧数据物理拷到新盒子；"手动上传路径"是跨机兜底。

---

## 2. 三块设计

### 2.1 部署侧：bd 自动挂载 legacy（compose 手动）

目标：bd（box-deploy，Ansible）部署/升级时**自动探测旧数据目录，存在就只读挂进 bh 容器**，新装机不挂、迁移入口不亮。

bd 既部署过 V1 也部署 V2，知道路径约定，且已有现成 `stat`+`when` 模式。改 3 个文件：

1. **`roles/agent/defaults/main.yml`** — 新增变量：
   ```yaml
   # 旧架构(V1)数据目录；存在则只读挂载供迁移扫描。默认从约定路径推导，可用环境变量覆盖。
   agent_skill_registry_legacy_data_dir: >-
     {{ lookup('env', 'SKILL_REGISTRY_LEGACY_DATA_DIR')
        | default(agent_skill_registry_deploy_dir ~ '/legacy-data', true) }}
   ```
2. **`roles/agent/tasks/install-skill-registry.yml`** — 仿现有 stat 逻辑探测：
   ```yaml
   - name: Stat skill_registry legacy data dir (V1)
     ansible.builtin.stat:
       path: "{{ agent_skill_registry_legacy_data_dir }}"
     register: agent_skill_registry_legacy_data_stat
     when: agent_skill_registry_legacy_data_dir | length > 0
   ```
3. **`roles/agent/templates/skill-registry/docker-compose.yaml.j2`** — Jinja2 条件挂载 + 注入环境变量：
   ```jinja
   {% if agent_skill_registry_legacy_data_stat.stat.exists | default(false) %}
         - {{ agent_skill_registry_legacy_data_dir }}:/legacy:ro
   {% endif %}
   ```
   entrypoint 注入 `SKILL_REGISTRY_LEGACY_DATA_PATH=/legacy`。

**compose 部署**：你自己手动加同样的 `- /宿主/旧data:/legacy:ro` + 环境变量即可，与 bd 互不影响。

**约束**：legacy 目录里**必须同时包含旧 `auth.db`（含 `skill_ownership`）和 `tool_registry.db`**，不能只挂 skill 文件树——否则会漏掉"发到共享 org 的用户 skill"，也没法把预置从共享 org 里摘干净（见 2.2）。

### 2.2 应用侧：legacy 扫描器

> ⚠️ **实现已改为「页面拖拽上传」，本节早期描述的 `SKILL_REGISTRY_LEGACY_DATA_PATH` /
> 挂载 `/legacy` 已废弃，请勿配置（应用不再读取）。** 最终流程见下方「2.4 最终实现」。
> 本节其余内容（A∪B\C 的 skill 识别逻辑、resource 集合）仍准确——只是数据源从
> "挂载目录" 换成了"上传解包后的临时目录"，扫描逻辑不变。

扫描器读取一个 legacy 根目录（上传解包后由后端组装而成），产出"可迁移条目"列表（skill + resource 两类），逻辑：

**Skill 集合 = `A ∪ B \ C`：**
- **A**：`/legacy/users/*/skills/*` 下全部 skill（私有 skill，`identified_by=user_dir`）——
  **不做按人过滤，全部展示给当前登录用户自选**。⚠️ 私有 skill 在容器 `users/`，默认随容器丢，
  仅当有人 `docker cp` 抢救出来挂进 `/legacy` 才有。
- **B**：`/legacy/{org}/skills/*` 共享 org 下被判为用户发布的 skill。**识别两条信号，按可靠性**：
  1. `auth.db.skill_ownership` 有 owner 行（`identified_by=ownership_row`，最权威，但 auth.db 默认丢）；
  2. **不在 `SHA256SUMS`/`skill_flags.json` 预置清单里**（`identified_by=not_in_seed_manifest`，
     宿主盘信号，能扛容器焚毁，**现实主路径**）。
- **C（排除）**：在预置清单内的（有清单时）/ 无 owner 行的（只有 auth.db 时）—— 真预置，点2跳过。
- **两信号都没有** → 共享 org 无法区分，整体跳过 + 告警。

**Resource 集合**：`/legacy/tool_registry.db` 若存在则全列；**默认不存在**（随容器丢）→ 告警指向
`scripts/rescue_v1_resources.py`（趁旧服务活着走免鉴权 API 抢救，secret 明文）。

每个 skill 树读 `metadata.json` 取 `latest`、版本数、大小；列表项附带：类型、版本数、大小（>5MB
预警）、**冲突标记**（当前用户 Gitea namespace 已存在同名）、**识别依据 `identified_by`**（前端对
`not_in_seed_manifest` 标"按种子推断"，提示归属无法还原）、resource 的 secret 是否存在。

**找不到 `/legacy` 或目录为空** → 返回"未配置/未发现旧数据源"，前端引导用户**手动上传路径或 zip**（手动模式只有裸 skill 文件、全部归当前用户、**resource 丢失**——UI 须明说此代价）。

### 2.3 前端：自助迁移面板

头像菜单 → "旧版 skill 数据迁移" → 调扫描 API：
- 扫到 → 展示列表，**默认勾选"无冲突项"**（冲突项预先标红、默认不选，避免覆盖用户在新版已建的同名 skill），用户可自由增减。
- 没扫到 → 允许用户填路径 / 上传，明示 resource 会丢。
- 确认 → 逐项迁移：skill push 进**当前用户的 Gitea namespace**（owner = 登录人，天然解决归属）、resource 转写进 `resources.db`（owner = 登录人）。

**迁移执行约定：**
- **版本**：只推 `latest`，UI 注明"历史版本不保留"（一键流程不做多版本 commit 回放）。
- **secret**：按拍板，**明文存储即可**，前端最多加"小眼睛"遮一下，不做加密 key 迁移。
- **幂等/续跑**：每个条目记迁移态（已迁/跳过/失败）到 DB 进度账本（见 3.3），重复点击只补未完成项；命中 Gitea 同名冲突 → 默认跳过并标注。

### 2.4 最终实现（拖拽上传，**当前生效**）

2.1（bd 自动挂载）/ `LEGACY_DATA_PATH` 那套**已废弃**。最终落地的流程：

1. 运维在**还运行着的**旧盒子上跑 `scripts/backup_v1_bh.sh`，产出 `bh-backup-*.tar.gz`
   （`docker cp` 出 `/app/data` + `/data`，含 auth.db / tool_registry.db / users / org 内容 / SHA256SUMS）。
2. 用户在新版 BH（gitea 模式，迁移入口**常驻、零配置**）头像菜单点「旧版数据迁移」，
   把 `.tar.gz` **拖进面板上传**。
3. 后端 `POST /api/migration/upload`：限大小、防压缩炸弹地解包 → `_assemble_legacy`
   把 app-data/data 合并成 scanner 认得的 legacy 根（DB checkpoint 折叠 WAL）→ 扫描返回清单 + `upload_id`。
4. `POST /api/migration/run`（带 `upload_id`）执行迁移；解包目录按 `user_id/upload_id` 隔离于 `data/migration_uploads/`。

- **无需** `LEGACY_DATA_PATH`、无需挂载任何目录、无需改 bd。
- 入口由 `/api/runtime` 的 `legacy_migration_enabled = (runtime_mode == "gitea")` 控制（gitea 即常驻）。

---

## 3. 数据架构代（generation）+ 迁移链

### 3.1 核心区分：代 ≠ 应用版本

| 概念 | 例子 | 变化频率 | 存哪 |
|---|---|---|---|
| 应用版本(release) | `0.3.11` | 每次发版 | pyproject.toml / git tag |
| **数据架构代(generation)** | **V1 / V2 / V3** | 极少，仅破坏性数据迁移时 +1 | **`auth.db.schema_meta`（本机制新增）** |

`0.2.x` 全是 V1，`0.3.x` 全是 V2。generation 与应用号**解耦**——绝不用 `0.3.11` 这种号判断是否迁移。

与 Alembic 的分工：generation 是**粗门控**（管文件系统↔Gitea 这种 Alembic 看不见的代际变更）；Alembic 管**一代之内的 DB schema 微调**。两层并存。

### 3.2 为什么放 DB 而非文件

- **原子性**（最关键）：generation +1 与迁移的 DB 改动放进**同一事务**，崩溃不会出现"戳跳了但数据没迁完"。文件是独立非事务写，会漂移。
- **跟数据同生共死**：备份/还原 `auth.db` 时 generation 自动跟着走，语义正确。
- **与 Alembic 一致**：Alembic 本就用 `alembic_version` 表。
- 文件唯一优势（shell 免 sqlite 读）边际可忽略——迁移是应用在 `lifespan` 里跑，真要读 `sqlite3 auth.db 'select ...'` 一行即可。
- 前提已核实：两种模式都无条件开 DB（`main.py:37-41`），不存在"local 模式读不到 DB"。

### 3.3 表结构

```sql
-- generation 标记（单行）
CREATE TABLE schema_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    data_generation INTEGER NOT NULL,   -- 当前 = 2
    stamped_at TEXT NOT NULL,
    app_version TEXT                     -- 盖戳时应用版本，审计用
);

-- 迁移进度账本（逐项续跑；Gitea 写入非事务，需细粒度断点）
CREATE TABLE migration_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    generation_from INTEGER NOT NULL,
    generation_to   INTEGER NOT NULL,
    item_kind TEXT NOT NULL,             -- skill | resource
    item_key  TEXT NOT NULL,             -- 如 org/skill_name 或 resource id
    status    TEXT NOT NULL,             -- pending | done | skipped | failed
    detail    TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE(generation_from, generation_to, item_kind, item_key)
);
```

### 3.4 启动状态机

```
读 auth.db.schema_meta.data_generation
├─ 无记录:
│    ├─ 检测到 V1 签名(/legacy 有 users/* 或 skill_ownership 表) → 是 V1 老数据
│    │     → 暴露迁移入口；用户迁完后盖 data_generation=2
│    ├─ 检测到 V2 形态(gitea 配了 + auth.db 有 gitea_username 列) → 已是 V2
│    │     → 自动补戳 data_generation=2（如 box 45 这种已在跑的）
│    └─ 啥都没有(全新装) → 盖当前代 data_generation=2
├─ == 程序期望代 → 正常启动
├─ <  程序期望代(将来 戳=2、程序期望=3) → 跑迁移链 → 成功后 UPDATE 到 3
└─ >  程序期望代(数据比代码新/降级) → 拒绝启动，报警
```

### 3.5 迁移链（注册表）

```python
# 将来加 V3 只需注册一个函数
MIGRATIONS = [
    Migration(frm=2, to=3, fn=migrate_v2_to_v3),
    # Migration(frm=3, to=4, fn=...),
]
# 启动:while gen < target: 取 frm==gen 的迁移跑，成功后在同事务里 gen = to
```

V3 镜像一启动看到戳=2 → 自动跑到 3，无需人工判断；同时可暴露 `skill-registry migrate` CLI 给运维手动触发。

### 3.6 注意事项

1. **代号提升必须在迁移完全成功后**（同事务原子提交）；半截失败保持旧代号，下次重试。
2. **Gitea 写入非事务、不可回滚** → 代号戳只是粗门控，细粒度断点靠 `migration_ledger`；代号在账本确认全 done 后才提升。
3. **降级保护**：戳 > 程序期望代时拒绝启动，别让老程序糟蹋新数据。

### 3.7 与本次 V1→V2 的关系（诚实说明）

盖 V2 戳**不能追溯修复 V1→V2 这一跳的瞎眼**——V1 数据里没有戳，这一跳只能靠 2.1–2.3 的"签名探测 + 自助迁移"启发式兜底。但**它是最后一次瞎跳**：V2 戳种下后，V2→V3→… 全走自动链。

---

## 4. 已拍板的简化决策（避免反复）

| 议题 | 决策 |
|---|---|
| 迁移范围 | 只管用户 skill + resource，**跳过预置** |
| 用户归属 | **不按人过滤**，`users/*` 全展示给当前登录用户自选；resource 同理 |
| compose 挂载 | 用户手动管，不做自动化 |
| bd 挂载 | 自动探测**宿主 /data**（skill+SHA256SUMS）即挂；容器内 /app/data 易丢、需手动 `docker cp`（见现实修正 + 5.待办） |
| secret 加密 | **明文存储**，前端最多小眼睛遮一下 |
| 版本历史 | 一键迁移**只推 latest**，不回放多版本 |
| generation 存储 | **DB（`auth.db.schema_meta`）**，非文件 |

---

## 5. 实现状态 / 待办

已落地（本仓库，2026-06-11）：
- [x] 配置项 `legacy_data_path`（`SKILL_REGISTRY_LEGACY_DATA_PATH`）+ `legacy_migration_enabled()`（config.py）。
- [x] `schema_meta` + `migration_ledger` 建表 + 启动分类盖戳 + 迁移链注册表 + 降级保护（`migration/generation.py`、`migration/ledger.py`，已接入 `main.py` lifespan）。
- [x] 扫描器：`users/* ∪ 共享org用户skill \ 预置`，**owner 行优先 + SHA256SUMS/skill_flags 差集兜底**（auth.db 默认丢），只读、`immutable=1`，缺信号/缺库均告警（`migration/scanner.py`，2026-06-12 重审后改）。
- [x] 迁移执行器：skill push 进当前用户 Gitea namespace、resource 转写进 resources.db，逐项写 ledger、冲突跳过、幂等续跑（`migration/executor.py`）。
- [x] API：`GET /api/migration/{status,scan}`、`POST /api/migration/run`，仅 gitea 模式 + 配了 legacy 时挂载；scan 返回 `identified_by`（`routers/migration.py`）。
- [x] 前端迁移面板：头像菜单入口、扫描列表、默认选无冲突项、冲突标红、版本数/大小/>5MB 预警、含凭据标注、**`not_in_seed_manifest` 标"按种子推断"**（`web/src/components/MigrationDialog.tsx`、`migrationClient.ts`、`/api/runtime` 暴露 `legacy_migration_enabled`）。
- [x] **resource 抢救脚本** `scripts/rescue_v1_resources.py`——免鉴权 API 批量拉 live V1 盒子的 resource（含明文 secret）+ 对 `resources.json` 差集标用户自配（box12 验证通过）。
- [x] V1 测试夹具 `scripts/build_legacy_fixture.py`（含 SHA256SUMS/skill_flags 生成）+ 单测（`tests/` 24 passed，覆盖 auth.db 丢失后 SHA256SUMS 救回 + 两信号皆失盲区）。

待办（跨仓库 / 运维 / 可选）：
- [ ] **抢救止血（最高优先）**：所有还在 v0.2.x、`:8010` 还活着的盒子，逐台 `docker cp 容器:/app/data` + 跑 `rescue_v1_resources.py`，锁住"还能救"的窗口。**已升级到 v0.3 的盒子（45/48）DB 已焚，无法挽回。**
- [ ] **bd 三文件改造（2.1）——前提已部分失效**：bd 没法自动挂易丢的容器内 `/app/data`；真要自动化只能改成"检测到旧容器→`docker cp` 出来→挂 `/legacy`"，比原计划复杂。宿主 `/data`（skill 内容 + SHA256SUMS）倒是可以自动挂。
- [ ] 手动上传 fallback（无 legacy 源时让用户传 zip/路径）——面板已在 `/scan` 空/告警时提示，上传通道未实现。
- [ ] install（skill_installations，V2=Gitea star）未迁移；身份/ownership 随 auth.db 丢，统一归当前用户。
