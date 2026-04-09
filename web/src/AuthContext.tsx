import { createContext, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { fetchMe, fetchProviders } from "./api/authClient";
import {
  clearStoredAuthToken,
  getStoredAuthToken,
  hasConfiguredApiKey,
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
  logout: () => void;
  hasLegacyAccess: boolean;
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
  logout: () => {},
  hasLegacyAccess: false,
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

  async function hydrateUser(nextToken: string): Promise<AuthUser> {
    setStoredAuthToken(nextToken);
    setTokenState(nextToken);
    const nextUser = await fetchMe();
    setUser(nextUser);
    setError(null);
    return nextUser;
  }

  async function setToken(tokenValue: string): Promise<void> {
    try {
      await hydrateUser(tokenValue);
    } catch (err) {
      clearStoredAuthToken();
      setTokenState(null);
      setUser(null);
      throw err;
    }
  }

  function logout() {
    clearStoredAuthToken();
    setTokenState(null);
    setUser(null);
    setError(null);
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
        if (!storedToken) {
          setUser(null);
          return;
        }

        try {
          const nextUser = await fetchMe();
          if (cancelled) return;
          setTokenState(storedToken);
          setUser(nextUser);
          setError(null);
        } catch (err) {
          if (cancelled) return;
          clearStoredAuthToken();
          setTokenState(null);
          setUser(null);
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
        hasLegacyAccess: !providers.length && hasConfiguredApiKey(),
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}
