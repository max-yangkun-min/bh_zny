export type SkillType = "atomic" | "composite";

export interface SkillSummary {
  id: string;
  name: string;
  description: string;
  created_at?: string | null;
  type: SkillType;
  context?: string | null;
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
  type: SkillType;
  context?: string | null;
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
  type: SkillType;
  context?: string | null;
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

export interface McpEndpoint {
  skill_id: string;
  url: string;
  status: "loaded" | "dirty" | "not_loaded" | "error";
  tool_count: number;
  tool_names: string[];
  error?: string | null;
}

export interface McpEndpointListResponse {
  endpoints: McpEndpoint[];
}

export interface McpLogEntry {
  skill_id: string;
  tool_name: string;
  arguments_summary: string;
  result_summary: string;
  timestamp: string;
  duration_ms: number;
  success: boolean;
}

export interface McpLogListResponse {
  logs: McpLogEntry[];
}
