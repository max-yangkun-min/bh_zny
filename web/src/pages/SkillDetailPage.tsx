import { useEffect, useState, useMemo } from "react";
import { useParams, Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  Download,
  ChevronRight,
  FileText,
  FolderTree,
  PackageOpen,
  Tag,
  GitBranch,
  GitFork,
  Pencil,
  Save,
  Trash2,
  X,
} from "lucide-react";
import {
  fetchSkillDetail,
  fetchSkillFiles,
  fetchFileContent,
  fetchVersions,
  fetchSkillVersion,
  setRelease,
  deleteSkill,
} from "../api/client";
import type {
  SkillDetail,
  FileEntry,
  FileContentResponse,
  VersionInfo,
} from "../api/types";
import MarkdownRenderer from "../components/MarkdownRenderer";
import FileTree from "../components/FileTree";
import FileViewer from "../components/FileViewer";
import FileEditor from "../components/FileEditor";
import MarkdownEditor from "../components/MarkdownEditor";
import SaveVersionDialog from "../components/SaveVersionDialog";
import ForkDialog from "../components/ForkDialog";
import WaveInstallButton from "../components/WaveInstallButton";
import { useAuth } from "../AuthContext";
import { useInstallState } from "../InstallContext";

type Tab = "readme" | "files";

export default function SkillDetailPage() {
  const { org, name } = useParams<{ org: string; name: string }>();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { user } = useAuth();
  const installApi = useInstallState();
  const skillId = org && name ? `${org}/${name}` : "";
  const ctxInstalled = skillId ? installApi.isInstalled(skillId) : false;
  const [installAnimating, setInstallAnimating] = useState(false);
  const [showForkDialog, setShowForkDialog] = useState(false);

  async function handleInstall() {
    if (!skillId || installAnimating) return;
    setInstallAnimating(true);
    try {
      await new Promise<void>((res) => setTimeout(res, 900));
      await installApi.install(skillId);
    } finally {
      setInstallAnimating(false);
    }
  }

  const [skill, setSkill] = useState<SkillDetail | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [files, setFiles] = useState<FileEntry[]>([]);
  const [selectedFile, setSelectedFile] = useState<FileContentResponse | null>(
    null,
  );
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [fileLoading, setFileLoading] = useState(false);
  const [activeTab, setActiveTab] = useState<Tab>("readme");
  const [versions, setVersions] = useState<VersionInfo[]>([]);
  const [releaseVersion, setReleaseVersion] = useState<string | null>(null);
  const [latestVersion, setLatestVersion] = useState<string | null>(null);
  const [selectedVersion, setSelectedVersion] = useState<string | null>(null);

  // Editing state
  const [editing, setEditing] = useState(false);
  const [modifiedFiles, setModifiedFiles] = useState<Map<string, string>>(
    new Map(),
  );
  const [showSaveDialog, setShowSaveDialog] = useState(false);
  const [settingRelease, setSettingRelease] = useState(false);

  const modifiedPaths = useMemo(
    () => new Set(modifiedFiles.keys()),
    [modifiedFiles],
  );

  // Editing is only allowed on the active version (files API is unversioned)
  const activeVersion = releaseVersion ?? latestVersion;
  const isActiveVersion = !selectedVersion || selectedVersion === activeVersion;

  const loadData = () => {
    if (!org || !name) return;
    setLoading(true);
    setError(null);
    Promise.all([
      fetchSkillDetail(org, name),
      fetchSkillFiles(org, name),
      fetchVersions(org, name).catch(() => ({
        versions: [],
        latest: null,
        release: null,
      })),
    ])
      .then(([detail, fileList, versionData]) => {
        setSkill(detail);
        setFiles(fileList.files);
        setVersions(versionData.versions);
        setReleaseVersion(versionData.release);
        setLatestVersion(versionData.latest);
        setSelectedVersion(detail.version ?? null);
      })
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  };

  useEffect(loadData, [org, name]);

  // Arriving with ?edit=1 (e.g. after Fork) auto-opens the file editor.
  // Clean the flag from the URL immediately so it doesn't re-trigger on refresh.
  useEffect(() => {
    if (!loading && skill && searchParams.get("edit") === "1") {
      const isOwner = skill.is_owner === true;
      if (isOwner && isActiveVersion) {
        setEditing(true);
        setActiveTab("files");
      }
      const next = new URLSearchParams(searchParams);
      next.delete("edit");
      setSearchParams(next, { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading, skill?.id]);

  const handleVersionChange = (version: string) => {
    if (!org || !name || version === selectedVersion) return;
    if (modifiedFiles.size > 0) {
      const ok = window.confirm(
        `你有 ${modifiedFiles.size} 个未保存的修改，切换版本将丢弃这些修改。确定继续？`,
      );
      if (!ok) return;
    }
    setSelectedVersion(version);
    setLoading(true);
    setSelectedFile(null);
    setSelectedPath(null);
    setEditing(false);
    setModifiedFiles(new Map());
    fetchSkillVersion(org, name, version)
      .then((detail) => {
        setSkill(detail);
        return fetchSkillFiles(org, name);
      })
      .then((fileList) => setFiles(fileList.files))
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  };

  const handleSelectFile = (path: string) => {
    if (!org || !name || path === selectedPath) return;
    setSelectedPath(path);
    setFileLoading(true);
    fetchFileContent(org, name, path)
      .then(setSelectedFile)
      .catch((err) => setError(err.message))
      .finally(() => setFileLoading(false));
  };

  const handleFileChange = (path: string, newContent: string) => {
    setModifiedFiles((prev) => {
      const next = new Map(prev);
      next.set(path, newContent);
      return next;
    });
  };

  const handleCancelEdit = () => {
    setEditing(false);
    setModifiedFiles(new Map());
  };

  const handleSetRelease = async () => {
    if (!org || !name || !selectedVersion) return;
    setSettingRelease(true);
    setError(null);
    try {
      await setRelease(org, name, selectedVersion);
      setReleaseVersion(selectedVersion);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "设置正式版失败";
      window.alert(`设置正式版失败：${msg}`);
    } finally {
      setSettingRelease(false);
    }
  };

  const handleSaved = () => {
    setShowSaveDialog(false);
    setEditing(false);
    setModifiedFiles(new Map());
    setSelectedFile(null);
    setSelectedPath(null);
    // Clear cache and reload
    loadData();
  };

  const handleDelete = async () => {
    if (!org || !name || deleting) return;
    const confirmed = window.confirm(
      `确认删除技能 "${skill?.name || name}" 吗？此操作会删除所有版本且不可恢复。`
    );
    if (!confirmed) return;
    setDeleting(true);
    try {
      await deleteSkill(org, name);
      navigate("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
      setDeleting(false);
    }
  };

  // Get the effective content for editing (modified or original)
  const getEditContent = (): string => {
    if (!selectedPath || !selectedFile) return "";
    return modifiedFiles.has(selectedPath)
      ? modifiedFiles.get(selectedPath)!
      : selectedFile.content;
  };

  const isMarkdown = (path: string) => path.toLowerCase().endsWith(".md");

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="flex items-center gap-2">
          <div className="h-4 w-12 bg-gray-800 rounded animate-pulse" />
          <div className="h-4 w-4 bg-gray-800 rounded animate-pulse" />
          <div className="h-4 w-16 bg-gray-800 rounded animate-pulse" />
          <div className="h-4 w-4 bg-gray-800 rounded animate-pulse" />
          <div className="h-4 w-24 bg-gray-800 rounded animate-pulse" />
        </div>
        <div className="flex items-center justify-between">
          <div className="space-y-2">
            <div className="flex items-center gap-2">
              <div className="h-5 w-14 bg-gray-800 rounded-full animate-pulse" />
              <div className="h-7 w-48 bg-gray-800 rounded animate-pulse" />
            </div>
            <div className="h-4 w-72 bg-gray-800 rounded animate-pulse" />
          </div>
          <div className="h-10 w-28 bg-gray-800 rounded-lg animate-pulse" />
        </div>
        <div className="bg-gray-900 rounded-xl border border-gray-800 p-6 space-y-3">
          <div className="h-5 w-1/3 bg-gray-800 rounded animate-pulse" />
          <div className="h-4 w-full bg-gray-800 rounded animate-pulse" />
          <div className="h-4 w-5/6 bg-gray-800 rounded animate-pulse" />
          <div className="h-4 w-2/3 bg-gray-800 rounded animate-pulse" />
        </div>
      </div>
    );
  }

  if (error && !skill) {
    return (
      <div className="text-center py-16">
        <div className="inline-flex items-center justify-center w-16 h-16 rounded-full bg-red-500/10 mb-4">
          <PackageOpen className="w-8 h-8 text-red-400" />
        </div>
        <p className="text-red-400 mb-4">{error}</p>
        <div className="flex items-center justify-center gap-3">
          <Link
            to="/"
            className="px-4 py-2 bg-gray-800 hover:bg-gray-700 text-gray-300 text-sm rounded-lg transition-colors"
          >
            返回首页
          </Link>
          <button
            onClick={() => window.location.reload()}
            className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm rounded-lg transition-colors"
          >
            重试
          </button>
        </div>
      </div>
    );
  }

  // Same semantics as SkillCard: locked skills are always rendered as 已安装;
  // logged-in users follow the per-user install state; anonymous visitors have
  // no per-user state, so preinstalled is the only signal we can show them
  // (matches SkillCard's installed predicate exactly).
  const uninstallDisabled = skill?.uninstall_disabled ?? false;
  const preinstalled = skill?.preinstalled ?? false;
  const installed =
    uninstallDisabled || (user ? ctxInstalled : preinstalled);

  if (!skill) {
    return (
      <div className="text-center py-16">
        <div className="inline-flex items-center justify-center w-16 h-16 rounded-full bg-gray-800 mb-4">
          <PackageOpen className="w-8 h-8 text-gray-500" />
        </div>
        <p className="text-gray-400 mb-4">Skill 未找到</p>
        <Link
          to="/"
          className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm rounded-lg transition-colors"
        >
          返回首页
        </Link>
      </div>
    );
  }

  return (
    <div>
      {/* Breadcrumb */}
      <nav className="flex items-center gap-1 text-sm text-gray-400 mb-4">
        <Link
          to="/"
          className="hover:text-gray-50 transition-colors"
        >
          Skill 列表
        </Link>
        <ChevronRight className="w-3.5 h-3.5" />
        <span className="text-gray-500">{skill?.org_display_name || org}</span>
        <ChevronRight className="w-3.5 h-3.5" />
        <span className="text-gray-50">{name}</span>
      </nav>

      {/* Editing toolbar */}
      {editing && (
        <div className="flex items-center justify-between mb-4 px-4 py-2.5 bg-indigo-500/10 border border-indigo-500/20 rounded-lg">
          <span className="text-sm text-indigo-300">
            编辑模式
            {modifiedFiles.size > 0 && (
              <span className="ml-2 text-indigo-400">
                · 已修改 {modifiedFiles.size} 个文件
              </span>
            )}
          </span>
          <div className="flex items-center gap-2">
            <button
              onClick={handleCancelEdit}
              className="flex items-center gap-1 px-3 py-1.5 text-sm text-gray-300 bg-gray-800 hover:bg-gray-700 rounded-lg transition-colors"
            >
              <X className="w-3.5 h-3.5" />
              取消
            </button>
            <button
              onClick={() => setShowSaveDialog(true)}
              disabled={modifiedFiles.size === 0}
              className="flex items-center gap-1 px-3 py-1.5 text-sm text-white bg-indigo-600 hover:bg-indigo-500 rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <Save className="w-3.5 h-3.5" />
              保存
            </button>
          </div>
        </div>
      )}

      {/* Header */}
      <div className="flex items-center justify-between mb-6">
        <div>
          <div className="flex items-center gap-2">
            <span className={`text-xs font-medium px-2 py-0.5 rounded-full ${
              skill?.org_is_mine
                ? "bg-emerald-500/20 text-emerald-300 light:bg-emerald-100 light:text-emerald-700"
                : "bg-indigo-500/20 text-indigo-300 light:bg-indigo-100 light:text-indigo-700"
            }`}>
              {skill?.org_display_name || org}
            </span>
            <h1 className="text-2xl font-bold text-gray-50">{skill.name}</h1>
            {selectedVersion && (
              <span className="flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full bg-gray-800 text-gray-300">
                <GitBranch className="w-3 h-3" />
                {selectedVersion}
              </span>
            )}
            {selectedVersion && releaseVersion === selectedVersion && (
              <span className="flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full bg-green-500/20 text-green-300">
                <Tag className="w-3 h-3" />
                正式版
              </span>
            )}
            {selectedVersion &&
              latestVersion === selectedVersion &&
              selectedVersion !== releaseVersion && (
                <span className="flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full bg-yellow-500/20 text-yellow-300">
                  最新
                </span>
              )}
            {installed ? (
              <span className="flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300 border border-emerald-500/60 light:bg-emerald-100 light:text-emerald-700 light:border-emerald-300">
                已安装
              </span>
            ) : (
              <span className="flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full bg-gray-800 text-gray-400">
                未安装
              </span>
            )}
            {skill?.preinstalled && (
              <span
                className="text-[10px] font-medium px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 light:bg-amber-100 light:text-amber-700"
                title="系统精选 Skill"
              >
                精选
              </span>
            )}
          </div>
          <p className="text-gray-400 text-sm mt-1">{skill.description}</p>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {versions.length > 1 && (
            <select
              value={selectedVersion ?? ""}
              onChange={(e) => handleVersionChange(e.target.value)}
              className="px-3 py-2 bg-gray-800 border border-gray-700 text-gray-200 text-sm rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              {[...versions].reverse().map((v) => (
                <option key={v.version} value={v.version}>
                  {v.version}
                  {v.version === releaseVersion ? "（正式版）" : ""}
                  {v.version === latestVersion &&
                  v.version !== releaseVersion
                    ? "（最新）"
                    : ""}
                </option>
              ))}
            </select>
          )}
          {user && (
            <WaveInstallButton
              installed={installed}
              busy={installAnimating}
              uninstallDisabled={uninstallDisabled}
              selfAnimate
              stopPropagation={false}
              onInstall={handleInstall}
              onUninstall={() => installApi.uninstall(skillId)}
            />
          )}
          {/* Icon toolbar: management actions.
              Write actions (set release / edit / delete) require ownership.
              Fork is available to any logged-in non-owner. */}
          <div className="flex items-center gap-1 pl-1 border-l border-gray-800 ml-1">
            {skill?.is_owner === true &&
              selectedVersion &&
              releaseVersion !== selectedVersion &&
              versions.length > 0 && (
                <button
                  onClick={handleSetRelease}
                  disabled={settingRelease}
                  title="设为正式版"
                  aria-label="设为正式版"
                  className="flex items-center justify-center w-9 h-9 text-green-300 bg-green-500/10 border border-green-500/20 hover:bg-green-500/20 rounded-lg transition-colors disabled:opacity-50"
                >
                  <Tag className="w-4 h-4" />
                </button>
              )}
            {skill?.is_owner === true && !editing && isActiveVersion && (
              <button
                onClick={() => {
                  setEditing(true);
                  setActiveTab("files");
                }}
                title="编辑"
                aria-label="编辑"
                className="flex items-center justify-center w-9 h-9 bg-gray-800 hover:bg-gray-700 text-gray-200 rounded-lg transition-colors border border-gray-700"
              >
                <Pencil className="w-4 h-4" />
              </button>
            )}
            {user && !editing && skill?.is_owner !== true && (
              <button
                onClick={() => setShowForkDialog(true)}
                title="创建副本到我的空间"
                aria-label="创建副本"
                className="flex items-center justify-center w-9 h-9 bg-gray-800 hover:bg-gray-700 text-gray-200 rounded-lg transition-colors border border-gray-700"
              >
                <GitFork className="w-4 h-4" />
              </button>
            )}
            <a
              href={`/api/skills/${org}/${name}/download`}
              title="下载"
              aria-label="下载"
              className="flex items-center justify-center w-9 h-9 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg transition-colors"
            >
              <Download className="w-4 h-4" />
            </a>
            {skill?.is_owner === true && (
              <button
                onClick={handleDelete}
                disabled={deleting}
                title={deleting ? "删除中..." : "删除"}
                aria-label="删除"
                className="flex items-center justify-center w-9 h-9 bg-red-950/40 hover:bg-red-900/60 text-red-300 rounded-lg transition-colors border border-red-800 disabled:cursor-not-allowed disabled:opacity-60"
              >
                <Trash2 className="w-4 h-4" />
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Tabs */}
      {files.length > 0 && (
        <div className="flex items-center gap-1 mb-4 border-b border-gray-800">
          <button
            onClick={() => setActiveTab("readme")}
            className={`flex items-center gap-2 px-4 py-2.5 text-sm font-medium border-b-2 transition-colors -mb-px ${
              activeTab === "readme"
                ? "border-indigo-500 text-gray-50"
                : "border-transparent text-gray-400 hover:text-gray-200"
            }`}
          >
            <FileText className="w-4 h-4" />
            README
          </button>
          <button
            onClick={() => setActiveTab("files")}
            className={`flex items-center gap-2 px-4 py-2.5 text-sm font-medium border-b-2 transition-colors -mb-px ${
              activeTab === "files"
                ? "border-indigo-500 text-gray-50"
                : "border-transparent text-gray-400 hover:text-gray-200"
            }`}
          >
            <FolderTree className="w-4 h-4" />
            文件
            <span className="text-xs text-gray-500 bg-gray-800 px-1.5 py-0.5 rounded-full">
              {files.length}
            </span>
          </button>
        </div>
      )}

      {/* README tab */}
      {activeTab === "readme" && (
        <div className="bg-gray-900 rounded-xl border border-gray-800 p-6">
          <MarkdownRenderer content={skill.content} />
        </div>
      )}

      {/* Files tab */}
      {activeTab === "files" && files.length > 0 && (
        <div className="bg-gray-900 rounded-xl border border-gray-800 overflow-hidden">
          <div
            className="flex"
            style={{ height: "calc(100vh - 280px)", minHeight: "400px" }}
          >
            <div className="w-64 shrink-0 border-r border-gray-800 overflow-y-auto">
              <FileTree
                files={files}
                selectedPath={selectedPath}
                onSelect={handleSelectFile}
                modifiedPaths={editing ? modifiedPaths : undefined}
              />
            </div>
            <div className="flex-1 overflow-hidden">
              {fileLoading ? (
                <div className="flex items-center justify-center h-full">
                  <div className="w-6 h-6 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin" />
                </div>
              ) : selectedFile ? (
                editing ? (
                  isMarkdown(selectedFile.path) ? (
                    <MarkdownEditor
                      path={selectedFile.path}
                      content={getEditContent()}
                      onChange={(c) => handleFileChange(selectedFile.path, c)}
                    />
                  ) : (
                    <FileEditor
                      path={selectedFile.path}
                      content={getEditContent()}
                      onChange={(c) => handleFileChange(selectedFile.path, c)}
                    />
                  )
                ) : (
                  <FileViewer
                    path={selectedFile.path}
                    content={selectedFile.content}
                    language={selectedFile.language}
                  />
                )
              ) : (
                <div className="flex items-center justify-center h-full text-gray-600 text-sm">
                  选择文件以查看内容
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Inline error */}
      {error && skill && (
        <div className="mt-4 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
          {error}
        </div>
      )}

      {/* Save Version Dialog */}
      {showSaveDialog && org && name && selectedVersion && (
        <SaveVersionDialog
          org={org}
          name={name}
          currentVersion={selectedVersion}
          modifiedFiles={modifiedFiles}
          onClose={() => setShowSaveDialog(false)}
          onSaved={handleSaved}
        />
      )}

      {/* Fork Dialog */}
      {showForkDialog && org && name && (
        <ForkDialog
          sourceOrg={org}
          sourceName={name}
          onClose={() => setShowForkDialog(false)}
          onForked={(targetOrg, targetName) => {
            setShowForkDialog(false);
            navigate(
              `/skills/${encodeURIComponent(targetOrg)}/${encodeURIComponent(targetName)}?edit=1`
            );
          }}
        />
      )}
    </div>
  );
}
