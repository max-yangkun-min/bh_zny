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

export interface SolutionHealthCheck {
  type: string;
  target: string;
  expected_status: number;
  interval_seconds: number;
  timeout_seconds: number;
  retries: number;
  start_period_seconds: number;
}

export interface SolutionDeployMeta {
  install_required: boolean;
  compose_file: string;
  service_url?: string | null;
  health_check?: SolutionHealthCheck | null;
}

// 部署管理态(blade-os 实时)。draft = 尚未部署。
export type DeployStatus =
  | "draft"
  | "pending"
  | "pulling"
  | "creating"
  | "probing"
  | "running"
  | "stopping"
  | "stopped"
  | "tearing_down"
  | "error";

export interface SolutionDeploymentStatus {
  status: DeployStatus;
  service_url?: string | null;
  last_error?: string | null;
  blade_os_id?: string | null;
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
  install_required: boolean;
  installed: boolean;
  install_count?: number; // = Gitea stars（star==安装），「安装量」
  deploy_status?: DeployStatus | null;
  service_url?: string | null;
  logo_path?: string | null;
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
  deploy?: SolutionDeployMeta | null;
  installed: boolean;
  install_count?: number; // = Gitea stars（star==安装），「安装量」
  is_owner?: boolean; // 当前用户对该方案仓库有 admin 权限(owner)——删除/下载才展示
  deployment?: SolutionDeploymentStatus | null;
  type?: string; // solution.yaml 的 type:embedded(内嵌)|custom(自定义)——上线/下线判权用
  logo_path?: string | null;
}

export interface SolutionOrg {
  id: string;
  display_name: string;
  writable?: boolean; // preset org 上传被拒;个人/加入的 org 才可写
}

export interface SolutionOrgListResponse {
  orgs: string[];
  org_options: SolutionOrg[];
}

export interface SolutionUploadResponse {
  id: string;
  message: string;
}
