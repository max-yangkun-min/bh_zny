import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { DatabaseBackup, HardDrive, LogOut, Moon, Settings2, Sun } from "lucide-react";
import { useAuth } from "../AuthContext";
import { useRuntime } from "../RuntimeContext";
import { useTheme } from "../ThemeContext";
import OrgManageDialog from "./OrgManageDialog";
import MigrationDialog from "./MigrationDialog";

export default function Layout({ children }: { children: ReactNode }) {
  const { theme, toggle } = useTheme();
  const navigate = useNavigate();
  const { authEnabled, user, logout } = useAuth();
  const { isLocal, legacyMigrationEnabled } = useRuntime();
  const [logoutError, setLogoutError] = useState<string | null>(null);
  const [loggingOut, setLoggingOut] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [showOrgManage, setShowOrgManage] = useState(false);
  const [showMigration, setShowMigration] = useState(false);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const displayName =
    user?.display_name?.trim() || user?.username?.trim() || "未登录";

  useEffect(() => {
    if (!menuOpen) return;
    const handler = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [menuOpen]);

  async function handleLogout() {
    setMenuOpen(false);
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
                首页
              </Link>
              <Link to="/skills" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                Skills
              </Link>
              <Link to="/solutions" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                解决方案
              </Link>
              <Link to="/data-sources" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                数据源
              </Link>
              <Link to="/tools" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                工具
              </Link>
              <Link to="/knowledge-bases" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                知识库
              </Link>
              <Link to="/agents" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                Agent
              </Link>
            </nav>
          </div>
          <div className="flex items-center gap-3">
            {isLocal && (
              <span
                className="hidden sm:inline-flex items-center gap-1 rounded-full bg-purple-500/20 px-2.5 py-1 text-xs font-medium text-purple-300 border border-purple-500/30 light:bg-purple-100 light:text-purple-700 light:border-purple-300"
                title="未配置 Gitea，数据从本地目录读"
              >
                <HardDrive className="w-3 h-3" />
                本地模式
              </span>
            )}
            {authEnabled && user && (
              <div className="relative hidden sm:block" ref={menuRef}>
                <button
                  type="button"
                  onClick={() => setMenuOpen((v) => !v)}
                  className="flex items-center gap-3 rounded-full border border-gray-800 bg-gray-900 px-3 py-1.5 hover:bg-gray-800 transition-colors"
                  aria-haspopup="menu"
                  aria-expanded={menuOpen}
                >
                  {user.avatar_url ? (
                    <img
                      src={user.avatar_url}
                      alt={displayName}
                      className="h-8 w-8 rounded-full object-cover"
                    />
                  ) : (
                    <div className="flex h-8 w-8 items-center justify-center rounded-full bg-indigo-500/20 text-sm font-semibold text-indigo-300">
                      {displayName.slice(0, 1).toUpperCase()}
                    </div>
                  )}
                  <div className="min-w-0 text-left">
                    <p className="max-w-36 truncate text-sm font-medium text-gray-100">{displayName}</p>
                    <p className="text-xs text-gray-500">已登录</p>
                  </div>
                </button>
                {menuOpen && (
                  <div
                    role="menu"
                    className="absolute right-0 mt-2 min-w-[12rem] rounded-lg border border-gray-800 bg-gray-900 shadow-lg py-1 z-50"
                  >
                    {!isLocal && (
                      <button
                        type="button"
                        onClick={() => {
                          setMenuOpen(false);
                          setShowOrgManage(true);
                        }}
                        className="flex w-full items-center gap-2 px-3 py-2 text-sm text-gray-200 hover:bg-gray-800 transition-colors"
                        role="menuitem"
                      >
                        <Settings2 className="h-4 w-4" />
                        管理 Skill 组织
                      </button>
                    )}
                    {!isLocal && legacyMigrationEnabled && (
                      <button
                        type="button"
                        onClick={() => {
                          setMenuOpen(false);
                          setShowMigration(true);
                        }}
                        className="flex w-full items-center gap-2 px-3 py-2 text-sm text-gray-200 hover:bg-gray-800 transition-colors"
                        role="menuitem"
                      >
                        <DatabaseBackup className="h-4 w-4" />
                        旧版数据迁移
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={handleLogout}
                      disabled={loggingOut}
                      className="flex w-full items-center gap-2 px-3 py-2 text-sm text-gray-200 hover:bg-gray-800 transition-colors disabled:opacity-50"
                      role="menuitem"
                    >
                      <LogOut className="h-4 w-4" />
                      退出登录
                    </button>
                  </div>
                )}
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
      {showOrgManage && <OrgManageDialog onClose={() => setShowOrgManage(false)} />}
      {showMigration && <MigrationDialog onClose={() => setShowMigration(false)} />}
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
