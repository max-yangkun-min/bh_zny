import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { NavLink, useNavigate, useSearchParams } from "react-router-dom";
import { Bot, BookOpen, Database, DatabaseBackup, Factory, HardDrive, LayoutDashboard, LayoutGrid, LogOut, Menu, Moon, PieChart, Settings2, Store, Sun, Wrench, X, Puzzle, Webhook } from "lucide-react";
import { useAuth } from "../AuthContext";
import { useRuntime } from "../RuntimeContext";
import { useTheme } from "../ThemeContext";
import OrgManageDialog from "./OrgManageDialog";
import MigrationDialog from "./MigrationDialog";
import { useConfig } from "../config/ConfigContext";
import { fetchSkillAdminRoles } from "../api/client";
import type { SkillAdminRoles } from "../api/types";

const NAV: {
  to: string;
  label: string;
  icon: typeof LayoutDashboard;
  end?: boolean;
  beta?: boolean;
}[] = [
  { to: "/", label: "首页", icon: LayoutDashboard, end: true },
  { to: "/skills", label: "Skill 商店", icon: Store },
  { to: "/solutions", label: "解决方案", icon: LayoutGrid },
  { to: "/data-sources", label: "数据源", icon: Database },
  { to: "/software-factory", label: "软件工厂", icon: Factory },
  { to: "/plugins", label: "插件", icon: Puzzle },
  { to: "/hooks", label: "Hook", icon: Webhook },
  { to: "/tools", label: "工具", icon: Wrench },
  { to: "/kb", label: "知识库", icon: BookOpen },
  { to: "/agents", label: "智能体", icon: Bot, beta: true },
];

// beta 徽标：贴着菜单项右上角
const BetaBadge = () => (
  <span className="ml-auto self-start rounded-full border border-amber-500/40 bg-amber-500/10 px-1.5 text-[10px] leading-4 font-medium text-amber-400 light:border-amber-400/50 light:bg-amber-50 light:text-amber-600">
    Beta
  </span>
);

export default function Layout({ children }: { children: ReactNode }) {
  const [searchParams] = useSearchParams();
  const embedRequested = searchParams.get("embed") === "1";
  // Keep the iframe layout when a client-side link omits the entry parameter.
  const [embeddedEntry] = useState(() => embedRequested && window.self !== window.top);
  if (embeddedEntry || embedRequested) {
    return (
      <main className="min-h-screen w-full bg-gray-950 px-4 sm:px-6 lg:px-8 py-8">
        {children}
      </main>
    );
  }

  return <StandardLayout>{children}</StandardLayout>;
}

function StandardLayout({ children }: { children: ReactNode }) {
  const { theme, toggle } = useTheme();
  const { branding } = useConfig();
  const navigate = useNavigate();
  const { authEnabled, user, logout } = useAuth();
  const { isLocal, legacyMigrationEnabled, appVersion } = useRuntime();
  // 软件工厂只在 gitea 模式挂载后端路由；本地模式隐藏入口，避免点进去打到未挂载的
  // /api/software-factory 落到 404 空视图。
  const navItems = isLocal ? NAV.filter((n) => n.to !== "/software-factory") : NAV;
  const [logoutError, setLogoutError] = useState<string | null>(null);
  const [loggingOut, setLoggingOut] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [showOrgManage, setShowOrgManage] = useState(false);
  const [showMigration, setShowMigration] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement | null>(null);
  // 侧栏「Skill 管理」：组织管理员 / 渠道管理员才有。拿不到就不亮，不影响别的
  // ponytail: 只在登录后取一次，处理完待处理红点要刷新页面才消失；要即时就在管理页里回写
  const [skillAdmin, setSkillAdmin] = useState<SkillAdminRoles | null>(null);
  useEffect(() => {
    if (!user || isLocal) return;
    fetchSkillAdminRoles().then(setSkillAdmin).catch(() => setSkillAdmin(null));
  }, [user, isLocal]);
  const showSkillAdmin = !!skillAdmin && (skillAdmin.org_admin || skillAdmin.pool_curator);
  const displayName = user?.display_name?.trim() || user?.username?.trim() || "未登录";
  const brandName = branding.name || "Blade Hub";
  const brandSubtitle = branding.subtitle || "能力中心";
  const logoUrl = branding.logoUrl || (theme === "dark" ? "/logo-dark.png" : "/logo-light.png");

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

  const navBase =
    "flex items-center gap-2.5 rounded-[10px] px-2.5 py-3 text-sm transition-colors";
  const navInactive =
    "text-gray-300 hover:bg-gray-800/60";
  const navActive =
    "bg-primary/10 text-primary font-semibold light:bg-primary/10 light:text-primary";

  return (
    <div className="min-h-screen flex bg-gray-950">
      {/* 左侧边栏 */}
      <aside className="hidden sm:flex w-60 shrink-0 flex-col border-r border-gray-800 bg-gray-900 light:bg-white sticky top-0 h-screen">
        {/* Logo */}
        <div className="flex items-center gap-2.5 px-[18px] py-4">
          <img
            src={logoUrl}
            className="h-9 w-9 object-contain"
            alt={brandName}
            onError={(event) => {
              event.currentTarget.onerror = null;
              event.currentTarget.src = theme === "dark" ? "/logo-dark.png" : "/logo-light.png";
            }}
          />
          <div className="flex flex-col gap-px leading-tight">
            <span className="text-[10px] font-semibold text-blue-500">{brandName}</span>
            <div className="flex items-center gap-1.5">
              <span className="text-[13px] font-bold text-gray-50">{brandSubtitle}</span>
              {appVersion && (
                <span className="font-mono text-[10px] text-gray-500">v{appVersion}</span>
              )}
            </div>
          </div>
        </div>

        {/* Nav（可滚动，挤不下底部控件时不会被裁切） */}
        <nav className="flex-1 overflow-y-auto flex flex-col gap-0.5 px-2 py-2.5">
          {navItems.map(({ to, label, icon: Icon, end, beta }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className={({ isActive }) => `${navBase} ${isActive ? navActive : navInactive}`}
            >
              <Icon className="w-[17px] h-[17px] shrink-0" />
              <span>{label}</span>
              {beta ? <BetaBadge /> : null}
            </NavLink>
          ))}

          {/* 管理分组：Skill 管理（组织 / 渠道管理员）+ 全局看板（平台管理员） */}
          {(user?.is_admin || showSkillAdmin) && (
            <div className="mt-3 mb-1 px-3 text-[11px] font-medium uppercase tracking-wide text-gray-500">
              管理
            </div>
          )}
          {showSkillAdmin && (
            <NavLink
              to="/skill-admin"
              className={({ isActive }) => `${navBase} ${isActive ? navActive : navInactive}`}
            >
              <Settings2 className="w-[17px] h-[17px] shrink-0" />
              <span className="flex-1">Skill 管理</span>
              {skillAdmin.pending > 0 && (
                <span className="h-2 w-2 rounded-full bg-red-500" title={`${skillAdmin.pending} 个待处理`} aria-label={`${skillAdmin.pending} 个待处理`} />
              )}
            </NavLink>
          )}
          {user?.is_admin && (
            <>
              <NavLink
                to="/global-dashboard"
                className={({ isActive }) => `${navBase} ${isActive ? navActive : navInactive}`}
              >
                <PieChart className="w-[17px] h-[17px] shrink-0" />
                <span className="flex-1">全局看板</span>
                <span className="rounded bg-primary/15 px-1.5 py-0.5 text-[10px] font-medium text-primary-soft light:text-primary-strong">
                  管理员
                </span>
              </NavLink>
            </>
          )}
        </nav>

        {/* 底部：本地模式徽章 + 用户 + 主题 */}
        <div className="border-t border-gray-800 p-3.5 flex flex-col gap-3">
          {isLocal && (
            <span
              className="inline-flex items-center gap-1 self-start rounded-full bg-purple-500/20 px-2.5 py-1 text-xs font-medium text-purple-300 border border-purple-500/30 light:bg-purple-100 light:text-purple-700 light:border-purple-300"
              title="未配置 Gitea，数据从本地目录读"
            >
              <HardDrive className="w-3 h-3" />
              本地模式
            </span>
          )}
          <div className="flex items-center gap-2">
            {authEnabled && user ? (
              <div className="relative flex-1 min-w-0" ref={menuRef}>
                <button
                  type="button"
                  onClick={() => setMenuOpen((v) => !v)}
                  className="flex w-full items-center gap-2.5 rounded-lg px-1.5 py-1.5 hover:bg-gray-800/60 transition-colors"
                  aria-haspopup="menu"
                  aria-expanded={menuOpen}
                >
                  {user.avatar_url ? (
                    <img src={user.avatar_url} alt={displayName} className="h-8 w-8 rounded-full object-cover" />
                  ) : (
                    <div className="flex h-8 w-8 items-center justify-center rounded-full bg-primary/20 text-sm font-semibold text-primary-soft light:text-primary-strong">
                      {displayName.slice(0, 1).toUpperCase()}
                    </div>
                  )}
                  <span className="min-w-0 flex-1 truncate text-left text-sm font-medium text-gray-100">
                    {displayName}
                  </span>
                </button>
                {menuOpen && (
                  <div
                    role="menu"
                    className="absolute bottom-full left-0 mb-2 min-w-[12rem] rounded-lg border border-gray-800 bg-gray-900 light:bg-white shadow-lg py-1 z-50"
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
            ) : (
              <div className="flex-1" />
            )}
            <button
              onClick={toggle}
              className="p-2 rounded-lg text-gray-400 hover:text-gray-50 hover:bg-gray-800 transition-colors shrink-0"
              title={theme === "dark" ? "切换到浅色模式" : "切换到深色模式"}
            >
              {theme === "dark" ? <Sun className="w-5 h-5" /> : <Moon className="w-5 h-5" />}
            </button>
          </div>
        </div>
      </aside>

      {/* 右侧主区 */}
      <div className="flex-1 min-w-0 flex flex-col">
        {/* 移动端顶栏 + 抽屉（侧边栏在 <640px 隐藏，靠这个保留导航/主题/退出） */}
        <div className="sm:hidden sticky top-0 z-40 flex items-center justify-between h-14 px-4 border-b border-gray-800 bg-gray-900 light:bg-white">
          <div className="flex items-center gap-2">
            <img
              src={logoUrl}
              className="h-7"
              alt={brandName}
              onError={(event) => {
                event.currentTarget.onerror = null;
                event.currentTarget.src = theme === "dark" ? "/logo-dark.png" : "/logo-light.png";
              }}
            />
            <span className="text-sm font-bold text-gray-50">{brandSubtitle}</span>
          </div>
          <div className="flex items-center gap-1">
            <button onClick={toggle} className="p-2 rounded-lg text-gray-400 hover:bg-gray-800" title="切换主题">
              {theme === "dark" ? <Sun className="w-5 h-5" /> : <Moon className="w-5 h-5" />}
            </button>
            <button onClick={() => setMobileOpen((v) => !v)} className="p-2 rounded-lg text-gray-300 hover:bg-gray-800" aria-label="菜单" aria-expanded={mobileOpen}>
              {mobileOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
            </button>
          </div>
        </div>
        {mobileOpen && (
          <nav className="sm:hidden border-b border-gray-800 bg-gray-900 light:bg-white px-2 py-2 flex flex-col gap-0.5">
            {navItems.map(({ to, label, icon: Icon, end, beta }) => (
              <NavLink
                key={to}
                to={to}
                end={end}
                onClick={() => setMobileOpen(false)}
                className={({ isActive }) => `${navBase} ${isActive ? navActive : navInactive}`}
              >
                <Icon className="w-[17px] h-[17px] shrink-0" />
                <span>{label}</span>
                {beta ? <BetaBadge /> : null}
              </NavLink>
            ))}
            {showSkillAdmin && (
              <NavLink
                to="/skill-admin"
                onClick={() => setMobileOpen(false)}
                className={({ isActive }) => `${navBase} ${isActive ? navActive : navInactive}`}
              >
                <Settings2 className="w-[17px] h-[17px] shrink-0" />
                <span>Skill 管理</span>
              </NavLink>
            )}
            {authEnabled && user && (
              <button
                type="button"
                onClick={handleLogout}
                disabled={loggingOut}
                className={`${navBase} ${navInactive} disabled:opacity-50`}
              >
                <LogOut className="w-[17px] h-[17px] shrink-0" />
                <span>退出登录</span>
              </button>
            )}
          </nav>
        )}
        {logoutError && (
          <div className="border-b border-red-900/60 bg-red-950/40 px-6 py-3 text-sm text-red-200 light:border-red-200 light:bg-red-50 light:text-red-700" role="alert">
            {logoutError}
          </div>
        )}
        <main className="flex-1 w-full max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8">{children}</main>
      </div>

      {showOrgManage && <OrgManageDialog onClose={() => setShowOrgManage(false)} />}
      {showMigration && <MigrationDialog onClose={() => setShowMigration(false)} />}
    </div>
  );
}
