export const AUTH_TOKEN_STORAGE_KEY = "skill_registry_auth_token";
export const AUTH_IDENTITY_STORAGE_KEY = "skill_registry_auth_identity";

type UnauthorizedHandler = () => void;

let unauthorizedHandler: UnauthorizedHandler | null = null;

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(message: string, status: number, detail: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export function getApiBaseUrl(): string {
  return String(import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");
}

export function buildApiUrl(path: string): string {
  const base = getApiBaseUrl();
  return base ? `${base}${path}` : path;
}

export function clearLegacyAuthStorage(): void {
  if (typeof window === "undefined") {
    return;
  }
  window.localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
  window.sessionStorage.removeItem(AUTH_IDENTITY_STORAGE_KEY);
}

export function registerUnauthorizedHandler(handler: UnauthorizedHandler | null): () => void {
  unauthorizedHandler = handler;
  return () => {
    if (unauthorizedHandler === handler) {
      unauthorizedHandler = null;
    }
  };
}

export function notifyUnauthorized(status: number): void {
  if (status === 401) {
    unauthorizedHandler?.();
  }
}

interface FetchJsonOptions {
  skipAuth?: boolean;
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

export async function fetchJSON<T>(
  url: string,
  init?: RequestInit,
  options?: FetchJsonOptions,
): Promise<T> {
  const headers = new Headers(init?.headers ?? {});

  const res = await fetch(buildApiUrl(url), {
    ...init,
    credentials: init?.credentials ?? "include",
    headers,
  });
  if (!res.ok) {
    let message = `API error: ${res.status} ${res.statusText}`;
    let detail: unknown = null;
    try {
      const data = (await res.json()) as { detail?: unknown };
      detail = data.detail ?? data;
      if (typeof data.detail === "string") {
        message = data.detail;
      }
    } catch {
      // ignore
    }
    if (!options?.skipAuth) {
      notifyUnauthorized(res.status);
    }
    throw new ApiError(message, res.status, detail);
  }

  if (res.status === 204) {
    return undefined as T;
  }

  return res.json() as Promise<T>;
}
