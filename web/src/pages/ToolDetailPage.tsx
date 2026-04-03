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
  Pencil,
  RefreshCw,
  Save,
  Send,
  Trash2,
  X,
} from "lucide-react";
import {
  deleteResource,
  discoverTools,
  fetchResource,
  updateResource,
} from "../api/resourceClient";
import type {
  ResourceDetail,
  ToolInfo,
} from "../api/resourceTypes";

const providerTypeStyles: Record<string, { label: string; className: string; icon: typeof Cpu }> = {
  mcp: {
    label: "MCP",
    className: "bg-blue-500/15 text-blue-300 border-blue-500/30",
    icon: Cpu,
  },
  http: {
    label: "HTTP",
    className: "bg-green-500/15 text-green-300 border-green-500/30",
    icon: Globe,
  },
};

const healthStyles: Record<string, { label: string; dot: string }> = {
  healthy: { label: "正常", dot: "bg-green-400" },
  unhealthy: { label: "异常", dot: "bg-red-400" },
  unknown: { label: "未知", dot: "bg-gray-500" },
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

interface SchemaProperty {
  name: string;
  type: string;
  description: string;
  required: boolean;
  defaultValue: string;
  extra: string;
}

function parseSchemaProperties(raw: unknown): SchemaProperty[] {
  if (!raw || typeof raw !== "object") return [];

  let schema: Record<string, unknown>;
  if (typeof raw === "string") {
    try {
      schema = JSON.parse(raw);
    } catch {
      return [];
    }
  } else {
    schema = raw as Record<string, unknown>;
  }

  const properties = schema.properties as Record<string, Record<string, unknown>> | undefined;
  if (!properties || typeof properties !== "object") return [];

  const requiredSet = new Set(
    Array.isArray(schema.required) ? (schema.required as string[]) : [],
  );

  return Object.entries(properties).map(([name, prop]) => {
    const enumVals = Array.isArray(prop.enum) ? prop.enum.join(" | ") : "";
    const type = (prop.type as string) || (enumVals ? "enum" : "object");
    return {
      name,
      type,
      description: (prop.description as string) || (prop.title as string) || "",
      required: requiredSet.has(name),
      defaultValue: prop.default !== undefined ? String(prop.default) : "",
      extra: enumVals ? `可选值: ${enumVals}` : "",
    };
  });
}

function parseExtra(raw: unknown): Record<string, string> {
  if (!raw || typeof raw !== "object") return {};
  let obj: Record<string, unknown>;
  if (typeof raw === "string") {
    try {
      obj = JSON.parse(raw);
    } catch {
      return {};
    }
  } else {
    obj = raw as Record<string, unknown>;
  }
  const result: Record<string, string> = {};
  for (const [k, v] of Object.entries(obj)) {
    if (v !== undefined && v !== null && v !== "") result[k] = String(v);
  }
  return result;
}

const extraLabels: Record<string, string> = {
  method: "HTTP 方法",
  path: "路径",
  operation_id: "操作 ID",
};

function ToolSchemaCard({ tool, resourceId }: { tool: ToolInfo; resourceId: number }) {
  const params = parseSchemaProperties(tool.input_schema);
  const extra = parseExtra(tool.extra);
  const extraEntries = Object.entries(extra);

  const [showTest, setShowTest] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{
    success: boolean;
    message: string;
    status_code?: number;
    body?: unknown;
    latency_ms?: number | null;
  } | null>(null);
  const [testParams, setTestParams] = useState<Record<string, string>>({});

  const httpMethod = extra.method || "GET";
  const httpPath = extra.path || "/";

  async function handleTest() {
    setTesting(true);
    setTestResult(null);
    try {
      const { executeAction } = await import("../api/resourceClient");
      const queryParams: Record<string, string> = {};
      const bodyObj: Record<string, unknown> = {};
      for (const p of params) {
        const val = testParams[p.name];
        if (!val) continue;
        // Simple heuristic: path/query params vs body
        if (httpMethod === "GET" || httpMethod === "DELETE") {
          queryParams[p.name] = val;
        } else {
          try { bodyObj[p.name] = JSON.parse(val); } catch { bodyObj[p.name] = val; }
        }
      }
      const result = await executeAction(resourceId, "endpoint_test", {
        method: httpMethod,
        path: httpPath,
        query: Object.keys(queryParams).length > 0 ? queryParams : undefined,
        body: Object.keys(bodyObj).length > 0 ? bodyObj : undefined,
      });
      setTestResult({
        success: result.success,
        message: result.message,
        status_code: result.data.status_code as number | undefined,
        body: result.data.body,
        latency_ms: result.latency_ms,
      });
    } catch (err) {
      setTestResult({
        success: false,
        message: err instanceof Error ? err.message : "请求失败",
      });
    } finally {
      setTesting(false);
    }
  }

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
        {extra.method && extra.path && (
          <button
            type="button"
            onClick={() => setShowTest(!showTest)}
            className={`shrink-0 inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
              showTest
                ? "border-indigo-500/40 bg-indigo-500/15 text-indigo-300"
                : "border-gray-700 bg-gray-950 text-gray-400 hover:text-gray-200 hover:border-gray-600"
            }`}
          >
            <Send className="h-3 w-3" />
            <span>测试</span>
          </button>
        )}
      </div>

      {extraEntries.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-3">
          {extraEntries.map(([key, value]) => (
            <div key={key} className="flex items-center gap-2 rounded-lg border border-gray-800 bg-gray-950/60 px-3 py-1.5 text-sm">
              <span className="text-gray-500">{extraLabels[key] || key}</span>
              <span className="font-mono text-gray-200">{value}</span>
            </div>
          ))}
        </div>
      )}

      {params.length > 0 ? (
        <div className="mt-5 overflow-hidden rounded-xl border border-gray-800 bg-gray-950">
          <div className="flex items-center gap-2 border-b border-gray-800 px-4 py-3 text-sm font-medium text-gray-200">
            <Info className="h-4 w-4 text-indigo-300" />
            <span>参数列表</span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-gray-800 text-xs uppercase tracking-wider text-gray-500">
                  <th className="px-4 py-3 font-medium">参数名</th>
                  <th className="px-4 py-3 font-medium">类型</th>
                  <th className="px-4 py-3 font-medium">必填</th>
                  <th className="px-4 py-3 font-medium">说明</th>
                  <th className="px-4 py-3 font-medium">默认值</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-800/60">
                {params.map((param) => (
                  <tr key={param.name} className="text-gray-300">
                    <td className="whitespace-nowrap px-4 py-3 font-mono text-gray-100">{param.name}</td>
                    <td className="whitespace-nowrap px-4 py-3">
                      <span className="rounded-md border border-gray-700 bg-gray-900 px-2 py-0.5 text-xs text-gray-400">
                        {param.type}
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      {param.required ? (
                        <span className="text-xs font-medium text-amber-400">是</span>
                      ) : (
                        <span className="text-xs text-gray-600">否</span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-gray-400">
                      {param.description}
                      {param.extra && <span className="ml-2 text-xs text-gray-600">({param.extra})</span>}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-gray-500">{param.defaultValue || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        <div className="mt-5 rounded-xl border border-dashed border-gray-800 bg-gray-950/40 px-4 py-6 text-center text-sm text-gray-500">
          暂无参数信息
        </div>
      )}

      {/* Inline test panel */}
      {showTest && (
        <div className="mt-5 rounded-xl border border-indigo-500/20 bg-indigo-950/10 p-4 space-y-4">
          <div className="flex items-center gap-3">
            <span className={`rounded-md px-2 py-1 text-xs font-bold ${
              httpMethod === "GET" ? "bg-green-500/20 text-green-300" :
              httpMethod === "POST" ? "bg-blue-500/20 text-blue-300" :
              httpMethod === "PUT" ? "bg-amber-500/20 text-amber-300" :
              httpMethod === "DELETE" ? "bg-red-500/20 text-red-300" :
              "bg-gray-500/20 text-gray-300"
            }`}>{httpMethod}</span>
            <code className="text-sm text-gray-300">{httpPath}</code>
          </div>

          {params.length > 0 && (
            <div className="grid gap-3 md:grid-cols-2">
              {params.map((p) => (
                <div key={p.name}>
                  <label className="mb-1 block text-xs text-gray-400">
                    {p.name}
                    {p.required && <span className="text-red-400"> *</span>}
                    {p.type && <span className="ml-1 text-gray-600">({p.type})</span>}
                  </label>
                  <input
                    type="text"
                    value={testParams[p.name] ?? ""}
                    onChange={(e) => setTestParams({ ...testParams, [p.name]: e.target.value })}
                    placeholder={p.description || p.name}
                    className="w-full rounded-lg border border-gray-700 bg-gray-900 px-3 py-2 text-sm text-gray-100 placeholder-gray-600 focus:border-indigo-500 focus:outline-none"
                  />
                </div>
              ))}
            </div>
          )}

          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={handleTest}
              disabled={testing}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-60"
            >
              <Send className="h-3.5 w-3.5" />
              <span>{testing ? "请求中..." : "发送请求"}</span>
            </button>
            {testResult?.latency_ms != null && (
              <span className="text-xs text-gray-500">{testResult.latency_ms} ms</span>
            )}
          </div>

          {testResult && (
            <div className={`rounded-lg border p-3 ${
              testResult.success
                ? "border-green-800 bg-green-950/30"
                : "border-red-800 bg-red-950/30"
            }`}>
              <div className="flex items-center gap-2 text-sm">
                <span className={`font-mono font-bold ${testResult.success ? "text-green-300" : "text-red-300"}`}>
                  {testResult.status_code ?? "ERR"}
                </span>
                <span className="text-gray-400">{testResult.message}</span>
              </div>
              {testResult.body != null && (
                <pre className="mt-2 max-h-64 overflow-auto rounded-md bg-gray-950 p-3 text-xs text-gray-300">
                  {typeof testResult.body === "string"
                    ? testResult.body
                    : JSON.stringify(testResult.body, null, 2)}
                </pre>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function ToolDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [provider, setProvider] = useState<ResourceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editName, setEditName] = useState("");
  const [editDescription, setEditDescription] = useState("");
  const [editUrl, setEditUrl] = useState("");
  const [editTags, setEditTags] = useState("");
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
        const detail = await fetchResource(providerId);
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

  function startEditing() {
    if (!provider) return;
    setEditName(provider.name);
    setEditDescription(provider.description);
    setEditUrl(String(provider.config.url ?? ""));
    setEditTags(provider.tags.join(", "));
    setEditing(true);
  }

  async function handleSave() {
    if (!provider || !editName.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const req: { name: string; description: string; tags: string[]; config?: Record<string, unknown> } = {
        name: editName.trim(),
        description: editDescription.trim(),
        tags: editTags.split(",").map((t) => t.trim()).filter(Boolean),
      };
      if (editUrl.trim() !== String(provider.config.url ?? "")) {
        req.config = { ...provider.config, url: editUrl.trim() };
      }
      await updateResource(provider.id, req);
      const detail = await fetchResource(provider.id);
      setProvider(detail);
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  async function handleRefresh() {
    if (!provider) {
      return;
    }

    setRefreshing(true);
    setError(null);

    try {
      await discoverTools(provider.id);
      const detail = await fetchResource(provider.id);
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
      await deleteResource(provider.id);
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

  const providerStyle = providerTypeStyles[provider.subtype] ?? providerTypeStyles.mcp;
  const health = healthStyles[provider.status ?? "unknown"] ?? healthStyles.unknown;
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
              {editing ? (
                <input
                  type="text"
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  className="rounded-xl border border-gray-700 bg-gray-900 px-4 py-2 text-2xl font-bold text-gray-100 focus:border-indigo-500 focus:outline-none"
                />
              ) : (
                <h1 className="truncate text-3xl font-bold text-gray-50">{provider.name}</h1>
              )}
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

            {editing ? (
              <textarea
                value={editDescription}
                onChange={(e) => setEditDescription(e.target.value)}
                rows={3}
                placeholder="描述"
                className="mt-5 w-full max-w-3xl rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            ) : (
              <p className="mt-5 max-w-3xl text-sm leading-7 text-gray-400">
                {provider.description || "暂无描述"}
              </p>
            )}

            {!!provider.status_message && (
              <div className="mt-5 rounded-2xl border border-gray-800 bg-gray-950/70 px-4 py-3 text-sm text-gray-300">
                <div className="flex items-center gap-2 text-gray-200">
                  <HeartPulse className="h-4 w-4 text-indigo-300" />
                  <span>健康检查信息</span>
                </div>
                <p className="mt-2 text-gray-400">{provider.status_message}</p>
              </div>
            )}
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-3">
            {editing ? (
              <>
                <button
                  type="button"
                  onClick={handleSave}
                  disabled={saving || !editName.trim()}
                  className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  <Save className="h-4 w-4" />
                  <span>{saving ? "保存中..." : "保存"}</span>
                </button>
                <button
                  type="button"
                  onClick={() => setEditing(false)}
                  disabled={saving}
                  className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-950 px-4 py-2.5 text-sm font-medium text-gray-300 transition-colors hover:bg-gray-900"
                >
                  <X className="h-4 w-4" />
                  <span>取消</span>
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  onClick={startEditing}
                  className="inline-flex items-center gap-2 rounded-xl border border-indigo-500/30 bg-indigo-500/10 px-4 py-2.5 text-sm font-medium text-indigo-300 transition-colors hover:bg-indigo-500/20"
                >
                  <Pencil className="h-4 w-4" />
                  <span>编辑</span>
                </button>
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
              </>
            )}
          </div>
        </div>

        <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4 md:col-span-2 xl:col-span-2">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">URL</p>
            {editing ? (
              <div>
                <input
                  type="url"
                  value={editUrl}
                  onChange={(e) => setEditUrl(e.target.value)}
                  placeholder="https://example.com"
                  className="mt-2 w-full rounded-lg border border-gray-700 bg-gray-900 px-3 py-2 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                />
                {provider.subtype === "http" && editUrl.trim() !== String(provider.config.url ?? "") && (
                  <p className="mt-1 text-xs text-amber-400">URL 变更后将重新拉取 OpenAPI 文档并刷新工具列表</p>
                )}
              </div>
            ) : (
              <p className="mt-2 break-all text-sm text-gray-200">{String(provider.config.url ?? "")}</p>
            )}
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
            {editing ? (
              <input
                type="text"
                value={editTags}
                onChange={(e) => setEditTags(e.target.value)}
                placeholder="逗号分隔"
                className="mt-2 w-full rounded-lg border border-gray-700 bg-gray-900 px-3 py-2 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            ) : (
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
            )}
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
              <Cpu className="h-8 w-8 text-gray-500" />
            </div>
            <p className="mt-5 text-lg text-gray-300">暂无工具</p>
          </div>
        ) : (
          <div className="space-y-4">
            {provider.tools.map((tool) => (
              <ToolSchemaCard key={tool.id} tool={tool} resourceId={provider.id} />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
