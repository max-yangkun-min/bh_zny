import { type ReactNode } from "react";
import { AlertTriangle } from "lucide-react";

export interface ConfirmOptions {
  title?: string;
  message: ReactNode;
  confirmText?: string;
  cancelText?: string;
  /** 破坏性操作:确认按钮用红色(删除/下线)。 */
  danger?: boolean;
  /** 纯提示框:只留确认按钮(如「知道了」),隐藏取消。 */
  hideCancel?: boolean;
}

/**
 * 组件化确认弹框(替代 window.confirm)。样式对齐 ForkDialog/ShareDialog 等：
 * 半透明遮罩 + 居中卡片 + 取消/确认两按钮。
 */
export default function ConfirmDialog({
  title,
  message,
  confirmText = "确认",
  cancelText = "取消",
  danger = false,
  hideCancel = false,
  onConfirm,
  onCancel,
}: ConfirmOptions & { onConfirm: () => void; onCancel: () => void }) {
  return (
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center bg-black/60"
      onClick={onCancel}
    >
      <div
        className="w-full max-w-md rounded-xl border border-gray-700 bg-gray-900 p-6 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-3 flex items-center gap-2">
          {danger && <AlertTriangle className="h-5 w-5 shrink-0 text-red-400" />}
          <h3 className="text-base font-semibold text-gray-50">{title ?? "请确认"}</h3>
        </div>
        <div className="mb-6 text-sm leading-relaxed text-gray-300">{message}</div>
        <div className="flex justify-end gap-2">
          {!hideCancel && (
            <button
              onClick={onCancel}
              className="rounded-lg bg-gray-800 px-4 py-2 text-sm text-gray-300 transition-colors hover:bg-gray-700"
            >
              {cancelText}
            </button>
          )}
          <button
            onClick={onConfirm}
            className={`rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors ${
              danger ? "bg-red-600 hover:bg-red-500" : "bg-blue-600 hover:bg-blue-500"
            }`}
          >
            {confirmText}
          </button>
        </div>
      </div>
    </div>
  );
}
