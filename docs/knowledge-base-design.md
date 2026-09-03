# Blade 知识库 v2 设计（bh 一家收口 · Meilisearch · blade kb CLI · 市场）

> 2026-09-03 定稿，替代 v1（FTS5+sqlite-vec+bge、bos 订阅推送、跳 bos 预览）。v1 的 git 历史见本文件上一版。

## 0. 一页纸

- **后端和界面全在 bh。** bos 不再有任何知识库代码：图标、文件管理器「加入知识库」、订阅表、推送 worker、hub client、服务票全删。
- **引擎 Meilisearch。** 一个 index 装所有库，`kb_id` 做 filter。纯文本检索，向量是 Meili 的 embedder 配置项，v1 不开。
- **解析 markitdown，切片按页/标题。** 不做 OCR。
- **bh 持有源文件。** 上传即归库所有，索引完不删。预览是 bh 自己的文件接口 + 预览页（pdf 跳页、文本高亮）。主流 KB（Dify / RAGFlow / NotebookLM）都是这个模式。
- **网盘弱同步：bh 拉 bos。** 文档带来源（手动上传 / bos 网盘路径）。「从网盘选择」「从网盘刷新」都用用户自己的 bo 令牌调 bos 文件接口，只在用户在场时发生。
- **ba 侧：`kb_search` 工具保留**（证据卡片、[n] 角标、@ 预检索都靠它）；新增 `blade kb` 命令组管增删改查，走 ba server 代理到 bh。
- **市场：private → pending → public。** 管理员（bo `is_admin`）审核上架/下架，用户「安装」后可在对话里用。删按人分享。
- **两个「订阅」撞名：** 市场的订阅 = 安装（做）；bos 的 `kb_subscriptions` = 目录同步（删）。

## 1. 角色与边界

| 角色 | 负责 | 不负责 |
|------|------|--------|
| bh | 库/文档/安装/审核的元数据、源文件存储、解析切片、Meili 读写、检索 API、全部界面、代理 bos 文件接口 | 跑 LLM、流式答案 |
| Meilisearch | 索引与检索 | 权限、归属、文件 |
| bos | 提供已有的 `/api/v1/files/list|download`（认 bo Bearer，已验证） | 任何知识库逻辑 |
| ba | `kb_search` 工具 + @ 预检索 + 证据卡片；`blade kb` CLI + `/api/sessions/{id}/hub/kb:*` 代理 | 存任何知识库数据 |
| bo | 零改动 | |

## 2. 数据模型

元数据进 bh 主库（SQLModel，跟 resources 同一 engine，PG/SQLite 都行）；`kb.db` 和 `kb_chunks` 表随 v1 一起删。

```
kb_collections   id, owner_user_id, name, description,
                 visibility ENUM(private, pending, public), reviewed_by, reviewed_at, reject_reason,
                 created_at, updated_at
kb_documents     id, kb_id, title, path(库内展示路径), file_path(bh 本地存储相对路径), mime, size, content_hash,
                 source_type ENUM(upload, bos), source_path(bos 网盘路径，source=bos 时), source_mtime, source_size,
                 status ENUM(pending, indexing, ready, failed, source_missing), error, page_count, created_at, updated_at
kb_installs      kb_id, user_id, created_at          -- 市场「安装」
```

Meili 单 index `kb_chunks`，文档 = 一页或一节：

```
{ id: "<doc_id>-<seq>", kb_id, doc_id, title, path, page, heading, text }
filterableAttributes: [kb_id, doc_id]   searchableAttributes: [title, heading, text]
```

## 3. 接口契约（`/api/kb`）

鉴权：全部用户 Bearer/session；管理员接口套 `require_admin`。**不再有服务票入口**（`/events`、`/sources/by-subscription/*`、`require_service`、`content_url` 全删）。

可见 = 自己的 ∪ public ∪（admin：全部）。**默认检索范围 = 自己的 ∪ 已安装的**。

```
GET    /api/kb                              ?scope=mine|installed|market   默认 mine+installed（ba @ 联想用这个）
POST   /api/kb                              {name, description?}
GET    /api/kb/{id}                         详情 + 文档统计 + 索引状态
PATCH  /api/kb/{id}                         {name?, description?}
DELETE /api/kb/{id}

POST   /api/kb/{id}/upload                  multipart，多文件，202
POST   /api/kb/{id}/documents/from-bos      {paths[]}  bh 用请求里的用户令牌拉 bos download 落盘并索引
GET    /api/kb/{id}/documents
DELETE /api/kb/{id}/documents/{doc_id}
POST   /api/kb/{id}/documents/{doc_id}/reindex
POST   /api/kb/{id}/documents/{doc_id}/refresh      source=bos 才有；重新 download，mtime+size 未变则跳过；404 → source_missing
POST   /api/kb/{id}/refresh                         全部 bos 来源刷新
GET    /api/kb/{id}/documents/{doc_id}/file         源文件字节（预览页用），鉴权=可见
GET    /api/kb/{id}/documents/{doc_id}/text?page=   转换后的文本（非 pdf 的预览高亮用）

POST   /api/kb/search                       {q, top_k=8, kb_ids?[]}  见 3.1
POST   /api/kb/{id}/search

POST   /api/kb/{id}/publish                 主人申请公开 → pending
POST   /api/kb/{id}/unpublish               主人撤回 → private（已安装者失权）
POST   /api/kb/{id}/install  /  DELETE /api/kb/{id}/install

GET    /api/kb/admin/pending                管理员待审
POST   /api/kb/admin/{id}/approve  /  /reject {reason}  /  /takedown
POST   /api/kb/admin/reindex-all            换分词/升 Meili 后全量重建

GET    /api/kb/bos/files?path=              代理 bos list（「从网盘选择」用，前端不跨域直连 bos）
```

### 3.1 检索响应（ba 依赖，形状不变）

```
{ "took_ms": 42,
  "hits": [ { "chunk_id": "77-12", "kb_id": 3, "kb_name": "季度报告库",
              "doc_id": 77, "title": "Q2 经营分析.pdf", "path": "报告/Q2 经营分析.pdf",
              "score": 0.83, "text": "……",
              "meta": {"page": 12, "heading": "3.2 成本结构"},
              "preview_url": "<bh>/kb/3/docs/77/preview?page=12" } ] }
```

`score` 用 Meili `showRankingScore`。`mode`/`rerank` 字段接受但忽略（ba 还在传）。`preview_url` 永远有，指 bh 预览页。

## 4. 索引流水线

`upload`/`from-bos`/`refresh` → 写文件到 `kb_files_dir/<kb_id>/<doc_id>.<ext>`，`kb_documents(status=pending)` → 单 worker 队列：markitdown 转 markdown → 按页（pdf）/ 按标题（其他）切 → `content_hash` 未变则跳过 → Meili `addDocuments`（先按 doc_id 删旧）→ `ready`。失败写 `error`，`failed`。

Meili 单字段约 65535 词以上不参与 proximity，超长一节再按 2000 字硬切一次。

## 5. 界面（bh web）

- **我的库**：列表 / 详情（文档表：状态、来源、刷新/重建/删除；上传；从网盘选择；申请公开）。
- **市场**：public 库，安装/卸载。套 `RegistryMarketListPage` 的布局。
- **待审**（is_admin 才显示）：通过 / 驳回 / 下架。
- **预览页** `/kb/{id}/docs/{doc_id}/preview?page=`：pdf 用 pdf.js 跳页；其他类型展示转换文本，按 `?q=` 高亮。
- 删：分享名单编辑、bos 相关一切。

## 6. ba 侧

- `kb_search` 工具、@ 预检索、证据卡片、编号分配：不动。默认范围由 bh 决定（不传 `kb_ids` = 自己+已安装）。
- `blade kb` 命令组（Go，`builtin/clis/blade-cli/internal/cmd/kb.go`）：`list / create / add <files> / rm / refresh / search / publish`。照 `blade hub skill` 模式，打 ba server `/api/sessions/{id}/hub/kb:*`，server 用会话 registry token 代理到 bh。沙盒不需要新令牌。
- 老 `blade resource` 的 `knowledgebase` 类型（旧 resources 表）下掉。

## 7. 部署

- blade-stack（226）/ box-stack：加 `meilisearch` 服务，钉版本，`MEILI_MASTER_KEY` 走现有密钥下发，数据卷 `meili_data`，镜像进 nexus。
- bh 新配置：`MEILI_URL`、`MEILI_MASTER_KEY`、`KB_FILES_DIR`。删：`KB_DB_PATH`、`EMBEDDING_*`、`KB_UPLOAD_DIR`。
- bos 删：`KB_HUB_URL`、`KB_PUSH_*`、`KB_RECONCILE_*`。
- 现有 226 / 54 的库数据直接丢，不迁移。54 不管；226 上开发，全部完成后整体上 220 带域名测。
- 版本全走 bh main，tag `v2610.0.0-beta.N`，release/2608 不碰。

## 8. PR 顺序

| # | 仓库 | 内容 | 依赖 |
|---|------|------|------|
| 0 | bh | 本文档 | |
| 1 | bos | 删知识库耦合 + alembic drop | |
| 2 | bs / blade-stack | Meili 进 compose | |
| 3 | bh | markitdown + 按页/标题切片 + 保留源文件 | 0 |
| 4 | bh | store 重写：元数据 SQLModel 进主库，chunks 进 Meili；删 FTS5/sqlite-vec/fastembed | 2, 3 |
| 5 | bh | 删服务票/events/sources/content_url；文件接口 + 预览页 | 3 |
| 6 | bh | visibility 三态 + installs + 审核接口 + 市场/待审页 | 5 |
| 7 | bh | bos 来源：代理 list、from-bos、refresh | 5 |
| 8 | ba | `blade kb` 命令组 + 代理路由；下掉 resource knowledgebase | 6, 7 |

3 / 4 / 5 之间：4 和 5 并行。

## 9. 已知天花板（ponytail）

- 单 worker 串行索引：够用到千级文档；慢了再拆多 worker，Meili 侧本来就并发安全。
- 无 OCR：扫描件索引为空，文档状态照样 ready，界面提示「无可检索文本」。
- 网盘同步只在用户在场：源文件删了要等下次刷新才标 `source_missing`。
- Meili 排序是规则链不是 BM25：命中够用，不追求可调分。
- 上架后主人改内容不重审：管理员随时可下架。
