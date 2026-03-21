import { useEffect, useState, useCallback } from "react";
import { fetchSkills, searchSkills } from "../api/client";
import type { SkillSummary, SkillType } from "../api/types";
import SearchBar from "../components/SearchBar";
import SkillCard from "../components/SkillCard";
import { Sparkles, List, LayoutGrid, Search, PackageOpen } from "lucide-react";

type ViewMode = "grid" | "list";
type TypeFilter = "all" | SkillType;

const TYPE_FILTERS: Array<{ value: TypeFilter; label: string }> = [
  { value: "all", label: "全部类型" },
  { value: "atomic", label: "原子" },
  { value: "composite", label: "组合" },
];

export default function SkillListPage() {
  const [skills, setSkills] = useState<SkillSummary[]>([]);
  const [searchResults, setSearchResults] = useState<SkillSummary[] | null>(null);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [orgFilter, setOrgFilter] = useState<string>("all");
  const [viewMode, setViewMode] = useState<ViewMode>("grid");
  const [typeFilter, setTypeFilter] = useState<TypeFilter>("all");

  useEffect(() => {
    setLoading(true);
    setError(null);
    setOrgFilter("all");
    fetchSkills(typeFilter === "all" ? undefined : typeFilter)
      .then((res) => setSkills(res.skills))
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, [typeFilter]);

  const handleSearch = useCallback((q: string) => {
    setQuery(q);
    if (!q.trim()) {
      setSearchResults(null);
      setSearching(false);
      return;
    }
    setSearching(true);
    searchSkills(q)
      .then((res) =>
        setSearchResults(
          res.results.map((r) => ({
            id: r.id,
            name: r.name,
            description: r.description,
            type: r.type,
            context: r.context,
          }))
        )
      )
      .catch(() => {
        setSearchResults(
          skills.filter((s) => {
            const lq = q.toLowerCase();
            return s.name.toLowerCase().includes(lq) || s.description.toLowerCase().includes(lq) || s.id.toLowerCase().includes(lq);
          })
        );
      })
      .finally(() => setSearching(false));
  }, [skills]);

  const orgs = [...new Set(skills.map((s) => s.id.split("/")[0]))].sort();
  const displaySkills = searchResults ?? skills;
  const filteredByType =
    typeFilter === "all"
      ? displaySkills
      : displaySkills.filter((s) => s.type === typeFilter);
  const sorted =
    orgFilter === "all"
      ? filteredByType
      : filteredByType.filter((s) => s.id.startsWith(orgFilter + "/"));

  return (
    <div>
      {/* Hero Section */}
      <div className="text-center mb-12 pt-8">
        <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-indigo-500/10 border border-indigo-500/20 text-indigo-400 text-sm mb-6">
          <Sparkles className="w-4 h-4" />
          <span>开放的 Agent Skill 生态</span>
        </div>
        <h1 className="text-5xl sm:text-6xl font-extrabold text-gray-50 mb-4 tracking-tight">
          BladeHub
        </h1>
        <p className="text-gray-400 text-lg mb-8 max-w-2xl mx-auto">
          发现、探索并安装适用于你 AI Agent 的 Skill
        </p>
        <SearchBar value={query} onChange={handleSearch} />
        {searching && (
          <div className="flex items-center justify-center gap-2 mt-4 text-gray-400 text-sm">
            <div className="w-4 h-4 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin" />
            <span>搜索中...</span>
          </div>
        )}
      </div>

      {/* Sort/filter bar + View toggle */}
      {!loading && !error && (
        <div className="flex flex-col gap-4 mb-6 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex flex-col gap-3">
            <div className="flex items-center gap-2 flex-wrap">
              {TYPE_FILTERS.map((filter) => (
                <button
                  key={filter.value}
                  onClick={() => setTypeFilter(filter.value)}
                  className={`px-3 py-1.5 rounded-lg text-sm transition-colors ${
                    typeFilter === filter.value
                      ? "bg-indigo-500/20 text-indigo-300"
                      : "text-gray-400 hover:text-gray-50 hover:bg-gray-800"
                  }`}
                >
                  {filter.label}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2 flex-wrap">
              <button
                onClick={() => setOrgFilter("all")}
                className={`px-3 py-1.5 rounded-lg text-sm transition-colors ${
                  orgFilter === "all" ? "bg-gray-800 text-gray-200" : "text-gray-400 hover:text-gray-50 hover:bg-gray-800"
                }`}
              >
                全部组织
              </button>
              {orgs.map((o) => (
                <button
                  key={o}
                  onClick={() => setOrgFilter(o)}
                  className={`px-3 py-1.5 rounded-lg text-sm transition-colors ${
                    orgFilter === o ? "bg-gray-800 text-gray-200" : "text-gray-400 hover:text-gray-50 hover:bg-gray-800"
                  }`}
                >
                  {o}
                </button>
              ))}
            </div>
          </div>
          <div className="flex items-center gap-1 bg-gray-900 rounded-lg p-1 w-fit">
            <button
              onClick={() => setViewMode("grid")}
              className={`p-1.5 rounded ${viewMode === "grid" ? "bg-gray-700 text-gray-50" : "text-gray-400 hover:text-gray-50"}`}
              title="网格视图"
            >
              <LayoutGrid className="w-4 h-4" />
            </button>
            <button
              onClick={() => setViewMode("list")}
              className={`p-1.5 rounded ${viewMode === "list" ? "bg-gray-700 text-gray-50" : "text-gray-400 hover:text-gray-50"}`}
              title="列表视图"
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
            重试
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
              <p className="text-gray-400 mb-2">没有匹配的 Skill &ldquo;{query}&rdquo;</p>
              <p className="text-gray-500 text-sm mb-4">
                请检查拼写或使用更短的关键词
              </p>
              <button
                onClick={() => handleSearch("")}
                className="px-4 py-2 bg-gray-800 hover:bg-gray-700 text-gray-300 text-sm rounded-lg transition-colors"
              >
                清除搜索
              </button>
            </>
          ) : (
            <p className="text-gray-400">暂无可用的 Skill</p>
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
          共 {skills.length} 个 Skill，当前显示 {sorted.length} 个
        </p>
      )}
    </div>
  );
}
