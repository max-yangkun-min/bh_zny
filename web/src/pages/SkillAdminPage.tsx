import { useEffect, useMemo, useState } from "react";
import { Link, Navigate, NavLink, Outlet, useLocation } from "react-router-dom";
import { Loader2, Search } from "lucide-react";
import PageHeader from "../components/PageHeader";
import Select from "../components/Select";
import { EmbeddedPage, tableClass, tableWrapClass, theadClass } from "../components/pageStyles";
import { useConfirm } from "../components/useConfirm";
import { usePrompt } from "../components/usePrompt";
import { deleteSkill, fetchCompanySkills, fetchSkillAdminRoles, transferSkillOwner } from "../api/client";
import type { CompanySkillEntry, SkillAdminRoles } from "../api/types";
import { useRuntime } from "../RuntimeContext";

/** 「Skill 管理」：管理员的入口都在这，Skill 商店只留给「用」。
 *  按身份分块：本公司（组织管理员）、本渠道（渠道管理员 / 平台管理员），只有一种身份就只出一块。 */
export default function SkillAdminPage() {
  const [roles, setRoles] = useState<SkillAdminRoles | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { pathname } = useLocation();

  // 每次换子页都重取：处理完待处理，角标要跟着变
  useEffect(() => {
    fetchSkillAdminRoles()
      .then(setRoles)
      .catch((err) => setError(err instanceof Error ? err.message : "加载失败"));
  }, [pathname]);

  if (error) return <p className="py-16 text-center text-red-400">{error}</p>;
  if (!roles) {
    return (
      <div className="flex items-center justify-center gap-2 py-16 text-sm text-gray-400">
        <Loader2 className="w-4 h-4 animate-spin" /> 加载中...
      </div>
    );
  }
  if (!roles.org_admin && !roles.pool_curator) {
    return <p className="py-16 text-center text-gray-400">你没有 Skill 管理权限。</p>;
  }
  if (pathname.replace(/\/$/, "") === "/skill-admin") {
    return <Navigate replace to={roles.org_admin ? "company" : "featured"} />;
  }

  const item = ({ isActive }: { isActive: boolean }) =>
    `flex items-center rounded-lg px-2.5 py-[7px] text-sm transition-colors ${
      isActive ? "bg-primary/10 text-primary font-semibold" : "text-gray-200 hover:bg-gray-800/60"
    }`;
  const group = "px-2.5 pt-2.5 pb-1 text-xs text-gray-500";
  return (
    <div>
      <PageHeader title="Skill 管理" subtitle="管理你负责范围内的 Skill。日常浏览、安装请去「Skill 商店」。" />
      <div className="flex flex-col gap-6 lg:flex-row">
      <nav className="lg:w-[180px] shrink-0" aria-label="Skill 管理">
        {roles.org_admin && (
          <>
            <div className={group}>本公司</div>
            <NavLink to="company" className={item}>全部 Skill</NavLink>
            <NavLink to="pending" className={item}>
              待处理
              {roles.pending > 0 && (
                <span className="ml-auto rounded-full bg-red-500 px-[7px] py-px text-[11px] font-medium text-white">{roles.pending}</span>
              )}
            </NavLink>
            <NavLink to="company-presets" className={item}>公司预装</NavLink>
            <NavLink to="audit" className={item}>审计</NavLink>
            <NavLink to="company-archived" className={item}>已删除</NavLink>
          </>
        )}
        {roles.pool_curator && (
          <>
            <div className={group}>本渠道</div>
            <NavLink to="featured" className={item}>精选管理</NavLink>
            <NavLink to="pool-archived" className={item}>已删除</NavLink>
          </>
        )}
      </nav>
      <div className="flex-1 min-w-0">
        <EmbeddedPage.Provider value>
          <Outlet />
        </EmbeddedPage.Provider>
      </div>
      </div>
    </div>
  );
}

function scopeLabel(s: CompanySkillEntry["scopes"][number]): string {
  const where = s.scope_type === "org" ? "全公司" : s.name || "小组";
  return `${where} · ${s.permission === "write" ? "可写" : "可读"}`;
}

function since(iso: string | null): string {
  if (!iso) return "";
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  return Number.isNaN(days) ? "" : days <= 0 ? "今天" : `${days} 天前`;
}

type ShareFilter = "all" | "org" | "team" | "none";

/** 本公司全部 skill：替代原来商店里「管理员可见」的卡片。看清谁建的、分享到哪，在行内转让 / 删除。 */
export function CompanySkillsPage() {
  const [entries, setEntries] = useState<CompanySkillEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [share, setShare] = useState<ShareFilter>("all");
  const [owner, setOwner] = useState("");
  const { archiveDays } = useRuntime();
  const { confirm, dialog: confirmDialog } = useConfirm();
  const { prompt, dialog: promptDialog } = usePrompt();

  const fetchAll = () =>
    fetchCompanySkills()
      .then(setEntries)
      .catch((err) => {
        setEntries([]);
        setError(err instanceof Error ? err.message : "加载失败");
      })
      .finally(() => setLoading(false));
  useEffect(() => {
    void fetchAll();
  }, []);

  const counts = useMemo(() => ({
    all: entries.length,
    org: entries.filter((e) => e.scopes.some((s) => s.scope_type === "org")).length,
    team: entries.filter((e) => e.scopes.length > 0 && e.scopes.every((s) => s.scope_type === "team")).length,
    none: entries.filter((e) => e.scopes.length === 0).length,
  }), [entries]);

  const shown = entries.filter((e) => {
    const q = query.trim().toLowerCase();
    if (q && ![e.display_name, e.skill_id, e.owner ?? ""].some((v) => v.toLowerCase().includes(q))) return false;
    if (owner && e.owner !== owner) return false;
    if (share === "org") return e.scopes.some((s) => s.scope_type === "org");
    if (share === "team") return e.scopes.length > 0 && e.scopes.every((s) => s.scope_type === "team");
    if (share === "none") return e.scopes.length === 0;
    return true;
  });

  async function act(e: CompanySkillEntry, run: () => Promise<void>) {
    setBusy(e.skill_id);
    setError(null);
    try {
      await run();
      await fetchAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusy(null);
    }
  }

  async function transfer(e: CompanySkillEntry) {
    const to = await prompt({
      title: `转让「${e.display_name}」`,
      hint: "交给本公司的另一位同事（对方需要登录过一次）。转让后由对方管理分享和删除，分享范围不变。",
      placeholder: "对方的用户名",
      confirmText: "转让",
    });
    if (!to?.trim()) return;
    const [org, name] = e.skill_id.split("/");
    await act(e, () => transferSkillOwner(org, name, to.trim()));
  }

  async function remove(e: CompanySkillEntry) {
    const go = await confirm({
      title: "删除 Skill",
      message: `删除「${e.display_name}」？分享给同事的也会一起看不到。${archiveDays > 0 ? `删除后进入「已删除」，${archiveDays} 天内可以恢复。` : ""}`,
      confirmText: "删除",
      danger: true,
    });
    if (!go) return;
    const [org, name] = e.skill_id.split("/");
    await act(e, () => deleteSkill(org, name));
  }

  const owners = useMemo(() => [...new Set(entries.map((e) => e.owner).filter((o): o is string => !!o))].sort(), [entries]);
  const stat = (k: ShareFilter, label: string) => (
    <button
      key={k}
      onClick={() => setShare(share === k ? "all" : k)}
      className={`flex-1 min-w-[8rem] rounded-[10px] border px-3.5 py-2.5 text-left transition-colors ${
        share === k && k !== "all" ? "border-blue-500 bg-blue-500/10" : "border-gray-700 hover:border-gray-500"
      }`}
    >
      <div className="text-xl font-bold leading-7 text-gray-50">{counts[k]}</div>
      <div className="text-xs text-gray-400">{label}</div>
    </button>
  );

  return (
    <div>
      {confirmDialog}
      {promptDialog}
      <div className="mb-3.5 flex flex-wrap gap-3">
        {stat("all", "本公司 Skill")}
        {stat("org", "已分享到全公司")}
        {stat("team", "只分享到小组")}
        {stat("none", "未分享")}
      </div>
      <div className="mb-2.5 flex flex-wrap items-center gap-2">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-500" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="按名称或所有者搜索"
            className="w-56 rounded-lg border border-gray-700 bg-gray-900 py-1.5 pl-8 pr-3 text-[13px] text-gray-100 placeholder:text-gray-500 focus:border-blue-500 focus:outline-none"
          />
        </div>
        <Select value={share} onChange={(e) => setShare(e.target.value as ShareFilter)} aria-label="分享状态">
          <option value="all">全部分享状态</option>
          <option value="org">已分享到全公司</option>
          <option value="team">只分享到小组</option>
          <option value="none">未分享</option>
        </Select>
        <Select value={owner} onChange={(e) => setOwner(e.target.value)} aria-label="所有者">
          <option value="">全部所有者</option>
          {owners.map((o) => <option key={o} value={o}>{o}</option>)}
        </Select>
      </div>
      {error && (
        <div role="alert" className="mb-4 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
          {error}
        </div>
      )}
      <div className={tableWrapClass}>
        <table className={tableClass}>
          <thead className={theadClass}>
            <tr>
              <th className="px-3 py-2.5 font-semibold">Skill</th>
              <th className="px-3 py-2.5 font-semibold">所有者</th>
              <th className="px-3 py-2.5 font-semibold">分享范围</th>
              <th className="px-3 py-2.5 font-semibold">安装</th>
              <th className="px-3 py-2.5 font-semibold">更新</th>
              <th className="px-3 py-2.5 font-semibold">操作</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-800">
            {shown.map((e) => {
              const [org, name] = e.skill_id.split("/");
              return (
                <tr key={e.skill_id} className="text-gray-200">
                  <td className="px-3 py-2.5">
                    <Link to={`/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}`} title={name} className="text-blue-400 hover:underline">
                      {e.display_name}
                    </Link>
                  </td>
                  <td className="px-3 py-2.5 whitespace-nowrap">
                    {e.owner ?? <span className="text-gray-500">—</span>}
                    {e.owner_left && <span className="ml-2 text-xs text-amber-400">已离开</span>}
                  </td>
                  <td className="px-3 py-2.5">
                    <div className="flex flex-wrap gap-1">
                      {e.scopes.length === 0 ? (
                        <span className="rounded-full bg-gray-800 px-[7px] py-px text-[11px] font-medium text-gray-400">未分享</span>
                      ) : (
                        e.scopes.map((s) => (
                          <span key={`${s.scope_type}-${s.name}`} className="rounded-full bg-blue-500/15 px-[7px] py-px text-[11px] font-medium text-blue-300 light:bg-blue-100 light:text-blue-700">
                            {scopeLabel(s)}
                          </span>
                        ))
                      )}
                    </div>
                  </td>
                  <td className="px-3 py-2.5">{e.install_count}</td>
                  <td className="px-3 py-2.5 whitespace-nowrap text-gray-400" title={e.updated_at ?? ""}>{since(e.updated_at)}</td>
                  <td className="px-3 py-2.5 whitespace-nowrap">
                    {busy === e.skill_id ? (
                      <Loader2 className="inline w-4 h-4 animate-spin text-gray-400" aria-label="处理中" />
                    ) : (
                      <>
                        <button onClick={() => void transfer(e)} disabled={busy !== null} className="mr-3 text-blue-400 hover:underline disabled:opacity-50">转让</button>
                        <button onClick={() => void remove(e)} disabled={busy !== null} className="text-red-400 hover:underline disabled:opacity-50">删除</button>
                      </>
                    )}
                  </td>
                </tr>
              );
            })}
            {!loading && !error && shown.length === 0 && (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-gray-500">
                  {entries.length === 0 ? "本公司还没有 Skill" : "没有符合条件的 Skill"}
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {loading && (
          <div className="flex items-center justify-center gap-2 py-6 text-sm text-gray-400">
            <Loader2 className="w-4 h-4 animate-spin" /> 加载中...
          </div>
        )}
      </div>
    </div>
  );
}
