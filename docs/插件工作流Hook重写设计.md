# 插件 / 工作流 / Hook 重写设计(bh + ba)

> 2026-08-24 v2。背景:bh #236、ba #1841 在 codex babysit 下滚出 114 条 review、~50 个补丁 commit,两个 PR **不合**。本文吸收全部 review 意见,从 main 重写。目标:功能对齐现状,把坑设计掉,而不是再打一遍补丁。
>
> v2 相对 v1 的关键变更:**三类资源不再走 gitea,纯私人,进 bh 的 PG + 数据目录。** 没有 org、没有 public/private、没有跨用户可见。codex 65 条 bh 意见里五大类(命名空间越权、可见性、写原子性/回滚、分页规模、启动 org 证明)因此整体不存在。

---

## 0. 不变量(四句话,讲不清的地方就是设计没做完的地方)

1. **bh 存储**:一个资源 = `(owner, kind, name)` 一行 + 一个文件包目录。owner ∈ {`builtin`, 某用户}。用户只能看见 `builtin` 和自己的。状态只有 `installed` 一个布尔。
2. **bh 准入**:资源"合法且可分发"只由**一个纯函数** `validate_artifact(kind, files)` 判定;上传、编辑、列表、安装、下载全部调用它。准入通过 ⇒ 一定能列、能装、能物化。
3. **ba 运行时**:三类资源是同一个 `ResourceStore` 的三种配置;Hub 永远不在任何用户等待路径上;每次 workflow 执行是一个有 run_id 的 `WorkflowRun`,任何退出路径都走同一个 finalize;外部代码的每次交互在分配资源前有总量上限。
4. **DSL**:flow.json 是唯一源;main.py 是派生物,不落库、不入包,分发时现场编译。

---

## 1. 对齐契约(必须保住的功能面)

**bh**
- 三个市场页:「内置」+「我的」两组卡片,每卡一个安装开关;搜索;zip 上传
- 三个详情页:简介、类型差异区、源码折叠编辑(仅自己的)、安装/卸载、下载 zip、删除(仅自己的)
- 插件详情多出组件清单(skills、MCP)、SKILL.md 渲染
- 工作流 builder(拖拽节点库、画布、检查器、引用胶囊、技能选择器、命令例子一键填入)新建+编辑;详情流程图;DSL/code 两档
- Hook 时间轴 builder + 配方库;详情事件轴、拦截型红标、安装前知情确认
- 端点面:list / detail / files / file-read / file-edit / install / uninstall / download / upload(zip) / create(JSON) / delete;插件额外 `installed/skills`(供 ba `/` 菜单)

**ba**
- 账号级安装:bh 上打开安装开关 → 会话内物化到 `.agents/{plugins,workflows,hooks}/<name>/`
- 插件 skill 进技能池;插件 MCP 以 `<plugin_tools>` 进 prompt;远程 url 型 MCP
- `/` 菜单(会话内与首页)列插件 skill 与工作流;已安装计数含插件 skill
- 工作流:选中即发「运行工作流 X」→ `run_workflow` 工具前台跑完;harness `wf.agent/sh/log/run`;步骤子智能体卡;「工作流运行」块按触发时间插入、可折叠、终态正确;停止取消在飞 fork
- develop-workflow 内置技能 + `POST /api/workflows:publish` 代理
- Hook 六事件在沙盒内生效;`PreToolUse` exit 2 = deny;matcher;timeout;拿不到沙盒执行器则整体禁用不回退本地
- `blade hub plugin install/list/uninstall`、`blade agent run`、`blade workflow sh`

---

## 2. bh 设计

### 2.1 存储
```sql
resources(
  id uuid pk,
  owner text not null,        -- 'builtin' 或 user_id
  kind text not null,         -- plugin | workflow | hook
  name text not null,         -- ^[a-z0-9][a-z0-9_-]{0,63}$
  manifest jsonb not null,    -- 准入后的规范化 manifest
  installed bool not null default false,
  updated_at timestamptz not null,
  unique(owner, kind, name)
)
```
文件包:`<data_dir>/resources/<owner>/<kind>/<name>/…`(准入通过的文件原样落盘)。写入 = 写临时目录 → `os.replace` 交换 → 更新行(同一事务,先文件后行;行更新失败则换回)。删除 = 删行 → 删目录。

`builtin` 资源由启动 seed 从仓库内 `blade_hub/seed/resources/` 写入(与 preset skills 同机制),只读;用户可对 builtin 打开/关闭安装开关——安装状态按 `(user_id, resource_id)` 存在 `resource_installs` 表,builtin 一份数据所有人共享。

**不需要**:gitea、org、public/private、token 视图、tree 分页、截断探测、shielded 回滚、`/mine` 跨 namespace 快照。

### 2.2 模块
```
blade_hub/registry/
  kinds.py     三个 RegistryKind 配置:slug、manifest 文件名、允许的文件白名单、组件探测器、extras 生成器
  limits.py    全部上限,唯一定义处
  validate.py  validate_artifact(kind, files) -> Manifest   ← 唯一准入门(纯函数,无 IO)
  storage.py   ResourceStorage: put/get/list/delete/set_installed(按 owner 隔离,builtin 只读)
  archive.py   zip 解包(安全)/ 打包(DSL 注入编译产物)
  router.py    build_router(kind) 挂三次;插件扩展 installed/skills
  seed.py      builtin 资源 seed
  flow/
    schema.py  DSL v1 校验(纯函数)
    compile.py flow -> main.py(纯函数)
    refs.py    引用可达性(前端 flowRefs.ts 对偶,共享测试向量 JSON)
```

### 2.3 单一准入门 `validate_artifact`
1. 文件数 / 总字节 / 单文件 ≤ `Limits`(同一份常量)
2. 路径:无 `..`、绝对、反斜杠、符号链接;**白名单制**——只接受 kind 声明的扩展名与目录(`*.md *.json *.py *.sh *.txt *.yaml`、`assets/**`、`skills/*/SKILL.md`);其余拒绝。不维护 `.env/.aws/.npmrc` 黑名单
3. manifest 全字段类型校验(共享 schema);`manifest.name == name`
4. kind 相关:plugin 组件只认精确 `skills/<name>/SKILL.md`;workflow dsl 必须 flow.json 可 parse、**不接受** main.py;code 必须 main.py;hook 规则/条目/timeout 1..300/至少一条 command,事件集与 ba 实际派发一致
5. zip 上传:解包按中央目录**原始条目数**计数,重复归一化路径直接拒;流式读到 `MAX+1` 字节即拒

列表/详情/安装/下载读的是**已准入的行**,不再重复校验;单文件编辑 = 拿当前文件包 + 替换一个文件 → 整包重跑准入 → 通过才写。

### 2.4 DSL 派生物
- dsl 资源文件包只含 `flow.json + workflow.json`。上传若带 main.py 拒绝(而非静默覆盖)。
- `download`/ba 拉包时 `archive.py` 调 `compile.py` 注入 `main.py`。
- code 档:文件包含 `main.py`,flow.json 若存在只是附带,永不触发编译。
- 由此不存在:确定性编译约束、字节比对、"DSL main.py 只读"分支、kind 切换重编译。

### 2.5 命令引用步骤输出:环境变量传值
- `command` / choice `command` 允许 `{{id}}`。编译:`{{id}}` → `"${BLADE_STEP_<id>}"`;同时生成 `env={"BLADE_STEP_<id>": ctx["<id>"]}` 传给 `wf.sh(cmd, env=…)`。
- shell 展开变量不再解析内容:值里的 `$(…)`、反引号、`;` 全是字面量。注入面在 shell 层关闭。
- 下游解释器再求值(`make X="$V"`、`python -c "$V"`)**不作为平台边界**:workflow 是作者自己的代码在作者自己的沙盒里跑,步骤输出注入的最大后果 = 作者自己本来就能做的事——不越沙盒、不跨用户、不碰密钥、不损平台数据,不属于 ba AGENTS.md 定义的四类平台安全不变量。文档写明"值是数据,别喂给会二次求值的东西"。
- 单值 ≤ 64 KiB 截尾并 log;heredoc 允许(unquoted heredoc 只展开变量不做命令替换)。
- builder CommandEditor 恢复「插入引用」与引用型例子。

### 2.6 标识
| 标识 | 规则 |
|---|---|
| name | `^[a-z0-9][a-z0-9_-]{0,63}$`,三类统一,与 ba 发现器一致,不可改 |
| step id | `^[a-z][a-z0-9_]{0,31}$`,直接是 Python 标识符,无映射层 |
中文名放 `display_name`。

### 2.7 API(三类一致,`/api/{plugins|workflows|hooks}`)
| 方法 路径 | 说明 |
|---|---|
| GET `/` | `{builtin:[…], mine:[…]}`(各带 installed);无分页——单用户资源量小,若超 200 才考虑 |
| POST `/` (multipart zip) / POST `/:create` (JSON files) | 新建或覆盖自己的 |
| GET `/{name}` · `/{name}/files` · `/{name}/files/{path}` | builtin 或自己的 |
| PUT `/{name}/files/{path}` | 仅自己的;整包重准入 |
| POST/DELETE `/{name}/install` | 切换 installed |
| GET `/{name}/download` | zip(dsl 注入 main.py);ba 用 bo 签发的用户级 v3 PAT 调用,无需 service token |
| DELETE `/{name}` | 仅自己的 |
| GET `/api/registry/installed` | 已安装列表(ba 同步用,三类一次返回,含 digest);`/api/registry/installed/skills` 插件 skill 列表 |
名字冲突:**个人资源不得与 builtin 同名**(409);同一用户视图下 `(kind, name)` 唯一,安装/下载/installed 三者永远指向同一资源。`upload/create/installed` 为保留名。内容未变(digest 相同)的覆盖不 bump `updated_at`。

### 2.8 前端
- `registryClient(kind)` 工厂;`MarketListPage`/`DetailPage` 各一份,kind 配置驱动差异(插件的组件清单/SKILL.md 为 detail 扩展面板)
- 数据获取一个 `useScopedQuery(key, fetcher)`:key 含 `authEpoch:userId`,内建 request generation、last-good、mount 重验证。替换现状 5 套机制
- RefEditor 全 DOM API 构造(无 innerHTML),补测试
- Builder 拆 `useFlowDraft`(不可变树 + id 分配)/画布/检查器;分支列接受拖入与排序
- HookBuilder 配方库数据外置为 JSON

---

## 3. ba 设计

### 3.1 模块
```
host/src/blade_agent/host/resources/
  model.py        ResourceRef(kind, name);dir = <name>;marker {kind, name, source: account|manual}
  limits.py       全部上限,唯一定义处
  fetch.py        bounded_download + safe_extract(一套三类共用)
  store.py        WorkspaceStore: install(ref, bytes) stage→swap / uninstall / list / reconcile(expected)
  materialize.py  Materializer: Sandbox(直接写 host 路径) / Daemon(stage-and-swap 整目录,字节级)
  skills.py       插件 → 技能命名空间派生(纯函数)+ owned 命名空间对账
  mcp.py          插件 mcp.json → 合成 skill + <plugin_tools>(纯函数)
  sync.py         AccountSync(session):单后台任务、去抖、退避、总量上限;期望集合 vs 实际集合整体对账
  hooks/discover.py · hooks/executor.py
  workflow/run.py · workflow/harness.py · workflow/discover.py
```
`_engine_runtime.py` 只保留装配:engine 持有一个 `ResourceRuntime` 对象。不再有 mixin 40 个方法 + `getattr` 惰性表。

### 3.2 Hub 离开关键路径
- `/api/skills`、`/api/workflows`、`/api/skills/search`、`/` 菜单、每轮 prompt:只读本地 store + 内存缓存,永不 await Hub
- `AccountSync`:每会话一个后台任务;去抖 5s;失败指数退避;区分"失败"与"成功为空"(失败保留 last-good,什么都不动)
- 触发:会话首轮、`/` 菜单打开;菜单 API 返回 `sync_version`,前端刷新完成后重查一次(解决冷缓存首开为空)
- 同步 httpx 一律 worker 线程

### 3.3 安装 = 幂等对账
- `expected = Hub /installed(三类)`;`actual = store.list(source=account)`;reconcile:删多余、装缺的、`updated_at` 变的重装。`source=manual` 永不动
- `store.install`:下载临时 → 校验 → `os.replace` → 写 marker;失败只清临时,旧版原地不动。**无** backup/tombstone/failed-* 体系
- daemon:`Materializer.replace_dir(ns, bytes)` 整目录 stage-and-swap;失败 = 本轮不算装成功,下轮重试。无双目标事务补偿
- 总量上限作用于 `actual(account)` 集合,不是单轮切片
- 目录名 `<name>/`;无旧布局兼容

### 3.4 Workflow 执行
- **单一路径**:`run_workflow` 工具前台阻塞。删除:HTTP `workflows:run` 后台路由、`WorkflowRunCards`、`workflow-live-sync.ts` 轮询、历史修复、bg_registry 的 lost 纠正
- `WorkflowRun`:run_id 穿透 env 与 `agents:run`;forks 按 run 登记;`async with run:` 退出(正常/异常/取消)统一 cancel-and-await forks 再写终态;终态以 run 级 `workflow:run:update` 事件为准,写 history
- `wf.sh(cmd, env)`:harness 把 `{cmd, env, timeout}` JSON 经 stdin 交给 `blade workflow sh`(保留 Go 实现:进程组、有界双通道、超时 kill 整组);stdout 尾 300 字进 wf.log
- 并发:每会话信号量 8、累计 500
- 会话删除:`deleting` → 拒新任务 → cancel-and-await(sync、forks)→ 删目录
- 前端:workflow 投影只在 agent-client 一份;`WorkflowRunBlock` 只在 agent-react 一份,内置 web 消费;消息块按单一时间轴生成;`isStreaming` 只认 chat run 事件;ChatInput 编排发送 = 显式 pending 队列,只在 connected 时消费、失败留队列

### 3.5 Hook
- 六事件全部接线(ChatStart 会话首轮、SkillStart/SkillEnd 技能调用前后各一个调用点);bh 白名单与之一致
- 事件 JSON **只走 stdin**,整包 ≤ 96 KB 截尾;无 env 128 KB 问题、无字段阶梯降级
- 执行器:POSIX 沙盒 `/bin/sh -c`;stdout/stderr 类型化、各 128 KiB、边读边截;每事件累计 300s deadline
- 发现:坏条目跳过并 warning,永不整体丢配置
- fail-open 保留(起不来 = 放行 + warning),但设计上排除"起不来"的原因
- `core/hooks.py` HookRunner 主干保留;删 Windows Job Object 体系

### 3.6 非目标
Windows daemon(握手拒绝并提示);循环节点;rename;跨用户共享/公开;插件内嵌 hook/workflow;旧布局兼容;gitea。

---

## 4. 上限表(两仓库各一份 `limits.py`)
| 项 | 值 |
|---|---|
| 上传 zip 压缩 / 解压后 / 文件数 | 50 MB / 200 MB / 500 |
| JSON create 文件数 / 单文件 | 32 / 3 MiB |
| 单文件读取 | 3 MiB |
| 每用户每类资源数 | 200 |
| DSL 步骤总数 / 并行分支 / prompt 长度 | 64 / 2–8 / 100k |
| hook timeout / 每资源条目 / 事件累计 | 1–300 s / 32 / 300 s |
| hook 事件 payload / 输出每流 | 96 KB / 128 KiB |
| workflow 每会话并发 fork / 累计 / 超时 | 8 / 500 / 60 min |
| wf.sh env 单值 / 输出每流 | 64 KiB / 128 KiB |
| 账号管理资源总量(每类)/ MCP server 每插件 | 12 / 6 |

---

## 5. 给 reviewer 的预置回答(PR 描述引用;凡此处已回答的挑战,按"设计决定"处理,不打补丁)

| 可能的挑战 | 设计答案 |
|---|---|
| "admin token 会泄露私有仓库 / 跨命名空间越权" | 没有 gitea、没有 org、没有 public。owner 隔离在一张表的 where 子句里,builtin 只读。 |
| "写入端放过、读取端拒绝" | 唯一准入函数;读侧不再校验,读的是已准入的行。 |
| "直接 push 的仓库绕过校验" | 没有可 push 的仓库。 |
| "DSL main.py 与 flow.json 分叉 / 需要字节比对" | main.py 不落库不入包,分发现场编译。 |
| "命令里引用步骤输出可注入 / Make 再展开" | env 传值,shell 层关闭;下游二次求值不是平台边界(作者代码在作者沙盒,§2.5)。不接受基于 denylist 的 sink 识别。 |
| "step id 非 ASCII 生成非法 Python 标识符" | step id 正则即 Python 标识符子集,无映射层。 |
| "分页固定页数 / tree 截断 / `/mine` 部分成功" | 无 gitea 分页;单用户资源 ≤ 200,一次返回。 |
| "上传失败留下空仓库 / 需要 shielded 回滚" | 写临时目录 → 原子交换;失败只清临时。 |
| "敏感文件黑名单不全" | 白名单制,不维护黑名单。 |
| "前端缓存跨账号泄漏 / 迟到响应回填" | 单一 `useScopedQuery`,key 含 authEpoch:userId + generation。 |
| "Hub 不可达卡住聊天 / 菜单" | Hub 不在任何等待路径;后台去抖 + 退避 + last-good(§3.2)。 |
| "账号同步上限只限单轮" | 上限作用于已安装总集合(§3.3)。 |
| "安装事务失败态 / daemon 双目标补偿" | 幂等对账,失败旧版不动下轮重试,无回滚体系(§3.3)。 |
| "多个 workflow 并发 fork 串台 / 父进程退出不取消 fork" | `WorkflowRun` 一等对象,forks 按 run 登记,`async with` 统一 finalize(§3.4)。 |
| "后台触发路径丢事件 / 前端轮询" | 后台路径已删,只有工具触发(§3.4)。 |
| "Windows 上 hook fail-open / python3 缺失" | Windows daemon 非目标,握手拒绝(§3.6)。 |
| "hook env 128 KB / 字段截断 / 合并 stdout stderr" | 事件走 stdin;CLI 类型化双通道(§3.5)。 |
| "ChatStart 等事件不生效" | 已接线(§3.5)。 |
| "前端 workflow 投影两份 / 排序两份" | agent-client 一份投影,agent-react 一份 Block,内置 web 消费(AGENTS.md 规则)。 |
| "限制数值为什么是 X" | §4 表,数值沿用现状;改数值是配置不是设计。 |

**评审门槛**:同一 PR 意见超过 20 条即停下审设计(ba babysit 规则 #1850),不打补丁。

---

## 6. 产品决定(已定)
| # | 决定 |
|---|---|
| 1 | 三类资源纯私人,无共享,状态仅 installed;builtin 一组只读可装 |
| 2 | 不走 gitea,进 bh PG + 数据目录 |
| 3 | 命令引用步骤输出恢复,env 传值 |
| 4 | parallel 分支失败 → 报错终止(不静默空串) |
| 5 | ChatStart/SkillStart/SkillEnd 接线 |
| 6 | name ASCII 小写不可改;中文进 display_name |
| 7 | Windows daemon 非目标 |

---

## 7. 分期
每期一个 PR,先 adversarial-review 再推,不进 codex babysit 循环。

| 期 | 内容 | 验收 |
|---|---|---|
| P1 bh 后端 | registry/ 全套(表、storage、准入、flow/、router、seed)+ 表驱动准入测试 | 三类 CRUD/install/download 曲线绿 |
| P2 bh 前端 | registryClient、两页面、builder 三件套、useScopedQuery、RefEditor 测试 | 226:builder 建含 choice+命令引用的流 → 发布 → 流程图 → 安装开关 |
| P3 ba 资源层 | resources/{model,limits,fetch,store,materialize,sync,skills,mcp} + hooks/ | 安装开关 ↔ 会话对账;插件 skill/MCP 进会话;六事件 hook 生效;daemon 物化 |
| P4 ba 工作流 | workflow/ + CLI `workflow sh` env + 前端单一投影/Block | 226 跑 aaa:命令引用、choice、else_stop、停止取消 fork、终态正确 |
| P5 收尾 | 文档、删旧分支、226 部署、镜像内置 develop-workflow | — |

估算 P1 1.5 天、P2 1.5 天、P3 2 天、P4 2 天。
