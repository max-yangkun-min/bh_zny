import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  BookOpen,
  CircleCheck,
  Eye,
  EyeOff,
  Pencil,
  Save,
  Settings,
  Sparkles,
  Tag,
  Trash2,
  X,
} from "lucide-react";
import { fetchResource, deleteResource, updateResource, fetchTemplate } from "../api/resourceClient";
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

const SENSITIVE = /password|secret|token|api_key|apikey|access_key/i;

function formatValue(key: string, value: unknown, reveal: boolean): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "是" : "否";
  const str = Array.isArray(value)
    ? value.join(", ")
    : typeof value === "object"
      ? JSON.stringify(value)
      : String(value);
  // 先判敏感再决定遮显——否则对象型的 secret（如 {value:"sk-..."}）会裸奔
  if (!SENSITIVE.test(key) || reveal) return str;
  return str.length <= 8 ? "••••••••" : str.slice(0, 4) + "••••" + str.slice(-4);
}

export default function KnowledgeBaseDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [item, setItem] = useState<ResourceDetail | null>(null);
  const [template, setTemplate] = useState<TemplateInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [showSecrets, setShowSecrets] = useState(false);
  const [aiOpen, setAiOpen] = useState(false);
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
      const numId = Number(id);
      if (!Number.isInteger(numId)) {
        setError("无效的知识库 ID");
        setLoading(false);
        return;
      }
      setLoading(true);
      setError(null);
      try {
        const data = await fetchResource(numId, { reveal: showSecrets });
        const tmpl = await fetchTemplate("knowledgebase", data.subtype).catch(() => null);
        if (!cancelled) {
          setItem(data);
          setTemplate(tmpl);
        }
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载知识库详情失败");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [id, showSecrets]);

  async function handleDelete() {
    if (!item) return;
    if (!window.confirm(`确认删除知识库「${item.name}」吗？`)) return;
    setDeleting(true);
    setError(null);
    try {
      await deleteResource(item.id);
      navigate("/knowledge-bases");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
      setDeleting(false);
    }
  }

  async function handleEdit() {
    if (!item) return;
    let full = item;
    try {
      full = await fetchResource(item.id, { reveal: true });
      setItem(full);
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

  async function handleSave() {
    if (!item) return;
    if (!editForm.name.trim()) {
      setError("名称不能为空");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const tags = editForm.tags.split(",").map((t) => t.trim()).filter(Boolean);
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
      const updated = await updateResource(item.id, {
        name: editForm.name.trim(),
        description: editForm.description,
        tags,
        config,
      });
      const refreshed = await fetchResource(updated.id, { reveal: showSecrets });
      setItem(refreshed);
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="h-5 w-28 animate-pulse rounded bg-gray-800" />
        <div className="rounded-2xl border border-gray-800 bg-gray-900 p-6">
          <div className="h-8 w-52 animate-pulse rounded bg-gray-800" />
        </div>
      </div>
    );
  }

  if (error && !item) {
    return <div className="rounded-2xl border border-red-800 bg-red-950/40 p-6 text-red-200">{error}</div>;
  }

  if (!item) return null;

  const configEntries = Object.entries(item.config ?? {});
  const c = (item.config ?? {}) as Record<string, unknown>;
  const metaLine = ["Dify", "知识库", [c.base_url, c.dataset_name].filter(Boolean).join(" / ")]
    .filter(Boolean)
    .join("  ·  ");
  const ok = item.last_test_ok;
  const status =
    ok == null
      ? { dot: "bg-gray-400", text: "未测试", cls: "border-gray-700 text-gray-400" }
      : ok
        ? { dot: "bg-green-500", text: "已连接", cls: "border-green-500/30 bg-green-500/5 text-green-600" }
        : { dot: "bg-red-500", text: "连接失败", cls: "border-red-500/30 bg-red-500/5 text-red-500" };
  const showAi = !editing && aiAssistAvailable();

  const testBtn = (
    <TestConnectionButton
      target={{ id: item.id }}
      onTested={(r) =>
        setItem((d) => (d ? { ...d, last_test_ok: r.ok, last_tested_at: r.tested_at, last_test_msg: r.message } : d))
      }
    />
  );

  return (
    <div className="space-y-5">
      <Link to="/knowledge-bases" className="inline-flex items-center gap-1 text-sm text-gray-500 transition-colors hover:text-gray-300">
        <ArrowLeft className="h-4 w-4" />
        <span>返回知识库列表</span>
      </Link>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">{error}</div>
      )}

      <div className="flex flex-col gap-5 lg:flex-row">
        <div className="min-w-0 flex-1 space-y-5">
          {/* Header */}
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="flex min-w-0 items-center gap-3">
              <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-blue-500/10 text-blue-500">
                <BookOpen className="h-5 w-5" />
              </span>
              <div className="min-w-0">
                <div className="flex items-center gap-2.5">
                  <h1 className="truncate text-2xl font-bold text-gray-50">{item.name}</h1>
                  {!editing && (
                    <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${status.cls}`}>
                      <span className={`h-1.5 w-1.5 rounded-full ${status.dot}`} />
                      {status.text}
                    </span>
                  )}
                </div>
                {!editing && metaLine && <p className="mt-1 truncate font-mono text-xs text-gray-500">{metaLine}</p>}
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
              {item.is_owner && (editing ? (
                <>
                  <button
                    type="button"
                    onClick={handleSave}
                    disabled={saving}
                    className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:opacity-60"
                  >
                    <Save className="h-4 w-4" />
                    <span>{saving ? "保存中..." : "保存"}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setEditing(false)}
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
                    className="inline-flex items-center gap-1.5 rounded-lg border border-red-500/30 bg-red-500/5 px-4 py-2 text-sm font-medium text-red-500 transition-colors hover:bg-red-500/15 disabled:opacity-60"
                  >
                    <Trash2 className="h-4 w-4" />
                    <span>{deleting ? "删除中..." : "删除"}</span>
                  </button>
                </>
              ))}
            </div>
          </div>

          {!editing && item.description && <p className="text-sm leading-7 text-gray-400">{item.description}</p>}

          {editing && item.is_owner ? (
            <section className="rounded-2xl border border-gray-800 bg-gray-900 p-5 space-y-4">
              <div className="grid gap-4 md:grid-cols-2">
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
              <div className="border-t border-gray-800 pt-4">
                <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
                  <Settings className="h-4 w-4 text-blue-500" />
                  <span>Dify 配置</span>
                </div>
                <div className="mt-4">
                  {template ? (
                    <ConfigForm
                      fields={template.fields}
                      values={editForm.config}
                      onChange={(values) => setEditForm({ ...editForm, config: values })}
                    />
                  ) : (
                    <textarea
                      value={editForm.configJson}
                      onChange={(e) => setEditForm({ ...editForm, configJson: e.target.value })}
                      rows={10}
                      className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 font-mono text-xs text-gray-200"
                    />
                  )}
                </div>
              </div>
            </section>
          ) : (
            <>
              <div className="grid gap-5 lg:grid-cols-3">
                <section className="rounded-2xl border border-gray-800 bg-gray-900 p-5 lg:col-span-2">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
                      <Settings className="h-4 w-4 text-blue-500" />
                      <span>Dify 配置</span>
                    </div>
                    {item.is_owner && configEntries.length > 0 && (
                      <button
                        type="button"
                        onClick={() => setShowSecrets((v) => !v)}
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
                        {item.last_test_msg || (ok ? "知识库可检索" : "点击下方按钮测试连接")}
                      </div>
                    </div>
                  </div>
                  <dl className="mt-4 space-y-2.5 border-t border-gray-800/70 pt-4 text-sm">
                    <div className="flex items-center justify-between">
                      <dt className="text-gray-500">上次测试</dt>
                      <dd className="text-gray-200">{item.last_tested_at ? relTime(item.last_tested_at) : "—"}</dd>
                    </div>
                  </dl>
                  <div className="mt-4">{testBtn}</div>
                </section>
              </div>

              {item.tags.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                  <Tag className="h-4 w-4 text-gray-500" />
                  {item.tags.map((tag) => (
                    <span key={tag} className="rounded-full border border-gray-800 bg-gray-900 px-2.5 py-1 text-xs text-gray-400">
                      {tag}
                    </span>
                  ))}
                </div>
              )}
            </>
          )}
        </div>

        {showAi && aiOpen && <ResourceAIDrawer resource={item} onClose={() => setAiOpen(false)} />}
      </div>
    </div>
  );
}
