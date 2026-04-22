import { Navigate, Outlet, useLocation } from "react-router-dom";
import { useEffect } from "react";
import { useAuth } from "../AuthContext";

function LoadingState() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-gray-950 px-6">
      <div className="w-full max-w-md rounded-3xl border border-gray-800 bg-gray-900 p-8 text-center">
        <div className="mx-auto mb-4 h-10 w-10 animate-spin rounded-full border-2 border-indigo-400 border-t-transparent" />
        <p className="text-sm text-gray-400">正在校验登录状态...</p>
      </div>
    </div>
  );
}

export default function AuthGuard() {
  const location = useLocation();
  const { authEnabled, initialized, loading, refreshSession, user } = useAuth();

  // 只在路由切换时 silent refresh session，避免 user 进 deps 触发
  // refresh → setUser（新对象） → effect 重跑 → 死循环。
  // 其他条件（authEnabled / initialized / loading / user）在函数体内现读一次即可。
  // biome-ignore lint/correctness/useExhaustiveDependencies: intentional narrow deps
  useEffect(() => {
    if (!authEnabled || !initialized || loading || !user) {
      return;
    }
    void refreshSession({ silent: true });
  }, [location.pathname]);

  if (!initialized || loading) {
    return <LoadingState />;
  }

  if (!authEnabled) {
    return <Outlet />;
  }

  if (user) {
    return <Outlet />;
  }

  const next = `${location.pathname}${location.search}${location.hash}`;
  return <Navigate to={`/login?next=${encodeURIComponent(next)}`} replace />;
}
