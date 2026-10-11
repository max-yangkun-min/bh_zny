import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, Loader2 } from "lucide-react";
import PageHeader from "../components/PageHeader";
import { fetchArchivedSkills, restoreArchivedSkill } from "../api/client";
import type { ArchivedSkillEntry } from "../api/types";

function localTime(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("zh-CN", { hour12: false });
}

const STATE_LABEL: Record<ArchivedSkillEntry["state"], string> = {
  archiving: "删除到一半（可以直接恢复）",
  archived: "",
  restoring: "恢复到一半，再点一次接着做",
};

/** 已归档的 skill：删除后保留一段时间，owner / 组织管理员 / 渠道管理员可以恢复，到期彻底删除。 */
export default function SkillArchivePage() {
  const navigate = useNavigate();
  const [entries, setEntries] = useState<ArchivedSkillEntry[]>([]);
  const [days, setDays] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | null>(null);

  const fetchAll = () =>
    fetchArchivedSkills()
      .then((r) => {
        setEntries(r.entries);
        setDays(r.days);
      })
      .catch((err) => {
        setEntries([]);
        setError(err instanceof Error ? err.message : "加载失败");
      })
      .finally(() => setLoading(false));
  useEffect(() => {
    void fetchAll();
  }, []);
  const load = () => {
    setLoading(true);
    setError(null);
    void fetchAll();
  };

  async function restore(e: ArchivedSkillEntry) {
    if (!window.confirm(`恢复「${e.display_name}」到 ${e.skill_id}？分享范围、owner、安装都会回来。`)) return;
    setBusy(e.repo_id);
    setError(null);
    try {
      const id = await restoreArchivedSkill(e.repo_id);
      const [org, name] = id.split("/");
      navigate(`/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}`);
    } catch (err) {
      // 刷新列表但保留这条报错（load() 会清掉错误，这里不用它）
      void fetchAll().then(() => setError(err instanceof Error ? err.message : "恢复失败"));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div>
      <PageHeader
        title="已归档的 Skill"
        subtitle={
          days
            ? `删除的 skill 保留 ${days} 天，期间可以恢复（连同分享范围、owner、安装），到期彻底删除`
            : "删除的 skill 在这里保留一段时间，期间可以恢复，到期彻底删除"
        }
        action={
          <Link to="/skills" className="inline-flex items-center gap-1.5 text-sm text-gray-400 hover:text-gray-200">
            <ArrowLeft className="w-4 h-4" /> 返回列表
          </Link>
        }
      />
      {error && (
        <div role="alert" className="mb-4 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
          {error}
          <button onClick={load} className="ml-3 underline underline-offset-2">
            重试
          </button>
        </div>
      )}
      <div className="overflow-x-auto rounded-xl border border-gray-700">
        <table className="w-full text-sm">
          <thead className="bg-gray-800/60 text-left text-xs text-gray-400">
            <tr>
              <th className="px-4 py-2 font-medium">Skill</th>
              <th className="px-4 py-2 font-medium">原位置</th>
              <th className="px-4 py-2 font-medium">删除人</th>
              <th className="px-4 py-2 font-medium">删除时间</th>
              <th className="px-4 py-2 font-medium">彻底删除时间</th>
              <th className="px-4 py-2 font-medium" />
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-800">
            {entries.map((e) => (
              <tr key={e.repo_id} className="text-gray-200">
                <td className="px-4 py-2 whitespace-nowrap">
                  {e.display_name}
                  {e.display_name !== e.skill_name && <span className="ml-2 text-xs text-gray-500">{e.skill_name}</span>}
                  {STATE_LABEL[e.state] && <span className="ml-2 text-xs text-amber-400">{STATE_LABEL[e.state]}</span>}
                </td>
                <td className="px-4 py-2 whitespace-nowrap text-gray-400">{e.skill_id}</td>
                <td className="px-4 py-2 whitespace-nowrap">{e.archived_by}</td>
                <td className="px-4 py-2 whitespace-nowrap text-gray-400" title={e.archived_at}>{localTime(e.archived_at)}</td>
                <td className="px-4 py-2 whitespace-nowrap text-gray-400" title={e.purge_at}>{localTime(e.purge_at)}</td>
                <td className="px-4 py-2 whitespace-nowrap text-right">
                  <button
                    onClick={() => void restore(e)}
                    disabled={busy !== null}
                    className="px-3 py-1 rounded-lg text-xs font-medium bg-blue-500/20 text-blue-300 hover:bg-blue-500/30 disabled:opacity-50"
                  >
                    {busy === e.repo_id ? "恢复中..." : "恢复"}
                  </button>
                </td>
              </tr>
            ))}
            {!loading && !error && entries.length === 0 && (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-gray-500">
                  没有可恢复的 skill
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
