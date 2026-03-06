import type {
  SkillListResponse,
  SkillDetail,
  FileListResponse,
  FileContentResponse,
} from "./types";

const BASE = "";

async function fetchJSON<T>(url: string): Promise<T> {
  const res = await fetch(url);
  if (!res.ok) {
    throw new Error(`API error: ${res.status} ${res.statusText}`);
  }
  return res.json();
}

export function fetchSkills(): Promise<SkillListResponse> {
  return fetchJSON(`${BASE}/skills`);
}

export function fetchSkillDetail(org: string, name: string): Promise<SkillDetail> {
  return fetchJSON(`${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}`);
}

export function fetchSkillFiles(org: string, name: string): Promise<FileListResponse> {
  return fetchJSON(`${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/files`);
}

export function fetchFileContent(
  org: string,
  name: string,
  path: string
): Promise<FileContentResponse> {
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/files/${path}`
  );
}
