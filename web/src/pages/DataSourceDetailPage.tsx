import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  CircleCheck,
  Database,
  Eye,
  EyeOff,
  FileText,
  Mail,
  MessageSquare,
  Pencil,
  Save,
  Settings,
  Sparkles,
  Tag,
  Trash2,
  X,
} from "lucide-react";
import { deleteResource, fetchResource, fetchTemplate, updateResource } from "../api/resourceClient";
import type { ResourceDetail, TemplateInfo } from "../api/resourceTypes";
import ConfigForm from "../components/ConfigForm";
import { TestConnectionButton } from "../components/TestConnectionButton";
import { ResourceAIDrawer, aiAssistAvailable } from "../components/ResourceAIDrawer";

function relTime(iso: string | null): string {
  if (!iso) return "";
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "";
  const m = Math.floor((Date.now() - t) / 60000);
  if (m < 1) return "刚刚";
  if (m < 60) return `${m} 分钟前`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} 小时前`;
  return `${Math.floor(h / 24)} 天前`;
}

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
  const [aiOpen, setAiOpen] = useState(false);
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
    setAiOpen(false);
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
  const drLabel = dataSource.driver ? (driverLabels[dataSource.driver] ?? dataSource.driver) : null;
  const configEntries = Object.entries(dataSource.config ?? {});

  // 标题旁的连接状态药丸（● 已连接 / 未测试 / 连接失败）
  const ok = dataSource.last_test_ok;
  const status =
    ok == null
      ? { dot: "bg-gray-400", text: "未测试", cls: "border-gray-700 text-gray-400" }
      : ok
        ? { dot: "bg-green-500", text: "已连接", cls: "border-green-500/30 bg-green-500/5 text-green-600" }
        : { dot: "bg-red-500", text: "连接失败", cls: "border-red-500/30 bg-red-500/5 text-red-500" };
  // 标题下的元信息行：MySQL · 数据库 · host:port / database
  const cfg = (dataSource.config ?? {}) as Record<string, unknown>;
  const hostPort = [cfg.host, cfg.port].filter(Boolean).join(":");
  const metaLine = [drLabel, stLabel, hostPort && `${hostPort}${cfg.database ? ` / ${cfg.database}` : ""}`]
    .filter(Boolean)
    .join("  ·  ");
  const showAi = !editing && aiAssistAvailable();

  const testBtn = (
    <TestConnectionButton
      target={{ id: dataSource.id }}
      onTested={(r) =>
        setDataSource((d) =>
          d ? { ...d, last_test_ok: r.ok, last_tested_at: r.tested_at, last_test_msg: r.message } : d,
        )
      }
    />
  );

  return (
    <div className="space-y-5">
      {/* Breadcrumb */}
      <Link
        to="/data-sources"
        className="inline-flex items-center gap-1 text-sm text-gray-500 transition-colors hover:text-gray-300"
      >
        <ArrowLeft className="h-4 w-4" />
        <span>返回数据源列表</span>
      </Link>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      <div className="flex flex-col gap-5 lg:flex-row">
        {/* 主区 */}
        <div className="min-w-0 flex-1 space-y-5">
          {/* Header：图标 + 标题 + 状态药丸 + 元信息行 | 操作按钮 */}
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="flex min-w-0 items-center gap-3">
              <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-blue-500/10 text-blue-500">
                <Icon className="h-5 w-5" />
              </span>
              <div className="min-w-0">
                <div className="flex items-center gap-2.5">
                  <h1 className="truncate text-2xl font-bold text-gray-50">{dataSource.name}</h1>
                  <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${status.cls}`}>
                    <span className={`h-1.5 w-1.5 rounded-full ${status.dot}`} />
                    {status.text}
                  </span>
                </div>
                {metaLine && <p className="mt-1 truncate font-mono text-xs text-gray-500">{metaLine}</p>}
              </div>
            </div>

            <div className="flex shrink-0 flex-wrap items-center gap-2">
              {!editing && (
                <>
                  {testBtn}
                  {showAi && (
                    <button
                      type="button"
                      onClick={() => setAiOpen((v) => !v)}
                      className={`inline-flex items-center gap-1.5 rounded-lg border px-4 py-2 text-sm font-medium text-purple-500 transition-colors ${
                        aiOpen ? "border-purple-500/40 bg-purple-500/20" : "border-purple-500/30 bg-purple-500/10 hover:bg-purple-500/20"
                      }`}
                    >
                      <Sparkles className="h-4 w-4" />
                      <span>AI 辅助</span>
                    </button>
                  )}
                </>
              )}
              {dataSource.is_owner && (editing ? (
                <>
                  <button
                    type="button"
                    onClick={handleSave}
                    disabled={saving}
                    className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    <Save className="h-4 w-4" />
                    <span>{saving ? "保存中..." : "保存"}</span>
                  </button>
                  <button
                    type="button"
                    onClick={handleCancelEdit}
                    className="inline-flex items-center gap-2 rounded-lg border border-gray-700 px-4 py-2 text-sm text-gray-300 transition-colors hover:bg-gray-800"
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
                    className="inline-flex items-center gap-1.5 rounded-lg border border-gray-700 px-4 py-2 text-sm font-medium text-gray-300 transition-colors hover:bg-gray-800"
                  >
                    <Pencil className="h-4 w-4" />
                    <span>编辑</span>
                  </button>
                  <button
                    type="button"
                    onClick={handleDelete}
                    disabled={deleting}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-red-500/30 bg-red-500/5 px-4 py-2 text-sm font-medium text-red-500 transition-colors hover:bg-red-500/15 disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    <Trash2 className="h-4 w-4" />
                    <span>{deleting ? "删除中..." : "删除"}</span>
                  </button>
                </>
              ))}
            </div>
          </div>

          {!editing && dataSource.description && (
            <p className="text-sm leading-7 text-gray-400">{dataSource.description}</p>
          )}

          {editing && dataSource.is_owner ? (
            <>
              {/* 编辑：基本信息 */}
              <section className="rounded-2xl border border-gray-800 bg-gray-900 p-5">
                <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
                  <Pencil className="h-4 w-4 text-blue-500" />
                  <span>基本信息</span>
                </div>
                <div className="mt-5 grid gap-4 md:grid-cols-2">
                  <label className="space-y-2">
                    <span className="text-xs text-gray-500">名称</span>
                    <input
                      type="text"
                      value={editForm.name}
                      onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                      className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-200"
                    />
                  </label>
                  <label className="space-y-2">
                    <span className="text-xs text-gray-500">标签（逗号分隔）</span>
                    <input
                      type="text"
                      value={editForm.tags}
                      onChange={(e) => setEditForm({ ...editForm, tags: e.target.value })}
                      className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-200"
                    />
                  </label>
                  <label className="space-y-2 md:col-span-2">
                    <span className="text-xs text-gray-500">描述</span>
                    <textarea
                      value={editForm.description}
                      onChange={(e) => setEditForm({ ...editForm, description: e.target.value })}
                      rows={3}
                      className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-200"
                    />
                  </label>
                </div>
              </section>
              {/* 编辑：连接配置 */}
              <section className="rounded-2xl border border-gray-800 bg-gray-900 p-5">
                <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
                  <Settings className="h-4 w-4 text-blue-500" />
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
                    <label className="block space-y-2">
                      <span className="text-xs text-gray-500">配置 JSON</span>
                      <textarea
                        value={editForm.configJson}
                        onChange={(e) => setEditForm({ ...editForm, configJson: e.target.value })}
                        rows={10}
                        className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 font-mono text-xs text-gray-200"
                      />
                      <span className="text-xs text-gray-500">没找到此 driver 的 template，请直接编辑 JSON</span>
                    </label>
                  )}
                </div>
              </section>
            </>
          ) : (
            <>
              {/* 展示：连接配置（左，宽）+ 连接状态（右） */}
              <div className="grid gap-5 lg:grid-cols-3">
                <section className="rounded-2xl border border-gray-800 bg-gray-900 p-5 lg:col-span-2">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
                      <Settings className="h-4 w-4 text-blue-500" />
                      <span>连接配置</span>
                    </div>
                    {dataSource.is_owner && configEntries.length > 0 && (
                      <button
                        type="button"
                        onClick={() => setShowSecrets(!showSecrets)}
                        className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs text-gray-400 transition-colors hover:text-gray-200"
                      >
                        {showSecrets ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                        <span>{showSecrets ? "隐藏敏感信息" : "显示敏感信息"}</span>
                      </button>
                    )}
                  </div>
                  {configEntries.length > 0 ? (
                    <dl className="mt-3 divide-y divide-gray-800/70">
                      {configEntries.map(([key, value]) => (
                        <div key={key} className="flex items-center justify-between gap-4 py-2.5">
                          <dt className="shrink-0 text-sm text-gray-500">{key}</dt>
                          <dd className="truncate text-right font-mono text-sm font-medium text-gray-200">
                            {formatValue(key, value, showSecrets)}
                          </dd>
                        </div>
                      ))}
                    </dl>
                  ) : (
                    <p className="mt-4 text-sm text-gray-500">暂无配置</p>
                  )}
                </section>

                <section className="h-fit rounded-2xl border border-gray-800 bg-gray-900 p-5">
                  <div className="flex items-start gap-2.5">
                    <CircleCheck
                      className={`mt-0.5 h-5 w-5 shrink-0 ${ok ? "text-green-500" : ok === false ? "text-red-500" : "text-gray-500"}`}
                    />
                    <div className="min-w-0">
                      <div className="text-sm font-semibold text-gray-50">
                        {ok == null ? "未测试" : ok ? "连接正常" : "连接失败"}
                      </div>
                      <div className="truncate text-xs text-gray-500">
                        {dataSource.last_test_msg || (ok ? "目标可达，认证通过" : "点击下方按钮测试连接")}
                      </div>
                    </div>
                  </div>
                  <dl className="mt-4 space-y-2.5 border-t border-gray-800/70 pt-4 text-sm">
                    <div className="flex items-center justify-between">
                      <dt className="text-gray-500">上次测试</dt>
                      <dd className="text-gray-200">
                        {dataSource.last_tested_at ? relTime(dataSource.last_tested_at) : "—"}
                      </dd>
                    </div>
                  </dl>
                  <div className="mt-4">{testBtn}</div>
                </section>
              </div>

              {dataSource.tags.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                  <Tag className="h-4 w-4 text-gray-500" />
                  {dataSource.tags.map((tag) => (
                    <span
                      key={tag}
                      className="rounded-full border border-gray-800 bg-gray-900 px-2.5 py-1 text-xs text-gray-400"
                    >
                      {tag}
                    </span>
                  ))}
                </div>
              )}
            </>
          )}
        </div>

        {/* AI 辅助内嵌停靠抽屉（右侧 420px） */}
        {showAi && aiOpen && (
          <ResourceAIDrawer resource={dataSource} onClose={() => setAiOpen(false)} />
        )}
      </div>
    </div>
  );
}
