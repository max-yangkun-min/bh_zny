import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Boxes, Layers, Users, Package, Upload, Search } from "lucide-react";
import { fetchSolutionOrgs, fetchSolutions } from "../api/solutionClient";
import type { SolutionOrg, SolutionSummary } from "../api/solutionTypes";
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
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
      <div className="mb-8 flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="flex items-center gap-3">
            <div className="rounded-lg bg-indigo-500/20 p-2.5">
              <Boxes className="h-6 w-6 text-indigo-300" />
            </div>
            <h1 className="text-3xl font-bold text-gray-50">解决方案</h1>
          </div>
          <p className="mt-2 text-base text-gray-400">
            按业务工作台打包的「解决方案」：含角色、内置 skill、初始化脚本
          </p>
        </div>
        {canUpload && (
          <Link
            to="/solutions/upload"
            className="inline-flex items-center gap-2 rounded-lg bg-indigo-500 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-400 transition-colors"
          >
            <Upload className="h-4 w-4" />
            上传解决方案
          </Link>
        )}
      </div>

      <div className="mb-6 flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[240px] max-w-xl">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-500" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索名称、描述或标识..."
            className="w-full rounded-lg border border-gray-800 bg-gray-900 py-2 pl-10 pr-3 text-sm text-gray-100 placeholder:text-gray-600 focus:border-indigo-500 focus:outline-none"
          />
        </div>
        {orgs.length > 1 && (
          <div className="ml-auto flex flex-wrap items-center gap-1 rounded-lg border border-gray-800 bg-gray-900 p-1 text-sm">
            <OrgPill
              active={activeOrg === ORG_ALL}
              onClick={() => setActiveOrg(ORG_ALL)}
              label="全部"
            />
            {orgs.map((o) => (
              <OrgPill
                key={o.id}
                active={activeOrg === o.id}
                onClick={() => setActiveOrg(o.id)}
                label={o.display_name}
              />
            ))}
          </div>
        )}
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

function OrgPill({
  active,
  onClick,
  label,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
}) {
  return (
    <button
      onClick={onClick}
      className={`px-3 py-1.5 rounded-md transition-colors ${
        active
          ? "bg-indigo-500 text-white"
          : "text-gray-400 hover:text-gray-100"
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
      className="group relative flex h-full flex-col rounded-xl border border-gray-800 bg-gray-900 p-5 transition-colors hover:border-indigo-500/60"
    >
      <div className="mb-3 flex items-start justify-between gap-3">
        <div className="flex items-center gap-2 min-w-0">
          <div className="rounded-md bg-indigo-500/15 p-1.5">
            <Layers className="h-4 w-4 text-indigo-300" />
          </div>
          <h3 className="truncate text-base font-semibold text-gray-50">{solution.name}</h3>
        </div>
        <span className="shrink-0 rounded-full bg-indigo-500/20 px-2 py-0.5 text-xs font-medium text-indigo-300">
          {solution.org_display_name || solution.org}
        </span>
      </div>

      <p className="mb-4 line-clamp-3 flex-1 text-sm text-gray-400">{solution.description || "—"}</p>

      <div className="flex flex-wrap items-center gap-3 text-xs text-gray-500">
        <span className="inline-flex items-center gap-1">
          <Users className="h-3.5 w-3.5" /> {solution.role_count} 个角色
        </span>
        <span className="inline-flex items-center gap-1">
          <Package className="h-3.5 w-3.5" /> {solution.builtin_skill_count} 个内置 skill
        </span>
        {solution.version && (
          <span className="ml-auto rounded bg-gray-800 px-1.5 py-0.5 font-mono text-[10px] text-gray-400">
            v{solution.version}
          </span>
        )}
      </div>
    </Link>
  );
}
