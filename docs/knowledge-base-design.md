# Blade 知识库 v2 设计（bh 一家收口 · 内嵌 FTS5 · blade kb CLI · 市场）

> 2026-09-03 定稿，替代 v1（sqlite-vec+bge 向量、bos 订阅推送、跳 bos 预览）。v1 的 git 历史见本文件上一版。
> 引擎调研结论：Meilisearch 中文分词（jieba 普通 cut、拼音归一化同音误命中）弱于现有 jieba 搜索模式 + FTS5，Manticore/Infinity 分别是「要独立服务」「要 RAG 全家桶」时的备选；现阶段单消费者、千级文档，不上独立服务。

## 0. 一页纸

- **后端和界面全在 bh。** bos 不再有任何知识库代码：图标、文件管理器「加入知识库」、订阅表、推送 worker、hub client、服务票全删。
- **引擎留 SQLite FTS5 + jieba 搜索模式分词，内嵌在 bh 进程里。** 默认关键词模式使用 BM25，标题/小标题列加权。2026-10-21 起本地库可选智能检索（多语言 E5-small INT8 + sqlite-vec + BM25 排名融合），模型离线预置，无 reranker，见 [智能检索设计](specs/261021-kb-smart-retrieval/design.md)。引擎藏在 `store.py` 后面，将来要独立服务只换这一个文件。
- **解析以标准库为主（pdf 用 pypdf），切片按页/标题。** docx/pptx/xlsx 都是 zip+xml，标题层级保留；不上 markitdown（拖 36 个包）。无文字层的 PDF 页自动用本地 Poppler + Tesseract 中英文 OCR，详见 [OCR 设计](specs/261021-kb-pdf-ocr/design.md)。
- **bh 持有源文件。** 上传即归库所有，索引完不删。预览是 bh 自己的文件接口 + 预览页（pdf 跳页、文本高亮）。主流 KB（Dify / RAGFlow / NotebookLM）都是这个模式。
- **网盘弱同步：bh 拉 bos。** 文档带来源（手动上传 / bos 网盘路径）。「从网盘选择」「从网盘刷新」都用用户自己的 bo 令牌调 bos 文件接口，只在用户在场时发生。
- **ba 侧：`kb_search` 工具保留**（证据卡片、[n] 角标、@ 预检索都靠它）；新增 `blade kb` 命令组管增删改查，走 ba server 代理到 bh。
- **市场：private → pending → public。** 管理员（bo `is_admin`）审核上架/下架，用户「安装」后可在对话里用。删按人分享。
- **两个「订阅」撞名：** 市场的订阅 = 安装（做）；bos 的 `kb_subscriptions` = 目录同步（删）。

## 1. 角色与边界

| 角色 | 负责 | 不负责 |
|------|------|--------|
| bh | 库/文档/安装/审核的元数据、源文件存储、解析切片、FTS5 索引读写、检索 API、全部界面、代理 bos 文件接口 | 跑 LLM、流式答案 |
| bos | 提供已有的 `/api/v1/files/list|download`（认 bo Bearer，已验证） | 任何知识库逻辑 |
| ba | `kb_search` 工具 + @ 预检索 + 证据卡片；`blade kb` CLI + `/api/sessions/{id}/hub/kb:*` 代理 | 存任何知识库数据 |
| bo | 零改动 | |

## 2. 数据模型

元数据和 FTS5 索引留在 `kb.db`（单文件、WAL、单 writer，跟 v1 一样）；不迁主库——FTS5 只能在 SQLite 里，元数据跟索引同库同事务最省事。删 `kb_chunks_vec`、`kb_shares`，以及 `kb_sources` 的 bos 字段（root_path / bos_subscription_id / status / last_event_at）和 `kb_meta` 的 embedding 记录；`kb_sources` 表本身保留（见下）。

```
kb_collections   id, owner_user_id, name, description,
                 visibility ENUM(private, pending, public), reviewed_by, reviewed_at, reject_reason,
                 created_at, updated_at
kb_sources       每库一条内部 type='upload' 行，不对外暴露（kb_documents 的唯一键挂在它上，拆掉收益为零）
kb_documents     id, kb_id, source_id, path(库内展示路径), title, local_path(bh 本地源文件), mtime, size, content_hash,
                 source_type ENUM(upload, bos), source_path(bos 网盘路径)，mtime/size 对 bos 来源就是拉取时网盘上的值（刷新判变化用）,
                 status ENUM(pending, indexing, ready, failed, source_missing), error, chunk_count, updated_at
kb_installs      kb_id, user_id, created_at          -- 市场「安装」
kb_chunks        id, kb_id, doc_id, ord, text, tokens, title_tokens, heading_tokens, meta_json
schema_version   4；启动时只对 v1–v3（从未发布、只在 226/54 跑过 alpha 数据的版本）做破坏性重建；比当前更高的版本（回滚场景）拒绝启动而不是 drop，将来的升级走迁移
```

`kb_chunks` 一行 = 一页或一节，`kb_chunks_fts`（FTS5，content 表外置）列名必须与 content 表一致：`title_tokens, heading_tokens, tokens`，写入前 jieba `lcut_for_search` 预分词；`bm25(fts, 3.0, 2.0, 1.0)` 给标题、小标题加权。

## 3. 接口契约（`/api/kb`）

鉴权：全部用户 Bearer/session；管理员接口套 `require_admin`。**所有写路由（改库、删库、上传、from-bos、refresh、reindex、删文档、publish/unpublish）一律只允许主人**（`_require_edit`：owner 或无主库；auth 关时放行），public 只意味着别人能读、能搜、能安装，改不了。`install` 是对自己的安装记录操作，不需要主人。**不再有服务票入口**（`/events`、`/sources/by-subscription/*`、`require_service`、`content_url` 全删）。

可见 = 自己的 ∪ public ∪（admin：全部）。**默认检索范围 = 自己的 ∪ 已安装的**。

```
GET    /api/kb                              ?scope=default|mine|installed|market|all   default = mine+installed（ba @ 联想用这个）
POST   /api/kb                              {name, description?}
GET    /api/kb/{id}                         详情 + 文档统计 + 索引状态
PATCH  /api/kb/{id}                         {name?, description?}
DELETE /api/kb/{id}

POST   /api/kb/{id}/upload                  multipart，多文件，202
POST   /api/kb/{id}/documents/from-bos      {paths[]}  bh 用请求里的用户令牌拉 bos download 落盘并索引
GET    /api/kb/{id}/documents
DELETE /api/kb/{id}/documents/{doc_id}
POST   /api/kb/{id}/documents/{doc_id}/reindex
POST   /api/kb/{id}/documents/{doc_id}/refresh      source=bos 才有 → {status: queued|unchanged|source_missing}
POST   /api/kb/{id}/refresh                         全部 bos 来源刷新 → {queued, unchanged, source_missing, errors[]}
GET    /api/kb/{id}/documents/{doc_id}              单文档
GET    /api/kb/{id}/documents/{doc_id}/file         源文件字节（pdf inline，其余 attachment），鉴权=可见
GET    /api/kb/{id}/documents/{doc_id}/chunks?page= 切片文本（非 pdf 的预览展示 + 高亮用）

POST   /api/kb/search                       {q, top_k=8, kb_ids?[], filters?: {doc_ids?[], path_prefix?}}  见 3.1；filters 在候选 LIMIT 之前下推，与 v1 相同
POST   /api/kb/{id}/search

POST   /api/kb/{id}/publish                 主人申请公开 → pending
POST   /api/kb/{id}/unpublish               主人撤回 → private（已安装者失权）
POST   /api/kb/{id}/install  /  DELETE /api/kb/{id}/install

GET    /api/kb/admin/pending                管理员待审
POST   /api/kb/admin/{id}/approve  /  /reject {reason}  /  /takedown {reason}   （/admin/* 必须声明在 /{kb_id} 之前）
POST   /api/kb/admin/reindex-all            换分词或切片规则后全量重建

GET    /api/kb/bos/files?path=              代理 bos list（「从网盘选择」用，前端不跨域直连 bos）；未接入 bos 的环境 503
```

### 3.1 检索响应（ba 依赖，形状不变）

```
{ "took_ms": 42,
  "hits": [ { "chunk_id": 9182, "kb_id": 3, "kb_name": "季度报告库",
              "doc_id": 77, "title": "Q2 经营分析.pdf", "path": "报告/Q2 经营分析.pdf",
              "score": 0.83, "text": "……",
              "meta": {"page": 12, "heading": "3.2 成本结构"},
              "preview_url": "<bh>/kb/3/docs/77/preview?page=12" } ] }
```

`chunk_id` 仍是整数（`kb_chunks.id`），ba 侧契约不变。`score` 在关键词库中是 FTS5 bm25() 取负，包含智能库的搜索中为融合排名分。`mode` 字段接受但忽略，召回方式按各库设置。`rerank` 省略或为 `null` 时沿用各库的「语义重排」设置，显式传布尔值只覆盖本次查询（只对本地智能检索库生效，关键词占比 100% 时不执行）。`preview_url` 配了 bh 公开地址就有，指 bh 预览页。

## 4. 索引流水线

`upload`/`from-bos`/`refresh` → 写文件到 `kb_files_dir/<kb_id>/<uuid>_<name>`，`kb_documents(status=pending)` → 单 worker 队列：`claim`（pending→indexing，拿快照）→ 解析（pdf 按页 pypdf，无文字层的页回退本地 OCR；docx/pptx/xlsx/html 转 markdown 保留标题）→ 按页 / 按标题切 → 事务内 CAS 替换该 doc 的 chunks + fts 行（快照的 mtime/size/status 与当前行不一致，说明索引期间被 refresh/重传改回 pending，本次结果放弃，等下一轮拿新内容重做）→ `ready`。失败写 `error`，`failed`。`content_hash` 只记录不做跳过：`reindex` / `reindex-all` 本来就是源文件没变也要重建（换分词、换切片规则），跳过就等于没做。**手动上传同名文件永远覆盖**（`upsert_document(force=True)`，multipart 没有可信的 mtime）；mtime+size 去重只用于 bos 刷新，那两个值来自网盘的 stat。

**源文件生命周期**：文件只在文档行不再指向它时删——同名重传 / refresh 换了新文件时 `upsert_document` 删旧的（indexing 态的旧文件留给正在跑的 worker 收尾，它在 finally 里按「行是否还指向我」判断）；`DELETE` 文档和删库走 `_cleanup_local_paths`；删库后 `kb_files_dir/<kb_id>/` 空了就收掉目录。索引成功、失败都不删（失败的修好解析器可直接 reindex）。

超长一节按 1200 字硬切、带 60 字 overlap，与 ba 给模型看的单条上限（`_HIT_TEXT_LIMIT=1200`）对齐——切得比它长，命中落在被截掉的尾巴上时模型看不到命中的那段。

## 5. 界面（bh web）

- **我的库**：列表 / 详情（文档表：状态、来源、刷新/重建/删除；上传；从网盘选择；申请公开）。
- **市场**：public 库，安装/卸载。套 `RegistryMarketListPage` 的布局。
- **待审**（is_admin 才显示）：通过 / 驳回 / 下架。
- **预览页** `/kb/{id}/docs/{doc_id}/preview?page=&q=`：pdf 用浏览器自带阅读器（iframe + `#page=N`，零依赖）；其他类型按切片展示，`?page=` 定位、`?q=` 高亮。
- 删：分享名单编辑、bos 相关一切。

## 6. ba 侧

- `kb_search` 工具、@ 预检索、证据卡片、编号分配：不动。默认范围由 bh 决定（不传 `kb_ids` = 自己+已安装）。
- `blade kb` 命令组（Go，`builtin/clis/blade-cli/internal/cmd/kb.go`）：`list / create / add <files> / rm / refresh / search / publish`。照 `blade hub skill` 模式，打 ba server `/api/sessions/{id}/hub/kb:*`，server 用会话 registry token 代理到 bh。沙盒不需要新令牌。
- 老 `blade resource` 的 `knowledgebase` 类型（旧 resources 表）下掉。

## 7. 部署

- 不加任何新容器。bh 新配置：`BLADE_HUB_KB_FILES_DIR`（源文件目录，落 bh 数据卷；bh 的 Settings 统一 `BLADE_HUB_` 前缀）。删：`BLADE_HUB_EMBEDDING_*`、`BLADE_HUB_RERANK_*`、`BLADE_HUB_KB_UPLOAD_DIR`、`BLADE_HUB_KB_TRUSTED_SERVICE_CLIENTS`。`BLADE_HUB_KB_DB_PATH` 保留。
- bos 删：`KB_HUB_URL`、`KB_PUSH_*`、`KB_RECONCILE_*`；box-stack 里 bos 的 `KB_HUB_URL` 和知识库桌面图标一起删。
- 现有 226 / 54 的库数据直接丢，不迁移。54 不管；226 上开发，全部完成后整体上 220 带域名测。
- 版本全走 bh main，tag `v2610.0.0-beta.N`，release/2608 不碰。

## 8. PR 顺序

| # | 仓库 | 内容 | 依赖 |
|---|------|------|------|
| 0 | bh | 本文档 | #245 |
| 1 | bos | 删知识库耦合 + alembic drop | blade-os#200 |
| 2 | bs | 删 bos 的 `KB_HUB_URL` 与知识库桌面图标 | box-stack#17 |
| 3 | bh | stdlib 解析 + 按页/标题切片 + 保留源文件 | #246 |
| 4 | bh | 删向量：去 sqlite-vec/fastembed/rerank，纯 BM25 + 标题加权 | #247（叠 #246） |
| 5 | bh | 删服务票/events/sources/content_url；文件/切片接口 + 预览页 | #248（叠 #247） |
| 6 | bh | visibility 三态 + installs + 审核接口 + 市场/待审页 | #249（叠 #248） |
| 7 | bh | bos 来源：代理 list、from-bos、refresh | #250（叠 #249） |
| 8 | ba | `blade kb` 命令组 + 代理路由；下掉 resource knowledgebase | blade-agent（进行中） |

bh 的 #246 → #250 是一条链，按顺序合。

## 9. 已知天花板（ponytail）

- 单 worker 串行索引：够用到千级文档；慢了再拆多 worker（SQLite 单 writer，worker 只并行解析、串行写）。
- PDF OCR 支持无文字层页面的简体中文和英文；复杂版式和低清扫描仍可能识别有误，整份文件无可识别文字时标记 failed。已就绪的历史扫描件需手动重建索引。
- 网盘同步只在用户在场：源文件删了要等下次刷新才标 `source_missing`。
- 单进程写、索引在 bh 数据卷里：bh 拆多实例时索引不共享，到时换 Manticore，只动 store.py。
- 上架后主人改内容不重审：管理员随时可下架。
