import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { AlertTriangle, LoaderCircle } from "lucide-react";
import { useAuth } from "../AuthContext";

export default function OAuthCallbackPage() {
  const navigate = useNavigate();
  const { provider } = useParams();
  const [searchParams] = useSearchParams();
  const { setToken } = useAuth();
  const [error, setError] = useState<string | null>(null);

  const token = searchParams.get("token");
  const returnedError = searchParams.get("error");
  const next = searchParams.get("next") || "/";

  const setTokenRef = useRef(setToken);
  setTokenRef.current = setToken;

  useEffect(() => {
    let cancelled = false;

    async function completeLogin() {
      if (returnedError) {
        setError(returnedError);
        return;
      }

      if (!token) {
        setError("回调缺少 token，无法完成登录。");
        return;
      }

      try {
        await setTokenRef.current(token);
        if (cancelled) return;
        navigate(next, { replace: true });
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "登录失败");
        }
      }
    }

    void completeLogin();
    return () => {
      cancelled = true;
    };
  }, [token, returnedError, next, navigate]);

  if (!error) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-gray-950 px-6">
        <div className="w-full max-w-md rounded-[2rem] border border-gray-800 bg-gray-900 p-8 text-center">
          <LoaderCircle className="mx-auto h-10 w-10 animate-spin text-indigo-400" />
          <h1 className="mt-5 text-2xl font-semibold text-gray-50">
            正在完成 {provider ?? "OAuth"} 登录
          </h1>
          <p className="mt-3 text-sm text-gray-500">
            系统正在保存 token 并拉取当前用户信息，请稍候。
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-gray-950 px-6">
      <div className="w-full max-w-md rounded-[2rem] border border-red-900 bg-gray-900 p-8 text-center">
        <AlertTriangle className="mx-auto h-10 w-10 text-red-400" />
        <h1 className="mt-5 text-2xl font-semibold text-gray-50">OAuth 登录失败</h1>
        <p className="mt-3 text-sm leading-6 text-gray-400">{error}</p>
        <Link
          to="/login"
          className="mt-6 inline-flex items-center justify-center rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-indigo-500"
        >
          返回登录页
        </Link>
      </div>
    </div>
  );
}
