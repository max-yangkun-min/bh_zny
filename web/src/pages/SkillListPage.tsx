import { useEffect, useState } from "react";
import { fetchSkills } from "../api/client";
import type { SkillSummary } from "../api/types";
import SearchBar from "../components/SearchBar";
import SkillCard from "../components/SkillCard";

export default function SkillListPage() {
  const [skills, setSkills] = useState<SkillSummary[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetchSkills()
      .then((res) => setSkills(res.skills))
      .finally(() => setLoading(false));
  }, []);

  const filtered = skills.filter((s) => {
    if (!query) return true;
    const q = query.toLowerCase();
    return (
      s.name.toLowerCase().includes(q) ||
      s.description.toLowerCase().includes(q) ||
      s.id.toLowerCase().includes(q)
    );
  });

  return (
    <div>
      <div className="text-center mb-10">
        <h1 className="text-3xl font-bold text-white mb-3">
          Skill Registry
        </h1>
        <p className="text-gray-400 mb-6">
          Browse and explore available skills
        </p>
        <SearchBar value={query} onChange={setQuery} />
      </div>

      {loading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
          {Array.from({ length: 8 }).map((_, i) => (
            <div key={i} className="bg-gray-900 rounded-xl h-36 animate-pulse" />
          ))}
        </div>
      ) : filtered.length === 0 ? (
        <p className="text-center text-gray-500 mt-16">
          {query ? "No skills match your search." : "No skills found."}
        </p>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
          {filtered.map((skill) => (
            <SkillCard key={skill.id} skill={skill} />
          ))}
        </div>
      )}

      <p className="text-center text-gray-600 text-sm mt-8">
        {filtered.length} of {skills.length} skills
      </p>
    </div>
  );
}
