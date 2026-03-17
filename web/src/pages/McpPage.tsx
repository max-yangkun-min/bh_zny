import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  CircleDashed,
  Copy,
  HelpCircle,
  RefreshCw,
  Server,
  Wrench,
  XCircle,
} from "lucide-react";
import { fetchMcpEndpoints, fetchMcpLogs } from "../api/client";
import type { McpEndpoint, McpLogEntry } from "../api/types";

const REFRESH_INTERVAL_MS = 10_000;

function formatTimestamp(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString();
}

function statusTone(status: McpEndpoint["status"]): string {
  switch (status) {
    case "loaded":
      return "bg-emerald-500/15 text-emerald-300 border-emerald-500/20";
    case "dirty":
      return "bg-amber-500/15 text-amber-300 border-amber-500/20";
    case "error":
      return "bg-rose-500/15 text-rose-300 border-rose-500/20";
    default:
      return "bg-slate-500/15 text-slate-300 border-slate-500/20";
  }
}

function statusLabel(status: McpEndpoint["status"]): string {
  switch (status) {
    case "loaded":
      return "在线";
    case "dirty":
      return "待更新";
    case "error":
      return "错误";
    default:
      return "未加载";
  }
}

export default function McpPage() {
  const [endpoints, setEndpoints] = useState<McpEndpoint[]>([]);
  const [logs, setLogs] = useState<McpLogEntry[]>([]);
  const [selectedSkillId, setSelectedSkillId] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expandedCards, setExpandedCards] = useState<Set<string>>(new Set());

  const loadData = useCallback(
    async (background = false) => {
      if (background) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      setError(null);

      try {
        const [endpointRes, logRes] = await Promise.all([
          fetchMcpEndpoints(),
          fetchMcpLogs(selectedSkillId || undefined, 100),
        ]);
        setEndpoints(endpointRes.endpoints);
        setLogs(logRes.logs);
      } catch (err) {
        setError(err instanceof Error ? err.message : "加载 MCP 数据失败");
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [selectedSkillId]
  );

  useEffect(() => {
    loadData();
  }, [loadData]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      loadData(true);
    }, REFRESH_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [loadData]);

  const stats = useMemo(() => {
    return {
      total: endpoints.length,
      loaded: endpoints.filter((item) => item.status === "loaded").length,
      dirty: endpoints.filter((item) => item.status === "dirty").length,
      error: endpoints.filter((item) => item.status === "error").length,
    };
  }, [endpoints]);

  const handleCopy = async (url: string) => {
    const fullUrl = `${window.location.origin}${url}`;
    await navigator.clipboard.writeText(fullUrl);
  };

  return (
    <div className="space-y-8">
      <section className="relative overflow-hidden rounded-3xl border border-cyan-500/20 bg-gradient-to-br from-cyan-500/10 via-slate-950 to-gray-950 p-8 shadow-2xl shadow-cyan-950/20">
        <div className="absolute inset-0 bg-[radial-gradient(circle_at_top_left,_rgba(34,211,238,0.16),_transparent_38%),radial-gradient(circle_at_bottom_right,_rgba(59,130,246,0.12),_transparent_32%)]" />
        <div className="relative flex flex-col gap-6 lg:flex-row lg:items-end lg:justify-between">
          <div className="space-y-4">
            <div className="inline-flex items-center gap-2 rounded-full border border-cyan-400/20 bg-cyan-400/10 px-3 py-1 text-sm text-cyan-200">
              <Activity className="h-4 w-4" />
              <span>MCP Registry</span>
            </div>
            <div>
              <h1 className="text-4xl font-bold tracking-tight text-gray-50">MCP 运行态面板</h1>
              <p className="mt-2 max-w-2xl text-sm leading-6 text-gray-300">
                查看已暴露的 MCP endpoint、脏状态与最近 100 条工具调用日志。
              </p>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-2xl border border-white/10 bg-white/5 p-4 backdrop-blur">
              <div className="text-xs uppercase tracking-[0.2em] text-gray-400">端点总数</div>
              <div className="mt-2 text-2xl font-semibold text-gray-50">{stats.total}</div>
            </div>
            <div className="rounded-2xl border border-emerald-500/20 bg-emerald-500/10 p-4">
              <div className="text-xs uppercase tracking-[0.2em] text-emerald-300/80">在线</div>
              <div className="mt-2 text-2xl font-semibold text-emerald-100">{stats.loaded}</div>
            </div>
            <div className="group/dirty relative rounded-2xl border border-amber-500/20 bg-amber-500/10 p-4">
              <div className="flex items-center gap-1 text-xs uppercase tracking-[0.2em] text-amber-300/80">
                <span>待更新</span>
                <HelpCircle className="h-3.5 w-3.5 opacity-0 transition-opacity group-hover/dirty:opacity-100" />
              </div>
              <div className="mt-2 text-2xl font-semibold text-amber-100">{stats.dirty}</div>
              <div className="pointer-events-none absolute bottom-full left-1/2 z-50 mb-2 w-56 -translate-x-1/2 rounded-xl border border-amber-500/20 bg-gray-900 px-3 py-2 text-xs leading-relaxed text-gray-200 opacity-0 shadow-lg transition-opacity group-hover/dirty:opacity-100">
                工具代码文件已变更但尚未重新加载，下次调用时会自动更新
                <div className="absolute left-1/2 top-full -translate-x-1/2 border-4 border-transparent border-t-gray-900" />
              </div>
            </div>
            <div className="rounded-2xl border border-rose-500/20 bg-rose-500/10 p-4">
              <div className="text-xs uppercase tracking-[0.2em] text-rose-300/80">错误</div>
              <div className="mt-2 text-2xl font-semibold text-rose-100">{stats.error}</div>
            </div>
          </div>
        </div>
      </section>

      {error && (
        <div className="rounded-2xl border border-rose-500/20 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      <section className="rounded-3xl border border-gray-800 bg-gray-950/70 p-6 shadow-xl shadow-black/10">
        <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="flex items-center gap-2 text-xl font-semibold text-gray-50">
              <Server className="h-5 w-5 text-cyan-300" />
              <span>Endpoint 列表</span>
            </h2>
            <p className="mt-1 text-sm text-gray-400">路径通过 Streamable HTTP 暴露，点击可过滤下方日志。</p>
          </div>
          <button
            onClick={() => loadData(true)}
            disabled={refreshing}
            className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-900 px-4 py-2 text-sm text-gray-200 transition hover:border-cyan-400/30 hover:text-white disabled:cursor-not-allowed disabled:opacity-60"
          >
            <RefreshCw className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`} />
            <span>{refreshing ? "刷新中..." : "立即刷新"}</span>
          </button>
        </div>

        {loading ? (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {Array.from({ length: 6 }).map((_, index) => (
              <div key={index} className="rounded-2xl border border-gray-800 bg-gray-900/80 p-5">
                <div className="h-4 w-20 animate-pulse rounded bg-gray-800" />
                <div className="mt-4 h-6 w-2/3 animate-pulse rounded bg-gray-800" />
                <div className="mt-3 h-4 w-full animate-pulse rounded bg-gray-800" />
                <div className="mt-2 h-4 w-3/4 animate-pulse rounded bg-gray-800" />
              </div>
            ))}
          </div>
        ) : endpoints.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-gray-800 bg-gray-900/50 px-6 py-12 text-center">
            <CircleDashed className="mx-auto h-10 w-10 text-gray-600" />
            <p className="mt-4 text-gray-300">当前没有检测到可用的 MCP endpoint</p>
            <p className="mt-2 text-sm text-gray-500">在 skill release 版本目录添加 `tools.py` 后会显示在这里。</p>
          </div>
        ) : (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {endpoints.map((endpoint) => {
              const isExpanded = expandedCards.has(endpoint.skill_id);
              return (
              <div
                key={endpoint.skill_id}
                onClick={() =>
                  setSelectedSkillId((prev) => (prev === endpoint.skill_id ? "" : endpoint.skill_id))
                }
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    setSelectedSkillId((prev) => (prev === endpoint.skill_id ? "" : endpoint.skill_id));
                  }
                }}
                role="button"
                tabIndex={0}
                className={`rounded-2xl border p-5 text-left transition ${
                  selectedSkillId === endpoint.skill_id
                    ? "border-cyan-400/40 bg-cyan-400/10 shadow-lg shadow-cyan-950/20"
                    : "border-gray-800 bg-gray-900/80 hover:border-gray-700 hover:bg-gray-900"
                }`}
              >
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <div className="text-xs uppercase tracking-[0.22em] text-gray-500">Skill ID</div>
                    <div className="mt-2 text-lg font-semibold text-gray-50">{endpoint.skill_id}</div>
                  </div>
                  <span className={`shrink-0 whitespace-nowrap rounded-full border px-2.5 py-1 text-xs ${statusTone(endpoint.status)}`}>
                    {statusLabel(endpoint.status)}
                  </span>
                </div>

                <div className="mt-4 space-y-3 text-sm text-gray-300">
                  <div className="truncate rounded-xl border border-gray-800 bg-black/20 px-3 py-2 font-mono text-xs text-cyan-200" title={`${window.location.origin}${endpoint.url}`}>
                    {window.location.origin}
                    {endpoint.url}
                  </div>
                  <div className="flex items-center justify-between text-gray-400">
                    <button
                      onClick={(event) => {
                        event.stopPropagation();
                        setExpandedCards((prev) => {
                          const next = new Set(prev);
                          if (next.has(endpoint.skill_id)) {
                            next.delete(endpoint.skill_id);
                          } else {
                            next.add(endpoint.skill_id);
                          }
                          return next;
                        });
                      }}
                      className="inline-flex items-center gap-1 text-xs transition hover:text-gray-200"
                    >
                      <ChevronDown className={`h-3.5 w-3.5 transition-transform ${isExpanded ? "rotate-180" : ""}`} />
                      <span>{endpoint.tool_count} 个工具</span>
                    </button>
                    <button
                      onClick={(event) => {
                        event.stopPropagation();
                        void handleCopy(endpoint.url);
                      }}
                      className="inline-flex items-center gap-1 text-xs text-cyan-300 transition hover:text-cyan-200"
                    >
                      <Copy className="h-3.5 w-3.5" />
                      <span>复制地址</span>
                    </button>
                  </div>
                  {isExpanded && (
                    <div className="flex flex-wrap gap-2">
                      {endpoint.tool_names.length > 0 ? (
                        endpoint.tool_names.map((toolName) => (
                          <span
                            key={toolName}
                            className="inline-flex items-center gap-1 rounded-full border border-gray-700 bg-gray-800/80 px-2.5 py-1 text-xs text-gray-200"
                          >
                            <Wrench className="h-3 w-3 text-cyan-300" />
                            <span>{toolName}</span>
                          </span>
                        ))
                      ) : (
                        <span className="text-xs text-gray-500">工具将在首次加载后显示</span>
                      )}
                    </div>
                  )}
                  {endpoint.error && (
                    <div className="rounded-xl border border-rose-500/20 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
                      {endpoint.error}
                    </div>
                  )}
                </div>
              </div>
              );
            })}
          </div>
        )}
      </section>

      <section className="rounded-3xl border border-gray-800 bg-gray-950/70 p-6 shadow-xl shadow-black/10">
        <div className="mb-6 flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
          <div>
            <h2 className="text-xl font-semibold text-gray-50">最近调用日志</h2>
            <p className="mt-1 text-sm text-gray-400">
              {selectedSkillId ? `当前筛选：${selectedSkillId}` : "显示所有 endpoint 的最新调用"}
            </p>
          </div>
          {selectedSkillId && (
            <button
              onClick={() => setSelectedSkillId("")}
              className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-900 px-4 py-2 text-sm text-gray-200 transition hover:border-gray-600 hover:text-white"
            >
              <XCircle className="h-4 w-4" />
              <span>清除筛选</span>
            </button>
          )}
        </div>

        {loading ? (
          <div className="space-y-3">
            {Array.from({ length: 8 }).map((_, index) => (
              <div key={index} className="h-14 animate-pulse rounded-2xl bg-gray-900" />
            ))}
          </div>
        ) : logs.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-gray-800 bg-gray-900/40 px-6 py-12 text-center">
            <AlertTriangle className="mx-auto h-10 w-10 text-gray-600" />
            <p className="mt-4 text-gray-300">还没有可展示的调用日志</p>
            <p className="mt-2 text-sm text-gray-500">客户端发起工具调用后，这里会保留最近 100 条记录。</p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-gray-800 text-sm">
              <thead>
                <tr className="text-left text-xs uppercase tracking-[0.18em] text-gray-500">
                  <th className="pb-3 pr-4">时间</th>
                  <th className="pb-3 pr-4">Skill</th>
                  <th className="pb-3 pr-4">工具</th>
                  <th className="pb-3 pr-4">参数摘要</th>
                  <th className="pb-3 pr-4">结果摘要</th>
                  <th className="pb-3 pr-4">耗时</th>
                  <th className="pb-3">状态</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-900">
                {logs.map((log, index) => (
                  <tr key={`${log.timestamp}-${index}`} className="align-top text-gray-200">
                    <td className="py-4 pr-4 text-gray-400">{formatTimestamp(log.timestamp)}</td>
                    <td className="py-4 pr-4">
                      <span className="rounded-full border border-gray-800 bg-gray-900 px-2.5 py-1 text-xs text-gray-300">
                        {log.skill_id}
                      </span>
                    </td>
                    <td className="py-4 pr-4 font-medium text-cyan-200">{log.tool_name}</td>
                    <td className="py-4 pr-4">
                      <code className="whitespace-pre-wrap break-all rounded-xl bg-black/30 px-3 py-2 text-xs text-gray-300">
                        {log.arguments_summary}
                      </code>
                    </td>
                    <td className="py-4 pr-4">
                      <code className="whitespace-pre-wrap break-all rounded-xl bg-black/30 px-3 py-2 text-xs text-gray-300">
                        {log.result_summary}
                      </code>
                    </td>
                    <td className="py-4 pr-4 text-gray-400">{log.duration_ms.toFixed(1)} ms</td>
                    <td className="py-4">
                      <span
                        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs ${
                          log.success
                            ? "border-emerald-500/20 bg-emerald-500/10 text-emerald-200"
                            : "border-rose-500/20 bg-rose-500/10 text-rose-200"
                        }`}
                      >
                        {log.success ? (
                          <CheckCircle2 className="h-3.5 w-3.5" />
                        ) : (
                          <AlertTriangle className="h-3.5 w-3.5" />
                        )}
                        <span>{log.success ? "成功" : "失败"}</span>
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
