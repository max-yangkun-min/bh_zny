import { createContext, useCallback, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { useAuth } from "./AuthContext";
import { fetchJSON } from "./api/http";
import type { SkillListResponse } from "./api/types";

const LOCAL_KEY = "skill_registry_installed_skills";

function loadLocal(): Set<string> {
  try {
    const raw = window.localStorage.getItem(LOCAL_KEY);
    return new Set(raw ? (JSON.parse(raw) as string[]) : []);
  } catch {
    return new Set();
  }
}

function saveLocal(set: Set<string>): void {
  try {
    window.localStorage.setItem(LOCAL_KEY, JSON.stringify(Array.from(set)));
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
  install: (skillId: string) => Promise<void>;
  uninstall: (skillId: string) => Promise<void>;
  refresh: () => Promise<void>;
  ready: boolean;
}

const InstallContext = createContext<InstallContextValue>({
  isInstalled: () => false,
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
  const { token } = useAuth();
  const [installed, setInstalled] = useState<Set<string>>(() => loadLocal());
  const [ready, setReady] = useState(false);

  const refresh = useCallback(async () => {
    if (!token) {
      // Anonymous / post-logout: drop any cached per-user install state so
      // badges don't leak across accounts on a shared browser.
      try {
        window.localStorage.removeItem(LOCAL_KEY);
      } catch {
        /* ignore */
      }
      setInstalled(new Set());
      setReady(true);
      return;
    }
    try {
      const resp = await fetchJSON<SkillListResponse>("/api/me/skills");
      const next = new Set(resp.skills.map((s) => s.id));
      saveLocal(next);
      setInstalled(next);
    } catch {
      // API not deployed yet (different branch): fall back to local cache.
      setInstalled(loadLocal());
    } finally {
      setReady(true);
    }
  }, [token]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const install = useCallback(
    async (skillId: string) => {
      setInstalled((prev) => {
        const next = new Set(prev);
        next.add(skillId);
        saveLocal(next);
        return next;
      });
      if (!token) return;
      const [org, name] = splitId(skillId);
      try {
        await fetchJSON(
          `/api/me/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/install`,
          { method: "POST" },
        );
      } catch {
        // silently tolerated — local state still reflects the click.
      }
    },
    [token],
  );

  const uninstall = useCallback(
    async (skillId: string) => {
      setInstalled((prev) => {
        const next = new Set(prev);
        next.delete(skillId);
        saveLocal(next);
        return next;
      });
      if (!token) return;
      const [org, name] = splitId(skillId);
      try {
        await fetchJSON(
          `/api/me/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}/install`,
          { method: "DELETE" },
        );
      } catch {
        // ignore
      }
    },
    [token],
  );

  const isInstalled = useCallback((id: string) => installed.has(id), [installed]);

  return (
    <InstallContext.Provider value={{ isInstalled, install, uninstall, refresh, ready }}>
      {children}
    </InstallContext.Provider>
  );
}
