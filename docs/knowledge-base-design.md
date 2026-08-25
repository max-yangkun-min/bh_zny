# Blade 知识库设计（bh serving · bos 订阅推送 · ba @kb）

> 状态：定稿于 2026-08-18 讨论，作为 bh / ba / bos 三边并行开工的基线。
> 不复用旧 `resources` 表里的 `knowledge_base` 类型——那条路下线，本设计零历史包袱。

## 0. 一页纸

| 决策 | 结论 |
|---|---|
| 谁 serving | **bh**（知识库 = 用户资产，与 skill 同类）。bos 只做入口图标 + 文件源 + 进程托管；ba 纯消费方 |
| 检索接口 | **同步 JSON、检索型**：返回 top_k chunk + 完整引用元数据；bh 不跑 LLM，答案由 ba 流式生成 |
| 文件同步 | **bos 订阅推送**：用户在 bos 右键"加入知识库"时建立订阅；之后 bos 在文件变更时用 client_credentials 服务票推 bh。授权锚在订阅上，不锚在用户 token 上 → **bo 零改动** |
| 引擎 | **SQLite 原生**：FTS5（BM25，jieba 预分词）+ sqlite-vec，单个共用 `kb.db`（WAL），列隔离；`KBIndex` 接口留 PG（tsvector + pgvector）实现 |
| 写并发 | HTTP 里只写元数据小事务（`busy_timeout`）；切片/embedding/写 chunk 走**单 writer 后台队列**，分批 commit，按用户轮转 |
| Embedding | 默认本地进程内 `bge-small-zh-v1.5`（fastembed/ONNX，CPU；fastembed 内置中文模型仅 small 与 jina-v2-base-zh，bge-base 需走外部端点），镜像预置权重；可切 OpenAI-compatible 外部端点；rerank（`bge-reranker-base`）代码就位但**默认关**：CPU 实测 ~1s/对，交互扛不住 |
| 涉及项目 | bh 大 / ba 中 / bos 中（前后端）/ bo 0 / bd 配置 |

## 1. 角色与边界

```
┌──────────── bos（操作系统）────────────┐      ┌────────── bh（资产 hub）──────────┐
│ 文件管理器：右键「加入知识库」          │      │ kb 子系统：库/来源/文档/切片/索引    │
│ 订阅表 + 文件变更 hook                  │─推─▶│ /api/kb/**  权限（私有/分享/公共）  │
│ 服务票下载端点 /files/internal/*        │◀拉─ │ 后台索引队列（单 writer）           │
│ 桌面 external 图标 → bh 知识库页        │      │ 能力中心前端「知识库」页            │
└────────────────────────────────────────┘      └───────────────┬────────────────────┘
                                                                 │ GET /kb, POST /kb/search
                                                ┌────────────────▼────────────────────┐
                                                │ ba（运行时）                         │
                                                │ @知识库 联想 · kb_search tool ·      │
                                                │ 命中卡片 · 答案角标 → bos 文件预览    │
                                                └─────────────────────────────────────┘
```

**做**：库 CRUD、来源绑定（bos_file / upload）、解析切片索引、hybrid 检索 + rerank、引用元数据、私有/分享/公共权限。
**不做（v1）**：bh 侧 RAG 问答（ba 的事）、自动选库（用户显式 @）、embedding 模型托管、Qdrant/PG（接口留着）。

## 2. bh 数据模型（`kb.db`，WAL）

```
kb_collections   id, owner_user_id, name, description, visibility(private|shared|public),
                 embedding_model, embedding_dim, created_at, updated_at
kb_shares        kb_id, recipient_user_id, sharer_user_id, created_at      -- 形态同 skill_shares
kb_sources       id, kb_id, type(bos_file|upload), root_path, bos_subscription_id,
                 status(active|revoked), last_event_at
kb_documents     id, kb_id, source_id, path, title, mtime, content_hash,
                 status(pending|indexing|ready|failed), error, updated_at
kb_chunks        id, kb_id, doc_id, ord, text, meta_json(page/heading/offset)
kb_chunks_fts    FTS5(text_tokens, content='')      -- jieba 预分词空格串；rowid = kb_chunks.id
kb_chunks_vec    vec0(embedding float[dim], kb_id integer partition key)   -- sqlite-vec
```

- 元数据和索引同库同事务：文件覆盖 = `DELETE doc 的 chunks/fts/vec + INSERT`，一个事务，无中间态；worker 完成时对 `status/mtime/size` 做 CAS，索引期间被新事件改过就放弃本次结果等下一轮（旧内容不会盖新内容）。
- `embedding_model/dim` 落在 collection 上；换模型 = 该库全量重建。
- 权限判定一句 SQL：可见库 = `owner=me OR visibility=public OR kb_id IN (shares where recipient=me)`。

## 3. bh 接口契约（`/api/kb`）

鉴权：用户接口走现有用户 Bearer/session（auth 开着时读接口也必须登录，匿名 401；auth 关着=本地模式全可见）；`/events`、`/sources`(bos_file)、`/sources/by-subscription/*` 的 bos 回调走 bo `client_credentials` 服务票（`typ=service`, `sub=client:blade-os`，client 需在 `kb_trusted_service_clients`）。服务票不能走通用 `DELETE /sources/{sid}`（只能按自己的 subscription 解绑）。`content_url` 只在 origin 精确等于内部投影 `optional_service_url("os")`（见 `blade_hub/endpoints.py`）时附带 bos 服务票，不跟随重定向，50MB 封顶。

### 3.1 库管理
```
GET    /api/kb                        我可见的库（含分享/公共），给 ba @ 联想和 bos 选库弹窗
POST   /api/kb                        {name, description?, visibility?}
GET    /api/kb/{id}                   详情 + 来源 + 文档统计 + 索引状态
PATCH  /api/kb/{id}
DELETE /api/kb/{id}                   级联删 sources/documents/chunks；通知 bos 撤订阅
POST   /api/kb/{id}/shares            {recipient_user_ids[]}   /  DELETE /api/kb/{id}/shares/{uid}
```

### 3.2 来源
```
POST   /api/kb/{id}/sources           {type:"bos_file", root_path, subscription_id}   ← bos 右键流程调用（用户票）
                                      {type:"upload"} + multipart files               ← 无 bos 时的兜底
DELETE /api/kb/{id}/sources/{sid}     解绑；bos_file 类型同时通知 bos 撤订阅
DELETE /api/kb/{id}/sources/by-subscription/{subscription_id}   bos 用户撤订阅后回调 bh（服务票，幂等）
POST   /api/kb/{id}/sources/{sid}/resync   手动全量对账（用户在线，走换票拉 bos 列表）
```

### 3.3 事件入口（bos → bh，服务票）
```
POST /api/kb/{id}/events
{
  "subscription_id": "...",
  "events": [
    {"op":"upsert", "path":"文档/周报/2026-08-15.pdf", "mtime": 1723680000, "size": 123456,
     "content_url":"http://bos/api/v1/files/internal/download?token=<一次性签名>"},
    {"op":"delete", "path":"文档/周报/old.pdf"},
    {"op":"rename", "path":"文档/周报/b.pdf", "old_path":"文档/周报/a.pdf"}
  ]
}
→ 202 {accepted: n}
```
- 幂等：同 path 以 `mtime+size`（或拉下来后的 `content_hash`）去重；rename 只改 `kb_documents.path`。
- 处理：写 `kb_documents(status=pending)` 后立即返回；重活进队列。
- `content_url` 为 bos 签发的一次性/短时效链接，bh 用服务票或链接自带 token 拉取。

### 3.4 检索（ba 调用，同步 JSON）
```
POST /api/kb/{id}/search      单库
POST /api/kb/search           跨我可见的全部库（body 可带 kb_ids[] 收窄）
{
  "q": "Q2 毛利率为什么下降",
  "top_k": 8,
  "mode": "hybrid",          // hybrid | bm25 | vector
  "rerank": true,
  "filters": {"doc_ids": [], "path_prefix": ""}
}
→ 200
{
  "took_ms": 42,
  "hits": [
    {
      "chunk_id": 9182, "kb_id": 3, "kb_name": "季度报告库",
      "doc_id": 77, "title": "Q2 经营分析.pdf", "path": "文档/报告/Q2 经营分析.pdf",
      "score": 0.83, "bm25": 12.1, "vector": 0.71,
      "text": "……毛利率环比下降 2.3 个百分点，主因原材料……",
      "meta": {"page": 12, "heading": "3.2 成本结构"},
      "preview_url": "http://bos/#/file-preview?path=…&page=12"   // bos 在时才有
    }
  ]
}
```
- 内部：FTS5 `bm25()` top 30 ∪ vec KNN top 30 → RRF 融合 → `bge-reranker-base` 重排 → 截 top_k。
- 无流式。检索本身无可流之物；流式的是 ba 的答案。

### 3.5 状态
```
GET /api/kb/{id}/status        {documents: {pending, indexing, ready, failed}, queue_position?}
GET /api/kb/sources/lookup?paths=a&paths=b   → 哪些 path 已在库里（bos 文件管理器角标）
  # 重复传参，不用逗号分隔：路径里合法地可以带逗号，且查询串在到达处理函数前已被解码，编码也救不回来
```

## 4. bh 内部：索引流水线

```
events/upload ─▶ kb_documents(pending) ─▶ [队列：按 owner 轮转取一份] ─▶ worker
worker：拉内容 → 解析(markitdown/pypdf/docx/md/txt/html) → 切片(按标题/段落，~500 token，重叠 50)
      → embedding（并发 N 路，本地 bge-base 或外部端点）
      → 单 writer 事务：delete 旧 chunks → insert chunks/fts/vec，每 200~500 条 commit
      → status=ready | failed(error)
```
- 单进程内一个 writer 协程；embedding 调用可并发。SQLite 连接 `journal_mode=WAL, busy_timeout=5000`。
- 公平：队列按 owner 轮转，一个人的大导入不饿死别人。
- `KBIndex` 接口：`upsert_chunks(doc_id, chunks, embeddings)` / `delete_doc(doc_id)` / `search(kb_ids, q_tokens, q_vec, k)`；v1 只实现 `SqliteKBIndex`。
- Embedding：`BLADE_HUB_EMBEDDING_PROVIDER=local|openai_compatible|none`，local 默认 `BAAI/bge-small-zh-v1.5`（fastembed，权重随镜像；升级选 `jinaai/jina-embeddings-v2-base-zh`），外部填 `BLADE_HUB_EMBEDDING_BASE_URL` / `BLADE_HUB_EMBEDDING_MODEL`。Rerank：`BLADE_HUB_RERANK_ENABLED`（默认 false，CPU 太慢；开了对 top 2k 候选重排），`BAAI/bge-reranker-base`。换 embedding 模型 = 删 kb.db 重建（全库一个向量维度）。

## 5. bos 侧

### 5.1 前端（文件管理器）
- 右键菜单加「加入知识库」（文件/文件夹均可，多选可）→ 弹窗：`GET bh /api/kb` 选已有库或新建 → 调 bos 后端 `POST /api/v1/kb-subscriptions`（见下）→ 通知"已加入，索引中"。
- 已入库角标：列表渲染时 `GET bh /api/kb/sources/lookup?paths=…&paths=…`（重复传参，勿用逗号分隔）。
- 右键「用智能助手问这个」→ 打开 ba 并预填 `@库名`。
- 桌面 `external` 图标「知识库」→ `http://{HOST}:8010/#/kb`。

### 5.2 后端（中等改动）
```
kb_subscriptions   id, owner_user_id, root_path, subscriber_client_id, kb_id, status, created_at, last_pushed_at
POST   /api/v1/kb-subscriptions        用户票；创建订阅 → 用 bos 服务票调 bh POST /api/kb/{id}/sources → 首次全量推 upsert
DELETE /api/v1/kb-subscriptions/{id}   用户票或 bh 服务票（bh 删库时回调）
GET    /api/v1/files/internal/download?token=…    一次性签名链接（或服务票 + path + user_id，校验订阅存在）
```
- 文件写路径（upload/rename/delete/mkdir/覆盖）挂 hook：命中订阅 root_path 前缀 → 入推送队列 → 用 bo `client_credentials`（client=blade-os，aud=skill-registry）`POST bh /api/kb/{id}/events`。
- 失败重试 + 对账：推送失败进重试队列；`last_pushed_at` 落后时定时按 mtime 对账补推。
- 绕过 API 直接落盘的文件：靠定时扫描（v1）或 inotify（后续）发现。

### 5.3 bh 访问 bos 的凭证
- 用户在线动作（resync、preview_url）：bh 用用户票向 bo **RFC 8693 换票**（`aud=blade-os`, `act={sub:skill-registry}`）。
- 后台：不需要用户票——内容由 bos 推送/签名链接给出。**bo 零改动。**

## 6. ba 侧

- `@` 联想加「知识库」类，数据来自 bh `GET /api/kb`（复用 skill-mention extension）。
- 选中后 prompt 注入 `<kb id name>`；agent 获得 `kb_search(kb_ids, query, top_k)` tool → 调 bh 3.4。
- 策略：**@ 了就先无脑搜一把注入上下文**（用户显式要查），agent 保留改写 query / 追加搜索的能力。
- 渲染：tool 调用折叠成「🔍 在《季度报告库》检索到 5 条」卡片；答案里 `[1][2]` 角标 → 点开 `preview_url` 到 bos 文件预览对应页。
- 226 mock_kb 的 `start/hit/chunk/summary/done` 流式契约仅作 ba 前端卡片原型参考，bh 不实现。

## 7. 部署（bd / compose）

- bh 新增 env（**都带 `BLADE_HUB_` 前缀**——`Settings.model_config` 的 `env_prefix` 是 `BLADE_HUB_`，这些字段没定义无前缀别名，写成不带前缀的名字会被静默忽略、悄悄用默认值）：
  - `BLADE_HUB_KB_DB_PATH`（默认 `./data/kb.db`）
  - `BLADE_HUB_KB_UPLOAD_DIR`（默认 `./data/kb_uploads`）
  - `BLADE_HUB_EMBEDDING_PROVIDER` / `BLADE_HUB_EMBEDDING_MODEL` / `BLADE_HUB_EMBEDDING_BASE_URL` / `BLADE_HUB_EMBEDDING_API_KEY`
  - `BLADE_HUB_RERANK_ENABLED` / `BLADE_HUB_RERANK_MODEL`
  - `BLADE_HUB_KB_TRUSTED_SERVICE_CLIENTS`（默认 `blade-os`）
- bh 镜像**只预置 embedding 权重** `bge-small-zh-v1.5`（`FASTEMBED_CACHE_PATH=/app/models`）；`pip` 增 `sqlite-vec pypdf`，optional `kb-local=[fastembed]`。
- **reranker 权重不进镜像**：`bge-reranker-base` 有 1.1GB，而 `BLADE_HUB_RERANK_ENABLED` 默认关（CPU 上太慢，见 §4），为一个默认关闭的能力让每个镜像都胖 1.1GB 不划算。要开重排的部署**必须自备权重**——把模型放进挂载到 `FASTEMBED_CACHE_PATH`（默认 `/app/models`）的卷里再开开关。**离线盒子尤其注意**：不预置权重也不预先挂载就打开开关，进程起得来、直到第一次触发重排才会因为下不动模型而失败。
- bo：注册 blade-os → skill-registry 的 client_credentials 受众；skill-registry 的 `exchange_audiences` 含 blade-os（换票用）。
- bos：`services[]` 无新增（引擎在 bh 进程内）。

## 8. 分工与顺序

| 步 | 谁 | 内容 |
|---|---|---|
| 1 | bh | 表 + `/api/kb` CRUD/search/events 契约先落（可先 mock search） |
| 2 | ba ‖ bos | 对着契约并行：ba 做 @ + tool + 卡片；bos 做右键/订阅/推送 |
| 3 | bh | 索引流水线、hybrid、rerank、本地 embedding |
| 4 | bd | env、镜像预置权重、bo 受众配置 |
| 5 | 联调 | 226 全栈：右键入库 → ba @ 提问 → 角标跳预览 |

## 9. 已知天花板（ponytail）

- sqlite-vec 暴力扫描：单库 10~30 万 chunk 后 KNN 线性变慢 → 上 PG 实现或 Qdrant。
- 单 writer：持续大量导入 + 高频查的重客户 → PG。
- bos 直接落盘不走 API 的文件：v1 靠定时扫描，实时性差。
- 换 embedding 模型需全量重建。
