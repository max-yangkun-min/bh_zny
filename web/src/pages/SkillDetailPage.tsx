import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ChevronRight,
  Download,
  FileText,
  FolderTree,
  GitCompare,
  GitFork,
  Loader2,
  PackageOpen,
  Pencil,
  Share2,
  Tag,
  Trash2,
  UploadCloud,
} from "lucide-react";
import {
  deleteSkill,
  fetchCategories,
  fetchDiff,
  fetchFileContent,
  fetchSkillDetail,
  fetchSkillFiles,
  fetchSkillVersion,
  fetchVersions,
  setCategory,
  setRelease,
  uploadVersion,
} from "../api/client";
import type {
  DiffEntry,
  FileContentResponse,
  FileEntry,
  SkillDetail,
  VersionInfo,
} from "../api/types";
import { buildBaSkillEditUrl } from "../api/http";
import FileTree from "../components/FileTree";
import FileViewer from "../components/FileViewer";
import ForkDialog from "../components/ForkDialog";
import ShareDialog from "../components/ShareDialog";
import MarkdownRenderer from "../components/MarkdownRenderer";
import WaveInstallButton from "../components/WaveInstallButton";
import { useAuth } from "../AuthContext";
import { useInstallState } from "../InstallContext";
import { useRuntime } from "../RuntimeContext";

type Tab = "readme" | "files";

export default function SkillDetailPage() {
  const { org, name } = useParams<{ org: string; name: string }>();
  const navigate = useNavigate();
  const { user } = useAuth();
  const { isLocal, baEditorUrl } = useRuntime();
  const installApi = useInstallState();
  const skillId = org && name ? `${org}/${name}` : "";
  const ctxInstalled = skillId ? installApi.isInstalled(skillId) : false;
  const [installAnimating, setInstallAnimating] = useState(false);
  const [showForkDialog, setShowForkDialog] = useState(false);
  const [showShareDialog, setShowShareDialog] = useState(false);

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
  // 默认分支 ref（main）——main-only 下作为下拉里的"最新内容"选项，让有 tag 的 skill
  // 也能在 main 与各 tag 之间切换、且默认选中项与实际加载的 ref 一致。
  const [defaultRef, setDefaultRef] = useState<string | null>(null);
  const [editingCategory, setEditingCategory] = useState(false);
  const [categoryInput, setCategoryInput] = useState("");
  const [knownCategories, setKnownCategories] = useState<string[]>([]);
  const [showUpload, setShowUpload] = useState(false);
  const [uploadVer, setUploadVer] = useState("");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadBusy, setUploadBusy] = useState(false);
  const [settingRelease, setSettingRelease] = useState(false);
  const [showDiff, setShowDiff] = useState(false);
  const [diffBase, setDiffBase] = useState("");
  const [diffHead, setDiffHead] = useState("");
  const [diffResult, setDiffResult] = useState<DiffEntry[] | null>(null);
  const [diffBusy, setDiffBusy] = useState(false);

  async function handleUploadVersion() {
    if (!org || !name || !uploadFile || !uploadVer.trim()) return;
    setUploadBusy(true);
    setError(null);
    try {
      await uploadVersion(org, name, uploadVer.trim(), uploadFile);
      setShowUpload(false);
      setUploadVer("");
      setUploadFile(null);
      loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "上传失败");
    } finally {
      setUploadBusy(false);
    }
  }

  async function handleSetRelease() {
    if (!org || !name || !selectedVersion) return;
    setSettingRelease(true);
    setError(null);
    try {
      await setRelease(org, name, selectedVersion);
      setReleaseVersion(selectedVersion);
    } catch (err) {
      setError(err instanceof Error ? err.message : "设正式版失败");
    } finally {
      setSettingRelease(false);
    }
  }

  async function handleDiff() {
    if (!org || !name || !diffBase || !diffHead) return;
    setDiffBusy(true);
    setError(null);
    try {
      const res = await fetchDiff(org, name, diffBase, diffHead);
      setDiffResult(res.files);
    } catch (err) {
      setError(err instanceof Error ? err.message : "比较失败");
      setDiffResult(null);
    } finally {
      setDiffBusy(false);
    }
  }

  async function handleSaveCategory() {
    if (!org || !name) return;
    try {
      await setCategory(org, name, categoryInput.trim());
      setSkill((prev) => (prev ? { ...prev, category: categoryInput.trim() || null } : prev));
      setEditingCategory(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "设置分类失败");
    }
  }

  const loadData = () => {
    if (!org || !name) return;
    setLoading(true);
    setError(null);
    // 清掉旧 skill 的状态，避免 fetch 失败时还显示前一条 skill 的内容
    setSkill(null);
    setFiles([]);
    setSelectedFile(null);
    setSelectedPath(null);
    Promise.all([
      fetchSkillDetail(org, name),
      fetchVersions(org, name).catch(() => ({
        versions: [],
        latest: null,
        release: null,
      })),
    ])
      .then(([detail, versionData]) => {
        setSkill(detail);
        setVersions(versionData.versions);
        setReleaseVersion(versionData.release);
        setLatestVersion(versionData.latest);
        // main-only：默认就用后端返回的 detail.version（无显式版本时 = 默认分支 main），
        // 让正文/文件树/下载一律对齐 main；只有用户从下拉显式切到某 tag 才换 ref。
        const initialVersion = detail.version ?? null;
        setDefaultRef(initialVersion);
        setSelectedVersion(initialVersion);
        // file list 跟着选中版本走，保证 README/files/download 都同步
        return fetchSkillFiles(org, name, initialVersion);
      })
      .then((fileList) => setFiles(fileList.files))
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  };

  useEffect(loadData, [org, name]);

  const handleVersionChange = (version: string) => {
    if (!org || !name || version === selectedVersion) return;
    setSelectedVersion(version);
    setLoading(true);
    setSelectedFile(null);
    setSelectedPath(null);
    fetchSkillVersion(org, name, version)
      .then((detail) => {
        setSkill(detail);
        // 用同一个 ref 拉 file tree——之前默认 main 会造成"README 是 v1.0.0，
        // 但文件列表/下载却是 HEAD"的不一致。
        return fetchSkillFiles(org, name, version);
      })
      .then((fileList) => setFiles(fileList.files))
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  };

  const handleSelectFile = (path: string) => {
    if (!org || !name || path === selectedPath) return;
    setSelectedPath(path);
    setFileLoading(true);
    fetchFileContent(org, name, path, selectedVersion)
      .then(setSelectedFile)
      .catch((err) => setError(err.message))
      .finally(() => setFileLoading(false));
  };

  const handleDelete = async () => {
    if (!org || !name || deleting) return;
    const confirmed = window.confirm(
      `确认删除技能 "${skill?.name || name}" 吗？此操作会一并删除全部历史，且不可恢复。`,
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
        <div className="bg-gray-900 rounded-xl border border-gray-800 p-6 space-y-3">
          <div className="h-5 w-1/3 bg-gray-800 rounded animate-pulse" />
          <div className="h-4 w-full bg-gray-800 rounded animate-pulse" />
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
        <Link to="/" className="px-4 py-2 bg-gray-800 hover:bg-gray-700 text-gray-300 text-sm rounded-lg transition-colors">
          返回首页
        </Link>
      </div>
    );
  }

  if (!skill) {
    return (
      <div className="text-center py-16">
        <div className="inline-flex items-center justify-center w-16 h-16 rounded-full bg-gray-800 mb-4">
          <PackageOpen className="w-8 h-8 text-gray-500" />
        </div>
        <p className="text-gray-400 mb-4">Skill 未找到</p>
        <Link to="/" className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm rounded-lg transition-colors">
          返回首页
        </Link>
      </div>
    );
  }

  const uninstallDisabled = skill.uninstall_disabled ?? false;
  const preinstalled = skill.preinstalled ?? false;
  const installed = uninstallDisabled || (user ? ctxInstalled : preinstalled);

  return (
    <div>
      <nav className="flex items-center gap-1 text-sm text-gray-400 mb-4">
        <Link to="/" className="hover:text-gray-50 transition-colors">
          Skill 列表
        </Link>
        <ChevronRight className="w-3.5 h-3.5" />
        <span className="text-gray-500">{skill.org_display_name || org}</span>
        <ChevronRight className="w-3.5 h-3.5" />
        <span className="text-gray-50">{skill.name || name}</span>
      </nav>

      <div className="flex items-center justify-between mb-6">
        <div>
          <div className="flex items-center gap-2">
            <span className={`text-xs font-medium px-2 py-0.5 rounded-full ${
              skill.org_is_mine
                ? "bg-emerald-500/15 text-emerald-200 border border-emerald-400/30 light:bg-emerald-100 light:text-emerald-700 light:border-emerald-200"
                : "bg-indigo-500/15 text-indigo-200 border border-indigo-400/30 light:bg-indigo-100 light:text-indigo-700 light:border-indigo-200"
            }`}>
              {skill.org_display_name || org}
            </span>
            <h1 className="text-2xl font-bold text-gray-50">{skill.name}</h1>
            {!isLocal && selectedVersion && releaseVersion === selectedVersion && (
              <span className="flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full bg-green-500/15 text-green-200 border border-green-400/30 light:bg-green-100 light:text-green-700 light:border-green-200">
                <Tag className="w-3 h-3" />
                正式版
              </span>
            )}
            {!isLocal && selectedVersion &&
              latestVersion === selectedVersion &&
              selectedVersion !== releaseVersion && (
                <span className="flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full bg-yellow-500/15 text-yellow-200 border border-yellow-400/30 light:bg-yellow-100 light:text-yellow-700 light:border-yellow-200">
                  最新
                </span>
              )}
            {!isLocal && (installed ? (
              <span className="flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-300 border border-emerald-500/40 light:bg-emerald-100 light:text-emerald-800 light:border-emerald-700">
                已安装
              </span>
            ) : (
              <span className="flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full bg-gray-800/40 text-gray-500 border border-gray-700/40">
                未安装
              </span>
            ))}
            {/* 分类：展示 + owner 可改（owner 才显示编辑铅笔/编辑态）。
                本地模式无分类概念，整段隐藏。 */}
            {!isLocal && (editingCategory ? (
              <span className="inline-flex items-center gap-1">
                <input
                  list="skill-category-options"
                  value={categoryInput}
                  autoFocus
                  onChange={(e) => setCategoryInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") handleSaveCategory();
                    if (e.key === "Escape") setEditingCategory(false);
                  }}
                  placeholder="分类（中文，回车保存）"
                  className="w-40 px-2 py-0.5 text-xs bg-gray-800 border border-gray-700 rounded text-gray-100 focus:outline-none focus:ring-1 focus:ring-indigo-500"
                />
                <datalist id="skill-category-options">
                  {knownCategories.map((c) => (
                    <option key={c} value={c} />
                  ))}
                </datalist>
                <button onClick={handleSaveCategory} className="text-xs text-indigo-400 hover:text-indigo-300">保存</button>
                <button onClick={() => setEditingCategory(false)} className="text-xs text-gray-500 hover:text-gray-300">取消</button>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1">
                {skill.category ? (
                  <span className="text-xs font-medium px-2 py-0.5 rounded-full bg-sky-500/20 text-sky-300" title="分类">
                    {skill.category}
                  </span>
                ) : (
                  skill.can_manage === true && (
                    <span className="text-xs text-gray-500">未分类</span>
                  )
                )}
                {skill.can_manage === true && (
                  <button
                    onClick={() => {
                      setCategoryInput(skill.category ?? "");
                      setEditingCategory(true);
                      fetchCategories().then((r) => setKnownCategories(r.categories)).catch(() => {});
                    }}
                    title="设置分类"
                    className="text-gray-500 hover:text-gray-300"
                  >
                    <Pencil className="w-3 h-3" />
                  </button>
                )}
              </span>
            ))}
          </div>
          <p className="text-gray-400 text-sm mt-1">{skill.description}</p>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {/* 有 tag 时才显示下拉：含"main（最新内容）"+ 各 tag，可来回切换；
              main-only（无 tag）的 skill 不显示，无版本概念。 */}
          {versions.length > 0 && (
            <select
              value={selectedVersion ?? ""}
              onChange={(e) => handleVersionChange(e.target.value)}
              className="px-3 py-2 bg-gray-800 border border-gray-700 text-gray-200 text-sm rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              {defaultRef && (
                <option value={defaultRef}>{defaultRef}（最新内容）</option>
              )}
              {[...versions].reverse().map((v) => (
                <option key={v.version} value={v.version}>
                  {v.version}
                  {v.version === releaseVersion ? "（正式版）" : ""}
                  {v.version === latestVersion && v.version !== releaseVersion ? "（最新）" : ""}
                </option>
              ))}
            </select>
          )}
          {user && !isLocal && (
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
          {/* 管理操作按 can_manage（Gitea 写权限）显示：上传新版本 / 设正式版 /
              删除。无写权限的登录用户显示 fork。比较/下载所有人可见。
              本地模式无版本/release/diff/fork——只留下载与删除。 */}
          <div className="flex items-center gap-1 pl-1 border-l border-gray-800 ml-1">
            {(() => {
              const editUrl = buildBaSkillEditUrl(skillId, baEditorUrl);
              return !isLocal && skill.can_manage === true && editUrl ? (
                <a
                  href={editUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  title="在编辑器中修改"
                  aria-label="编辑"
                  className="flex items-center justify-center w-9 h-9 bg-blue-600/20 hover:bg-blue-600/30 text-blue-300 rounded-lg transition-colors border border-blue-700/50"
                >
                  <Pencil className="w-4 h-4" />
                </a>
              ) : null;
            })()}
            {!isLocal && skill.can_manage === true &&
              selectedVersion &&
              selectedVersion !== releaseVersion &&
              versions.some((v) => v.version === selectedVersion) && (
                <button
                  onClick={handleSetRelease}
                  disabled={settingRelease}
                  title="设为正式版"
                  aria-label="设为正式版"
                  className="flex items-center justify-center w-9 h-9 bg-green-600/20 hover:bg-green-600/30 text-green-300 rounded-lg transition-colors border border-green-700/50 disabled:opacity-50"
                >
                  <Tag className="w-4 h-4" />
                </button>
              )}
            {!isLocal && skill.can_manage === true && (
              <button
                onClick={() => setShowUpload(true)}
                title="上传新版本"
                aria-label="上传新版本"
                className="flex items-center justify-center w-9 h-9 bg-gray-800 hover:bg-gray-700 text-gray-200 rounded-lg transition-colors border border-gray-700"
              >
                <UploadCloud className="w-4 h-4" />
              </button>
            )}
            {!isLocal && versions.length >= 2 && (
              <button
                onClick={() => {
                  setShowDiff((v) => !v);
                  if (!diffBase && versions.length >= 2) {
                    setDiffBase(versions[versions.length - 1].version);
                    setDiffHead(versions[0].version);
                  }
                }}
                title="比较版本"
                aria-label="比较版本"
                className="flex items-center justify-center w-9 h-9 bg-gray-800 hover:bg-gray-700 text-gray-200 rounded-lg transition-colors border border-gray-700"
              >
                <GitCompare className="w-4 h-4" />
              </button>
            )}
            {user && !isLocal && !skill.can_manage && (
              <button
                onClick={() => setShowForkDialog(true)}
                title="Fork 到我的空间或所在组织"
                aria-label="Fork"
                className="flex items-center justify-center w-9 h-9 bg-gray-800 hover:bg-gray-700 text-gray-200 rounded-lg transition-colors border border-gray-700"
              >
                <GitFork className="w-4 h-4" />
              </button>
            )}
            {!isLocal && skill.can_share === true && (
              <button
                onClick={() => setShowShareDialog(true)}
                title="分享给其他用户"
                aria-label="分享"
                className="flex items-center justify-center w-9 h-9 bg-gray-800 hover:bg-gray-700 text-gray-200 rounded-lg transition-colors border border-gray-700"
              >
                <Share2 className="w-4 h-4" />
              </button>
            )}
            <a
              href={
                `/api/skills/${encodeURIComponent(org!)}/${encodeURIComponent(name!)}/download` +
                (selectedVersion ? `?ref=${encodeURIComponent(selectedVersion)}` : "")
              }
              title="下载"
              aria-label="下载"
              className="flex items-center justify-center w-9 h-9 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg transition-colors"
            >
              <Download className="w-4 h-4" />
            </a>
            {skill.can_manage === true && (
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

      {/* 版本比较面板 */}
      {showDiff && (
        <div className="mb-4 p-4 bg-gray-900 rounded-xl border border-gray-800">
          <div className="flex items-center gap-2 flex-wrap text-sm">
            <span className="text-gray-400">比较</span>
            <select
              value={diffBase}
              onChange={(e) => { setDiffBase(e.target.value); setDiffResult(null); }}
              className="px-2 py-1 bg-gray-800 border border-gray-700 text-gray-200 rounded"
            >
              {versions.map((v) => <option key={v.version} value={v.version}>{v.version}</option>)}
            </select>
            <span className="text-gray-500">→</span>
            <select
              value={diffHead}
              onChange={(e) => { setDiffHead(e.target.value); setDiffResult(null); }}
              className="px-2 py-1 bg-gray-800 border border-gray-700 text-gray-200 rounded"
            >
              {versions.map((v) => <option key={v.version} value={v.version}>{v.version}</option>)}
            </select>
            <button
              onClick={handleDiff}
              disabled={diffBusy || diffBase === diffHead}
              className="flex items-center gap-1 px-3 py-1 bg-indigo-600 hover:bg-indigo-500 text-white rounded disabled:opacity-50"
            >
              {diffBusy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              比较
            </button>
          </div>
          {diffResult && (
            <div className="mt-3 text-sm">
              {diffResult.length === 0 ? (
                <p className="text-gray-500">两个版本内容相同</p>
              ) : (
                <ul className="space-y-1">
                  {diffResult.map((f) => (
                    <li key={f.path} className="flex items-center gap-2 font-mono text-xs">
                      <span className={
                        f.status === "added" ? "text-green-400"
                          : f.status === "deleted" ? "text-red-400" : "text-amber-400"
                      }>
                        {f.status === "added" ? "+" : f.status === "deleted" ? "−" : "~"}
                      </span>
                      <span className="text-gray-300">{f.path}</span>
                      <span className="text-gray-600">{f.status}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}

      {/* 上传新版本对话框 */}
      {showUpload && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
          <div className="bg-gray-900 border border-gray-700 rounded-xl w-full max-w-md p-6 shadow-xl space-y-4">
            <h2 className="text-lg font-semibold text-gray-50">上传新版本</h2>
            <div>
              <label className="block text-sm text-gray-400 mb-1">版本号</label>
              <input
                type="text"
                value={uploadVer}
                onChange={(e) => setUploadVer(e.target.value)}
                placeholder="如 v2"
                className="w-40 px-3 py-2 bg-gray-800 border border-gray-700 text-gray-100 text-sm rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>
            <div>
              <label className="block text-sm text-gray-400 mb-1">内容 zip</label>
              <input
                type="file"
                accept=".zip,application/zip"
                onChange={(e) => setUploadFile(e.target.files?.[0] ?? null)}
                className="block w-full text-sm text-gray-400 file:mr-3 file:py-2 file:px-3 file:rounded-lg file:border-0 file:bg-indigo-600 file:text-white file:text-sm"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button onClick={() => setShowUpload(false)} disabled={uploadBusy} className="px-4 py-2 text-sm text-gray-300 bg-gray-800 hover:bg-gray-700 rounded-lg disabled:opacity-50">取消</button>
              <button
                onClick={handleUploadVersion}
                disabled={uploadBusy || !uploadFile || !uploadVer.trim()}
                className="flex items-center gap-2 px-4 py-2 text-sm text-white bg-indigo-600 hover:bg-indigo-500 rounded-lg disabled:opacity-50"
              >
                {uploadBusy && <Loader2 className="w-4 h-4 animate-spin" />}
                {uploadBusy ? "上传中..." : "上传"}
              </button>
            </div>
          </div>
        </div>
      )}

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

      {activeTab === "readme" && (
        <div className="bg-gray-900 rounded-xl border border-gray-800 p-6">
          <MarkdownRenderer content={skill.content} />
        </div>
      )}

      {activeTab === "files" && files.length > 0 && (
        <div className="bg-gray-900 rounded-xl border border-gray-800 overflow-hidden">
          <div className="flex" style={{ height: "calc(100vh - 280px)", minHeight: "400px" }}>
            <div className="w-64 shrink-0 border-r border-gray-800 overflow-y-auto">
              <FileTree files={files} selectedPath={selectedPath} onSelect={handleSelectFile} />
            </div>
            <div className="flex-1 overflow-hidden">
              {fileLoading ? (
                <div className="flex items-center justify-center h-full">
                  <div className="w-6 h-6 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin" />
                </div>
              ) : selectedFile ? (
                <FileViewer path={selectedFile.path} content={selectedFile.content} language={selectedFile.language} />
              ) : (
                <div className="flex items-center justify-center h-full text-gray-600 text-sm">
                  选择文件以查看内容
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {error && skill && (
        <div className="mt-4 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
          {error}
        </div>
      )}

      {showForkDialog && org && name && (
        <ForkDialog
          sourceOrg={org}
          sourceName={name}
          onClose={() => setShowForkDialog(false)}
          onForked={(targetOrg, targetName) => {
            setShowForkDialog(false);
            navigate(`/skills/${encodeURIComponent(targetOrg)}/${encodeURIComponent(targetName)}`);
          }}
        />
      )}

      {showShareDialog && org && name && (
        <ShareDialog
          skillOrg={org}
          skillName={name}
          onClose={() => setShowShareDialog(false)}
        />
      )}
    </div>
  );
}
