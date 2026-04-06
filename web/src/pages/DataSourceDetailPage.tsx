import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  CalendarClock,
  CheckCircle2,
  Circle,
  Database,
  Eye,
  EyeOff,
  FileText,
  Loader2,
  Mail,
  MessageSquare,
  PlugZap,
  Settings,
  Tag,
  Trash2,
  XCircle,
} from "lucide-react";
import { fetchResource, deleteResource, testConnection } from "../api/resourceClient";
import type { ResourceDetail, ActionResult } from "../api/resourceTypes";

/* ------------------------------------------------------------------ */
/*  Labels & styles                                                    */
/* ------------------------------------------------------------------ */

const subtypeLabels: Record<string, string> = {
  db: "数据库",
  file: "文件存储",
  email: "邮箱",
  mq: "消息队列",
};

const driverLabels: Record<string, string> = {
  mysql: "MySQL",
  postgresql: "PostgreSQL",
  redis: "Redis",
  mongodb: "MongoDB",
  doris: "Doris",
  clickhouse: "ClickHouse",
  hive: "Hive",
  elasticsearch: "Elasticsearch",
  s3: "S3",
  ftp: "FTP",
  hdfs: "HDFS",
  local: "Local",
  imap: "IMAP",
  pop3: "POP3",
  kafka: "Kafka",
  rabbitmq: "RabbitMQ",
  rocketmq: "RocketMQ",
};

const subtypeIcons: Record<string, typeof Database> = {
  db: Database,
  file: FileText,
  email: Mail,
  mq: MessageSquare,
};

const subtypeStyles: Record<string, string> = {
  db: "bg-blue-500/15 text-blue-300 border-blue-500/30",
  file: "bg-orange-500/15 text-orange-300 border-orange-500/30",
  email: "bg-green-500/15 text-green-300 border-green-500/30",
  mq: "bg-purple-500/15 text-purple-300 border-purple-500/30",
};

/* ------------------------------------------------------------------ */
/*  Helpers                                                            */
/* ------------------------------------------------------------------ */

const SENSITIVE_PATTERNS = /password|secret|token|api_key|apikey|access_key/i;

function isSensitive(key: string): boolean {
  return SENSITIVE_PATTERNS.test(key);
}

function formatValue(key: string, value: unknown, reveal: boolean): string {
  if (value === null || value === undefined) return "—";
  const str = String(value);
  if (typeof value === "boolean") return value ? "是" : "否";
  if (Array.isArray(value)) return value.join(", ");
  if (!isSensitive(key) || reveal) return str;
  // mask sensitive
  if (str.length <= 8) return "••••••••";
  return str.slice(0, 4) + "••••" + str.slice(-4);
}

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
    second: "2-digit",
  }).format(date);
}

/* ------------------------------------------------------------------ */
/*  Status badge                                                       */
/* ------------------------------------------------------------------ */

function StatusBadge({ status }: { status: string | null }) {
  if (status === "healthy") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-green-500/30 bg-green-500/10 px-3 py-1 text-sm font-medium text-green-400">
        <CheckCircle2 className="h-4 w-4" />
        <span>已连接</span>
      </span>
    );
  }
  if (status === "unhealthy") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-red-500/30 bg-red-500/10 px-3 py-1 text-sm font-medium text-red-400">
        <XCircle className="h-4 w-4" />
        <span>连接失败</span>
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-gray-700 bg-gray-800/50 px-3 py-1 text-sm font-medium text-gray-500">
      <Circle className="h-4 w-4" />
      <span>未测试</span>
    </span>
  );
}

/* ------------------------------------------------------------------ */
/*  Component                                                          */
/* ------------------------------------------------------------------ */

export default function DataSourceDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [dataSource, setDataSource] = useState<ResourceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<ActionResult | null>(null);
  const [showSecrets, setShowSecrets] = useState(false);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      const dsId = Number(id);
      if (!Number.isInteger(dsId)) {
        setError("无效的数据源 ID");
        setLoading(false);
        return;
      }

      setLoading(true);
      setError(null);

      try {
        const detail = await fetchResource(dsId);
        if (!cancelled) setDataSource(detail);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载数据源详情失败");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    void load();
    return () => { cancelled = true; };
  }, [id]);

  async function handleDelete() {
    if (!dataSource) return;
    const confirmed = window.confirm(`确认删除数据源 "${dataSource.name}" 吗？`);
    if (!confirmed) return;

    setDeleting(true);
    setError(null);

    try {
      await deleteResource(dataSource.id);
      navigate("/data-sources");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
      setDeleting(false);
    }
  }

  async function handleTestConnection() {
    if (!dataSource) return;
    setTesting(true);
    setTestResult(null);

    try {
      const result = await testConnection(dataSource.id);
      setTestResult(result);
      // Refresh data source to get updated status
      const updated = await fetchResource(dataSource.id);
      setDataSource(updated);
    } catch (err) {
      setTestResult({
        success: false,
        message: err instanceof Error ? err.message : "测试连接失败",
        data: {},
        latency_ms: null,
      });
    } finally {
      setTesting(false);
    }
  }

  /* ---- Loading ---- */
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

  /* ---- Error only ---- */
  if (error && !dataSource) {
    return (
      <div className="rounded-3xl border border-red-800 bg-red-950/30 px-6 py-16 text-center">
        <p className="text-lg text-red-200">{error}</p>
        <Link
          to="/data-sources"
          className="mt-5 inline-flex items-center gap-2 rounded-xl bg-gray-800 px-4 py-2 text-sm text-gray-200 transition-colors hover:bg-gray-700"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>返回列表</span>
        </Link>
      </div>
    );
  }

  if (!dataSource) return null;

  const Icon = subtypeIcons[dataSource.subtype] ?? Database;
  const stLabel = subtypeLabels[dataSource.subtype] ?? dataSource.subtype;
  const stClass = subtypeStyles[dataSource.subtype] ?? "bg-gray-500/15 text-gray-300 border-gray-500/30";
  const drLabel = dataSource.driver ? (driverLabels[dataSource.driver] ?? dataSource.driver) : null;
  const configEntries = Object.entries(dataSource.config);

  return (
    <div className="space-y-6">
      {/* Breadcrumb */}
      <div className="flex items-center gap-2 text-sm text-gray-500">
        <Link to="/data-sources" className="inline-flex items-center gap-1 transition-colors hover:text-gray-200">
          <ArrowLeft className="h-4 w-4" />
          <span>返回数据源列表</span>
        </Link>
      </div>

      {/* Error banner */}
      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      {/* Test result banner */}
      {testResult && (
        <div
          className={`rounded-2xl border px-5 py-4 text-sm ${
            testResult.success
              ? "border-green-800 bg-green-950/40 text-green-200"
              : "border-red-800 bg-red-950/40 text-red-200"
          }`}
        >
          <div className="flex items-center gap-2">
            {testResult.success ? (
              <CheckCircle2 className="h-4 w-4 shrink-0 text-green-400" />
            ) : (
              <XCircle className="h-4 w-4 shrink-0 text-red-400" />
            )}
            <span>{testResult.message}</span>
            {testResult.latency_ms !== null && (
              <span className="ml-2 text-xs opacity-70">({testResult.latency_ms} ms)</span>
            )}
          </div>
        </div>
      )}

      {/* Header section */}
      <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
        <div className="flex flex-col gap-6 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-gray-800 bg-gray-950 text-gray-100">
                <Icon className="h-5 w-5" />
              </div>
              <h1 className="truncate text-3xl font-bold text-gray-50">{dataSource.name}</h1>
              <span className={`rounded-full border px-3 py-1 text-sm font-medium ${stClass}`}>
                {stLabel}
              </span>
              {drLabel && (
                <span className="rounded-full border border-gray-700 bg-gray-950 px-3 py-1 text-sm font-medium text-gray-300">
                  {drLabel}
                </span>
              )}
              <StatusBadge status={dataSource.status} />
            </div>

            <p className="mt-5 max-w-3xl text-sm leading-7 text-gray-400">
              {dataSource.description || "暂无描述"}
            </p>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={handleTestConnection}
              disabled={testing}
              className="inline-flex items-center gap-2 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-2.5 text-sm font-medium text-amber-300 transition-colors hover:bg-amber-500/20 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {testing ? <Loader2 className="h-4 w-4 animate-spin" /> : <PlugZap className="h-4 w-4" />}
              <span>{testing ? "测试中..." : "测试连接"}</span>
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

        {/* Metadata cards */}
        <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-5">
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">类型</p>
            <p className="mt-2 text-sm text-gray-200">{stLabel}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">驱动</p>
            <p className="mt-2 text-sm text-gray-200">{drLabel ?? "—"}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <div className="flex items-center gap-2 text-xs uppercase tracking-[0.18em] text-gray-500">
              <CalendarClock className="h-3.5 w-3.5" />
              <span>创建时间</span>
            </div>
            <p className="mt-2 text-sm text-gray-200">{formatDate(dataSource.created_at)}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <div className="flex items-center gap-2 text-xs uppercase tracking-[0.18em] text-gray-500">
              <CalendarClock className="h-3.5 w-3.5" />
              <span>更新时间</span>
            </div>
            <p className="mt-2 text-sm text-gray-200">{formatDate(dataSource.updated_at)}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <div className="flex items-center gap-2 text-xs uppercase tracking-[0.18em] text-gray-500">
              <PlugZap className="h-3.5 w-3.5" />
              <span>最后测试</span>
            </div>
            <p className="mt-2 text-sm text-gray-200">{formatDate(dataSource.last_checked_at)}</p>
          </div>
        </div>

        {/* Tags */}
        {dataSource.tags.length > 0 && (
          <div className="mt-6 border-t border-gray-800 pt-6">
            <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
              <Tag className="h-4 w-4 text-indigo-300" />
              <span>标签</span>
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              {dataSource.tags.map((tag) => (
                <span
                  key={tag}
                  className="rounded-full border border-gray-800 bg-gray-950 px-2.5 py-1 text-xs text-gray-400"
                >
                  {tag}
                </span>
              ))}
            </div>
          </div>
        )}
      </section>

      {/* Config section */}
      {configEntries.length > 0 && (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
              <Settings className="h-4 w-4 text-indigo-300" />
              <span>连接配置</span>
            </div>
            {configEntries.some(([key]) => isSensitive(key)) && (
              <button
                type="button"
                onClick={() => setShowSecrets(!showSecrets)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-gray-700 bg-gray-950 px-3 py-1.5 text-xs text-gray-400 transition-colors hover:text-gray-200"
              >
                {showSecrets ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                <span>{showSecrets ? "隐藏敏感信息" : "显示敏感信息"}</span>
              </button>
            )}
          </div>

          <div className="mt-5 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {configEntries.map(([key, value]) => (
              <div
                key={key}
                className="rounded-xl border border-gray-800 bg-gray-950/60 px-4 py-3"
              >
                <p className="text-xs uppercase tracking-[0.18em] text-gray-500">{key}</p>
                <p className="mt-2 break-all text-sm font-medium text-gray-200">
                  {formatValue(key, value, showSecrets)}
                </p>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
