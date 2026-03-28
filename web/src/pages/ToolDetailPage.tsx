import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  Activity,
  ArrowLeft,
  CalendarClock,
  Cpu,
  Globe,
  HeartPulse,
  Info,
  PlugZap,
  RefreshCw,
  Trash2,
  Wrench,
} from "lucide-react";
import {
  deleteProvider,
  fetchProviderDetail,
  refreshProvider,
} from "../api/toolClient";
import type {
  ToolHealthStatus,
  ToolInfo,
  ToolProviderDetail,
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
    second: "2-digit",
  }).format(date);
}

function stringifyJson(value: unknown): string {
  try {
    return JSON.stringify(value ?? {}, null, 2);
  } catch {
    return String(value);
  }
}

function ToolSchemaCard({ tool }: { tool: ToolInfo }) {
  return (
    <div className="rounded-2xl border border-gray-800 bg-gray-900 p-5">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h3 className="truncate text-lg font-semibold text-gray-50">{tool.name}</h3>
            <span className="rounded-full border border-gray-800 bg-gray-950 px-2 py-0.5 text-xs text-gray-500">
              {tool.tool_key}
            </span>
          </div>
          <p className="mt-2 text-sm leading-6 text-gray-400">
            {tool.description || "暂无描述"}
          </p>
        </div>
      </div>

      <div className="mt-5 grid gap-4 xl:grid-cols-2">
        <div className="overflow-hidden rounded-xl border border-gray-800 bg-gray-950">
          <div className="flex items-center gap-2 border-b border-gray-800 px-4 py-3 text-sm font-medium text-gray-200">
            <Info className="h-4 w-4 text-indigo-300" />
            <span>Input Schema</span>
          </div>
          <pre className="overflow-x-auto px-4 py-4 text-xs leading-6 text-gray-300">
            <code>{stringifyJson(tool.input_schema)}</code>
          </pre>
        </div>

        <div className="overflow-hidden rounded-xl border border-gray-800 bg-gray-950">
          <div className="flex items-center gap-2 border-b border-gray-800 px-4 py-3 text-sm font-medium text-gray-200">
            <Wrench className="h-4 w-4 text-indigo-300" />
            <span>Extra</span>
          </div>
          <pre className="overflow-x-auto px-4 py-4 text-xs leading-6 text-gray-300">
            <code>{stringifyJson(tool.extra)}</code>
          </pre>
        </div>
      </div>
    </div>
  );
}

export default function ToolDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [provider, setProvider] = useState<ToolProviderDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function loadProvider() {
      const providerId = Number(id);
      if (!Number.isInteger(providerId)) {
        setError("无效的 Provider ID");
        setLoading(false);
        return;
      }

      setLoading(true);
      setError(null);

      try {
        const detail = await fetchProviderDetail(providerId);
        if (!cancelled) {
          setProvider(detail);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "加载 Provider 详情失败");
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    void loadProvider();

    return () => {
      cancelled = true;
    };
  }, [id]);

  async function handleRefresh() {
    if (!provider) {
      return;
    }

    setRefreshing(true);
    setError(null);

    try {
      await refreshProvider(provider.id);
      const detail = await fetchProviderDetail(provider.id);
      setProvider(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "刷新失败");
    } finally {
      setRefreshing(false);
    }
  }

  async function handleDelete() {
    if (!provider) {
      return;
    }

    const confirmed = window.confirm(`确认删除 Provider “${provider.name}” 吗？`);
    if (!confirmed) {
      return;
    }

    setDeleting(true);
    setError(null);

    try {
      await deleteProvider(provider.id);
      navigate("/tools");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
      setDeleting(false);
    }
  }

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="h-5 w-28 animate-pulse rounded bg-gray-800" />
        <div className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="h-8 w-52 animate-pulse rounded bg-gray-800" />
          <div className="mt-4 h-5 w-32 animate-pulse rounded bg-gray-800" />
          <div className="mt-5 space-y-2">
            <div className="h-4 w-full animate-pulse rounded bg-gray-800" />
            <div className="h-4 w-4/5 animate-pulse rounded bg-gray-800" />
          </div>
        </div>
      </div>
    );
  }

  if (error && !provider) {
    return (
      <div className="rounded-3xl border border-red-800 bg-red-950/30 px-6 py-16 text-center">
        <p className="text-lg text-red-200">{error}</p>
        <Link
          to="/tools"
          className="mt-5 inline-flex items-center gap-2 rounded-xl bg-gray-800 px-4 py-2 text-sm text-gray-200 transition-colors hover:bg-gray-700"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>返回列表</span>
        </Link>
      </div>
    );
  }

  if (!provider) {
    return null;
  }

  const providerStyle = providerTypeStyles[provider.provider_type];
  const health = healthStyles[provider.health_status];
  const Icon = providerStyle.icon;

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-2 text-sm text-gray-500">
        <Link to="/tools" className="inline-flex items-center gap-1 transition-colors hover:text-gray-200">
          <ArrowLeft className="h-4 w-4" />
          <span>返回 Tool 列表</span>
        </Link>
      </div>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
        <div className="flex flex-col gap-6 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-gray-800 bg-gray-950 text-gray-100">
                <Icon className="h-5 w-5" />
              </div>
              <h1 className="truncate text-3xl font-bold text-gray-50">{provider.name}</h1>
              <span className={`rounded-full border px-3 py-1 text-sm font-medium ${providerStyle.className}`}>
                {providerStyle.label}
              </span>
            </div>

            <div className="mt-4 flex flex-wrap items-center gap-4 text-sm text-gray-300">
              <div className="flex items-center gap-2">
                <span className={`h-2.5 w-2.5 rounded-full ${health.dot}`} />
                <span>{health.label}</span>
              </div>
              <div className="flex items-center gap-2 text-gray-500">
                <CalendarClock className="h-4 w-4" />
                <span>{formatDate(provider.last_checked_at)}</span>
              </div>
              <div className="flex items-center gap-2 text-gray-500">
                <Activity className="h-4 w-4" />
                <span>{provider.tools.length} 个工具</span>
              </div>
            </div>

            <p className="mt-5 max-w-3xl text-sm leading-7 text-gray-400">
              {provider.description || "暂无描述"}
            </p>

            {provider.health_message && (
              <div className="mt-5 rounded-2xl border border-gray-800 bg-gray-950/70 px-4 py-3 text-sm text-gray-300">
                <div className="flex items-center gap-2 text-gray-200">
                  <HeartPulse className="h-4 w-4 text-indigo-300" />
                  <span>健康检查信息</span>
                </div>
                <p className="mt-2 text-gray-400">{provider.health_message}</p>
              </div>
            )}
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={handleRefresh}
              disabled={refreshing}
              className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-950 px-4 py-2.5 text-sm font-medium text-gray-200 transition-colors hover:border-indigo-500 hover:text-white disabled:cursor-not-allowed disabled:opacity-60"
            >
              <RefreshCw className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`} />
              <span>刷新</span>
            </button>
            <button
              type="button"
              onClick={handleDelete}
              disabled={deleting}
              className="inline-flex items-center gap-2 rounded-xl border border-red-800 bg-red-950/40 px-4 py-2.5 text-sm font-medium text-red-200 transition-colors hover:bg-red-950/70 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Trash2 className="h-4 w-4" />
              <span>{deleting ? "删除中..." : "删除"}</span>
            </button>
          </div>
        </div>

        <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">URL</p>
            <p className="mt-2 break-all text-sm text-gray-200">{provider.url}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">创建时间</p>
            <p className="mt-2 text-sm text-gray-200">{formatDate(provider.created_at)}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">类型</p>
            <p className="mt-2 text-sm text-gray-200">{providerStyle.label}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">标签</p>
            <div className="mt-2 flex flex-wrap gap-2">
              {provider.tags.length > 0 ? (
                provider.tags.map((tag) => (
                  <span
                    key={tag}
                    className="rounded-full border border-gray-800 bg-gray-900 px-2.5 py-1 text-xs text-gray-400"
                  >
                    {tag}
                  </span>
                ))
              ) : (
                <span className="text-sm text-gray-500">暂无标签</span>
              )}
            </div>
          </div>
        </div>
      </section>

      <section className="space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-xl font-semibold text-gray-50">工具列表</h2>
          <span className="text-sm text-gray-500">{provider.tools.length} 个工具</span>
        </div>

        {provider.tools.length === 0 ? (
          <div className="rounded-3xl border border-dashed border-gray-800 bg-gray-900/70 px-6 py-16 text-center">
            <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-full bg-gray-800">
              <Wrench className="h-8 w-8 text-gray-500" />
            </div>
            <p className="mt-5 text-lg text-gray-300">暂无工具</p>
          </div>
        ) : (
          <div className="space-y-4">
            {provider.tools.map((tool) => (
              <ToolSchemaCard key={tool.id} tool={tool} />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
