import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "../AuthContext";

// 页面数据获取的唯一机制(设计文档 §2.8):
// - key 里带当前用户 id:切换账号后旧数据不可见,也不会被迟到响应回填
// - 每次 load 带 generation,只有最新一次的结果落地
// - 保留 last-good:重新验证失败时不把已有数据清成空
// 不引第三方库——需求只有这三条。

interface State<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
}

export function useScopedQuery<T>(key: string, fetcher: () => Promise<T>, deps: unknown[] = []) {
  const { user } = useAuth();
  const scope = `${user?.id ?? "anonymous"}:${key}`;
  const [state, setState] = useState<State<T>>({ data: null, error: null, loading: true });
  const gen = useRef(0);
  const scopeRef = useRef(scope);

  const load = useCallback(() => {
    const myGen = ++gen.current;
    const myScope = scope;
    setState((s) => ({ ...s, loading: true, error: null }));
    fetcher().then(
      (data) => {
        if (myGen !== gen.current || scopeRef.current !== myScope) return;
        setState({ data, error: null, loading: false });
      },
      (err) => {
        if (myGen !== gen.current || scopeRef.current !== myScope) return;
        setState((s) => ({ data: s.data, error: err instanceof Error ? err.message : String(err), loading: false }));
      },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope, ...deps]);

  useEffect(() => {
    if (scopeRef.current !== scope) {
      scopeRef.current = scope;
      setState({ data: null, error: null, loading: true });
    }
    load();
  }, [scope, load]);

  // 账号在组件挂载期间变化时,effect 里的清空要到下一拍才跑——这一帧绝不能把
  // 上一个账号的数据画出去,渲染期就按空态返回。
  if (scopeRef.current !== scope) {
    return { data: null, error: null, loading: true, reload: load };
  }
  return { ...state, reload: load };
}
