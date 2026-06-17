import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  CalendarClock,
  Cpu,
  Eye,
  EyeOff,
  Globe,
  Pencil,
  Save,
  Tag,
  Trash2,
  X,
} from "lucide-react";
import { deleteResource, fetchResource, updateResource } from "../api/resourceClient";
import type { ResourceDetail } from "../api/resourceTypes";
import { TestBadge } from "../components/TestBadge";
import { TestConnectionButton } from "../components/TestConnectionButton";
import { ResourceToolPanel } from "../components/ResourceToolPanel";
import { ResourceChatButton } from "../components/ResourceChatButton";

const providerStyle: Record<string, { label: string; className: string; icon: typeof Cpu }> = {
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

function isSecretKey(key: string): boolean {
  const k = key.toLowerCase();
  return ["password", "secret", "token", "apikey", "api_key", "credential"].some(
    (p) => k.includes(p),
  );
}

export default function ToolDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [provider, setProvider] = useState<ResourceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [showSecrets, setShowSecrets] = useState(false);
  const [editForm, setEditForm] = useState({
    name: "",
    description: "",
    tags: "",
    configJson: "",
  });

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
        if (!cancelled) {
          setProvider(detail);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "加载失败");
        }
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
    // 进入编辑前先用 reveal=true 拉一次完整 config（含 secret 明文），
    // 否则保存时被 mask 隐藏的 secret 字段会被后端按 omit 删除。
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
    setEditing(true);
  }

  async function handleSave() {
    if (!provider) return;
    setSaving(true);
    setError(null);
    try {
      let config: Record<string, unknown> | undefined;
      if (editForm.configJson.trim()) {
        try {
          config = JSON.parse(editForm.configJson);
        } catch {
          setError("配置 JSON 解析失败");
          setSaving(false);
          return;
        }
      }
      await updateResource(provider.id, {
        name: editForm.name,
        description: editForm.description,
        tags: editForm.tags.split(",").map((t) => t.trim()).filter(Boolean),
        config,
      });
      const refreshed = await fetchResource(provider.id, { reveal: showSecrets });
      setProvider(refreshed);
      setEditing(false);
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
        <div className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="h-8 w-52 animate-pulse rounded bg-gray-800" />
        </div>
      </div>
    );
  }

  if (error && !provider) {
    return (
      <div className="rounded-3xl border border-red-800 bg-red-950/40 p-6 text-red-200">
        {error}
      </div>
    );
  }

  if (!provider) return null;

  const style = providerStyle[provider.subtype] ?? providerStyle.mcp;
  const Icon = style.icon;
  const configEntries = Object.entries(provider.config ?? {});

  return (
    <div className="space-y-6">
      <Link
        to="/tools"
        className="inline-flex items-center gap-2 text-sm text-gray-400 hover:text-gray-200"
      >
        <ArrowLeft className="h-4 w-4" />
        <span>返回</span>
      </Link>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
        <div className="flex flex-col gap-6 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-gray-800 bg-gray-950 text-gray-100">
                <Icon className="h-5 w-5" />
              </div>
              {editing ? (
                <input
                  className="flex-1 rounded-xl border border-gray-700 bg-gray-950 px-3 py-2 text-2xl font-bold text-gray-50"
                  value={editForm.name}
                  onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                />
              ) : (
                <h1 className="truncate text-3xl font-bold text-gray-50">{provider.name}</h1>
              )}
              <span className={`rounded-full border px-3 py-1 text-sm font-medium ${style.className}`}>
                {style.label}
              </span>
            </div>

            {editing ? (
              <textarea
                className="mt-5 w-full rounded-xl border border-gray-700 bg-gray-950 p-3 text-sm text-gray-200"
                rows={3}
                value={editForm.description}
                onChange={(e) => setEditForm({ ...editForm, description: e.target.value })}
              />
            ) : (
              <p className="mt-5 max-w-3xl text-sm leading-7 text-gray-400">
                {provider.description || "暂无描述"}
              </p>
            )}
            {!editing && (
              <div className="mt-4">
                <TestBadge resource={provider} variant="full" />
              </div>
            )}
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-3">
            {!editing && (
              <TestConnectionButton
                target={{ id: provider.id }}
                onTested={(r) =>
                  setProvider((d) =>
                    d
                      ? { ...d, last_test_ok: r.ok, last_tested_at: r.tested_at, last_test_msg: r.message }
                      : d,
                  )
                }
              />
            )}
            {!editing && <ResourceChatButton resource={provider} />}
            {editing ? (
              <>
                <button
                  type="button"
                  onClick={handleSave}
                  disabled={saving}
                  className="inline-flex items-center gap-2 rounded-xl border border-green-500/30 bg-green-500/10 px-4 py-2.5 text-sm font-medium text-green-300 hover:bg-green-500/20"
                >
                  <Save className="h-4 w-4" />
                  <span>{saving ? "保存中..." : "保存"}</span>
                </button>
                <button
                  type="button"
                  onClick={() => setEditing(false)}
                  className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-900 px-4 py-2.5 text-sm text-gray-300 hover:bg-gray-800"
                >
                  <X className="h-4 w-4" />
                  <span>取消</span>
                </button>
              </>
            ) : (
              // 只对真 owner 显示 Edit/Delete——auth 模式下登录用户对
              // 别人的 null-owner 公共资源 PUT/DELETE 会被 server 拒 403。
              provider.is_owner ? (
                <>
                  <button
                    type="button"
                    onClick={handleEdit}
                    className="inline-flex items-center gap-2 rounded-xl border border-indigo-500/30 bg-indigo-500/10 px-4 py-2.5 text-sm font-medium text-indigo-300 hover:bg-indigo-500/20"
                  >
                    <Pencil className="h-4 w-4" />
                    <span>编辑</span>
                  </button>
                  <button
                    type="button"
                    onClick={handleDelete}
                    disabled={deleting}
                    className="inline-flex items-center gap-2 rounded-xl border border-red-800 bg-red-950/40 px-4 py-2.5 text-sm font-medium text-red-200 hover:bg-red-950/70"
                  >
                    <Trash2 className="h-4 w-4" />
                    <span>{deleting ? "删除中..." : "删除"}</span>
                  </button>
                </>
              ) : null
            )}
          </div>
        </div>

        <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">类型</p>
            <p className="mt-2 text-sm text-gray-200">{style.label}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">驱动</p>
            <p className="mt-2 text-sm text-gray-200">{provider.driver ?? "—"}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <div className="flex items-center gap-2 text-xs uppercase tracking-[0.18em] text-gray-500">
              <CalendarClock className="h-3.5 w-3.5" />
              <span>创建时间</span>
            </div>
            <p className="mt-2 text-sm text-gray-200">{formatDate(provider.created_at)}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <div className="flex items-center gap-2 text-xs uppercase tracking-[0.18em] text-gray-500">
              <CalendarClock className="h-3.5 w-3.5" />
              <span>更新时间</span>
            </div>
            <p className="mt-2 text-sm text-gray-200">{formatDate(provider.updated_at)}</p>
          </div>
        </div>

        {editing ? (
          <div className="mt-6 border-t border-gray-800 pt-6">
            <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
              <Tag className="h-4 w-4 text-indigo-300" />
              <span>标签 (逗号分隔)</span>
            </div>
            <input
              className="mt-3 w-full rounded-xl border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-200"
              value={editForm.tags}
              onChange={(e) => setEditForm({ ...editForm, tags: e.target.value })}
            />
          </div>
        ) : (
          provider.tags.length > 0 && (
            <div className="mt-6 border-t border-gray-800 pt-6">
              <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
                <Tag className="h-4 w-4 text-indigo-300" />
                <span>标签</span>
              </div>
              <div className="mt-3 flex flex-wrap gap-2">
                {provider.tags.map((tag) => (
                  <span
                    key={tag}
                    className="rounded-full border border-gray-800 bg-gray-950 px-2.5 py-1 text-xs text-gray-400"
                  >
                    {tag}
                  </span>
                ))}
              </div>
            </div>
          )
        )}
      </section>

      {!editing && provider.is_owner && (
        <ResourceToolPanel id={provider.id} subtype={provider.subtype} />
      )}

      {(configEntries.length > 0 || editing) && (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="mb-4 flex items-center justify-between">
            <h2 className="text-lg font-semibold text-gray-100">配置</h2>
            {!editing && (
              <button
                type="button"
                onClick={() => setShowSecrets((v) => !v)}
                className="inline-flex items-center gap-1.5 rounded-md border border-gray-700 bg-gray-950 px-2.5 py-1 text-xs text-gray-400 hover:text-gray-200"
              >
                {showSecrets ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                <span>{showSecrets ? "隐藏密文" : "显示密文"}</span>
              </button>
            )}
          </div>
          {editing ? (
            <textarea
              className="w-full rounded-xl border border-gray-700 bg-gray-950 p-3 font-mono text-sm text-gray-200"
              rows={12}
              value={editForm.configJson}
              onChange={(e) => setEditForm({ ...editForm, configJson: e.target.value })}
            />
          ) : (
            <dl className="grid gap-2 text-sm">
              {configEntries.map(([key, value]) => {
                const isSecret = isSecretKey(key);
                const displayValue =
                  isSecret && !showSecrets && typeof value === "string"
                    ? value.length <= 8
                      ? "********"
                      : `${value.slice(0, 4)}****${value.slice(-4)}`
                    : typeof value === "object"
                    ? JSON.stringify(value)
                    : String(value);
                return (
                  <div key={key} className="grid grid-cols-[160px_1fr] gap-3">
                    <dt className="text-gray-500">{key}</dt>
                    <dd className="break-all text-gray-200">{displayValue}</dd>
                  </div>
                );
              })}
            </dl>
          )}
        </section>
      )}
    </div>
  );
}
