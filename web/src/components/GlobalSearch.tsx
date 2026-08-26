import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { Search, Package, Layers, Database, Loader2 } from "lucide-react";
import { searchSkills } from "../api/client";
import { fetchSolutions } from "../api/solutionClient";
import { fetchResources } from "../api/resourceClient";
import type { SearchResult } from "../api/types";
import type { SolutionSummary } from "../api/solutionTypes";
import type { ResourceItem } from "../api/resourceTypes";

// 聚合搜索（spotlight 式分组下拉）：技能走真搜索接口；解决方案/资源是小本地集，
// 进页面拉一次、之后本地子串过滤。三组并排展示，点一条直接跳详情。
const RES_BASE: Record<string, string> = {
  datasource: "/data-sources",
  tool: "/tools",
  agent: "/agents",
};

export default function GlobalSearch() {
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [debounced, setDebounced] = useState("");
  const [skillHits, setSkillHits] = useState<SearchResult[]>([]);
  const [allSolutions, setAllSolutions] = useState<SolutionSummary[]>([]);
  const [allResources, setAllResources] = useState<ResourceItem[]>([]);
  const wrapRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    fetchSolutions().then((r) => setAllSolutions(r.solutions)).catch(() => {});
    fetchResources().then((r) => setAllResources(r.items)).catch(() => {});
  }, []);

  // 输入防抖 → debounced（setState 只在 timeout 里，符合 effect 规范、不触发级联渲染）
  useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 220);
    return () => clearTimeout(t);
  }, [q]);

  // debounced 变化时打技能搜索接口（setState 只在异步回调里）
  useEffect(() => {
    if (!debounced) return;
    let alive = true;
    searchSkills(debounced, 6)
      .then((r) => {
        if (alive) setSkillHits(r.results);
      })
      .catch(() => {
        if (alive) setSkillHits([]);
      });
    return () => {
      alive = false;
    };
  }, [debounced]);

  const term = q.trim().toLowerCase();
  // 防抖未追上当前输入时 = 搜索中；技能命中只在追上后显示，避免露上一次 query 的结果
  const settled = q.trim() === debounced;
  const searching = q.trim() !== "" && !settled;
  const skillShown = q.trim() !== "" && settled ? skillHits : [];
  const solHits = useMemo(
    () =>
      term
        ? allSolutions
            .filter((s) => `${s.name} ${s.description} ${s.id}`.toLowerCase().includes(term))
            .slice(0, 6)
        : [],
    [term, allSolutions],
  );
  const resHits = useMemo(
    () =>
      term
        ? allResources
            // knowledgebase 类型资源的独立管理页（/knowledge-bases）已下线，改用能力中心
            // /kb（原生知识库子系统，非 resources 注册表驱动）；旧 resources 表里如果还留着
            // 这类行，没有路由可跳，搜到也没法点，过滤掉别让用户点进 /data-sources 迷路。
            .filter((r) => r.type !== "knowledgebase")
            .filter((r) => `${r.name} ${r.type} ${r.subtype} ${r.driver ?? ""}`.toLowerCase().includes(term))
            .slice(0, 6)
        : [],
    [term, allResources],
  );

  // 外部点击 / Esc 关闭，⌘K 聚焦
  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        inputRef.current?.focus();
        setOpen(true);
      } else if (e.key === "Escape") {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, []);

  function go(to: string) {
    setOpen(false);
    setQ("");
    navigate(to);
  }

  const total = skillShown.length + solHits.length + resHits.length;
  const showPanel = open && term.length > 0;

  return (
    <div ref={wrapRef} className="relative">
      <Search className="pointer-events-none absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2 text-gray-500" />
      <input
        ref={inputRef}
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setOpen(true);
        }}
        onFocus={() => term && setOpen(true)}
        placeholder="搜索 技能 / 解决方案 / 资源..."
        className="w-full rounded-xl border border-gray-800 bg-gray-900 py-3.5 pl-12 pr-16 text-sm text-gray-100 placeholder:text-gray-500 focus:border-blue-500 focus:outline-none"
      />
      <kbd className="absolute right-4 top-1/2 -translate-y-1/2 rounded border border-gray-700 px-1.5 py-0.5 text-[11px] text-gray-500">
        ⌘K
      </kbd>

      {showPanel && (
        <div className="absolute z-30 mt-2 max-h-[60vh] w-full overflow-y-auto rounded-xl border border-gray-800 bg-gray-900 p-2 shadow-xl">
          {searching && total === 0 ? (
            <div className="flex items-center gap-2 px-3 py-6 text-sm text-gray-500">
              <Loader2 className="h-4 w-4 animate-spin" /> 搜索中…
            </div>
          ) : total === 0 ? (
            <div className="px-3 py-6 text-center text-sm text-gray-500">没有匹配「{q.trim()}」的结果</div>
          ) : (
            <>
              {skillShown.length > 0 && (
                <Group title="技能" count={skillShown.length}>
                  {skillShown.map((s) => (
                    <Row
                      key={s.id}
                      icon={<Package className="h-4 w-4 text-blue-400" />}
                      title={s.display_name || s.name}
                      sub={s.description || s.id}
                      onClick={() => go(`/skills/${s.id}`)}
                    />
                  ))}
                </Group>
              )}
              {solHits.length > 0 && (
                <Group title="解决方案" count={solHits.length}>
                  {solHits.map((s) => (
                    <Row
                      key={s.id}
                      icon={<Layers className="h-4 w-4 text-blue-400" />}
                      title={s.name}
                      sub={s.org_display_name || s.org}
                      onClick={() => go(`/solutions/${s.id}`)}
                    />
                  ))}
                </Group>
              )}
              {resHits.length > 0 && (
                <Group title="资源" count={resHits.length}>
                  {resHits.map((r) => (
                    <Row
                      key={r.id}
                      icon={<Database className="h-4 w-4 text-blue-400" />}
                      title={r.name}
                      sub={[r.driver || r.subtype, r.type].filter(Boolean).join(" · ")}
                      onClick={() => go(`${RES_BASE[r.type] ?? "/data-sources"}/${r.id}`)}
                    />
                  ))}
                </Group>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}

function Group({ title, count, children }: { title: string; count: number; children: ReactNode }) {
  return (
    <div className="py-1">
      <div className="px-3 pb-1 pt-1.5 text-[11px] font-medium uppercase tracking-wide text-gray-500">
        {title} ({count})
      </div>
      {children}
    </div>
  );
}

function Row({
  icon,
  title,
  sub,
  onClick,
}: {
  icon: ReactNode;
  title: string;
  sub: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left transition-colors hover:bg-gray-800"
    >
      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blue-500/10">{icon}</span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium text-gray-100">{title}</span>
        <span className="block truncate text-xs text-gray-500">{sub}</span>
      </span>
    </button>
  );
}
