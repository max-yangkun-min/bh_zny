import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { BookOpen, CirclePlus, FileText, Globe, Lock, Users, X } from "lucide-react";
import PageHeader, { headerActionClass } from "../components/PageHeader";
import { createKb, listKbs, type KbCollection } from "../api/kbClient";
import { useAuth } from "../AuthContext";

const VIS: Record<string, { label: string; icon: typeof Lock; cls: string }> = {
  private: { label: "私有", icon: Lock, cls: "bg-gray-500/15 text-gray-300 border-gray-500/30" },
  shared: { label: "已分享", icon: Users, cls: "bg-sky-500/15 text-sky-300 border-sky-500/30" },
  public: { label: "公共", icon: Globe, cls: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30" },
};

export default function KbListPage() {
  const { authEnabled, user } = useAuth();
  const [items, setItems] = useState<KbCollection[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveErr, setSaveErr] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      setItems(await listKbs());
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载知识库失败");
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => {
    void load();
  }, []);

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
        subtitle="把文件夹变成可检索的知识库；在智能助手里 @知识库 直接提问。"
        action={
          canCreate ? (
            <button type="button" className={headerActionClass} onClick={() => setCreating(true)}>
              <CirclePlus className="h-4 w-4" />
              <span>新建知识库</span>
            </button>
          ) : undefined
        }
      />

      {creating && (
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
          <p className="mt-5 text-lg text-gray-300">还没有知识库</p>
          <p className="mt-2 text-sm text-gray-500">新建一个，然后上传文件，或在 Blade OS 文件管理器里右键「加入知识库」</p>
        </div>
      )}

      {!loading && items.length > 0 && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {items.map((kb) => {
            const v = VIS[kb.visibility] ?? VIS.private;
            const VIcon = v.icon;
            return (
              <Link key={kb.id} to={`/kb/${kb.id}`} className="card-gradient-border block p-5 transition-transform duration-200 hover:scale-[1.01]">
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
                </div>
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
}
