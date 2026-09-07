# 知识库外部引擎接入设计（WeKnora 首期）

> 2026-09-07 定稿。接在 `knowledge-base-design.md`（v2，内嵌 FTS5）之后：bh 仍是唯一门面，本文只讲「引擎可换」。
> 调研覆盖 Dify 1.17 / RAGFlow 0.27 / WeKnora 0.8 / FastGPT 4.16 / MaxKB 2.10 / AnythingLLM 1.16 / Open WebUI 0.11，
> 首期只接 WeKnora，但接口、表结构、能力声明按七家的差异一次留够。

## 0. 一页纸

- **外部平台 = 引擎，bh = 门面。** 外部库在 bh 里就是一条普通 kb 记录，多「引擎 + 外部库 id」；主人 / 私有 / 上架 / 安装 / 审核全套照用。
- **ba 一行不改。** ba 只认 bh 的检索接口和 `HitOut`；外部库只是 @ 列表里多几条。
- **key 只存 bh，ba 从不直连外部平台。**
- **第一版只有管理员登记的平台级 key。** 用户建外部库时 bh 用平台 key 替他在平台上建库，隔离在 bh 做；用户级 key 的字段留着、不暴露入口。
- **两层：平台（管理员登记，= 网络白名单）/ 库（任何用户建，私有起步）。**
- **bh 自己留源文件。** 预览、页码定位不指望外部平台（七家里只有 RAGFlow 的 PDF 带坐标）。
- **分数按名次归一，多库检索由 bh 扇出合并。** 各家分数量纲不同（相似度 / RRF 小数 / ts_rank / 数组），单库接口的平台（Dify、FastGPT、MaxKB）也统一处理。
- **平台登记时做探测：版本、建临时库、传文本、检索、删。** 低于最低版本或 embedding 没配，当场拒绝，不让用户建库后才发现文档卡死。

## 1. 七家差异与归一化决定

| | Dify | RAGFlow | WeKnora | FastGPT | MaxKB | AnythingLLM | Open WebUI |
|---|---|---|---|---|---|---|---|
| key 级别 | 工作空间（以 owner 执行） | 用户=租户 | 空间，带能力范围与 KB 白名单 | 团队账号 | 社区版无 key | 实例 | 用户，默认关 |
| 上传后 | 自动解析 | 需 `POST /chunks` 触发 | 自动 | 自动入队 | 分段 + 入库两步 | 同步 | 异步 + `file/add` |
| 状态 | batch 轮询 | run/progress | parse_status | trainingAmount | 四位状态串 | 无（同步） | process/status |
| 多库联检 | 否 | 是 | 是 | 否 | 否 | 否 | 是 |
| 命中页码 | 否 | PDF 有 positions | 否（字符偏移） | 块序号 | 段落序号 | 否 | 部分 |
| 命中文档句柄 | 有 | 有 | 有 | 有 | 有 | **无** | 有 |
| 原文下载 | 有 | 有 | 有 | 有 | 有 | **无** | 有 |
| 免 embedding | economy 可 | 否 | 否 | 否 | 否 | 否 | 否 |
| 用户级 key | 弱（按工作空间） | 支持 | 支持（含管理员签受限 key） | 支持 | 专业版 | 无 | 天然 |

归一化决定（都由上表逼出来）：

1. 引擎接口只有六个动作加一个探测，任何一家都有。
2. 状态沿用现有五态 `pending / indexing / ready / failed / source_missing`，**不新造状态**：外部平台的「异步解析中」存成 `indexing`，前端轮询、状态表都不用改；各引擎自己把平台状态映射过来。
3. 命中统一成现有 `Hit`：`text / title / doc_id(bh 的) / score(名次换算) / meta{position?, page?}`。外部文档 id 只在 bh 表里，不出现在响应。`chunk_id` 放宽成 `int | str`：本地是 kb_chunks 的整数 id，外部是 `"<engine>:<external_doc_id>:<chunk>"` 这样稳定、不会撞的字符串（ba 的 `parse_hit` 对非整数 chunk_id 取 None，本来就容忍）。
4. 多库检索：引擎声明 `multi_kb_search`，声明了就原生联检，否则每库一次请求、按名次 RRF 合并。
   过滤条件下推：`search` 带可选的 `external_doc_ids` 过滤（RAGFlow `document_ids`、WeKnora `knowledge_ids` 都原生支持）；`path_prefix` 由 bh 先按自己的表换成文档 id 再下推。引擎声明 `doc_filter=False` 的（如 Dify），bh 超取 `max(top_k*4, 40)` 条后再过滤，仍不够就再翻一页，直到凑够或平台没有更多。
5. 页码 / 预览走 bh 自己的源文件和切片接口；外部引擎没有本地切片时预览页只展示原文件。
6. 平台配置是 JSON，各家自定义键（地址、key、embedding_model_id、版本…），不为某一家加列。

## 2. 引擎接口（`blade_hub/kb/engines/`）

```
class Engine(Protocol):
    name: str                      # "local" | "weknora" | "dify" | ...
    caps: Capabilities             # 见下
    async def probe(cfg) -> ProbeResult          # 版本、模型、可写可搜；失败带原因
    async def create_kb(cfg, name, description) -> str        # external_kb_id
    async def delete_kb(cfg, external_kb_id) -> None
    async def upload(cfg, external_kb_id, filename, data: bytes) -> str   # external_doc_id
    async def doc_status(cfg, external_kb_id, external_doc_id) -> DocStatus   # 五态 + error
    async def delete_doc(cfg, external_kb_id, external_doc_id) -> None
    async def search(cfg, external_kb_ids, query, top_k, external_doc_ids=None) -> list[EngineHit]  # 按名次排好

Capabilities: multi_kb_search, doc_filter, hit_page, download, per_user_key, min_version, max_file_mb, supported_ext
EngineHit: external_kb_id, external_doc_id, chunk_id(str), text, title, position(int|None), page(int|None), raw_score
```

- `cfg` 是平台配置加库级覆盖（用户 key 有就替换平台 key）。
- `LocalEngine` 把现有 FTS5 路径包起来：`upload` = 落盘排队，`doc_status` = 读 kb_documents，`search` = 现有 `store.search`。本地引擎不走 `external_*` id，直接用 bh 的 id。
- 引擎不感知 bh 的用户和权限；权限全在路由层按 bh 的表判。

## 3. 数据模型（schema v7，原地加列）

```
kb_platforms     id, engine, name, config_json(加密存 key), min_version_ok, probed_at, probe_error, created_by, created_at
kb_collections   + engine TEXT DEFAULT 'local', platform_id, external_kb_id, user_key(加密, 可空, 第一版不暴露)
kb_documents     + external_doc_id
```

- `engine='local'` 的库行为与 v2 完全一致。
- 一个库建时用的哪把 key 之后就归那把 key，不可中途切换（平台侧归属已定）。落地方式：平台 PATCH 时若已有库引用它，**只允许改名字和非身份字段（如超时）**，`base_url` / key 类字段一律拒绝（提示「先把引用这个平台的 N 个库删掉」）。平台没有库引用时才可以换 key。这样库的凭据绑定不用另存一份也能保证不变。
- 平台删除：有库引用时拒绝。

## 4. 平台登记与探测（管理员）

```
GET/POST/PATCH/DELETE /api/kb/admin/platforms          require_admin
POST /api/kb/admin/platforms/{id}/probe
```

探测顺序：取版本（低于 `min_version` 直接失败并提示最低版本）→ 建临时库 → 传一段文本 → 轮询到 ready（上限 60s）→ 检索命中 → 删临时库。临时库一旦建成就记下 id，后面不管哪步失败都在 `finally` 里尽力删掉（删失败只记日志），不让反复探测把平台侧堆满临时库。任一步失败记 `probe_error`，平台不可选。探测结果里带 embedding 模型等信息，前端展示。

## 5. 流程分流

| 动作 | local | 外部引擎 |
|------|-------|---------|
| 建库 | 插行 | 先调 `engine.create_kb`（库名带 bh 侧标记 `blade-kb-{owner}-{name}`），拿到 id 后再插 bh 行；插行失败则尽力删远端库。`create_kb` 超时 / 响应丢了：按名字反查远端认领。**按名字反查是引擎接入的准入条件**（`find_kb_by_name`，用列表接口或按名查询都行；首期 WeKnora 有 `GET /knowledge-bases`），没有任何查库能力的平台不接——否则丢响应只能留孤儿。远端库名 `blade-kb-{owner}-{name}` 是确定的，重试用同一个名字，反查到就认领、查不到才再建，不会重复建。**不留没有 external_kb_id 的外部库行** |
| 上传 / 网盘导入 | 落盘 + pending | 落盘（bh 留源文件）+ pending；worker 取到后 `engine.ingest` 上传 → **同一事务**回填 external_doc_id 并置 `indexing` → worker 立即去取下一份，不等 |
| 状态 | worker 解析完标 ready | **单独的状态巡检循环**（`_sweep_external`，每 5s 一轮）扫 `engine != local AND status = indexing` 的行，逐份调 `doc_status`；ready / failed 就落状态；超过 `KB_EXTERNAL_INDEX_TIMEOUT`（默认 2h）标 failed。worker 只负责上传，一份卡住不拖累队列 |
| 检索 | `store.search` | 按 caps 原生联检或扇出，名次合并，external_doc_id → bh doc 行。**只认 `status='ready'` 的行**：先从 bh 查出该库 ready 文档的 external_doc_id 集合，引擎支持 doc_filter 就下推，不支持就按 §1 的 overfetch 拿回来再过滤，和本地 `d.status='ready'` 的语义对齐。`failed` / `source_missing` 行的远端内容可能还在平台上，不能因为平台返回了就当可用 |
| 删文档 / 删库 | 现有 | 先删平台侧，再删 bh 行；平台侧 404 视为成功 |
| 重建索引 | 打回 pending | 先删平台侧文档（404 视为成功），**同一事务清空 external_doc_id 并打回 pending**，worker 再按空 id 正常重传。删远端失败就不动行、报错，避免留下「远端已删、本地还记着 id」 |
| 重复 / 重试 | — | 见下「幂等规则」 |
| 预览 | 切片 + 源文件 | 源文件（无切片时预览页只给下载 / pdf 内联） |

worker 仍是单 worker 串行，外部引擎只在上传那一下占它；解析等待全在巡检循环里。

幂等规则（平台按 MD5 去重返回 409、或上传成功但 bh 提交前崩了）：
- 回填远端 id 时**和这份内容的 sha256 成对写**（`external_doc_id` + `content_hash`）。同名重传 / 网盘刷新换内容的路径本来就会把 `content_hash` 清空，所以「有远端 id 且 hash 等于当前源文件」= 崩溃重试，不再上传、直接交给巡检；「有远端 id 但 hash 对不上 / 为空」= 换了内容，先删平台侧旧文档（404 视为成功）再上传新内容。巡检只认 (id, hash) 成对的行；重启后 `reset_stuck_indexing` 也只放过成对的行。
- 上传返回「已存在」且带出远端 id 时：查同库有没有别的 bh 文档行已映射到这个远端 id。**没有** → 认领这个 id（正是崩溃重试的情形）；**有** → 本行标 `failed`，原因「平台里已有相同内容的文档：<那一行的 path>」，绝不让两行指向同一个远端文档（否则删一份另一份的远端数据也没了）。
- 删文档：先删平台侧，404 视为成功，再删 bh 行。

## 6. 身份模式

- **第一版：平台级 key。** 用户建库提示：「其他用户不可见，但管理员可见」。「管理员」指两个：外部平台 key 的持有者（在平台侧能看到全部用平台 key 建的库）和 Blade 管理员（bh 全读）。
- **预留：用户级 key。** 库记录 `user_key` 有值就替换平台 key。支持情况：Open WebUI 天然、RAGFlow / FastGPT 各自账号、WeKnora 可由管理员签受限 key（建库仍用平台 key，建完把库 id 加进白名单）、Dify 等单库限定 key 发版、MaxKB 仅专业版。
- 不做 OIDC 换票。

## 7. WeKnora 适配器要点（首期）

- 鉴权 `X-API-Key`；平台 key 必须 `full_access` 或 `manage_kbs+ingest+retrieve` 且 KB 白名单留空。
- `embedding_model_id` 事实必填：探测时从 `GET /models` 取（需 `manage_models`，否则管理员手填），建库时带上；否则文档卡 `processing` 两小时。
- 上传 `POST /knowledge-bases/{id}/knowledge/file`（multipart，`channel=api`，默认 50MB，MD5 重复 409 → 视为已存在）；状态 `parse_status`：`finalizing` 起即 ready。
- 检索 `POST /knowledge-bases/{id}/hybrid-search`，命中 `knowledge_id / knowledge_title / chunk_index / start_at`，score 是 RRF 小数 → 只取名次。虽有 `knowledge_base_ids` 多库参数，但命中里**不带 knowledge_base_id**，归属不了库 → `multi_kb_search=False`，bh 逐库扇出。
- 版本：`GET /system/capabilities`（任何 key 可达；404 = 太老）+ `GET /system/info` 取 `version`（受限 key 403 就跳过版本检查，其他非 200 或版本号不可解析都算探测失败）；最低 0.8.0。
- **删文档 / 删库是异步的**（先标 `deleting` 再进任务队列）；MD5 去重只排除 `failed`，所以删完立刻重传同内容会撞 409 拿回那份正在删的 id（52 实测）。适配器 `delete_doc` 等到 `GET /knowledge/{id}` 404 再返回（上限 20s）；`ingest` 遇 409 且对方 `parse_status=deleting` 等 2s 重试（最多 6 次），仍撞就标 failed 让用户稍后重试。
- 部署侧的坑（不在 bh 代码里，写给运维）：WeKnora 对模型 `base_url` 做 SSRF 校验，`host.docker.internal` / 裸 IP / 私网段默认都拒，embedding 走 Ollama 之类内网服务时要配 `SSRF_WHITELIST`。

### 52 实测（2026-09-07，WeKnora v0.8.0 + Ollama bge-m3）

探测约 7s；上传 → ready 约 6s；建库 / 上传 / 检索 / 混合检索交错 / 重建索引 / 同名换内容 / 删文档 / 删库 / 扩展名拒收 / 外部库禁止上架全部走通，平台侧不留孤儿库。

## 8. 前端

- 管理员：平台列表页（登记、探测结果、版本、错误）。
- 建库弹窗：「来源」下拉，本地 / 各已探测通过的平台；外部库不显示切片方式和词典（那是本地引擎的）。
- 文档抽屉：状态五态照旧；外部库文档行不显示「重新索引」以外的本地专属操作。
- 卡片来源标记（ba 侧，可选，不在本期）。

## 9. PR 拆分（每个都小）

| # | 内容 |
|---|------|
| 0 | 本文档 |
| 1 | `kb/engines/`：接口、能力声明、`LocalEngine` 收编现有路径。纯重构，测试全绿 |
| 2 | schema v7：三张表的新列、`kb_platforms` 表、加密存 key |
| 3 | 平台登记：管理员接口 + 探测 + 管理页 |
| 4 | WeKnora 适配器 + respx 测试（不接线） |
| 5 | 分流接线：建库 / worker / 检索 / 删除 |
| 6 | 前端：建库来源、抽屉状态、平台页收尾 |

叠在 #265（feat/kb-bos-folders）之上，按序合。

## 10. 已知天花板

- 平台级 key 的可达范围 = 对全 Blade 用户公开；管理员 key 的权限要只对准公司级库。
- 外部库没有本地切片：预览无高亮、无按页定位（RAGFlow 可补页码）。
- 外部引擎的解析失败原因只能透传平台的 `error_message`。
- 单 worker 串行轮询外部状态：上千份并发上传会拉长队列，需要时给外部引擎单独一个 worker。
