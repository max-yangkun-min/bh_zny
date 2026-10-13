import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowLeft, Loader2, Search } from "lucide-react";
import PageHeader from "../components/PageHeader";
import { fetchSkillAudit } from "../api/client";
import type { SkillAuditEntry } from "../api/types";

const ACTION_LABEL: Record<string, string> = {
  "skill.create": "新建",
  "skill.delete": "删除",
  "skill.scope.grant": "分享",
  "skill.scope.revoke": "撤回分享",
  "skill.scope.permission": "改分享权限",
  "skill.scope.list": "查看分享范围",
  "skill.transfer": "转让",
  "skill.migrate": "迁入公司",
  "skill.p2p_share": "点对点分享",
  "skill.p2p_list": "查看点对点分享",
  "skill.p2p_revoke": "撤销点对点分享",
  "preset.company.takeover": "公司接管预装清单",
  "preset.company.add": "设为公司预装",
  "preset.company.remove": "取消公司预装",
  "skill.leave.return": "离开公司·搬回个人",
  "skill.leave.pending": "离开公司·留公司待处理",
  "skill.leave.copy": "离开公司·送副本",
  "skill.scope.team_dissolved": "Team 解散·收回分享",
  "skill.archive": "删除（归档）",
  "skill.restore": "恢复",
  "skill.purge": "彻底删除",
};

const RESULT_LABEL: Record<SkillAuditEntry["result"], { text: string; cls: string }> = {
  ok: { text: "成功", cls: "text-emerald-400" },
  denied: { text: "被拒", cls: "text-amber-400" },
  failed: { text: "失败", cls: "text-red-400" },
};

/** 后端给的是 UTC 的 ISO 时间：按浏览器时区显示，别把 UTC 数字当本地时间 */
function localTime(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("zh-CN", { hour12: false });
}

/** detail 里值得给人看的几项，其余折进「详情」 */
function describe(e: SkillAuditEntry): string {
  const d = e.detail;
  const parts: string[] = [];
  if (d.scope_type === "org") parts.push("到全公司");
  if (d.scope_type === "team")
    parts.push(`到 Team ${typeof d.scope_name === "string" ? d.scope_name : String(d.scope_id).slice(0, 8)}`);
  const level = (p: unknown) => (p === "write" ? "可写" : p === "read" ? "可读" : null);
  if (typeof d.previous_permission === "string" && level(d.permission))
    parts.push(`${level(d.previous_permission)} → ${level(d.permission)}`);
  else if (level(d.permission) && e.action === "skill.scope.grant") parts.push(level(d.permission)!);
  if (typeof d.to === "string") parts.push(`给 ${d.to}`);
  if (typeof d.owner === "string") parts.push(`原 owner ${d.owner}`);
  if (typeof d.reason === "string") parts.push(`原因 ${d.reason}`);
  if (typeof d.source === "string") parts.push(`来源 ${d.source}`);
  if (typeof d.error === "string") parts.push(d.error);
  return parts.join(" · ");
}

/** 本公司 skill 的审计记录。只有组织管理员能看，接口再判一次。 */
export default function SkillAuditPage() {
  const [entries, setEntries] = useState<SkillAuditEntry[]>([]);
  const [nextBefore, setNextBefore] = useState<number | null>(null);
  const [query, setQuery] = useState("");
  const [skillName, setSkillName] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const reqKey = useRef(0); // 防乱序：换了筛选条件之后，之前那次请求（含翻页）的结果不能再画上来

  const load = async (before: number | null) => {
    const key = ++reqKey.current;
    setLoading(true);
    setError(null);
    if (!before) {
      // 换了筛选条件：旧行和旧游标先清掉——请求失败时表里不能还留着上一个筛选的结果
      setEntries([]);
      setNextBefore(null);
    }
    try {
      const res = await fetchSkillAudit({ skill_name: skillName || undefined, before, limit: 50 });
      if (reqKey.current !== key) return;
      setEntries((prev) => (before ? [...prev, ...res.entries] : res.entries));
      setNextBefore(res.next_before);
    } catch (err) {
      if (reqKey.current !== key) return;
      setError(err instanceof Error ? err.message : "加载失败");
    }
    setLoading(false);
  };

  useEffect(() => {
    void load(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [skillName]);

  return (
    <div>
      <PageHeader
        title="Skill 审计"
        subtitle="本公司 skill 的新建、分享、撤回、转让、删除，以及被拒绝的尝试"
        action={
          <Link to="/skills" className="inline-flex items-center gap-1.5 text-sm text-gray-400 hover:text-gray-200">
            <ArrowLeft className="w-4 h-4" /> 返回列表
          </Link>
        }
      />

      <form
        className="mb-4 flex items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          const next = query.trim();
          // 条件没变时 setState 不触发 effect：上次失败了也得能重试
          if (next === skillName) void load(null);
          else setSkillName(next);
        }}
      >
        <div className="relative flex-1 max-w-sm">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-500" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="按 skill 名字筛（精确）"
            className="w-full bg-gray-800 border border-gray-700 rounded-lg pl-9 pr-3 py-2 text-sm text-gray-100 placeholder:text-gray-600"
          />
        </div>
        <button type="submit" className="px-3 py-2 text-sm rounded-lg bg-gray-800 hover:bg-gray-700 text-gray-200 border border-gray-700">
          筛选
        </button>
      </form>

      {error && (
        <div role="alert" className="mb-4 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
          {error}
        </div>
      )}

      <div className="overflow-x-auto rounded-xl border border-gray-700">
        <table className="w-full text-sm">
          <thead className="bg-gray-800/60 text-left text-xs text-gray-400">
            <tr>
              <th className="px-4 py-2 font-medium">时间</th>
              <th className="px-4 py-2 font-medium">谁</th>
              <th className="px-4 py-2 font-medium">动作</th>
              <th className="px-4 py-2 font-medium">Skill</th>
              <th className="px-4 py-2 font-medium">结果</th>
              <th className="px-4 py-2 font-medium">说明</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-800">
            {entries.map((e) => (
              <tr key={e.id} className="text-gray-200">
                <td className="px-4 py-2 whitespace-nowrap text-gray-400" title={e.at}>{localTime(e.at)}</td>
                <td className="px-4 py-2 whitespace-nowrap">
                  {e.actor === "system" ? "系统" : e.actor}
                  {e.on_behalf && <span className="ml-1.5 rounded-full bg-blue-500/10 px-1.5 py-px text-[10px] text-blue-300">代行</span>}
                </td>
                <td className="px-4 py-2 whitespace-nowrap">{ACTION_LABEL[e.action] ?? e.action}</td>
                <td className="px-4 py-2 whitespace-nowrap">{e.skill_name}</td>
                <td className={`px-4 py-2 whitespace-nowrap ${RESULT_LABEL[e.result]?.cls ?? ""}`}>
                  {RESULT_LABEL[e.result]?.text ?? e.result}
                </td>
                <td className="px-4 py-2 text-gray-400 max-w-md truncate" title={JSON.stringify(e.detail)}>
                  {describe(e)}
                </td>
              </tr>
            ))}
            {!loading && entries.length === 0 && (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-gray-500">
                  还没有记录
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="mt-4 flex items-center gap-3">
        {loading && (
          <span className="inline-flex items-center gap-2 text-sm text-gray-400">
            <Loader2 className="w-4 h-4 animate-spin" /> 加载中...
          </span>
        )}
        {!loading && nextBefore && (
          <button
            onClick={() => void load(nextBefore)}
            className="px-3 py-1.5 text-sm rounded-lg bg-gray-800 hover:bg-gray-700 text-gray-200 border border-gray-700"
          >
            更早的
          </button>
        )}
      </div>
    </div>
  );
}
