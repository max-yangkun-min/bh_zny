import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  CalendarClock,
  CirclePlus,
  Image,
  List,
  Sparkles,
  Wrench,
} from "lucide-react";
import { fetchResources } from "../api/resourceClient";
import type { ResourceItem } from "../api/resourceTypes";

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

export default function ScenarioListPage() {
  const [items, setItems] = useState<ResourceItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      setLoading(true);
      setError(null);

      try {
        const res = await fetchResources("scenario");
        if (!cancelled) setItems(res.items);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载场景列表失败");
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
            <div className="inline-flex items-center gap-2 rounded-full border border-amber-500/20 bg-amber-500/10 px-3 py-1 text-sm text-amber-300">
              <Sparkles className="h-4 w-4" />
              <span>场景编排与管理</span>
            </div>
            <h1 className="mt-5 text-4xl font-extrabold tracking-tight text-gray-50 sm:text-5xl">
              场景管理
            </h1>
            <p className="mt-3 max-w-2xl text-base text-gray-400 sm:text-lg">
              管理和发现各类业务场景
            </p>
          </div>
          <Link
            to="/scenarios/register"
            className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500"
          >
            <CirclePlus className="h-4 w-4" />
            <span>创建场景</span>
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
            <Sparkles className="h-8 w-8 text-gray-500" />
          </div>
          <p className="mt-5 text-lg text-gray-300">暂无已创建的场景</p>
          <p className="mt-2 text-sm text-gray-500">创建场景以组织技能和示例</p>
        </div>
      )}

      {!loading && !error && items.length > 0 && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {items.map((item) => {
            const itemImage = (item.extra?.image as string) ?? null;
            const itemSkills = (item.extra?.skills as string[]) ?? [];
            const itemExamples = (item.extra?.examples as string[]) ?? [];

            return (
              <Link
                key={item.id}
                to={`/scenarios/${item.id}`}
                className="card-gradient-border block p-5 transition-transform duration-200 hover:scale-[1.01]"
              >
                <div className="flex items-start gap-4">
                  {itemImage ? (
                    <img
                      src={itemImage}
                      alt={item.name}
                      className="h-14 w-14 shrink-0 rounded-xl border border-gray-800 object-cover"
                    />
                  ) : (
                    <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-xl border border-gray-800 bg-gray-950 text-gray-500">
                      <Image className="h-6 w-6" />
                    </div>
                  )}
                  <div className="min-w-0">
                    <h2 className="truncate text-lg font-semibold text-gray-50">
                      {item.name}
                    </h2>
                    <p className="mt-1 line-clamp-2 text-sm leading-6 text-gray-400">
                      {item.description || "暂无描述"}
                    </p>
                  </div>
                </div>

                <div className="mt-4 flex flex-wrap items-center gap-3">
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-indigo-500/30 bg-indigo-500/15 px-2.5 py-1 text-xs font-medium text-indigo-300">
                    <Wrench className="h-3 w-3" />
                    {itemSkills.length} 个技能
                  </span>
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/30 bg-amber-500/15 px-2.5 py-1 text-xs font-medium text-amber-300">
                    <List className="h-3 w-3" />
                    {itemExamples.length} 个示例
                  </span>
                </div>

                <div className="mt-4 flex items-center gap-2 text-xs text-gray-500">
                  <CalendarClock className="h-3.5 w-3.5" />
                  <span>{formatDate(item.created_at)}</span>
                </div>
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
}
