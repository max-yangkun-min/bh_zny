import { Link } from "react-router-dom";
import type { SkillSummary } from "../api/types";

// #14: Highlight matching keywords
function HighlightText({ text, query }: { text: string; query: string }) {
  if (!query) return <>{text}</>;
  const parts = text.split(new RegExp(`(${query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "gi"));
  return (
    <>
      {parts.map((part, i) =>
        part.toLowerCase() === query.toLowerCase() ? (
          <mark key={i} className="bg-indigo-500/30 text-indigo-200 rounded px-0.5">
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

  if (listView) {
    return (
      <Link
        to={`/skills/${org}/${name}`}
        className="flex items-center gap-4 px-4 py-3 hover:bg-gray-800/50 rounded-lg transition-colors group"
      >
        {rank != null && (
          <span className="text-lg font-bold text-gray-600 w-8 text-right shrink-0">{rank}</span>
        )}
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <span className="text-xs font-medium px-2 py-0.5 rounded-full bg-indigo-500/20 text-indigo-300">
              {org}
            </span>
            <span className="text-white font-medium truncate">
              <HighlightText text={skill.name} query={query} />
            </span>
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
      <div className="flex items-center gap-2 mb-2">
        <span className="text-xs font-medium px-2 py-0.5 rounded-full bg-indigo-500/20 text-indigo-300">
          {org}
        </span>
      </div>
      <h3 className="text-lg font-semibold text-white mb-2 truncate">
        <HighlightText text={skill.name} query={query} />
      </h3>
      <p className="text-sm text-gray-400 line-clamp-3">
        <HighlightText text={skill.description} query={query} />
      </p>
    </Link>
  );
}
