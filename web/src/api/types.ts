export interface SkillSummary {
  id: string;
  name: string;
  display_name?: string;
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
  category?: string | null;
  shared_by?: string | null; // 非空 = 别人分享给我的，值为分享者用户名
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
  can_author?: boolean;
}

export interface OrgListResponse {
  orgs: string[];
  org_options?: OrgOption[];
}

export interface OrgMember {
  username: string;
  full_name: string;
}

export interface OrgMemberListResponse {
  members: OrgMember[];
}

// 点对点分享：被分享方获 read 权，可查看/安装/使用该 skill
export interface SkillShare {
  username: string;
}

export interface SkillShareListResponse {
  shares: SkillShare[];
}

export interface SearchResult {
  id: string;
  name: string; // 拼音 slug（标识用，不作主展示）
  display_name?: string; // 中文展示名——卡片标题优先用它，回退 name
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
  category?: string | null;
  can_manage?: boolean;
  can_share?: boolean; // 能否点对点分享（需 repo admin：个人 owner / org owner）
}

export interface FileEntry {
  path: string;
  size: number;
  is_binary: boolean;
}

export interface FileListResponse {
  files: FileEntry[];
  truncated?: boolean;
}

// 文件树「单层」条目——懒加载用，点开哪层拉哪层
export interface DirEntry {
  name: string;
  path: string;
  type: "dir" | "file";
  size: number;
  is_binary: boolean;
}

export interface DirListResponse {
  entries: DirEntry[];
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

export interface DiffEntry {
  path: string;
  status: string; // added / modified / deleted
}

export interface VersionDiffResponse {
  base: string;
  head: string;
  files: DiffEntry[];
}

