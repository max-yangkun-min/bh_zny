import { useEffect, useState, useCallback, useMemo, useRef } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { fetchCategories, fetchOrgs, fetchSkills, searchSkills } from "../api/client";
import type { OrgOption, SearchResult, ShareSource, SkillSummary } from "../api/types";
import { useAuth } from "../AuthContext";
import { useRuntime } from "../RuntimeContext";
import { useInstallState } from "../InstallContext";
import { ORG_MUTATION_EVENT } from "../components/OrgManageDialog";
import { useHiddenOrgs } from "../hooks/useHiddenOrgs";
import { orgLabel, orgOptionsFromResponse, SKILL_TABS, skillTab } from "../lib/org-display";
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
    admin_view: result.admin_view,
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
  const [skills, setSkills] = useState<SkillSummary[]>([]);
  const [allOrgs, setAllOrgs] = useState<string[]>([]);
  const [searchResults, setSearchResults] = useState<SearchResult[] | null>(null);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string | null>(null);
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
  // 租户模式（新令牌）：三页签是三个视图，不是三个空间——个人=我是 owner 的（不管放哪），
  // 精选=本渠道 pool org 的，组织=别人分享给我的。同一个 skill 只在一个页签出现。
  const [tenantMode, setTenantMode] = useState(false);
  const [serverHasShared, setServerHasShared] = useState(false);
  const [isOrgAdmin, setIsOrgAdmin] = useState(false); // 组织管理员：亮「审计」「公司预装」入口
  const [isPoolCurator, setIsPoolCurator] = useState(false); // 渠道管理员：亮「精选管理」入口
  // 租户模式下当前页签的 skill，由后端按页签筛好（首屏那份"全部的前 1000 条"精选一多，
  // 个人 / 组织就被挤没了）。没到之前先用首屏那份在前端切，到了就换。
  const [tabSkills, setTabSkills] = useState<{ tab: SkillTab; source: ShareSource | "all"; skills: SkillSummary[]; total: number } | null>(null);
  const [tabFailed, setTabFailed] = useState<string | null>(null);
  const sourceParam = searchParams.get("share_source");
  const shareSource: ShareSource | "all" = sourceParam === "company" || sourceParam === "team" || sourceParam === "direct" ? sourceParam : "all";
  const searchRequest = useRef(0);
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
  const [categoryFilter, setCategoryFilter] = useState<string>("all");
  const [serverCategories, setServerCategories] = useState<string[]>([]);
  const [moreOpen, setMoreOpen] = useState(false);
  const [advOpen, setAdvOpen] = useState(false);
  const moreRef = useRef<HTMLDivElement | null>(null);
  const advRef = useRef<HTMLDivElement | null>(null);
  const { user } = useAuth();
  const { isLocal, bladeAgentUrl, archiveDays } = useRuntime();
  const newSkillUrl = buildBaSkillNewUrl(bladeAgentUrl);
  const { isInstalled } = useInstallState();
  const { isHidden } = useHiddenOrgs(user?.id ?? null);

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

  const reloadSkills = useCallback(() => {
    fetchSkills()
      .then((res) => setSkills(res.skills))
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
    fetchOrgs()
      .then((res) => {
        setAllOrgs(res.orgs);
        setOrgOptions(orgOptionsFromResponse(res));
        setTenantMode(!!res.tenant_mode);
        setServerHasShared(!!res.has_shared);
        setIsOrgAdmin(!!res.is_org_admin);
        setIsPoolCurator(!!res.is_pool_curator);
      })
      .catch(() => {
        // Fall back to orgs derived from skills (below)
      });
    fetchCategories()
      .then((res) => setServerCategories(res.categories))
      .catch(() => {
        // 失败则退回从已加载 skill 去重（下方 union）
      });
  }, []);

  useEffect(() => {
    reloadSkills();
  }, [reloadSkills]);

  const orgsFromSkillNames = new Set(skills.map((s) => s.id.split("/")[0]));
  const combined = new Set<string>(allOrgs);
  for (const n of orgsFromSkillNames) combined.add(n);
  const orgOptionById = new Map(orgOptions.map((option) => [option.id, option]));
  const isMineOrg = (o: string) => orgOptionById.get(o)?.is_mine ?? false;
  // Order matches the backend's `registry.org_map` insertion order — i.e.
  // SKILL_PATHS mount order first, then dynamic/user orgs. Admins can
  // therefore control the chip ordering directly via the env var. "我的"
  // is still pinned to the front (right after the "全部" meta tab); orgs
  // discovered only through skill rows (not present in `allOrgs`) tail
  // the list, since we have no authoritative position for them.
  const allOrgsIndex = new Map(allOrgs.map((o, i) => [o, i]));
  const orgs = [...combined]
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
  // Hidden orgs also apply to search results — without this, a user could
  // surface a hidden org's skills just by typing its name into the search box,
  // bypassing the per-user hide preference.
  // Mirror the predicate used by SkillCard / SkillDetailPage: locked is
  // always installed; logged-in users follow per-user state; anonymous
  // visitors fall back to preinstalled. Without the anonymous branch, the
  // 已安装 filter would silently drop preinstalled-but-unlocked rows for
  // signed-out viewers — inconsistent with the cards next to the filter.
  const skillIsInstalled = useCallback(
    (s: SkillSummary) =>
      (s.uninstall_disabled ?? false) ||
      (user ? isInstalled(s.id) : (s.preinstalled ?? false)),
    [isInstalled, user],
  );
  // Hidden orgs apply to the skill grid too: under「全部」we drop skills from
  // hidden orgs; under a specific org tab no extra filtering is needed (a
  // hidden org won't be selectable anyway, since the tab is removed).
  // 分类维度：芽片要跟当前 org 联动——切到「我的」就只显示我的 skill 里有的分类，
  // 而不是把「精选 Skill」的分类全堆上去。从 org 过滤后的子集算分类集合；
  // serverCategories 仅在"全部 org"时作为 >1000 时的兜底。"未分类"单独成桶。
  const UNCATEGORIZED = "__uncat__";
  // 「组织」页签：有公司 org，或确实有别人分享给我的（点对点分享按后端查表，列表只拉前
  // 1000 条且分享的排在后面，不能只看这一页；老自建 org 的仍从当前页推断），否则不出。
  // 纯个人用户就只有「个人 / 精选」两个。
  const hasShared =
    orgOptions.some((o) => o.kind === "company") ||
    serverHasShared ||
    skills.some((s) => skillTab(s) === "shared");
  // 老入口只带 ?org= 的深链：租户模式下按 org 类型猜页签（?tab 优先——详情页面包屑
  // 会按 skill 自身算好 tab 带过来，公司 org 里自己建的 skill 才能落到「个人」）
  const tabFromOrg = (o: string): SkillTab => {
    const opt = orgOptionById.get(o);
    if (opt?.is_mine) return "mine";
    return opt?.kind === "preset" ? "featured" : "shared";
  };
  const wantedTab: SkillTab = tabParam == null && orgFilter !== "all" ? tabFromOrg(orgFilter) : tab;
  const effectiveTab: SkillTab = wantedTab === "shared" && !hasShared ? "mine" : wantedTab;
  const handleSearch = useCallback((q: string) => {
    setQuery(q);
    setSearching(!!q.trim());
    if (!q.trim()) setSearchResults(null);
  }, []);

  useEffect(() => {
    if (!query.trim()) return;
    let stale = false;
    const request = ++searchRequest.current;
    void Promise.resolve().then(async () => {
      if (stale) return;
      setSearching(true);
      try {
        const res = await searchSkills(query, 20, undefined, tenantMode && effectiveTab === "shared" ? {
          tab: "shared", shareSource: shareSource === "all" ? undefined : shareSource,
        } : undefined);
        if (!stale && request === searchRequest.current) setSearchResults(res.results);
      } catch {
        if (!stale && request === searchRequest.current) {
          const q = query.toLowerCase();
          setSearchResults(skills.filter((s) => s.name.toLowerCase().includes(q)
            || (s.display_name ?? "").toLowerCase().includes(q)
            || s.description.toLowerCase().includes(q) || s.id.toLowerCase().includes(q))
            .map((s) => ({ ...s, score: 0, type: "skill" })));
        }
      } finally {
        if (!stale && request === searchRequest.current) setSearching(false);
      }
    });
    return () => { stale = true; };
  }, [query, tenantMode, effectiveTab, shareSource, skills, reloadTick]);

  // Re-fetch when an org is created or deleted from the avatar-menu dialog —
  // otherwise the new/deleted org doesn't appear in tabs until a full reload.
  // Active search also needs to refresh: deleted org's skill rows would stay
  // in searchResults until the user re-typed the query, and clicking one
  // could navigate to a 404 detail page.
  useEffect(() => {
    const handler = () => {
      reloadSkills();
      setReloadTick((n) => n + 1); // 当前页签那份也重取
      if (query.trim()) handleSearch(query);
    };
    window.addEventListener(ORG_MUTATION_EVENT, handler);
    return () => window.removeEventListener(ORG_MUTATION_EVENT, handler);
  }, [reloadSkills, handleSearch, query]);

  useEffect(() => {
    if (!tenantMode) return;
    let stale = false;
    const source = effectiveTab === "shared" ? shareSource : "all";
    fetchSkills(effectiveTab, source === "all" ? undefined : source)
      .then((res) => {
        if (stale) return;
        setTabSkills({ tab: effectiveTab, source, skills: res.skills, total: res.total });
        setTabFailed(null);
      })
      .catch(() => {
        if (!stale) setTabFailed(`${effectiveTab}:${source}`); // 取不到：退回用首屏那份在前端切
      });
    return () => {
      stale = true;
    };
  }, [tenantMode, effectiveTab, shareSource, reloadTick]);
  const activeSource = effectiveTab === "shared" ? shareSource : "all";
  const fromServer = tenantMode && tabSkills?.tab === effectiveTab && tabSkills.source === activeSource ? tabSkills.skills : null;
  // 这个页签的还没到：显示加载中，别先画首屏那份切出来的——精选一多它就是空的，
  // 会闪一下"没有 skill"再冒出来
  const tabPending = tenantMode && fromServer === null && tabFailed !== `${effectiveTab}:${activeSource}`;
  const busy = loading || tabPending;
  const shownTotal = fromServer ? tabSkills!.total : skills.length;
  const visibleSearchResults = searchResults?.filter((r) => {
    if (r.type && r.type !== "skill") return true; // tools/MCP/HTTP aren't org-scoped
    const orgPart = r.id.split("/")[0];
    if (isHidden(orgPart)) return false;
    if (tenantMode && effectiveTab === "shared") {
      const skill = searchResultToSkillSummary(r);
      return skillTab(skill) === "shared" && (activeSource === "all" || r.share_sources?.includes(activeSource));
    }
    return true;
  }) ?? null;
  const showingSearchResults = visibleSearchResults !== null;
  const orgFilteredSkills = (fromServer ?? skills).filter((s) => {
    const orgPart = s.id.split("/")[0];
    // 页签是聚合视图，等价于老的「全部」：用户隐藏的 org（对话框里仍可隐藏）照样过滤
    if (tenantMode) return skillTab(s) === effectiveTab && !isHidden(orgPart)
      && (activeSource === "all" || s.share_sources?.includes(activeSource));
    if (effectiveOrgFilter === "all") return !isHidden(orgPart);
    return s.id.startsWith(effectiveOrgFilter + "/");
  });
  const categories = Array.from(
    new Set([
      ...(effectiveOrgFilter === "all" && !tenantMode ? serverCategories : []),
      ...orgFilteredSkills.map((s) => s.category).filter((c): c is string => !!c),
    ]),
  ).sort();
  const hasUncategorized = orgFilteredSkills.some((s) => !s.category);
  const effectiveCategoryFilter =
    categoryFilter !== "all" &&
    categoryFilter !== UNCATEGORIZED &&
    !categories.includes(categoryFilter)
      ? "all"
      : categoryFilter;

  const sortedSkills = orgFilteredSkills
    .filter((s) => {
      if (installFilter === "all") return true;
      const inst = skillIsInstalled(s);
      return installFilter === "installed" ? inst : !inst;
    })
    .filter((s) => {
      if (effectiveCategoryFilter === "all") return true;
      if (effectiveCategoryFilter === UNCATEGORIZED) return !s.category;
      return s.category === effectiveCategoryFilter;
    });
  const skillById = useMemo(() => new Map([...skills, ...(tabSkills?.skills ?? [])].map((s) => [s.id, s])), [skills, tabSkills]);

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
      {!busy && !error && (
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
            {tenantMode && isOrgAdmin && (
              <Link
                to="/skills/audit"
                className="shrink-0 px-3 py-1.5 rounded-lg text-sm font-medium text-gray-400 hover:text-gray-50 hover:bg-gray-800 transition-colors"
                title="本公司 skill 的分享、转让、删除记录"
              >
                审计
              </Link>
            )}
            {tenantMode && isOrgAdmin && (
              <Link
                to="/skills/company-presets"
                className="shrink-0 px-3 py-1.5 rounded-lg text-sm font-medium text-gray-400 hover:text-gray-50 hover:bg-gray-800 transition-colors"
                title="给本公司每个人自动装上的 skill"
              >
                公司预装
              </Link>
            )}
            {tenantMode && isOrgAdmin && (
              <Link
                to="/skills/pending"
                className="shrink-0 px-3 py-1.5 rounded-lg text-sm font-medium text-gray-400 hover:text-gray-50 hover:bg-gray-800 transition-colors"
                title="原 owner 已离开公司、等你转让或删除的 skill"
              >
                待处理
              </Link>
            )}
            {user && !isLocal && archiveDays > 0 && (
              <Link
                to="/skills/archived"
                className="shrink-0 px-3 py-1.5 rounded-lg text-sm font-medium text-gray-400 hover:text-gray-50 hover:bg-gray-800 transition-colors"
                title="删除的 skill 在这里保留一段时间，可以恢复"
              >
                已归档
              </Link>
            )}
            {tenantMode && isPoolCurator && (
              <Link
                to="/skills/featured-manage"
                className="shrink-0 px-3 py-1.5 rounded-lg text-sm font-medium text-gray-400 hover:text-gray-50 hover:bg-gray-800 transition-colors"
                title="收录、删除本渠道精选，设渠道预装"
              >
                精选管理
              </Link>
            )}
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
            {/* 搜索（小，置于过滤条右侧，按 .pen） */}
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-500" />
              <input
                type="text"
                value={query}
                onChange={(e) => handleSearch(e.target.value)}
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
                            effectiveCategoryFilter === "all"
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
                              effectiveCategoryFilter === c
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
                              effectiveCategoryFilter === UNCATEGORIZED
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
            onClick={() => window.location.reload()}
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
      {!busy && !error && (showingSearchResults ? visibleSearchResults!.length === 0 : sortedSkills.length === 0) && (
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
                onClick={() => handleSearch("")}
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

      {!busy && !error && showingSearchResults && visibleSearchResults!.length > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
          {visibleSearchResults!.map((result) => {
            if (getResultType(result) === "skill") {
              const skill = { ...(skillById.get(result.id) ?? searchResultToSkillSummary(result)), share_sources: result.share_sources };
              return <SkillCard key={result.id} skill={skill} query={query} showShareSources={tenantMode && effectiveTab === "shared"} />;
            }
            return <SearchResultCard key={result.id} result={result} query={query} />;
          })}
        </div>
      )}

      {!busy && !error && !showingSearchResults && sortedSkills.length > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
          {sortedSkills.map((skill) => (
            <SkillCard key={skill.id} skill={skill} query={query} showShareSources={tenantMode && effectiveTab === "shared"} />
          ))}
        </div>
      )}

      {!busy && !error && showingSearchResults && visibleSearchResults!.length > 0 && (
        <p className="text-center text-gray-600 text-sm mt-8">
          搜索结果 {visibleSearchResults!.length} 个
        </p>
      )}

      {!busy && !error && !showingSearchResults && sortedSkills.length > 0 && (
        <p className="text-center text-gray-600 text-sm mt-8">
          共 {shownTotal} 个 Skill，当前显示 {sortedSkills.length} 个
        </p>
      )}
    </div>
  );
}
