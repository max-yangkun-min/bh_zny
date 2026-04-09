import { useEffect, useMemo } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ArrowRight, KeyRound, ShieldCheck } from "lucide-react";
import { useAuth } from "../AuthContext";
import { buildAuthorizeUrl } from "../api/authClient";

const providerLabels: Record<string, string> = {
  feishu: "使用飞书登录",
  "blade-agent": "使用 Blade Agent 登录",
};

export default function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { authEnabled, initialized, loading, providers, token, user, hasLegacyAccess } = useAuth();

  const next = useMemo(() => {
    const searchParams = new URLSearchParams(location.search);
    return searchParams.get("next") || "/";
  }, [location.search]);

  useEffect(() => {
    if (!initialized || loading) return;
    if ((token && user) || (!authEnabled && hasLegacyAccess)) {
      navigate(next, { replace: true });
      return;
    }
    if (!authEnabled) {
      navigate("/", { replace: true });
    }
  }, [authEnabled, hasLegacyAccess, initialized, loading, navigate, next, token, user]);

  function handleLogin(provider: string) {
    const callbackUrl = new URL(`${window.location.origin}/auth/callback/${provider}`);
    if (next && next !== "/") {
      callbackUrl.searchParams.set("next", next);
    }
    window.location.assign(buildAuthorizeUrl(provider, callbackUrl.toString()));
  }

  return (
    <div className="min-h-screen bg-gray-950 px-6 py-12">
      <div className="mx-auto flex max-w-5xl flex-col gap-8 lg:flex-row">
        <section className="flex-1 rounded-[2rem] border border-gray-800 bg-gradient-to-br from-gray-950 via-gray-900 to-indigo-950/40 p-10">
          <div className="inline-flex items-center gap-2 rounded-full border border-indigo-500/20 bg-indigo-500/10 px-3 py-1 text-sm text-indigo-300">
            <ShieldCheck className="h-4 w-4" />
            <span>OAuth Consumer</span>
          </div>
          <h1 className="mt-6 text-4xl font-black tracking-tight text-gray-50">
            登录 Skill Registry
          </h1>
          <p className="mt-4 max-w-xl text-base leading-7 text-gray-400">
            通过统一身份接入 Skill Registry。当前支持直接走飞书 OAuth，
            也支持通过 Blade Agent 作为 OAuth Provider 复用已有用户体系。
          </p>
          <div className="mt-8 grid gap-4 sm:grid-cols-2">
            <div className="rounded-2xl border border-gray-800 bg-black/20 p-5">
              <p className="text-sm font-medium text-gray-200">身份字段</p>
              <p className="mt-2 text-sm text-gray-500">
                登录成功后会同步本地用户、头像和可选的 <code>union_id</code>。
              </p>
            </div>
            <div className="rounded-2xl border border-gray-800 bg-black/20 p-5">
              <p className="text-sm font-medium text-gray-200">兼容旧流程</p>
              <p className="mt-2 text-sm text-gray-500">
                未启用 OAuth 时，系统仍保持现有 API Key 模式，不强制登录。
              </p>
            </div>
          </div>
        </section>

        <section className="w-full max-w-xl rounded-[2rem] border border-gray-800 bg-gray-900 p-8">
          <div className="flex items-center gap-3">
            <div className="rounded-2xl border border-gray-800 bg-gray-950 p-3 text-indigo-300">
              <KeyRound className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-xl font-semibold text-gray-50">选择登录方式</h2>
              <p className="mt-1 text-sm text-gray-500">按钮会根据后端配置动态出现。</p>
            </div>
          </div>

          <div className="mt-8 space-y-4">
            {providers.map((provider) => (
              <button
                key={provider}
                type="button"
                onClick={() => handleLogin(provider)}
                className="flex w-full items-center justify-between rounded-2xl border border-gray-800 bg-gray-950 px-5 py-4 text-left transition-colors hover:border-indigo-500 hover:bg-gray-900"
              >
                <div>
                  <p className="text-base font-medium text-gray-100">
                    {providerLabels[provider] ?? `使用 ${provider} 登录`}
                  </p>
                  <p className="mt-1 text-sm text-gray-500">
                    通过浏览器重定向完成授权，不会在前端暴露 secret。
                  </p>
                </div>
                <ArrowRight className="h-5 w-5 text-gray-500" />
              </button>
            ))}

            {!providers.length && (
              <div className="rounded-2xl border border-amber-900 bg-amber-950/30 px-5 py-4 text-sm text-amber-200">
                当前未配置任何 OAuth provider。可以先返回首页继续使用现有兼容模式。
              </div>
            )}
          </div>

          <div className="mt-8 flex items-center justify-between border-t border-gray-800 pt-6">
            <p className="text-sm text-gray-500">
              登录成功后会回到 <code>{next}</code>
            </p>
            <Link
              to="/"
              className="inline-flex items-center gap-2 rounded-xl border border-gray-700 px-4 py-2 text-sm text-gray-300 transition-colors hover:border-gray-600 hover:text-white"
            >
              返回首页
            </Link>
          </div>
        </section>
      </div>
    </div>
  );
}
