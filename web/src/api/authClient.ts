import { buildApiUrl, fetchJSON } from "./http";

export interface AuthUser {
  id: string;
  username: string;
  display_name?: string | null;
  avatar_url: string | null;
}

export type AuthSessionResponse = AuthUser;

export interface ProvidersResponse {
  providers: string[];
}

export function fetchProviders(): Promise<ProvidersResponse> {
  return fetchJSON("/api/auth/oauth/providers");
}

export function fetchMe(): Promise<AuthSessionResponse> {
  return fetchJSON("/api/auth/me");
}

export function logout(): Promise<void> {
  return fetchJSON("/api/auth/logout", { method: "POST" }, { skipAuth: true });
}

export function buildAuthorizeUrl(provider: string, redirectUri: string): string {
  const params = new URLSearchParams({ redirect_uri: redirectUri });
  return buildApiUrl(`/api/auth/oauth/${encodeURIComponent(provider)}/authorize?${params.toString()}`);
}
