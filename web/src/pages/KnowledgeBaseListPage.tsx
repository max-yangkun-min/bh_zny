import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Brain, CalendarClock, CirclePlus, Database } from "lucide-react";
import { fetchResources } from "../api/resourceClient";
import { TestBadge } from "../components/TestBadge";
import type { ResourceItem } from "../api/resourceTypes";

const subtypeStyles: Record<string, { label: string; className: string; icon: typeof Brain }> = {
  dify: {
    label: "Dify",
    className: "bg-purple-500/15 text-purple-300 border-purple-500/30",
    icon: Brain,
  },
};

function formatDate(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export default function KnowledgeBaseListPage() {
  const [items, setItems] = useState<ResourceItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      setLoading(true);
      setError(null);

      try {
        const res = await fetchResources("knowledgebase");
        if (!cancelled) setItems(res.items);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载知识库列表失败");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    void load();
    return () => { cancelled = true; };
  }, []);

  return (
    <div className="space-y-8">
      <section className="pt-8">
        <div className="flex flex-col gap-6 md:flex-row md:items-end md:justify-between">
          <div>
            <div className="inline-flex items-center gap-2 rounded-full border border-purple-500/20 bg-purple-500/10 px-3 py-1 text-sm text-purple-300">
              <Brain className="h-4 w-4" />
              <span>知识检索与管理</span>
            </div>
            <h1 className="mt-5 text-4xl font-extrabold tracking-tight text-gray-50 sm:text-5xl">
              知识库管理
            </h1>
            <p className="mt-3 max-w-2xl text-base text-gray-400 sm:text-lg">
              管理和发现各类知识库服务
            </p>
          </div>
          <Link
            to="/knowledge-bases/register"
            className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500"
          >
            <CirclePlus className="h-4 w-4" />
            <span>注册知识库</span>
          </Link>
        </div>
      </section>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      {loading && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }).map((_, index) => (
            <div key={index} className="rounded-2xl border border-gray-800 bg-gray-900 p-5">
              <div className="flex items-center justify-between">
                <div className="h-6 w-28 animate-pulse rounded bg-gray-800" />
                <div className="h-6 w-16 animate-pulse rounded-full bg-gray-800" />
              </div>
              <div className="mt-4 space-y-2">
                <div className="h-3 w-full animate-pulse rounded bg-gray-800" />
                <div className="h-3 w-4/5 animate-pulse rounded bg-gray-800" />
              </div>
              <div className="mt-6 h-4 w-32 animate-pulse rounded bg-gray-800" />
            </div>
          ))}
        </div>
      )}

      {!loading && !error && items.length === 0 && (
        <div className="rounded-3xl border border-dashed border-gray-800 bg-gray-900/70 px-6 py-16 text-center">
          <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-full bg-gray-800">
            <Database className="h-8 w-8 text-gray-500" />
          </div>
          <p className="mt-5 text-lg text-gray-300">暂无已注册的知识库</p>
          <p className="mt-2 text-sm text-gray-500">从 Dify 开始接入知识库</p>
        </div>
      )}

      {!loading && !error && items.length > 0 && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {items.map((item) => {
            const style = subtypeStyles[item.subtype] ?? {
              label: item.subtype,
              className: "bg-gray-500/15 text-gray-300 border-gray-500/30",
              icon: Brain,
            };
            const Icon = style.icon;

            return (
              <Link
                key={item.id}
                to={`/knowledge-bases/${item.id}`}
                className="card-gradient-border block p-5 transition-transform duration-200 hover:scale-[1.01]"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-3 min-w-0">
                    <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-gray-800 bg-gray-950 text-gray-200">
                      <Icon className="h-5 w-5" />
                    </div>
                    <h2 className="truncate text-lg font-semibold text-gray-50">
                      {item.name}
                    </h2>
                    <TestBadge resource={item} />
                  </div>
                  <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${style.className}`}>
                    <Icon className="h-3 w-3" />
                    {style.label}
                  </span>
                </div>

                <p className="mt-4 line-clamp-2 min-h-11 text-sm leading-6 text-gray-400">
                  {item.description || "暂无描述"}
                </p>

                <div className="mt-5 flex items-center gap-2 text-xs text-gray-500">
                  <CalendarClock className="h-3.5 w-3.5" />
                  <span>{formatDate(item.created_at)}</span>
                </div>

                {item.tags.length > 0 && (
                  <div className="mt-4 flex flex-wrap gap-2">
                    {item.tags.slice(0, 4).map((tag) => (
                      <span
                        key={tag}
                        className="rounded-full border border-gray-800 bg-gray-950 px-2.5 py-1 text-xs text-gray-400"
                      >
                        {tag}
                      </span>
                    ))}
                  </div>
                )}
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
}
