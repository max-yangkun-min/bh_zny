import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { File, Folder, FolderOpen, Loader2, X } from "lucide-react";
import { listBosFiles, type BosFileItem } from "../api/kbClient";

/** 从 Blade OS 网盘挑文件（多选）。只列目录和支持的扩展名。 */
export default function BosFilePicker({
  supportedExt,
  onConfirm,
  onClose,
}: {
  supportedExt: string[];
  onConfirm: (paths: string[]) => Promise<void>;
  onClose: () => void;
}) {
  const [path, setPath] = useState("");
  const [items, setItems] = useState<BosFileItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [submitting, setSubmitting] = useState(false);
  const MAX_PICK = 50; // 后端 FromBosIn.paths 的上限

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    listBosFiles(path)
      .then((r) => alive && setItems(r.items))
      .catch((e) => alive && setError(e instanceof Error ? e.message : "读取网盘失败"))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [path]);

  const ok = (f: BosFileItem) => f.is_dir || supportedExt.length === 0 || supportedExt.some((e) => f.name.toLowerCase().endsWith(e));
  const crumbs = path ? path.split("/") : [];
  const toggle = (p: string) =>
    setPicked((s) => {
      const n = new Set(s);
      if (n.has(p)) n.delete(p);
      else if (n.size < MAX_PICK) n.add(p);
      return n;
    });
  const full = picked.size >= MAX_PICK;

  // 挂到 body 上：页面容器带 transform（进场动画）会把 fixed 的定位基准变成它自己，遮罩就盖不满视口
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div className="flex max-h-[80vh] w-full max-w-2xl flex-col rounded-2xl border border-gray-800 bg-gray-900">
        <div className="flex items-center justify-between border-b border-gray-800 px-4 py-3">
          <div className="flex min-w-0 items-center gap-1 text-sm text-gray-300">
            <button type="button" onClick={() => setPath("")} className="hover:text-gray-100">网盘</button>
            {crumbs.map((c, i) => (
              <span key={i} className="flex items-center gap-1">
                <span className="text-gray-600">/</span>
                <button type="button" onClick={() => setPath(crumbs.slice(0, i + 1).join("/"))} className="truncate hover:text-gray-100">{c}</button>
              </span>
            ))}
          </div>
          <button type="button" onClick={onClose} className="text-gray-400 hover:text-gray-200"><X className="h-4 w-4" /></button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-2">
          {error && <p className="px-2 py-3 text-sm text-red-300">{error}</p>}
          {loading && <p className="flex items-center gap-2 px-2 py-3 text-sm text-gray-500"><Loader2 className="h-4 w-4 animate-spin" /> 读取中…</p>}
          {!loading && !error && items.filter(ok).length === 0 && <p className="px-2 py-3 text-sm text-gray-500">这个目录里没有可加入的文件</p>}
          {!loading && items.filter(ok).map((f) => (
            <label key={f.path} className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-sm text-gray-200 hover:bg-gray-800">
              {f.is_dir ? (
                <>
                  <input type="checkbox" checked={picked.has(f.path)} disabled={full && !picked.has(f.path)} onChange={() => toggle(f.path)} title="勾选整个文件夹" />
                  <button type="button" onClick={() => setPath(f.path)} className="flex flex-1 items-center gap-2 text-left">
                    <Folder className="h-4 w-4 text-sky-400" /> {f.name}
                    <span className="text-xs text-gray-500">进入</span>
                  </button>
                </>
              ) : (
                <>
                  <input type="checkbox" checked={picked.has(f.path)} disabled={full && !picked.has(f.path)} onChange={() => toggle(f.path)} />
                  <File className="h-4 w-4 text-gray-400" />
                  <span className="flex-1 truncate">{f.name}</span>
                </>
              )}
            </label>
          ))}
        </div>
        <div className="flex items-center justify-between border-t border-gray-800 px-4 py-3">
          <span className={`text-xs ${full ? "text-amber-300" : "text-gray-500"}`}>
            已选 {picked.size}/{MAX_PICK} 项{full ? "，一次最多 50 项，请分批加入" : "；文件夹会连子目录里支持的文件一起导入（一次最多 200 个）。加入后是一份副本，网盘里改了要点「刷新」"}
          </span>
          <button
            type="button"
            disabled={picked.size === 0 || submitting}
            onClick={async () => {
              setSubmitting(true);
              try {
                await onConfirm([...picked]);
              } finally {
                setSubmitting(false);
              }
            }}
            className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg bg-sky-600 px-3 py-1.5 text-sm text-white hover:bg-sky-500 disabled:opacity-50"
          >
            {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <FolderOpen className="h-4 w-4" />} 加入知识库
          </button>
        </div>
      </div>
    </div>
    , document.body,
  );
}
