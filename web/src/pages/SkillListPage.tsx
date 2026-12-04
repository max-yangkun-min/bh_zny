import { useEffect, useState, useMemo, useRef } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { fetchOrgs, fetchSkills, searchSkills } from "../api/client";
import type { OrgOption, SearchResponse, SearchResult, ShareSource, SkillListResponse, SkillSort, SkillSummary } from "../api/types";
import { useAuth } from "../AuthContext";
import { useRuntime } from "../RuntimeContext";
import { useInstallState } from "../InstallContext";
import { ORG_MUTATION_EVENT } from "../components/OrgManageDialog";
import { useHiddenOrgs } from "../hooks/useHiddenOrgs";
import { orgLabel, orgOptionsFromResponse, SKILL_TABS } from "../lib/org-display";
import type { SkillTab } from "../lib/org-display";

type InstallFilter = "all" | "installed" | "uninstalled";

type ToolProviderType = "mcp" | "http";
type ToolHealthStatus = "healthy" | "unhealthy" | "unknown";
import SkillCard from "../components/SkillCard";
import { buildBaSkillNewUrl } from "../api/http";
import { Search, PackageOpen, ChevronDown, Upload, Plus, SlidersHorizontal } from "lucide-react";

// Cap the number of mounted-org chips visible inline; the rest fold into a
// "更多" dropdown so the row never overflows or wraps.
const MAX_INLINE_ORGS = 6;
const PAGE_SIZE = 24;
const UNCATEGORIZED = "__uncat__";

type SearchResultType = ToolProviderType | "skill" | "tool";

const providerTypeStyles: Record<ToolProviderType, { label: string; className: string }> = {
  mcp: {
    label: "MCP",
    className: "bg-blue-500/15 text-blue-300 border-blue-500/30",
  },
  http: {
    label: "HTTP",
    className: "bg-green-500/15 text-green-300 border-green-500/30",
  },
};

const healthDots: Record<ToolHealthStatus, string> = {
  healthy: "bg-green-400",
  unhealthy: "bg-red-400",
  unknown: "bg-gray-500",
};

function HighlightText({ text, query }: { text: string; query: string }) {
  if (!query) return <>{text}</>;
  const parts = text.split(new RegExp(`(${query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "gi"));
  return (
    <>
      {parts.map((part, index) =>
        part.toLowerCase() === query.toLowerCase() ? (
          <mark key={index} className="rounded bg-yellow-300/40 px-0.5 font-semibold text-gray-50">
            {part}
          </mark>
        ) : (
          <span key={index}>{part}</span>
        ),
      )}
    </>
  );
}

function getResultType(result: SearchResult): SearchResultType {
  if (result.type === "skill" || result.type === "mcp" || result.type === "http") {
    return result.type;
  }
  return result.id.startsWith("tool:") ? "tool" : "skill";
}

function getToolProviderId(resultId: string): string | null {
  const match = /^tool:([^:]+):.+$/.exec(resultId);
  return match?.[1] ?? null;
}

function getHealthDotClass(status: string | null | undefined): string {
  if (status === "healthy" || status === "unhealthy" || status === "unknown") {
    return healthDots[status];
  }
  return healthDots.unknown;
}

function getTypeBadge(resultType: SearchResultType): { label: string; className: string } | null {
  if (resultType === "skill") {
    return null;
  }
  if (resultType === "tool") {
    return { label: "Tool", className: "bg-gray-500/15 text-gray-300 border-gray-500/30" };
  }
  return providerTypeStyles[resultType];
}

function searchResultToSkillSummary(result: SearchResult): SkillSummary {
  return {
    id: result.id,
    name: result.name,
    display_name: result.display_name,
    description: result.description,
    org_display_name: result.org_display_name,
    org_is_mine: result.org_is_mine,
    is_installed: result.is_installed,
    is_preset: result.is_preset,
    preinstalled: result.preinstalled,
    uninstall_disabled: result.uninstall_disabled,
    category: result.category,
    install_count: result.install_count,
    call_count: result.call_count,
    has_flow: result.has_flow,
    is_owner: result.is_owner,
    share_sources: result.share_sources,
  };
}

function SearchResultCard({
  result,
  query,
  rank,
  listView,
}: {
  result: SearchResult;
  query: string;
  rank?: number;
  listView?: boolean;
}) {
  const resultType = getResultType(result);
  const isTool = resultType !== "skill";
  const providerId = isTool ? getToolProviderId(result.id) : null;
  const to = isTool ? `/tools/${providerId ?? ""}` : `/skills/${result.id.split("/").map(encodeURIComponent).join("/")}`;
  const org = !isTool ? result.id.split("/")[0] : null;
  const typeBadge = getTypeBadge(resultType);
  // 标题优先中文 display_name（skill 结果有），回退拼音 slug name（tool 等无 display_name）。
  const title = result.display_name || result.name;

  if (listView) {
    return (
      <Link
        to={to}
        className="group flex items-center gap-4 px-4 py-3 transition-[background-color] duration-150 hover:bg-gray-800/50"
      >
        {rank != null && (
          <span className="w-8 shrink-0 text-right text-lg font-bold text-gray-600">{rank}</span>
        )}
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 items-center gap-2">
            <span className="min-w-0 flex-1 truncate font-medium text-gray-50">
              <HighlightText text={title} query={query} />
            </span>
            {isTool ? (
              <>
                <span className={`shrink-0 rounded-full border px-2 py-0.5 text-xs font-medium ${typeBadge?.className ?? ""}`}>
                  {typeBadge?.label ?? "Tool"}
                </span>
                <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${getHealthDotClass(result.health_status)}`} />
              </>
            ) : (
              <span className="shrink-0 rounded-full bg-blue-500/20 px-2 py-0.5 text-xs font-medium text-blue-300">
                {org}
              </span>
            )}
          </div>
          <p className="mt-0.5 truncate text-sm text-gray-400">
            <HighlightText text={result.description} query={query} />
          </p>
        </div>
      </Link>
    );
  }

  return (
    <Link
      to={to}
      className="card-gradient-border block p-5 transition-transform duration-200 hover:scale-[1.02]"
    >
      <div className="mb-2 flex min-w-0 items-center gap-2">
        <h3 className="min-w-0 flex-1 truncate text-lg font-semibold text-gray-50">
          <HighlightText text={title} query={query} />
        </h3>
        {isTool ? (
          <span className={`shrink-0 rounded-full border px-2 py-0.5 text-xs font-medium ${typeBadge?.className ?? ""}`}>
            {typeBadge?.label ?? "Tool"}
          </span>
        ) : (
          <span className="shrink-0 rounded-full bg-blue-500/20 px-2 py-0.5 text-xs font-medium text-blue-300">
            {org}
          </span>
        )}
      </div>
      {isTool && (
        <div className="mb-3 flex items-center gap-2 text-xs text-gray-400">
          <span className={`h-2.5 w-2.5 rounded-full ${getHealthDotClass(result.health_status)}`} />
          <span>{{ healthy: "正常", unhealthy: "异常", unknown: "未知" }[result.health_status ?? "unknown"] ?? "未知"}</span>
        </div>
      )}
      <p className="line-clamp-3 text-sm text-gray-400">
        <HighlightText text={result.description} query={query} />
      </p>
    </Link>
  );
}

export default function SkillListPage() {
  const [sort, setSort] = useState<SkillSort>("mix");
  const [allOrgs, setAllOrgs] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [searchParams, setSearchParams] = useSearchParams();
  // ?org is the single source of truth for the org filter: deep-link,
  // back/forward, and clearing the param (sidebar → /skills) all reflect
  // automatically, with no local state to drift or setState-in-effect.
  const orgFilter = searchParams.get("org") || "all";
  const setOrgFilter = (o: string) =>
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (o === "all") next.delete("org");
        else next.set("org", o);
        return next;
      },
      { replace: true },
    );
  const [orgOptions, setOrgOptions] = useState<OrgOption[]>([]);
  const [orgView, setOrgView] = useState<{ userId: string | null; tenantMode: boolean; hasShared: boolean } | null>(null);
  const sourceParam = searchParams.get("share_source");
  const shareSource: ShareSource | "all" = sourceParam === "company" || sourceParam === "team" || sourceParam === "direct" ? sourceParam : "all";
  const setShareSource = (source: ShareSource | "all") => setSearchParams((prev) => {
    const next = new URLSearchParams(prev);
    if (source === "all") next.delete("share_source");
    else next.set("share_source", source);
    return next;
  }, { replace: true });
  const [reloadTick, setReloadTick] = useState(0);
  const tabParam = searchParams.get("tab");
  const tab: SkillTab = SKILL_TABS.some((t) => t.id === tabParam) ? (tabParam as SkillTab) : "mine";
  const setTab = (t: SkillTab) =>
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (t === "mine") next.delete("tab");
        else next.set("tab", t);
        next.delete("share_source");
        next.delete("org"); // 页签和 org 深链二选一，切页签就不再带旧的 ?org
        return next;
      },
      { replace: true },
    );
  const [installFilter, setInstallFilter] = useState<InstallFilter>("all");
  const [categorySelection, setCategorySelection] = useState({ scope: "", value: "all" });
  const [pageSelection, setPageSelection] = useState({ key: "", page: 0 });
  const [response, setResponse] = useState<{ key: string; data?: SkillListResponse | SearchResponse; error?: string } | null>(null);
  const [facets, setFacets] = useState<{ scope: string; categories: string[]; has_uncategorized: boolean } | null>(null);
  const [moreOpen, setMoreOpen] = useState(false);
  const [advOpen, setAdvOpen] = useState(false);
  const moreRef = useRef<HTMLDivElement | null>(null);
  const advRef = useRef<HTMLDivElement | null>(null);
  const { user, initialized } = useAuth();
  const userId = user?.id ?? null;
  const { isLocal, bladeAgentUrl, archiveDays } = useRuntime();
  const newSkillUrl = buildBaSkillNewUrl(bladeAgentUrl);
  const { mutationRevision } = useInstallState();
  const { hidden, isHidden } = useHiddenOrgs(userId);

  // Close the "更多" dropdown when clicking anywhere outside it.
  useEffect(() => {
    if (!moreOpen) return;
    const handler = (e: MouseEvent) => {
      if (moreRef.current && !moreRef.current.contains(e.target as Node)) {
        setMoreOpen(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [moreOpen]);

  useEffect(() => {
    if (!advOpen) return;
    const handler = (e: MouseEvent) => {
      if (advRef.current && !advRef.current.contains(e.target as Node)) setAdvOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [advOpen]);

  useEffect(() => {
    if (!initialized) return;
    let current = true;
    fetchOrgs(true).then((res) => {
      if (!current) return;
      setAllOrgs(res.orgs);
      setOrgOptions(orgOptionsFromResponse(res));
      setOrgView({ userId, tenantMode: !!res.tenant_mode, hasShared: !!res.has_shared });
    }).catch(() => {
      if (!current) return;
      setAllOrgs([]);
      setOrgOptions([]);
      setOrgView({ userId, tenantMode: false, hasShared: false });
    });
    return () => { current = false; };
  }, [initialized, userId, reloadTick]);

  useEffect(() => {
    const refresh = () => setReloadTick((tick) => tick + 1);
    window.addEventListener(ORG_MUTATION_EVENT, refresh);
    return () => window.removeEventListener(ORG_MUTATION_EVENT, refresh);
  }, []);

  const orgViewReady = !!orgView && orgView.userId === userId;
  const tenantMode = orgViewReady && !!orgView?.tenantMode;
  const hasShared = orgViewReady && (!!orgView?.hasShared || orgOptions.some((option) => option.kind === "company"));
  const orgOptionById = new Map(orgOptions.map((option) => [option.id, option]));
  const isMineOrg = (o: string) => orgOptionById.get(o)?.is_mine ?? false;
  // Order matches the backend's `registry.org_map` insertion order — i.e.
  // SKILL_PATHS mount order first, then dynamic/user orgs. Admins can
  // therefore control the chip ordering directly via the env var. "我的"
  // is still pinned to the front (right after the "全部" meta tab); orgs
  // discovered only through skill rows (not present in `allOrgs`) tail
  // the list, since we have no authoritative position for them.
  const allOrgsIndex = new Map(allOrgs.map((o, i) => [o, i]));
  const orgs = [...new Set(allOrgs)]
    .filter((o) => !isHidden(o))
    .sort((a, b) => {
      const aMine = isMineOrg(a);
      const bMine = isMineOrg(b);
      if (aMine && !bMine) return -1;
      if (!aMine && bMine) return 1;
      const ai = allOrgsIndex.get(a) ?? Number.MAX_SAFE_INTEGER;
      const bi = allOrgsIndex.get(b) ?? Number.MAX_SAFE_INTEGER;
      return ai - bi;
    });

  // If the persisted orgFilter points at an org the user has since hidden,
  // or at an org that no longer exists (e.g. deleted from the avatar-menu
  // dialog), fall back to "all" purely in render. Avoids a setState-in-effect
  // cascade and means un-hiding the org instantly restores the previous
  // selection without an extra effect round-trip.
  // Declared up front so the overflow-splitting and active-overflow-search
  // logic below can reference it without hitting the const TDZ.
  const effectiveOrgFilter =
    orgFilter !== "all" && (isHidden(orgFilter) || !orgs.includes(orgFilter))
      ? "all"
      : orgFilter;

  // Split orgs into the inline strip (always-visible) and the dropdown.
  // "我的" is always inline (it's a meta tab). If the active filter happens
  // to live in the overflow tail, hoist it into the visible slot so the
  // selection stays on screen.
  const myOrg = orgs.find(isMineOrg);
  const otherOrgs = orgs.filter((o) => !isMineOrg(o));
  const inlineOthers = otherOrgs.slice(0, MAX_INLINE_ORGS);
  const overflowOrgs = otherOrgs.slice(MAX_INLINE_ORGS);
  const activeOverflowIdx = overflowOrgs.findIndex((o) => o === effectiveOrgFilter);
  if (activeOverflowIdx >= 0 && inlineOthers.length > 0) {
    const swapped = inlineOthers.pop()!;
    inlineOthers.push(overflowOrgs.splice(activeOverflowIdx, 1)[0]);
    overflowOrgs.push(swapped);
  }
  const inlineOrgs = myOrg ? [myOrg, ...inlineOthers] : inlineOthers;
  const activeOverflowOrg = overflowOrgs.find((o) => o === effectiveOrgFilter);
  const tabFromOrg = (org: string): SkillTab => {
    const option = orgOptionById.get(org);
    if (option?.is_mine) return "mine";
    return option?.kind === "preset" ? "featured" : "shared";
  };
  const wantedTab = tabParam == null && orgFilter !== "all" ? tabFromOrg(orgFilter) : tab;
  const effectiveTab = wantedTab === "shared" && !hasShared ? "mine" : wantedTab;
  const activeSource = tenantMode && effectiveTab === "shared" && shareSource !== "all" ? shareSource : undefined;
  // The API can resolve the landing view from the current session. Explicit
  // org/shared links still need the org metadata to interpret their scope.
  const defaultView = !!user && !isLocal && orgFilter === "all" && (tabParam === null || tabParam === "mine");
  const listReady = initialized && (defaultView || orgViewReady);
  const selectedTab = defaultView ? "default" : tenantMode ? effectiveTab : undefined;
  const selectedOrg = !tenantMode && effectiveOrgFilter !== "all" ? effectiveOrgFilter : undefined;
  const hiddenOrgs = useMemo(() => [...hidden].sort(), [hidden]);
  const scope = JSON.stringify([userId, selectedTab, selectedOrg, activeSource, hiddenOrgs]);
  const category = categorySelection.scope === scope ? categorySelection.value : "all";
  const setCategoryFilter = (value: string) => setCategorySelection({ scope, value });
  const search = query.trim();
  const pageKey = JSON.stringify([scope, search, category, installFilter, sort]);
  const page = pageSelection.key === pageKey ? pageSelection.page : 0;
  const requestKey = JSON.stringify([pageKey, page, reloadTick]);
  // The server-side filter reflects the write only after the request settles.
  const installRevision = installFilter === "all" ? undefined : mutationRevision;
  const setPage = (nextPage: number) => setPageSelection({ key: pageKey, page: nextPage });

  useEffect(() => {
    if (!listReady) return;
    let current = true;
    const timer = window.setTimeout(async () => {
      try {
        const filters = {
          tab: selectedTab,
          org: selectedOrg,
          shareSource: activeSource,
          category: category === "all" ? undefined : category === UNCATEGORIZED ? "" : category,
          installStatus: installFilter === "all" ? undefined : installFilter,
          excludeOrgs: hiddenOrgs,
          offset: page * PAGE_SIZE,
          includeFacets: true,
        } as const;
        const data = search
          ? await searchSkills(search, PAGE_SIZE, filters)
          : await fetchSkills({ ...filters, limit: PAGE_SIZE, sort });
        if (!current) return;
        if (data.total > 0 && page * PAGE_SIZE >= data.total) {
          setPageSelection({ key: pageKey, page: Math.floor((data.total - 1) / PAGE_SIZE) });
          return;
        }
        setResponse({ key: requestKey, data });
        if (data.facets) setFacets({ scope, ...data.facets });
      } catch (error) {
        if (current) setResponse({ key: requestKey, error: (error as Error).message });
      }
    }, search ? 200 : 0);
    return () => { current = false; window.clearTimeout(timer); };
  }, [listReady, search, selectedTab, selectedOrg, activeSource, category, installFilter,
    hiddenOrgs, page, pageKey, requestKey, scope, installRevision, sort]);

  const current = response?.key === requestKey && listReady ? response : null;
  const data = current?.data;
  const error = current?.error;
  const busy = current === null;
  const searching = !!search && busy;
  const shownTotal = data?.total ?? 0;
  const skills = data && "skills" in data ? data.skills : [];
  const results = data && "results" in data ? data.results : [];
  const categories = facets?.scope === scope ? facets.categories : [];
  const hasUncategorized = facets?.scope === scope && facets.has_uncategorized;
  const pageCount = Math.ceil(shownTotal / PAGE_SIZE);

  return (
    <div>
      {/* Header：标题 + 上传/新建（按 .pen 放右上角） */}
      <div className="mb-5 flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-gray-50">Skill 商店</h1>
          <p className="mt-1 text-sm text-gray-400">浏览、安装并管理团队沉淀的 Skill 能力。</p>
        </div>
        {(user || isLocal) && (
          <div className="flex shrink-0 items-center gap-2">
            <Link
              to="/upload"
              className="inline-flex items-center gap-1.5 rounded-lg border border-gray-700 px-4 py-2 text-sm font-medium text-gray-300 transition-colors hover:bg-gray-800"
            >
              <Upload className="h-4 w-4" />
              <span>上传 Skill</span>
            </Link>
            {newSkillUrl && (
              <a
                href={newSkillUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700"
              >
                <Plus className="h-4 w-4" />
                <span>新建 Skill</span>
              </a>
            )}
          </div>
        )}
      </div>

      {/* 过滤条：tabs（左） + 搜索 + 高级筛选（右），按 .pen */}
      {orgViewReady && (
        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center gap-2 flex-1 min-w-0">
            {/* Meta filters ("全部" / "我的") — not mounted orgs. Distinguished
                by font-medium and a thin trailing divider, so visually they
                read as a separate group from the org filters that follow.
                Mounted-org chips are capped at MAX_INLINE_ORGS; the rest
                fold into a "更多 ▾" dropdown so the row stays single-line. */}
            {tenantMode && SKILL_TABS.filter((t) => t.id !== "shared" || hasShared).map((t) => (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className={`shrink-0 px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${
                  effectiveTab === t.id ? "bg-blue-500/20 text-blue-300 light:bg-blue-100 light:text-blue-700" : "text-gray-300 hover:text-gray-50 hover:bg-gray-800"
                }`}
              >
                {t.label}
              </button>
            ))}
            {!tenantMode && (
            <button
              onClick={() => setOrgFilter("all")}
              className={`shrink-0 px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${
                effectiveOrgFilter === "all" ? "bg-blue-500/20 text-blue-300 light:bg-blue-100 light:text-blue-700" : "text-gray-300 hover:text-gray-50 hover:bg-gray-800"
              }`}
            >
              全部
            </button>
            )}
            {!tenantMode && inlineOrgs.map((o) => {
              const isMine = isMineOrg(o);
              const label = orgLabel(o, orgOptions);
              return (
                <div key={o} className="flex items-center shrink-0">
                  <button
                    onClick={() => setOrgFilter(o)}
                    className={`shrink-0 px-3 py-1.5 rounded-lg text-sm transition-colors ${
                      isMine ? "font-medium" : ""
                    } ${
                      effectiveOrgFilter === o
                        ? isMine
                          ? "bg-emerald-500/20 text-emerald-300 light:bg-emerald-100 light:text-emerald-700"
                          : "bg-blue-500/20 text-blue-300 light:bg-blue-100 light:text-blue-700"
                        : isMine
                          ? "text-gray-300 hover:text-gray-50 hover:bg-gray-800"
                          : "text-gray-400 hover:text-gray-50 hover:bg-gray-800"
                    }`}
                  >
                    {label}
                  </button>
                  {/* Vertical divider after "我的" — separates meta from orgs.
                      gray-700/80 is fine on dark; inverted-palette light theme
                      resolves it to #d1d5db (near-white) which disappears on
                      the page bg, so pair with light:bg-gray-300 (= #374151
                      under the inversion) for a visible separator. */}
                  {isMine && (inlineOthers.length > 0 || overflowOrgs.length > 0) && (
                    <span aria-hidden className="ml-1 mr-1 h-4 w-px bg-gray-700/80 light:bg-gray-300" />
                  )}
                </div>
              );
            })}
            {!tenantMode && overflowOrgs.length > 0 && (
              <div className="relative shrink-0" ref={moreRef}>
                <button
                  onClick={() => setMoreOpen((v) => !v)}
                  className={`shrink-0 inline-flex items-center gap-1 px-3 py-1.5 rounded-lg text-sm transition-colors ${
                    activeOverflowOrg
                      ? "bg-blue-500/20 text-blue-300 light:bg-blue-100 light:text-blue-700"
                      : "text-gray-400 hover:text-gray-50 hover:bg-gray-800"
                  }`}
                  title={activeOverflowOrg ? orgLabel(activeOverflowOrg, orgOptions) : "更多组织"}
                >
                  <span>更多</span>
                  <ChevronDown className={`w-3.5 h-3.5 transition-transform ${moreOpen ? "rotate-180" : ""}`} />
                </button>
                {moreOpen && (
                  <div className="absolute z-30 mt-1 left-0 min-w-[10rem] max-h-72 overflow-y-auto rounded-lg border border-gray-800 bg-gray-900 shadow-lg py-1">
                    {overflowOrgs.map((o) => (
                      <button
                        key={o}
                        onClick={() => {
                          setOrgFilter(o);
                          setMoreOpen(false);
                        }}
                        className={`block w-full text-left px-3 py-1.5 text-sm transition-colors ${
                          effectiveOrgFilter === o
                            ? "bg-blue-500/20 text-blue-300 light:bg-blue-100 light:text-blue-700"
                            : "text-gray-300 hover:bg-gray-800 hover:text-gray-50"
                        }`}
                      >
                        {orgLabel(o, orgOptions)}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
          <div className="flex items-center gap-2 shrink-0 ml-3">
            {!isLocal && !search && (
              <select
                aria-label="技能排序"
                value={sort}
                onChange={(event) => setSort(event.target.value as SkillSort)}
                className="rounded-lg border border-gray-700 bg-gray-900 px-3 py-2 text-sm text-gray-300"
              >
                <option value="mix">综合排序</option>
                <option value="installs">安装量</option>
                <option value="calls">使用量</option>
                <option value="newest">最新</option>
              </select>
            )}
            {/* 我删掉的 skill：只在「个人」页签露一个小入口（管理员管的公司 / 渠道的在「Skill 管理」里） */}
            {user && !isLocal && archiveDays > 0 && (!tenantMode || effectiveTab === "mine") && (
              <Link
                to="/skills/archived"
                className="shrink-0 text-[13px] text-gray-500 underline decoration-dotted underline-offset-4 hover:text-gray-300"
                title="删除的 skill 在这里保留一段时间，可以恢复"
              >
                已删除（可恢复）
              </Link>
            )}
            {/* 搜索（小，置于过滤条右侧，按 .pen） */}
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-500" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="搜索 Skill..."
                className="w-44 sm:w-56 rounded-lg border border-gray-700 bg-gray-900 py-2 pl-8 pr-3 text-sm text-gray-100 placeholder:text-gray-500 focus:border-blue-500 focus:outline-none"
              />
              {searching && (
                <div className="absolute right-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 animate-spin rounded-full border-2 border-blue-500 border-t-transparent" />
              )}
            </div>
            {/* 高级筛选：安装状态 + 视图，收进下拉，按 .pen */}
            <div className="relative" ref={advRef}>
              <button
                onClick={() => setAdvOpen((v) => !v)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-gray-700 px-3 py-2 text-sm text-gray-300 transition-colors hover:bg-gray-800"
              >
                <SlidersHorizontal className="h-3.5 w-3.5" />
                <span>高级筛选</span>
                <ChevronDown className={`h-3.5 w-3.5 transition-transform ${advOpen ? "rotate-180" : ""}`} />
              </button>
              {advOpen && (
                <div className="absolute right-0 z-30 mt-2 w-60 space-y-3 rounded-lg border border-gray-800 bg-gray-900 p-3 shadow-lg">
                  {!isLocal && (
                    <div>
                      <p className="mb-1.5 text-xs text-gray-500">安装状态</p>
                      <div className="flex gap-1">
                        {([
                          { v: "all", label: "不限" },
                          { v: "installed", label: "已安装" },
                          { v: "uninstalled", label: "未安装" },
                        ] as const).map((opt) => (
                          <button
                            key={opt.v}
                            onClick={() => setInstallFilter(opt.v)}
                            className={`flex-1 rounded px-2 py-1 text-xs transition-colors ${
                              installFilter === opt.v
                                ? "bg-blue-500/20 text-blue-300 light:bg-blue-100 light:text-blue-700"
                                : "text-gray-400 hover:text-gray-50"
                            }`}
                          >
                            {opt.label}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                  {/* 分类：从独立行收进高级筛选下拉，按用户要求 */}
                  {(categories.length > 0 || hasUncategorized) && (
                    <div>
                      <p className="mb-1.5 text-xs text-gray-500">分类</p>
                      <div className="flex flex-wrap gap-1">
                        <button
                          onClick={() => setCategoryFilter("all")}
                          className={`rounded px-2 py-1 text-xs transition-colors ${
                            category === "all"
                              ? "bg-blue-500/20 text-blue-300 light:bg-blue-100 light:text-blue-700"
                              : "text-gray-400 hover:text-gray-50"
                          }`}
                        >
                          全部
                        </button>
                        {categories.map((c) => (
                          <button
                            key={c}
                            onClick={() => setCategoryFilter(c)}
                            className={`rounded px-2 py-1 text-xs transition-colors ${
                              category === c
                                ? "bg-blue-500/20 text-blue-300 light:bg-blue-100 light:text-blue-700"
                                : "text-gray-400 hover:text-gray-50"
                            }`}
                          >
                            {c}
                          </button>
                        ))}
                        {hasUncategorized && (
                          <button
                            onClick={() => setCategoryFilter(UNCATEGORIZED)}
                            className={`rounded px-2 py-1 text-xs transition-colors ${
                              category === UNCATEGORIZED
                                ? "bg-blue-500/20 text-blue-300 light:bg-blue-100 light:text-blue-700"
                                : "text-gray-500 hover:text-gray-50"
                            }`}
                          >
                            未分类
                          </button>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Error state */}
      {tenantMode && effectiveTab === "shared" && !error && (
        <div className="mb-5 flex flex-wrap items-center gap-1.5" role="tablist" aria-label="组织 Skill 分享来源">
          {([
            { id: "all", label: "全部" },
            { id: "company", label: "全公司" },
            { id: "team", label: "小组" },
            { id: "direct", label: "直接分享" },
          ] as const).map((option) => (
            <button key={option.id} role="tab" aria-selected={shareSource === option.id}
              onClick={() => setShareSource(option.id)}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${shareSource === option.id
                ? "bg-blue-500/15 text-blue-300 light:bg-blue-100 light:text-blue-700"
                : "text-gray-400 hover:bg-gray-800 hover:text-gray-50"}`}>
              {option.label}
            </button>
          ))}
        </div>
      )}

      {error && (
        <div className="text-center py-16">
          <div className="inline-flex items-center justify-center w-16 h-16 rounded-full bg-red-500/10 mb-4">
            <PackageOpen className="w-8 h-8 text-red-400" />
          </div>
          <p className="text-red-400 mb-4">{error}</p>
          <button
            onClick={() => setReloadTick((tick) => tick + 1)}
            className="px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white text-sm rounded-lg transition-colors"
          >
            重试
          </button>
        </div>
      )}

      {/* Skeletons */}
      {busy && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
          {Array.from({ length: 8 }).map((_, i) => (
            <div key={i} className="bg-gray-900 rounded-xl p-5 space-y-3">
              <div className="flex items-center gap-2">
                <div className="h-5 w-12 bg-gray-800 rounded-full animate-pulse" />
              </div>
              <div className="h-5 w-3/4 bg-gray-800 rounded animate-pulse" />
              <div className="space-y-2">
                <div className="h-3 w-full bg-gray-800 rounded animate-pulse" />
                <div className="h-3 w-2/3 bg-gray-800 rounded animate-pulse" />
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Empty state */}
      {!busy && !error && (skills.length === 0 && results.length === 0) && (
        <div className="text-center py-16">
          <div className="inline-flex items-center justify-center w-16 h-16 rounded-full bg-gray-800 mb-4">
            {query ? <Search className="w-8 h-8 text-gray-500" /> : <PackageOpen className="w-8 h-8 text-gray-500" />}
          </div>
          {query ? (
            <>
              <p className="text-gray-400 mb-2">没有匹配的 Skill 或 Tool &ldquo;{query}&rdquo;</p>
              <p className="text-gray-500 text-sm mb-4">
                请检查拼写或使用更短的关键词
              </p>
              <button
                onClick={() => setQuery("")}
                className="px-4 py-2 bg-gray-800 hover:bg-gray-700 text-gray-300 text-sm rounded-lg transition-colors"
              >
                清除搜索
              </button>
            </>
          ) : (
            <p className="text-gray-400">暂无可用的 Skill</p>
          )}
        </div>
      )}

      {results.length > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
          {results.map((result) => {
            if (getResultType(result) === "skill") {
              const skill = searchResultToSkillSummary(result);
              return <SkillCard key={result.id} skill={skill} query={query} showShareSources={tenantMode && effectiveTab === "shared"} />;
            }
            return <SearchResultCard key={result.id} result={result} query={query} />;
          })}
        </div>
      )}

      {skills.length > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
          {skills.map((skill) => (
            <SkillCard key={skill.id} skill={skill} query={query} showShareSources={tenantMode && effectiveTab === "shared"} />
          ))}
        </div>
      )}

      {shownTotal > 0 && (
        <nav aria-label="Skill 分页" className="flex items-center justify-center gap-3 mt-8 text-sm text-gray-400">
          {pageCount > 1 && (
            <button type="button" disabled={page === 0} onClick={() => setPage(page - 1)}
              className="rounded-lg border border-gray-700 px-3 py-1.5 hover:bg-gray-800 disabled:opacity-40">
              上一页
            </button>
          )}
          <span aria-live="polite">{search ? "搜索结果" : "共"} {shownTotal} 个 Skill{pageCount > 1 ? ` · 第 ${page + 1} / ${pageCount} 页` : ""}</span>
          {pageCount > 1 && (
            <button type="button" disabled={page + 1 >= pageCount} onClick={() => setPage(page + 1)}
              className="rounded-lg border border-gray-700 px-3 py-1.5 hover:bg-gray-800 disabled:opacity-40">
              下一页
            </button>
          )}
        </nav>
      )}
    </div>
  );
}
