import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowLeft, Loader2, Plus, Trash2, X } from "lucide-react";
import PageHeader from "../components/PageHeader";
import SkillChooser from "../components/SkillChooser";
import { useConfirm } from "../components/useConfirm";
import { addCompanyPreset, fetchCompanyPresets, fetchOrgs, fetchAllSkills, removeCompanyPreset } from "../api/client";
import type { CompanyPresetItem, SkillSummary } from "../api/types";

/** 公司预装：组织管理员给本公司全员设的预装。来源是本渠道精选，或本公司已分享到全公司的 skill。 */
export default function CompanyPresetPage() {
  const [customized, setCustomized] = useState(false);
  const [revision, setRevision] = useState(0);
  const [items, setItems] = useState<CompanyPresetItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  const [candidates, setCandidates] = useState<SkillSummary[] | null>(null);
  const { confirm, dialog } = useConfirm();

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchCompanyPresets();
      setItems(res.items);
      setCustomized(res.customized);
      setRevision(res.revision);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载失败");
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const openPicker = async () => {
    setPicking(true);
    setCandidates(null);
    try {
      // 本渠道精选 + 本公司的（我建的在「个人」、别人分享到全公司的在「组织」）。按页签分别取，
      // 不受「前 1000 条」截断影响；是否已分享到全公司由后端判，不满足会给出原因
      const [orgs, featured, mine, shared] = await Promise.all([
        fetchOrgs(), fetchAllSkills("featured"), fetchAllSkills("mine"), fetchAllSkills("shared"),
      ]);
      const company = orgs.org_options?.find((o) => o.kind === "company")?.id.toLowerCase();
      // 本渠道精选 org（pool-<id>）。渠道 org 还没投影时「精选」退回平台精选，那些设不了公司预装
      const pool = orgs.org_options?.find((o) => o.kind === "preset" && o.id.toLowerCase().startsWith("pool-"))?.id.toLowerCase();
      // 已失效的（同路径删了重建）不算选过：选新的那个时后端会把旧行换掉
      const chosen = new Set(items.filter((i) => !i.missing).map((i) => i.id.toLowerCase()));
      const seen = new Set<string>();
      setCandidates(
        [...featured.skills, ...mine.skills, ...shared.skills].filter((s) => {
          const id = s.id.toLowerCase();
          if (chosen.has(id) || seen.has(id)) return false;
          seen.add(id);
          const org = id.split("/")[0];
          return (!!pool && org === pool) || (!!company && org === company);
        }),
      );
    } catch (err) {
      setPicking(false);
      setError(err instanceof Error ? err.message : "加载可选的 skill 失败");
    }
  };

  const run = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key);
    setError(null);
    try {
      await fn();
      await load();
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
      return false;
    } finally {
      setBusy(null);
    }
  };

  const baseline = customized ? undefined : items.filter((i) => !i.missing).map((i) => ({ id: i.id, repo_id: i.repo_id }));

  const add = async (s: SkillSummary) => {
    if (await run(s.id, () => addCompanyPreset(s.id, baseline, revision))) setPicking(false);
  };

  const remove = async (it: CompanyPresetItem) => {
    const go = await confirm({
      title: "取消公司预装",
      message: `从本公司的最终清单移除「${it.display_name}」。员工下次访问时会收回来源明确的系统预装；员工主动安装、以及来源不明的旧安装保留。${customized ? "" : "这次修改后，公司将维护自己的最终清单，不再自动跟随渠道变化。"}`,
      confirmText: "取消预装",
      danger: true,
    });
    if (go) await run(it.id, () => removeCompanyPreset(it.id, baseline, revision));
  };

  return (
    <div>
      {dialog}
      <PageHeader
        title="公司预装"
        subtitle={customized ? "公司最终清单：由本公司维护，渠道后续增减不会自动改变；员工下次访问时同步，个人主动安装保留" : "当前跟随渠道默认预装；首次添加或移除后保存为公司的最终清单，后续由公司自行维护"}
        action={
          <div className="flex items-center gap-3">
            <Link to="/skills" className="inline-flex items-center gap-1.5 text-sm text-gray-400 hover:text-gray-200">
              <ArrowLeft className="w-4 h-4" /> 返回列表
            </Link>
            <button
              onClick={() => void openPicker()}
              disabled={loading || !!busy || !!error}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-sm rounded-lg bg-blue-600 hover:bg-blue-500 text-white"
            >
              <Plus className="w-4 h-4" /> 添加
            </button>
          </div>
        }
      />

      {error && (
        <div role="alert" className="mb-4 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
          {error}
        </div>
      )}

      {picking && (
        <div className="mb-6 rounded-xl border border-gray-700 bg-gray-900 p-4">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-medium text-gray-200">选一个精选或本公司的 skill（本公司的须已分享到全公司）</h2>
            <button onClick={() => setPicking(false)} aria-label="关闭" className="text-gray-500 hover:text-gray-300">
              <X className="w-4 h-4" />
            </button>
          </div>
          <SkillChooser
            skills={candidates ?? []}
            loading={candidates === null}
            busyId={busy}
            actionText="设为预装"
            onPick={(s) => void add(s)}
          />
        </div>
      )}

      <div className="mb-4 rounded-lg border border-gray-700 bg-gray-900 p-3 text-sm text-gray-300">
        <b>{customized ? "公司已接管" : "跟随渠道默认"}</b> · 当前 {items.filter((i) => !i.missing).length} 项
        <p className="mt-1 text-xs text-gray-400">调整默认安装清单不会撤销 Skill 的读取权限，员工仍可自行安装有权限的 Skill。</p>
      </div>
      <div className="overflow-x-auto rounded-xl border border-gray-700">
        <table className="w-full text-sm">
          <thead className="bg-gray-800/60 text-left text-xs text-gray-400">
            <tr>
              <th className="px-4 py-2 font-medium">Skill</th>
              <th className="px-4 py-2 font-medium">来源</th>
              <th className="px-4 py-2 font-medium">设置人</th>
              <th className="px-4 py-2 font-medium text-right">操作</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-800">
            {items.map((it) => (
              <tr key={it.id} className="text-gray-200">
                <td className="px-4 py-2">
                  {it.display_name}
                  <div className="text-xs text-gray-500">{it.id}</div>
                  {it.missing && <div className="text-xs text-amber-400">{it.unavailable_reason ?? "这个 skill 已删除或被替换，不会再替人装"}</div>}
                </td>
                <td className="px-4 py-2 text-gray-400">{it.source === "featured" ? "渠道精选" : "本公司"}</td>
                <td className="px-4 py-2 whitespace-nowrap">{it.inherited ? "渠道默认" : it.set_by}</td>
                <td className="px-4 py-2 text-right">
                  <button
                    onClick={() => void remove(it)}
                    disabled={!!busy || loading}
                    className="inline-flex items-center gap-1 px-2 py-1 text-xs rounded-lg text-red-400 hover:bg-red-500/10 disabled:opacity-50"
                  >
                    {busy === it.id ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Trash2 className="w-3.5 h-3.5" />}
                    取消预装
                  </button>
                </td>
              </tr>
            ))}
            {!loading && items.length === 0 && (
              <tr>
                <td colSpan={4} className="px-4 py-8 text-center text-gray-500">
                  {customized ? "公司最终清单为空：成员不会再自动收到渠道默认预装，可点击添加" : "渠道目前没有默认预装，可点击添加公司需要的 Skill"}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {loading && (
        <div className="mt-4 inline-flex items-center gap-2 text-sm text-gray-400">
          <Loader2 className="w-4 h-4 animate-spin" /> 加载中...
        </div>
      )}
    </div>
  );
}
