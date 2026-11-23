import { useCallback, useEffect, useState } from "react";

/**
 * Frontend-only "hidden org" filter, keyed per user. Backend isn't involved:
 * a hidden org still exists on the server, we just remove it from list/tab
 * rendering for the local user. Persisted in localStorage; multi-tab
 * coherence via the storage event + an in-window CustomEvent.
 */

const STORAGE_PREFIX = "skill_registry_hidden_orgs:";
const CHANGE_EVENT = "skill_registry_hidden_orgs:change";

function keyFor(userId: string | null): string | null {
  return userId ? `${STORAGE_PREFIX}${userId}` : null;
}

function readStorage(userId: string | null): Set<string> {
  const k = keyFor(userId);
  if (!k) return new Set();
  try {
    const raw = window.localStorage.getItem(k);
    return new Set(raw ? (JSON.parse(raw) as string[]) : []);
  } catch {
    return new Set();
  }
}

function writeStorage(userId: string | null, set: Set<string>): void {
  const k = keyFor(userId);
  if (!k) return;
  try {
    window.localStorage.setItem(k, JSON.stringify(Array.from(set)));
  } catch {
    /* ignore */
  }
}

export function useHiddenOrgs(userId: string | null) {
  const [hidden, setHidden] = useState<Set<string>>(() => readStorage(userId));

  // Switch preferences before rendering a new identity's first list request.
  const [loadedUserId, setLoadedUserId] = useState(userId);
  if (loadedUserId !== userId) {
    setLoadedUserId(userId);
    setHidden(readStorage(userId));
  }

  // Cross-tab + in-tab change subscribers.
  useEffect(() => {
    const k = keyFor(userId);
    if (!k) return;
    const onStorage = (e: StorageEvent) => {
      if (e.key === k) setHidden(readStorage(userId));
    };
    const onCustom = () => setHidden(readStorage(userId));
    window.addEventListener("storage", onStorage);
    window.addEventListener(CHANGE_EVENT, onCustom);
    return () => {
      window.removeEventListener("storage", onStorage);
      window.removeEventListener(CHANGE_EVENT, onCustom);
    };
  }, [userId]);

  const setOrgHidden = useCallback(
    (org: string, isHidden: boolean) => {
      setHidden((prev) => {
        const next = new Set(prev);
        if (isHidden) next.add(org);
        else next.delete(org);
        writeStorage(userId, next);
        window.dispatchEvent(new CustomEvent(CHANGE_EVENT));
        return next;
      });
    },
    [userId],
  );

  const isHidden = useCallback((org: string) => hidden.has(org), [hidden]);

  return { hidden, isHidden, setOrgHidden };
}
