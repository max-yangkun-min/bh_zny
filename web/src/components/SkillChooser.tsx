import { useState } from "react";
import { Loader2, Search } from "lucide-react";
import type { SkillSummary } from "../api/types";

/** 从一组 skill 里挑一个：搜索框 + 列表，点哪个就选哪个。收录、公司预装共用。 */
export default function SkillChooser({
  skills,
  loading,
  busyId,
  actionText,
  onPick,
  empty = "没有可选的 skill",
}: {
  skills: SkillSummary[];
  loading?: boolean;
  busyId?: string | null;
  actionText: string;
  onPick: (s: SkillSummary) => void;
  empty?: string;
}) {
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();
  const shown = skills.filter(
    (s) => !q || s.id.toLowerCase().includes(q) || (s.display_name ?? s.name).toLowerCase().includes(q),
  );
  return (
    <div>
      <div className="relative mb-3">
        <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-500" />
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="按名字或 id 搜"
          aria-label="搜索 skill"
          className="w-full bg-gray-800 border border-gray-700 rounded-lg pl-9 pr-3 py-2 text-sm text-gray-100 placeholder:text-gray-600"
        />
      </div>
      <ul className="max-h-80 overflow-y-auto divide-y divide-gray-800 rounded-lg border border-gray-700">
        {loading && (
          <li className="px-3 py-6 text-center text-sm text-gray-400">
            <Loader2 className="inline w-4 h-4 animate-spin mr-2" />
            加载中...
          </li>
        )}
        {!loading && shown.length === 0 && <li className="px-3 py-6 text-center text-sm text-gray-500">{empty}</li>}
        {!loading &&
          shown.map((s) => (
            <li key={s.id} className="flex items-center justify-between gap-3 px-3 py-2">
              <div className="min-w-0">
                <div className="text-sm text-gray-100 truncate">{s.display_name || s.name}</div>
                <div className="text-xs text-gray-500 truncate">
                  {s.id}
                  {s.org_display_name ? ` · ${s.org_display_name}` : ""}
                </div>
              </div>
              <button
                onClick={() => onPick(s)}
                disabled={!!busyId}
                className="shrink-0 px-3 py-1 text-xs rounded-lg bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-50"
              >
                {busyId === s.id ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : actionText}
              </button>
            </li>
          ))}
      </ul>
    </div>
  );
}
