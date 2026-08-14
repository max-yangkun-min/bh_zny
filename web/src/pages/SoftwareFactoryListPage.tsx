import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Download, LayoutTemplate, Search, Upload } from "lucide-react";
import PageHeader from "../components/PageHeader";
import {
  TEMPLATE_PAGE_SIZE,
  downloadTemplateZip,
  fetchTemplates,
  mediaUrl,
  type TemplateSummary,
} from "../api/softwareFactory";
import { categoryStyle, metaLine } from "./softwareFactoryShared";

// 来源筛选。列表返回「当前用户可见的全部模板」= 预置精选 + 自己的 + 所在组织的；
// 「我的」只留自己空间下的那批。
const SOURCE_TABS = [
  { id: "all", label: "全部" },
  { id: "mine", label: "我的" },
] as const;

export default function SoftwareFactoryListPage() {
  const [items, setItems] = useState<TemplateSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [sourceTab, setSourceTab] = useState<(typeof SOURCE_TABS)[number]["id"]>("all");
  // total 是候选仓库数（含读不出内容、最终不展示的），所以是否还有下一页只能看 offset，
  // 不能拿已加载条数比 total——否则遇到一个坏 manifest 就再也翻不动了。
  const [total, setTotal] = useState(0);
  const [nextOffset, setNextOffset] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  // 翻页失败不能复用首屏的 error：那个 error 一置上，整个网格和「加载更多」都会被
  // 隐藏，用户既丢了已经加载出来的结果，也没了重试的入口，只能刷新整页。
  const [moreError, setMoreError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    fetchTemplates()
      .then((res) => {
        if (!alive) return;
        setItems(res.templates);
        setTotal(res.total);
        setNextOffset(TEMPLATE_PAGE_SIZE);
      })
      .catch((err) => {
        if (alive) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  const hasMore = nextOffset < total;

  async function loadMore() {
    setLoadingMore(true);
    setMoreError(null);
    try {
      const res = await fetchTemplates(nextOffset);
      setItems((prev) => [...prev, ...res.templates]);
      setTotal(res.total);
      setNextOffset((prev) => prev + TEMPLATE_PAGE_SIZE);
    } catch (err) {
      setMoreError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoadingMore(false);
    }
  }

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return items.filter((t) => {
      if (sourceTab === "mine" && !t.is_mine) return false;
      if (!q) return true;
      const hay = [t.title, t.summary, t.category.label, ...t.meta.tags]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
  }, [items, query, sourceTab]);

  return (
    <div>
      <PageHeader
        title="软件工厂"
        subtitle="已发布的软件工厂模板，可直接下载使用。"
      />

      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          {SOURCE_TABS.map((tab) => {
            const active = sourceTab === tab.id;
            return (
              <button
                key={tab.id}
                onClick={() => setSourceTab(tab.id)}
                aria-pressed={active}
                // 与 skill / solution 列表的筛选按钮同款：选中淡色底 + 同色字，
                // 未选中只有文字。实心 bg-blue-600 在暗色下过亮，跟全站不是一路。
                className={
                  "shrink-0 rounded-lg px-3 py-1.5 text-sm font-medium transition-colors " +
                  (active
                    ? "bg-blue-500/20 text-blue-300 light:bg-blue-100 light:text-blue-700"
                    : "text-gray-300 hover:bg-gray-800 hover:text-gray-50")
                }
              >
                {tab.label}
              </button>
            );
          })}
        </div>
        <div className="flex flex-1 items-center justify-end gap-2.5">
          <div className="relative w-72 max-w-full">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-500" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索模板…"
              className="w-full rounded-lg border border-gray-800 bg-gray-900 py-2 pl-9 pr-3 text-sm text-gray-100 placeholder:text-gray-500 focus:border-blue-500 focus:outline-none"
            />
          </div>
          <Link
            to="/software-factory/upload"
            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700"
          >
            <Upload className="h-4 w-4" /> 上传模板
          </Link>
        </div>
      </div>

      {loading && <p className="text-sm text-gray-400">加载中…</p>}
      {error && !loading && (
        <div className="rounded-lg border border-red-500/30 bg-red-500/5 p-4 text-sm text-red-400">
          加载失败：{error}
        </div>
      )}
      {!loading && !error && filtered.length === 0 && (
        <div className="rounded-3xl border border-dashed border-gray-800 p-12 text-center text-sm text-gray-500">
          没有匹配的模板。
        </div>
      )}

      {!loading && !error && filtered.length > 0 && (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {filtered.map((t) => (
            <TemplateCard key={t.id} template={t} />
          ))}
        </div>
      )}

      {/* 还没加载完时如实说明：上面的搜索与筛选只作用于已加载的这些。 */}
      {!loading && !error && hasMore && (
        <div className="mt-6 flex flex-col items-center gap-2">
          <button
            onClick={loadMore}
            disabled={loadingMore}
            className="rounded-lg border border-gray-800 px-4 py-2 text-sm text-gray-300 transition-colors hover:border-gray-700 hover:text-gray-100 disabled:opacity-50"
          >
            {loadingMore ? "加载中…" : moreError ? "重试" : "加载更多"}
          </button>
          {moreError && <p className="text-xs text-red-400">加载失败：{moreError}</p>}
          <p className="text-xs text-gray-500">
            已加载 {items.length} / 共 {total} 个，搜索与筛选仅作用于已加载的模板
          </p>
        </div>
      )}
    </div>
  );
}

function TemplateCard({ template }: { template: TemplateSummary }) {
  const { color, Icon } = categoryStyle(template.category.id);
  const [downloading, setDownloading] = useState(false);
  const [coverFailed, setCoverFailed] = useState(false);
  const showCover = Boolean(template.cover) && !coverFailed;

  const handleDownload = async (e: React.MouseEvent) => {
    e.preventDefault();
    if (downloading) return;
    setDownloading(true);
    try {
      const blob = await downloadTemplateZip(template.id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${template.slug}.zip`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch {
      // 下载失败静默——http.ts 已处理 401；此处不打断浏览体验。
    } finally {
      setDownloading(false);
    }
  };

  const meta = metaLine(template.meta);
  const stack = template.meta.stack.slice(0, 3);

  return (
    <Link
      to={`/software-factory/${encodeURIComponent(template.owner)}/${encodeURIComponent(template.slug)}`}
      className="group flex flex-col overflow-hidden rounded-xl border border-gray-700 bg-gray-900 transition-colors hover:border-blue-500/60"
    >
      {/* 封面：有真实封面图则显图，否则回退分类色渐变 + 居中图标；左上「模板」类型标 */}
      <div
        className="relative flex h-32 items-center justify-center overflow-hidden"
        style={showCover ? undefined : { backgroundImage: `linear-gradient(135deg, ${color}30, ${color}0d)` }}
      >
        {showCover ? (
          <>
            <img
              src={mediaUrl(template.id, template.cover as string)}
              alt=""
              className="absolute inset-0 h-full w-full object-cover"
              onError={() => setCoverFailed(true)}
            />
            {/* 顶部深色渐隐蒙层：给「模板」标一条干净暗带，和封面画面分开，不再互撞 */}
            <div className="pointer-events-none absolute inset-x-0 top-0 h-12 bg-gradient-to-b from-black/55 to-transparent" />
          </>
        ) : (
          <div
            className="flex h-14 w-14 items-center justify-center rounded-2xl border"
            style={{ backgroundColor: `${color}26`, borderColor: `${color}4d` }}
          >
            <Icon className="h-6 w-6" style={{ color }} />
          </div>
        )}
        <span className="absolute left-3 top-3 inline-flex items-center gap-1 rounded-full border border-gray-800 bg-gray-950/80 px-2.5 py-1 text-[11px] font-medium text-gray-300">
          <LayoutTemplate className="h-3 w-3" /> 模板
        </span>
      </div>

      <div className="flex flex-1 flex-col gap-2.5 p-4">
        <div className="flex items-center gap-2">
          <h3 className="min-w-0 flex-1 truncate text-base font-semibold text-gray-50">
            {template.title}
          </h3>
          <span
            className="shrink-0 rounded-full border px-2.5 py-1 text-[11px] font-medium"
            style={{
              backgroundColor: `${color}26`,
              borderColor: `${color}4d`,
              color,
            }}
          >
            {template.category.label}
          </span>
        </div>
        <p className="line-clamp-2 text-sm leading-6 text-gray-400">{template.summary}</p>
        {stack.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {stack.map((s) => (
              <span
                key={s}
                className="rounded-full border border-gray-800 bg-gray-950 px-2.5 py-0.5 text-[11px] text-gray-400"
              >
                {s}
              </span>
            ))}
          </div>
        )}
        <div className="mt-auto border-t border-gray-800 pt-2.5" />
        <div className="flex items-center justify-between">
          <span className="truncate text-[11px] text-gray-500">{meta}</span>
          <button
            onClick={handleDownload}
            disabled={downloading}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-gray-700 bg-gray-950 px-3 py-1.5 text-xs font-medium text-gray-200 transition-colors hover:border-blue-500 disabled:opacity-60"
          >
            <Download className="h-3.5 w-3.5" /> {downloading ? "下载中" : "下载"}
          </button>
        </div>
      </div>
    </Link>
  );
}
