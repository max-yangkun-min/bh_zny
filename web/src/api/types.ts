export interface SkillSummary {
  id: string;
  name: string;
  description: string;
  created_at?: string | null;
  is_owner?: boolean | null;
  is_installed?: boolean | null;
  owner_user_id?: string | null;
  is_preset?: boolean;
}

export interface SkillListResponse {
  skills: SkillSummary[];
  total: number;
}

export interface SearchResult {
  id: string;
  name: string;
  description: string;
  score: number;
  type?: string;
  health_status?: string | null;
}

export interface SearchResponse {
  results: SearchResult[];
  total: number;
}

export interface SkillDetail {
  id: string;
  name: string;
  description: string;
  content: string;
  version?: string | null;
  release?: string | null;
  latest?: string | null;
  owner_user_id?: string | null;
  is_preset?: boolean;
  is_owner?: boolean | null;
  is_installed?: boolean | null;
}

export interface FileEntry {
  path: string;
  size: number;
  is_binary: boolean;
}

export interface FileListResponse {
  files: FileEntry[];
}

export interface FileContentResponse {
  path: string;
  content: string;
  language: string;
}

// --- Version management types ---

export interface VersionInfo {
  version: string;
  created_at: string;
}

export interface VersionListResponse {
  versions: VersionInfo[];
  latest: string | null;
  release: string | null;
}

export interface UploadResponse {
  id: string;
  version: string;
  message: string;
}
