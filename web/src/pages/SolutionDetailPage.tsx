import { useCallback, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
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
  Rocket,
  ExternalLink,
  Power,
  Star,
  Loader2,
  AlertCircle,
} from "lucide-react";
import {
  deleteSolution,
  downloadSolutionZip,
  fetchSolutionDetail,
  fetchSolutionFile,
  fetchSolutionFiles,
  deploySolution,
  fetchSolutionDeployment,
  teardownSolutionDeployment,
  installSolution,
  uninstallSolution,
  solutionLogoUrl,
} from "../api/solutionClient";
import type {
  SolutionBuiltinSkill,
  SolutionDetail,
  SolutionRoleInfo,
  SolutionDeploymentStatus,
  DeployStatus,
} from "../api/solutionTypes";
import type { FileEntry } from "../api/types";
import { useAuth } from "../AuthContext";
import MarkdownRenderer from "../components/MarkdownRenderer";
import { useConfirm } from "../components/useConfirm";

/**
 * 把服务地址里的 localhost/127.0.0.1/0.0.0.0 替换成当前浏览器访问用的 hostname
 * (box 风格 IP 推断)——方案的 deploy/meta service_url 常写死 localhost,但跨机访问
 * 时浏览器在的那台 host 才是对的入口。端口/路径保持不变。
 */
function resolveServiceUrl(url: string | null | undefined): string {
  if (!url) return "";
  if (typeof window === "undefined") return url;
  try {
    const u = new URL(url);
    if (["localhost", "127.0.0.1", "0.0.0.0"].includes(u.hostname)) {
      u.hostname = window.location.hostname;
      return u.toString();
    }
  } catch {
    /* 非合法 URL 原样返回 */
  }
  return url;
}

const LAYOUT_LABEL: Record<string, string> = {
  default: "标准布局",
  "skill-editor": "Skill 编辑器",
};

export default function SolutionDetailPage() {
  const { org = "", name = "" } = useParams<{ org: string; name: string }>();
  const navigate = useNavigate();
  const { user, authEnabled } = useAuth();
  // custom(自带服务)的上线/下线是平台运维动作,仅管理员;embedded(界面+skill 假上线)
  // 放行方案属主——见下方 canDeploy(无 OAuth 的本地模式放行)。
  const isAdmin = !authEnabled || !!user?.is_admin;

  const [detail, setDetail] = useState<SolutionDetail | null>(null);
  const [files, setFiles] = useState<FileEntry[] | null>(null);
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [fileContent, setFileContent] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [deployment, setDeployment] = useState<SolutionDeploymentStatus | null>(null);
  const [installed, setInstalled] = useState(false);
  const [deployBusy, setDeployBusy] = useState(false);
  const [installBusy, setInstallBusy] = useState(false);
  const [readme, setReadme] = useState<string | null>(null);
  const [tab, setTab] = useState<"overview" | "roles" | "skills" | "files">("overview");
  const { confirm, dialog: confirmDialog } = useConfirm();

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [d, f] = await Promise.all([
        fetchSolutionDetail(org, name),
        fetchSolutionFiles(org, name).catch(() => ({ files: [] })),
      ]);
      setDetail(d);
      setDeployment(d.deployment ?? null);
      setInstalled(d.installed);
      setFiles(f.files);
      const def = f.files.find((x) => x.path === "solution.yaml") ?? f.files[0];
      if (def && !def.is_binary) {
        setSelectedFile(def.path);
      }
      // README 单独拉来渲染(顶部展示区);没有则留空。
      const hasReadme = f.files.some((x) => x.path === "README.md");
      setReadme(hasReadme ? (await fetchSolutionFile(org, name, "README.md").then((r) => r.content).catch(() => null)) : null);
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

  function notifyAdminOnly(action: string) {
    void confirm({
      title: `${action}需要管理员`,
      message: "自定义(custom)方案自带后端服务,上线/下线属于平台运维操作,仅管理员可执行。",
      confirmText: "知道了",
      hideCancel: true,
    });
  }

  async function handleDelete() {
    if (!detail) return;
    // 存在部署行(非 draft,含 error/stopped/过渡态)须先下线才能删——与后端删除守卫
    // 的判定一致,否则确认后才吃 409;管理员走后端「先拆再删」不拦。
    if (status !== "draft" && !isAdmin) {
      void confirm({
        title: "请先下线",
        message: detail.type === "custom"
          ? "该方案存在上线部署,自定义(custom)方案需联系管理员下线后才能删除。"
          : "该方案存在上线部署,请先下线后再删除。",
        confirmText: "知道了",
        hideCancel: true,
      });
      return;
    }
    if (
      !(await confirm({
        title: "删除方案",
        message: `确认删除 ${detail.id}？此操作不可恢复。`,
        confirmText: "删除",
        danger: true,
      }))
    )
      return;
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

  // 所有方案都可上线:服务型走 compose 部署,界面+skill 走「假上线」(external →
  // blade-agent 对话页)。上线/下线/打开 不再按 install_required 区分。
  const status: DeployStatus = deployment?.status ?? "draft";
  const isTransitional = !TERMINAL.has(status);
  // 上线/下线判权(与后端一致):custom 仅管理员;embedded 放行方案属主。
  const isCustom = detail?.type === "custom";
  const canDeploy = isAdmin || (!!detail?.is_owner && !isCustom);
  // 属主视角上线/下线/删除按钮始终可见;无权时(custom 属主)置灰、点击弹提示而非隐藏。
  const showLifecycle = isAdmin || !!detail?.is_owner;

  // 部署进行中时轮询管理态,直到落到终态(假上线直接 running,不会进这分支)。
  useEffect(() => {
    if (TERMINAL.has(status)) return;
    let alive = true;
    const h = setInterval(async () => {
      try {
        const next = await fetchSolutionDeployment(org, name);
        if (alive) setDeployment(next);
      } catch {
        /* 轮询失败忽略,下次再试 */
      }
    }, 3000);
    return () => {
      alive = false;
      clearInterval(h);
    };
  }, [status, org, name]);

  async function handleDeploy() {
    setDeployBusy(true);
    setActionError(null);
    try {
      setDeployment(await deploySolution(org, name));
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setDeployBusy(false);
    }
  }

  async function handleTeardown() {
    if (
      !(await confirm({
        title: "下线服务",
        message: `确认下线 ${org}/${name}？将停止并删除已部署的服务。`,
        confirmText: "下线",
        danger: true,
      }))
    )
      return;
    setDeployBusy(true);
    setActionError(null);
    try {
      await teardownSolutionDeployment(org, name);
      // teardown 是 202 异步:置过渡态(tearing_down)而非直接 draft,让轮询继续收敛到
      // blade-os 的真实状态(异步/失败拆除时不会卡在假 draft)。
      setDeployment({ status: "tearing_down" });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setDeployBusy(false);
    }
  }

  async function handleToggleInstall() {
    // 卸载只是从「我的」移除这个 APP,不影响服务上线状态(与「下线」区分)。
    if (
      installed &&
      !(await confirm({
        title: "卸载应用",
        message: "从你的工作台卸载该应用？(不影响服务上线状态,可再次安装)",
        confirmText: "卸载",
      }))
    ) {
      return;
    }
    setInstallBusy(true);
    setActionError(null);
    try {
      if (installed) {
        await uninstallSolution(org, name);
        setInstalled(false);
      } else {
        await installSolution(org, name);
        setInstalled(true);
      }
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setInstallBusy(false);
    }
  }

  function openService() {
    if (!deployment?.service_url) return;
    // 同步先打开(避免被弹窗拦截);首次打开"自带安装"——后台 star + 装到 blade-os,
    // 这样桌面会出现该 app、下次可直接进。
    window.open(resolveServiceUrl(deployment.service_url), "_blank", "noopener");
    if (!installed) {
      installSolution(org, name)
        .then(() => setInstalled(true))
        .catch((err) => setActionError(err instanceof Error ? err.message : String(err)));
    }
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
      {confirmDialog}
      <Link
        to="/solutions"
        className="mb-6 inline-flex items-center gap-1 text-sm text-gray-400 hover:text-gray-100"
      >
        <ArrowLeft className="h-4 w-4" /> 返回列表
      </Link>

      <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 flex-1">
          <div className="mb-2 flex flex-wrap items-center gap-3">
            {detail.logo_path ? (
              <img
                src={solutionLogoUrl(org, name)}
                alt=""
                className="h-9 w-9 rounded-lg object-contain bg-white/5"
              />
            ) : (
              <div className="rounded-lg bg-blue-500/20 p-2">
                <Boxes className="h-5 w-5 text-blue-300" />
              </div>
            )}
            <h1 className="text-2xl font-bold text-gray-50">{detail.name}</h1>
            <span className="rounded-full bg-blue-500/20 px-2.5 py-0.5 text-xs font-medium text-blue-300">
              {detail.org_display_name || detail.org}
            </span>
            {detail.version && (
              <span className="rounded bg-gray-800 px-1.5 py-0.5 font-mono text-xs text-gray-400">
                v{detail.version}
              </span>
            )}
          </div>
          <p className="text-base text-gray-300">{detail.description || "—"}</p>
          {/* 观测指标:角色 / 内置 skill / 安装量(= star 数) */}
          <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-gray-500">
            <span className="inline-flex items-center gap-1">
              <Users className="h-3.5 w-3.5" /> {detail.roles.length} 个角色
            </span>
            <span className="inline-flex items-center gap-1">
              <Package className="h-3.5 w-3.5" /> {detail.builtin_skills.length} 个内置 skill
            </span>
            <span className="inline-flex items-center gap-1" title="安装量（= star 数）">
              <Star className="h-3.5 w-3.5" /> {detail.install_count ?? 0} 安装
            </span>
          </div>
          <p className="mt-1 font-mono text-xs text-gray-500">{detail.id}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {/* 主操作:运行中→打开服务;未上线/异常→上线;部署中→禁用 */}
          {status === "running" && (
            <button
              onClick={openService}
              disabled={!deployment?.service_url}
              className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              <ExternalLink className="h-4 w-4" /> 打开方案
            </button>
          )}
          {showLifecycle && (status === "draft" || status === "stopped" || status === "error") && (
            <button
              onClick={canDeploy ? handleDeploy : () => notifyAdminOnly("上线")}
              disabled={deployBusy}
              title={canDeploy ? undefined : "自定义方案仅管理员可上线"}
              className={`inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-sm font-medium disabled:opacity-50 ${
                canDeploy
                  ? "bg-blue-600 text-white hover:bg-blue-500"
                  : "cursor-not-allowed bg-blue-600/30 text-white/50"
              }`}
            >
              <Rocket className="h-4 w-4" /> {status === "error" ? "重试上线" : "上线"}
            </button>
          )}
          {isTransitional && (
            <button
              disabled
              className="inline-flex items-center gap-1 rounded-lg bg-amber-600/80 px-3 py-1.5 text-sm font-medium text-white"
            >
              <Loader2 className="h-4 w-4 animate-spin" /> {status === "tearing_down" || status === "stopping" ? "下线中…" : "部署中…"}
            </button>
          )}
          {/* 安装只对已上线的方案开放:未上线装了也没有可用的桌面入口。
              已安装的例外——下线后仍保留按钮,否则用户失去唯一的卸载入口。 */}
          {(status === "running" || installed) && (
          <button
            onClick={handleToggleInstall}
            disabled={installBusy}
            title={installed ? "已安装到「我的」,点击卸载(不影响服务上线状态)" : "安装到我的工作台 / blade-os"}
            className={`group inline-flex items-center gap-1 rounded-lg border px-3 py-1.5 text-sm disabled:opacity-50 ${
              installed
                ? "border-amber-600 bg-amber-500/10 text-amber-300 hover:border-red-600 hover:bg-red-500/15 hover:text-red-300"
                : "border-gray-700 bg-gray-900 text-gray-100 hover:border-blue-500"
            }`}
          >
            <Star className={`h-4 w-4 ${installed ? "fill-amber-300 group-hover:fill-transparent" : ""}`} />
            {/* 默认显示「已安装」,hover 时变「卸载」,明确这是给自己卸载、非下线 */}
            {installed ? <><span className="group-hover:hidden">已安装</span><span className="hidden group-hover:inline">卸载</span></> : "安装"}
          </button>
          )}
          {detail.is_owner && (
            <button
              onClick={handleDownload}
              className="inline-flex items-center gap-1 rounded-lg border border-gray-700 bg-gray-900 px-3 py-1.5 text-sm text-gray-100 hover:border-blue-500"
            >
              <Download className="h-4 w-4" /> 下载 zip
            </button>
          )}
          {/* 有部署行(含 error/stopped)就给下线入口——属主删除前需能自助拆掉残留行。 */}
          {showLifecycle && TERMINAL.has(status) && status !== "draft" && (
            <button
              onClick={canDeploy ? handleTeardown : () => notifyAdminOnly("下线")}
              disabled={deployBusy}
              title={canDeploy ? undefined : "自定义方案仅管理员可下线"}
              className={`inline-flex items-center gap-1 rounded-lg border px-3 py-1.5 text-sm disabled:opacity-50 ${
                canDeploy
                  ? "border-gray-700 bg-gray-900 text-gray-300 hover:border-amber-500"
                  : "cursor-not-allowed border-gray-800 bg-gray-900/60 text-gray-600"
              }`}
            >
              <Power className="h-4 w-4" /> 下线
            </button>
          )}
          {/* 删除按钮属主/管理员始终可见;已上线时属主点击弹「先下线再删除」(见 handleDelete),管理员走后端先拆再删。 */}
          {(detail.is_owner || isAdmin) && (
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

      {(
        <DeploymentBar status={status} deployment={deployment} />
      )}

      <SolutionStatsStrip detail={detail} dataNamespaceCount={dataEntries.length} />

      {detail.initial_message && <WelcomeQuote message={detail.initial_message} />}

      {actionError && (
        <div className="mb-4 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300">
          {actionError}
        </div>
      )}

      {/* Tab 切换 */}
      <div className="mb-5 flex gap-1 border-b border-gray-800">
        {([
          ["overview", "概览", null],
          ["roles", "角色", detail.roles.length],
          ["skills", "内置 Skill", detail.builtin_skills.length],
          ["files", "文件", null],
        ] as [typeof tab, string, number | null][]).map(([id, label, count]) => (
          <button
            key={id}
            type="button"
            onClick={() => setTab(id)}
            className={`-mb-px border-b-2 px-4 py-2.5 text-sm transition-colors ${
              tab === id
                ? "border-blue-500 font-semibold text-blue-300"
                : "border-transparent text-gray-400 hover:text-gray-100"
            }`}
          >
            {label}{count != null && <span className="ml-1 text-xs text-gray-500">{count}</span>}
          </button>
        ))}
      </div>

      {/* —— 概览:角色/skill 概要 + README —— */}
      {tab === "overview" && (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2">
            <OverviewSummary
              icon={<Users className="h-4 w-4 text-blue-300" />}
              title="角色"
              count={detail.roles.length}
              items={detail.roles.map((r) => ({ key: r.id, main: r.name, sub: r.description ?? r.id }))}
              onMore={detail.roles.length ? () => setTab("roles") : undefined}
              emptyText="未声明任何角色"
            />
            <OverviewSummary
              icon={<Package className="h-4 w-4 text-blue-300" />}
              title="内置 Skill"
              count={detail.builtin_skills.length}
              items={detail.builtin_skills.map((s) => ({ key: s.id, main: s.summary || s.name, sub: s.description }))}
              onMore={detail.builtin_skills.length ? () => setTab("skills") : undefined}
              emptyText="无内置 skill"
            />
          </div>

          {readme ? (
            <section className="overflow-hidden rounded-xl border border-gray-800 bg-gradient-to-b from-gray-900/70 to-gray-900/30 shadow-sm">
              <div className="flex items-center gap-2 border-b border-gray-800 bg-gray-900/60 px-5 py-3">
                <FileText className="h-4 w-4 text-blue-300" />
                <span className="text-sm font-semibold text-gray-100">说明文档</span>
                <span className="ml-1 font-mono text-xs text-gray-500">README.md</span>
              </div>
              <div className="readme-prose px-6 py-5">
                <MarkdownRenderer content={readme} />
              </div>
            </section>
          ) : (
            <p className="text-sm text-gray-500">该方案未提供 README.md</p>
          )}

          {dataEntries.length > 0 && (
            <section>
              <h2 className="mb-3 flex items-center gap-2 text-lg font-semibold text-gray-100">
                <Code2 className="h-5 w-5 text-blue-300" /> 业务扩展数据
              </h2>
              <div className="space-y-3">
                {dataEntries.map(([ns, payload]) => (
                  <DataNamespaceCard key={ns} namespace={ns} payload={payload} roles={detail.roles} />
                ))}
              </div>
            </section>
          )}
        </div>
      )}

      {/* —— 角色 —— */}
      {tab === "roles" && (
        detail.roles.length === 0 ? (
          <p className="text-sm text-gray-500">未声明任何角色</p>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2">
            {detail.roles.map((r) => (
              <RoleCard key={r.id} role={r} org={org} solutionName={name} />
            ))}
          </div>
        )
      )}

      {/* —— 内置 Skill —— */}
      {tab === "skills" && (
        detail.builtin_skills.length === 0 ? (
          <p className="text-sm text-gray-500">无内置 skill</p>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2">
            {detail.builtin_skills.map((s) => (
              <BuiltinSkillCard key={s.id} skill={s} />
            ))}
          </div>
        )
      )}

      {/* —— 文件浏览 —— */}
      {tab === "files" && (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-[280px_1fr]">
          <div className="max-h-[560px] overflow-y-auto rounded-lg border border-gray-800 bg-gray-900 p-1">
            {!fileTree || fileTree.children.length === 0 ? (
              <p className="p-4 text-sm text-gray-500">无文件</p>
            ) : (
              <FileTreeView node={fileTree} selected={selectedFile} onSelect={setSelectedFile} />
            )}
          </div>
          <pre className="max-h-[560px] overflow-auto rounded-lg border border-gray-800 bg-gray-950 p-4 text-xs text-gray-200">
            {selectedFile ? fileContent : "选择左侧文件以查看内容"}
          </pre>
        </div>
      )}
    </div>
  );
}

function OverviewSummary({
  icon,
  title,
  count,
  items,
  onMore,
  emptyText,
}: {
  icon: ReactNode;
  title: string;
  count: number;
  items: { key: string; main: string; sub?: string | null }[];
  onMore?: () => void;
  emptyText: string;
}) {
  return (
    <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-4">
      <div className="mb-3 flex items-center justify-between">
        <h3 className="flex items-center gap-2 text-sm font-semibold text-gray-100">
          {icon} {title} <span className="text-gray-500">· {count}</span>
        </h3>
        {onMore && (
          <button type="button" onClick={onMore} className="text-xs text-blue-300 hover:text-blue-200">
            查看全部 →
          </button>
        )}
      </div>
      {items.length === 0 ? (
        <p className="text-sm text-gray-500">{emptyText}</p>
      ) : (
        <ul className="space-y-2">
          {items.slice(0, 4).map((it) => (
            <li key={it.key} className="min-w-0">
              <div className="truncate text-sm text-gray-200" title={it.main}>{it.main}</div>
              {it.sub && <div className="truncate text-xs text-gray-500" title={it.sub}>{it.sub}</div>}
            </li>
          ))}
          {items.length > 4 && <li className="text-xs text-gray-500">还有 {items.length - 4} 项…</li>}
        </ul>
      )}
    </div>
  );
}

// ---- Deployment status (上线后状态条) ------------------------------------

// 用「终态」白名单反向判断:任何非终态都视为进行中(与 deployStatusView 的「启动中」
// 兜底一致),这样后端新增/未列出的过渡态也会继续轮询,不会卡住。
const TERMINAL = new Set<DeployStatus>(["running", "error", "stopped", "draft"]);

function deployStatusView(status: DeployStatus): { label: string; dot: string; text: string } {
  switch (status) {
    case "running":
      return { label: "运行中", dot: "bg-emerald-400", text: "text-emerald-300" };
    case "error":
      return { label: "异常", dot: "bg-red-400", text: "text-red-300" };
    case "stopped":
      return { label: "已停用", dot: "bg-gray-400", text: "text-gray-300" };
    case "draft":
      return { label: "未上线", dot: "bg-gray-500", text: "text-gray-400" };
    case "tearing_down":
    case "stopping":
      return { label: "下线中", dot: "bg-amber-400 animate-pulse", text: "text-amber-300" };
    default:
      return { label: "启动中", dot: "bg-amber-400 animate-pulse", text: "text-amber-300" };
  }
}

function DeploymentBar({
  status,
  deployment,
}: {
  status: DeployStatus;
  deployment: SolutionDeploymentStatus | null;
}) {
  const view = deployStatusView(status);
  return (
    <div className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-gray-800 bg-gray-900/60 px-4 py-2.5 text-sm">
      <span className={`inline-flex items-center gap-1.5 font-medium ${view.text}`}>
        <span className={`h-2 w-2 rounded-full ${view.dot}`} /> {view.label}
      </span>
      {deployment?.service_url && (
        <>
          <Sep />
          <span className="inline-flex items-center gap-1 text-gray-300">
            <span className="text-gray-500">服务地址</span>
            <a
              href={resolveServiceUrl(deployment.service_url)}
              target="_blank"
              rel="noreferrer"
              className="font-mono text-blue-300 hover:text-blue-200"
            >
              {resolveServiceUrl(deployment.service_url)}
            </a>
          </span>
        </>
      )}
      {status === "error" && deployment?.last_error && (
        <>
          <Sep />
          <span className="inline-flex items-center gap-1 text-red-300" title={deployment.last_error}>
            <AlertCircle className="h-3.5 w-3.5" />
            {deployment.last_error.length > 80
              ? `${deployment.last_error.slice(0, 80)}…`
              : deployment.last_error}
          </span>
        </>
      )}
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
        <Users className="h-3.5 w-3.5 text-blue-300" /> 角色 {detail.roles.length}
      </span>
      <Sep />
      <span className="inline-flex items-center gap-1">
        <Package className="h-3.5 w-3.5 text-blue-300" /> 内置 skill {detail.builtin_skills.length}
      </span>
      <Sep />
      <span className="inline-flex items-center gap-1">
        <Database className="h-3.5 w-3.5 text-blue-300" /> 业务数据 {dataNamespaceCount} 段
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
    <div className="mb-6 flex items-start gap-3 rounded-lg border border-blue-500/30 bg-blue-500/5 p-4">
      <Quote className="mt-0.5 h-5 w-5 shrink-0 text-blue-400" />
      <div>
        <div className="mb-1 text-xs font-medium uppercase tracking-wide text-blue-300">欢迎语</div>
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
            <Package className="h-4 w-4 text-blue-300" />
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
          className="shrink-0 rounded-md border border-gray-700 px-2 py-1 text-xs text-gray-300 hover:border-blue-500 hover:text-gray-100 disabled:cursor-not-allowed disabled:opacity-50"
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
        <Database className="h-4 w-4 text-blue-300" />
        <span className="text-sm font-semibold text-gray-100">业务数据 / </span>
        <span className="font-mono text-sm text-blue-300">{namespace}</span>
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
                  <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-blue-500/20 text-[10px] font-mono text-blue-300">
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
                    关联角色：<span className="text-blue-300">{role.name}</span>{" "}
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
            ? "bg-blue-500/20 text-blue-200"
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
            className="rounded bg-blue-500/15 px-1.5 py-0.5 font-mono text-[10px] text-blue-300"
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
