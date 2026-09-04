import { useState } from "react";
import { Loader2, X } from "lucide-react";
import { createKb, publishKb } from "../api/kbClient";

interface Props {
  onClose: () => void;
  onCreated: (id: number) => void;
}

/** 新建知识库弹窗。建完直接进详情页传文档。 */
export default function KbCreateDialog({ onClose, onCreated }: Props) {
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [publish, setPublish] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canSubmit = name.trim().length > 0;

  const handleSubmit = async () => {
    if (!canSubmit || saving) return;
    setSaving(true);
    setError(null);
    try {
      const kb = await createKb({ name: name.trim(), description: desc.trim() });
      if (publish) {
        try {
          await publishKb(kb.id);
        } catch {
          // 申请失败不挡创建：详情页还能再申请
        }
      }
      onCreated(kb.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建失败");
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60" onClick={onClose}>
      <div className="w-full max-w-md rounded-xl border border-gray-700 bg-gray-900 p-6 shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-semibold text-gray-50">新建知识库</h2>
          <button type="button" onClick={onClose} className="p-1 text-gray-400 transition-colors hover:text-gray-200">
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="space-y-4">
          <div>
            <label className="mb-1 block text-sm text-gray-400">名称</label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如：季度报告库"
              maxLength={100}
              autoFocus
              className="w-full rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500"
              onKeyDown={(e) => {
                if (e.key === "Enter") void handleSubmit();
              }}
            />
            <p className="mt-1 text-xs text-gray-500">在智能助手里 @ 这个名字就能检索它。</p>
          </div>

          <div>
            <label className="mb-1 block text-sm text-gray-400">描述（可选）</label>
            <textarea
              value={desc}
              onChange={(e) => setDesc(e.target.value)}
              placeholder="这个库里放什么、给谁用。上架到市场后别人靠它判断要不要安装。"
              maxLength={2000}
              rows={3}
              className="w-full resize-none rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
          </div>

          <label className="flex items-start gap-2 text-sm text-gray-300">
            <input type="checkbox" checked={publish} onChange={(e) => setPublish(e.target.checked)} className="mt-0.5" />
            <span>
              创建后申请上架到市场
              <span className="block text-xs text-gray-500">管理员审核通过后所有人可见、可安装。不勾也能之后在详情页申请。</span>
            </span>
          </label>

          {error && <div className="rounded-lg border border-red-500/20 bg-red-500/10 p-2 text-sm text-red-400">{error}</div>}

          <div className="flex justify-end gap-2">
            <button type="button" onClick={onClose} disabled={saving} className="rounded-lg bg-gray-800 px-4 py-2 text-sm text-gray-300 transition-colors hover:bg-gray-700 disabled:opacity-50">
              取消
            </button>
            <button type="button" onClick={() => void handleSubmit()} disabled={saving || !canSubmit} className="flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm text-white transition-colors hover:bg-blue-500 disabled:opacity-50">
              {saving && <Loader2 className="h-4 w-4 animate-spin" />}
              {saving ? "创建中…" : "创建并上传文档"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
