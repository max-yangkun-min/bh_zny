import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { BookOpen, CirclePlus, FileText, X } from "lucide-react";
import PageHeader, { headerActionClass } from "../components/PageHeader";
import {
  adminApproveKb,
  adminListPendingKbs,
  adminRejectKb,
  createKb,
  installKb,
  listKbs,
  uninstallKb,
  type KbCollection,
} from "../api/kbClient";
import { useAuth } from "../AuthContext";
import { VIS } from "./kbVisibility";

type Tab = "mine" | "market" | "pending";

export default function KbListPage() {
  const { authEnabled, user } = useAuth();
  // 本地模式（auth 关）后端的 require_admin 直接放行，前端也得把唯一的用户当管理员，不然待审的库没人能审
  const isAdmin = !authEnabled || !!user?.is_admin;
  const [tab, setTab] = useState<Tab>("mine");
  const [items, setItems] = useState<KbCollection[]>([]);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveErr, setSaveErr] = useState<string | null>(null);

  // 切 tab 时上一个 tab 的请求可能还在飞，慢的那个回来会把当前 tab 的列表盖掉
  // （市场的卡片被渲染成待审的审核按钮）。每次 load 领一个序号，只有最新的那次才写状态；
  // tab 从 ref 读而不是闭包——安装/审核完成后触发的 load 来自旧渲染，闭包里的 tab 是旧的。
  const loadSeqRef = useRef(0);
  const tabRef = useRef<Tab>(tab);
  tabRef.current = tab;
  const load = async () => {
    const seq = ++loadSeqRef.current;
    const t = tabRef.current;
    setLoading(true);
    setError(null);
    try {
      const rows = t === "pending" ? await adminListPendingKbs() : await listKbs(t === "mine" ? "mine" : "market");
      if (seq !== loadSeqRef.current) return;
      setItems(rows);
    } catch (e) {
      if (seq !== loadSeqRef.current) return;
      setError(e instanceof Error ? e.message : "加载知识库失败");
    } finally {
      if (seq === loadSeqRef.current) setLoading(false);
    }
  };
  useEffect(() => {
    void load();
  }, [tab]);

  const act = async (id: number, fn: () => Promise<void>) => {
    setBusyId(id);
    try {
      await fn();
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败");
    } finally {
      setBusyId(null);
    }
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setSaving(true);
    setSaveErr(null);
    try {
      await createKb({ name: name.trim(), description: desc.trim() });
      setCreating(false);
      setName("");
      setDesc("");
      await load();
    } catch (err) {
      setSaveErr(err instanceof Error ? err.message : "创建失败");
    } finally {
      setSaving(false);
    }
  };

  const canCreate = !authEnabled || !!user;

  return (
    <div className="space-y-8">
      <PageHeader
        title="知识库"
        subtitle="上传文档建成可检索的知识库；市场里安装别人上架的库，在智能助手里 @知识库 直接提问。"
        action={
          canCreate && tab === "mine" ? (
            <button type="button" className={headerActionClass} onClick={() => setCreating(true)}>
              <CirclePlus className="h-4 w-4" />
              <span>新建知识库</span>
            </button>
          ) : undefined
        }
      />

      <div className="flex gap-1 border-b border-gray-800">
        {([["mine", "我的库"], ["market", "市场"], ...(isAdmin ? [["pending", "待审"]] : [])] as [Tab, string][]).map(([t, label]) => (
          <button
            key={t}
            type="button"
            onClick={() => setTab(t)}
            className={`-mb-px border-b-2 px-4 py-2 text-sm ${tab === t ? "border-sky-500 text-gray-100" : "border-transparent text-gray-500 hover:text-gray-300"}`}
          >
            {label}
          </button>
        ))}
      </div>

      {creating && tab === "mine" && (
        <form onSubmit={submit} className="rounded-2xl border border-gray-800 bg-gray-900 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-gray-100">新建知识库</h2>
            <button type="button" onClick={() => setCreating(false)} className="text-gray-400 hover:text-gray-200">
              <X className="h-4 w-4" />
            </button>
          </div>
          <input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="名称，如：季度报告库"
            maxLength={100}
            className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-100 outline-none focus:border-sky-500"
          />
          <input
            value={desc}
            onChange={(e) => setDesc(e.target.value)}
            placeholder="描述（可选）"
            maxLength={2000}
            className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-100 outline-none focus:border-sky-500"
          />
          {saveErr && <p className="text-sm text-red-300">{saveErr}</p>}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setCreating(false)} className="rounded-lg px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800">
              取消
            </button>
            <button type="submit" disabled={saving || !name.trim()} className={headerActionClass}>
              {saving ? "创建中…" : "创建"}
            </button>
          </div>
        </form>
      )}

      {error && <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">{error}</div>}

      {loading && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="h-36 animate-pulse rounded-2xl border border-gray-800 bg-gray-900" />
          ))}
        </div>
      )}

      {!loading && !error && items.length === 0 && (
        <div className="rounded-3xl border border-dashed border-gray-800 bg-gray-900/70 px-6 py-16 text-center">
          <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-full bg-gray-800">
            <BookOpen className="h-8 w-8 text-gray-500" />
          </div>
          <p className="mt-5 text-lg text-gray-300">{tab === "mine" ? "还没有知识库" : tab === "market" ? "市场里还没有上架的知识库" : "没有待审的知识库"}</p>
          {tab === "mine" && <p className="mt-2 text-sm text-gray-500">新建一个，然后上传文件</p>}
        </div>
      )}

      {!loading && items.length > 0 && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {items.map((kb) => {
            const v = VIS[kb.visibility] ?? VIS.private;
            const VIcon = v.icon;
            const mine = !authEnabled || kb.owner_user_id === null || kb.owner_user_id === user?.id;
            const busy = busyId === kb.id;
            return (
              <div key={kb.id} className="card-gradient-border relative block p-5 transition-transform duration-200 hover:scale-[1.01]">
              <Link to={`/kb/${kb.id}`} className="block">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex min-w-0 items-center gap-3">
                    <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-gray-800 bg-gray-950 text-gray-200">
                      <BookOpen className="h-5 w-5" />
                    </div>
                    <h2 className="truncate text-lg font-semibold text-gray-50">{kb.name}</h2>
                  </div>
                  <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${v.cls}`}>
                    <VIcon className="h-3 w-3" />
                    {v.label}
                  </span>
                </div>
                <p className="mt-4 line-clamp-2 min-h-11 text-sm leading-6 text-gray-400">{kb.description || "暂无描述"}</p>
                <div className="mt-5 flex items-center gap-2 text-xs text-gray-500">
                  <FileText className="h-3.5 w-3.5" />
                  <span>
                    {kb.ready_count}/{kb.doc_count} 份文档已索引
                  </span>
                  {tab !== "mine" && kb.owner_name && <span className="ml-auto truncate">by {kb.owner_name}</span>}
                </div>
              </Link>
              {tab === "market" && !mine && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void act(kb.id, () => (kb.installed ? uninstallKb(kb.id) : installKb(kb.id)))}
                  className={`mt-3 w-full rounded-lg px-3 py-1.5 text-xs font-medium disabled:opacity-50 ${kb.installed ? "border border-gray-600 text-gray-300 hover:border-red-500 hover:text-red-400" : "bg-sky-600 text-white hover:bg-sky-500"}`}
                >
                  {busy ? "…" : kb.installed ? "已安装 · 卸载" : "安装"}
                </button>
              )}
              {tab === "pending" && (
                <div className="mt-3 flex gap-2">
                  <button type="button" disabled={busy} onClick={() => void act(kb.id, () => adminApproveKb(kb.id))} className="flex-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50">
                    通过上架
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => {
                      const reason = window.prompt("驳回原因（可空）") ?? null;
                      if (reason !== null) void act(kb.id, () => adminRejectKb(kb.id, reason));
                    }}
                    className="flex-1 rounded-lg border border-gray-600 px-3 py-1.5 text-xs text-gray-300 hover:border-red-500 hover:text-red-400 disabled:opacity-50"
                  >
                    驳回
                  </button>
                </div>
              )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
