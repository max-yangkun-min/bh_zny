import { createContext, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { fetchMe, fetchProviders, logout as requestLogout } from "./api/authClient";
import { clearClientCache } from "./api/client";
import {
  ApiError,
  clearStoredAuthIdentity,
  clearStoredAuthToken,
  getStoredAuthToken,
  setStoredAuthIdentity,
  setStoredAuthToken,
} from "./api/http";

type AuthUser = {
  id: string;
  username: string;
  avatar_url: string | null;
};

interface AuthContextValue {
  token: string | null;
  user: AuthUser | null;
  providers: string[];
  authEnabled: boolean;
  initialized: boolean;
  loading: boolean;
  error: string | null;
  refreshProviders: () => Promise<string[]>;
  setToken: (token: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue>({
  token: null,
  user: null,
  providers: [],
  authEnabled: false,
  initialized: false,
  loading: false,
  error: null,
  refreshProviders: async () => [],
  setToken: async () => {},
  logout: async () => {},
});

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth() {
  return useContext(AuthContext);
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setTokenState] = useState<string | null>(() => getStoredAuthToken());
  const [user, setUser] = useState<AuthUser | null>(null);
  const [providers, setProviders] = useState<string[]>([]);
  const [initialized, setInitialized] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  async function refreshProviders(): Promise<string[]> {
    const response = await fetchProviders();
    setProviders(response.providers);
    return response.providers;
  }

  function applyAuthenticatedUser(nextUser: AuthUser, nextToken: string | null): AuthUser {
    // Drop any previously-cached user-dependent responses from the API client
    // before the new token takes effect, so a login right after a logout can't
    // replay the previous account's cached data.
    clearClientCache();
    if (nextToken) {
      setStoredAuthToken(nextToken);
    } else {
      clearStoredAuthToken();
    }
    setStoredAuthIdentity(nextUser.id);
    setTokenState(nextToken);
    setUser(nextUser);
    setError(null);
    return nextUser;
  }

  async function hydrateUser(nextToken: string): Promise<AuthUser> {
    clearClientCache();
    setStoredAuthToken(nextToken);
    const nextUser = await fetchMe();
    setStoredAuthIdentity(nextUser.id);
    setTokenState(nextToken);
    setUser(nextUser);
    setError(null);
    return nextUser;
  }

  async function setToken(tokenValue: string): Promise<void> {
    try {
      await hydrateUser(tokenValue);
    } catch (err) {
      clearStoredAuthToken();
      clearStoredAuthIdentity();
      setTokenState(null);
      setUser(null);
      clearClientCache();
      throw err;
    }
  }

  async function logout() {
    try {
      await requestLogout();
    } catch {
      // Best-effort server logout; local state still gets cleared.
    }
    clearStoredAuthToken();
    clearStoredAuthIdentity();
    setTokenState(null);
    setUser(null);
    setError(null);
    clearClientCache();
  }

  useEffect(() => {
    let cancelled = false;

    async function initialize() {
      setLoading(true);
      try {
        const response = await fetchProviders();
        if (cancelled) return;
        setProviders(response.providers);

        const storedToken = getStoredAuthToken();

        try {
          const sessionUser = await fetchMe({ skipAuth: true });
          if (cancelled) return;
          const sessionToken = typeof sessionUser.token === "string" && sessionUser.token
            ? sessionUser.token
            : null;
          applyAuthenticatedUser(sessionUser, sessionToken);
          return;
        } catch (err) {
          if (!(err instanceof ApiError) || err.status !== 401) {
            throw err;
          }
        }

        if (!storedToken) {
          clearStoredAuthIdentity();
          setUser(null);
          setTokenState(null);
          setError(null);
          return;
        }

        try {
          const nextUser = await fetchMe();
          if (cancelled) return;
          const nextToken = typeof nextUser.token === "string" && nextUser.token
            ? nextUser.token
            : storedToken;
          applyAuthenticatedUser(nextUser, nextToken);
        } catch (err) {
          if (cancelled) return;
          clearStoredAuthToken();
          clearStoredAuthIdentity();
          setTokenState(null);
          setUser(null);
          clearClientCache();
          setError(err instanceof Error ? err.message : "登录态已失效");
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
  }, []);

  return (
    <AuthContext.Provider
      value={{
        token,
        user,
        providers,
        authEnabled: providers.length > 0,
        initialized,
        loading,
        error,
        refreshProviders,
        setToken,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}
