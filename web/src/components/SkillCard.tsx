import { Link } from "react-router-dom";
import type { SkillSummary } from "../api/types";

export default function SkillCard({ skill }: { skill: SkillSummary }) {
  const [org, name] = skill.id.split("/");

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
      <h3 className="text-lg font-semibold text-white mb-2 truncate">{skill.name}</h3>
      <p className="text-sm text-gray-400 line-clamp-3">{skill.description}</p>
    </Link>
  );
}
