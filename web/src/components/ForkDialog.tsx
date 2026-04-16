import { useState } from "react";
import { Loader2, X } from "lucide-react";
import { forkSkill } from "../api/client";

interface Props {
  sourceOrg: string;
  sourceName: string;
  onClose: () => void;
  onForked: (targetOrg: string, targetName: string) => void;
}

// Matches backend `_SAFE_NAME_RE` with re.UNICODE — uses \p{L}\p{N} so CJK
// and other non-ASCII word characters are accepted.
const NAME_RE = /^[\p{L}\p{N}_][\p{L}\p{N}._-]*$/u;

export default function ForkDialog({ sourceOrg, sourceName, onClose, onForked }: Props) {
  const [targetName, setTargetName] = useState<string>(sourceName);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canSubmit = NAME_RE.test(targetName.trim());

  const handleSubmit = async () => {
    const name = targetName.trim();
    if (!NAME_RE.test(name)) {
      setError("名称只能包含字母、数字、下划线、点或连字符");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      // Backend ignores any target_org argument — it always lands in the
      // caller's private space. We still pass sourceOrg through for logging.
      const res = await forkSkill(sourceOrg, sourceName, name);
      onForked(res.org, res.name);
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建副本失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
      <div className="bg-gray-900 border border-gray-700 rounded-xl w-full max-w-md p-6 shadow-xl">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold text-gray-50">创建副本</h2>
          <button
            onClick={onClose}
            className="p-1 text-gray-400 hover:text-gray-200 transition-colors"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="space-y-4">
          <div className="text-xs text-gray-500">
            源：<span className="text-gray-300 font-mono">{sourceOrg}/{sourceName}</span>
            <div className="mt-1 text-gray-500">副本会保存到你的私人空间，你将自动成为拥有者。</div>
          </div>

          <div>
            <label className="block text-sm text-gray-400 mb-1">新 Skill 名称</label>
            <input
              type="text"
              value={targetName}
              onChange={(e) => setTargetName(e.target.value)}
              autoFocus
              className="w-full px-3 py-2 bg-gray-800 border border-gray-700 text-gray-200 text-sm rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
              onKeyDown={(e) => {
                if (e.key === "Enter" && canSubmit && !saving) handleSubmit();
              }}
            />
            <p className="mt-1 text-xs text-gray-500">
              只能包含字母、数字、下划线、点或连字符。
            </p>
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
              disabled={saving || !canSubmit}
              className="flex items-center gap-2 px-4 py-2 text-sm text-white bg-indigo-600 hover:bg-indigo-500 rounded-lg transition-colors disabled:opacity-50"
            >
              {saving && <Loader2 className="w-4 h-4 animate-spin" />}
              {saving ? "创建中..." : "创建副本"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
