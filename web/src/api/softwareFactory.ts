// 软件工厂模板 API。后端见 blade_hub/software_factory/router.py，字段对齐 manifest.json。
// 所有请求同源 /api，cookie 鉴权由 http.ts 统一处理。
//
// 模板 id 是 `<owner>/<slug>` 两段（与 skill 同形）；本模块所有函数都收整个 id，
// 内部逐段 encode 后拼 URL——整体 encode 会把斜杠变成 %2F，后端认不出来。
//
// 没有分享接口：模板「给别人用」走组织（上传时选归属）。

import { buildApiUrl, fetchJSON, notifyUnauthorized } from "./http";
import type { FileContentResponse, FileListResponse, UploadResponse } from "./types";

const BASE = "/api/software-factory";

function encId(id: string): string {
  return id.split("/").map(encodeURIComponent).join("/");
}

// ---- 与后端 manifest.py 对齐的类型 ----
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
  id: string; // `<owner>/<slug>`
  owner: string;
  slug: string;
  is_mine: boolean;
  /** 能不能管理（删除）——后端按「登录且有 PAT 且对仓库有 admin 权」算，前端只用来决定显不显示入口 */
  can_admin: boolean;
  title: string;
  summary: string;
  category: TemplateCategory;
  badge?: TemplateBadge | null;
  meta: TemplateMeta;
  cover?: string | null; // 包内相对路径，仅当文件真实存在时后端才返回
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

/** 登录/登出时必须调——模板列表因人而异，缓存留着会把上一个身份的内容漏给下一个。 */
export function clearTemplateCache(): void {
  cache.clear();
}

async function cachedGet<T>(url: string): Promise<T> {
  const key = buildApiUrl(url);
  const hit = cache.get(key);
  if (hit && Date.now() - hit.ts < TTL) return hit.data as T;
  const data = await fetchJSON<T>(url);
  cache.set(key, { data, ts: Date.now() });
  return data;
}

async function mutate(url: string, init: RequestInit, failMsg: string): Promise<Response> {
  const res = await fetch(buildApiUrl(url), { credentials: "include", ...init });
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `${failMsg}: ${res.status}`);
  }
  cache.clear();
  return res;
}

// ---- 读 ----
/** 服务端每页上限（后端 `limit` 的 le）。请求超过这个数会被 FastAPI 直接 422。 */
export const TEMPLATE_PAGE_SIZE = 200;

/** 取一页模板。
 *
 * 只取一页、由用户点「加载更多」推进，不在进页面时自动把所有页拉完：服务端每一条摘要
 * 都要回源读 manifest + 文件树，自动拉全等于把「单次请求的工作量上限」拆成 N 次请求绕
 * 过去，进一次页面仍可能打出上千次 Gitea 调用、并反复冲掉 64 条的服务端缓存。
 *
 * 调用方翻页时**按 offset 推进，不要拿累计条数判停**：`total` 数的是候选仓库数，
 * manifest 缺失/不合格的会被服务端静默跳过，某页真实条数可能少于 TEMPLATE_PAGE_SIZE。
 */
export function fetchTemplates(offset = 0): Promise<TemplateListResponse> {
  return cachedGet(`${BASE}?offset=${offset}&limit=${TEMPLATE_PAGE_SIZE}`);
}
export function fetchTemplateDetail(id: string): Promise<TemplateDetail> {
  return cachedGet(`${BASE}/${encId(id)}`);
}
export function fetchTemplateFiles(id: string): Promise<FileListResponse> {
  return cachedGet(`${BASE}/${encId(id)}/files`);
}
export function fetchTemplateFile(id: string, path: string): Promise<FileContentResponse> {
  return fetchJSON(`${BASE}/${encId(id)}/files/${encId(path)}`);
}
/** 素材直链（同源 /api，cookie 随请求带上），供 <img>/<video> 直接引用。 */
export function mediaUrl(id: string, path: string): string {
  return buildApiUrl(`${BASE}/${encId(id)}/media/${encId(path)}`);
}
export async function downloadTemplateZip(id: string): Promise<Blob> {
  const res = await fetch(buildApiUrl(`${BASE}/${encId(id)}/download`), {
    credentials: "include",
  });
  if (!res.ok) {
    notifyUnauthorized(res.status);
    throw new Error("下载失败");
  }
  return res.blob();
}

// ---- 写 ----
/** 上传模板 zip（根目录须有 manifest.json）。org 空 = 传到个人空间。 */
export async function createTemplate(file: File, org = ""): Promise<UploadResponse> {
  const form = new FormData();
  if (org) form.append("org", org);
  form.append("file", file);
  const res = await mutate(BASE, { method: "POST", body: form }, "上传失败");
  return res.json();
}

export async function deleteTemplate(id: string): Promise<void> {
  await mutate(`${BASE}/${encId(id)}`, { method: "DELETE" }, "删除失败");
}
