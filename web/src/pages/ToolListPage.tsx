import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  CalendarClock,
  CirclePlus,
  Cpu,
  Globe,
  HeartPulse,
  PlugZap,
  Wrench,
} from "lucide-react";
import { fetchProviders } from "../api/toolClient";
import type {
  ToolHealthStatus,
  ToolProviderSummary,
  ToolProviderType,
} from "../api/toolTypes";

const providerTypeStyles: Record<ToolProviderType, { label: string; className: string; icon: typeof Cpu }> = {
  mcp: {
    label: "MCP",
    className: "bg-blue-500/15 text-blue-300 border-blue-500/30",
    icon: Cpu,
  },
  openapi: {
    label: "OpenAPI",
    className: "bg-green-500/15 text-green-300 border-green-500/30",
    icon: Globe,
  },
  n8n: {
    label: "n8n",
    className: "bg-orange-500/15 text-orange-300 border-orange-500/30",
    icon: PlugZap,
  },
  dify: {
    label: "Dify",
    className: "bg-purple-500/15 text-purple-300 border-purple-500/30",
    icon: Wrench,
  },
};

const healthStyles: Record<ToolHealthStatus, { label: string; dot: string }> = {
  healthy: { label: "Healthy", dot: "bg-green-400" },
  unhealthy: { label: "Unhealthy", dot: "bg-red-400" },
  unknown: { label: "Unknown", dot: "bg-gray-500" },
};

function formatDate(value: string | null): string {
  if (!value) {
    return "未检查";
  }

  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }

  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export default function ToolListPage() {
  const [providers, setProviders] = useState<ToolProviderSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function loadProviders() {
      setLoading(true);
      setError(null);

      try {
        const list = await fetchProviders();
        if (cancelled) {
          return;
        }
        setProviders(list.providers);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "加载 Tool Provider 失败");
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    void loadProviders();

    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="space-y-8">
      <section className="pt-8">
        <div className="flex flex-col gap-6 md:flex-row md:items-end md:justify-between">
          <div>
            <div className="inline-flex items-center gap-2 rounded-full border border-indigo-500/20 bg-indigo-500/10 px-3 py-1 text-sm text-indigo-300">
              <HeartPulse className="h-4 w-4" />
              <span>统一管理工具服务</span>
            </div>
            <h1 className="mt-5 text-4xl font-extrabold tracking-tight text-gray-50 sm:text-5xl">
              Tool Registry
            </h1>
            <p className="mt-3 max-w-2xl text-base text-gray-400 sm:text-lg">
              管理和发现各类工具服务
            </p>
          </div>
          <Link
            to="/tools/register"
            className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-medium text-white transition-colors hover:bg-indigo-500"
          >
            <CirclePlus className="h-4 w-4" />
            <span>注册工具</span>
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
              <div className="mt-4 h-4 w-32 animate-pulse rounded bg-gray-800" />
              <div className="mt-4 space-y-2">
                <div className="h-3 w-full animate-pulse rounded bg-gray-800" />
                <div className="h-3 w-4/5 animate-pulse rounded bg-gray-800" />
              </div>
              <div className="mt-6 grid grid-cols-2 gap-3">
                <div className="h-12 animate-pulse rounded-xl bg-gray-800" />
                <div className="h-12 animate-pulse rounded-xl bg-gray-800" />
              </div>
            </div>
          ))}
        </div>
      )}

      {!loading && !error && providers.length === 0 && (
        <div className="rounded-3xl border border-dashed border-gray-800 bg-gray-900/70 px-6 py-16 text-center">
          <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-full bg-gray-800">
            <Wrench className="h-8 w-8 text-gray-500" />
          </div>
          <p className="mt-5 text-lg text-gray-300">暂无已注册的工具服务</p>
          <p className="mt-2 text-sm text-gray-500">从 MCP、OpenAPI、n8n 或 Dify 开始接入</p>
        </div>
      )}

      {!loading && !error && providers.length > 0 && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {providers.map((provider) => {
            const providerStyle = providerTypeStyles[provider.provider_type];
            const health = healthStyles[provider.health_status];
            const Icon = providerStyle.icon;

            return (
              <Link
                key={provider.id}
                to={`/tools/${provider.id}`}
                className="card-gradient-border block p-5 transition-transform duration-200 hover:scale-[1.01]"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-3">
                      <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-gray-800 bg-gray-950 text-gray-200">
                        <Icon className="h-5 w-5" />
                      </div>
                      <div className="min-w-0">
                        <h2 className="truncate text-lg font-semibold text-gray-50">
                          {provider.name}
                        </h2>
                        <p className="truncate text-sm text-gray-500">{provider.url}</p>
                      </div>
                    </div>
                  </div>
                  <span className={`shrink-0 rounded-full border px-2.5 py-1 text-xs font-medium ${providerStyle.className}`}>
                    {providerStyle.label}
                  </span>
                </div>

                <div className="mt-5 flex items-center gap-2 text-sm text-gray-300">
                  <span className={`h-2.5 w-2.5 rounded-full ${health.dot}`} />
                  <span>{health.label}</span>
                  {provider.health_message && (
                    <span className="truncate text-gray-500">· {provider.health_message}</span>
                  )}
                </div>

                <p className="mt-4 line-clamp-2 min-h-11 text-sm leading-6 text-gray-400">
                  {provider.description || "暂无描述"}
                </p>

                <div className="mt-5 grid grid-cols-2 gap-3">
                  <div className="rounded-xl border border-gray-800 bg-gray-950/70 px-4 py-3">
                    <div className="flex items-center gap-2 text-xs uppercase tracking-[0.18em] text-gray-500">
                      <Activity className="h-3.5 w-3.5" />
                      <span>工具数</span>
                    </div>
                    <p className="mt-2 text-lg font-semibold text-gray-50">{provider.tool_count}</p>
                  </div>
                  <div className="rounded-xl border border-gray-800 bg-gray-950/70 px-4 py-3">
                    <div className="flex items-center gap-2 text-xs uppercase tracking-[0.18em] text-gray-500">
                      <CalendarClock className="h-3.5 w-3.5" />
                      <span>最后检查</span>
                    </div>
                    <p className="mt-2 text-sm font-medium text-gray-200">
                      {formatDate(provider.last_checked_at)}
                    </p>
                  </div>
                </div>

                {provider.tags.length > 0 && (
                  <div className="mt-4 flex flex-wrap gap-2">
                    {provider.tags.slice(0, 4).map((tag) => (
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
