import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

export interface PromptOptions {
  title: string;
  placeholder?: string;
  hint?: string;
  confirmText?: string;
  danger?: boolean;
}

/**
 * 应用内的 prompt（替代 window.prompt）：`prompt(opts)` 返回 Promise<string | null>，
 * 取消 / Esc 是 null，确认是文本（可以是空串）。把 `dialog` 渲染进组件树即可。
 */
export function usePrompt() {
  const [state, setState] = useState<{ opts: PromptOptions; resolve: (v: string | null) => void } | null>(null);
  const [value, setValue] = useState("");
  // 原生 <dialog>.showModal()：浏览器负责焦点圈定、背景 inert、Esc 关闭，不用自己写焦点陷阱
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (state && ref.current && !ref.current.open) ref.current.showModal();
  }, [state]);

  const opener = useRef<HTMLElement | null>(null);
  const prompt = useCallback((opts: PromptOptions) => {
    setValue("");
    opener.current = document.activeElement as HTMLElement | null; // 关掉后焦点回到打开它的按钮
    return new Promise<string | null>((resolve) => setState({ opts, resolve }));
  }, []);

  const finish = useCallback((v: string | null) => {
    // 先 close() 再卸载：直接移除一个打开着的 dialog 不会走它的关闭聚焦流程，焦点会掉到 body
    if (ref.current?.open) ref.current.close();
    setState((s) => {
      s?.resolve(v);
      return null;
    });
    opener.current?.focus();
  }, []);

  const dialog = state
    ? createPortal(
        <dialog
          ref={ref}
          onCancel={(e) => {
            e.preventDefault();
            finish(null);
          }}
          aria-labelledby="kb-prompt-title"
          className="z-[60] w-full max-w-md rounded-xl border border-gray-700 bg-gray-900 p-0 text-gray-200 shadow-xl backdrop:bg-black/60"
        >
          <div className="p-6">
            <h3 id="kb-prompt-title" className="mb-3 text-base font-semibold text-gray-50">{state.opts.title}</h3>
            <textarea
              autoFocus
              value={value}
              onChange={(e) => setValue(e.target.value)}
              placeholder={state.opts.placeholder}
              rows={3}
              maxLength={1000}
              className="w-full resize-none rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500"
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) finish(value.trim());
              }}
            />
            {state.opts.hint && <p className="mt-1 text-xs text-gray-500">{state.opts.hint}</p>}
            <div className="mt-4 flex justify-end gap-2">
              <button type="button" onClick={() => finish(null)} className="rounded-lg bg-gray-800 px-4 py-2 text-sm text-gray-300 hover:bg-gray-700">
                取消
              </button>
              <button
                type="button"
                onClick={() => finish(value.trim())}
                className={`rounded-lg px-4 py-2 text-sm text-white ${state.opts.danger ? "bg-red-600 hover:bg-red-500" : "bg-blue-600 hover:bg-blue-500"}`}
              >
                {state.opts.confirmText ?? "确定"}
              </button>
            </div>
          </div>
        </dialog>,
        document.body,
      )
    : null;

  return { prompt, dialog };
}
