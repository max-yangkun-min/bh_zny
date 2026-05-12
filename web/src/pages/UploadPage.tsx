import { useState, useEffect, useRef, useCallback } from "react";
import { Link } from "react-router-dom";
import { Upload, FolderOpen, Plus } from "lucide-react";
import JSZip from "jszip";
import { uploadSkillVersion, setRelease, fetchOrgs } from "../api/client";
import type { UploadResponse } from "../api/types";
import { useAuth } from "../AuthContext";
import type { OrgOption } from "../api/types";
import { orgOptionsFromResponse } from "../lib/org-display";
import OrgCreateDialog from "../components/OrgCreateDialog";
import { ORG_MUTATION_EVENT } from "../components/OrgManageDialog";

interface FileEntry {
  file: File;
  path: string;
  size: number;
}

// Recursively read all files from a FileSystemDirectoryEntry
function readAllEntries(
  dirReader: FileSystemDirectoryReader
): Promise<FileSystemEntry[]> {
  return new Promise((resolve, reject) => {
    const all: FileSystemEntry[] = [];
    const readBatch = () => {
      dirReader.readEntries((entries) => {
        if (entries.length === 0) {
          resolve(all);
        } else {
          all.push(...entries);
          readBatch();
        }
      }, reject);
    };
    readBatch();
  });
}

async function traverseEntry(
  entry: FileSystemEntry,
  basePath: string
): Promise<FileEntry[]> {
  if (entry.isFile) {
    const fileEntry = entry as FileSystemFileEntry;
    const file = await new Promise<File>((resolve, reject) =>
      fileEntry.file(resolve, reject)
    );
    return [{ file, path: basePath + entry.name, size: file.size }];
  }
  if (entry.isDirectory) {
    const dirEntry = entry as FileSystemDirectoryEntry;
    const reader = dirEntry.createReader();
    const children = await readAllEntries(reader);
    const results: FileEntry[] = [];
    for (const child of children) {
      results.push(...(await traverseEntry(child, basePath + entry.name + "/")));
    }
    return results;
  }
  return [];
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export default function UploadPage() {
  const [orgs, setOrgs] = useState<string[]>([]);
  const [orgOptions, setOrgOptions] = useState<OrgOption[]>([]);
  const [org, setOrg] = useState("");
  const [slug, setSlug] = useState("");
  const [showOrgDialog, setShowOrgDialog] = useState(false);
  const { user } = useAuth();

  const reloadOrgs = useCallback(() => {
    fetchOrgs().then((res) => {
      setOrgs(res.orgs);
      setOrgOptions(orgOptionsFromResponse(res));
      // If the currently-selected org has been deleted (e.g. from the
      // avatar-menu dialog), clear the selection so the form can't submit
      // an upload into a missing org.
      setOrg((current) => (current && !res.orgs.includes(current) ? "" : current));
      if (res.orgs.length === 1) setOrg(res.orgs[0]);
    });
  }, []);

  useEffect(() => {
    reloadOrgs();
  }, [reloadOrgs]);

  // Same ORG_MUTATION_EVENT bridge used by SkillListPage: if the user
  // creates/deletes an org from the avatar-menu dialog while sitting on
  // /upload, the select dropdown updates without a full reload.
  useEffect(() => {
    const handler = () => reloadOrgs();
    window.addEventListener(ORG_MUTATION_EVENT, handler);
    return () => window.removeEventListener(ORG_MUTATION_EVENT, handler);
  }, [reloadOrgs]);
  const [version, setVersion] = useState("1.0.0");
  const [markRelease, setMarkRelease] = useState(true);
  const [changelog, setChangelog] = useState("");

  const [fileEntries, setFileEntries] = useState<FileEntry[]>([]);
  const [dragging, setDragging] = useState(false);

  const [publishing, setPublishing] = useState(false);
  const [publishStage, setPublishStage] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<UploadResponse | null>(null);

  const inputRef = useRef<HTMLInputElement>(null);

  const canPublish =
    org.trim() !== "" &&
    slug.trim() !== "" &&
    version.trim() !== "" &&
    fileEntries.length > 0 &&
    !publishing;

  const totalSize = fileEntries.reduce((sum, f) => sum + f.size, 0);

  const handleDrop = useCallback(async (e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);
    setError(null);
    setSuccess(null);

    const items = e.dataTransfer.items;
    const entries: FileEntry[] = [];

    for (let i = 0; i < items.length; i++) {
      const entry = items[i].webkitGetAsEntry?.();
      if (entry) {
        const files = await traverseEntry(entry, "");
        // Strip the top-level folder prefix
        const topDir = entry.name + "/";
        for (const f of files) {
          entries.push({
            ...f,
            path: f.path.startsWith(topDir)
              ? f.path.slice(topDir.length)
              : f.path,
          });
        }
      }
    }

    setFileEntries(entries);
  }, []);

  const handleBrowse = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      setError(null);
      setSuccess(null);
      const files = e.target.files;
      if (!files || files.length === 0) return;

      const entries: FileEntry[] = [];
      for (let i = 0; i < files.length; i++) {
        const file = files[i];
        // webkitRelativePath includes the top-level folder
        const parts = file.webkitRelativePath.split("/");
        const relativePath = parts.slice(1).join("/");
        entries.push({ file, path: relativePath, size: file.size });
      }
      setFileEntries(entries);
    },
    []
  );

  const handlePublish = async () => {
    if (!canPublish) return;
    setPublishing(true);
    setError(null);
    setSuccess(null);

    try {
      setPublishStage("打包文件中...");
      const zip = new JSZip();
      for (const entry of fileEntries) {
        zip.file(entry.path, entry.file);
      }
      const blob = await zip.generateAsync({ type: "blob" });
      const zipFile = new File([blob], "skill.zip", {
        type: "application/zip",
      });

      setPublishStage("上传中...");
      const result = await uploadSkillVersion(
        org.trim(),
        slug.trim(),
        version.trim(),
        zipFile,
        changelog.trim()
      );

      if (markRelease) {
        setPublishStage("设置正式版...");
        try {
          await setRelease(org.trim(), slug.trim(), version.trim());
        } catch (releaseErr) {
          const msg = releaseErr instanceof Error ? releaseErr.message : "设置正式版失败";
          window.alert(`版本已上传成功，但设置正式版失败：${msg}`);
        }
      }

      setSuccess(result);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "上传失败");
    } finally {
      setPublishing(false);
      setPublishStage("");
    }
  };

  return (
    <div>
      <h1 className="text-2xl font-bold text-gray-50 mb-6">发布 Skill</h1>

      {error && (
        <div className="mb-6 rounded-lg bg-red-900/50 border border-red-700 px-4 py-3 text-red-200 text-sm">
          {error}
        </div>
      )}

      {success && (
        <div className="mb-6 rounded-lg bg-green-900/50 border border-green-700 px-4 py-3 text-green-200 text-sm">
          <p>{success.message}</p>
          <Link
            to={`/skills/${encodeURIComponent(org.trim())}/${encodeURIComponent(slug.trim())}`}
            className="underline text-green-300 hover:text-green-100"
          >
            查看 Skill
          </Link>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        {/* Left column - Form */}
        <div className="space-y-4">
          <div>
            <label className="block text-xs font-medium text-gray-400 uppercase tracking-wide mb-1">
              组织
            </label>
            <div className="flex gap-2">
              <select
                value={org}
                onChange={(e) => setOrg(e.target.value)}
                className="flex-1 rounded-lg bg-gray-800 border border-gray-700 px-3 py-2 text-gray-100 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:border-transparent"
              >
                {orgs.length !== 1 && <option value="">选择组织...</option>}
                {orgOptions.map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.display_name}
                  </option>
                ))}
              </select>
              {user && (
                <button
                  type="button"
                  onClick={() => setShowOrgDialog(true)}
                  title="新建组织"
                  className="flex items-center gap-1 rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-300 hover:bg-gray-700 hover:text-indigo-300 transition-colors"
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span>新建</span>
                </button>
              )}
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-gray-400 uppercase tracking-wide mb-1">
              标识符
            </label>
            <input
              type="text"
              value={slug}
              onChange={(e) => setSlug(e.target.value)}
              placeholder="my-skill"
              className="w-full rounded-lg bg-gray-800 border border-gray-700 px-3 py-2 text-gray-100 text-sm placeholder-gray-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:border-transparent"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-gray-400 uppercase tracking-wide mb-1">
              版本
            </label>
            <input
              type="text"
              value={version}
              onChange={(e) => setVersion(e.target.value)}
              placeholder="1.0.0"
              className="w-full rounded-lg bg-gray-800 border border-gray-700 px-3 py-2 text-gray-100 text-sm placeholder-gray-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:border-transparent"
            />
          </div>

          <div className="flex items-center gap-2">
            <input
              type="checkbox"
              id="markRelease"
              checked={markRelease}
              onChange={(e) => setMarkRelease(e.target.checked)}
              className="rounded bg-gray-800 border-gray-700 text-indigo-600 focus:ring-indigo-500"
            />
            <label
              htmlFor="markRelease"
              className="text-xs font-medium text-gray-400 uppercase tracking-wide"
            >
              标记为正式版
            </label>
          </div>
        </div>

        {/* Right column - Drop zone */}
        <div
          onDrop={handleDrop}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          className={`rounded-lg border-2 border-dashed p-8 flex flex-col items-center justify-center gap-3 transition-colors cursor-pointer min-h-[220px] ${
            dragging
              ? "border-indigo-500 bg-indigo-500/10"
              : "border-gray-700 bg-gray-900 hover:border-gray-600"
          }`}
          onClick={() => inputRef.current?.click()}
        >
          {fileEntries.length === 0 ? (
            <>
              <Upload className="w-8 h-8 text-gray-500" />
              <p className="text-sm text-gray-400">
                拖放文件夹到此处或{" "}
                <span className="text-indigo-400 underline">浏览</span>
              </p>
            </>
          ) : (
            <>
              <FolderOpen className="w-8 h-8 text-indigo-400" />
              <p className="text-sm text-gray-300">
                {fileEntries.length} 个文件{" "}
                &middot; {formatSize(totalSize)}
              </p>
              <p className="text-xs text-gray-500">
                再次拖放以替换
              </p>
            </>
          )}
          <input
            ref={inputRef}
            type="file"
            // @ts-expect-error webkitdirectory is non-standard but widely supported
            webkitdirectory=""
            multiple
            className="hidden"
            onChange={handleBrowse}
          />
        </div>
      </div>

      {/* Changelog - full width */}
      <div className="mt-6">
        <label className="block text-xs font-medium text-gray-400 uppercase tracking-wide mb-1">
          更新日志
        </label>
        <textarea
          value={changelog}
          onChange={(e) => setChangelog(e.target.value)}
          rows={3}
          placeholder="此版本有哪些变更..."
          className="w-full rounded-lg bg-gray-800 border border-gray-700 px-3 py-2 text-gray-100 text-sm placeholder-gray-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:border-transparent resize-y"
        />
      </div>

      {/* Publish button */}
      <div className="mt-6 flex justify-end">
        <button
          onClick={handlePublish}
          disabled={!canPublish}
          className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
        >
          {publishing && (
            <svg className="animate-spin h-4 w-4" viewBox="0 0 24 24">
              <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" fill="none" />
              <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
            </svg>
          )}
          {publishing ? publishStage : "发布 Skill"}
        </button>
      </div>

      {showOrgDialog && (
        <OrgCreateDialog
          onClose={() => setShowOrgDialog(false)}
          onCreated={(name) => {
            setShowOrgDialog(false);
            reloadOrgs();
            setOrg(name);
          }}
        />
      )}
    </div>
  );
}
