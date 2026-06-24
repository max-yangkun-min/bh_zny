import { buildApiUrl, fetchJSON } from "./http";

export interface AuthUser {
  id: string;
  username: string;
  display_name?: string | null;
  avatar_url: string | null;
  is_admin?: boolean; // /api/auth/me 透出（bo 身份声明）；平台管理员才看得到「全局看板」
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

export async function logout(): Promise<string | null> {
  const data = await fetchJSON<{ logout_url?: string }>("/api/auth/logout", { method: "POST" }, { skipAuth: true });
  return data?.logout_url || null;
}

export function buildAuthorizeUrl(provider: string, redirectUri: string): string {
  const params = new URLSearchParams({ redirect_uri: redirectUri });
  return buildApiUrl(`/api/auth/oauth/${encodeURIComponent(provider)}/authorize?${params.toString()}`);
}
