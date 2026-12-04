import type {
  CategoryCount,
  CompanyPresetList,
  FeaturedItem,
  FeaturedPool,
  DirListResponse,
  FileContentResponse,
  FileListResponse,
  OrgListResponse,
  OrgMemberListResponse,
  SearchResponse,
  ShareTarget,
  SkillDetail,
  SkillListResponse,
  SkillSort,
  SkillScope,
  SkillShareListResponse,
  StatsSummary,
  TopSkill,
  TrendPoint,
  UploadResponse,
  VersionDiffResponse,
  VersionListResponse,
  PendingSkillEntry,
  ArchivedSkillEntry,
  CompanySkillEntry,
  SkillAdminRoles,
  SkillAuditResponse,
} from "./types";
import {
  buildApiUrl,
  fetchJSON as requestJSON,
  notifyUnauthorized,
} from "./http";
const BASE = "/api";

// Simple in-memory cache with TTL (#21).
const cache = new Map<string, { data: unknown; ts: number }>();
const CACHE_TTL = 30_000; // 30 seconds

/** Drop every cached response; meant for auth transitions (login / logout /
 *  token swap) so the next call always re-fetches fresh per-user data. */
export function clearClientCache(): void {
  cache.clear();
}

async function fetchJSON<T>(url: string, useCache = false): Promise<T> {
  const resolvedUrl = buildApiUrl(url);
  const cacheKey = resolvedUrl;
  if (useCache) {
    const cached = cache.get(cacheKey);
    if (cached && Date.now() - cached.ts < CACHE_TTL) {
      return cached.data as T;
    }
  }
  const data = await requestJSON<T>(url);
  if (useCache) {
    cache.set(cacheKey, { data, ts: Date.now() });
  }
  return data;
}

export interface SkillQuery {
  offset?: number;
  limit?: number;
  tab?: "default" | "mine" | "featured" | "shared";
  shareSource?: "company" | "team" | "direct";
  org?: string;
  excludeOrgs?: readonly string[];
  category?: string;
  installStatus?: "installed" | "uninstalled";
  includeFacets?: boolean;
  sort?: SkillSort;
}

function skillParams(options: SkillQuery): URLSearchParams {
  const params = new URLSearchParams();
  if (options.offset !== undefined) params.set("offset", String(options.offset));
  if (options.limit !== undefined) params.set("limit", String(options.limit));
  if (options.tab) params.set("tab", options.tab);
  if (options.shareSource) params.set("share_source", options.shareSource);
  if (options.org) params.set("org", options.org);
  if (options.category !== undefined) params.set("category", options.category);
  if (options.installStatus) params.set("install_status", options.installStatus);
  if (options.includeFacets) params.set("include_facets", "true");
  if (options.sort) params.set("sort", options.sort);
  for (const org of options.excludeOrgs ?? []) params.append("exclude_org", org);
  return params;
}

/** 挑选器需要完整候选，按服务端分页收集。 */
export async function fetchAllSkills(tab: NonNullable<SkillQuery["tab"]>): Promise<SkillListResponse> {
  const skills: SkillListResponse["skills"] = [];
  for (let offset = 0; ; offset = skills.length) {
    const page = await fetchSkills({ limit: 100, offset, tab });
    skills.push(...page.skills);
    if (!page.skills.length || skills.length >= page.total) return { skills, total: page.total };
  }
}

export function fetchSkills(options: SkillQuery = {}): Promise<SkillListResponse> {
  return fetchJSON(`${BASE}/skills?${skillParams(options)}`);
}

export function fetchMySkills(): Promise<SkillListResponse> {
  return fetchJSON(`${BASE}/me/skills`);
}

// ---- 成果墙调用量统计 ----
export function fetchStatsSummary(window = 30): Promise<StatsSummary> {
  return fetchJSON(`${BASE}/stats/skills/summary?window=${window}`, true);
}
export function fetchStatsTrend(days = 30): Promise<{ points: TrendPoint[] }> {
  return fetchJSON(`${BASE}/stats/skills/trend?days=${days}`, true);
}
export function fetchStatsByCategory(days = 30): Promise<{ items: CategoryCount[] }> {
  return fetchJSON(`${BASE}/stats/skills/by_category?days=${days}`, true);
}
export function fetchStatsTop(days = 30, limit = 10): Promise<{ items: TopSkill[] }> {
  return fetchJSON(`${BASE}/stats/skills/top?days=${days}&limit=${limit}`, true);
}

// 全局看板（admin）：跨所有 org 的平台级聚合
export interface DeptStat {
  org: string;
  display_name: string;
  count: number;
}
export interface LatestContribution {
  id: string; // org/slug —— 拼详情链接
  owner: string;
  owner_display: string;
  name: string;
  kind: string; // "skill" | "solution"
  at: string | null;
}
export interface GlobalOverview {
  skills_total: number;
  skills_new_this_month: number;
  solutions_total: number;
  solutions_new_this_month: number;
  resources_total: number;
  depts_total: number;
  by_dept: DeptStat[];
  latest: LatestContribution[];
  skill_index: Record<string, { name: string; dept: string }>; // 热门榜 join 中文名
}
export function fetchGlobalOverview(): Promise<GlobalOverview> {
  return fetchJSON(`${BASE}/stats/skills/overview`, true);
}

// 首页「最近使用」：当前用户最近取用过的 skill（按时间倒序）
export interface RecentSkill {
  skill_id: string;
  display_name: string;
  org_display: string;
  last_at: string;
}
export function fetchRecentSkills(limit = 8): Promise<{ items: RecentSkill[] }> {
  return fetchJSON(`${BASE}/me/recent-skills?limit=${limit}`, true);
}

// #12: Use backend search API
export function searchSkills(query: string, limit = 20, options: SkillQuery = {}): Promise<SearchResponse> {
  const params = skillParams({ ...options, limit });
  params.set("q", query);
  return fetchJSON(`${BASE}/skills/search?${params}`);
}

export function fetchSkillDetail(org: string, name: string): Promise<SkillDetail> {
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}`,
    true
  );
}

export function fetchSkillFiles(
  org: string,
  name: string,
  ref?: string | null,
): Promise<FileListResponse> {
  const suffix = ref ? `?ref=${encodeURIComponent(ref)}` : "";
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/files${suffix}`,
    true,
  );
}

// 懒加载文件树：只列单层目录（path 空=根）。点开文件夹才拉该层，毫秒级。
export function fetchSkillTree(
  org: string,
  name: string,
  path: string,
  ref?: string | null,
): Promise<DirListResponse> {
  const params = new URLSearchParams();
  if (path) params.set("path", path);
  if (ref) params.set("ref", ref);
  const q = params.toString();
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/tree${q ? `?${q}` : ""}`,
    true,
  );
}

// #17: Encode each path segment individually
export function fetchFileContent(
  org: string,
  name: string,
  path: string,
  ref?: string | null,
): Promise<FileContentResponse> {
  const encodedPath = path
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
  const suffix = ref ? `?ref=${encodeURIComponent(ref)}` : "";
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/files/${encodedPath}${suffix}`,
  );
}

// --- Version management APIs ---

export function fetchVersions(org: string, name: string): Promise<VersionListResponse> {
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/versions`
  );
}

export function fetchSkillVersion(org: string, name: string, version: string): Promise<SkillDetail> {
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/versions/${encodeURIComponent(version)}`
  );
}

export function fetchOrgs(includeCatalogOrgs = false): Promise<OrgListResponse> {
  const suffix = includeCatalogOrgs ? "?include_catalog_orgs=true" : "";
  return fetchJSON(`${BASE}/skills/orgs${suffix}`, !includeCatalogOrgs);
}

export function fetchCategories(): Promise<{ categories: string[] }> {
  return fetchJSON(`${BASE}/skills/categories`, true);
}

/** 平台管理员开/关精选 skill 的「预装」（只影响之后首次登录的用户）。 */
export async function setPreinstalled(org: string, name: string, preinstalled: boolean): Promise<void> {
  const res = await fetch(
    buildApiUrl(`${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/preinstalled`),
    {
      method: "PUT",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preinstalled }),
    },
  );
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `设置预装失败: ${res.status}`);
  }
  cache.clear();
}

/** owner 设/改 skill 分类（传空串清除）。 */
export async function setCategory(org: string, name: string, category: string): Promise<void> {
  const res = await fetch(
    buildApiUrl(`${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/category`),
    {
      method: "PUT",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ category }),
    },
  );
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `设分类失败: ${res.status}`);
  }
  cache.clear();
}

export async function deleteSkill(org: string, name: string): Promise<void> {
  const res = await fetch(
    buildApiUrl(`${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}`),
    {
      method: "DELETE",
      credentials: "include",
    }
  );
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `Delete failed: ${res.status}`);
  }
  // Clear cached skill list so navigation shows updated results
  cache.clear();
}

// --- Org management APIs ---

export async function createOrg(displayName: string): Promise<{ name: string }> {
  // 后端：display_name(中文/任意) → pinyin slug 当 Gitea org name + full_name 展示。
  const res = await fetch(buildApiUrl(`${BASE}/orgs`), {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ display_name: displayName }),
  });
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `Create org failed: ${res.status}`);
  }
  cache.clear();
  return res.json();
}

export async function deleteOrg(name: string): Promise<void> {
  const res = await fetch(
    buildApiUrl(`${BASE}/orgs/${encodeURIComponent(name)}`),
    { method: "DELETE", credentials: "include" }
  );
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const detail = err.detail;
    if (typeof detail === "object" && detail !== null && detail.blocking_skills) {
      throw new Error(
        `${detail.message || "删除失败"}：${(detail.blocking_skills as string[]).join("、")}`
      );
    }
    throw new Error(typeof detail === "string" ? detail : `Delete org failed: ${res.status}`);
  }
  cache.clear();
}

// --- Org member (maintainers) management ---

export function listOrgMembers(org: string): Promise<OrgMemberListResponse> {
  return fetchJSON(`${BASE}/orgs/${encodeURIComponent(org)}/members`);
}

export async function addOrgMember(org: string, username: string): Promise<void> {
  const res = await fetch(buildApiUrl(`${BASE}/orgs/${encodeURIComponent(org)}/members`), {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username }),
  });
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `添加成员失败: ${res.status}`);
  }
}

export async function removeOrgMember(org: string, username: string): Promise<void> {
  const res = await fetch(
    buildApiUrl(`${BASE}/orgs/${encodeURIComponent(org)}/members/${encodeURIComponent(username)}`),
    { method: "DELETE", credentials: "include" },
  );
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `移除成员失败: ${res.status}`);
  }
}

// --- 点对点分享 API ---

/** 列出某 skill 被点对点分享给了哪些用户（仅 owner/维护者可查看）。 */
export function listSkillShares(
  org: string,
  name: string,
): Promise<SkillShareListResponse> {
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/shares`,
  );
}

/** 把 skill 点对点分享给某用户（对方获 read 权，可查看/安装/使用）。 */
export async function shareSkill(
  org: string,
  name: string,
  username: string,
): Promise<void> {
  const res = await fetch(
    buildApiUrl(`${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/share`),
    {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username }),
    },
  );
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `分享失败: ${res.status}`);
  }
  cache.clear();
}

/** 撤销点对点分享（移除某用户）。 */
export async function revokeSkillShare(
  org: string,
  name: string,
  username: string,
): Promise<void> {
  const res = await fetch(
    buildApiUrl(
      `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/shares/${encodeURIComponent(username)}`,
    ),
    { method: "DELETE", credentials: "include" },
  );
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `撤销分享失败: ${res.status}`);
  }
  cache.clear();
}

// --- 分享到 Team / 公司 ---

// 走 requestJSON：401 会先静默续期再重试，错误信息取后端的 detail
async function scopeRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const data = await requestJSON<T>(`${BASE}/skills/${path}`, init);
  if (init?.method && init.method !== "GET") cache.clear();
  return data;
}

const skillPath = (org: string, name: string) => `${encodeURIComponent(org)}/${encodeURIComponent(name)}`;

/** 我能把 skill 分享到哪：我的公司 + 我所在的 Team。 */
export async function fetchShareTargets(): Promise<ShareTarget[]> {
  return (await scopeRequest<{ targets: ShareTarget[] }>("share-targets")).targets;
}

export async function fetchSkillScopes(org: string, name: string): Promise<SkillScope[]> {
  return (await scopeRequest<{ scopes: SkillScope[] }>(`${skillPath(org, name)}/scopes`)).scopes;
}

/** 分享到一个范围，或改已分享范围的档位（同一个接口，幂等）。 */
export function grantSkillScope(
  org: string,
  name: string,
  target: ShareTarget,
  permission: "read" | "write" = "read",
): Promise<void> {
  return scopeRequest<void>(`${skillPath(org, name)}/scopes`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scope_type: target.scope_type, scope_id: target.scope_id, permission }),
  });
}

export function revokeSkillScope(org: string, name: string, target: ShareTarget): Promise<void> {
  return scopeRequest<void>(
    `${skillPath(org, name)}/scopes/${target.scope_type}/${encodeURIComponent(target.scope_id)}`,
    { method: "DELETE" },
  );
}

/** 本公司 skill 的审计记录（组织管理员）。按 id 往前翻页。 */
export function fetchSkillAudit(params: { skill_name?: string; before?: number | null; limit?: number }): Promise<SkillAuditResponse> {
  const q = new URLSearchParams();
  if (params.skill_name) q.set("skill_name", params.skill_name);
  if (params.before) q.set("before", String(params.before));
  if (params.limit) q.set("limit", String(params.limit));
  const qs = q.toString();
  return scopeRequest<SkillAuditResponse>(`audit${qs ? `?${qs}` : ""}`);
}

/** 本公司待处理的 skill（owner 已离开公司）。仅组织管理员。 */
export async function fetchPendingSkills(): Promise<PendingSkillEntry[]> {
  return (await scopeRequest<{ entries: PendingSkillEntry[] }>("pending")).entries;
}

/** 我是哪类 Skill 管理员（侧栏入口用）。 */
export function fetchSkillAdminRoles(): Promise<SkillAdminRoles> {
  return scopeRequest<SkillAdminRoles>("admin-roles");
}

/** 本公司全部 skill（组织管理员）。 */
export async function fetchCompanySkills(): Promise<CompanySkillEntry[]> {
  return (await scopeRequest<{ entries: CompanySkillEntry[] }>("company-overview")).entries;
}

/** 我能恢复的已归档 skill，以及保留期限（天）。 */
export function fetchArchivedSkills(): Promise<{ days: number; entries: ArchivedSkillEntry[] }> {
  return scopeRequest<{ days: number; entries: ArchivedSkillEntry[] }>("archived");
}

/** 恢复到原来的名字，返回 skill id。原名被占了 409。 */
export async function restoreArchivedSkill(repoId: number): Promise<string> {
  return (await scopeRequest<{ skill_id: string }>(`archived/${repoId}/restore`, { method: "POST" })).skill_id;
}

/** 把公司名下的 skill 转让给同公司的同事（bh 用户名）。仅 owner；组织管理员可代行。 */
export function transferSkillOwner(org: string, name: string, username: string): Promise<void> {
  return scopeRequest<void>(`${skillPath(org, name)}/owner`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username }),
  });
}

// --- Fork API ---

/** 新建 skill：上传 zip + 中文展示名 + 初始版本。 */
export async function createSkill(
  displayName: string,
  file: File,
  org = "",
): Promise<UploadResponse> {
  // 不传 version——后端只把内容同步到 main、不打 tag（"发布=更新到最新"）。
  const form = new FormData();
  form.append("display_name", displayName);
  if (org) form.append("org", org);
  form.append("file", file);
  const res = await fetch(buildApiUrl(`${BASE}/skills`), {
    method: "POST",
    credentials: "include",
    body: form,
  });
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `新建失败: ${res.status}`);
  }
  cache.clear();
  return res.json();
}

/** 上传 skill 新版本（zip）。 */
export async function uploadVersion(
  org: string,
  name: string,
  version: string,
  file: File,
): Promise<UploadResponse> {
  const form = new FormData();
  form.append("version", version);
  form.append("file", file);
  const res = await fetch(
    buildApiUrl(`${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/versions`),
    { method: "POST", credentials: "include", body: form },
  );
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `上传失败: ${res.status}`);
  }
  cache.clear();
  return res.json();
}

/** 把某版本设为正式版（release）。 */
export async function setRelease(org: string, name: string, version: string): Promise<void> {
  const res = await fetch(
    buildApiUrl(`${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/release`),
    {
      method: "PUT",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ version }),
    },
  );
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `设正式版失败: ${res.status}`);
  }
  cache.clear();
}

/** 比较两个版本的文件级差异。 */
export function fetchDiff(
  org: string,
  name: string,
  base: string,
  head: string,
): Promise<VersionDiffResponse> {
  const p = new URLSearchParams({ base, head });
  return fetchJSON(
    `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/diff?${p.toString()}`,
  );
}

/**
 * Fork skill。targetOrg 缺省（空串）→ fork 到当前用户的 personal namespace（同名）；
 * 传某个 org slug → fork 到该组织（须对其有建 repo 权限，否则后端 403）。
 */
export async function forkSkill(
  org: string,
  name: string,
  targetOrg = "",
): Promise<{ id: string; org: string; name: string }> {
  const res = await fetch(
    buildApiUrl(
      `${BASE}/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/fork`,
    ),
    {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(targetOrg ? { target_org: targetOrg } : {}),
    },
  );
  if (!res.ok) {
    notifyUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `Fork 失败: ${res.status}`);
  }
  cache.clear();
  return res.json();
}

// --- 渠道精选管理（渠道管理员）、公司预装（组织管理员） ---

async function featuredRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const data = await requestJSON<T>(`${BASE}/featured/${path}`, init);
  if (init?.method && init.method !== "GET") cache.clear();
  return data;
}

const jsonBody = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

// pool_org：平台管理员切到别的渠道时带上；不带 = 自己所在的渠道
const poolQuery = (poolOrg?: string) => (poolOrg ? `?pool_org=${encodeURIComponent(poolOrg)}` : "");

/** 能管哪些渠道的精选。can_switch = 平台管理员，页面上给渠道下拉。 */
export function fetchFeaturedPools(): Promise<{ pools: FeaturedPool[]; can_switch: boolean }> {
  return featuredRequest("pools");
}

export function fetchFeaturedManage(poolOrg?: string): Promise<{ pool_org: string; ready: boolean; items: FeaturedItem[] }> {
  return featuredRequest(`manage${poolQuery(poolOrg)}`);
}

/** 收录：把一个看得到的 skill 复制一份进渠道精选。name 给了就用它作精选里的名字（重名时）。 */
export function curateSkill(sourceId: string, name?: string, poolOrg?: string): Promise<FeaturedItem> {
  return featuredRequest("curate", jsonBody("POST", { source_id: sourceId, name: name || null, pool_org: poolOrg || null }));
}

/** 重新收录：照原来源再复制一次内容。 */
export function recurateSkill(name: string, poolOrg?: string): Promise<void> {
  return featuredRequest(`${encodeURIComponent(name)}/recurate${poolQuery(poolOrg)}`, { method: "POST" });
}

export function fetchCompanyPresets(): Promise<CompanyPresetList> {
  return featuredRequest("company-presets");
}

export function addCompanyPreset(skillId: string, baseline?: { id: string; repo_id: number }[], expectedRevision?: number): Promise<void> {
  return featuredRequest("company-presets", jsonBody("PUT", { skill_id: skillId, baseline, expected_revision: expectedRevision }));
}

export function removeCompanyPreset(skillId: string, baseline?: { id: string; repo_id: number }[], expectedRevision?: number): Promise<void> {
  const [org, name] = skillId.split("/", 2);
  return featuredRequest(`company-presets/${encodeURIComponent(org)}/${encodeURIComponent(name)}`,
    jsonBody("DELETE", { baseline, expected_revision: expectedRevision }));
}
