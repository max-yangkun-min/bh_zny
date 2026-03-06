import { useEffect, useState } from "react";
import { useParams, Link } from "react-router-dom";
import { Download, ChevronRight, FileText, FolderTree, PackageOpen, Tag, GitBranch } from "lucide-react";
import { fetchSkillDetail, fetchSkillFiles, fetchFileContent, fetchVersions, fetchSkillVersion } from "../api/client";
import type { SkillDetail, FileEntry, FileContentResponse, VersionInfo } from "../api/types";
import MarkdownRenderer from "../components/MarkdownRenderer";
import FileTree from "../components/FileTree";
import FileViewer from "../components/FileViewer";

type Tab = "readme" | "files";

export default function SkillDetailPage() {
  const { org, name } = useParams<{ org: string; name: string }>();
  const [skill, setSkill] = useState<SkillDetail | null>(null);
  const [files, setFiles] = useState<FileEntry[]>([]);
  const [selectedFile, setSelectedFile] = useState<FileContentResponse | null>(null);
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [fileLoading, setFileLoading] = useState(false);
  const [activeTab, setActiveTab] = useState<Tab>("readme");
  const [versions, setVersions] = useState<VersionInfo[]>([]);
  const [releaseVersion, setReleaseVersion] = useState<string | null>(null);
  const [latestVersion, setLatestVersion] = useState<string | null>(null);
  const [selectedVersion, setSelectedVersion] = useState<string | null>(null);

  useEffect(() => {
    if (!org || !name) return;
    setLoading(true);
    setError(null);
    Promise.all([
      fetchSkillDetail(org, name),
      fetchSkillFiles(org, name),
      fetchVersions(org, name).catch(() => ({ versions: [], latest: null, release: null })),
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
  }, [org, name]);

  const handleVersionChange = (version: string) => {
    if (!org || !name || version === selectedVersion) return;
    setSelectedVersion(version);
    setLoading(true);
    setSelectedFile(null);
    setSelectedPath(null);
    fetchSkillVersion(org, name, version)
      .then((detail) => {
        setSkill(detail);
        // Refresh files for the selected version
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
            Back to home
          </Link>
          <button
            onClick={() => window.location.reload()}
            className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm rounded-lg transition-colors"
          >
            Retry
          </button>
        </div>
      </div>
    );
  }

  if (!skill) {
    return (
      <div className="text-center py-16">
        <div className="inline-flex items-center justify-center w-16 h-16 rounded-full bg-gray-800 mb-4">
          <PackageOpen className="w-8 h-8 text-gray-500" />
        </div>
        <p className="text-gray-400 mb-4">Skill not found</p>
        <Link
          to="/"
          className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm rounded-lg transition-colors"
        >
          Back to home
        </Link>
      </div>
    );
  }

  return (
    <div>
      {/* Breadcrumb */}
      <nav className="flex items-center gap-1 text-sm text-gray-400 mb-4">
        <Link to="/" className="hover:text-gray-50 transition-colors">Skills</Link>
        <ChevronRight className="w-3.5 h-3.5" />
        <span className="text-gray-500">{org}</span>
        <ChevronRight className="w-3.5 h-3.5" />
        <span className="text-gray-50">{name}</span>
      </nav>

      {/* Header */}
      <div className="flex items-center justify-between mb-6">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-xs font-medium px-2 py-0.5 rounded-full bg-indigo-500/20 text-indigo-300">
              {org}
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
                release
              </span>
            )}
            {selectedVersion && latestVersion === selectedVersion && selectedVersion !== releaseVersion && (
              <span className="flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full bg-yellow-500/20 text-yellow-300">
                latest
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
                  {v.version === releaseVersion ? " (release)" : ""}
                  {v.version === latestVersion && v.version !== releaseVersion ? " (latest)" : ""}
                </option>
              ))}
            </select>
          )}
          <a
            href={`/skills/${org}/${name}/download`}
            className="flex items-center gap-2 px-4 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm rounded-lg transition-colors"
          >
            <Download className="w-4 h-4" />
            Download
          </a>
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
            Files
            <span className="text-xs text-gray-500 bg-gray-800 px-1.5 py-0.5 rounded-full">{files.length}</span>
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
          <div className="flex" style={{ height: "calc(100vh - 280px)", minHeight: "400px" }}>
            <div className="w-64 shrink-0 border-r border-gray-800 overflow-y-auto">
              <FileTree
                files={files}
                selectedPath={selectedPath}
                onSelect={handleSelectFile}
              />
            </div>
            <div className="flex-1 overflow-hidden">
              {fileLoading ? (
                <div className="flex items-center justify-center h-full">
                  <div className="w-6 h-6 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin" />
                </div>
              ) : selectedFile ? (
                <FileViewer
                  path={selectedFile.path}
                  content={selectedFile.content}
                  language={selectedFile.language}
                />
              ) : (
                <div className="flex items-center justify-center h-full text-gray-600 text-sm">
                  Select a file to view its contents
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
    </div>
  );
}
