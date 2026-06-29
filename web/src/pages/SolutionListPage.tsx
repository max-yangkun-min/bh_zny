import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import PageHeader, { headerActionClass } from "../components/PageHeader";
import { Layers, Users, Package, Upload, Search, Star } from "lucide-react";
import { fetchSolutionOrgs, fetchSolutions, solutionLogoUrl } from "../api/solutionClient";
import type { DeployStatus, SolutionOrg, SolutionSummary } from "../api/solutionTypes";
import { useAuth } from "../AuthContext";

const ORG_ALL = "__all__";

export default function SolutionListPage() {
  // In no-OAuth mode anyone can write, so the upload entry is always shown.
  // With OAuth, require a logged-in user before showing an entry that would 401.
  const { user, authEnabled } = useAuth();
  const canUpload = !authEnabled || !!user;

  const [solutions, setSolutions] = useState<SolutionSummary[]>([]);
  const [orgs, setOrgs] = useState<SolutionOrg[]>([]);
  const [activeOrg, setActiveOrg] = useState<string>(ORG_ALL);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  useEffect(() => {
    // No setLoading(true) here — initial useState already starts loading=true,
    // and the empty dep array means this effect only fires once. Adding the
    // setter trips react-hooks/set-state-in-effect for no behavioral benefit.
    let alive = true;
    Promise.all([fetchSolutions(), fetchSolutionOrgs()])
      .then(([list, orgResp]) => {
        if (!alive) return;
        setSolutions(list.solutions);
        setOrgs(orgResp.org_options ?? []);
        setError(null);
      })
      .catch((err) => alive && setError(err.message))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, []);

  const filtered = useMemo(() => {
    let list = solutions;
    if (activeOrg !== ORG_ALL) list = list.filter((s) => s.org === activeOrg);
    if (query.trim()) {
      const q = query.trim().toLowerCase();
      list = list.filter(
        (s) =>
          s.name.toLowerCase().includes(q) ||
          s.description.toLowerCase().includes(q) ||
          s.id.toLowerCase().includes(q),
      );
    }
    return list;
  }, [solutions, activeOrg, query]);

  return (
    <div>
      <PageHeader
        title="解决方案"
        subtitle="按业务工作台打包的方案：含角色、内置 skill、初始化脚本。"
        action={
          canUpload && (
            <Link to="/solutions/upload" className={headerActionClass}>
              <Upload className="h-4 w-4" />
              <span>上传解决方案</span>
            </Link>
          )
        }
      />

      <div className="mb-6 flex flex-wrap items-center gap-3">
        {/* 过滤 tab 与 Skill 商店同款：透明行 + 浅蓝选中 +「全部 / 我的 ｜ 其他 org」结构 */}
        {orgs.length > 1 && (
          <div className="flex flex-wrap items-center gap-1 text-sm">
            <OrgPill
              active={activeOrg === ORG_ALL}
              onClick={() => setActiveOrg(ORG_ALL)}
              label="全部"
              variant="meta"
            />
            {orgs
              .filter((o) => o.display_name === "我的")
              .map((o) => (
                <OrgPill
                  key={o.id}
                  active={activeOrg === o.id}
                  onClick={() => setActiveOrg(o.id)}
                  label={o.display_name}
                  variant="mine"
                />
              ))}
            {orgs.some((o) => o.display_name === "我的") &&
              orgs.some((o) => o.display_name !== "我的") && (
                <span aria-hidden className="ml-1 mr-1 h-4 w-px bg-gray-700/80 light:bg-gray-300" />
              )}
            {orgs
              .filter((o) => o.display_name !== "我的")
              .map((o) => (
                <OrgPill
                  key={o.id}
                  active={activeOrg === o.id}
                  onClick={() => setActiveOrg(o.id)}
                  label={o.display_name}
                  variant="org"
                />
              ))}
          </div>
        )}
        {/* 单 org 时占满整行；多 org 时靠右、定宽，对齐 .pen */}
        <div className={`relative min-w-[240px] ${orgs.length > 1 ? "ml-auto w-72" : "flex-1 max-w-xl"}`}>
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-500" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索名称、描述或标识..."
            className="w-full rounded-lg border border-gray-800 bg-gray-900 py-2 pl-10 pr-3 text-sm text-gray-100 placeholder:text-gray-600 focus:border-blue-500 focus:outline-none"
          />
        </div>
      </div>

      {loading && <p className="text-gray-500">加载中...</p>}
      {error && (
        <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-4 text-red-300">
          加载失败：{error}
        </div>
      )}
      {!loading && !error && filtered.length === 0 && (
        <div className="rounded-lg border border-dashed border-gray-800 bg-gray-900/50 py-16 text-center text-gray-500">
          {solutions.length === 0
            ? "还没有解决方案，请先用 scripts/seed_solutions.py 灌入示例或上传一个 zip"
            : "没有符合条件的解决方案"}
        </div>
      )}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {filtered.map((s) => (
          <SolutionCard key={s.id} solution={s} />
        ))}
      </div>
    </div>
  );
}

// 样式与 SkillListPage 的过滤 tab 一致：meta(全部)/org=蓝、我的=绿，选中浅底色，未选灰字。
function OrgPill({
  active,
  onClick,
  label,
  variant,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
  variant: "meta" | "mine" | "org";
}) {
  const activeCls =
    variant === "mine"
      ? "bg-emerald-500/20 text-emerald-300 light:bg-emerald-100 light:text-emerald-700"
      : "bg-blue-500/20 text-blue-300 light:bg-blue-100 light:text-blue-700";
  const inactiveCls =
    variant === "org"
      ? "text-gray-400 hover:text-gray-50 hover:bg-gray-800"
      : "text-gray-300 hover:text-gray-50 hover:bg-gray-800";
  const weight = variant === "org" ? "" : "font-medium";
  return (
    <button
      onClick={onClick}
      aria-pressed={active}
      className={`shrink-0 rounded-lg px-3 py-1.5 text-sm transition-colors ${weight} ${
        active ? activeCls : inactiveCls
      }`}
    >
      {label}
    </button>
  );
}

function SolutionCard({ solution }: { solution: SolutionSummary }) {
  const [org, name] = solution.id.split("/");

  return (
    <Link
      to={`/solutions/${encodeURIComponent(org)}/${encodeURIComponent(name)}`}
      className="group relative flex h-full flex-col rounded-xl border border-gray-800 bg-gray-900 p-5 transition-colors hover:border-blue-500/60"
    >
      <div className="mb-3 flex items-start justify-between gap-3">
        <div className="flex items-center gap-2 min-w-0">
          {solution.logo_path ? (
            <img
              src={solutionLogoUrl(org, name)}
              alt=""
              className="h-7 w-7 shrink-0 rounded-md object-contain bg-white/5"
            />
          ) : (
            <div className="rounded-md bg-blue-500/15 p-1.5">
              <Layers className="h-4 w-4 text-blue-300" />
            </div>
          )}
          <h3 className="truncate text-base font-semibold text-gray-50">{solution.name}</h3>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          {(solution.install_required || solution.deploy_status) && (
            <SolutionStatusBadge status={solution.deploy_status ?? "draft"} />
          )}
          <span className="rounded-full bg-blue-500/20 px-2 py-0.5 text-xs font-medium text-blue-300">
            {solution.org_display_name || solution.org}
          </span>
        </div>
      </div>

      <p className="mb-4 line-clamp-3 flex-1 text-sm text-gray-400">{solution.description || "—"}</p>

      <div className="flex flex-wrap items-center gap-3 text-xs text-gray-500">
        <span className="inline-flex items-center gap-1">
          <Users className="h-3.5 w-3.5" /> {solution.role_count} 个角色
        </span>
        <span className="inline-flex items-center gap-1">
          <Package className="h-3.5 w-3.5" /> {solution.builtin_skill_count} 个内置 skill
        </span>
        <span className="inline-flex items-center gap-1" title="安装量（= star 数）">
          <Star className="h-3.5 w-3.5" /> {solution.install_count ?? 0} 安装
        </span>
        {solution.installed && (
          <span className="inline-flex items-center gap-1 text-amber-300">
            <Star className="h-3.5 w-3.5 fill-amber-300" /> 已安装
          </span>
        )}
        {solution.version && (
          <span className="ml-auto rounded bg-gray-800 px-1.5 py-0.5 font-mono text-[10px] text-gray-400">
            v{solution.version}
          </span>
        )}
      </div>
    </Link>
  );
}

function SolutionStatusBadge({ status }: { status: DeployStatus }) {
  const view = (() => {
    switch (status) {
      case "running":
        return { label: "运行中", dot: "bg-emerald-400", cls: "bg-emerald-500/15 text-emerald-300" };
      case "error":
        return { label: "异常", dot: "bg-red-400", cls: "bg-red-500/15 text-red-300" };
      case "stopped":
        return { label: "已停用", dot: "bg-gray-400", cls: "bg-gray-700/40 text-gray-300" };
      case "draft":
        return { label: "未上线", dot: "bg-gray-500", cls: "bg-gray-700/40 text-gray-400" };
      default:
        return { label: "启动中", dot: "bg-amber-400 animate-pulse", cls: "bg-amber-500/15 text-amber-300" };
    }
  })();
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${view.cls}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${view.dot}`} /> {view.label}
    </span>
  );
}
