import { useCallback, useEffect, useRef, useState, type DragEvent, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  BookOpen,
  ExternalLink,
  Eye,
  FileText,
  FolderOpen,
  Globe,
  MoreHorizontal,
  Settings,
  FolderSync,
  Loader2,
  RefreshCw,
  Search,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import {
  addKbDocumentsFromBos,
  adminTakedownKb,
  deleteKb,
  deleteKbDocument,
  getKb,
  listAllKbDocuments,
  listKbDocuments,
  DOC_LIST_CAP,
  installKb,
  publishKb,
  refreshKb,
  refreshKbDocument,
  reindexKbDocument,
  searchKb,
  uninstallKb,
  unpublishKb,
  uploadKbFiles,
  type KbDetail,
  type KbDocument,
  type KbHit,
} from "../api/kbClient";
import { buildBaKbAskUrl } from "../api/http";
import { useAuth } from "../AuthContext";
import { useRuntime } from "../RuntimeContext";
import { useConfirm } from "../components/useConfirm";
import { headerActionClass } from "../components/PageHeader";
import { Menu, MenuItem } from "../components/Menu";
import { usePrompt } from "../components/usePrompt";
import { CHUNK_MODES, VIS } from "./kbVisibility";
import BosFilePicker from "../components/BosFilePicker";
import KbCreateDialog from "../components/KbCreateDialog";
import { KbIndexProgress } from "../components/KbIndexProgress";

const STATUS: Record<KbDocument["status"], { label: string; cls: string }> = {
  pending: { label: "排队中", cls: "text-amber-300 bg-amber-500/10 border-amber-500/30" },
  indexing: { label: "索引中", cls: "text-sky-300 bg-sky-500/10 border-sky-500/30" },
  ready: { label: "已索引", cls: "text-emerald-300 bg-emerald-500/10 border-emerald-500/30" },
  failed: { label: "失败", cls: "text-red-300 bg-red-500/10 border-red-500/30" },
  source_missing: { label: "网盘已删", cls: "text-orange-300 bg-orange-500/10 border-orange-500/30" },
};

function fmtSize(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export default function KbDetailPage() {
  const { id } = useParams();
  const kbId = Number(id);
  const navigate = useNavigate();
  const { authEnabled, platformAdmin: isAdmin, user } = useAuth();
  const { bladeAgentUrl, kbSupportedExt: runtimeExt } = useRuntime();
  const { confirm, dialog } = useConfirm();
  const { prompt, dialog: promptDialog } = usePrompt();

  const [kb, setKb] = useState<KbDetail | null>(null);
  // 外部库按引擎能力表；本地库退回运行时给的全局列表
  const kbSupportedExt = kb?.supported_ext?.length ? kb.supported_ext : runtimeExt;
  const [docs, setDocs] = useState<KbDocument[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const [q, setQ] = useState("");
  const [hits, setHits] = useState<KbHit[] | null>(null);
  const [rerankOverride, setRerankOverride] = useState<{ kbId: number; enabled: boolean }>();
  const [took, setTook] = useState(0);
  const [searching, setSearching] = useState(false);

  const [visBusy, setVisBusy] = useState(false);
  const [picking, setPicking] = useState(false);
  const [editing, setEditing] = useState(false);
  const [docsOpen, setDocsOpen] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  // 上一轮轮询的状态计数签名 + 是否还在飞行中（见下面轮询 effect 的说明）
  const statusSigRef = useRef("");
  const pollInFlightRef = useRef(false);

  const load = useCallback(async () => {
    try {
      const d = await getKb(kbId);
      setKb(d);
      setError(null);
      // 和 can_edit 同一条：主人、无主库，或没开登录。别人只留名称和简介，不拉文档目录。
      const own = !authEnabled || d.owner_user_id === null || d.owner_user_id === user?.id;
      if (!own) {
        setDocs([]);
        statusSigRef.current = JSON.stringify([d.status, []]);
        return;
      }
      const ds = await listAllKbDocuments(kbId);
      setDocs(ds);
      statusSigRef.current = JSON.stringify([d.status, ds.filter((doc) => doc.status === "indexing").map((doc) => doc.id)]);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载失败");
    }
  }, [authEnabled, kbId, user?.id]);

  useEffect(() => {
    void load();
  }, [load]);

  const drawerRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!docsOpen) return;
    // 打开时把焦点移进抽屉，键盘用户不用先 Tab 穿过整个页面
    drawerRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      // 抽屉上面还有网盘选择 / 设置 / 确认框时，Esc 归它们，别把底下的抽屉一起关了
      if (e.key === "Escape" && !picking && !editing && !dialog) setDocsOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [docsOpen, picking, editing, dialog]);

  // 有排队/索引中的文档时轮询。计数取详情接口的 status（对**全量**文档统计，不受
  // 文档列表分页影响）——只看已加载的那几页的话，超出部分还在 pending 时轮询会提前停，
  // 用户看到的状态就永远停在半路。详情还没到手时退回按已加载列表判断。
  const busy = kb
    ? (kb.status.pending ?? 0) + (kb.status.indexing ?? 0) > 0
    : docs.some((d) => d.status === "pending" || d.status === "indexing");
  const documentsOwn = !authEnabled || !kb || kb.owner_user_id === null || kb.owner_user_id === user?.id;
  // 每轮只查详情和正在索引的行；页数推进不重拉数千行文档列表。非创建者不拉文档。
  useEffect(() => {
    if (!busy || !documentsOwn) return;
    let alive = true;
    const tick = async () => {
      if (pollInFlightRef.current) return;
      pollInFlightRef.current = true;
      try {
        const [d, active] = await Promise.all([getKb(kbId), listKbDocuments(kbId, { status: "indexing", limit: 1000 })]);
        if (!alive) return;
        const sig = JSON.stringify([d.status, active.map((doc) => doc.id)]);
        if (sig === statusSigRef.current) {
          const updates = new Map(active.map((doc) => [doc.id, doc]));
          setDocs((rows) => rows.map((doc) => updates.get(doc.id) ?? doc));
          setKb(d);
          return;
        }
        // 计数变了：**先把表格拉到位，成功之后**才推进签名和 kb。
        // 顺序反过来的话，listAllKbDocuments() 偶发失败时签名已经推进，下一轮看到
        // 签名没变就跳过重试；而 setKb(d) 又可能正好把最后一个 pending 清零、让 busy
        // 变 false 直接停掉轮询，表格就永久停在旧状态，只能靠用户手动刷新页面。
        // 现在失败时三者都不动：busy 仍为真（kb 还是旧的），下一轮照常重试。
        const ds = await listAllKbDocuments(kbId);
        if (!alive) return;
        setDocs(ds);
        setKb(d);
        statusSigRef.current = sig;
      } catch {
        // 轮询失败不打断页面（也不覆盖已有内容），下一轮再来
      } finally {
        pollInFlightRef.current = false;
      }
    };
    const t = setInterval(() => void tick(), 2000);
    return () => { alive = false; clearInterval(t); };
  }, [busy, documentsOwn, kbId]);

  const canEdit = !!kb && (!authEnabled || kb.owner_user_id === null || kb.owner_user_id === user?.id);
  const canRerank = kb?.engine === "local" && kb.retrieval_mode === "smart" && kb.keyword_weight_percent !== 100;
  const rerank = rerankOverride?.kbId === kbId ? rerankOverride.enabled : undefined;

  const onUpload = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setUploading(true);
    try {
      await uploadKbFiles(kbId, Array.from(files));
      setDocsOpen(true);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "上传失败");
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const onSearch = async (e: FormEvent) => {
    e.preventDefault();
    if (!q.trim()) return;
    setSearching(true);
    try {
      const r = await searchKb(kbId, q.trim(), 8, canRerank ? rerank : undefined);
      setHits(r.hits);
      setTook(r.took_ms);
    } catch (err) {
      setError(err instanceof Error ? err.message : "检索失败");
    } finally {
      setSearching(false);
    }
  };

  const onDelete = async () => {
    if (!kb) return;
    if (!(await confirm({ title: "删除知识库", message: `删除「${kb.name}」及其全部索引？此操作不可恢复。`, danger: true, confirmText: "删除" }))) return;
    await deleteKb(kbId);
    navigate("/kb");
  };

  const visAct = async (fn: () => Promise<void>) => {
    setVisBusy(true);
    try {
      await fn();
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setVisBusy(false);
    }
  };

  const askUrl = bladeAgentUrl ? buildBaKbAskUrl(kbId, bladeAgentUrl) : null;
  // 页面级兜底：文件拖到弹窗 / 遮罩上（不在任何拖放区里）时，浏览器默认会导航去打开那个文件，整页丢掉
  useEffect(() => {
    const block = (e: globalThis.DragEvent) => {
      if (e.dataTransfer?.types.includes("Files")) e.preventDefault();
    };
    window.addEventListener("dragover", block);
    window.addEventListener("drop", block);
    return () => {
      window.removeEventListener("dragover", block);
      window.removeEventListener("drop", block);
    };
  }, []);

  // 两个拖放区：主区和文档抽屉（抽屉是 portal，主区的处理器排除了它，得自己挂一份）
  const mainDrop = useFileDrop(canEdit && !uploading, (files) => void onUpload(files)); // 上传中不再接新的，和按钮一致
  const drawerDrop = useFileDrop(canEdit && !uploading, (files) => void onUpload(files));

  const onPickFromBos = async (paths: string[]) => {
    try {
      const r = await addKbDocumentsFromBos(kbId, paths);
      setPicking(false);
      setDocsOpen(true);
      setNotice(r.errors.length ? `${r.documents.length} 个已加入；${r.errors.map((e) => `${e.path}：${e.error}`).join("；")}` : `${r.documents.length} 个已加入，正在索引`);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "加入失败");
    }
  };

  const onRefreshAll = async () => {
    setRefreshing(true);
    try {
      const r = await refreshKb(kbId);
      setNotice(`已刷新：${r.queued} 个有更新，${r.unchanged} 个没变${r.source_missing ? `，${r.source_missing} 个网盘里已删除` : ""}${r.skipped ? `，${r.skipped} 个正在索引这轮没碰、稍后再刷` : ""}${r.errors.length ? `；失败 ${r.errors.length} 个：${r.errors.slice(0, 3).map((e) => `${e.path}（${e.error}）`).join("，")}${r.errors.length > 3 ? " …" : ""}` : ""}`);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "刷新失败");
    } finally {
      setRefreshing(false);
    }
  };

  if (error && !kb) {
    return (
      <div className="space-y-4">
        <Link to="/kb" className="inline-flex items-center gap-1 text-sm text-gray-400 hover:text-gray-200">
          <ArrowLeft className="h-4 w-4" /> 返回
        </Link>
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">{error}</div>
      </div>
    );
  }
  if (!kb) return <div className="text-sm text-gray-500">加载中…</div>;

  return (
    <>
    {/* 确认框不是 portal、在 React 树和 DOM 上都在页面里：放在拖放区外面，拖到它上面不会误传 */}
    {dialog}
    {promptDialog}
    <div className="relative min-h-[calc(100vh-6rem)] space-y-6" {...mainDrop.props}>
      {mainDrop.dragging && <DropHint name={kb.name} />}
      {picking && <BosFilePicker supportedExt={kbSupportedExt} onConfirm={onPickFromBos} onClose={() => setPicking(false)} />}
      {editing && kb && (
        <KbCreateDialog
          kb={kb}
          onClose={() => setEditing(false)}
          onSaved={async () => {
            setRerankOverride(undefined);
            setEditing(false);
            await load();
          }}
        />
      )}
      <Link to="/kb" className="inline-flex items-center gap-1 text-sm text-gray-400 hover:text-gray-200">
        <ArrowLeft className="h-4 w-4" /> 全部知识库
      </Link>

      {/* 头部：标题 + 一行状态；右侧两个下拉，别摆一排按钮 */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex min-w-0 items-center gap-3">
          <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl border border-gray-800 bg-gray-950 text-gray-200">
            <BookOpen className="h-6 w-6" />
          </div>
          <div className="min-w-0">
            <h1 className="truncate text-2xl font-semibold text-gray-50">{kb.name}</h1>
            <p className="truncate text-sm text-gray-400">{kb.description || "暂无描述"}</p>
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs">
              {(() => {
                const v = VIS[kb.visibility] ?? VIS.private;
                const VIcon = v.icon;
                return (
                  <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 ${v.cls}`}>
                    <VIcon className="h-3 w-3" /> {v.label}
                  </span>
                );
              })()}
              {!canEdit && kb.owner_name && <span className="text-gray-500">by {kb.owner_name}</span>}
              <span className={`rounded-full border px-2 py-0.5 ${STATUS.ready.cls}`}>已索引 {kb.status.ready ?? 0}</span>
              {(kb.status.pending ?? 0) + (kb.status.indexing ?? 0) > 0 && (
                <span className={`rounded-full border px-2 py-0.5 ${STATUS.indexing.cls}`}>处理中 {(kb.status.pending ?? 0) + (kb.status.indexing ?? 0)}</span>
              )}
              {(kb.status.failed ?? 0) > 0 && <span className={`rounded-full border px-2 py-0.5 ${STATUS.failed.cls}`}>失败 {kb.status.failed}</span>}
              {(kb.status.source_missing ?? 0) > 0 && <span className={`rounded-full border px-2 py-0.5 ${STATUS.source_missing.cls}`}>网盘已删 {kb.status.source_missing}</span>}
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={() => setDocsOpen(true)} className="inline-flex items-center gap-1.5 rounded-lg border border-gray-700 px-3 py-2 text-sm text-gray-200 hover:bg-gray-800">
            <FileText className="h-4 w-4" />
            <span>文档 {kb.doc_count}</span>
          </button>
          {askUrl && (
            <a href={askUrl} target="_blank" rel="noreferrer" className={headerActionClass}>
              <ExternalLink className="h-4 w-4" />
              <span>去智能助手提问</span>
            </a>
          )}
          {canEdit && (
            <>
              <input ref={fileRef} type="file" multiple className="hidden" accept={kbSupportedExt.length ? kbSupportedExt.join(",") : undefined} onChange={(e) => void onUpload(e.target.files)} />
              <Menu label={uploading ? "上传中…" : "添加文档"} icon={uploading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />} primary>
                <MenuItem icon={<Upload className="h-4 w-4" />} onClick={() => fileRef.current?.click()} disabled={uploading}>上传文件</MenuItem>
                <MenuItem icon={<FolderOpen className="h-4 w-4" />} onClick={() => setPicking(true)}>从网盘选择</MenuItem>
                <MenuItem icon={refreshing ? <Loader2 className="h-4 w-4 animate-spin" /> : <FolderSync className="h-4 w-4" />} onClick={() => void onRefreshAll()} disabled={refreshing} hint="把网盘来源的文档重新拉一遍">从网盘刷新</MenuItem>
              </Menu>
            </>
          )}
          <Menu label="" ariaLabel="更多操作" icon={<MoreHorizontal className="h-4 w-4" />} align="right">
            {canEdit && <MenuItem icon={<Settings className="h-4 w-4" />} onClick={() => setEditing(true)}>设置</MenuItem>}
            {canEdit && kb.visibility === "private" && kb.engine === "local" && <MenuItem icon={<Globe className="h-4 w-4" />} onClick={() => void visAct(() => publishKb(kbId))} disabled={visBusy}>申请上架到市场</MenuItem>}
            {canEdit && kb.visibility !== "private" && <MenuItem icon={<Globe className="h-4 w-4" />} onClick={() => void visAct(() => unpublishKb(kbId))} disabled={visBusy}>{kb.visibility === "pending" ? "撤回上架申请" : "从市场下架"}</MenuItem>}
            {!canEdit && kb.visibility === "public" && authEnabled && (
              <MenuItem icon={<Globe className="h-4 w-4" />} onClick={() => void visAct(() => (kb.installed ? uninstallKb(kbId) : installKb(kbId)))} disabled={visBusy}>{kb.installed ? "卸载" : "安装到我的对话"}</MenuItem>
            )}
            {isAdmin && !canEdit && kb.visibility === "public" && (
              <MenuItem icon={<Globe className="h-4 w-4" />} danger disabled={visBusy} onClick={async () => { const reason = await prompt({ title: `将「${kb.name}」从市场下架`, placeholder: "下架原因，会展示给库的主人（可空）", confirmText: "下架", danger: true }); if (reason !== null) void visAct(() => adminTakedownKb(kbId, reason)); }}>管理员下架</MenuItem>
            )}
            {canEdit && <MenuItem icon={<Trash2 className="h-4 w-4" />} danger onClick={() => void onDelete()}>删除知识库</MenuItem>}
          </Menu>
        </div>
      </div>

      {error && <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-3 text-sm text-red-200">{error}</div>}
      {notice && (
        <div className="flex items-start justify-between gap-3 rounded-2xl border border-gray-800 bg-gray-900 px-5 py-3 text-sm text-gray-300">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)} className="text-gray-500 hover:text-gray-300">×</button>
        </div>
      )}
      {canEdit && kb.visibility === "private" && kb.reject_reason && (
        <p className="text-xs text-red-300/80">上次上架审核未通过：{kb.reject_reason}</p>
      )}
      {canEdit && kb.visibility === "pending" && <p className="text-xs text-gray-500">上架申请等待管理员审核；通过后所有人可在市场看到并安装。</p>}

      {/* 设置：一行 chips，占地方小 */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-2xl border border-gray-800 bg-gray-900 px-4 py-2.5 text-xs text-gray-400">
        <span className="uppercase tracking-wide text-gray-500">设置</span>
        <span>默认检索 <b className={kb.auto_search ? "text-emerald-300" : "text-gray-300"}>{kb.auto_search ? "开" : "关"}</b></span>
        {kb.engine !== "local" ? (
          <span title={`文档在 ${kb.platform_name ?? kb.engine} 上解析和检索`}>存放 <b className="text-violet-300">{kb.platform_name ?? kb.engine}</b></span>
        ) : (
          <>
            <span>检索 <b className="text-gray-200">{kb.retrieval_mode === "smart" ? "智能检索" : "关键词检索"}</b></span>
            <span>切片 <b className="text-gray-200">{CHUNK_MODES[kb.chunk_mode]?.label ?? kb.chunk_mode}</b></span>
          </>
        )}
        <span title={kb.agent_hint || undefined}>智能助手说明 <b className="text-gray-200">{kb.agent_hint ? "已填" : "未填"}</b></span>
        <span title={kb.user_dict || undefined}>专有名词 <b className="text-gray-200">{(kb.user_dict ?? "").split("\n").filter((w) => w.trim() && !w.trim().startsWith("#")).length} 个</b></span>
        {canEdit && (
          <button type="button" onClick={() => setEditing(true)} className="ml-auto text-sky-400 hover:underline">编辑</button>
        )}
      </div>

      {kb.doc_count === 0 && canEdit && (
        <p className="text-sm text-gray-500">
          还没有文档。把文件拖到这个页面，或点右上角「添加文档」上传 / 从网盘选择，索引完就能在智能助手里 @ 它提问。
        </p>
      )}

      {/* 测一下 */}
      <div className="rounded-2xl border border-gray-800 bg-gray-900 p-4">
        <form onSubmit={onSearch} className="flex flex-wrap gap-2">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-gray-500" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="测一下：输入问题看会检索到什么" className="w-full rounded-lg border border-gray-700 bg-gray-950 py-2 pl-9 pr-3 text-sm text-gray-100 outline-none focus:border-sky-500" />
          </div>
          <button type="submit" disabled={searching || !q.trim()} className={headerActionClass}>
            {searching ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
            <span>检索</span>
          </button>
          {canRerank && (
            <label className="flex w-full items-center gap-2 text-xs text-gray-400">
              <input type="checkbox" checked={rerank ?? kb.semantic_rerank ?? false} onChange={(e) => setRerankOverride({ kbId, enabled: e.target.checked })} />
              语义重排
            </label>
          )}
        </form>
        {hits && (
          <div className="mt-3 space-y-2">
            <p className="text-xs text-gray-500">
              {hits.length} 条命中 · {took} ms
            </p>
            {hits.map((h, i) => (
              <div key={h.chunk_id} className="rounded-xl border border-gray-800 bg-gray-950 p-3">
                <div className="flex items-center justify-between gap-2 text-xs text-gray-400">
                  <span className="truncate">
                    [{i + 1}] {h.title}
                    {h.meta.page ? ` · 第 ${h.meta.page} 页` : ""}
                    {h.meta.heading ? ` · ${h.meta.heading}` : ""}
                  </span>
                  <span className="shrink-0">
                    {`召回分 ${h.score.toFixed(3)}`}
                    {h.preview_url && (
                      <a href={h.preview_url} target="_blank" rel="noreferrer" className="ml-2 text-sky-400 hover:underline">
                        预览
                      </a>
                    )}
                  </span>
                </div>
                <p className="mt-1.5 whitespace-pre-wrap text-sm leading-6 text-gray-200">{h.text}</p>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 文档抽屉：默认收起，右侧滑出 */}
      {docsOpen &&
        createPortal(
          <div className="fixed inset-0 z-50 flex justify-end bg-black/40" onMouseDown={(e) => { if (e.target === e.currentTarget) setDocsOpen(false); }}>
            <div ref={drawerRef} tabIndex={-1} role="dialog" aria-modal="true" aria-label="文档列表" className="relative flex h-full w-[min(56rem,94vw)] flex-col border-l border-gray-800 bg-gray-950 shadow-2xl outline-none" {...drawerDrop.props}>
              {drawerDrop.dragging && <DropHint name={kb.name} />}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-800 px-5 py-3">
                <div className="flex min-w-0 items-center gap-3">
                  <h2 className="text-base font-semibold text-gray-100">文档 <span className="text-gray-500">{kb.doc_count}</span></h2>
                  <span className="text-xs text-gray-500">已索引 {kb.status.ready ?? 0}{(kb.status.pending ?? 0) + (kb.status.indexing ?? 0) > 0 ? ` · 处理中 ${(kb.status.pending ?? 0) + (kb.status.indexing ?? 0)}` : ""}{(kb.status.failed ?? 0) > 0 ? ` · 失败 ${kb.status.failed}` : ""}</span>
                </div>
                <div className="flex items-center gap-2">
                  {canEdit && (
                    <>
                      <button type="button" onClick={() => fileRef.current?.click()} disabled={uploading} className="inline-flex items-center gap-1.5 rounded-lg border border-gray-700 px-2.5 py-1.5 text-xs text-gray-200 hover:bg-gray-800 disabled:opacity-50">
                        {uploading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5" />} 上传
                      </button>
                      <button type="button" onClick={() => setPicking(true)} className="inline-flex items-center gap-1.5 rounded-lg border border-gray-700 px-2.5 py-1.5 text-xs text-gray-200 hover:bg-gray-800">
                        <FolderOpen className="h-3.5 w-3.5" /> 网盘
                      </button>
                      <button type="button" onClick={() => void onRefreshAll()} disabled={refreshing} title="把网盘来源的文档重新拉一遍" className="inline-flex items-center gap-1.5 rounded-lg border border-gray-700 px-2.5 py-1.5 text-xs text-gray-200 hover:bg-gray-800 disabled:opacity-50">
                        {refreshing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FolderSync className="h-3.5 w-3.5" />} 刷新
                      </button>
                    </>
                  )}
                  <button type="button" onClick={() => setDocsOpen(false)} className="p-1 text-gray-400 hover:text-gray-200" aria-label="关闭">
                    <X className="h-5 w-5" />
                  </button>
                </div>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto p-4">
                {/* 抽屉几乎盖住整页，页面级的提示在下面看不见：这里再显示一份 */}
                {error && <div className="mb-3 rounded-xl border border-red-800 bg-red-950/40 px-4 py-2 text-sm text-red-200">{error}</div>}
                {notice && (
                  <div className="mb-3 flex items-start justify-between gap-3 rounded-xl border border-gray-800 bg-gray-900 px-4 py-2 text-sm text-gray-300">
                    <span>{notice}</span>
                    <button type="button" onClick={() => setNotice(null)} className="text-gray-500 hover:text-gray-300">×</button>
                  </div>
                )}
      <div className="overflow-x-auto rounded-2xl border border-gray-800">
                <table className="w-full min-w-[40rem] text-sm">
                  <thead className="bg-gray-900 text-left text-xs uppercase tracking-wide text-gray-500">
                    <tr>
                      <th className="px-4 py-2">文档</th>
                      <th className="px-4 py-2">大小</th>
                      <th className="px-4 py-2">切片</th>
                      <th className="px-4 py-2">状态</th>
                      {canEdit && <th className="px-4 py-2 text-right">操作</th>}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-800 bg-gray-950">
                    {docs.length === 0 && (
                      <tr>
                        <td colSpan={5} className="px-4 py-10 text-center text-gray-500">
                          {canEdit ? (
                            <span>
                              还没有文档。点右上角<button type="button" onClick={() => fileRef.current?.click()} className="mx-1 text-sky-400 hover:underline">上传文件</button>或<button type="button" onClick={() => setPicking(true)} className="mx-1 text-sky-400 hover:underline">从网盘选择</button>，索引完就能在智能助手里 @ 它提问。
                            </span>
                          ) : (
                            "只有创建者可以查看该知识库的文档"
                          )}
                        </td>
                      </tr>
                    )}
                    {docs.map((d) => (
                      <tr key={d.id}>
                        <td className="max-w-md truncate px-4 py-2 text-gray-200" title={d.source_type === "bos" ? `网盘：${d.source_path}` : d.path}>
                          {d.source_type === "bos" && <FolderSync className="mr-1.5 inline h-3.5 w-3.5 align-text-bottom text-sky-400" />}
                          <Link to={`/kb/${kbId}/docs/${d.id}/preview`} className="hover:text-sky-300">{d.path}</Link>
                        </td>
                        <td className="px-4 py-2 text-gray-400">{fmtSize(d.size)}</td>
                        <td className="px-4 py-2 text-gray-400">{kb.engine === "local" ? d.chunk_count : "—"}</td>
                        <td className="px-4 py-2">
                          <span className={`rounded-full border px-2 py-0.5 text-xs ${STATUS[d.status].cls}`} title={d.error || undefined}>
                            {d.status === "indexing" && kb.engine !== "local" ? "平台解析中" : STATUS[d.status].label}
                          </span>
                          {kb.engine === "local" && <KbIndexProgress doc={d} />}
                          {d.status === "failed" && d.error && <span className="ml-2 text-xs text-red-300/80">{d.error.slice(0, 80)}</span>}
                        </td>
                        {canEdit && (
                          <td className="px-4 py-2">
                            <div className="flex items-center justify-end gap-3">
                            <Link to={`/kb/${kbId}/docs/${d.id}/preview`} title="预览" className="text-gray-500 hover:text-sky-300">
                              <Eye className="h-4 w-4" />
                            </Link>
                            {d.source_type === "bos" && d.status !== "indexing" && (
                              <button type="button" title="从网盘刷新" onClick={async () => { try { const r = await refreshKbDocument(kbId, d.id); setNotice(r.status === "queued" ? "网盘上有更新，正在重新索引" : r.status === "unchanged" ? "网盘上没有变化" : "网盘里已不存在这个文件"); await load(); } catch (e) { setError(e instanceof Error ? e.message : "失败"); } }} className="text-gray-500 hover:text-sky-300">
                                <FolderSync className="h-4 w-4" />
                              </button>
                            )}
                            {d.reindexable && <button type="button" title="重新索引" onClick={async () => { try { await reindexKbDocument(kbId, d.id); await load(); } catch (e) { setError(e instanceof Error ? e.message : "失败"); } }} className="text-gray-500 hover:text-sky-300">
                              <RefreshCw className="h-4 w-4" />
                            </button>}
                            <button type="button" title="删除" onClick={async () => { if (await confirm({ message: `删除文档「${d.path}」的索引？`, danger: true, confirmText: "删除" })) { await deleteKbDocument(kbId, d.id); await load(); } }} className="text-gray-500 hover:text-red-300">
                              <Trash2 className="h-4 w-4" />
                            </button>
                            </div>
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {docs.length >= DOC_LIST_CAP && (
                // 截断是有意的上限（见 kbClient.DOC_LIST_CAP），但不能默默停——上面的状态计数
                // 是全量的，用户光看数字不会知道表格只列了前 5000 份。
                <p className="mt-2 text-xs text-amber-300/80">
                  文档较多，此处仅列出前 {DOC_LIST_CAP} 份；上方状态统计仍为全量。按状态筛选或使用搜索可定位其余文档。
                </p>
              )}
              </div>
            </div>
          </div>,
          document.body,
        )}
    </div>
    </>
  );
}

/** 松开就上传的提示层：盖在拖放区上，不接事件 */
function DropHint({ name }: { name: string }) {
  return (
    <div className="pointer-events-none absolute inset-0 z-30 rounded-3xl border-2 border-dashed border-sky-500 bg-sky-500/10">
      {/* sticky：拖放区比视口高（搜索结果很长）时提示也要在当前视口里，不能沉到文档中间 */}
      <div className="sticky top-[45vh] flex justify-center">
        <div className="flex items-center gap-2 rounded-xl bg-gray-900/90 px-5 py-3 text-sm text-gray-100 shadow-lg">
          <Upload className="h-5 w-5 text-sky-400" /> 松开就上传到「{name}」
        </div>
      </div>
    </div>
  );
}

/**
 * 文件拖放区。dragenter / dragleave 在子元素间来回触发，用计数器判断是否还在区域内；
 * 只认 Files（拖文字 / 链接不拦）；portal 里的弹窗在 React 树上是子节点、事件会冒泡进来，
 * 但 DOM 上不在区域里，靠 `currentTarget.contains(target)` 排除——抽屉要接文件就自己再挂一份。
 */
function useFileDrop(enabled: boolean, onFiles: (files: FileList) => void) {
  const [dragging, setDragging] = useState(false);
  const depth = useRef(0);
  const inZone = (e: DragEvent) => e.currentTarget.contains(e.target as Node);
  const props = enabled
    ? {
        onDragEnter: (e: DragEvent) => {
          if (!inZone(e) || !e.dataTransfer.types.includes("Files")) return;
          e.preventDefault();
          depth.current += 1;
          setDragging(true);
        },
        onDragOver: (e: DragEvent) => {
          if (!inZone(e) || !e.dataTransfer.types.includes("Files")) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = "copy";
        },
        onDragLeave: (e: DragEvent) => {
          if (!inZone(e)) return;
          depth.current = Math.max(0, depth.current - 1);
          if (depth.current === 0) setDragging(false);
        },
        onDrop: (e: DragEvent) => {
          if (!inZone(e) || !e.dataTransfer.types.includes("Files")) return;
          e.preventDefault();
          e.stopPropagation(); // 抽屉接了就别再冒泡到主区
          depth.current = 0;
          setDragging(false);
          // Chrome 把拖进来的目录也当成一个 0 字节、无后缀的 File，后端会存成空文档：按条目类型剔掉
          const items = Array.from(e.dataTransfer.items ?? []);
          const isDir = (i: number) => {
            const entry = (items[i] as DataTransferItem & { webkitGetAsEntry?: () => { isDirectory?: boolean } | null })?.webkitGetAsEntry?.();
            return !!entry?.isDirectory;
          };
          const files = Array.from(e.dataTransfer.files ?? []).filter((_, i) => !isDir(i));
          if (files.length) {
            const dt = new DataTransfer();
            files.forEach((f) => dt.items.add(f));
            onFiles(dt.files);
          }
        },
      }
    : {};
  return { props, dragging };
}
