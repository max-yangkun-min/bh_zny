import { resolveTheme } from "../branding/theme";
import type { BrandingInfo, PublicConfig } from "./types";

function optionalString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function safeUrl(value: unknown): string | null {
  const raw = optionalString(value);
  if (!raw) return null;
  try {
    const parsed = new URL(raw, window.location.origin);
    return parsed.protocol === "http:" || parsed.protocol === "https:"
      ? parsed.href
      : null;
  } catch {
    return null;
  }
}

export function selectBranding(config: PublicConfig): BrandingInfo {
  const assetUrl = (key: string): string | null => safeUrl(config.assets[key]?.url);
  return {
    name: optionalString(config.values.name),
    subtitle: optionalString(config.values.subtitle),
    browserTitle: optionalString(config.values.browser_title),
    logoUrl: assetUrl("logo_url"),
    faviconUrl: assetUrl("favicon_url"),
    theme: resolveTheme(config.values.theme).id,
  };
}
