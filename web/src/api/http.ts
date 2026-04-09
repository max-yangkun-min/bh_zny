export const AUTH_TOKEN_STORAGE_KEY = "skill_registry_auth_token";

function getStoredApiKey(): string | null {
  if (typeof window === "undefined") {
    return null;
  }

  return (
    window.localStorage.getItem("bladehub_api_key") ??
    window.localStorage.getItem("api_key") ??
    import.meta.env.VITE_API_KEY ??
    null
  );
}

export function getApiBaseUrl(): string {
  return String(import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");
}

export function buildApiUrl(path: string): string {
  const base = getApiBaseUrl();
  return base ? `${base}${path}` : path;
}

export function getStoredAuthToken(): string | null {
  if (typeof window === "undefined") {
    return null;
  }
  return window.localStorage.getItem(AUTH_TOKEN_STORAGE_KEY);
}

export function setStoredAuthToken(token: string): void {
  if (typeof window === "undefined") {
    return;
  }
  window.localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
}

export function clearStoredAuthToken(): void {
  if (typeof window === "undefined") {
    return;
  }
  window.localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
}

export function hasConfiguredApiKey(): boolean {
  return !!getStoredApiKey();
}

export function getAuthHeaders(): HeadersInit {
  const token = getStoredAuthToken();
  if (token) {
    return {
      Authorization: `Bearer ${token}`,
    };
  }

  const apiKey = getStoredApiKey();
  if (!apiKey) {
    return {};
  }

  return {
    Authorization: apiKey.startsWith("Bearer ") ? apiKey : `Bearer ${apiKey}`,
  };
}

export function safeParseJson(value: string): unknown {
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

export function parseTags(value: string): string[] {
  return value
    .split(",")
    .map((tag) => tag.trim())
    .filter(Boolean);
}

export async function fetchJSON<T>(url: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers ?? {});
  const authHeaders = getAuthHeaders();
  for (const [key, value] of Object.entries(authHeaders)) {
    if (!headers.has(key)) {
      headers.set(key, value);
    }
  }

  const res = await fetch(buildApiUrl(url), { ...init, headers });
  if (!res.ok) {
    let message = `API error: ${res.status} ${res.statusText}`;
    try {
      const data = (await res.json()) as { detail?: unknown };
      if (typeof data.detail === "string") {
        message = data.detail;
      }
    } catch {
      // ignore
    }
    throw new Error(message);
  }

  if (res.status === 204) {
    return undefined as T;
  }

  return res.json() as Promise<T>;
}
