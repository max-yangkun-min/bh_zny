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

// SDK 0.4.4+：access JWT 过期时 POST 这里换新 access + refresh cookie。
// SDK BladeAuth.router 在 server 侧挂在 /api/auth 前缀下。
const REFRESH_PATH = "/api/auth/refresh";

// 多个并发 401 同时进来共享一次 refresh：第一个发起，其它都 await 同一份 promise，
// 避免一窝蜂打 /refresh。
let inflightRefresh: Promise<boolean> | null = null;

/** 尝试用 refresh cookie 换一对新 access + refresh cookie。返回是否成功。
 *  exported 给 client.ts 里直 fetch 的几处（upload / download / mutating）也能复用。 */
export async function tryRefreshAuth(): Promise<boolean> {
  if (inflightRefresh) {
    return inflightRefresh;
  }
  inflightRefresh = (async () => {
    try {
      const res = await fetch(buildApiUrl(REFRESH_PATH), {
        method: "POST",
        credentials: "include",
      });
      return res.ok;
    } catch {
      return false;
    } finally {
      inflightRefresh = null;
    }
  })();
  return inflightRefresh;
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

async function performJsonFetch<T>(
  url: string,
  init: RequestInit | undefined,
  options: FetchJsonOptions | undefined,
  isRetry: boolean,
): Promise<T> {
  const headers = new Headers(init?.headers ?? {});

  const res = await fetch(buildApiUrl(url), {
    ...init,
    credentials: init?.credentials ?? "include",
    headers,
  });

  if (res.status === 401 && !isRetry && url !== REFRESH_PATH && !options?.skipAuth) {
    const refreshed = await tryRefreshAuth();
    if (refreshed) {
      return performJsonFetch<T>(url, init, options, true);
    }
  }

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

export async function fetchJSON<T>(
  url: string,
  init?: RequestInit,
  options?: FetchJsonOptions,
): Promise<T> {
  return performJsonFetch<T>(url, init, options, false);
}
