import { createContext, useCallback, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { useAuth } from "./AuthContext";
import { fetchJSON } from "./api/http";
import type { SkillListResponse } from "./api/types";

const LOCAL_KEY_BASE = "skill_registry_installed_skills";
const LOCAL_KEY_PREFIX = `${LOCAL_KEY_BASE}:`;

function cacheKeyFor(userId: string | null): string | null {
  if (!userId) return null;
  return `${LOCAL_KEY_PREFIX}${userId}`;
}

function loadLocal(userId: string | null): Set<string> {
  const key = cacheKeyFor(userId);
  if (!key) return new Set();
  try {
    const raw = window.localStorage.getItem(key);
    return new Set(raw ? (JSON.parse(raw) as string[]) : []);
  } catch {
    return new Set();
  }
}

function saveLocal(userId: string | null, set: Set<string>): void {
  const key = cacheKeyFor(userId);
  if (!key) return;
  try {
    window.localStorage.setItem(key, JSON.stringify(Array.from(set)));
  } catch {
    /* ignore */
  }
}

/**
 * Remove every cache entry written by this context — both the legacy shared
 * key and the per-user scoped keys. Used on logout so the next account on the
 * same browser gets a clean slate.
 */
function clearAllLocal(): void {
  try {
    window.localStorage.removeItem(LOCAL_KEY_BASE); // legacy shared key
    const keys: string[] = [];
    for (let i = 0; i < window.localStorage.length; i++) {
      const k = window.localStorage.key(i);
      if (k && k.startsWith(LOCAL_KEY_PREFIX)) keys.push(k);
    }
    for (const k of keys) window.localStorage.removeItem(k);
  } catch {
    /* ignore */
  }
}

function splitId(skillId: string): [string, string] {
  const [org, ...rest] = skillId.split("/");
  return [org, rest.join("/")];
}

interface InstallContextValue {
  isInstalled: (skillId: string) => boolean;
  mutationRevision: number;
  install: (skillId: string) => Promise<void>;
  uninstall: (skillId: string) => Promise<void>;
  refresh: () => Promise<void>;
  ready: boolean;
}

const InstallContext = createContext<InstallContextValue>({
  isInstalled: () => false,
  mutationRevision: 0,
  install: async () => {},
  uninstall: async () => {},
  refresh: async () => {},
  ready: false,
});

// eslint-disable-next-line react-refresh/only-export-components
export function useInstallState() {
  return useContext(InstallContext);
}

export function InstallProvider({ children }: { children: ReactNode }) {
  const { user, initialized, loading } = useAuth();
  // Initial render uses the per-user cache if the user id is already known,
  // otherwise empty (NOT a shared key — that would leak state across accounts).
  const [installed, setInstalled] = useState<Set<string>>(() => loadLocal(user?.id ?? null));
  const [ready, setReady] = useState(false);
  const [mutationRevision, setMutationRevision] = useState(0);

  const refresh = useCallback(async () => {
    const userId = user?.id ?? null;

    if (!user) {
      if (!initialized || loading) {
        // Auth is still hydrating. Keep any per-user cache intact so a
        // cookie-only session can recover it once `/api/auth/me` resolves.
        return;
      }
      // Anonymous / post-logout: drop EVERY cached install set (legacy shared
      // key + any per-user scoped keys) so badges don't leak across sessions.
      clearAllLocal();
      setInstalled(new Set());
      setReady(true);
      return;
    }
    try {
      const resp = await fetchJSON<SkillListResponse>("/api/me/skills");
      const next = new Set(resp.skills.map((s) => s.id));
      saveLocal(userId, next);
      setInstalled(next);
    } catch {
      // API unavailable: prefer showing an empty list over leaking another
      // account's cached entries. Only fall back to the current user's own
      // cache if we actually know who they are.
      setInstalled(loadLocal(userId));
    } finally {
      setReady(true);
    }
  }, [initialized, loading, user]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const install = useCallback(
    async (skillId: string) => {
      const userId = user?.id ?? null;
      setInstalled((prev) => {
        const next = new Set(prev);
        next.add(skillId);
        saveLocal(userId, next);
        return next;
      });
      if (!user) return;
      const [org, name] = splitId(skillId);
      try {
        await fetchJSON(
          `/api/me/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/install`,
          { method: "POST" },
        );
      } catch {
        // silently tolerated — local state still reflects the click.
      } finally {
        setMutationRevision((revision) => revision + 1);
      }
    },
    [user],
  );

  const uninstall = useCallback(
    async (skillId: string) => {
      const userId = user?.id ?? null;
      setInstalled((prev) => {
        const next = new Set(prev);
        next.delete(skillId);
        saveLocal(userId, next);
        return next;
      });
      if (!user) return;
      const [org, name] = splitId(skillId);
      try {
        await fetchJSON(
          `/api/me/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/install`,
          { method: "DELETE" },
        );
      } catch {
        // ignore
      } finally {
        setMutationRevision((revision) => revision + 1);
      }
    },
    [user],
  );

  const isInstalled = useCallback((id: string) => installed.has(id), [installed]);

  return (
    <InstallContext.Provider value={{ isInstalled, mutationRevision, install, uninstall, refresh, ready }}>
      {children}
    </InstallContext.Provider>
  );
}
