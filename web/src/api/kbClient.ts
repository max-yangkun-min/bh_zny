// 知识库（/api/kb）客户端——契约见 docs/knowledge-base-design.md §3。
import { buildApiUrl, fetchJSON, notifyUnauthorized } from "./http";

const BASE = "/api/kb";

export interface KbCollection {
  id: number;
  name: string;
  description: string;
  visibility: "private" | "pending" | "public";
  owner_user_id: string | null;
  owner_name: string | null;
  installed: boolean;
  reviewed_at: string | null;
  reject_reason: string;
  auto_search: boolean;
  agent_hint: string;
  retrieval_mode: "keyword" | "smart";
  keyword_weight_percent: number | null;
  semantic_rerank: boolean;
  chunk_mode: "section" | "fixed";
  user_dict: string | null; // 列表接口不带，详情才有
  engine: string; // local = 内嵌；其余是外部平台引擎名（weknora…）
  platform_id: number | null;
  platform_name: string | null;
  doc_count: number;
  ready_count: number;
  created_at: string;
  updated_at: string;
}

export interface KbDocument {
  id: number;
  kb_id: number;
  reindexable: boolean;
  source_type: "upload" | "bos";
  source_path: string;
  path: string;
  title: string;
  mtime: number;
  size: number;
  status: "pending" | "indexing" | "ready" | "failed" | "source_missing";
  error: string;
  chunk_count: number;
  index_stage: string;
  processed_pages: number;
  total_pages: number;
  updated_at: string;
}

export interface KbDetail extends KbCollection {
  status: Record<string, number>;
  supported_ext: string[]; // 这个库能收的扩展名（外部库按引擎能力表）
}

export type KbScope = "default" | "mine" | "installed" | "market" | "all";

export interface KbHit {
  chunk_id: number | string; // 外部引擎是 "<engine>:<external_doc_id>:<chunk>"
  kb_id: number;
  kb_name: string;
  doc_id: number;
  title: string;
  path: string;
  score: number;
  bm25: number | null;
  text: string;
  meta: { page?: number; heading?: string };
  preview_url: string | null;
}

export interface KbSearchOut {
  took_ms: number;
  hits: KbHit[];
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const listKbs = (scope: KbScope = "default") => fetchJSON<KbCollection[]>(`${BASE}?scope=${scope}`);
export type KbSettings = Pick<KbCollection, "name" | "description" | "auto_search" | "agent_hint" | "chunk_mode" | "user_dict" | "retrieval_mode" | "keyword_weight_percent" | "semantic_rerank">;
/** 建库多一个 platform_id：给了就是外部库，bh 用平台公用 key 替用户在平台上建库 */
export const createKb = (body: Partial<KbSettings> & Pick<KbSettings, "name"> & { platform_id?: number | null }) =>
  fetchJSON<KbCollection>(BASE, json(body));
export const getKb = (id: number) => fetchJSON<KbDetail>(`${BASE}/${id}`);
export const updateKb = (id: number, body: Partial<KbSettings>) =>
  fetchJSON<KbCollection>(`${BASE}/${id}`, { ...json(body), method: "PATCH" });
export const deleteKb = (id: number) => fetchJSON<void>(`${BASE}/${id}`, { method: "DELETE" });
// 后端默认 limit=200，不传分页参数就永远只看得到前 200 份——超出的文档在 UI 上
// 既列不出来，也就够不着它们的失败原因/重建索引/删除入口。
export const listKbDocuments = (id: number, opts?: { limit?: number; offset?: number; status?: KbDocument["status"] }) => {
  const q = new URLSearchParams();
  if (opts?.limit !== undefined) q.set("limit", String(opts.limit));
  if (opts?.offset !== undefined) q.set("offset", String(opts.offset));
  if (opts?.status) q.set("status", opts.status);
  const qs = q.toString();
  return fetchJSON<KbDocument[]>(`${BASE}/${id}/documents${qs ? `?${qs}` : ""}`);
};

const DOC_PAGE = 200;
const DOC_MAX_PAGES = 25;
/**
 * 文档列表在前端的**有意上限**：25 页 x 200 = 5000 份，不是疏漏。
 *
 * 这个页面把文档渲染成一张普通表格（没有虚拟滚动），一次性塞进上万行会把浏览器拖死；
 * 而且全量拉取要发几十个串行请求。超过这个数的库要真正可用，需要的是虚拟滚动或
 * 服务端按状态/路径筛选，而不是把上限调大——调大只是把卡顿推到更后面。见 issue。
 *
 * **超出时用户看到什么**：状态计数条（ready/pending/indexing/failed）取自详情接口，
 * 是对**全量**文档统计的，所以总数始终如实显示；表格下方另有一行明确的截断提示，
 * 说明只列出了前 5000 份。也就是说数字不会骗人，且"没列全"这件事是写出来的、
 * 不用用户自己数行数。
 */
export const DOC_LIST_CAP = DOC_PAGE * DOC_MAX_PAGES;

/** 逐页拉完整个文档列表（至多 DOC_LIST_CAP 份）。翻页终止条件用"这一页不满"，不依赖响应头。 */
export async function listAllKbDocuments(id: number): Promise<KbDocument[]> {
  const all: KbDocument[] = [];
  for (let page = 0; page < DOC_MAX_PAGES; page++) {
    const batch = await listKbDocuments(id, { limit: DOC_PAGE, offset: page * DOC_PAGE });
    all.push(...batch);
    if (batch.length < DOC_PAGE) break;
  }
  return all;
}
export const deleteKbDocument = (id: number, docId: number) =>
  fetchJSON<void>(`${BASE}/${id}/documents/${docId}`, { method: "DELETE" });
export const reindexKbDocument = (id: number, docId: number) =>
  fetchJSON<{ ok: boolean }>(`${BASE}/${id}/documents/${docId}/reindex`, { method: "POST" });
// 市场：主人申请公开 / 撤回；别人安装 / 卸载；管理员审核
export const publishKb = (id: number) => fetchJSON<void>(`${BASE}/${id}/publish`, { method: "POST" });
export const unpublishKb = (id: number) => fetchJSON<void>(`${BASE}/${id}/unpublish`, { method: "POST" });
export const installKb = (id: number) => fetchJSON<void>(`${BASE}/${id}/install`, { method: "POST" });
export const uninstallKb = (id: number) => fetchJSON<void>(`${BASE}/${id}/install`, { method: "DELETE" });
export const adminListPendingKbs = () => fetchJSON<KbCollection[]>(`${BASE}/admin/pending`);
export const adminApproveKb = (id: number) => fetchJSON<void>(`${BASE}/admin/${id}/approve`, { method: "POST" });
export const adminRejectKb = (id: number, reason: string) => fetchJSON<void>(`${BASE}/admin/${id}/reject`, json({ reason }));
export const adminTakedownKb = (id: number, reason: string) => fetchJSON<void>(`${BASE}/admin/${id}/takedown`, json({ reason }));
export const searchKb = (id: number, q: string, topK = 8, rerank?: boolean) =>
  fetchJSON<KbSearchOut>(`${BASE}/${id}/search`, json({ q, top_k: topK, rerank }));

export async function uploadKbFiles(id: number, files: File[]): Promise<KbDocument[]> {
  const form = new FormData();
  for (const f of files) form.append("files", f);
  const res = await fetch(buildApiUrl(`${BASE}/${id}/upload`), {
    method: "POST",
    credentials: "include",
    body: form,
  });
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `上传失败: ${res.status}`);
  }
  return res.json();
}

export interface KbChunk {
  id: number;
  ord: number;
  text: string;
  meta: { page?: number; heading?: string };
}

export const getKbDocument = (id: number, docId: number) =>
  fetchJSON<KbDocument>(`${BASE}/${id}/documents/${docId}`);
export const CHUNK_PAGE = 200;
/** 切片分页拉：后端强制分页（大文本文件能切出几万块），总数在 X-Total-Count。 */
export async function listKbDocumentChunks(
  id: number, docId: number, opts?: { page?: number; limit?: number; offset?: number },
): Promise<{ items: KbChunk[]; total: number }> {
  const q = new URLSearchParams();
  if (opts?.page) q.set("page", String(opts.page));
  q.set("limit", String(opts?.limit ?? CHUNK_PAGE));
  q.set("offset", String(opts?.offset ?? 0));
  const res = await fetch(buildApiUrl(`${BASE}/${id}/documents/${docId}/chunks?${q}`), { credentials: "include" });
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `读取切片失败: ${res.status}`);
  }
  return { items: await res.json(), total: Number(res.headers.get("X-Total-Count") ?? 0) };
}
/** 源文件地址（pdf 内联给 iframe / 其他类型下载）。同源带 cookie，不用签名。 */
export const kbDocumentFileUrl = (id: number, docId: number) => buildApiUrl(`${BASE}/${id}/documents/${docId}/file`);

// 网盘弱同步：bh 用用户自己的令牌拉 Blade OS 网盘，只在用户点的时候发生
export interface BosFileItem {
  name: string;
  path: string;
  is_dir: boolean;
  size: number | null;
  modified: number;
}
export const listBosFiles = (path: string) =>
  fetchJSON<{ path: string; items: BosFileItem[] }>(`${BASE}/bos/files?path=${encodeURIComponent(path)}`);
export const addKbDocumentsFromBos = (id: number, paths: string[]) =>
  fetchJSON<{ documents: KbDocument[]; errors: { path: string; error: string }[] }>(`${BASE}/${id}/documents/from-bos`, json({ paths }));
export const refreshKbDocument = (id: number, docId: number) =>
  fetchJSON<{ status: "queued" | "unchanged" | "source_missing" }>(`${BASE}/${id}/documents/${docId}/refresh`, { method: "POST" });
export const refreshKb = (id: number) =>
  fetchJSON<{ queued: number; unchanged: number; source_missing: number; skipped: number; errors: { path: string; error: string }[] }>(`${BASE}/${id}/refresh`, { method: "POST" });

// ---------------------------------------------------------------- 外部平台
/** 普通用户可见：只有探测通过的平台，不带配置 */
export interface KbPlatformPublic {
  id: number;
  engine: string;
  name: string;
}
export interface KbPlatform extends KbPlatformPublic {
  config: Record<string, unknown>; // 密钥已脱敏成 "***"；探测后附带 probe_* 字段
  probe_ok: boolean;
  probe_version: string;
  probe_error: string;
  probed_at: string | null;
  kb_count: number;
  created_by: string;
  created_at: string;
  updated_at: string;
}
export interface KbEngine {
  name: string;
  min_version: string;
  max_file_mb: number;
  supported_ext: string[];
}
export const listKbPlatforms = () => fetchJSON<KbPlatformPublic[]>(`${BASE}/platforms`);
export const adminListKbEngines = () => fetchJSON<KbEngine[]>(`${BASE}/engines`);
export const adminListKbPlatforms = () => fetchJSON<KbPlatform[]>(`${BASE}/admin/platforms`);
export const adminCreateKbPlatform = (body: { engine: string; name: string; config: Record<string, unknown> }) =>
  fetchJSON<KbPlatform>(`${BASE}/admin/platforms`, json(body));
export const adminUpdateKbPlatform = (id: number, body: { name?: string; config?: Record<string, unknown> }) =>
  fetchJSON<KbPlatform>(`${BASE}/admin/platforms/${id}`, { ...json(body), method: "PATCH" });
export const adminDeleteKbPlatform = (id: number) => fetchJSON<void>(`${BASE}/admin/platforms/${id}`, { method: "DELETE" });
export const adminProbeKbPlatform = (id: number) => fetchJSON<KbPlatform>(`${BASE}/admin/platforms/${id}/probe`, { method: "POST" });
