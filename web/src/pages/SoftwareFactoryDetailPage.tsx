import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import type { ReactNode } from "react";
import {
  ArrowLeft,
  Boxes,
  ChevronRight,
  CircleCheckBig,
  Clapperboard,
  Download,
  FileText,
  Folder,
  Info,
  Layers,
  LayoutTemplate,
  ListChecks,
  PackageCheck,
  Target,
  Trash2,
  X,
  Zap,
} from "lucide-react";
import type { FileEntry } from "../api/types";
import FileViewer from "../components/FileViewer";
import {
  deleteTemplate,
  downloadTemplateZip,
  fetchTemplateDetail,
  fetchTemplateFile,
  fetchTemplateFiles,
  mediaUrl,
  type TemplateDetail,
} from "../api/softwareFactory";
import { categoryStyle, difficultyLabel } from "./softwareFactoryShared";

type Tab = "overview" | "files";

export default function SoftwareFactoryDetailPage() {
  const { owner = "", slug = "" } = useParams<{ owner: string; slug: string }>();
  // 模板 id = `<owner>/<slug>`；api 层统一收整个 id 再逐段 encode。
  const templateId = `${owner}/${slug}`;
  const [detail, setDetail] = useState<TemplateDetail | null>(null);
  const [files, setFiles] = useState<FileEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [fileContent, setFileContent] = useState<{ content: string; language: string } | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const navigate = useNavigate();

  const load = useCallback(async () => {
    try {
      const [d, f] = await Promise.all([
        fetchTemplateDetail(templateId),
        fetchTemplateFiles(templateId).catch(() => ({ files: [] as FileEntry[] })),
      ]);
      setDetail(d);
      setFiles(f.files);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [templateId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    // 切文件时先清掉上一份内容/错误——否则慢网络下会短暂出现「新文件名 + 旧内容」。
    setFileContent(null);
    setFileError(null);
    if (!selectedFile) return;
    let alive = true;
    fetchTemplateFile(templateId, selectedFile)
      .then((res) => {
        if (alive) setFileContent({ content: res.content, language: res.language });
      })
      .catch((err) => {
        if (alive) setFileError(err instanceof Error ? err.message : "无法读取该文件");
      });
    return () => {
      alive = false;
    };
  }, [templateId, selectedFile]);

  const handleDownload = async () => {
    if (downloading || !detail) return;
    setDownloading(true);
    try {
      const blob = await downloadTemplateZip(detail.id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${detail.slug}.zip`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch {
      // 静默
    } finally {
      setDownloading(false);
    }
  };

  const handleDelete = async () => {
    if (deleting || !detail) return;
    if (!window.confirm(`删除模板「${detail.title}」？会删掉对应的 gitea 仓库，不可恢复。`)) return;
    setDeleting(true);
    try {
      await deleteTemplate(detail.id);
      navigate("/software-factory");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setDeleting(false);
    }
  };

  if (loading) return <p className="text-sm text-gray-400">加载中…</p>;
  if (error || !detail) {
    return (
      <div>
        <BackLink />
        <div className="rounded-lg border border-red-500/30 bg-red-500/5 p-4 text-sm text-red-400">
          加载失败：{error ?? "模板不存在"}
        </div>
      </div>
    );
  }

  const { color, Icon } = categoryStyle(detail.category.id);
  const meta = detail.meta;
  const headerMeta = [detail.id, meta.author, meta.updated_at ? `更新于 ${meta.updated_at.slice(0, 10)}` : null]
    .filter(Boolean)
    .join(" · ");

  return (
    <div>
      <BackLink />

      {/* 头部 */}
      <div className="mb-5 flex flex-wrap items-start justify-between gap-4">
        <div className="flex min-w-0 items-start gap-4">
          <div
            className="flex shrink-0 items-center justify-center rounded-xl"
            style={{ backgroundColor: `${color}1a`, height: 52, width: 52 }}
          >
            <Icon className="h-6 w-6" style={{ color }} />
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="text-2xl font-bold text-gray-50">{detail.title}</h1>
              <span
                className="rounded-full border px-2.5 py-1 text-[11px] font-medium"
                style={{ backgroundColor: `${color}26`, borderColor: `${color}4d`, color }}
              >
                {detail.category.label}
              </span>
              <span className="inline-flex items-center gap-1 rounded-full border border-gray-800 bg-gray-900 px-2.5 py-1 text-[11px] font-medium text-gray-400">
                <LayoutTemplate className="h-3 w-3" /> 模板
              </span>
            </div>
            {headerMeta && <p className="mt-2 text-xs text-gray-500">{headerMeta}</p>}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {/* 删除只对有管理权的人显示；后端仍会再判一次 */}
          {detail.can_admin && (
            <button
              onClick={handleDelete}
              disabled={deleting}
              className="inline-flex items-center gap-1.5 rounded-lg border border-gray-700 px-3 py-2 text-sm text-gray-300 transition-colors hover:border-red-500/60 hover:text-red-400 disabled:opacity-60"
            >
              <Trash2 className="h-4 w-4" /> {deleting ? "删除中…" : "删除"}
            </button>
          )}
          <button
            onClick={handleDownload}
            disabled={downloading}
            className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-blue-700 disabled:opacity-60"
          >
            <Download className="h-4 w-4" /> {downloading ? "下载中…" : "下载 zip"}
          </button>
        </div>
      </div>

      {/* 标签页 */}
      <div className="mb-5 flex gap-1 border-b border-gray-800">
        {(
          [
            ["overview", "概览"],
            ["files", "文件"],
          ] as [Tab, string][]
        ).map(([id, label]) => (
          <button
            key={id}
            onClick={() => setTab(id)}
            className={
              "-mb-px border-b-2 px-4 py-2.5 text-sm transition-colors " +
              (tab === id
                ? "border-blue-500 font-semibold text-blue-300"
                : "border-transparent text-gray-400 hover:text-gray-100")
            }
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "overview" ? (
        <Overview detail={detail} color={color} />
      ) : (
        <FilesTab
          files={files}
          selectedFile={selectedFile}
          onSelect={setSelectedFile}
          fileContent={fileContent}
          fileError={fileError}
        />
      )}
    </div>
  );
}

function BackLink() {
  return (
    <Link
      to="/software-factory"
      className="mb-4 inline-flex items-center gap-1 text-sm text-gray-500 hover:text-gray-300"
    >
      <ArrowLeft className="h-3.5 w-3.5" /> 返回软件工厂
    </Link>
  );
}

function Overview({ detail, color }: { detail: TemplateDetail; color: string }) {
  const meta = detail.meta;
  const video = detail.media.demo_video;
  const videoSrc = video?.path ? mediaUrl(detail.id, video.path) : null;
  const posterSrc = video?.poster ? mediaUrl(detail.id, video.poster) : undefined;
  const screenshots = detail.media.screenshots.filter((s) => s.path);
  const [lightbox, setLightbox] = useState<string | null>(null);

  const infoRows: [string, string][] = [];
  infoRows.push(["分类", detail.category.label]);
  const diff = difficultyLabel(meta.difficulty);
  if (diff) infoRows.push(["难度", diff]);
  if (meta.estimated_minutes) infoRows.push(["预计耗时", `约 ${meta.estimated_minutes} 分钟`]);
  if (meta.author) infoRows.push(["作者", meta.author]);
  if (meta.updated_at) infoRows.push(["更新时间", meta.updated_at.slice(0, 10)]);
  infoRows.push(["Slug", detail.slug]);

  return (
    <>
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-[1fr_340px]">
      <div className="flex flex-col gap-5">
        {detail.description && (
          <p className="text-sm leading-7 text-gray-300">{detail.description}</p>
        )}

        {(videoSrc || screenshots.length > 0) && (
          <Section icon={Clapperboard} title="模板演示">
            {videoSrc && (
              <video
                src={videoSrc}
                poster={posterSrc}
                controls
                preload="metadata"
                className="h-72 w-full rounded-xl bg-black object-contain"
              />
            )}
            {video?.description && (
              <p className="mt-3 text-sm leading-6 text-gray-400">{video.description}</p>
            )}
            {screenshots.length > 0 && (
              <div className="mt-4 grid grid-cols-3 gap-2.5">
                {screenshots.map((s, i) => {
                  const src = mediaUrl(detail.id, s.path as string);
                  return (
                    <button
                      key={i}
                      onClick={() => setLightbox(src)}
                      className="group flex flex-col gap-1.5 text-left"
                    >
                      <img
                        src={src}
                        alt={s.title ?? ""}
                        loading="lazy"
                        className="aspect-video w-full rounded-lg border border-gray-800 bg-gray-950 object-cover transition-colors group-hover:border-blue-500/60"
                      />
                      {s.title && (
                        <span className="truncate text-center text-[11px] text-gray-500">
                          {s.title}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            )}
          </Section>
        )}

        {detail.usage_steps.length > 0 && (
          <Section icon={ListChecks} title="使用步骤">
            <div className="flex flex-col gap-4">
              {detail.usage_steps.map((step, i) => (
                <div key={i} className="flex items-start gap-3">
                  <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-blue-500/15 text-[13px] font-bold text-blue-400">
                    {step.step || i + 1}
                  </span>
                  <div>
                    <p className="text-sm font-semibold text-gray-50">{step.title}</p>
                    {step.description && (
                      <p className="mt-0.5 text-sm leading-6 text-gray-400">{step.description}</p>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </Section>
        )}

        {detail.included.length > 0 && (
          <Section icon={PackageCheck} title="模板包含内容">
            <div className="flex flex-col gap-2.5">
              {detail.included.map((it, i) => (
                <div key={i} className="flex items-center gap-2">
                  <CircleCheckBig className="h-4 w-4 shrink-0 text-emerald-400" />
                  <span className="text-sm text-gray-300">{it}</span>
                </div>
              ))}
            </div>
          </Section>
        )}

        {detail.agents.length > 0 && (
          <Section icon={Boxes} title="预置智能体">
            <div className="flex flex-col gap-3">
              {detail.agents.map((a, i) => (
                <div
                  key={i}
                  className="flex items-center gap-3 rounded-lg border border-gray-800 bg-gray-950 p-3"
                >
                  <div
                    className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg"
                    style={{ backgroundColor: `${color}26` }}
                  >
                    <Boxes className="h-4 w-4" style={{ color }} />
                  </div>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <p className="text-sm font-semibold text-gray-50">{a.name}</p>
                      {a.default && (
                        <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-400">
                          默认
                        </span>
                      )}
                    </div>
                    {a.role && <p className="mt-0.5 text-xs text-gray-400">{a.role}</p>}
                  </div>
                </div>
              ))}
            </div>
          </Section>
        )}

        {detail.outputs.length > 0 && (
          <Section icon={Boxes} title="预计产物">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {detail.outputs.map((o, i) => (
                <div key={i} className="rounded-lg border border-gray-800 bg-gray-950 p-3.5">
                  <FileText className="mb-2 h-5 w-5 text-blue-400" />
                  <p className="text-sm font-semibold text-gray-50">{o.name}</p>
                  {o.description && (
                    <p className="mt-1 text-xs leading-6 text-gray-400">{o.description}</p>
                  )}
                </div>
              ))}
            </div>
          </Section>
        )}
      </div>

      {/* 右栏 */}
      <div className="flex flex-col gap-4">
        <SideCard icon={Info} title="模板信息">
          <dl className="divide-y divide-gray-800">
            {infoRows.map(([k, v]) => (
              <div key={k} className="flex items-center justify-between gap-3 py-2.5">
                <dt className="text-[13px] text-gray-500">{k}</dt>
                <dd
                  className={
                    "text-[13px] font-medium text-gray-200 " +
                    (k === "Slug" ? "font-mono" : "")
                  }
                >
                  {v}
                </dd>
              </div>
            ))}
          </dl>
        </SideCard>

        {meta.stack.length > 0 && (
          <SideCard icon={Layers} title="技术栈">
            <div className="flex flex-wrap gap-2">
              {meta.stack.map((s) => (
                <span
                  key={s}
                  className="rounded-full border border-gray-800 bg-gray-950 px-2.5 py-1 text-xs text-gray-300"
                >
                  {s}
                </span>
              ))}
            </div>
          </SideCard>
        )}

        {meta.fit.length > 0 && (
          <SideCard icon={Target} title="适合场景">
            <div className="flex flex-col gap-2.5">
              {meta.fit.map((f) => (
                <div key={f} className="flex items-center gap-2">
                  <CircleCheckBig className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                  <span className="text-[13px] text-gray-300">{f}</span>
                </div>
              ))}
            </div>
          </SideCard>
        )}

        {detail.capabilities.length > 0 && (
          <SideCard icon={Zap} title="模板能力">
            <div className="flex flex-wrap gap-2">
              {detail.capabilities.map((c) => (
                <span
                  key={c}
                  className="rounded-md border border-blue-500/30 bg-blue-500/10 px-2.5 py-1 font-mono text-[11px] text-blue-300"
                >
                  {c}
                </span>
              ))}
            </div>
          </SideCard>
        )}
      </div>
    </div>
    {lightbox && <Lightbox src={lightbox} onClose={() => setLightbox(null)} />}
    </>
  );
}

function Lightbox({ src, onClose }: { src: string; onClose: () => void }) {
  return (
    <div
      onClick={onClose}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-6"
    >
      <img
        src={src}
        alt=""
        onClick={(e) => e.stopPropagation()}
        className="max-h-full max-w-full rounded-lg shadow-2xl"
      />
      <button
        onClick={onClose}
        aria-label="关闭"
        className="absolute right-5 top-5 rounded-full bg-white/10 p-2 text-white transition-colors hover:bg-white/20"
      >
        <X className="h-5 w-5" />
      </button>
    </div>
  );
}

function Section({
  icon: Icon,
  title,
  children,
}: {
  icon: typeof Info;
  title: string;
  children: ReactNode;
}) {
  return (
    <section className="rounded-2xl border border-gray-800 bg-gray-900 p-5">
      <div className="mb-4 flex items-center gap-2">
        <Icon className="h-4 w-4 text-blue-400" />
        <h2 className="text-[15px] font-semibold text-gray-50">{title}</h2>
      </div>
      {children}
    </section>
  );
}

function SideCard({
  icon: Icon,
  title,
  children,
}: {
  icon: typeof Info;
  title: string;
  children: ReactNode;
}) {
  return (
    <section className="rounded-2xl border border-gray-800 bg-gray-900 p-[18px]">
      <div className="mb-3.5 flex items-center gap-2">
        <Icon className="h-4 w-4 text-blue-400" />
        <h3 className="text-sm font-semibold text-gray-50">{title}</h3>
      </div>
      {children}
    </section>
  );
}

// ---------------------------------------------------------------- 文件 tab

interface TreeNode {
  name: string;
  path: string;
  isDir: boolean;
  is_binary: boolean;
  children: TreeNode[];
}

function buildTree(files: FileEntry[]): TreeNode[] {
  const root: TreeNode = { name: "", path: "", isDir: true, is_binary: false, children: [] };
  for (const f of files) {
    const parts = f.path.split("/");
    let node = root;
    parts.forEach((part, i) => {
      const isLeaf = i === parts.length - 1;
      const path = parts.slice(0, i + 1).join("/");
      let child = node.children.find((c) => c.name === part);
      if (!child) {
        child = {
          name: part,
          path,
          isDir: !isLeaf,
          is_binary: isLeaf ? f.is_binary : false,
          children: [],
        };
        node.children.push(child);
      }
      node = child;
    });
  }
  const sort = (nodes: TreeNode[]) => {
    nodes.sort((a, b) =>
      a.isDir !== b.isDir ? (a.isDir ? -1 : 1) : a.name.localeCompare(b.name),
    );
    nodes.forEach((n) => sort(n.children));
  };
  sort(root.children);
  return root.children;
}

function FilesTab({
  files,
  selectedFile,
  onSelect,
  fileContent,
  fileError,
}: {
  files: FileEntry[];
  selectedFile: string | null;
  onSelect: (path: string) => void;
  fileContent: { content: string; language: string } | null;
  fileError: string | null;
}) {
  const tree = useMemo(() => buildTree(files), [files]);

  if (files.length === 0) {
    return <p className="text-sm text-gray-500">该模板暂无可浏览的文件。</p>;
  }

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[280px_1fr]">
      <div className="max-h-[560px] overflow-y-auto rounded-lg border border-gray-800 bg-gray-900 p-2">
        {tree.map((node) => (
          <TreeItem key={node.path} node={node} depth={0} selected={selectedFile} onSelect={onSelect} />
        ))}
      </div>
      <div className="max-h-[560px] overflow-auto rounded-lg border border-gray-800 bg-gray-950">
        {selectedFile && fileContent ? (
          <FileViewer path={selectedFile} content={fileContent.content} language={fileContent.language} />
        ) : selectedFile && fileError ? (
          <div className="flex h-full min-h-40 items-center justify-center px-4 text-center text-sm text-red-400">
            无法显示该文件：{fileError}
          </div>
        ) : selectedFile ? (
          <div className="flex h-full min-h-40 items-center justify-center text-sm text-gray-500">
            加载中…
          </div>
        ) : (
          <div className="flex h-full min-h-40 items-center justify-center text-sm text-gray-500">
            选择左侧文件查看内容
          </div>
        )}
      </div>
    </div>
  );
}

function TreeItem({
  node,
  depth,
  selected,
  onSelect,
}: {
  node: TreeNode;
  depth: number;
  selected: string | null;
  onSelect: (path: string) => void;
}) {
  const [open, setOpen] = useState(depth < 2);
  const pad = { paddingLeft: 8 + depth * 14 };

  if (node.isDir) {
    return (
      <div>
        <button
          onClick={() => setOpen((o) => !o)}
          className="flex w-full items-center gap-1.5 rounded px-2 py-1 text-sm text-gray-300 hover:bg-gray-800"
          style={pad}
        >
          <ChevronRight className={"h-3.5 w-3.5 transition-transform " + (open ? "rotate-90" : "")} />
          <Folder className="h-3.5 w-3.5 text-gray-500" />
          <span className="truncate">{node.name}</span>
        </button>
        {open && node.children.map((c) => (
          <TreeItem key={c.path} node={c} depth={depth + 1} selected={selected} onSelect={onSelect} />
        ))}
      </div>
    );
  }

  const active = selected === node.path;
  return (
    <button
      onClick={() => !node.is_binary && onSelect(node.path)}
      disabled={node.is_binary}
      className={
        "flex w-full items-center gap-1.5 rounded px-2 py-1 text-sm hover:bg-gray-800 disabled:opacity-40 " +
        (active ? "bg-blue-500/15 text-blue-300" : "text-gray-400")
      }
      style={pad}
    >
      <FileText className="h-3.5 w-3.5 shrink-0" />
      <span className="truncate">{node.name}</span>
    </button>
  );
}
