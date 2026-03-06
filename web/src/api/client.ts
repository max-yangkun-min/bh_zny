import type {
  SkillListResponse,
  SkillDetail,
  FileListResponse,
  FileContentResponse,
  SearchResponse,
} from "./types";

const BASE = "";

// Simple in-memory cache with TTL (#21)
const cache = new Map<string, { data: unknown; ts: number }>();
const CACHE_TTL = 30_000; // 30 seconds

async function fetchJSON<T>(url: string, useCache = false): Promise<T> {
  if (useCache) {
    const cached = cache.get(url);
    if (cached && Date.now() - cached.ts < CACHE_TTL) {
      return cached.data as T;
    }
  }
  const res = await fetch(url);
  if (!res.ok) {
    throw new Error(`API error: ${res.status} ${res.statusText}`);
  }
  const data = await res.json();
  if (useCache) {
    cache.set(url, { data, ts: Date.now() });
  }
  return data;
}

export function fetchSkills(): Promise<SkillListResponse> {
  return fetchJSON(`${BASE}/skills`, true);
}

// #12: Use backend search API
export function searchSkills(query: string, limit = 20): Promise<SearchResponse> {
  return fetchJSON(
    `${BASE}/skills/search?q=${encodeURIComponent(query)}&limit=${limit}`
  );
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
