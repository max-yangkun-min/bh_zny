export interface SolutionRoleInfo {
  id: string;
  name: string;
  description?: string | null;
  layout_type?: string | null;
  initial_mode?: string | null;
  initial_message?: string | null;
  local_skills: string[];
  imported_skills: string[];
  has_agents_md: boolean;
  has_init_script: boolean;
}

export interface SolutionSummary {
  id: string;
  name: string;
  description: string;
  org: string;
  org_display_name?: string | null;
  version?: string | null;
  layout_type: string;
  role_count: number;
  builtin_skill_count: number;
}

export interface SolutionListResponse {
  solutions: SolutionSummary[];
  total: number;
}

export interface SolutionBuiltinSkill {
  id: string;
  name: string;
  description: string;
  summary?: string | null;
  content: string;
}

export interface SolutionDetail {
  id: string;
  name: string;
  description: string;
  org: string;
  org_display_name?: string | null;
  version?: string | null;
  manifest_version: number;
  layout_type: string;
  initial_mode?: string | null;
  initial_message?: string | null;
  skill_tools_enabled: boolean;
  roles: SolutionRoleInfo[];
  data: Record<string, unknown>;
  builtin_skill_ids: string[];
  builtin_skills: SolutionBuiltinSkill[];
}

export interface SolutionOrg {
  id: string;
  display_name: string;
}

export interface SolutionOrgListResponse {
  orgs: string[];
  org_options: SolutionOrg[];
}

export interface SolutionUploadResponse {
  id: string;
  message: string;
}
