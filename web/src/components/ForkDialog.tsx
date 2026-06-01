import { useState } from "react";
import { Loader2, X } from "lucide-react";
import { forkSkill } from "../api/client";

interface Props {
  sourceOrg: string;
  sourceName: string;
  onClose: () => void;
  onForked: (targetOrg: string, targetName: string) => void;
}

/**
 * Fork 到当前用户的 Gitea personal namespace。Gitea fork API 不支持改名，
 * 所以新 repo 一定和源同名；如果用户空间里已有同名 repo 后端会 409，
 * 此时让用户先去 Gitea 重命名旧的。
 */
export default function ForkDialog({ sourceOrg, sourceName, onClose, onForked }: Props) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async () => {
    setSaving(true);
    setError(null);
    try {
      const res = await forkSkill(sourceOrg, sourceName);
      onForked(res.org, res.name);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Fork 失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
      <div className="bg-gray-900 border border-gray-700 rounded-xl w-full max-w-md p-6 shadow-xl">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold text-gray-50">Fork 到我的空间</h2>
          <button
            onClick={onClose}
            className="p-1 text-gray-400 hover:text-gray-200 transition-colors"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="space-y-4">
          <div className="text-sm text-gray-300">
            源：<span className="font-mono">{sourceOrg}/{sourceName}</span>
          </div>
          <div className="text-xs text-gray-500">
            将在你的个人空间下创建同名 skill，并自动维护与源的 fork 关系。
            如果同名 skill 已存在，请先重命名或删除原来的。
          </div>

          {error && (
            <div className="p-2 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
              {error}
            </div>
          )}

          <div className="flex justify-end gap-2">
            <button
              onClick={onClose}
              disabled={saving}
              className="px-4 py-2 text-sm text-gray-300 bg-gray-800 hover:bg-gray-700 rounded-lg transition-colors disabled:opacity-50"
            >
              取消
            </button>
            <button
              onClick={handleSubmit}
              disabled={saving}
              className="flex items-center gap-2 px-4 py-2 text-sm text-white bg-indigo-600 hover:bg-indigo-500 rounded-lg transition-colors disabled:opacity-50"
            >
              {saving && <Loader2 className="w-4 h-4 animate-spin" />}
              {saving ? "Fork 中..." : "Fork"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
