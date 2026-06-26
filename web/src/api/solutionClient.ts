import type {
  SolutionListResponse,
  SolutionDetail,
  SolutionUploadResponse,
  SolutionOrgListResponse,
  SolutionDeploymentStatus,
} from "./solutionTypes";
import type { FileListResponse, FileContentResponse } from "./types";
import {
  buildApiUrl,
  fetchJSON as requestJSON,
  notifyUnauthorized,
} from "./http";

const BASE = "/api";

const cache = new Map<string, { data: unknown; ts: number }>();
const CACHE_TTL = 30_000;

export function clearSolutionCache(): void {
  cache.clear();
}

async function fetchJSON<T>(url: string, useCache = false): Promise<T> {
  const cacheKey = buildApiUrl(url);
  if (useCache) {
    const cached = cache.get(cacheKey);
    if (cached && Date.now() - cached.ts < CACHE_TTL) {
      return cached.data as T;
    }
  }
  const data = await requestJSON<T>(url);
  if (useCache) {
    cache.set(cacheKey, { data, ts: Date.now() });
  }
  return data;
}

export function fetchSolutions(): Promise<SolutionListResponse> {
  return fetchJSON(`${BASE}/solutions?limit=1000`, true);
}

export function fetchSolutionOrgs(): Promise<SolutionOrgListResponse> {
  return fetchJSON(`${BASE}/solutions/orgs`, true);
}

/** 集成信息:blade-os 浏览器可达地址(「上传镜像」跳转用)。未配则 blade_os_url=null。 */
export function fetchSolutionIntegrations(): Promise<{ blade_os_url: string | null }> {
  return fetchJSON(`${BASE}/solutions/integrations`, true);
}

export function fetchSolutionDetail(org: string, name: string): Promise<SolutionDetail> {
  return fetchJSON(
    `${BASE}/solutions/${encodeURIComponent(org)}/${encodeURIComponent(name)}`,
    true,
  );
}

export function fetchSolutionFiles(org: string, name: string): Promise<FileListResponse> {
  return fetchJSON(
    `${BASE}/solutions/${encodeURIComponent(org)}/${encodeURIComponent(name)}/files`,
    true,
  );
}

export function fetchSolutionFile(org: string, name: string, path: string): Promise<FileContentResponse> {
  const encoded = path.split("/").map(encodeURIComponent).join("/");
  return fetchJSON(
    `${BASE}/solutions/${encodeURIComponent(org)}/${encodeURIComponent(name)}/files/${encoded}`,
  );
}

export async function uploadSolution(
  org: string,
  name: string,
  file: File,
  overwrite = false,
): Promise<SolutionUploadResponse> {
  const form = new FormData();
  form.append("file", file);
  const url = buildApiUrl(
    `${BASE}/solutions/${encodeURIComponent(org)}/${encodeURIComponent(name)}${overwrite ? "?overwrite=true" : ""}`,
  );
  const res = await fetch(url, {
    method: "POST",
    credentials: "include",
    body: form,
  });
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `Upload failed: ${res.status}`);
  }
  cache.clear();
  return res.json();
}

export async function deleteSolution(org: string, name: string): Promise<void> {
  const res = await fetch(
    buildApiUrl(`${BASE}/solutions/${encodeURIComponent(org)}/${encodeURIComponent(name)}`),
    { method: "DELETE", credentials: "include" },
  );
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `Delete failed: ${res.status}`);
  }
  cache.clear();
}

// ---------------------------------------------------------------------------
// 部署(上线/下线)—— 后端转调 blade-os
// ---------------------------------------------------------------------------

const solPath = (org: string, name: string) =>
  `${BASE}/solutions/${encodeURIComponent(org)}/${encodeURIComponent(name)}`;

async function mutate<T>(url: string, method: string): Promise<T> {
  const res = await fetch(buildApiUrl(url), { method, credentials: "include" });
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `${method} ${url} 失败: ${res.status}`);
  }
  cache.clear();
  if (res.status === 204) return undefined as T;
  return res.json().catch(() => undefined as T);
}

/** 上线:触发 blade-os 部署。返回当前管理态。 */
export function deploySolution(org: string, name: string): Promise<SolutionDeploymentStatus> {
  return mutate(`${solPath(org, name)}/deploy`, "POST");
}

/** 查实时部署状态(轮询用)。 */
export function fetchSolutionDeployment(org: string, name: string): Promise<SolutionDeploymentStatus> {
  return fetchJSON(`${solPath(org, name)}/deployment`);
}

/** 下线/拆除。 */
export function teardownSolutionDeployment(org: string, name: string): Promise<void> {
  return mutate(`${solPath(org, name)}/deployment`, "DELETE");
}

/** logo 图片 URL(后端 /logo 接口);前端 <img src> 直接用。 */
export function solutionLogoUrl(org: string, name: string): string {
  return buildApiUrl(`${solPath(org, name)}/logo`);
}

/** 安装(收藏)。 */
export function installSolution(org: string, name: string): Promise<void> {
  return mutate(`${BASE}/me/solutions/${encodeURIComponent(org)}/${encodeURIComponent(name)}/install`, "POST");
}

/** 卸载(取消收藏)。 */
export function uninstallSolution(org: string, name: string): Promise<void> {
  return mutate(`${BASE}/me/solutions/${encodeURIComponent(org)}/${encodeURIComponent(name)}/install`, "DELETE");
}

export async function downloadSolutionZip(org: string, name: string): Promise<Blob> {
  const res = await fetch(
    buildApiUrl(`${BASE}/solutions/${encodeURIComponent(org)}/${encodeURIComponent(name)}/download`),
    { credentials: "include" },
  );
  if (!res.ok) {
    notifyUnauthorized(res.status);
    throw new Error("Download failed");
  }
  return res.blob();
}
