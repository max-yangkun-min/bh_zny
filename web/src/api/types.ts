export type ShareSource = "company" | "team" | "direct";
export type SkillSort = "mix" | "installs" | "calls" | "newest";
export interface SkillSource { id: string; display_name: string }
export interface SkillShowcase {
  tries: string[];
  cases: { title: string; prompt: string; description?: string | null; image?: string | null }[];
}

export interface SkillSummary {
  recent_call_count?: number;
  forked_from?: SkillSource | null;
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
  has_flow?: boolean; // flows/main.yaml 存在 = 主体是固定流程（⚡）
  category?: string | null;
  share_sources?: ShareSource[];
  shared_by?: string | null; // 非空 = 别人分享给我的，值为分享者用户名
  updated_at?: string | null; // Gitea repo 最后更新时间
  install_count?: number; // = Gitea stars（star==安装），「安装数」
  call_count?: number; // 累计调用量（getcontent 命中数）
}

export interface SkillCatalogFacets {
  categories: string[];
  has_uncategorized: boolean;
}

export interface SkillListResponse {
  skills: SkillSummary[];
  total: number;
  facets?: SkillCatalogFacets;
}

// ---- 成果墙调用量统计（/api/stats/skills/*） ----
export interface StatsSummary {
  total_calls: number;
  window_calls: number;
  prev_window_calls: number;
  delta_pct: number | null; // null = 上一窗口无数据
}
export interface TrendPoint {
  day: string; // YYYY-MM-DD
  count: number;
}
export interface CategoryCount {
  category: string;
  count: number;
}
export interface TopSkill {
  skill_id: string;
  count: number;
}

export interface OrgOption {
  id: string;
  display_name: string;
  kind: "personal" | "org" | "preset" | "company"; // preset=本渠道精选 org，company=本公司 org
  is_mine: boolean;
  can_author?: boolean;
  can_author_preset_skill?: boolean; // 平台管理员可往该精选 org 新建 skill（仅 skill 上传页用）
}

export interface OrgListResponse {
  orgs: string[];
  org_options?: OrgOption[];
  tenant_mode?: boolean; // 新令牌（带渠道）：列表页用「个人 / 精选 / 组织」三页签代替 org chip
  has_shared?: boolean; // 有人点对点分享给我（后端查表，不受列表分页截断影响）
}

/** 渠道精选里的一项（精选管理页）。 */
export interface FeaturedItem {
  id: string; // pool-<渠道>/<名字>
  name: string;
  display_name: string;
  description: string;
  category: string;
  preinstalled: boolean; // = 渠道预装
  locked: boolean; // 锁定（禁止卸载）：必须保持预装，开关不能关
  source_id: string | null; // 从哪收录的；直接新建的为空
  curated_by: string | null;
  curated_at: string | null;
  recurated_at: string | null;
  can_recurate: boolean;
}

/** 能管的渠道（精选管理页的渠道下拉）。 */
export interface FeaturedPool {
  pool_org: string; // pool-<渠道 id>
  pool_id: string;
  display_name: string;
  ready: boolean; // 精选库已建好
  own: boolean; // 我自己所在的渠道
}

export interface CompanyPresetList {
  items: CompanyPresetItem[];
  customized: boolean;
  revision: number;
}

export interface CompanyPresetItem {
  id: string;
  repo_id: number;
  unavailable_reason?: string | null;
  display_name: string;
  source: "featured" | "company";
  inherited: boolean;
  enabled: boolean;
  missing: boolean; // 仓库已经没了 / 换了
  set_by: string;
  created_at: string;
}

export interface SkillAuditEntry {
  id: number;
  at: string;
  actor: string; // bh 用户名；用户已注销时是 user_id
  action: string; // skill.create / skill.scope.grant / skill.scope.revoke / skill.delete / skill.transfer …
  result: "ok" | "denied" | "failed";
  on_behalf: boolean;
  skill_name: string;
  detail: Record<string, unknown>;
}

export interface SkillAuditResponse {
  entries: SkillAuditEntry[];
  next_before: number | null;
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
  share_sources?: ShareSource[];
  is_owner?: boolean | null;
  type?: string;
  health_status?: string | null;
  org_display_name?: string | null;
  org_is_mine?: boolean;
  is_installed?: boolean | null;
  is_preset?: boolean;
  preinstalled?: boolean;
  uninstall_disabled?: boolean;
  has_flow?: boolean; // 主体是固定流程（⚡）
  category?: string | null;
  install_count?: number;
  call_count?: number;
}

export interface SearchResponse {
  results: SearchResult[];
  total: number;
  facets?: SkillCatalogFacets;
}

/** flows/main.yaml 的只读步骤树（详情页「流程」页签） */
export interface FlowOutlineStep {
  id: string;
  type: string; // agent / command / parallel / choice / end
  title: string;
  skill?: string;
  branches?: FlowOutlineStep[][];
  then?: FlowOutlineStep[];
  else?: FlowOutlineStep[];
  else_stop?: boolean;
}

export interface SkillDetail {
  showcase?: SkillShowcase | null;
  forked_from?: SkillSource | null;
  id: string;
  name: string; // 拼音 slug（标识用，不作主展示）
  display_name?: string; // 中文展示名——详情页标题优先用它，回退 name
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
  has_flow?: boolean; // flows/main.yaml 存在 = 主体是固定流程（⚡）
  flow_steps?: FlowOutlineStep[] | null; // 无流程或流程文件不合法时为空
  category?: string | null;
  can_manage?: boolean;
  can_share?: boolean; // 能否打开点对点分享弹窗（需 repo admin；公司 skill 只在有存量分享时为真）
  can_add_share?: boolean; // 能否新增点对点分享；false 时弹窗只能撤回存量
  can_manage_scopes?: boolean; // 能否分享到 Team / 公司（公司名下的 skill 且我是 owner）
  can_transfer?: boolean; // 能否转让 owner：owner，或本公司的组织管理员代行
  admin_view?: boolean; // 组织管理员靠 admin token 才读到的（没分享给他）：装 / fork 用他自己的 PAT 会失败，不亮
  can_delete?: boolean | null; // 公司 skill 才有：只有 owner / 组织管理员能删；空则沿用 can_manage
  can_set_preinstalled?: boolean; // 平台管理员 + 精选 org：可开关「预装」
  access_level?: "owner" | "write" | "read" | null; // 我对它是哪一档；write = 分享给我可写
  updated_at?: string | null; // Gitea repo 最后更新时间
  install_count?: number; // = Gitea stars（star==安装），「安装数」
  call_count?: number; // 累计调用量（getcontent 命中数）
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

// 分享范围：skill 分享到了哪个 Team / 公司。Team 与公司平级，不是包含关系。
export interface ShareTarget {
  scope_type: "team" | "org";
  scope_id: string;
  name: string | null; // 我已不在的 Team 取不到名字
  writable?: boolean; // 统一登录服务投影了这个范围的写团队，才能选「可写」
}

export interface SkillScope extends ShareTarget {
  permission: "read" | "write";
}

/** 待处理的 skill：owner 离开公司时分享过、原件留在公司的。组织管理员在详情页转让或删除。 */
export interface PendingSkillEntry {
  skill_id: string;
  skill_name: string;
  former_owner: string;
  since: string;
  copied: boolean;
  /** 副本送不了的原因（如 no_gitea_account）；仍算没送到，条件满足后接着送 */
  copy_error?: string | null;
}

/** 侧栏「Skill 管理」亮哪几块；pending = 本公司待处理条数（红点） */
export interface SkillAdminRoles {
  platform_admin: boolean;
  org_admin: boolean;
  pool_curator: boolean;
  pending: number;
}

/** 「Skill 管理 → 全部 Skill」一行：本公司的 skill，含没分享给管理员的 */
export interface CompanySkillEntry {
  skill_id: string;
  display_name: string;
  /** 没登记的老 skill 为 null */
  owner: string | null;
  /** 原所有者已离开公司（在「待处理」里） */
  owner_left: boolean;
  scopes: { scope_type: "team" | "org"; name: string | null; permission: "read" | "write" }[];
  install_count: number;
  updated_at: string | null;
}

/** 已归档（删除后期限内可恢复）的 skill */
export interface ArchivedSkillEntry {
  repo_id: number;
  skill_id: string;
  skill_name: string;
  display_name: string;
  archived_by: string;
  archived_at: string;
  purge_at: string;
  state: "archiving" | "archived" | "restoring";
}
