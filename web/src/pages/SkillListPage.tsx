import { useEffect, useState, useCallback } from "react";
import { fetchSkills, searchSkills } from "../api/client";
import type { SkillSummary } from "../api/types";
import SearchBar from "../components/SearchBar";
import SkillCard from "../components/SkillCard";
import { Sparkles, List, LayoutGrid, ArrowUpDown, Search, PackageOpen } from "lucide-react";

type SortMode = "name" | "newest";
type ViewMode = "grid" | "list";

export default function SkillListPage() {
  const [skills, setSkills] = useState<SkillSummary[]>([]);
  const [searchResults, setSearchResults] = useState<SkillSummary[] | null>(null);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [sortMode, setSortMode] = useState<SortMode>("name");
  const [viewMode, setViewMode] = useState<ViewMode>("grid");

  useEffect(() => {
    setLoading(true);
    setError(null);
    fetchSkills()
      .then((res) => setSkills(res.skills))
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, []);

  const handleSearch = useCallback((q: string) => {
    setQuery(q);
    if (!q.trim()) {
      setSearchResults(null);
      return;
    }
    searchSkills(q)
      .then((res) =>
        setSearchResults(
          res.results.map((r) => ({ id: r.id, name: r.name, description: r.description }))
        )
      )
      .catch(() => {
        setSearchResults(
          skills.filter((s) => {
            const lq = q.toLowerCase();
            return s.name.toLowerCase().includes(lq) || s.description.toLowerCase().includes(lq) || s.id.toLowerCase().includes(lq);
          })
        );
      });
  }, [skills]);

  const displaySkills = searchResults ?? skills;
  const sorted = [...displaySkills].sort((a, b) => {
    if (searchResults) return 0;
    if (sortMode === "name") return a.name.localeCompare(b.name);
    return 0;
  });

  return (
    <div>
      {/* Hero Section */}
      <div className="text-center mb-12 pt-8">
        <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-indigo-500/10 border border-indigo-500/20 text-indigo-400 text-sm mb-6">
          <Sparkles className="w-4 h-4" />
          <span>The Open Agent Skills Ecosystem</span>
        </div>
        <h1 className="text-5xl sm:text-6xl font-extrabold text-gray-50 mb-4 tracking-tight">
          Skill Registry
        </h1>
        <p className="text-gray-400 text-lg mb-8 max-w-2xl mx-auto">
          Discover, explore and install skills for your AI agents
        </p>
        <SearchBar value={query} onChange={handleSearch} />
      </div>

      {/* Sort/filter bar + View toggle */}
      {!loading && !error && (
        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center gap-2">
            <button
              onClick={() => setSortMode("name")}
              className={`flex items-center gap-1 px-3 py-1.5 rounded-lg text-sm transition-colors ${
                sortMode === "name" ? "bg-indigo-500/20 text-indigo-300" : "text-gray-400 hover:text-gray-50 hover:bg-gray-800"
              }`}
            >
              <ArrowUpDown className="w-3.5 h-3.5" />
              A-Z
            </button>
            <button
              onClick={() => setSortMode("newest")}
              className={`flex items-center gap-1 px-3 py-1.5 rounded-lg text-sm transition-colors ${
                sortMode === "newest" ? "bg-indigo-500/20 text-indigo-300" : "text-gray-400 hover:text-gray-50 hover:bg-gray-800"
              }`}
            >
              Latest
            </button>
          </div>
          <div className="flex items-center gap-1 bg-gray-900 rounded-lg p-1">
            <button
              onClick={() => setViewMode("grid")}
              className={`p-1.5 rounded ${viewMode === "grid" ? "bg-gray-700 text-gray-50" : "text-gray-400 hover:text-gray-50"}`}
              title="Grid view"
            >
              <LayoutGrid className="w-4 h-4" />
            </button>
            <button
              onClick={() => setViewMode("list")}
              className={`p-1.5 rounded ${viewMode === "list" ? "bg-gray-700 text-gray-50" : "text-gray-400 hover:text-gray-50"}`}
              title="List view"
            >
              <List className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}

      {/* Error state */}
      {error && (
        <div className="text-center py-16">
          <div className="inline-flex items-center justify-center w-16 h-16 rounded-full bg-red-500/10 mb-4">
            <PackageOpen className="w-8 h-8 text-red-400" />
          </div>
          <p className="text-red-400 mb-4">{error}</p>
          <button
            onClick={() => window.location.reload()}
            className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm rounded-lg transition-colors"
          >
            Retry
          </button>
        </div>
      )}

      {/* Skeletons */}
      {loading && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
          {Array.from({ length: 8 }).map((_, i) => (
            <div key={i} className="bg-gray-900 rounded-xl p-5 space-y-3">
              <div className="flex items-center gap-2">
                <div className="h-5 w-12 bg-gray-800 rounded-full animate-pulse" />
              </div>
              <div className="h-5 w-3/4 bg-gray-800 rounded animate-pulse" />
              <div className="space-y-2">
                <div className="h-3 w-full bg-gray-800 rounded animate-pulse" />
                <div className="h-3 w-2/3 bg-gray-800 rounded animate-pulse" />
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Empty state */}
      {!loading && !error && sorted.length === 0 && (
        <div className="text-center py-16">
          <div className="inline-flex items-center justify-center w-16 h-16 rounded-full bg-gray-800 mb-4">
            {query ? <Search className="w-8 h-8 text-gray-500" /> : <PackageOpen className="w-8 h-8 text-gray-500" />}
          </div>
          {query ? (
            <>
              <p className="text-gray-400 mb-2">No skills match &ldquo;{query}&rdquo;</p>
              <p className="text-gray-500 text-sm mb-4">
                Try checking your spelling or using shorter keywords
              </p>
              <button
                onClick={() => handleSearch("")}
                className="px-4 py-2 bg-gray-800 hover:bg-gray-700 text-gray-300 text-sm rounded-lg transition-colors"
              >
                Clear search
              </button>
            </>
          ) : (
            <p className="text-gray-400">No skills available yet.</p>
          )}
        </div>
      )}

      {!loading && !error && sorted.length > 0 && (
        viewMode === "grid" ? (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
            {sorted.map((skill) => (
              <SkillCard key={skill.id} skill={skill} query={query} />
            ))}
          </div>
        ) : (
          <div className="bg-gray-900 rounded-xl border border-gray-800 divide-y divide-gray-800 overflow-hidden">
            {sorted.map((skill, i) => (
              <SkillCard key={skill.id} skill={skill} query={query} rank={i + 1} listView />
            ))}
          </div>
        )
      )}

      {!loading && !error && sorted.length > 0 && (
        <p className="text-center text-gray-600 text-sm mt-8">
          {sorted.length} of {skills.length} skills
        </p>
      )}
    </div>
  );
}
