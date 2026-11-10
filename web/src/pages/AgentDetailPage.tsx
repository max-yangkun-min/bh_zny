import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  Bot,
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
import { deleteResource, fetchResource, updateResource } from "../api/resourceClient";
import type { ResourceDetail } from "../api/resourceTypes";
import ConfigForm from "../components/ConfigForm";
import { TestConnectionButton } from "../components/TestConnectionButton";
import { testTone, TEST_PILL, TEST_ICON, TEST_LABEL } from "../api/testState";
import { ResourceAIDrawer } from "../components/ResourceAIDrawer";
import { aiAssistAvailable } from "../api/http";
import { useRuntime } from "../RuntimeContext";
import { RESOURCE_TEMPLATES } from "../data/resourceTemplates";

const A2A_TEST_LABEL = { ok: "测试成功", warn: "测试未完成", fail: "测试失败", none: "未测试", skip: "无需测试" };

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

function isSecretKey(key: string): boolean {
  const k = key.toLowerCase();
  return ["password", "secret", "token", "apikey", "api_key", "credential"].some((p) => k.includes(p));
}

// 长文本字段（系统提示词等）单独成块展示，不挤在 key/value 行里。
function isLongText(key: string, value: unknown): boolean {
  return /prompt|系统|instruction/i.test(key) || (typeof value === "string" && value.length > 60);
}

function maskValue(key: string, value: unknown, reveal: boolean): string {
  const str = typeof value === "object" && value !== null ? JSON.stringify(value) : String(value ?? "");
  if (!isSecretKey(key) || reveal) return str;
  return str.length <= 8 ? "********" : `${str.slice(0, 4)}****${str.slice(-4)}`;
}

export default function AgentDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [item, setItem] = useState<ResourceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const { bladeAgentUrl } = useRuntime();
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [showSecrets, setShowSecrets] = useState(false);
  const [aiOpen, setAiOpen] = useState(false);
  const [editForm, setEditForm] = useState({ name: "", description: "", tags: "", configJson: "" });
  const [editConfig, setEditConfig] = useState<Record<string, unknown>>({});
  const [testMessage, setTestMessage] = useState("这是一条连接测试消息。请只回复 OK，不执行其他操作。");

  useEffect(() => {
    let cancelled = false;
    async function load() {
      if (!id) return;
      const itemId = Number(id);
      if (Number.isNaN(itemId)) {
        if (!cancelled) {
          setError("无效的 ID");
          setLoading(false);
        }
        return;
      }
      try {
        const detail = await fetchResource(itemId, { reveal: showSecrets });
        if (!cancelled) setItem(detail);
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
    if (!item) return;
    setError(null);
    let full = item;
    try {
      full = await fetchResource(item.id, { reveal: item.subtype !== "a2a" });
      setItem(full);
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
    setEditConfig(full.config);
    setAiOpen(false);
    setEditing(true);
  }

  async function handleSave() {
    if (!item) return;
    setSaving(true);
    setError(null);
    try {
      let config: Record<string, unknown> | undefined;
      if (item.subtype === "a2a") {
        config = editConfig;
      } else if (editForm.configJson.trim()) {
        try {
          config = JSON.parse(editForm.configJson);
        } catch {
          setError("配置 JSON 解析失败");
          setSaving(false);
          return;
        }
      }
      await updateResource(item.id, {
        name: editForm.name,
        description: editForm.description,
        tags: editForm.tags.split(",").map((t) => t.trim()).filter(Boolean),
        config,
      });
      const refreshed = await fetchResource(item.id, { reveal: showSecrets });
      setItem(refreshed);
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete() {
    if (!item) return;
    if (!confirm(`确定删除 “${item.name}” 吗？`)) return;
    setDeleting(true);
    try {
      await deleteResource(item.id);
      navigate("/agents");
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

  if (error && !item) {
    return <div className="rounded-2xl border border-red-800 bg-red-950/40 p-6 text-red-200">{error}</div>;
  }

  if (!item) return null;

  const isA2a = item.subtype === "a2a";
  const a2aFields = RESOURCE_TEMPLATES["agent:a2a"].fields;
  const configEntries = Object.entries(item.config ?? {});
  const c = (item.config ?? {}) as Record<string, unknown>;
  const metaLine = [isA2a ? "A2A" : "Dify", "智能体", !isA2a && [c.base_url, c.app_name].filter(Boolean).join(" / ")]
    .filter(Boolean)
    .join("  ·  ");
  const ok = item.last_test_ok;
  const tone = testTone(item.last_test_level, ok);
  const status = TEST_PILL[tone];
  const statusLabel = isA2a ? A2A_TEST_LABEL[tone] : status.text;
  const showAi = !isA2a && !editing && aiAssistAvailable(bladeAgentUrl);

  const testBtn = (
    <TestConnectionButton
      target={isA2a ? { id: item.id, test_message: testMessage.trim() } : { id: item.id }}
      label={isA2a ? "发送测试消息" : undefined}
      disabled={isA2a && !testMessage.trim()}
      className={isA2a ? "w-full flex-wrap" : undefined}
      onTested={(r) =>
        setItem((d) => (d ? { ...d, last_test_ok: r.ok, last_test_level: r.level, last_tested_at: r.tested_at, last_test_msg: r.message } : d))
      }
    />
  );

  return (
    <div className="space-y-5">
      <Link to="/agents" className="inline-flex items-center gap-1 text-sm text-gray-500 transition-colors hover:text-gray-300">
        <ArrowLeft className="h-4 w-4" />
        <span>返回智能体列表</span>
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
                <Bot className="h-5 w-5" />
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
                    <h1 className="truncate text-2xl font-bold text-gray-50">{item.name}</h1>
                  )}
                  {!editing && (
                    <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${status.cls}`}>
                      <span className={`h-1.5 w-1.5 rounded-full ${status.dot}`} />
                      {statusLabel}
                    </span>
                  )}
                </div>
                {!editing && metaLine && <p className="mt-1 truncate font-mono text-xs text-gray-500">{metaLine}</p>}
              </div>
            </div>

            <div className="flex shrink-0 flex-wrap items-center gap-2">
              {!editing && (
                <>
                  {!isA2a && testBtn}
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
                item.is_owner && (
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

          {!editing && item.description && <p className="text-sm leading-7 text-gray-400">{item.description}</p>}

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
              {isA2a ? (
                <ConfigForm fields={a2aFields} values={editConfig} onChange={setEditConfig} />
              ) : <label className="block space-y-2">
                <span className="text-xs text-gray-500">配置 JSON</span>
                <textarea
                  className="w-full rounded-lg border border-gray-700 bg-gray-950 p-3 font-mono text-xs text-gray-200"
                  rows={12}
                  value={editForm.configJson}
                  onChange={(e) => setEditForm({ ...editForm, configJson: e.target.value })}
                />
              </label>}
            </section>
          ) : (
            <>
              <div className="grid gap-5 lg:grid-cols-3">
                {/* 配置 */}
                <section className="rounded-2xl border border-gray-800 bg-gray-900 p-5 lg:col-span-2">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
                      <Settings className="h-4 w-4 text-blue-500" />
                      <span>配置</span>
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
                    <>
                      <dl className="mt-3 divide-y divide-gray-800/70">
                        {configEntries
                          .filter(([k, v]) => !isLongText(k, v))
                          .map(([key, value]) => (
                            <div key={key} className="flex items-center justify-between gap-4 py-2.5">
                              <dt className="shrink-0 text-sm text-gray-500">{isA2a ? a2aFields.find((field) => field.key === key)?.label ?? key : key}</dt>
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
                            <p className="text-sm text-gray-500">{isA2a ? a2aFields.find((field) => field.key === key)?.label ?? key : key}</p>
                            <pre className="mt-2 whitespace-pre-wrap break-words rounded-lg border border-gray-800 bg-gray-950/60 p-3 text-xs leading-6 text-gray-300">
                              {maskValue(key, value, showSecrets)}
                            </pre>
                          </div>
                        ))}
                    </>
                  ) : (
                    <p className="mt-4 text-sm text-gray-500">暂无配置</p>
                  )}
                </section>

                {/* 连接状态 */}
                <section className="h-fit rounded-2xl border border-gray-800 bg-gray-900 p-5">
                  <div className="flex items-start gap-2.5">
                    <CircleCheck
                      className={`mt-0.5 h-5 w-5 shrink-0 ${TEST_ICON[tone]}`}
                    />
                    <div className="min-w-0">
                      <div className="text-sm font-semibold text-gray-50">
                        {isA2a ? statusLabel : TEST_LABEL[tone]}
                      </div>
                      <div className="text-xs text-gray-500">
                        {item.last_test_msg || (isA2a ? "发送一条消息，确认智能体可以接收并处理请求。" : ok ? "应用可访问，对话正常" : "点击下方按钮测试连接")}
                      </div>
                    </div>
                  </div>
                  <dl className="mt-4 space-y-2.5 border-t border-gray-800/70 pt-4 text-sm">
                    <div className="flex items-center justify-between">
                      <dt className="text-gray-500">上次测试</dt>
                      <dd className="text-gray-200">{item.last_tested_at ? relTime(item.last_tested_at) : "—"}</dd>
                    </div>
                  </dl>
                  {isA2a && item.is_owner && (
                    <label className="mt-4 block space-y-1.5">
                      <span className="text-xs font-medium text-gray-500">测试消息</span>
                      <textarea
                        className="w-full rounded-lg border border-gray-700 bg-gray-950 p-2.5 text-sm text-gray-200"
                        rows={3}
                        maxLength={1000}
                        value={testMessage}
                        onChange={(event) => setTestMessage(event.target.value)}
                      />
                    </label>
                  )}
                  {(!isA2a || item.is_owner) && <div className="mt-4">{testBtn}</div>}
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
