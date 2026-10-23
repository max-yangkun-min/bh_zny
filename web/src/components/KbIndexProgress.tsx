import type { KbDocument } from "../api/kbClient";

const STAGES: Record<string, string> = {
  parsing: "正在读取文档",
  ocr: "正在识别扫描文字",
  chunking: "正在整理内容",
  embedding: "正在准备智能检索",
  saving: "正在保存索引",
};

// 与辛庄 BA components/knowledge/KbIndexProgress.tsx 使用相同阶段和页数语义。
export function KbIndexProgress({ doc }: { doc: Pick<KbDocument, "status" | "index_stage" | "processed_pages" | "total_pages"> }) {
  if (doc.status !== "indexing" || !doc.index_stage) return null;
  const paged = (doc.index_stage === "parsing" || doc.index_stage === "ocr") && doc.total_pages > 0;
  const done = Math.min(doc.total_pages, Math.max(0, doc.processed_pages));
  return (
    <div className="mt-1 min-w-40 text-xs text-gray-400">
      <p>{STAGES[doc.index_stage] ?? "正在建立索引"}</p>
      {paged && <>
        <p className="mt-1">已处理 {done} / {doc.total_pages} 页 · {Math.floor(done / doc.total_pages * 100)}%</p>
        <progress aria-label="文档页面处理进度" value={done} max={doc.total_pages} className="mt-1 h-1.5 w-full accent-sky-400" />
      </>}
    </div>
  );
}
