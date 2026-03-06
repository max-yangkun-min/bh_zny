export interface SkillSummary {
  id: string;
  name: string;
  description: string;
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
