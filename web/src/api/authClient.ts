import { buildApiUrl, fetchJSON } from "./http";

export interface AuthUser {
  id: string;
  username: string;
  avatar_url: string | null;
}

export interface ProvidersResponse {
  providers: string[];
}

export function fetchProviders(): Promise<ProvidersResponse> {
  return fetchJSON("/api/auth/oauth/providers");
}

export function fetchMe(): Promise<AuthUser> {
  return fetchJSON("/api/auth/me");
}

export function buildAuthorizeUrl(provider: string, redirectUri: string): string {
  const params = new URLSearchParams({ redirect_uri: redirectUri });
  return buildApiUrl(`/api/auth/oauth/${encodeURIComponent(provider)}/authorize?${params.toString()}`);
}
