import { useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { ArrowLeft, Download } from "lucide-react";
import { CHUNK_PAGE, getKb, getKbDocument, kbDocumentFileUrl, listKbDocumentChunks, type KbChunk, type KbDetail, type KbDocument } from "../api/kbClient";
import { KbIndexProgress } from "../components/KbIndexProgress";

/** 把 q 里的词（空格分隔）在文本里高亮。只做子串匹配，够用；分词级高亮要后端配合。 */
function highlight(text: string, q: string) {
  const terms = q.split(/\s+/).map((t) => t.trim()).filter((t) => t.length >= 2);
  if (terms.length === 0) return text;
  const re = new RegExp(`(${terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi");
  return text.split(re).map((part, i) =>
    terms.some((t) => t.toLowerCase() === part.toLowerCase()) ? (
      <mark key={i} className="rounded bg-amber-400/40 px-0.5 text-inherit">{part}</mark>
    ) : (
      part
    ),
  );
}

/**
 * 文档预览：pdf 用浏览器自带阅读器（iframe + #page=N，零依赖）；其他类型展示切片文本，
 * 按 ?page= 定位、按 ?q= 高亮。ba 证据卡片的 preview_url 指到这里。
 */
export default function KbPreviewPage() {
  const { id, docId } = useParams();
  const kbId = Number(id);
  const dId = Number(docId);
  const [params] = useSearchParams();
  const page = Number(params.get("page") || 0) || undefined;
  const q = params.get("q") || "";

  const [doc, setDoc] = useState<KbDocument | null>(null);
  const [chunks, setChunks] = useState<KbChunk[]>([]);
  const [total, setTotal] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  // 带 ?page= 进来（证据卡片的角标）时只拉那一页的切片：整篇按 200 块分页，目标页可能不在
  // 第一批里，点开却停在开头。想看全文再切回整篇。
  const [onlyPage, setOnlyPage] = useState<number | undefined>(page);
  const [error, setError] = useState<string | null>(null);

  const isPdf = useMemo(() => !!doc && doc.path.toLowerCase().endsWith(".pdf"), [doc]);
  // 外部库的切片在平台侧，bh 没有；非 pdf 只能给原文件。undefined = 还没拿到库信息（先别拉切片）；
  // null = 拿失败——不能当成本地库去拉切片，给错误和重试
  const [kb, setKb] = useState<KbDetail | null | undefined>(undefined);
  const [kbTry, setKbTry] = useState(0);
  useEffect(() => {
    let alive = true;
    getKb(kbId)
      .then((k) => {
        if (alive) setKb(k);
      })
      .catch(() => {
        if (alive) setKb(null);
      });
    return () => {
      alive = false;
    };
  }, [kbId, kbTry]);
  const external = !!kb && kb.engine !== "local";
  const fileUrl = kbDocumentFileUrl(kbId, dId);
  const indexing = !!doc && (doc.status === "pending" || doc.status === "indexing");

  // 文档还在排队/索引中时每 2 秒看一次状态，转 ready 后再拉切片（刚上传就点进来的场景）。
  // 切片强制分页：先拉第一页，剩下的「加载更多」。
  useEffect(() => {
    if (!kb) return; // 库信息还没拿到 / 拿失败：不知道引擎，不拉切片
    let alive = true;
    let timer: number | undefined;
    setChunks([]);
    setTotal(0);
    const tick = async () => {
      try {
        const d = await getKbDocument(kbId, dId);
        if (!alive) return;
        setDoc(d);
        if (d.status === "pending" || d.status === "indexing") {
          timer = window.setTimeout(() => void tick(), 2000);
          return;
        }
        if (d.status === "ready" && !d.path.toLowerCase().endsWith(".pdf") && !external) {
          const r = await listKbDocumentChunks(kbId, dId, { page: onlyPage, offset: 0 });
          if (!alive) return;
          setChunks(r.items);
          setTotal(r.total);
        }
      } catch (e) {
        if (alive) setError(e instanceof Error ? e.message : "加载失败");
      }
    };
    void tick();
    return () => {
      alive = false;
      if (timer) window.clearTimeout(timer);
    };
  }, [kbId, dId, onlyPage, kb, external]);

  const loadMore = async () => {
    setLoadingMore(true);
    try {
      const r = await listKbDocumentChunks(kbId, dId, { page: onlyPage, offset: chunks.length });
      setChunks((c) => [...c, ...r.items]);
      setTotal(r.total);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载失败");
    } finally {
      setLoadingMore(false);
    }
  };

  useEffect(() => {
    if (!page || isPdf || chunks.length === 0) return;
    document.getElementById(`kb-page-${page}`)?.scrollIntoView({ block: "start" });
  }, [page, isPdf, chunks]);

  if (error) return <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">{error}</div>;
  if (kb === null) {
    // 库信息拿失败时文档请求根本没发（不知道引擎），得在「加载中」之前给出口
    return (
      <div className="rounded-2xl border border-amber-800 bg-amber-950/30 px-5 py-4 text-sm text-amber-200">
        知识库信息加载失败，无法判断文档存放位置。
        <button type="button" onClick={() => setKbTry((n) => n + 1)} className="ml-1 text-sky-400 hover:underline">重试</button>
      </div>
    );
  }
  if (!doc) return <div className="text-sm text-gray-500">加载中…</div>;

  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link to={`/kb/${kbId}`} className="inline-flex items-center gap-1 text-sm text-gray-400 hover:text-gray-200">
          <ArrowLeft className="h-4 w-4" /> 返回知识库
        </Link>
        <div className="flex items-center gap-3">
          <span className="truncate text-sm text-gray-200" title={doc.path}>
            {doc.path}
            {page ? ` · 第 ${page} 页` : ""}
          </span>
          <a href={fileUrl} className="inline-flex items-center gap-1 text-sm text-sky-400 hover:underline">
            <Download className="h-4 w-4" /> 原文件
          </a>
        </div>
      </div>
      {indexing && <div className="rounded-xl border border-gray-800 p-3 text-sm text-gray-400">
        {doc.status === "pending" ? "排队中" : external ? "平台解析中" : "正在建立索引，完成后即可检索"}
        {!external && <KbIndexProgress doc={doc} />}
      </div>}
      {doc.status === "failed" && <p className="text-sm text-red-300/80">索引失败：{doc.error || "未知原因"}</p>}
      {isPdf ? (
        <iframe
          title={doc.path}
          src={`${fileUrl}${page ? `#page=${page}` : ""}`}
          className="min-h-[80vh] w-full flex-1 rounded-2xl border border-gray-800 bg-white"
        />
      ) : (
        <div className="space-y-3">
          {onlyPage && !indexing && (
            <p className="flex items-center gap-2 text-xs text-gray-500">
              仅显示第 {onlyPage} 页
              <button type="button" onClick={() => setOnlyPage(undefined)} className="text-sky-400 hover:underline">查看整篇</button>
            </p>
          )}
          {!indexing && doc.status === "ready" && external && (
            <p className="text-sm text-gray-500">这份文档存放在 {kb?.platform_name ?? kb?.engine}，切片在平台侧，这里只能查看或下载原文件。</p>
          )}
          {!indexing && doc.status === "ready" && !external && chunks.length === 0 && (
            <p className="text-sm text-gray-500">{onlyPage ? `第 ${onlyPage} 页没有可提取的文字。` : "这份文档没有可提取的文字。"}</p>
          )}
          {chunks.map((c, i) => {
            const firstOfPage = c.meta.page && (i === 0 || chunks[i - 1].meta.page !== c.meta.page);
            return (
              <div key={c.id} id={firstOfPage ? `kb-page-${c.meta.page}` : undefined} className={`rounded-2xl border p-4 ${c.meta.page && c.meta.page === page ? "border-sky-700 bg-sky-950/20" : "border-gray-800 bg-gray-900"}`}>
                {(c.meta.page || c.meta.heading) && (
                  <p className="mb-2 text-xs text-gray-500">
                    {c.meta.page ? `第 ${c.meta.page} 页` : ""}
                    {c.meta.page && c.meta.heading ? " · " : ""}
                    {c.meta.heading || ""}
                  </p>
                )}
                <p className="whitespace-pre-wrap text-sm leading-6 text-gray-200">{highlight(c.text, q)}</p>
              </div>
            );
          })}
          {chunks.length < total && (
            <button type="button" onClick={() => void loadMore()} disabled={loadingMore} className="w-full rounded-xl border border-gray-800 bg-gray-900 py-2 text-sm text-gray-300 hover:bg-gray-800 disabled:opacity-50">
              {loadingMore ? "加载中…" : `加载更多（已显示 ${chunks.length} / ${total}，每次 ${CHUNK_PAGE} 块）`}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
