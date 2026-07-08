// 软件工厂模板 API（只读）——list / detail / files / file-content / download。
// 后端路由 /api/software-factory（见 blade_hub/software_factory/router.py），字段对齐
// manifest.json。所有请求同源 /api，cookie 鉴权由 http.ts 统一处理。

import { buildApiUrl, fetchJSON, notifyUnauthorized } from "./http";
import type { FileContentResponse, FileListResponse } from "./types";

const BASE = "/api/software-factory";

// ---- 与后端 schema 对齐的类型 ----
export interface TemplateCategory {
  id: string;
  label: string;
}
export interface TemplateBadge {
  text?: string | null;
  color?: string | null;
}
export interface TemplateMeta {
  stack: string[];
  fit: string[];
  tags: string[];
  difficulty?: string | null;
  estimated_minutes?: number | null;
  author?: string | null;
  updated_at?: string | null;
}
export interface TemplateSummary {
  schema_version: string;
  id: string;
  slug: string;
  title: string;
  summary: string;
  category: TemplateCategory;
  badge?: TemplateBadge | null;
  meta: TemplateMeta;
  cover?: string | null; // 封面图包内相对路径，仅当文件存在时后端才返回
  order: number;
}
export interface TemplateListResponse {
  templates: TemplateSummary[];
  total: number;
  offset: number;
  limit?: number | null;
}
export interface DemoVideo {
  path?: string | null;
  mime_type?: string | null;
  duration_seconds?: number | null;
  poster?: string | null;
  title?: string | null;
  description?: string | null;
}
export interface Screenshot {
  path?: string | null;
  title?: string | null;
}
export interface TemplateMedia {
  cover?: { path?: string | null; alt?: string | null } | null;
  demo_video?: DemoVideo | null;
  screenshots: Screenshot[];
}
export interface UsageStep {
  step: number;
  title: string;
  description?: string | null;
}
export interface TemplateAgent {
  key?: string | null;
  name: string;
  role?: string | null;
  description?: string | null;
  default: boolean;
}
export interface TemplateOutput {
  type?: string | null;
  name: string;
  description?: string | null;
}
export interface TemplateDetail extends TemplateSummary {
  description: string;
  media: TemplateMedia;
  included: string[];
  usage_steps: UsageStep[];
  creation?: Record<string, unknown> | null;
  capabilities: string[];
  agents: TemplateAgent[];
  outputs: TemplateOutput[];
}

// ---- 30s 内存缓存（对标 solutionClient，减少列表/详情来回抖动） ----
const cache = new Map<string, { data: unknown; ts: number }>();
const TTL = 30_000;
async function cachedGet<T>(url: string): Promise<T> {
  const key = buildApiUrl(url);
  const hit = cache.get(key);
  if (hit && Date.now() - hit.ts < TTL) return hit.data as T;
  const data = await fetchJSON<T>(url);
  cache.set(key, { data, ts: Date.now() });
  return data;
}

// ---- 只读接口 ----
export function fetchTemplates(): Promise<TemplateListResponse> {
  return cachedGet(`${BASE}?limit=1000`);
}
export function fetchTemplateDetail(slug: string): Promise<TemplateDetail> {
  return cachedGet(`${BASE}/${encodeURIComponent(slug)}`);
}
export function fetchTemplateFiles(slug: string): Promise<FileListResponse> {
  return cachedGet(`${BASE}/${encodeURIComponent(slug)}/files`);
}
export function fetchTemplateFile(slug: string, path: string): Promise<FileContentResponse> {
  const encoded = path.split("/").map(encodeURIComponent).join("/");
  return fetchJSON(`${BASE}/${encodeURIComponent(slug)}/files/${encoded}`);
}
// 封面 / 截图 / 视频等素材的直链（同源 /api，无需鉴权），供 <img>/<video> 直接引用。
export function mediaUrl(slug: string, path: string): string {
  const encoded = path.split("/").map(encodeURIComponent).join("/");
  return buildApiUrl(`${BASE}/${encodeURIComponent(slug)}/media/${encoded}`);
}
export async function downloadTemplateZip(slug: string): Promise<Blob> {
  const res = await fetch(buildApiUrl(`${BASE}/${encodeURIComponent(slug)}/download`), {
    credentials: "include",
  });
  if (!res.ok) {
    notifyUnauthorized(res.status);
    throw new Error("下载失败");
  }
  return res.blob();
}
