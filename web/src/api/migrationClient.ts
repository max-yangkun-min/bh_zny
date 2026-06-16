import { fetchJSON } from "./http";

const BASE = "/api/migration";

export interface MigrationSkillItem {
  item_key: string;
  skill_name: string;
  display_name: string;
  description: string;
  source: "user" | "shared_org";
  old_owner_id: string | null;
  identified_by: "user_dir" | "ownership_row" | "not_in_seed_manifest";
  latest_version: string | null;
  version_count: number;
  size_bytes: number;
  conflict: boolean;
  migrated: boolean;
}

export interface MigrationResourceItem {
  item_key: string;
  type: string;
  subtype: string;
  name: string;
  description: string;
  has_secret: boolean;
  migrated: boolean;
}

export interface MigrationScanResponse {
  upload_id: string | null;
  skills: MigrationSkillItem[];
  resources: MigrationResourceItem[];
  warnings: string[];
}

export interface MigrationRunResult {
  item_kind: string;
  item_key: string;
  status: "done" | "skipped" | "failed";
  detail: string;
}

export interface MigrationRunResponse {
  results: MigrationRunResult[];
  done: number;
  skipped: number;
  failed: number;
}

export interface MigrationStatus {
  data_generation: number | null;
  done: number;
  skipped: number;
  failed: number;
}

export function fetchMigrationStatus(): Promise<MigrationStatus> {
  return fetchJSON<MigrationStatus>(`${BASE}/status`);
}

/** 上传 bh-backup-*.tar.gz —— 后端解包+扫描,直接返回可迁移清单 + upload_id。 */
export function uploadBackup(file: File): Promise<MigrationScanResponse> {
  const fd = new FormData();
  fd.append("file", file);
  // 不设 Content-Type,让浏览器自动带 multipart boundary。
  return fetchJSON<MigrationScanResponse>(`${BASE}/upload`, { method: "POST", body: fd });
}

/** 重扫已上传的来源(迁移后刷新状态)。 */
export function scanLegacy(uploadId: string): Promise<MigrationScanResponse> {
  return fetchJSON<MigrationScanResponse>(
    `${BASE}/scan?upload_id=${encodeURIComponent(uploadId)}`,
  );
}

/** 删除某次上传的解包目录（含明文凭据）——关闭面板/换包时调,best-effort。 */
export function deleteUpload(uploadId: string): Promise<void> {
  return fetchJSON<void>(`${BASE}/upload/${encodeURIComponent(uploadId)}`, {
    method: "DELETE",
  }).catch(() => undefined);
}

export function runMigration(
  uploadId: string | null,
  skillKeys: string[],
  resourceIds: number[],
): Promise<MigrationRunResponse> {
  return fetchJSON<MigrationRunResponse>(`${BASE}/run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ upload_id: uploadId, skill_keys: skillKeys, resource_ids: resourceIds }),
  });
}
