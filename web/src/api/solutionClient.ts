import type {
  SolutionListResponse,
  SolutionDetail,
  SolutionUploadResponse,
  SolutionOrgListResponse,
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
