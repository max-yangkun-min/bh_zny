import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  Boxes,
  Download,
  Package,
  Trash2,
  Users,
  FileText,
  Code2,
  ChevronRight,
  ChevronDown,
  File as FileIcon,
  Folder,
  FolderOpen,
  Quote,
  LayoutTemplate,
  Database,
  Wand2,
  ArrowDown,
  CheckCircle2,
  Circle,
} from "lucide-react";
import {
  deleteSolution,
  downloadSolutionZip,
  fetchSolutionDetail,
  fetchSolutionFile,
  fetchSolutionFiles,
} from "../api/solutionClient";
import type {
  SolutionBuiltinSkill,
  SolutionDetail,
  SolutionRoleInfo,
} from "../api/solutionTypes";
import type { FileEntry } from "../api/types";
import { useAuth } from "../AuthContext";
import MarkdownRenderer from "../components/MarkdownRenderer";

const LAYOUT_LABEL: Record<string, string> = {
  default: "标准布局",
  "skill-editor": "Skill 编辑器",
};

export default function SolutionDetailPage() {
  const { org = "", name = "" } = useParams<{ org: string; name: string }>();
  const navigate = useNavigate();
  // canWrite: any caller who can pass `require_write_access` — anyone in
  // no-OAuth downgrade mode, or any logged-in user when OAuth is enabled.
  const { user, authEnabled } = useAuth();
  const canWrite = !authEnabled || !!user;

  const [detail, setDetail] = useState<SolutionDetail | null>(null);
  const [files, setFiles] = useState<FileEntry[] | null>(null);
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [fileContent, setFileContent] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [d, f] = await Promise.all([
        fetchSolutionDetail(org, name),
        fetchSolutionFiles(org, name).catch(() => ({ files: [] })),
      ]);
      setDetail(d);
      setFiles(f.files);
      const def = f.files.find((x) => x.path === "solution.yaml") ?? f.files[0];
      if (def && !def.is_binary) {
        setSelectedFile(def.path);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [org, name]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (!selectedFile) {
      setFileContent("");
      return;
    }
    let alive = true;
    fetchSolutionFile(org, name, selectedFile)
      .then((r) => alive && setFileContent(r.content))
      .catch((err) => alive && setFileContent(`// 加载失败：${err.message}`));
    return () => {
      alive = false;
    };
  }, [org, name, selectedFile]);

  async function handleDelete() {
    if (!detail) return;
    if (!window.confirm(`确认删除 ${detail.id}？此操作不可恢复。`)) return;
    setBusy(true);
    setActionError(null);
    try {
      await deleteSolution(org, name);
      navigate("/solutions");
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  }

  async function handleDownload() {
    const blob = await downloadSolutionZip(org, name);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${name}.zip`;
    a.click();
    URL.revokeObjectURL(url);
  }

  const fileTree = useMemo<TreeNode | null>(() => (files ? buildTree(files) : null), [files]);
  const dataEntries = useMemo(() => Object.entries(detail?.data ?? {}), [detail?.data]);

  if (loading) {
    return (
      <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8 py-8">
        <p className="text-gray-500">加载中...</p>
      </div>
    );
  }
  if (error || !detail) {
    return (
      <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8 py-8">
        <Link to="/solutions" className="inline-flex items-center gap-1 text-sm text-gray-400 hover:text-gray-100">
          <ArrowLeft className="h-4 w-4" /> 返回列表
        </Link>
        <div className="mt-4 rounded-lg border border-red-500/30 bg-red-500/10 p-6 text-red-300">
          加载失败：{error}
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8 py-8">
      <Link
        to="/solutions"
        className="mb-6 inline-flex items-center gap-1 text-sm text-gray-400 hover:text-gray-100"
      >
        <ArrowLeft className="h-4 w-4" /> 返回列表
      </Link>

      <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 flex-1">
          <div className="mb-2 flex flex-wrap items-center gap-3">
            <div className="rounded-lg bg-indigo-500/20 p-2">
              <Boxes className="h-5 w-5 text-indigo-300" />
            </div>
            <h1 className="text-2xl font-bold text-gray-50">{detail.name}</h1>
            <span className="rounded-full bg-indigo-500/20 px-2.5 py-0.5 text-xs font-medium text-indigo-300">
              {detail.org}
            </span>
            {detail.version && (
              <span className="rounded bg-gray-800 px-1.5 py-0.5 font-mono text-xs text-gray-400">
                v{detail.version}
              </span>
            )}
          </div>
          <p className="text-base text-gray-300">{detail.description || "—"}</p>
          <p className="mt-1 font-mono text-xs text-gray-500">{detail.id}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={handleDownload}
            className="inline-flex items-center gap-1 rounded-lg border border-gray-700 bg-gray-900 px-3 py-1.5 text-sm text-gray-100 hover:border-indigo-500"
          >
            <Download className="h-4 w-4" /> 下载 zip
          </button>
          {canWrite && (
            <button
              onClick={handleDelete}
              disabled={busy}
              className="inline-flex items-center gap-1 rounded-lg border border-red-700 bg-red-500/10 px-3 py-1.5 text-sm text-red-300 hover:bg-red-500/20 disabled:opacity-50"
            >
              <Trash2 className="h-4 w-4" /> 删除
            </button>
          )}
        </div>
      </div>

      <SolutionStatsStrip detail={detail} dataNamespaceCount={dataEntries.length} />

      {detail.initial_message && <WelcomeQuote message={detail.initial_message} />}

      {actionError && (
        <div className="mb-4 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300">
          {actionError}
        </div>
      )}

      <div className="space-y-6">
          <section>
            <h2 className="mb-3 flex items-center gap-2 text-lg font-semibold text-gray-100">
              <Users className="h-5 w-5 text-indigo-300" /> 角色 · {detail.roles.length}
            </h2>
            {detail.roles.length === 0 ? (
              <p className="text-sm text-gray-500">未声明任何角色</p>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2">
                {detail.roles.map((r) => (
                  <RoleCard key={r.id} role={r} org={org} solutionName={name} />
                ))}
              </div>
            )}
          </section>

          {detail.builtin_skills.length > 0 && (
            <section>
              <h2 className="mb-3 flex items-center gap-2 text-lg font-semibold text-gray-100">
                <Package className="h-5 w-5 text-indigo-300" /> 内置 skill · {detail.builtin_skills.length}
              </h2>
              <div className="grid gap-3 sm:grid-cols-2">
                {detail.builtin_skills.map((s) => (
                  <BuiltinSkillCard key={s.id} skill={s} />
                ))}
              </div>
            </section>
          )}

          {dataEntries.length > 0 && (
            <section>
              <h2 className="mb-3 flex items-center gap-2 text-lg font-semibold text-gray-100">
                <Code2 className="h-5 w-5 text-indigo-300" /> 业务扩展数据
              </h2>
              <div className="space-y-3">
                {dataEntries.map(([ns, payload]) => (
                  <DataNamespaceCard
                    key={ns}
                    namespace={ns}
                    payload={payload}
                    roles={detail.roles}
                  />
                ))}
              </div>
            </section>
          )}

          <section>
            <h2 className="mb-3 flex items-center gap-2 text-lg font-semibold text-gray-100">
              <FileText className="h-5 w-5 text-indigo-300" /> 文件浏览
            </h2>
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-[280px_1fr]">
              <div className="max-h-[480px] overflow-y-auto rounded-lg border border-gray-800 bg-gray-900 p-1">
                {!fileTree || fileTree.children.length === 0 ? (
                  <p className="p-4 text-sm text-gray-500">无文件</p>
                ) : (
                  <FileTreeView
                    node={fileTree}
                    selected={selectedFile}
                    onSelect={setSelectedFile}
                  />
                )}
              </div>
              <pre className="max-h-[480px] overflow-auto rounded-lg border border-gray-800 bg-gray-950 p-4 text-xs text-gray-200">
                {selectedFile ? fileContent : "选择左侧文件以查看内容"}
              </pre>
            </div>
          </section>
      </div>
    </div>
  );
}

// ---- Header strip + welcome quote ----------------------------------------

function SolutionStatsStrip({
  detail,
  dataNamespaceCount,
}: {
  detail: SolutionDetail;
  dataNamespaceCount: number;
}) {
  const layoutLabel = LAYOUT_LABEL[detail.layout_type] ?? detail.layout_type;
  const layoutColor =
    detail.layout_type === "default"
      ? "bg-gray-800 text-gray-300"
      : "bg-amber-500/15 text-amber-300";
  // Merged stats + meta info — previously the right-hand sidebar squeezed the
  // main content to 2/3 width. All structural stats live here so the main
  // column can run full width below.
  return (
    <div className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-gray-800 bg-gray-900/60 px-4 py-2.5 text-sm text-gray-300">
      <span className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs ${layoutColor}`}>
        <LayoutTemplate className="h-3.5 w-3.5" /> {layoutLabel}
      </span>
      <Sep />
      <span className="inline-flex items-center gap-1">
        <Users className="h-3.5 w-3.5 text-indigo-300" /> 角色 {detail.roles.length}
      </span>
      <Sep />
      <span className="inline-flex items-center gap-1">
        <Package className="h-3.5 w-3.5 text-indigo-300" /> 内置 skill {detail.builtin_skills.length}
      </span>
      <Sep />
      <span className="inline-flex items-center gap-1">
        <Database className="h-3.5 w-3.5 text-indigo-300" /> 业务数据 {dataNamespaceCount} 段
      </span>
      {detail.initial_mode && (
        <>
          <Sep />
          <span className="inline-flex items-center gap-1 text-xs">
            <span className="text-gray-500">初始模式</span>
            <span className="rounded bg-gray-800 px-1.5 py-0.5 font-mono text-gray-200">
              {detail.initial_mode}
            </span>
          </span>
        </>
      )}
      {detail.skill_tools_enabled && (
        <>
          <Sep />
          <span className="inline-flex items-center gap-1 text-emerald-300">
            <Wand2 className="h-3.5 w-3.5" /> 启用 skill 工具
          </span>
        </>
      )}
      <Sep />
      <span className="ml-auto text-xs text-gray-500" title="manifest_version">
        清单 v{detail.manifest_version}
      </span>
    </div>
  );
}

function Sep() {
  return <span className="text-gray-700">·</span>;
}

function WelcomeQuote({ message }: { message: string }) {
  return (
    <div className="mb-6 flex items-start gap-3 rounded-lg border border-indigo-500/30 bg-indigo-500/5 p-4">
      <Quote className="mt-0.5 h-5 w-5 shrink-0 text-indigo-400" />
      <div>
        <div className="mb-1 text-xs font-medium uppercase tracking-wide text-indigo-300">欢迎语</div>
        <p className="text-sm leading-relaxed text-gray-200">{message}</p>
      </div>
    </div>
  );
}

// ---- Builtin skill card --------------------------------------------------

function BuiltinSkillCard({ skill }: { skill: SolutionBuiltinSkill }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="rounded-lg border border-gray-800 bg-gray-900">
      <div className="flex items-start justify-between gap-3 p-4">
        <div className="min-w-0 flex-1">
          <div className="mb-1 flex items-center gap-2">
            <Package className="h-4 w-4 text-indigo-300" />
            <h3 className="truncate text-sm font-semibold text-gray-100" title={skill.name}>
              {skill.summary || skill.name}
            </h3>
          </div>
          <p className="mb-2 line-clamp-2 text-xs text-gray-400" title={skill.description}>
            {skill.description || "—"}
          </p>
          <p className="font-mono text-[10px] text-gray-500" title={skill.id}>
            {skill.id}
          </p>
        </div>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          disabled={!skill.content}
          className="shrink-0 rounded-md border border-gray-700 px-2 py-1 text-xs text-gray-300 hover:border-indigo-500 hover:text-gray-100 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {open ? "收起 ▲" : "展开 ▼"}
        </button>
      </div>
      {open && skill.content && (
        <div className="border-t border-gray-800 bg-gray-950/60 p-4">
          <MarkdownRenderer content={skill.content} />
        </div>
      )}
      {open && !skill.content && (
        <div className="border-t border-gray-800 bg-gray-950/60 p-4 text-xs text-gray-500">
          内容过大，未在详情接口加载；可在文件浏览中查看 SKILL.md。
        </div>
      )}
    </div>
  );
}

// ---- data namespace + module blueprint visualization --------------------

function DataNamespaceCard({
  namespace,
  payload,
  roles,
}: {
  namespace: string;
  payload: unknown;
  roles: SolutionRoleInfo[];
}) {
  const moduleView = detectModuleBlueprint(payload);
  return (
    <div className="rounded-lg border border-gray-800 bg-gray-900">
      <div className="flex items-center gap-2 border-b border-gray-800 px-4 py-2">
        <Database className="h-4 w-4 text-indigo-300" />
        <span className="text-sm font-semibold text-gray-100">业务数据 / </span>
        <span className="font-mono text-sm text-indigo-300">{namespace}</span>
      </div>
      <div className="p-4">
        {moduleView ? (
          <ModuleBlueprintView {...moduleView} roles={roles} />
        ) : (
          <details>
            <summary className="cursor-pointer text-xs text-gray-400 hover:text-gray-100">
              展开 JSON
            </summary>
            <pre className="mt-2 overflow-x-auto rounded bg-gray-950 p-3 text-xs text-gray-200">
              {JSON.stringify(payload, null, 2)}
            </pre>
          </details>
        )}
      </div>
    </div>
  );
}

type ModuleBlueprint = {
  key: string;
  name: string;
  required: boolean;
  order_index: number;
};

type ModuleView = {
  blueprints: ModuleBlueprint[];
  module_roles: Record<string, string>;
  module_prerequisites: Record<string, string[]>;
};

function detectModuleBlueprint(payload: unknown): ModuleView | null {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return null;
  const obj = payload as Record<string, unknown>;
  const rawBp = obj.module_blueprints;
  if (!Array.isArray(rawBp)) return null;
  const blueprints: ModuleBlueprint[] = [];
  for (const item of rawBp) {
    if (!item || typeof item !== "object") continue;
    const i = item as Record<string, unknown>;
    if (typeof i.key !== "string" || typeof i.name !== "string") continue;
    blueprints.push({
      key: i.key,
      name: i.name,
      required: !!i.required,
      order_index: typeof i.order_index === "number" ? i.order_index : 0,
    });
  }
  if (blueprints.length === 0) return null;
  blueprints.sort((a, b) => a.order_index - b.order_index);

  const module_roles = (obj.module_roles && typeof obj.module_roles === "object"
    ? Object.fromEntries(
        Object.entries(obj.module_roles as Record<string, unknown>).map(([k, v]) => [k, String(v)]),
      )
    : {}) as Record<string, string>;

  const module_prerequisites: Record<string, string[]> = {};
  if (obj.module_prerequisites && typeof obj.module_prerequisites === "object") {
    for (const [k, v] of Object.entries(obj.module_prerequisites as Record<string, unknown>)) {
      if (Array.isArray(v)) module_prerequisites[k] = v.map(String);
    }
  }
  return { blueprints, module_roles, module_prerequisites };
}

function ModuleBlueprintView({
  blueprints,
  module_roles,
  module_prerequisites,
  roles,
}: ModuleView & { roles: SolutionRoleInfo[] }) {
  const roleById = useMemo(
    () => Object.fromEntries(roles.map((r) => [r.id, r])),
    [roles],
  );
  const moduleNameByKey = useMemo(
    () => Object.fromEntries(blueprints.map((b) => [b.key, b.name])),
    [blueprints],
  );
  return (
    <ol className="space-y-2">
      {blueprints.map((bp, idx) => {
        const roleId = module_roles[bp.key];
        const role = roleId ? roleById[roleId] : undefined;
        const prereqKeys = module_prerequisites[bp.key] ?? [];
        return (
          <li key={bp.key}>
            <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-3">
              <div className="mb-1 flex items-center justify-between gap-3">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-indigo-500/20 text-[10px] font-mono text-indigo-300">
                    {bp.order_index}
                  </span>
                  <span className="truncate text-sm font-medium text-gray-100">{bp.name}</span>
                  <span className="font-mono text-[10px] text-gray-500">{bp.key}</span>
                </div>
                <span
                  className={`inline-flex items-center gap-1 shrink-0 rounded px-1.5 py-0.5 text-[10px] ${
                    bp.required
                      ? "bg-red-500/15 text-red-300"
                      : "bg-gray-800 text-gray-400"
                  }`}
                >
                  {bp.required ? <CheckCircle2 className="h-3 w-3" /> : <Circle className="h-3 w-3" />}
                  {bp.required ? "必需" : "可选"}
                </span>
              </div>
              <div className="ml-7 flex flex-wrap items-center gap-1 text-xs text-gray-400">
                {role && (
                  <span>
                    关联角色：<span className="text-indigo-300">{role.name}</span>{" "}
                    <span className="font-mono text-[10px] text-gray-500">{role.id}</span>
                  </span>
                )}
                {!role && roleId && (
                  <span className="text-gray-500">
                    关联角色 id：<span className="font-mono">{roleId}</span>
                  </span>
                )}
                {prereqKeys.length > 0 && (
                  <>
                    {role && <span className="text-gray-700">·</span>}
                    <span>
                      前置依赖：
                      {prereqKeys.map((k, i) => (
                        <span key={k}>
                          {i > 0 && <span className="text-gray-700">、</span>}
                          <span className="text-amber-300">{moduleNameByKey[k] ?? k}</span>
                        </span>
                      ))}
                    </span>
                  </>
                )}
              </div>
            </div>
            {idx < blueprints.length - 1 && (
              <div className="my-1 ml-[14px] flex h-3 items-center text-gray-700">
                <ArrowDown className="h-3 w-3" />
              </div>
            )}
          </li>
        );
      })}
    </ol>
  );
}

// ---- File tree -----------------------------------------------------------

type TreeNode = {
  name: string;
  path: string;
  isDir: boolean;
  isBinary?: boolean;
  size?: number;
  children: TreeNode[];
};

function buildTree(files: FileEntry[]): TreeNode {
  const root: TreeNode = { name: "", path: "", isDir: true, children: [] };
  for (const f of files) {
    const parts = f.path.split("/").filter(Boolean);
    let cur = root;
    parts.forEach((part, idx) => {
      const isLast = idx === parts.length - 1;
      let next = cur.children.find((c) => c.name === part);
      if (!next) {
        next = {
          name: part,
          path: parts.slice(0, idx + 1).join("/"),
          isDir: !isLast,
          children: [],
        };
        if (isLast) {
          next.isBinary = f.is_binary;
          next.size = f.size;
        }
        cur.children.push(next);
      }
      cur = next;
    });
  }
  sortTree(root);
  return root;
}

function sortTree(node: TreeNode) {
  node.children.sort((a, b) => {
    if (a.isDir !== b.isDir) return a.isDir ? -1 : 1;
    return a.name.localeCompare(b.name);
  });
  node.children.forEach(sortTree);
}

function FileTreeView({
  node,
  selected,
  onSelect,
}: {
  node: TreeNode;
  selected: string | null;
  onSelect: (path: string) => void;
}) {
  return (
    <ul className="text-xs">
      {node.children.map((c) => (
        <FileTreeNode key={c.path} node={c} depth={0} selected={selected} onSelect={onSelect} />
      ))}
    </ul>
  );
}

function FileTreeNode({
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
  // Auto-expand top two levels — solutions are shallow (roles/<id>/init/run.sh
  // is the deepest common path), so two levels keeps the tree useful without
  // making users click every node.
  const [open, setOpen] = useState(depth < 2);
  const indent = { paddingLeft: depth * 12 + 6 };

  if (node.isDir) {
    return (
      <li>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="flex w-full items-center gap-1 rounded px-1.5 py-1 text-left text-gray-300 hover:bg-gray-800"
          style={indent}
        >
          {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
          {open ? (
            <FolderOpen className="h-3.5 w-3.5 text-amber-400" />
          ) : (
            <Folder className="h-3.5 w-3.5 text-amber-400" />
          )}
          <span className="truncate font-mono">{node.name}</span>
        </button>
        {open && node.children.length > 0 && (
          <ul>
            {node.children.map((c) => (
              <FileTreeNode
                key={c.path}
                node={c}
                depth={depth + 1}
                selected={selected}
                onSelect={onSelect}
              />
            ))}
          </ul>
        )}
      </li>
    );
  }

  const active = selected === node.path;
  return (
    <li>
      <button
        type="button"
        disabled={node.isBinary}
        onClick={() => !node.isBinary && onSelect(node.path)}
        className={`flex w-full items-center gap-1 rounded px-1.5 py-1 text-left transition-colors ${
          active
            ? "bg-indigo-500/20 text-indigo-200"
            : node.isBinary
              ? "text-gray-600 cursor-not-allowed"
              : "text-gray-400 hover:bg-gray-800 hover:text-gray-100"
        }`}
        style={indent}
        title={node.path}
      >
        <span className="h-3 w-3" />
        <FileIcon className="h-3.5 w-3.5 text-gray-500" />
        <span className="truncate font-mono">{node.name}</span>
      </button>
    </li>
  );
}

// ---- Role card with lazy AGENTS.md preview ------------------------------

const AGENTS_PREVIEW_LIMIT = 800;

function RoleCard({
  role,
  org,
  solutionName,
}: {
  role: SolutionRoleInfo;
  org: string;
  solutionName: string;
}) {
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState<string | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);

  async function toggle() {
    const next = !open;
    setOpen(next);
    if (!next || preview !== null || !role.has_agents_md) return;
    try {
      const r = await fetchSolutionFile(org, solutionName, `roles/${role.id}/AGENTS.md.j2`);
      setPreview(r.content);
    } catch (err) {
      setPreviewError(err instanceof Error ? err.message : String(err));
    }
  }

  const truncated = preview && preview.length > AGENTS_PREVIEW_LIMIT;
  const displayed = truncated ? preview!.slice(0, AGENTS_PREVIEW_LIMIT) : preview;

  return (
    <div className="rounded-lg border border-gray-800 bg-gray-900 p-4">
      <div className="mb-1 flex items-center gap-2">
        <h3 className="text-sm font-semibold text-gray-100">{role.name}</h3>
        <span className="font-mono text-xs text-gray-500">{role.id}</span>
      </div>
      {role.description && <p className="mb-2 text-sm text-gray-400">{role.description}</p>}
      <div className="flex flex-wrap gap-1">
        {role.has_agents_md && (
          <span className="rounded bg-gray-800 px-1.5 py-0.5 text-[10px] text-gray-300">提示词模板</span>
        )}
        {role.has_init_script && (
          <span className="rounded bg-gray-800 px-1.5 py-0.5 text-[10px] text-gray-300">初始化脚本</span>
        )}
        {role.local_skills.map((s) => (
          <span
            key={s}
            className="rounded bg-indigo-500/15 px-1.5 py-0.5 font-mono text-[10px] text-indigo-300"
          >
            {s}
          </span>
        ))}
        {role.imported_skills.map((s) => (
          <span
            key={`imp:${s}`}
            className="rounded bg-purple-500/15 px-1.5 py-0.5 font-mono text-[10px] text-purple-300"
            title="imported from external skill source"
          >
            {s}
          </span>
        ))}
      </div>

      {role.has_agents_md && (
        <div className="mt-3 border-t border-gray-800 pt-2">
          <button
            type="button"
            onClick={toggle}
            className="text-xs text-gray-400 hover:text-gray-100"
          >
            {open ? "收起提示词模板 ▲" : "查看提示词模板 ▼"}
          </button>
          {open && (
            <div className="mt-2">
              {previewError && (
                <p className="text-xs text-red-300">加载失败：{previewError}</p>
              )}
              {!previewError && displayed === null && (
                <p className="text-xs text-gray-500">加载中…</p>
              )}
              {!previewError && displayed !== null && (
                <>
                  <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded bg-gray-950 p-2 text-[11px] leading-relaxed text-gray-200">
                    {displayed}
                  </pre>
                  {truncated && (
                    <p className="mt-1 text-[10px] text-gray-500">
                      仅显示前 {AGENTS_PREVIEW_LIMIT} 字。如需完整内容请在下方"文件浏览"中查看
                      <span className="font-mono"> roles/{role.id}/AGENTS.md.j2</span>。
                    </p>
                  )}
                </>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
