// 知识库（/api/kb）客户端——契约见 docs/knowledge-base-design.md §3。
import { buildApiUrl, fetchJSON, notifyUnauthorized } from "./http";

const BASE = "/api/kb";

export interface KbCollection {
  id: number;
  name: string;
  description: string;
  visibility: "private" | "shared" | "public";
  owner_user_id: string | null;
  doc_count: number;
  ready_count: number;
  embedding_model: string;
  created_at: string;
  updated_at: string;
}

export interface KbSource {
  id: number;
  kb_id: number;
  type: "bos_file" | "upload";
  root_path: string;
  bos_subscription_id: string;
  status: string;
  doc_count: number;
  last_event_at: string | null;
  created_at: string;
}

export interface KbDocument {
  id: number;
  kb_id: number;
  source_id: number;
  path: string;
  title: string;
  mtime: number;
  size: number;
  status: "pending" | "indexing" | "ready" | "failed";
  error: string;
  chunk_count: number;
  updated_at: string;
}

export interface KbDetail extends KbCollection {
  sources: KbSource[];
  status: Record<string, number>;
  shares: string[];
}

export interface KbHit {
  chunk_id: number;
  kb_id: number;
  kb_name: string;
  doc_id: number;
  title: string;
  path: string;
  score: number;
  bm25: number | null;
  vector: number | null;
  rerank: number | null;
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

export const listKbs = () => fetchJSON<KbCollection[]>(BASE);
export const createKb = (body: { name: string; description?: string; visibility?: string }) =>
  fetchJSON<KbCollection>(BASE, json(body));
export const getKb = (id: number) => fetchJSON<KbDetail>(`${BASE}/${id}`);
export const updateKb = (id: number, body: Partial<Pick<KbCollection, "name" | "description" | "visibility">>) =>
  fetchJSON<KbCollection>(`${BASE}/${id}`, { ...json(body), method: "PATCH" });
export const deleteKb = (id: number) => fetchJSON<void>(`${BASE}/${id}`, { method: "DELETE" });
export const listKbDocuments = (id: number) => fetchJSON<KbDocument[]>(`${BASE}/${id}/documents`);
export const deleteKbDocument = (id: number, docId: number) =>
  fetchJSON<void>(`${BASE}/${id}/documents/${docId}`, { method: "DELETE" });
export const reindexKbDocument = (id: number, docId: number) =>
  fetchJSON<{ ok: boolean }>(`${BASE}/${id}/documents/${docId}/reindex`, { method: "POST" });
export const deleteKbSource = (id: number, sourceId: number) =>
  fetchJSON<void>(`${BASE}/${id}/sources/${sourceId}`, { method: "DELETE" });
export const addKbShares = (id: number, recipientUserIds: string[]) =>
  fetchJSON<void>(`${BASE}/${id}/shares`, json({ recipient_user_ids: recipientUserIds }));
export const removeKbShare = (id: number, uid: string) =>
  fetchJSON<void>(`${BASE}/${id}/shares/${encodeURIComponent(uid)}`, { method: "DELETE" });
export const searchKb = (id: number, q: string, topK = 8) =>
  fetchJSON<KbSearchOut>(`${BASE}/${id}/search`, json({ q, top_k: topK }));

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
