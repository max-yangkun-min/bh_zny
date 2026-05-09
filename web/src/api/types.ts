export interface SkillSummary {
  id: string;
  name: string;
  description: string;
  org_display_name?: string | null;
  org_is_mine?: boolean;
  created_at?: string | null;
  is_owner?: boolean | null;
  is_installed?: boolean | null;
  owner_user_id?: string | null;
  is_preset?: boolean;
  preinstalled?: boolean;
  uninstall_disabled?: boolean;
}

export interface OrgListResponse {
  orgs: string[];
}

export interface SkillListResponse {
  skills: SkillSummary[];
  total: number;
}

export interface OrgOption {
  id: string;
  display_name: string;
  kind: "personal" | "org";
  is_mine: boolean;
}

export interface OrgListResponse {
  orgs: string[];
  org_options?: OrgOption[];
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
  org_display_name?: string | null;
  org_is_mine?: boolean;
  version?: string | null;
  release?: string | null;
  latest?: string | null;
  owner_user_id?: string | null;
  is_preset?: boolean;
  is_owner?: boolean | null;
  is_installed?: boolean | null;
  preinstalled?: boolean;
  uninstall_disabled?: boolean;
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
