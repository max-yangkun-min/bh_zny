import { Link } from "react-router-dom";
import type { SkillSummary } from "../api/types";

const TYPE_LABELS = {
  atomic: "原子",
  composite: "组合",
} as const;

function HighlightText({ text, query }: { text: string; query: string }) {
  if (!query) return <>{text}</>;
  const parts = text.split(new RegExp(`(${query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "gi"));
  return (
    <>
      {parts.map((part, i) =>
        part.toLowerCase() === query.toLowerCase() ? (
          <mark key={i} className="bg-yellow-300/40 text-gray-50 font-semibold rounded px-0.5">
            {part}
          </mark>
        ) : (
          <span key={i}>{part}</span>
        )
      )}
    </>
  );
}

interface Props {
  skill: SkillSummary;
  query?: string;
  rank?: number;
  listView?: boolean;
}

export default function SkillCard({ skill, query = "", rank, listView }: Props) {
  const [org, name] = skill.id.split("/");
  const typeLabel = TYPE_LABELS[skill.type];
  const showContext = skill.type === "atomic" && skill.context === "fork";

  if (listView) {
    return (
      <Link
        to={`/skills/${org}/${name}`}
        className="flex items-center gap-4 px-4 py-3 hover:bg-gray-800/50 transition-[background-color] duration-150 group"
      >
        {rank != null && (
          <span className="text-lg font-bold text-gray-600 w-8 text-right shrink-0">{rank}</span>
        )}
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 min-w-0">
            <span className="text-gray-50 font-medium truncate flex-1 min-w-0">
              <HighlightText text={skill.name} query={query} />
            </span>
            <span className="text-xs font-medium px-2 py-0.5 rounded-full bg-indigo-500/20 text-indigo-300 shrink-0">
              {org}
            </span>
          </div>
          <div className="flex items-center gap-2 mt-1">
            <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-sky-500/15 text-sky-300 shrink-0">
              {typeLabel}
            </span>
            {showContext && (
              <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 shrink-0">
                独立上下文
              </span>
            )}
          </div>
          <p className="text-sm text-gray-400 truncate mt-0.5">
            <HighlightText text={skill.description} query={query} />
          </p>
        </div>
      </Link>
    );
  }

  return (
    <Link
      to={`/skills/${org}/${name}`}
      className="card-gradient-border block p-5 hover:scale-[1.02] transition-transform duration-200"
    >
      <div className="flex items-center gap-2 mb-2 min-w-0">
        <h3 className="text-lg font-semibold text-gray-50 truncate flex-1 min-w-0">
          <HighlightText text={skill.name} query={query} />
        </h3>
        <span className="text-xs font-medium px-2 py-0.5 rounded-full bg-indigo-500/20 text-indigo-300 shrink-0">
          {org}
        </span>
      </div>
      <div className="flex items-center gap-2 mb-3">
        <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-sky-500/15 text-sky-300">
          {typeLabel}
        </span>
        {showContext && (
          <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300">
            独立上下文
          </span>
        )}
      </div>
      <p className="text-sm text-gray-400 line-clamp-3">
        <HighlightText text={skill.description} query={query} />
      </p>
    </Link>
  );
}
