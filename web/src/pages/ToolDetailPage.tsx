import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  Cpu,
  Eye,
  EyeOff,
  Globe,
  Pencil,
  Save,
  Settings,
  Sparkles,
  Tag,
  Trash2,
  X,
} from "lucide-react";
import { deleteResource, fetchResource, updateResource } from "../api/resourceClient";
import type { ResourceDetail } from "../api/resourceTypes";
import { TestConnectionButton } from "../components/TestConnectionButton";
import { testTone, TEST_PILL } from "../api/testState";
import { ResourceToolPanel } from "../components/ResourceToolPanel";
import { ResourceAIDrawer } from "../components/ResourceAIDrawer";
import { aiAssistAvailable } from "../api/http";
import { useRuntime } from "../RuntimeContext";

const providerStyle: Record<string, { label: string; icon: typeof Cpu }> = {
  mcp: { label: "MCP", icon: Cpu },
  http: { label: "HTTP", icon: Globe },
  http_stream: { label: "流式接口", icon: Globe },
};

function isSecretKey(key: string): boolean {
  const k = key.toLowerCase();
  return ["password", "secret", "token", "apikey", "api_key", "credential"].some((p) => k.includes(p));
}

// openapi_spec 等长字段单独成块，不挤进 key/value 行。
function isLongText(key: string, value: unknown): boolean {
  return /spec|openapi|schema|prompt/i.test(key) || (typeof value === "string" && value.length > 80);
}

function maskValue(key: string, value: unknown, reveal: boolean): string {
  const str = typeof value === "object" && value !== null ? JSON.stringify(value, null, 2) : String(value ?? "");
  if (!isSecretKey(key) || reveal) return str;
  return str.length <= 8 ? "********" : `${str.slice(0, 4)}****${str.slice(-4)}`;
}

export default function ToolDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [provider, setProvider] = useState<ResourceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const { bladeAgentUrl } = useRuntime();
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [showSecrets, setShowSecrets] = useState(false);
  const [aiOpen, setAiOpen] = useState(false);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const [editForm, setEditForm] = useState({ name: "", description: "", tags: "", configJson: "" });

  useEffect(() => {
    let cancelled = false;
    async function load() {
      if (!id) return;
      const providerId = Number(id);
      if (Number.isNaN(providerId)) {
        if (!cancelled) {
          setError("无效的工具 ID");
          setLoading(false);
        }
        return;
      }
      try {
        const detail = await fetchResource(providerId, { reveal: showSecrets });
        if (!cancelled) setProvider(detail);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载失败");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    load();
    return () => {
      cancelled = true;
    };
  }, [id, showSecrets]);

  async function handleEdit() {
    if (!provider) return;
    if (provider.subtype === "http_stream") {
      navigate(`/tools/${provider.id}/edit`);
      return;
    }
    setSavedMessage(null);
    let full = provider;
    try {
      full = await fetchResource(provider.id, { reveal: true });
      setProvider(full);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载完整配置失败");
      return;
    }
    setEditForm({
      name: full.name,
      description: full.description,
      tags: full.tags.join(", "),
      configJson: JSON.stringify(full.config, null, 2),
    });
    setAiOpen(false);
    setEditing(true);
  }

  async function handleSave() {
    if (!provider) return;
    if (!editForm.name.trim()) {
      setError("名称不能为空");
      return;
    }
    setSaving(true);
    setError(null);
    setSavedMessage(null);
    try {
      let config: Record<string, unknown>;
      try {
        const parsed = editForm.configJson.trim() ? JSON.parse(editForm.configJson) : {};
        if (parsed === null || Array.isArray(parsed) || typeof parsed !== "object") {
          setError("配置 JSON 顶层必须是对象");
          setSaving(false);
          return;
        }
        config = parsed as Record<string, unknown>;
      } catch {
        setError("配置 JSON 解析失败");
        setSaving(false);
        return;
      }
      const updated = await updateResource(provider.id, {
        name: editForm.name.trim(),
        description: editForm.description,
        tags: editForm.tags.split(",").map((t) => t.trim()).filter(Boolean),
        config,
      });
      const refreshed = await fetchResource(updated.id, { reveal: showSecrets });
      setProvider(refreshed);
      setEditing(false);
      setSavedMessage("保存成功");
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete() {
    if (!provider) return;
    if (!confirm(`确定删除工具 “${provider.name}” 吗？`)) return;
    setDeleting(true);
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
        <div className="rounded-2xl border border-gray-800 bg-gray-900 p-6">
          <div className="h-8 w-52 animate-pulse rounded bg-gray-800" />
        </div>
      </div>
    );
  }

  if (error && !provider) {
    return <div className="rounded-2xl border border-red-800 bg-red-950/40 p-6 text-red-200">{error}</div>;
  }

  if (!provider) return null;

  const style = providerStyle[provider.subtype] ?? providerStyle.mcp;
  const Icon = style.icon;
  const configEntries = Object.entries(provider.config ?? {});
  const c = (provider.config ?? {}) as Record<string, unknown>;
  const metaLine = [
    `${style.label}${provider.subtype === "http" ? " · OpenAPI" : ""}`,
    String(c.url ?? c.endpoint ?? ""),
  ]
    .filter(Boolean)
    .join("  ·  ");
  const ok = provider.last_test_ok;
  const status = TEST_PILL[testTone(provider.last_test_level, ok)];
  const showAi = !editing && aiAssistAvailable(bladeAgentUrl);

  return (
    <div className="space-y-5">
      <Link to="/tools" className="inline-flex items-center gap-1 text-sm text-gray-500 transition-colors hover:text-gray-300">
        <ArrowLeft className="h-4 w-4" />
        <span>返回工具列表</span>
      </Link>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">{error}</div>
      )}
      {savedMessage && !editing && (
        <div className="rounded-2xl border border-green-800 bg-green-950/30 px-5 py-4 text-sm text-green-200">{savedMessage}</div>
      )}

      <div className="flex flex-col gap-5 lg:flex-row">
        <div className="min-w-0 flex-1 space-y-5">
          {/* Header */}
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="flex min-w-0 items-center gap-3">
              <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-blue-500/10 text-blue-500">
                <Icon className="h-5 w-5" />
              </span>
              <div className="min-w-0">
                <div className="flex items-center gap-2.5">
                  {editing ? (
                    <input
                      className="rounded-lg border border-gray-700 bg-gray-950 px-3 py-1 text-2xl font-bold text-gray-50"
                      value={editForm.name}
                      onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                    />
                  ) : (
                    <h1 className="truncate text-2xl font-bold text-gray-50">{provider.name}</h1>
                  )}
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
                  <TestConnectionButton
                    target={{ id: provider.id }}
                    onTested={(r) =>
                      setProvider((d) => (d ? { ...d, last_test_ok: r.ok, last_test_level: r.level, last_tested_at: r.tested_at, last_test_msg: r.message } : d))
                    }
                  />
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
              {editing ? (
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
                provider.is_owner && (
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
                )
              )}
            </div>
          </div>

          {!editing && provider.description && <p className="text-sm leading-7 text-gray-400">{provider.description}</p>}

          {editing ? (
            <section className="rounded-2xl border border-gray-800 bg-gray-900 p-5 space-y-4">
              <label className="block space-y-2">
                <span className="text-xs text-gray-500">描述</span>
                <textarea
                  className="w-full rounded-lg border border-gray-700 bg-gray-950 p-3 text-sm text-gray-200"
                  rows={3}
                  value={editForm.description}
                  onChange={(e) => setEditForm({ ...editForm, description: e.target.value })}
                />
              </label>
              <label className="block space-y-2">
                <span className="text-xs text-gray-500">标签（逗号分隔）</span>
                <input
                  className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-200"
                  value={editForm.tags}
                  onChange={(e) => setEditForm({ ...editForm, tags: e.target.value })}
                />
              </label>
              <label className="block space-y-2">
                <span className="text-xs text-gray-500">配置 JSON</span>
                <textarea
                  className="w-full rounded-lg border border-gray-700 bg-gray-950 p-3 font-mono text-xs text-gray-200"
                  rows={12}
                  value={editForm.configJson}
                  onChange={(e) => setEditForm({ ...editForm, configJson: e.target.value })}
                />
              </label>
            </section>
          ) : (
            <>
              {/* 请求配置 */}
              {configEntries.length > 0 && (
                <section className="rounded-2xl border border-gray-800 bg-gray-900 p-5">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
                      <Settings className="h-4 w-4 text-blue-500" />
                      <span>请求配置</span>
                    </div>
                    {provider.is_owner && (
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
                  <dl className="mt-3 divide-y divide-gray-800/70">
                    {configEntries
                      .filter(([k, v]) => !isLongText(k, v))
                      .map(([key, value]) => (
                        <div key={key} className="flex items-center justify-between gap-4 py-2.5">
                          <dt className="shrink-0 text-sm text-gray-500">{key}</dt>
                          <dd className="truncate text-right font-mono text-sm font-medium text-gray-200">
                            {maskValue(key, value, showSecrets)}
                          </dd>
                        </div>
                      ))}
                  </dl>
                  {configEntries
                    .filter(([k, v]) => isLongText(k, v))
                    .map(([key, value]) => (
                      <div key={key} className="mt-4">
                        <p className="text-sm text-gray-500">{key}</p>
                        <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-gray-800 bg-gray-950/60 p-3 text-xs leading-6 text-gray-300">
                          {maskValue(key, value, showSecrets)}
                        </pre>
                      </div>
                    ))}
                </section>
              )}

              {/* 发现的工具 + 试调用 */}
              {provider.is_owner && <ResourceToolPanel id={provider.id} subtype={provider.subtype} />}

              {provider.tags.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                  <Tag className="h-4 w-4 text-gray-500" />
                  {provider.tags.map((tag) => (
                    <span key={tag} className="rounded-full border border-gray-800 bg-gray-900 px-2.5 py-1 text-xs text-gray-400">
                      {tag}
                    </span>
                  ))}
                </div>
              )}
            </>
          )}
        </div>

        {showAi && aiOpen && <ResourceAIDrawer resource={provider} onClose={() => setAiOpen(false)} />}
      </div>
    </div>
  );
}
