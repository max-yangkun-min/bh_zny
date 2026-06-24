import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { Boxes, Database, Layers, PhoneCall, Building2, Upload, Plus, TrendingUp } from "lucide-react";
import {
  fetchSkills,
  fetchStatsSummary,
  fetchStatsTrend,
  fetchStatsByCategory,
  fetchStatsTop,
  fetchOrgs,
} from "../api/client";
import { fetchSolutions } from "../api/solutionClient";
import { fetchResources } from "../api/resourceClient";
import type { SkillSummary, StatsSummary, TrendPoint, CategoryCount, TopSkill } from "../api/types";

const PALETTE = ["#2563eb", "#06b6d4", "#22c55e", "#f59e0b", "#a855f7", "#ef4444", "#64748b"];

function cnNum(n: number): string {
  if (n >= 1e8) return `${(n / 1e8).toFixed(1)}亿`;
  if (n >= 1e4) return `${(n / 1e4).toFixed(1)}万`;
  return n.toLocaleString();
}

function relTime(iso?: string | null): string {
  if (!iso) return "";
  const ms = Date.now() - new Date(iso).getTime();
  const m = Math.floor(ms / 60000);
  if (m < 1) return "刚刚";
  if (m < 60) return `${m} 分钟前`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} 小时前`;
  const d = Math.floor(h / 24);
  if (d < 30) return `${d} 天前`;
  const mo = Math.floor(d / 30);
  return mo < 12 ? `${mo} 个月前` : `${Math.floor(mo / 12)} 年前`;
}

const CARD =
  "rounded-2xl border border-gray-800 bg-gray-900 p-5 light:bg-white";
const TITLE = "text-gray-50";
const SUB = "text-gray-400";

function StatCard({
  icon,
  label,
  value,
  delta,
}: {
  icon: ReactNode;
  label: string;
  value: string;
  delta?: string | null;
}) {
  return (
    <div className={`${CARD} flex-1 min-w-[160px]`}>
      <div className="flex items-center gap-2 mb-3">
        <span className="text-blue-500">{icon}</span>
        <span className={`text-sm ${SUB}`}>{label}</span>
      </div>
      <div className={`text-2xl font-bold ${TITLE}`}>{value}</div>
      {delta != null && delta !== "" && (
        <div className="text-xs mt-1 text-emerald-500 light:text-emerald-600">{delta}</div>
      )}
    </div>
  );
}

function TrendChart({ points }: { points: TrendPoint[] }) {
  const max = Math.max(1, ...points.map((p) => p.count));
  const n = points.length;
  // 没数据 / 只有一个点时画一条贴底的水平基线（横跨整宽），不留空白——单点画不出
  // 趋势，恒贴底；全 0 的正常序列同样落在贴底基线上，符合「即使没数据也显示一条直线」。
  const coords: ReadonlyArray<readonly [number, number]> =
    n >= 2
      ? points.map((p, i) => [(i / (n - 1)) * 100, 38 - (p.count / max) * 34] as const)
      : [
          [0, 38],
          [100, 38],
        ];
  const line = coords.map(([x, y]) => `${x.toFixed(2)},${y.toFixed(2)}`).join(" ");
  const area = `0,40 ${line} 100,40`;
  return (
    <svg viewBox="0 0 100 40" preserveAspectRatio="none" className="w-full h-48">
      <polygon points={area} fill="#2563eb" opacity="0.08" />
      <polyline points={line} fill="none" stroke="#2563eb" strokeWidth="0.8" strokeLinejoin="round" />
    </svg>
  );
}

function Donut({ items }: { items: CategoryCount[] }) {
  const total = items.reduce((s, it) => s + it.count, 0);
  if (total === 0) {
    return <div className={`h-40 flex items-center justify-center text-sm ${SUB}`}>暂无数据</div>;
  }
  let acc = 0;
  const stops = items.map((it, i) => {
    const start = (acc / total) * 360;
    acc += it.count;
    const end = (acc / total) * 360;
    return `${PALETTE[i % PALETTE.length]} ${start.toFixed(1)}deg ${end.toFixed(1)}deg`;
  });
  return (
    <div className="flex items-center gap-6">
      <div
        className="relative h-32 w-32 shrink-0 rounded-full"
        style={{ background: `conic-gradient(${stops.join(",")})` }}
      >
        <div className="absolute inset-[18%] rounded-full bg-gray-900 light:bg-white flex flex-col items-center justify-center">
          <span className={`text-lg font-bold ${TITLE}`}>{cnNum(total)}</span>
          <span className={`text-[10px] ${SUB}`}>累计调用</span>
        </div>
      </div>
      <ul className="flex-1 space-y-2 min-w-0">
        {items.map((it, i) => (
          <li key={it.category} className="flex items-center gap-2 text-sm">
            <span
              className="h-2.5 w-2.5 rounded-full shrink-0"
              style={{ background: PALETTE[i % PALETTE.length] }}
            />
            <span className={`truncate flex-1 ${TITLE}`}>{it.category}</span>
            <span className={SUB}>{Math.round((it.count / total) * 100)}%</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Bars({ rows }: { rows: { label: string; value: number }[] }) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  return (
    <ul className="space-y-3">
      {rows.map((r, i) => (
        <li key={r.label} className="flex items-center gap-3 text-sm">
          <span className={`w-4 text-right font-semibold ${SUB}`}>{i + 1}</span>
          <span className={`w-28 truncate ${TITLE}`}>{r.label}</span>
          <div className="flex-1 h-2 rounded-full bg-gray-800 overflow-hidden">
            <div
              className="h-full rounded-full bg-blue-500"
              style={{ width: `${(r.value / max) * 100}%` }}
            />
          </div>
          <span className={`w-12 text-right ${SUB}`}>{cnNum(r.value)}</span>
        </li>
      ))}
    </ul>
  );
}

export default function DashboardPage() {
  const [skills, setSkills] = useState<SkillSummary[]>([]);
  const [counts, setCounts] = useState({ skills: 0, solutions: 0, resources: 0, orgs: 0 });
  const [summary, setSummary] = useState<StatsSummary | null>(null);
  const [trend, setTrend] = useState<TrendPoint[]>([]);
  const [byCat, setByCat] = useState<CategoryCount[]>([]);
  const [top, setTop] = useState<TopSkill[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    (async () => {
      const [sk, sol, res, orgs, sum, tr, bc, tp] = await Promise.allSettled([
        fetchSkills(),
        fetchSolutions(),
        fetchResources(),
        fetchOrgs(),
        fetchStatsSummary(),
        fetchStatsTrend(),
        fetchStatsByCategory(),
        fetchStatsTop(),
      ]);
      if (!alive) return;
      const skillList = sk.status === "fulfilled" ? sk.value.skills : [];
      setSkills(skillList);
      setCounts({
        skills: sk.status === "fulfilled" ? sk.value.total : 0,
        solutions: sol.status === "fulfilled" ? sol.value.total : 0,
        resources: res.status === "fulfilled" ? res.value.total : 0,
        orgs: orgs.status === "fulfilled" ? orgs.value.orgs.length : 0,
      });
      if (sum.status === "fulfilled") setSummary(sum.value);
      if (tr.status === "fulfilled") setTrend(tr.value.points);
      if (bc.status === "fulfilled") setByCat(bc.value.items);
      if (tp.status === "fulfilled") setTop(tp.value.items);
      setLoading(false);
    })();
    return () => {
      alive = false;
    };
  }, []);

  // 本月新增 skills（用 created_at 现算）
  const newThisMonth = useMemo(() => {
    const now = new Date();
    const start = new Date(now.getFullYear(), now.getMonth(), 1).getTime();
    return skills.filter((s) => s.created_at && new Date(s.created_at).getTime() >= start).length;
  }, [skills]);

  // 部门贡献榜（按 org_display_name 分组）
  const deptRows = useMemo(() => {
    const m = new Map<string, number>();
    for (const s of skills) {
      const k = s.org_display_name || "个人";
      m.set(k, (m.get(k) ?? 0) + 1);
    }
    return [...m.entries()]
      .map(([label, value]) => ({ label, value }))
      .sort((a, b) => b.value - a.value)
      .slice(0, 5);
  }, [skills]);

  // 服务部门数 = 有贡献的不同部门
  const servedDepts = useMemo(
    () => new Set(skills.map((s) => s.org_display_name || "个人")).size,
    [skills],
  );

  // 热门 Skill 排行：top（按调用量）join 名称；为空时回退按安装数
  const skillById = useMemo(() => new Map(skills.map((s) => [s.id, s])), [skills]);
  const hotRows = useMemo(() => {
    if (top.length > 0) {
      return top.map((t) => ({
        label: skillById.get(t.skill_id)?.display_name || t.skill_id.split("/")[1] || t.skill_id,
        value: t.count,
      }));
    }
    return [...skills]
      .sort((a, b) => (b.install_count ?? 0) - (a.install_count ?? 0))
      .slice(0, 6)
      .map((s) => ({ label: s.display_name || s.name, value: s.install_count ?? 0 }));
  }, [top, skills, skillById]);

  // 最新贡献：按 created_at 倒序
  const latest = useMemo(
    () =>
      [...skills]
        .filter((s) => s.created_at)
        .sort((a, b) => new Date(b.created_at!).getTime() - new Date(a.created_at!).getTime())
        .slice(0, 6),
    [skills],
  );

  if (loading) {
    return <div className={`py-20 text-center ${SUB}`}>加载中…</div>;
  }

  const delta =
    summary?.delta_pct != null ? `${summary.delta_pct >= 0 ? "+" : ""}${summary.delta_pct}% 环比` : null;

  return (
    <div className="space-y-6">
      <div>
        <h1 className={`text-2xl font-bold ${TITLE}`}>成果墙</h1>
        <p className={`text-sm mt-1 ${SUB}`}>能力中心当前聚合的成果概览 —— 一眼看清平台价值与贡献。</p>
      </div>

      {/* 顶部统计卡 */}
      <div className="flex flex-wrap gap-4">
        <StatCard icon={<Boxes className="w-4 h-4" />} label="已聚合 Skills" value={cnNum(counts.skills)} delta={newThisMonth > 0 ? `本月 +${newThisMonth}` : null} />
        <StatCard icon={<Layers className="w-4 h-4" />} label="解决方案" value={cnNum(counts.solutions)} />
        <StatCard icon={<Database className="w-4 h-4" />} label="接入资源" value={cnNum(counts.resources)} />
        <StatCard icon={<PhoneCall className="w-4 h-4" />} label="累计调用" value={cnNum(summary?.total_calls ?? 0)} delta={delta} />
        <StatCard icon={<Building2 className="w-4 h-4" />} label="服务部门" value={cnNum(servedDepts)} />
      </div>

      {/* 趋势 + 构成 */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className={`${CARD} lg:col-span-2`}>
          <div className="flex items-center gap-2 mb-3">
            <TrendingUp className="w-4 h-4 text-blue-500" />
            <h2 className={`font-semibold ${TITLE}`}>调用量趋势</h2>
            <span className={`text-xs ${SUB}`}>近 {trend.length} 天 · 累计 {cnNum(summary?.window_calls ?? 0)}</span>
          </div>
          <TrendChart points={trend} />
        </div>
        <div className={CARD}>
          <h2 className={`font-semibold mb-4 ${TITLE}`}>调用构成 · 按分类</h2>
          <Donut items={byCat} />
        </div>
      </div>

      {/* 热门 + 部门榜 */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className={CARD}>
          <h2 className={`font-semibold mb-4 ${TITLE}`}>热门 Skill 排行</h2>
          {hotRows.length ? <Bars rows={hotRows} /> : <p className={`text-sm ${SUB}`}>暂无数据</p>}
        </div>
        <div className={CARD}>
          <h2 className={`font-semibold mb-4 ${TITLE}`}>贡献榜 · 部门</h2>
          {deptRows.length ? <Bars rows={deptRows} /> : <p className={`text-sm ${SUB}`}>暂无数据</p>}
        </div>
      </div>

      {/* 最新贡献 + 快捷入口 */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className={`${CARD} lg:col-span-2`}>
          <h2 className={`font-semibold mb-4 ${TITLE}`}>最新贡献</h2>
          <ul className="divide-y divide-gray-800">
            {latest.map((s) => {
              const [org, name] = s.id.split("/");
              return (
                <li key={s.id} className="flex items-center gap-3 py-2.5 text-sm">
                  <span className="flex h-7 w-7 items-center justify-center rounded-full bg-blue-500/15 text-blue-500 text-xs font-semibold shrink-0">
                    {(s.org_display_name || "个").slice(0, 1)}
                  </span>
                  <span className={`flex-1 min-w-0 truncate ${TITLE}`}>
                    <span className={SUB}>{s.org_display_name || "个人"} 发布了 </span>
                    <Link to={`/skills/${org}/${name}`} className="hover:text-blue-500">
                      「{s.display_name || s.name}」
                    </Link>
                  </span>
                  <span className={`shrink-0 ${SUB}`}>{relTime(s.created_at)}</span>
                </li>
              );
            })}
            {!latest.length && <li className={`py-2.5 text-sm ${SUB}`}>暂无贡献</li>}
          </ul>
        </div>
        <div className={CARD}>
          <h2 className={`font-semibold mb-4 ${TITLE}`}>快捷入口</h2>
          <div className="grid grid-cols-2 gap-3">
            <Link to="/upload" className="flex flex-col items-center gap-2 rounded-xl border border-gray-800 p-4 hover:border-blue-500 transition-colors">
              <Plus className="w-5 h-5 text-blue-500" />
              <span className={`text-sm ${TITLE}`}>新建 Skill</span>
            </Link>
            <Link to="/solutions/upload" className="flex flex-col items-center gap-2 rounded-xl border border-gray-800 p-4 hover:border-blue-500 transition-colors">
              <Upload className="w-5 h-5 text-blue-500" />
              <span className={`text-sm ${TITLE}`}>上传解决方案</span>
            </Link>
          </div>
        </div>
      </div>
    </div>
  );
}
