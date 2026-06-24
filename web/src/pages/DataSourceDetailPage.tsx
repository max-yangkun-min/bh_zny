import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  CalendarClock,
  Database,
  Eye,
  EyeOff,
  FileText,
  Mail,
  MessageSquare,
  Pencil,
  Save,
  Settings,
  Tag,
  Trash2,
  X,
} from "lucide-react";
import { deleteResource, fetchResource, fetchTemplate, updateResource } from "../api/resourceClient";
import type { ResourceDetail, TemplateInfo } from "../api/resourceTypes";
import ConfigForm from "../components/ConfigForm";
import { TestBadge } from "../components/TestBadge";
import { TestConnectionButton } from "../components/TestConnectionButton";
import { ResourceChatButton } from "../components/ResourceChatButton";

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
/*  Component                                                          */
/* ------------------------------------------------------------------ */

export default function DataSourceDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [dataSource, setDataSource] = useState<ResourceDetail | null>(null);
  const [template, setTemplate] = useState<TemplateInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showSecrets, setShowSecrets] = useState(false);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editForm, setEditForm] = useState({
    name: "",
    description: "",
    tags: "",
    config: {} as Record<string, unknown>,
    configJson: "",
  });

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
        const detail = await fetchResource(dsId, { reveal: showSecrets });
        // 拿对应 (type/subtype/driver) 的 template 给 edit form 渲染。
        const tmpl = await fetchTemplate(
          "datasource",
          detail.subtype,
          detail.driver || undefined,
        ).catch(() => null);
        if (!cancelled) {
          setDataSource(detail);
          setTemplate(tmpl);
        }
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载数据源详情失败");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    void load();
    return () => { cancelled = true; };
  }, [id, showSecrets]);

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

  async function handleEdit() {
    if (!dataSource) return;
    // 进入编辑前先用 reveal=true 拉一次完整 config（含 secret 明文），
    // 否则保存时被 mask 隐藏的 secret 字段会被后端按 omit 删除。
    let full = dataSource;
    try {
      full = await fetchResource(dataSource.id, { reveal: true });
      setDataSource(full);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载完整配置失败");
      return;
    }
    setEditForm({
      name: full.name,
      description: full.description,
      tags: full.tags.join(", "),
      config: { ...full.config },
      configJson: JSON.stringify(full.config, null, 2),
    });
    setEditing(true);
  }

  function handleCancelEdit() {
    setEditing(false);
  }

  async function handleSave() {
    if (!dataSource) return;
    if (!editForm.name.trim()) {
      setError("名称不能为空");
      return;
    }
    setSaving(true);
    setError(null);

    try {
      const tags = editForm.tags
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      let config: Record<string, unknown>;
      if (template) {
        config = editForm.config;
      } else {
        try {
          config = JSON.parse(editForm.configJson) as Record<string, unknown>;
        } catch {
          setError("配置 JSON 格式无效");
          setSaving(false);
          return;
        }
      }
      const updated = await updateResource(dataSource.id, {
        name: editForm.name.trim(),
        description: editForm.description,
        tags,
        config,
      });
      const refreshed = await fetchResource(updated.id, { reveal: showSecrets });
      setDataSource(refreshed);
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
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

      {/* Header section */}
      <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
        <div className="flex flex-col gap-6 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-gray-800 bg-gray-950 text-gray-100">
                <Icon className="h-5 w-5" />
              </div>
              <h1 className="truncate text-2xl font-bold text-gray-50">{dataSource.name}</h1>
              <span className={`rounded-full border px-3 py-1 text-sm font-medium ${stClass}`}>
                {stLabel}
              </span>
              {drLabel && (
                <span className="rounded-full border border-gray-700 bg-gray-950 px-3 py-1 text-sm font-medium text-gray-300">
                  {drLabel}
                </span>
              )}
            </div>

            <p className="mt-5 max-w-3xl text-sm leading-7 text-gray-400">
              {dataSource.description || "暂无描述"}
            </p>

            <div className="mt-4">
              <TestBadge resource={dataSource} variant="full" />
            </div>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-3">
            {/* 测试连接 / AI 辅助：非编辑态显示（编辑中 config 未保存，避免用旧状态）。
                可见即可测（含公共资源），不限 owner。跟 Tool/KB/Agent 三页一致。 */}
            {!editing && (
              <>
                <TestConnectionButton
                  target={{ id: dataSource.id }}
                  onTested={(r) =>
                    setDataSource((d) =>
                      d
                        ? { ...d, last_test_ok: r.ok, last_tested_at: r.tested_at, last_test_msg: r.message }
                        : d,
                    )
                  }
                />
                <ResourceChatButton resource={dataSource} />
              </>
            )}
            {/* 只对真 owner 显示 mutate 按钮——auth 模式下登录用户对别人
                的 null-owner 公共资源 PUT/DELETE 会被 server 拒 403。 */}
            {dataSource.is_owner && (editing ? (
              <>
                <button
                  type="button"
                  onClick={handleSave}
                  disabled={saving}
                  className="inline-flex items-center gap-2 rounded-xl border border-green-500/30 bg-green-500/10 px-4 py-2.5 text-sm font-medium text-green-300 transition-colors hover:bg-green-500/20 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  <Save className="h-4 w-4" />
                  <span>{saving ? "保存中..." : "保存"}</span>
                </button>
                <button
                  type="button"
                  onClick={handleCancelEdit}
                  className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-900 px-4 py-2.5 text-sm text-gray-300 transition-colors hover:bg-gray-800"
                >
                  <X className="h-4 w-4" />
                  <span>取消</span>
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  onClick={handleEdit}
                  className="inline-flex items-center gap-2 rounded-xl border border-indigo-500/30 bg-indigo-500/10 px-4 py-2.5 text-sm font-medium text-indigo-300 transition-colors hover:bg-indigo-500/20"
                >
                  <Pencil className="h-4 w-4" />
                  <span>编辑</span>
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
            ))}
          </div>
        </div>

        {/* Metadata cards */}
        <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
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

      {/* Edit form: 基本信息（editing 时显示） */}
      {editing && dataSource.is_owner && (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <Pencil className="h-4 w-4 text-indigo-300" />
            <span>基本信息</span>
          </div>
          <div className="mt-5 grid gap-4 md:grid-cols-2">
            <label className="space-y-2">
              <span className="text-xs uppercase tracking-[0.18em] text-gray-500">名称</span>
              <input
                type="text"
                value={editForm.name}
                onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                className="w-full rounded-xl border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-200"
              />
            </label>
            <label className="space-y-2">
              <span className="text-xs uppercase tracking-[0.18em] text-gray-500">标签（逗号分隔）</span>
              <input
                type="text"
                value={editForm.tags}
                onChange={(e) => setEditForm({ ...editForm, tags: e.target.value })}
                className="w-full rounded-xl border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-200"
              />
            </label>
            <label className="space-y-2 md:col-span-2">
              <span className="text-xs uppercase tracking-[0.18em] text-gray-500">描述</span>
              <textarea
                value={editForm.description}
                onChange={(e) => setEditForm({ ...editForm, description: e.target.value })}
                rows={3}
                className="w-full rounded-xl border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-200"
              />
            </label>
          </div>
        </section>
      )}

      {/* Config section */}
      {editing && dataSource.is_owner ? (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <Settings className="h-4 w-4 text-indigo-300" />
            <span>连接配置</span>
          </div>
          <div className="mt-5">
            {template ? (
              <ConfigForm
                fields={template.fields}
                values={editForm.config}
                onChange={(values) => setEditForm({ ...editForm, config: values })}
              />
            ) : (
              <label className="space-y-2 block">
                <span className="text-xs uppercase tracking-[0.18em] text-gray-500">配置 JSON</span>
                <textarea
                  value={editForm.configJson}
                  onChange={(e) => setEditForm({ ...editForm, configJson: e.target.value })}
                  rows={10}
                  className="w-full rounded-xl border border-gray-700 bg-gray-950 px-3 py-2 font-mono text-xs text-gray-200"
                />
                <span className="text-xs text-gray-500">
                  没找到此 driver 的 template，请直接编辑 JSON
                </span>
              </label>
            )}
          </div>
        </section>
      ) : configEntries.length > 0 && (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
              <Settings className="h-4 w-4 text-indigo-300" />
              <span>连接配置</span>
            </div>
            {/* owner 永远看得到 toggle——secret 字段默认被后端 redact，
                所以 configEntries 里看不到无法据此判断"是否有 secret"。 */}
            {dataSource.is_owner && (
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
