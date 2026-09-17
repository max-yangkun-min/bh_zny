import type { BrandingInfo } from "./types";
import { resolveTheme } from "./theme";

interface BrandingResponse {
  name?: unknown;
  subtitle?: unknown;
  logo_url?: unknown;
  favicon_url?: unknown;
  theme?: unknown;
}

function url(value: unknown): string | null {
  if (typeof value !== "string" || !value.trim()) return null;
  try {
    const parsed = new URL(value.trim(), window.location.origin);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
    return parsed.href;
  } catch {
    return null;
  }
}

function text(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function normalize(data: BrandingResponse): BrandingInfo {
  return {
    name: text(data?.name),
    subtitle: text(data?.subtitle),
    logoUrl: url(data?.logo_url),
    faviconUrl: url(data?.favicon_url),
    theme: resolveTheme(data?.theme).id,
  };
}

export async function readPublicBranding(): Promise<BrandingInfo> {
  const response = await fetch("/api/branding/public", { credentials: "omit" });
  if (!response.ok) throw new Error(`branding public: HTTP ${response.status}`);
  return normalize(await response.json());
}

export async function readMyBranding(): Promise<BrandingInfo> {
  const response = await fetch("/api/branding/me", { credentials: "include" });
  if (!response.ok) throw new Error(`branding me: HTTP ${response.status}`);
  return normalize(await response.json());
}
