import { createContext, useCallback, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { fetchAuthCapabilities, fetchMe, fetchProviders, logout as requestLogout } from "./api/authClient";
import { useRuntime } from "./RuntimeContext";
import { clearClientCache, fetchSkillAdminRoles } from "./api/client";
import type { SkillAdminRoles } from "./api/types";
import { clearSolutionCache } from "./api/solutionClient";
import { clearTemplateCache } from "./api/softwareFactory";
import {
  ApiError,
  clearLegacyAuthStorage,
  registerUnauthorizedHandler,
} from "./api/http";

type AuthUser = {
  id: string;
  username: string;
  display_name?: string | null;
  avatar_url: string | null;
};

interface RefreshSessionOptions {
  silent?: boolean;
}

interface AuthContextValue {
  user: AuthUser | null;
  providers: string[];
  authEnabled: boolean;
  platformAdmin: boolean;
  skillAdmin: SkillAdminRoles | null;
  initialized: boolean;
  loading: boolean;
  error: string | null;
  refreshProviders: () => Promise<string[]>;
  refreshSession: (options?: RefreshSessionOptions) => Promise<AuthUser | null>;
  completeLogin: () => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue>({
  user: null,
  providers: [],
  authEnabled: false,
  platformAdmin: false,
  skillAdmin: null,
  initialized: false,
  loading: false,
  error: null,
  refreshProviders: async () => [],
  refreshSession: async () => null,
  completeLogin: async () => {},
  logout: async () => {},
});

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth() {
  return useContext(AuthContext);
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const { auth_enabled: runtimeAuthEnabled, authMock, isLocal } = useRuntime();
  const [user, setUser] = useState<AuthUser | null>(null);
  const [providers, setProviders] = useState<string[]>([]);
  const [initialized, setInitialized] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [platformAdminUser, setPlatformAdminUser] = useState<AuthUser | null>(null);
  const [adminRoles, setAdminRoles] = useState<{ user: AuthUser; roles: SkillAdminRoles } | null>(null);
  const authEnabled = providers.length > 0;
  const skillAdmin = adminRoles && adminRoles.user === user ? adminRoles.roles : null;

  useEffect(() => {
    if (!user || !authEnabled || isLocal) return;
    let cancelled = false;
    fetchAuthCapabilities().then(
      ({ platform_admin }) => { if (!cancelled) setPlatformAdminUser(platform_admin ? user : null); },
      () => { if (!cancelled) setPlatformAdminUser(null); },
    );
    fetchSkillAdminRoles().then(
      (roles) => { if (!cancelled) setAdminRoles({ user, roles }); },
      () => { if (!cancelled) setAdminRoles(null); },
    );
    return () => { cancelled = true; };
  }, [user, authEnabled, isLocal]);

  const resetAuthState = useCallback((nextError: string | null = null) => {
    clearLegacyAuthStorage();
    clearClientCache();
    clearSolutionCache();
    clearTemplateCache();
    setUser(null);
    setError(nextError);
  }, []);

  const applyAuthenticatedUser = useCallback((nextUser: AuthUser): AuthUser => {
    clearLegacyAuthStorage();
    setUser(nextUser);
    setError(null);
    return nextUser;
  }, []);

  const refreshProviders = useCallback(async (): Promise<string[]> => {
    const response = await fetchProviders();
    setProviders(response.providers);
    return response.providers;
  }, []);

  const refreshSession = useCallback(
    async (options?: RefreshSessionOptions): Promise<AuthUser | null> => {
      try {
        const sessionUser = await fetchMe();
        return applyAuthenticatedUser(sessionUser);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          resetAuthState(options?.silent ? null : "登录态已失效");
          return null;
        }
        if (!options?.silent) {
          setError(err instanceof Error ? err.message : "登录状态校验失败");
        }
        throw err;
      }
    },
    [applyAuthenticatedUser, resetAuthState],
  );

  const completeLogin = useCallback(async (): Promise<void> => {
    clearClientCache();
    clearSolutionCache();
    clearTemplateCache();
    const sessionUser = await refreshSession();
    if (!sessionUser) {
      throw new Error("登录态尚未建立，请重试。");
    }
  }, [refreshSession]);

  const logout = useCallback(async () => {
    const logoutUrl = await requestLogout();
    // mock 鉴权下不跳外部 SSO：那个 end-session URL（host:19000/logout）本地不存在，
    // 跳过去会把页面跳死。POST /logout 已清掉本地 cookie，直接 reset → 路由守卫回登录页。
    if (logoutUrl && !authMock) {
      // 真 SSO：跳 OAuth 清 SSO cookie，清完后回首页
      const redirect = encodeURIComponent(window.location.origin);
      const sep = logoutUrl.includes("?") ? "&" : "?";
      window.location.href = `${logoutUrl}${sep}redirect=${redirect}`;
      return; // 跳转中，不触发 resetAuthState 导致竞态
    }
    resetAuthState();
  }, [resetAuthState, authMock]);

  useEffect(() => {
    const unregister = registerUnauthorizedHandler(() => {
      setLoading(false);
      setInitialized(true);
      resetAuthState("登录态已失效");
    });
    return unregister;
  }, [resetAuthState]);

  useEffect(() => {
    let cancelled = false;

    async function initialize() {
      clearLegacyAuthStorage();
      setLoading(true);
      try {
        const response = await fetchProviders();
        if (cancelled) return;
        setProviders(response.providers);

        try {
          const sessionUser = await fetchMe();
          if (cancelled) return;
          applyAuthenticatedUser(sessionUser);
        } catch (err) {
          if (cancelled) return;
          if (err instanceof ApiError && err.status === 401) {
            resetAuthState();
          } else {
            setError(err instanceof Error ? err.message : "登录状态校验失败");
          }
        }
      } catch (err) {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "加载认证配置失败");
      } finally {
        if (!cancelled) {
          setInitialized(true);
          setLoading(false);
        }
      }
    }

    void initialize();
    return () => {
      cancelled = true;
    };
  }, [applyAuthenticatedUser, resetAuthState]);

  return (
    <AuthContext.Provider
      value={{
        user,
        providers,
        authEnabled,
        platformAdmin: !runtimeAuthEnabled || (user !== null && user === platformAdminUser),
        skillAdmin,
        initialized,
        loading,
        error,
        refreshProviders,
        refreshSession,
        completeLogin,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}
