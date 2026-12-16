import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Download, FileCode2, Pencil, Trash2 } from "lucide-react";
import { useScopedQuery } from "../hooks/useScopedQuery";
import type { RegistryFile } from "../api/registryClient";
import type { RegistryKindUI } from "../registryKinds";

const MarkdownRenderer = lazy(() => import("../components/MarkdownRenderer"));

// 三类资源共用的详情页:信息区(kind 差异行)→ 富展示(流程图/事件轴/SKILL.md)→ 源码折叠编辑。
export default function RegistryDetailPage({ kind }: { kind: RegistryKindUI }) {
  const { name = "" } = useParams();
  const navigate = useNavigate();
  const { data: detail, error, reload } = useScopedQuery(`registry:${kind.api.slug}:${name}`, () => kind.api.detail(name), [name]);
  const canPromote = kind.api.slug === "plugins" && detail?.can_manage_builtin === true;
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  async function toggleInstall() {
    if (!detail) return;
    if (!detail.installed) {
      const text = kind.installConfirm(detail);
      if (text && !window.confirm(text)) return;
    }
    setBusy(true);
    setMsg(null);
    try {
      await kind.api.setInstalled(name, !detail.installed);
      reload();
    } catch (err) {
      setMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }
  async function remove() {
    if (!window.confirm(`删除 ${name}?不可恢复。`)) return;
    setBusy(true);
    try {
      await kind.api.remove(name);
      navigate(`/${kind.api.slug}`);
    } catch (err) {
      setMsg(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  }
  async function promote() {
    if (!window.confirm(`将 ${name} 设为内置？设为内置后已知用户默认已安装，对话里仍需手动开启。`)) return;
    setBusy(true);
    setMsg(null);
    try {
      await kind.api.makeBuiltin(name);
      reload();
    } catch (err) {
      setMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }
  async function demote() {
    if (!window.confirm(`取消内置 ${name}？取消后不再作为内置插件，并去掉这份插件的默认安装记录。`)) return;
    setBusy(true);
    setMsg(null);
    try {
      await kind.api.clearBuiltin(name);
      reload();
    } catch (err) {
      setMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  if (error) return <p className="text-red-400">加载失败:{error}</p>;
  if (!detail) return <p className="text-gray-400">加载中…</p>;
  const Icon = kind.icon;
  const editPath = kind.editPath?.(detail) ?? null;
  const skills = kind.api.slug === "plugins" ? ((detail.extras.skills as string[] | undefined) ?? []) : [];

  return (
    <div className="mx-auto max-w-5xl">
      <Link to={`/${kind.api.slug}`} className="mb-4 inline-flex items-center gap-1 text-sm text-gray-400 hover:text-gray-200">
        <ArrowLeft className="h-4 w-4" />返回{kind.label}
      </Link>
      <div className="mb-6 flex flex-wrap items-start gap-4">
        <div className={`flex h-12 w-12 items-center justify-center rounded-xl ${kind.accent.tile}`}><Icon className="h-6 w-6" /></div>
        <div className="min-w-0 flex-1">
          <h1 className="text-2xl font-bold text-gray-50">{detail.display_name || detail.name}</h1>
          <p className="mt-0.5 flex items-center gap-2 text-sm text-gray-500">
            {detail.builtin && <span className="rounded-full bg-emerald-500/10 px-2 py-px text-[11px] text-emerald-400">内置</span>}
            {detail.name} · v{detail.version}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {msg && <span className="text-xs text-red-400">{msg}</span>}
          {editPath && (
            <Link to={editPath} className="inline-flex items-center gap-1.5 rounded-lg border border-gray-600 px-3 py-1.5 text-sm text-gray-200 hover:border-gray-400">
              <Pencil className="h-4 w-4" />编辑
            </Link>
          )}
          <a href={kind.api.downloadUrl(name)} className="inline-flex items-center gap-1.5 rounded-lg border border-gray-600 px-3 py-1.5 text-sm text-gray-200 hover:border-gray-400">
            <Download className="h-4 w-4" />下载 zip
          </a>
          {canPromote && !detail.builtin && (
            <button type="button" onClick={promote} disabled={busy}
              className="rounded-lg border border-emerald-700 px-3 py-1.5 text-sm text-emerald-300 hover:border-emerald-400 disabled:opacity-50">
              设为内置
            </button>
          )}
          {canPromote && detail.builtin && (
            <button type="button" onClick={demote} disabled={busy}
              className="rounded-lg border border-amber-700 px-3 py-1.5 text-sm text-amber-300 hover:border-amber-400 disabled:opacity-50">
              取消内置
            </button>
          )}
          <button onClick={toggleInstall} disabled={busy}
            className={`rounded-lg px-4 py-1.5 text-sm font-medium disabled:opacity-50 ${
              detail.installed ? "border border-gray-600 text-gray-200 hover:border-red-500 hover:text-red-400" : `text-white ${kind.accent.button}`}`}>
            {detail.installed ? "已安装 · 卸载" : "安装"}
          </button>
          {detail.editable && (
            <button onClick={remove} disabled={busy} className="rounded-lg p-1.5 text-gray-500 hover:text-red-400" title="删除">
              <Trash2 className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>

      <div className="space-y-5">
        <section className="rounded-xl border border-gray-700 bg-gray-800 p-5">
          <h2 className="mb-3 font-medium text-gray-100">简介</h2>
          <p className="text-sm text-gray-300">{detail.description || "(无描述)"}</p>
          {detail.keywords.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-1.5">
              {detail.keywords.map((k) => <span key={k} className="rounded-full bg-gray-700 px-2 py-0.5 text-xs text-gray-300">{k}</span>)}
            </div>
          )}
        </section>
        <section className="rounded-xl border border-gray-700 bg-gray-800 p-5">
          <h2 className="mb-3 font-medium text-gray-100">{kind.label}信息</h2>
          {kind.renderInfo(detail)}
        </section>
        {kind.renderRich?.(detail)}
        {skills.map((s) => (
          <SkillDoc key={s} kind={kind} name={name} skill={s} />
        ))}
        <details className="rounded-xl border border-gray-700 bg-gray-800">
          <summary className="flex cursor-pointer items-center gap-2 p-5 font-medium text-gray-100">
            <FileCode2 className="h-4 w-4 text-gray-400" />源码{detail.editable ? "(可编辑)" : "(只读)"}
            <span className="text-xs font-normal text-gray-500">点击展开</span>
          </summary>
          <div className="border-t border-gray-700 p-5"><FileBrowser kind={kind} name={name} editable={detail.editable} onSaved={reload} /></div>
        </details>
      </div>
    </div>
  );
}

function SkillDoc({ kind, name, skill }: { kind: RegistryKindUI; name: string; skill: string }) {
  const { data } = useScopedQuery(`registry:${kind.api.slug}:${name}:skill:${skill}`, () => kind.api.readFile(name, `skills/${skill}/SKILL.md`), [name, skill]);
  if (!data) return null;
  const body = data.content.replace(/^---\n[\s\S]*?\n---\n?/, ""); // frontmatter 不渲染
  return (
    <details className="rounded-xl border border-gray-700 bg-gray-800" open>
      <summary className="cursor-pointer p-5 font-medium text-gray-100">技能:{skill}</summary>
      <div className="prose prose-invert max-w-none border-t border-gray-700 p-5 text-sm">
        <Suspense fallback={<p className="text-gray-500">渲染中…</p>}><MarkdownRenderer content={body} /></Suspense>
      </div>
    </details>
  );
}

function FileBrowser({ kind, name, editable, onSaved }: { kind: RegistryKindUI; name: string; editable: boolean; onSaved: () => void }) {
  const { data, reload } = useScopedQuery(`registry:${kind.api.slug}:${name}:files`, () => kind.api.files(name), [name]);
  const [selected, setSelected] = useState<string | null>(null);
  const [content, setContent] = useState("");
  const [orig, setOrig] = useState("");
  // 保存必须锁到"当前选中文件的读取完成"为止:content/orig 在异步读完成前
  // 还是上一个文件的,这窗口里点保存会把 A 的内容写进 B 的路径
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const fileLoading = selected !== null && loadedFor !== selected;
  const [msg, setMsg] = useState<string | null>(null);
  const gen = useRef(0);

  useEffect(() => {
    if (!selected) return;
    const myGen = ++gen.current;
    kind.api.readFile(name, selected).then(
      (f) => { if (myGen === gen.current) { setContent(f.content); setOrig(f.content); setLoadedFor(selected); } },
      (err) => myGen === gen.current && setMsg(err instanceof Error ? err.message : String(err)),
    );
  }, [kind, name, selected]);

  async function save() {
    if (!selected || fileLoading) return;
    const path = selected;
    const body = content;
    setMsg(null);
    try {
      await kind.api.writeFile(name, path, body);
      if (gen.current && selected === path) setOrig(body);
      setMsg("已保存");
      reload();
      onSaved();
    } catch (err) {
      setMsg(err instanceof Error ? err.message : String(err));
    }
  }

  const files: RegistryFile[] = data?.files ?? [];
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-[220px_minmax(0,1fr)]">
      <ul className="space-y-0.5 text-sm">
        {files.map((f) => (
          <li key={f.path}>
            <button disabled={f.binary} onClick={() => { setMsg(null); setSelected(f.path); setContent(""); setOrig(""); }}
              className={`w-full truncate rounded px-2 py-1 text-left font-mono text-xs ${selected === f.path ? "bg-gray-700 text-gray-50" : "text-gray-300 hover:bg-gray-700/60"} disabled:opacity-40`}>
              {f.path}
            </button>
          </li>
        ))}
      </ul>
      <div>
        {!selected ? (
          <p className="text-sm text-gray-500">选择左侧文件查看{editable ? "/编辑" : ""}</p>
        ) : (
          <>
            <textarea value={content} onChange={(e) => setContent(e.target.value)} readOnly={!editable} spellCheck={false}
              className="h-80 w-full resize-y rounded-lg border border-gray-700 bg-gray-950 p-3 font-mono text-xs text-gray-100 focus:border-blue-500 focus:outline-none" />
            <div className="mt-2 flex items-center gap-3">
              {editable && (
                <button onClick={save} disabled={fileLoading || content === orig}
                  className="rounded-lg bg-blue-600 px-3 py-1.5 text-sm text-white hover:bg-blue-500 disabled:opacity-40">保存</button>
              )}
              {msg && <span className={`text-xs ${msg === "已保存" ? "text-emerald-400" : "text-red-400"}`}>{msg}</span>}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
