import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  CalendarClock,
  CheckCircle2,
  Circle,
  CirclePlus,
  Database,
  FileText,
  Mail,
  MessageSquare,
  Server,
  XCircle,
} from "lucide-react";
import { fetchResources } from "../api/resourceClient";
import type { ResourceItem } from "../api/resourceTypes";

type SubtypeKey = "db" | "file" | "email" | "mq";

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

const filterTabs: Array<{ key: SubtypeKey | "all"; label: string }> = [
  { key: "all", label: "全部" },
  { key: "db", label: "数据库" },
  { key: "file", label: "文件存储" },
  { key: "email", label: "邮箱" },
  { key: "mq", label: "消息队列" },
];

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

function StatusBadge({ status }: { status: string | null }) {
  if (status === "healthy") {
    return (
      <span className="inline-flex items-center gap-1 text-xs text-green-400">
        <CheckCircle2 className="h-3.5 w-3.5" />
        <span>已连接</span>
      </span>
    );
  }
  if (status === "unhealthy") {
    return (
      <span className="inline-flex items-center gap-1 text-xs text-red-400">
        <XCircle className="h-3.5 w-3.5" />
        <span>连接失败</span>
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 text-xs text-gray-500">
      <Circle className="h-3.5 w-3.5" />
      <span>未测试</span>
    </span>
  );
}

function getConnectionSummary(driver: string | null, config: Record<string, unknown>): string | null {
  if (!driver) return null;
  const c = config as Record<string, unknown>;
  switch (driver) {
    case "mysql":
    case "postgresql":
    case "doris":
    case "clickhouse":
    case "hive":
      return `${driverLabels[driver] ?? driver} \u00b7 ${String(c.host ?? "")}:${String(c.port ?? "")} \u00b7 ${String(c.database ?? "")}`;
    case "redis":
      return `Redis \u00b7 ${String(c.host ?? "")}:${String(c.port ?? "")} \u00b7 DB ${String(c.db ?? 0)}`;
    case "mongodb":
      return `MongoDB \u00b7 ${String(c.database ?? "")}`;
    case "elasticsearch":
      return `Elasticsearch \u00b7 ${Array.isArray(c.hosts) ? c.hosts.length : 0} \u8282\u70b9`;
    case "s3":
      return `S3 \u00b7 ${String(c.bucket ?? "")}`;
    case "ftp":
      return `${typeof c.protocol === "string" ? c.protocol.toUpperCase() : "FTP"} \u00b7 ${String(c.host ?? "")}:${String(c.port ?? "")}`;
    case "hdfs":
      return `HDFS \u00b7 ${String(c.namenode_url ?? "")}`;
    case "local":
      return `Local \u00b7 ${String(c.base_path ?? "")}`;
    case "kafka":
      return `Kafka \u00b7 ${Array.isArray(c.bootstrap_servers) ? c.bootstrap_servers.length : 0} Broker`;
    case "rabbitmq":
      return `RabbitMQ \u00b7 ${String(c.host ?? "")}:${String(c.port ?? "")}`;
    case "rocketmq":
      return `RocketMQ \u00b7 ${String(c.namesrv_addr ?? "")}`;
    case "imap":
    case "pop3":
      return `${driver.toUpperCase()} \u00b7 ${String(c.host ?? "")}:${String(c.port ?? "")}`;
    default:
      return null;
  }
}

export default function DataSourceListPage() {
  const [dataSources, setDataSources] = useState<ResourceItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<SubtypeKey | "all">("all");

  useEffect(() => {
    let cancelled = false;

    async function load() {
      setLoading(true);
      setError(null);
      try {
        const list = await fetchResources("datasource");
        if (!cancelled) setDataSources(list.items);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载数据源列表失败");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    void load();
    return () => { cancelled = true; };
  }, []);

  const filtered = activeTab === "all"
    ? dataSources
    : dataSources.filter((ds) => ds.subtype === activeTab);

  return (
    <div className="space-y-8">
      {/* Header */}
      <section className="pt-8">
        <div className="flex flex-col gap-6 md:flex-row md:items-end md:justify-between">
          <div>
            <div className="inline-flex items-center gap-2 rounded-full border border-indigo-500/20 bg-indigo-500/10 px-3 py-1 text-sm text-indigo-300">
              <Server className="h-4 w-4" />
              <span>统一管理数据连接</span>
            </div>
            <h1 className="mt-5 text-4xl font-extrabold tracking-tight text-gray-50 sm:text-5xl">
              数据源管理
            </h1>
            <p className="mt-3 max-w-2xl text-base text-gray-400 sm:text-lg">
              管理数据库、文件存储、邮箱和消息队列等数据源连接
            </p>
          </div>
          <Link
            to="/data-sources/register"
            className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-medium text-white transition-colors hover:bg-indigo-500"
          >
            <CirclePlus className="h-4 w-4" />
            <span>新建数据源</span>
          </Link>
        </div>
      </section>

      {/* Filter Tabs */}
      <div className="flex flex-wrap gap-2">
        {filterTabs.map((tab) => (
          <button
            key={tab.key}
            type="button"
            onClick={() => setActiveTab(tab.key)}
            className={`rounded-xl px-4 py-2 text-sm font-medium transition-colors ${
              activeTab === tab.key
                ? "bg-indigo-600 text-white"
                : "border border-gray-800 bg-gray-900 text-gray-400 hover:border-gray-700 hover:text-gray-200"
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* Error */}
      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      {/* Loading skeleton */}
      {loading && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="rounded-2xl border border-gray-800 bg-gray-900 p-5">
              <div className="flex items-center justify-between">
                <div className="h-6 w-28 animate-pulse rounded bg-gray-800" />
                <div className="h-6 w-16 animate-pulse rounded-full bg-gray-800" />
              </div>
              <div className="mt-4 h-4 w-32 animate-pulse rounded bg-gray-800" />
              <div className="mt-4 space-y-2">
                <div className="h-3 w-full animate-pulse rounded bg-gray-800" />
                <div className="h-3 w-4/5 animate-pulse rounded bg-gray-800" />
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Empty state */}
      {!loading && !error && filtered.length === 0 && (
        <div className="rounded-3xl border border-dashed border-gray-800 bg-gray-900/70 px-6 py-16 text-center">
          <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-full bg-gray-800">
            <Database className="h-8 w-8 text-gray-500" />
          </div>
          <p className="mt-5 text-lg text-gray-300">
            {activeTab === "all" ? "暂无已注册的数据源" : `暂无${subtypeLabels[activeTab] ?? ""}类型的数据源`}
          </p>
          <p className="mt-2 text-sm text-gray-500">点击右上角按钮新建数据源</p>
        </div>
      )}

      {/* Cards */}
      {!loading && !error && filtered.length > 0 && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {filtered.map((ds) => {
            const Icon = subtypeIcons[ds.subtype] ?? Database;
            const styleClass = subtypeStyles[ds.subtype] ?? "bg-gray-500/15 text-gray-300 border-gray-500/30";
            const stLabel = subtypeLabels[ds.subtype] ?? ds.subtype;
            const drLabel = ds.driver ? (driverLabels[ds.driver] ?? ds.driver) : null;
            const connSummary = getConnectionSummary(ds.driver, ds.config);

            return (
              <Link
                key={ds.id}
                to={`/data-sources/${ds.id}`}
                className="card-gradient-border block p-5 transition-transform duration-200 hover:scale-[1.01]"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-3">
                      <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-gray-800 bg-gray-950 text-gray-200">
                        <Icon className="h-5 w-5" />
                      </div>
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <h2 className="truncate text-lg font-semibold text-gray-50">
                            {ds.name}
                          </h2>
                          <StatusBadge status={ds.status} />
                        </div>
                        {drLabel && (
                          <p className="truncate text-sm text-gray-500">{drLabel}</p>
                        )}
                      </div>
                    </div>
                  </div>
                  <span className={`shrink-0 rounded-full border px-2.5 py-1 text-xs font-medium ${styleClass}`}>
                    {stLabel}
                  </span>
                </div>

                {connSummary && (
                  <p className="mt-3 truncate text-xs text-gray-500">{connSummary}</p>
                )}

                <p className="mt-3 line-clamp-2 min-h-11 text-sm leading-6 text-gray-400">
                  {ds.description || "暂无描述"}
                </p>

                <div className="mt-5 flex items-center gap-2 text-xs text-gray-500">
                  <CalendarClock className="h-3.5 w-3.5" />
                  <span>{formatDate(ds.updated_at)}</span>
                </div>

                {ds.tags.length > 0 && (
                  <div className="mt-4 flex flex-wrap gap-2">
                    {ds.tags.slice(0, 4).map((tag) => (
                      <span
                        key={tag}
                        className="rounded-full border border-gray-800 bg-gray-950 px-2.5 py-1 text-xs text-gray-400"
                      >
                        {tag}
                      </span>
                    ))}
                    {ds.tags.length > 4 && (
                      <span className="rounded-full border border-gray-800 bg-gray-950 px-2.5 py-1 text-xs text-gray-500">
                        +{ds.tags.length - 4}
                      </span>
                    )}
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
