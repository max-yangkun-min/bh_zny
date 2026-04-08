import { useEffect, useState, useRef } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Bot, CalendarClock, Eye, EyeOff, Pencil, Plug, Send, Trash2, RotateCcw, Loader2 } from "lucide-react";
import { fetchResource, deleteResource, updateResource, fetchTemplate, executeAction } from "../api/resourceClient";
import type { ResourceDetail, TemplateInfo } from "../api/resourceTypes";
import ConfigForm from "../components/ConfigForm";

const subtypeStyles: Record<string, { label: string; className: string }> = {
  dify: { label: "Dify", className: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30" },
};

interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  latency_ms?: number;
}

function formatDate(value: string | null): string {
  if (!value) return "\u2014";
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

export default function AgentDetailPage() {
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
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ success: boolean; message: string } | null>(null);
  const [editForm, setEditForm] = useState({
    name: "",
    description: "",
    tags: "",
    config: {} as Record<string, unknown>,
    configJson: "",
  });

  // Chat state
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [chatInput, setChatInput] = useState("");
  const [chatSending, setChatSending] = useState(false);
  const [conversationId, setConversationId] = useState("");
  const [chatError, setChatError] = useState<string | null>(null);
  const chatEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      const numId = Number(id);
      if (!Number.isInteger(numId)) {
        setError("无效的智能体 ID");
        setLoading(false);
        return;
      }

      setLoading(true);
      setError(null);

      try {
        const data = await fetchResource(numId);
        const tmpl = await fetchTemplate("agent", data.subtype).catch(() => null);
        if (!cancelled) {
          setItem(data);
          setTemplate(tmpl);
        }
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载智能体详情失败");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    void load();
    return () => { cancelled = true; };
  }, [id]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [chatMessages]);

  async function handleDelete() {
    if (!item) return;
    const confirmed = window.confirm(`确认删除智能体「${item.name}」吗？`);
    if (!confirmed) return;

    setDeleting(true);
    setError(null);

    try {
      await deleteResource(item.id);
      navigate("/agents");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
      setDeleting(false);
    }
  }

  async function handleTestConnection() {
    if (!item || testing) return;
    setTesting(true);
    setTestResult(null);
    try {
      const result = await executeAction(item.id, "test_connection");
      setTestResult({ success: result.success, message: result.message });
    } catch (err) {
      setTestResult({ success: false, message: err instanceof Error ? err.message : "测试失败" });
    } finally {
      setTesting(false);
    }
  }

  function handleEdit() {
    if (!item) return;
    setEditForm({
      name: item.name,
      description: item.description,
      tags: item.tags.join(", "),
      config: { ...item.config },
      configJson: JSON.stringify(item.config, null, 2),
    });
    setEditing(true);
  }

  function handleCancelEdit() {
    setEditing(false);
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
      const updated = await updateResource(item.id, {
        name: editForm.name.trim(),
        description: editForm.description,
        tags,
        config,
      });
      const refreshed = await fetchResource(updated.id);
      setItem(refreshed);
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  async function handleChatSend() {
    if (!item || !chatInput.trim() || chatSending) return;

    const userMsg = chatInput.trim();
    setChatInput("");
    setChatError(null);
    setChatMessages((prev) => [...prev, { role: "user", content: userMsg }]);
    setChatSending(true);

    try {
      const result = await executeAction(item.id, "chat", {
        query: userMsg,
        conversation_id: conversationId,
      });

      if (result.success) {
        const answer = String(result.data?.answer ?? result.message ?? "");
        const newConvId = (result.data?.conversation_id as string) ?? conversationId;
        setConversationId(newConvId);
        setChatMessages((prev) => [
          ...prev,
          { role: "assistant", content: answer, latency_ms: result.latency_ms ?? undefined },
        ]);
      } else {
        setChatError(result.message || "对话失败");
      }
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "对话请求失败");
    } finally {
      setChatSending(false);
    }
  }

  function handleNewConversation() {
    setChatMessages([]);
    setConversationId("");
    setChatError(null);
  }

  function handleChatKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void handleChatSend();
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

  if (error && !item) {
    return (
      <div className="rounded-3xl border border-red-800 bg-red-950/30 px-6 py-16 text-center">
        <p className="text-lg text-red-200">{error}</p>
        <Link
          to="/agents"
          className="mt-5 inline-flex items-center gap-2 rounded-xl bg-gray-800 px-4 py-2 text-sm text-gray-200 transition-colors hover:bg-gray-700"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>返回列表</span>
        </Link>
      </div>
    );
  }

  if (!item) return null;

  const style = subtypeStyles[item.subtype] ?? {
    label: item.subtype,
    className: "bg-gray-500/15 text-gray-300 border-gray-500/30",
  };

  const configEntries = Object.entries(item.config);

  return (
    <div className="space-y-6">
      <Link
        to="/agents"
        className="flex items-center gap-2 text-sm text-gray-500 transition-colors hover:text-gray-200"
      >
        <ArrowLeft className="h-4 w-4" />
        <span>返回智能体列表</span>
      </Link>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      {/* Header */}
      <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
        <div className="flex flex-col gap-6 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-gray-800 bg-gray-950 text-gray-100">
                <Bot className="h-5 w-5" />
              </div>
              {editing ? (
                <input
                  type="text"
                  value={editForm.name}
                  onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                  className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                  placeholder="智能体名称"
                />
              ) : (
                <h1 className="truncate text-3xl font-bold text-gray-50">{item.name}</h1>
              )}
              <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${style.className}`}>
                {style.label}
              </span>
            </div>

            {editing ? (
              <textarea
                value={editForm.description}
                onChange={(e) => setEditForm({ ...editForm, description: e.target.value })}
                rows={3}
                className="mt-5 w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                placeholder="描述"
              />
            ) : (
              <p className="mt-5 max-w-3xl text-sm leading-7 text-gray-400">
                {item.description || "暂无描述"}
              </p>
            )}
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-3">
            {!editing && (
              <>
                <button
                  type="button"
                  onClick={handleTestConnection}
                  disabled={testing}
                  className="inline-flex items-center gap-2 rounded-xl border border-green-500/30 bg-green-500/10 px-4 py-2.5 text-sm font-medium text-green-300 transition-colors hover:bg-green-500/20 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {testing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plug className="h-4 w-4" />}
                  <span>{testing ? "测试中..." : "测试连接"}</span>
                </button>
                <button
                  type="button"
                  onClick={handleEdit}
                  className="inline-flex items-center gap-2 rounded-xl border border-indigo-500/30 bg-indigo-500/10 px-4 py-2.5 text-sm font-medium text-indigo-300 transition-colors hover:bg-indigo-500/20"
                >
                  <Pencil className="h-4 w-4" />
                  <span>编辑</span>
                </button>
              </>
            )}
            <button
              type="button"
              onClick={handleDelete}
              disabled={deleting}
              className="inline-flex items-center gap-2 rounded-xl border border-red-800 bg-red-950/40 px-4 py-2.5 text-sm font-medium text-red-300 transition-colors hover:border-red-600 hover:text-red-200 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Trash2 className="h-4 w-4" />
              <span>{deleting ? "删除中..." : "删除"}</span>
            </button>
          </div>
        </div>

        {testResult && (
          <div className={`mt-4 rounded-xl border px-4 py-3 text-sm ${testResult.success ? "border-green-800 bg-green-950/40 text-green-200" : "border-red-800 bg-red-950/40 text-red-200"}`}>
            {testResult.success ? "连接成功" : `连接失败: ${testResult.message}`}
          </div>
        )}

        <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">子类型</p>
            <p className="mt-2 text-sm text-gray-200">{style.label}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">创建时间</p>
            <div className="mt-2 flex items-center gap-2 text-sm text-gray-200">
              <CalendarClock className="h-3.5 w-3.5 text-gray-500" />
              <span>{formatDate(item.created_at)}</span>
            </div>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">更新时间</p>
            <div className="mt-2 flex items-center gap-2 text-sm text-gray-200">
              <CalendarClock className="h-3.5 w-3.5 text-gray-500" />
              <span>{formatDate(item.updated_at)}</span>
            </div>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">标签</p>
            {editing ? (
              <input
                type="text"
                value={editForm.tags}
                onChange={(e) => setEditForm({ ...editForm, tags: e.target.value })}
                className="mt-2 w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                placeholder="标签，用逗号分隔"
              />
            ) : (
              <div className="mt-2 flex flex-wrap gap-2">
                {item.tags.length > 0 ? (
                  item.tags.map((tag) => (
                    <span key={tag} className="rounded-full border border-gray-800 bg-gray-900 px-2.5 py-1 text-xs text-gray-400">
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

      {/* Config section */}
      {editing ? (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <h2 className="text-xl font-semibold text-gray-50">配置信息</h2>
          <div className="mt-5">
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
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 font-mono text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                placeholder="JSON 配置"
              />
            )}
          </div>

          <div className="mt-6 flex items-center gap-3">
            <button
              type="button"
              onClick={handleSave}
              disabled={saving}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {saving ? "保存中..." : "保存"}
            </button>
            <button
              type="button"
              onClick={handleCancelEdit}
              disabled={saving}
              className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-950 px-4 py-2.5 text-sm font-medium text-gray-300 transition-colors hover:bg-gray-900"
            >
              取消
            </button>
          </div>
        </section>
      ) : (
        configEntries.length > 0 && (
          <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
            <div className="flex items-center justify-between">
              <h2 className="text-xl font-semibold text-gray-50">配置信息</h2>
              {configEntries.some(([key]) => /password|secret|token|api_key|apikey|access_key/i.test(key)) && (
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
            <div className="mt-5 overflow-hidden rounded-xl border border-gray-800 bg-gray-950">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-gray-800 text-xs uppercase tracking-wider text-gray-500">
                    <th className="px-4 py-3 font-medium">键</th>
                    <th className="px-4 py-3 font-medium">值</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-800/60">
                  {configEntries.map(([key, value]) => {
                    const sensitive = /password|secret|token|api_key|apikey|access_key/i.test(key);
                    const str = typeof value === "string" ? value : JSON.stringify(value);
                    const display = sensitive && !showSecrets
                      ? (str.length <= 8 ? "\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022" : str.slice(0, 4) + "\u2022\u2022\u2022\u2022" + str.slice(-4))
                      : str;
                    return (
                      <tr key={key} className="text-gray-300">
                        <td className="whitespace-nowrap px-4 py-3 font-mono text-gray-100">{key}</td>
                        <td className="px-4 py-3 text-gray-400 break-all">{display}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        )
      )}

      {/* Chat test section */}
      {!editing && (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Bot className="h-5 w-5 text-cyan-400" />
              <h2 className="text-xl font-semibold text-gray-50">对话测试</h2>
            </div>
            <div className="flex items-center gap-3">
              {conversationId && (
                <span className="text-xs text-gray-500 font-mono">
                  会话: {conversationId.slice(0, 8)}...
                </span>
              )}
              <button
                type="button"
                onClick={handleNewConversation}
                disabled={chatSending}
                className="inline-flex items-center gap-1.5 rounded-lg border border-gray-700 bg-gray-950 px-3 py-1.5 text-xs text-gray-400 transition-colors hover:text-gray-200 disabled:cursor-not-allowed disabled:opacity-60"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                <span>新对话</span>
              </button>
            </div>
          </div>

          {/* Messages area */}
          <div className="mt-5 max-h-[480px] min-h-[200px] overflow-y-auto rounded-xl border border-gray-800 bg-gray-950 p-4 space-y-4">
            {chatMessages.length === 0 && !chatSending && (
              <p className="text-center text-sm text-gray-500 py-8">
                输入消息开始对话
              </p>
            )}
            {chatMessages.map((msg, idx) => (
              <div
                key={idx}
                className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}
              >
                <div
                  className={`max-w-[80%] rounded-2xl px-4 py-3 text-sm leading-relaxed ${
                    msg.role === "user"
                      ? "bg-indigo-600 text-white"
                      : "bg-gray-800 text-gray-200"
                  }`}
                >
                  <p className="whitespace-pre-wrap">{msg.content}</p>
                  {msg.latency_ms != null && (
                    <p className="mt-2 text-xs opacity-60">
                      {(msg.latency_ms / 1000).toFixed(1)}s
                    </p>
                  )}
                </div>
              </div>
            ))}
            {chatSending && (
              <div className="flex justify-start">
                <div className="flex items-center gap-2 rounded-2xl bg-gray-800 px-4 py-3 text-sm text-gray-400">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  <span>思考中...</span>
                </div>
              </div>
            )}
            <div ref={chatEndRef} />
          </div>

          {chatError && (
            <div className="mt-3 rounded-xl border border-red-800 bg-red-950/40 px-4 py-3 text-sm text-red-200">
              {chatError}
            </div>
          )}

          {/* Input area */}
          <div className="mt-4 flex gap-3">
            <textarea
              value={chatInput}
              onChange={(e) => setChatInput(e.target.value)}
              onKeyDown={handleChatKeyDown}
              rows={2}
              placeholder="输入消息，按 Enter 发送，Shift+Enter 换行"
              disabled={chatSending}
              className="flex-1 rounded-xl border border-gray-700 bg-gray-950 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none disabled:opacity-60 resize-none"
            />
            <button
              type="button"
              onClick={handleChatSend}
              disabled={chatSending || !chatInput.trim()}
              className="inline-flex items-center justify-center rounded-xl bg-indigo-600 px-4 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Send className="h-4 w-4" />
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
