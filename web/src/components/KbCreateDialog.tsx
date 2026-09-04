import { useState } from "react";
import { Loader2, X } from "lucide-react";
import { createKb } from "../api/kbClient";

interface Props {
  onClose: () => void;
  onCreated: (id: number) => void;
}

/** 新建知识库弹窗。建完直接进详情页传文档。 */
export default function KbCreateDialog({ onClose, onCreated }: Props) {
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canSubmit = name.trim().length > 0;

  const handleSubmit = async () => {
    if (!canSubmit || saving) return;
    setSaving(true);
    setError(null);
    try {
      const kb = await createKb({ name: name.trim(), description: desc.trim() });
      onCreated(kb.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建失败");
      setSaving(false);
    }
  };

  // 创建中不许关：关了请求照样完成、回调照样跳转，用户会被莫名带走
  const close = () => {
    if (!saving) onClose();
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60" onClick={close}>
      <div className="w-full max-w-md rounded-xl border border-gray-700 bg-gray-900 p-6 shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-semibold text-gray-50">新建知识库</h2>
          <button type="button" onClick={close} disabled={saving} className="p-1 text-gray-400 transition-colors hover:text-gray-200 disabled:opacity-50">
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
                // 中文输入法选词的回车也会到这里，正在组字时不能当提交（229 是老浏览器的组字 keyCode）
                if (e.key === "Enter" && !e.nativeEvent.isComposing && e.keyCode !== 229) void handleSubmit();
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

          {error && <div className="rounded-lg border border-red-500/20 bg-red-500/10 p-2 text-sm text-red-400">{error}</div>}

          <div className="flex justify-end gap-2">
            <button type="button" onClick={close} disabled={saving} className="rounded-lg bg-gray-800 px-4 py-2 text-sm text-gray-300 transition-colors hover:bg-gray-700 disabled:opacity-50">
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
