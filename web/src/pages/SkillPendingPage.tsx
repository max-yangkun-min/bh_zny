import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowLeft, Loader2 } from "lucide-react";
import PageHeader from "../components/PageHeader";
import { fetchPendingSkills } from "../api/client";
import type { PendingSkillEntry } from "../api/types";

function localTime(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("zh-CN", { hour12: false });
}

/** 待处理的 skill：owner 离开公司时分享过、原件留在公司、现在没人能改的。
 *  组织管理员点进详情页「转让」给同事或「删除」；没人处理也不坏，同事照常能用。 */
export default function SkillPendingPage() {
  const [entries, setEntries] = useState<PendingSkillEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchAll = () =>
    fetchPendingSkills()
      .then(setEntries)
      .catch((err) => {
        setEntries([]);
        setError(err instanceof Error ? err.message : "加载失败");
      })
      .finally(() => setLoading(false));
  // 首次加载：初始状态已是「加载中、无错误」，effect 里只发请求
  useEffect(() => {
    void fetchAll();
  }, []);
  const load = () => {
    setLoading(true);
    setError(null);
    void fetchAll();
  };

  return (
    <div>
      <PageHeader
        title="待处理的 Skill"
        subtitle="原 owner 已离开公司、分享过的 skill 留在公司，没人能改。点进去转让给同事，或者删除"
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
              <th className="px-4 py-2 font-medium">原 owner</th>
              <th className="px-4 py-2 font-medium">离开时间</th>
              <th className="px-4 py-2 font-medium">他的副本</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-800">
            {entries.map((e) => {
              const [org, name] = e.skill_id.split("/");
              return (
                <tr key={e.skill_id} className="text-gray-200">
                  <td className="px-4 py-2 whitespace-nowrap">
                    <Link
                      to={`/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}`}
                      className="text-blue-400 hover:text-blue-300"
                    >
                      {e.skill_name}
                    </Link>
                  </td>
                  <td className="px-4 py-2 whitespace-nowrap">{e.former_owner}</td>
                  <td className="px-4 py-2 whitespace-nowrap text-gray-400" title={e.since}>{localTime(e.since)}</td>
                  <td className="px-4 py-2 whitespace-nowrap text-gray-400">{e.copied ? "已送到" : e.copy_error === "no_gitea_account" ? "未送到：他没有 Gitea 账号" : "送达中"}</td>
                </tr>
              );
            })}
            {!loading && !error && entries.length === 0 && (
              <tr>
                <td colSpan={4} className="px-4 py-8 text-center text-gray-500">
                  没有待处理的 skill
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
