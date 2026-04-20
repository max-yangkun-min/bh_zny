import type {
  SkillListResponse,
  SkillDetail,
  FileListResponse,
  FileContentResponse,
  SearchResponse,
  VersionListResponse,
  UploadResponse,
} from "./types";
import {
  buildApiUrl,
  fetchJSON as requestJSON,
  getAuthHeaders,
  getStoredAuthIdentity,
  getStoredAuthToken,
} from "./http";
const BASE = "/api";

// Simple in-memory cache with TTL (#21).
// Keyed by (URL, token-fingerprint) so cached personalized responses cannot
// leak across accounts when someone logs out / switches users in the same tab.
const cache = new Map<string, { data: unknown; ts: number }>();
const CACHE_TTL = 30_000; // 30 seconds

/** Cheap, stable-per-session identifier derived from the raw JWT; never sent
 *  over the wire. Collisions across different tokens would only result in a
 *  wrong cache hit, so we use the full token string as the key suffix. */
function tokenFingerprint(): string {
  return getStoredAuthToken() ?? getStoredAuthIdentity() ?? "anon";
}

/** Drop every cached response; meant for auth transitions (login / logout /
 *  token swap) so the next call always re-fetches fresh per-user data. */
export function clearClientCache(): void {
  cache.clear();
}

async function fetchJSON<T>(url: string, useCache = false): Promise<T> {
  const resolvedUrl = buildApiUrl(url);
  const cacheKey = `${resolvedUrl}::${tokenFingerprint()}`;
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

export function fetchSkills(): Promise<SkillListResponse> {
  return fetchJSON(`${BASE}/skills?limit=1000`, true);
}

// #12: Use backend search API
export function searchSkills(query: string, limit = 20, type?: string): Promise<SearchResponse> {
  const params = new URLSearchParams({
    q: query,
    limit: String(limit),
  });
  if (type !== undefined) {
    params.set("type", type);
  }
  return fetchJSON(`${BASE}/skills/search?${params.toString()}`);
}

export function fetchSkillDetail(org: string, name: string): Promise<SkillDetail> {
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}`,
    true
  );
}

export function fetchSkillFiles(org: string, name: string): Promise<FileListResponse> {
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/files`,
    true
  );
}

// #17: Encode each path segment individually
export function fetchFileContent(
  org: string,
  name: string,
  path: string
): Promise<FileContentResponse> {
  const encodedPath = path
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/files/${encodedPath}`
  );
}

// --- Version management APIs ---

export function fetchVersions(org: string, name: string): Promise<VersionListResponse> {
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/versions`
  );
}

export function fetchSkillVersion(org: string, name: string, version: string): Promise<SkillDetail> {
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/versions/${encodeURIComponent(version)}`
  );
}

export function fetchOrgs(): Promise<{ orgs: string[] }> {
  return fetchJSON(`${BASE}/skills/orgs`, true);
}

export async function uploadSkillVersion(
  org: string,
  name: string,
  version: string,
  file: File,
  changelog?: string,
  overwrite = false,
): Promise<UploadResponse> {
  const form = new FormData();
  form.append("file", file);
  form.append("changelog", changelog || "");
  const url = buildApiUrl(`${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/versions/${encodeURIComponent(version)}${overwrite ? "?overwrite=true" : ""}`);
  const res = await fetch(url, {
    method: "POST",
    credentials: "include",
    headers: getAuthHeaders(),
    body: form,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const detail = err.detail;
    if (typeof detail === "object" && detail !== null) {
      const skills = detail.similar_skills as { id: string; score: number }[];
      const list = skills?.map((s) => `${s.id}（相似度 ${(s.score * 100).toFixed(1)}%）`).join("、");
      throw new Error(`${detail.message}：${list}`);
    }
    throw new Error(detail || `Upload failed: ${res.status}`);
  }
  return res.json();
}

export async function downloadSkillZip(org: string, name: string): Promise<Blob> {
  const res = await fetch(
    buildApiUrl(`${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/download`),
    { credentials: "include" },
  );
  if (!res.ok) throw new Error("Download failed");
  return res.blob();
}

export async function setRelease(
  org: string,
  name: string,
  version: string
): Promise<{ message: string; release: string }> {
  const res = await fetch(
    buildApiUrl(`${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/release`),
    {
      method: "PUT",
      credentials: "include",
      headers: { "Content-Type": "application/json", ...getAuthHeaders() },
      body: JSON.stringify({ version }),
    }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const detail = err.detail;
    if (typeof detail === "object" && detail !== null) {
      const skills = detail.similar_skills as { id: string; score: number }[];
      const list = skills?.map((s) => `${s.id} (${s.score})`).join(", ");
      throw new Error(`${detail.message}: ${list}`);
    }
    throw new Error(detail || `Set release failed: ${res.status}`);
  }
  return res.json();
}

export async function deleteSkill(org: string, name: string): Promise<void> {
  const res = await fetch(
    buildApiUrl(`${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}`),
    {
      method: "DELETE",
      credentials: "include",
      headers: getAuthHeaders(),
    }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `Delete failed: ${res.status}`);
  }
  // Clear cached skill list so navigation shows updated results
  cache.clear();
}

// --- Org management APIs ---

export async function createOrg(name: string): Promise<{ name: string }> {
  const res = await fetch(buildApiUrl(`${BASE}/orgs`), {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify({ name }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `Create org failed: ${res.status}`);
  }
  cache.clear();
  return res.json();
}

export async function deleteOrg(name: string): Promise<void> {
  const res = await fetch(
    buildApiUrl(`${BASE}/orgs/${encodeURIComponent(name)}`),
    { method: "DELETE", credentials: "include", headers: getAuthHeaders() }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const detail = err.detail;
    if (typeof detail === "object" && detail !== null && detail.blocking_skills) {
      throw new Error(
        `${detail.message || "删除失败"}：${(detail.blocking_skills as string[]).join("、")}`
      );
    }
    throw new Error(typeof detail === "string" ? detail : `Delete org failed: ${res.status}`);
  }
  cache.clear();
}

// --- Fork API ---

export async function forkSkill(
  org: string,
  name: string,
  targetName: string,
): Promise<{ id: string; org: string; name: string }> {
  const res = await fetch(
    buildApiUrl(
      `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/fork`
    ),
    {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", ...getAuthHeaders() },
      body: JSON.stringify({ target_name: targetName }),
    }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `创建副本失败: ${res.status}`);
  }
  cache.clear();
  return res.json();
}
