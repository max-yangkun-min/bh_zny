import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Store,
  Upload,
  Database,
  Wrench,
  Package,
  Layers,
  ServerCog,
  Star,
  ChevronDown,
  ChevronUp,
} from "lucide-react";
import { useAuth } from "../AuthContext";
import { useRuntime } from "../RuntimeContext";
import GlobalSearch from "../components/GlobalSearch";
import { fetchSkills, fetchMySkills, fetchRecentSkills, type RecentSkill } from "../api/client";
import { fetchSolutions } from "../api/solutionClient";
import { fetchResources } from "../api/resourceClient";
import type { SkillSummary } from "../api/types";
import type { ResourceItem } from "../api/resourceTypes";
import { testTone } from "../api/testState";

// 普通用户首页（个人化）——区别于「全局看板」(admin)。按设计图：问候 + 搜索 +
// 快捷入口 + 最近使用 + 我发布的 Skill + 我的概览 + 资源健康。
function greeting(): string {
  const h = new Date().getHours();
  if (h < 6) return "凌晨好";
  if (h < 12) return "上午好";
  if (h < 14) return "中午好";
  if (h < 18) return "下午好";
  return "晚上好";
}

const QUICK = [
  { to: "/skills", icon: Store, title: "逛 Skill 商店", desc: "浏览与安装技能" },
  { to: "/solutions/upload", icon: Upload, title: "上传方案", desc: "打包业务工作台" },
  { to: "/tools/register", icon: Wrench, title: "配置工具", desc: "注册 HTTP / MCP" },
  { to: "/data-sources/register", icon: Database, title: "接入数据源", desc: "连接库与服务" },
];

const cnNum = (n: number) => (n >= 10000 ? `${(n / 10000).toFixed(1)} 万` : String(n));

export default function HomePage() {
  const { user } = useAuth();
  const { isLocal } = useRuntime();
  const userId = user?.id;
  const [published, setPublished] = useState<SkillSummary[]>([]);
  const [publishedTotal, setPublishedTotal] = useState(0);
  const [installedTotal, setInstalledTotal] = useState(0);
  const [solutionTotal, setSolutionTotal] = useState(0);
  const [resources, setResources] = useState<ResourceItem[]>([]);
  const [recent, setRecent] = useState<RecentSkill[]>([]);
  const [loading, setLoading] = useState(true);
  const [showAllRes, setShowAllRes] = useState(false);

  useEffect(() => {
    let alive = true;
    (async () => {
      const [mine, installed, sol, res, rc] = await Promise.allSettled([
        userId && !isLocal ? fetchSkills({ tab: "mine", sort: "calls", limit: 5 }) : null,
        userId && !isLocal ? fetchMySkills() : null,
        fetchSolutions(),
        fetchResources(),
        fetchRecentSkills(4),
      ]);
      if (!alive) return;
      const owned = mine.status === "fulfilled" ? mine.value : null;
      setPublished(owned?.skills ?? []);
      setPublishedTotal(owned?.total ?? 0);
      setInstalledTotal(installed.status === "fulfilled" ? installed.value?.total ?? 0 : 0);
      if (sol.status === "fulfilled") setSolutionTotal(sol.value.total);
      if (res.status === "fulfilled") setResources(res.value.items);
      if (rc.status === "fulfilled") setRecent(rc.value.items);
      setLoading(false);
    })();
    return () => {
      alive = false;
    };
  }, [userId, isLocal]);

  const resAbnormal = resources.filter((r) => r.last_test_ok === false).length;

  const name = user?.display_name?.trim() || user?.username?.trim() || "";

  return (
    <div className="space-y-6">
      {/* 问候 */}
      <div>
        <h1 className="text-2xl font-bold text-gray-50">
          {greeting()}，{name} <span className="align-middle">👋</span>
        </h1>
        <p className="mt-1 text-sm text-gray-400">想做点什么？搜个能力，或从下面快速开始。</p>
      </div>

      {/* 聚合搜索（技能 + 解决方案 + 资源，分组下拉） */}
      <GlobalSearch />

      {/* 快捷入口 */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        {QUICK.map(({ to, icon: Icon, title, desc }) => (
          <Link
            key={to}
            to={to}
            className="flex items-center gap-3 rounded-xl border border-gray-800 bg-gray-900 p-4 transition-colors hover:border-blue-500/60"
          >
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-blue-500/10 text-blue-400">
              <Icon className="h-5 w-5" />
            </span>
            <span className="min-w-0">
              <span className="block text-sm font-semibold text-gray-100">{title}</span>
              <span className="block truncate text-xs text-gray-500">{desc}</span>
            </span>
          </Link>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        {/* 左列（flex-col 让底部卡片可拉伸，与右列底边对齐） */}
        <div className="flex flex-col gap-6 lg:col-span-2">
          {/* 最近使用 */}
          <section className="rounded-2xl border border-gray-800 bg-gray-900 p-5">
            <div className="mb-4 flex items-center justify-between">
              <h2 className="font-semibold text-gray-50">最近使用</h2>
              <Link to="/skills" className="text-xs text-blue-400 hover:text-blue-300">查看全部</Link>
            </div>
            {loading ? (
              <SkeletonRows />
            ) : recent.length === 0 ? (
              <Empty text="还没用过 Skill，去 Skill 商店逛逛" />
            ) : (
              <ul className="divide-y divide-gray-800">
                {recent.map((s) => (
                  <li key={s.skill_id} className="flex items-center gap-3 py-2.5">
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-blue-500/10 text-blue-400">
                      <Package className="h-4 w-4" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-sm font-medium text-gray-100">{s.display_name || s.skill_id}</div>
                      <div className="truncate text-xs text-gray-500">{s.org_display || "—"}</div>
                    </div>
                    <Link
                      to={`/skills/${s.skill_id}`}
                      className="shrink-0 rounded-lg border border-gray-700 px-3 py-1 text-xs text-gray-300 transition-colors hover:bg-gray-800"
                    >
                      打开
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {/* 我发布的 Skill —— flex-1 撑到左列底，使下边界与右列「资源健康」平齐 */}
          <section className="flex flex-1 flex-col rounded-2xl border border-gray-800 bg-gray-900 p-5">
            <div className="mb-4 flex items-center justify-between">
              <h2 className="flex items-center gap-2 font-semibold text-gray-50">
                <Package className="h-4 w-4 text-blue-400" /> 我发布的 Skill
              </h2>
              <Link to="/skills" className="text-xs text-blue-400 hover:text-blue-300">管理全部</Link>
            </div>
            {loading ? (
              <SkeletonRows />
            ) : published.length === 0 ? (
              <Empty text="你还没发布过 Skill" />
            ) : (
              <ul className="divide-y divide-gray-800">
                {published.map((s) => (
                  <li key={s.id} className="flex items-center gap-3 py-2.5">
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-blue-500/10 text-blue-400">
                      <Package className="h-4 w-4" />
                    </span>
                    <Link to={`/skills/${s.id}`} className="min-w-0 flex-1 hover:underline">
                      <div className="truncate text-sm font-medium text-gray-100">{s.display_name || s.name}</div>
                      {s.updated_at && (
                        <div className="truncate text-xs text-gray-500">已发布</div>
                      )}
                    </Link>
                    <span className="shrink-0 text-right">
                      <span className="block text-sm font-semibold text-blue-300">{cnNum(s.call_count ?? 0)}</span>
                      <span className="block text-[11px] text-gray-500">调用</span>
                    </span>
                    <span className="flex shrink-0 items-center gap-1 text-xs text-amber-400">
                      <Star className="h-3.5 w-3.5 fill-current" /> {s.install_count ?? 0}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>

        {/* 右列 */}
        <div className="flex flex-col gap-6">
          {/* 我的概览 */}
          <section>
            <h2 className="mb-4 font-semibold text-gray-50">我的概览</h2>
            <div className="grid grid-cols-2 gap-4">
              <OverviewTile icon={<Package className="h-4 w-4" />} value={installedTotal} label="已装技能" />
              <OverviewTile icon={<Layers className="h-4 w-4" />} value={solutionTotal} label="解决方案" />
              <OverviewTile
                icon={<ServerCog className="h-4 w-4" />}
                value={resources.length}
                label="已配资源"
                badge={resAbnormal > 0 ? `${resAbnormal} 异常` : undefined}
              />
              <OverviewTile icon={<Upload className="h-4 w-4" />} value={publishedTotal} label="已发布 Skill" />
            </div>
          </section>

          {/* 资源健康 —— flex-1 撑到右列底，与左列「我发布的 Skill」平齐 */}
          <section className="flex flex-1 flex-col rounded-2xl border border-gray-800 bg-gray-900 p-5">
            <div className="mb-4 flex items-center justify-between">
              <h2 className="font-semibold text-gray-50">资源健康</h2>
              {resAbnormal > 0 && (
                <span className="rounded bg-red-500/15 px-1.5 py-0.5 text-[11px] font-medium text-red-400 light:bg-red-100 light:text-red-700">
                  {resAbnormal} 异常
                </span>
              )}
            </div>
            {loading ? (
              <SkeletonRows />
            ) : resources.length === 0 ? (
              <Empty text="还没接入资源" />
            ) : (
              <>
                <ul className="divide-y divide-gray-800">
                  {(showAllRes ? resources : resources.slice(0, 5)).map((r) => (
                    <li key={r.id} className="flex items-center gap-3 py-2.5">
                      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-gray-800 text-gray-400">
                        <Database className="h-4 w-4" />
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-sm font-medium text-gray-100">{r.name}</div>
                        <div className="truncate text-xs text-gray-500">
                          {[r.driver || r.subtype, r.type].filter(Boolean).join(" · ")}
                        </div>
                      </div>
                      <HealthPill ok={r.last_test_ok} level={r.last_test_level} />
                    </li>
                  ))}
                </ul>
                {resources.length > 5 && (
                  <button
                    type="button"
                    onClick={() => setShowAllRes((v) => !v)}
                    className="mt-3 flex w-full items-center justify-center gap-1 rounded-lg border border-gray-800 py-2 text-xs font-medium text-gray-400 transition-colors hover:bg-gray-800/60 hover:text-gray-200"
                  >
                    {showAllRes ? (
                      <>收起 <ChevronUp className="h-3.5 w-3.5" /></>
                    ) : (
                      <>展开全部（{resources.length}）<ChevronDown className="h-3.5 w-3.5" /></>
                    )}
                  </button>
                )}
              </>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}

function OverviewTile({
  icon,
  value,
  label,
  badge,
}: {
  icon: React.ReactNode;
  value: number;
  label: string;
  badge?: string;
}) {
  return (
    <div className="relative rounded-2xl border border-gray-800 bg-gray-900 p-4">
      <div className="flex items-center justify-between">
        <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-blue-500/10 text-blue-400">{icon}</span>
        {badge && (
          <span className="rounded bg-red-500/15 px-1.5 py-0.5 text-[10px] font-medium text-red-400 light:bg-red-100 light:text-red-700">
            {badge}
          </span>
        )}
      </div>
      <div className="mt-3 truncate text-2xl font-bold text-gray-50">{cnNum(value)}</div>
      <div className="truncate text-xs text-gray-500">{label}</div>
    </div>
  );
}

function HealthPill({ ok, level }: { ok?: boolean | null; level?: string | null }) {
  const tone = testTone(level, ok);
  if (tone === "ok")
    return (
      <span className="shrink-0 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[11px] text-emerald-400 light:bg-emerald-100 light:text-emerald-700">
        ● 已连接
      </span>
    );
  if (tone === "warn")
    return (
      <span className="shrink-0 rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] text-amber-400 light:bg-amber-100 light:text-amber-700">
        ● 可达但异常
      </span>
    );
  if (tone === "fail")
    return (
      <span className="shrink-0 rounded-full bg-red-500/15 px-2 py-0.5 text-[11px] text-red-400 light:bg-red-100 light:text-red-700">
        ● 连接失败
      </span>
    );
  if (tone === "skip")
    return (
      <span className="shrink-0 rounded-full bg-blue-500/15 px-2 py-0.5 text-[11px] text-blue-400 light:bg-blue-100 light:text-blue-700">
        ● 无需测试
      </span>
    );
  return (
    <span className="shrink-0 rounded-full bg-gray-800 px-2 py-0.5 text-[11px] text-gray-400">● 未测试</span>
  );
}

function SkeletonRows() {
  return (
    <div className="space-y-3">
      {Array.from({ length: 3 }).map((_, i) => (
        <div key={i} className="h-9 animate-pulse rounded-lg bg-gray-800" />
      ))}
    </div>
  );
}

function Empty({ text }: { text: string }) {
  return <p className="py-6 text-center text-sm text-gray-500">{text}</p>;
}
