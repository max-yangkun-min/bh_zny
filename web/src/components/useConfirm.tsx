import { useCallback, useState } from "react";
import ConfirmDialog, { type ConfirmOptions } from "./ConfirmDialog";

/**
 * 异步确认 hook：`confirm(opts)` 返回 Promise<boolean>，把 `dialog` 渲染进组件树即可。
 * 用法基本等价 window.confirm，但弹的是组件弹框：
 *   if (!(await confirm({ message: "..." }))) return;
 */
export function useConfirm() {
  const [state, setState] = useState<{
    opts: ConfirmOptions;
    resolve: (v: boolean) => void;
  } | null>(null);

  const confirm = useCallback((opts: ConfirmOptions) => {
    return new Promise<boolean>((resolve) => setState({ opts, resolve }));
  }, []);

  const finish = useCallback((v: boolean) => {
    setState((s) => {
      s?.resolve(v);
      return null;
    });
  }, []);

  const dialog = state ? (
    <ConfirmDialog
      {...state.opts}
      onConfirm={() => finish(true)}
      onCancel={() => finish(false)}
    />
  ) : null;

  return { confirm, dialog };
}
