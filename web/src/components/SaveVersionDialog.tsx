import { useState } from "react";
import { X, Loader2 } from "lucide-react";
import JSZip from "jszip";
import { uploadSkillVersion, downloadSkillZip } from "../api/client";

interface Props {
  org: string;
  name: string;
  currentVersion: string;
  modifiedFiles: Map<string, string>;
  onClose: () => void;
  onSaved: () => void;
}

export default function SaveVersionDialog({
  org,
  name,
  currentVersion,
  modifiedFiles,
  onClose,
  onSaved,
}: Props) {
  const [mode, setMode] = useState<"overwrite" | "new">("overwrite");
  const [newVersion, setNewVersion] = useState("");
  const [changelog, setChangelog] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSave = async () => {
    const version = mode === "overwrite" ? currentVersion : newVersion.trim();
    if (!version) {
      setError("请输入版本号");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      // Download current zip, apply modifications, re-upload
      // The download endpoint returns files with a single top-level dir prefix
      // (e.g. "v1/SKILL.md"). We strip the common prefix, apply edits, and repack.
      const blob = await downloadSkillZip(org, name);
      const originalZip = await JSZip.loadAsync(blob);
      const newZip = new JSZip();

      const allPaths = Object.keys(originalZip.files).filter(
        (p) => !originalZip.files[p].dir,
      );

      // Detect common single top-level directory prefix (same logic as backend upload)
      let prefix = "";
      const topDirs = new Set<string>();
      const topFiles: string[] = [];
      for (const p of allPaths) {
        const slashIdx = p.indexOf("/");
        if (slashIdx > 0) {
          topDirs.add(p.slice(0, slashIdx));
        } else {
          topFiles.push(p);
        }
      }
      if (topDirs.size === 1 && topFiles.length === 0) {
        prefix = [...topDirs][0] + "/";
      }

      // Copy all files, applying modifications where needed
      for (const path of allPaths) {
        const relativePath = prefix && path.startsWith(prefix)
          ? path.slice(prefix.length)
          : path;
        if (!relativePath) continue;

        if (modifiedFiles.has(relativePath)) {
          newZip.file(relativePath, modifiedFiles.get(relativePath)!);
        } else {
          const content = await originalZip.files[path].async("uint8array");
          newZip.file(relativePath, content);
        }
      }

      // Generate zip blob
      const zipBlob = await newZip.generateAsync({ type: "blob" });
      const zipFile = new File([zipBlob], `${name}-${version}.zip`, {
        type: "application/zip",
      });

      await uploadSkillVersion(
        org,
        name,
        version,
        zipFile,
        changelog || undefined,
        mode === "overwrite",
      );
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
      <div className="bg-gray-900 border border-gray-700 rounded-xl w-full max-w-md p-6 shadow-xl">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold text-gray-50">保存版本</h2>
          <button
            onClick={onClose}
            className="p-1 text-gray-400 hover:text-gray-200 transition-colors"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="space-y-4">
          {/* Mode selection */}
          <div className="space-y-2">
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="radio"
                name="mode"
                checked={mode === "overwrite"}
                onChange={() => setMode("overwrite")}
                className="accent-indigo-500"
              />
              <span className="text-sm text-gray-200">
                覆盖当前版本{" "}
                <span className="text-indigo-400 font-mono">
                  {currentVersion}
                </span>
              </span>
            </label>
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="radio"
                name="mode"
                checked={mode === "new"}
                onChange={() => setMode("new")}
                className="accent-indigo-500"
              />
              <span className="text-sm text-gray-200">新建版本</span>
            </label>
            {mode === "new" && (
              <input
                type="text"
                placeholder="版本号，例如 v1.1.0"
                value={newVersion}
                onChange={(e) => setNewVersion(e.target.value)}
                className="w-full px-3 py-2 bg-gray-800 border border-gray-700 text-gray-200 text-sm rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            )}
          </div>

          {/* Changelog */}
          <div>
            <label className="block text-sm text-gray-400 mb-1">
              变更说明（可选）
            </label>
            <textarea
              value={changelog}
              onChange={(e) => setChangelog(e.target.value)}
              placeholder="描述此次修改的内容..."
              rows={3}
              className="w-full px-3 py-2 bg-gray-800 border border-gray-700 text-gray-200 text-sm rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500 resize-none"
            />
          </div>

          {error && (
            <div className="p-2 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
              {error}
            </div>
          )}

          {/* Actions */}
          <div className="flex justify-end gap-2">
            <button
              onClick={onClose}
              disabled={saving}
              className="px-4 py-2 text-sm text-gray-300 bg-gray-800 hover:bg-gray-700 rounded-lg transition-colors disabled:opacity-50"
            >
              取消
            </button>
            <button
              onClick={handleSave}
              disabled={saving || (mode === "new" && !newVersion.trim())}
              className="flex items-center gap-2 px-4 py-2 text-sm text-white bg-indigo-600 hover:bg-indigo-500 rounded-lg transition-colors disabled:opacity-50"
            >
              {saving && <Loader2 className="w-4 h-4 animate-spin" />}
              {saving ? "保存中..." : "确认保存"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
