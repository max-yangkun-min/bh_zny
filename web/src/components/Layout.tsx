import { useState } from "react";
import type { ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { LogOut, Moon, Sun } from "lucide-react";
import { useAuth } from "../AuthContext";
import { useTheme } from "../ThemeContext";

export default function Layout({ children }: { children: ReactNode }) {
  const { theme, toggle } = useTheme();
  const navigate = useNavigate();
  const { authEnabled, user, logout } = useAuth();
  const [logoutError, setLogoutError] = useState<string | null>(null);
  const [loggingOut, setLoggingOut] = useState(false);

  async function handleLogout() {
    setLogoutError(null);
    setLoggingOut(true);
    try {
      await logout();
      navigate("/login", { replace: true });
    } catch (err) {
      setLogoutError(err instanceof Error ? err.message : "退出登录失败，请重试");
    } finally {
      setLoggingOut(false);
    }
  }

  return (
    <div className="min-h-screen bg-gray-950 flex flex-col">
      <header className="border-b border-gray-800 bg-gray-950/80 backdrop-blur-sm sticky top-0 z-50">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between">
          <div className="flex items-center gap-6">
            <Link to="/" className="flex items-center gap-2 text-gray-50 hover:text-indigo-400 transition-colors">
              <img src={theme === "dark" ? "/logo-dark.png" : "/logo-light.png"} className="h-8" alt="Blade AI" />
            </Link>
            <nav className="hidden sm:flex items-center gap-4">
              <Link to="/" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                Skills
              </Link>
              <Link to="/tools" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                工具
              </Link>
              <Link to="/data-sources" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                数据源
              </Link>
              <Link to="/knowledge-bases" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                知识库
              </Link>
              <Link to="/agents" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                智能体
              </Link>
              <Link to="/scenarios" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                场景
              </Link>
            </nav>
          </div>
          <div className="flex items-center gap-3">
            {authEnabled && user && (
              <div className="hidden items-center gap-3 rounded-full border border-gray-800 bg-gray-900 px-3 py-1.5 sm:flex">
                {user.avatar_url ? (
                  <img
                    src={user.avatar_url}
                    alt={user.username}
                    className="h-8 w-8 rounded-full object-cover"
                  />
                ) : (
                  <div className="flex h-8 w-8 items-center justify-center rounded-full bg-indigo-500/20 text-sm font-semibold text-indigo-300">
                    {user.username.slice(0, 1).toUpperCase()}
                  </div>
                )}
                <div className="min-w-0">
                  <p className="max-w-36 truncate text-sm font-medium text-gray-100">{user.username}</p>
                  <p className="text-xs text-gray-500">已登录</p>
                </div>
                <button
                  type="button"
                  onClick={handleLogout}
                  disabled={loggingOut}
                  className="inline-flex h-8 w-8 items-center justify-center rounded-full text-gray-400 transition-colors hover:bg-gray-800 hover:text-white"
                  title="退出登录"
                >
                  <LogOut className="h-4 w-4" />
                </button>
              </div>
            )}
            <button
              onClick={toggle}
              className="p-2 rounded-lg text-gray-400 hover:text-gray-50 hover:bg-gray-800 transition-colors"
              title={theme === "dark" ? "切换到浅色模式" : "切换到深色模式"}
            >
              {theme === "dark" ? <Sun className="w-6 h-6" /> : <Moon className="w-6 h-6" />}
            </button>
          </div>
        </div>
        {logoutError && (
          <div className="border-t border-red-900/60 bg-red-950/40 px-4 py-3 text-sm text-red-200" role="alert">
            <div className="mx-auto max-w-7xl sm:px-2 lg:px-4">
              {logoutError}
            </div>
          </div>
        )}
      </header>
      <main className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 flex-1 w-full">
        {children}
      </main>
      <footer className="border-t border-gray-800 py-6 mt-auto">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 flex flex-col sm:flex-row items-center justify-between gap-4 text-sm text-gray-500">
          <span>&copy; {new Date().getFullYear()} Blade AI</span>
          <div className="flex items-center gap-4">
            <a
              href="http://www.bladeai.com.cn/"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-gray-300 transition-colors"
            >
              BladeAI
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}
