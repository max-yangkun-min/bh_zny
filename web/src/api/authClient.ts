import { buildApiUrl, fetchJSON } from "./http";

export interface AuthUser {
  id: string;
  username: string;
  avatar_url: string | null;
}

export interface AuthSessionResponse extends AuthUser {
  token?: string | null;
}

export interface ProvidersResponse {
  providers: string[];
}

export function fetchProviders(): Promise<ProvidersResponse> {
  return fetchJSON("/api/auth/oauth/providers");
}

export function fetchMe(options?: { skipAuth?: boolean }): Promise<AuthSessionResponse> {
  return fetchJSON("/api/auth/me", undefined, { skipAuth: options?.skipAuth });
}

export function logout(): Promise<void> {
  return fetchJSON("/api/auth/logout", { method: "POST" }, { skipAuth: true });
}

export function buildAuthorizeUrl(provider: string, redirectUri: string): string {
  const params = new URLSearchParams({ redirect_uri: redirectUri });
  return buildApiUrl(`/api/auth/oauth/${encodeURIComponent(provider)}/authorize?${params.toString()}`);
}
