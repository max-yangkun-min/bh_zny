import type { PublicAsset, PublicConfig } from "./types";

interface PublicConfigResponse {
  version?: unknown;
  values?: unknown;
  assets?: unknown;
}

function optionalString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function normalizeAsset(value: unknown): PublicAsset {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return { url: null };
  }
  return { url: optionalString((value as Record<string, unknown>).url) };
}

export async function readPublicConfig(): Promise<PublicConfig> {
  const response = await fetch("/api/config", { credentials: "omit" });
  if (!response.ok) throw new Error(`public config: HTTP ${response.status}`);

  const data = (await response.json()) as PublicConfigResponse;
  const values =
    data?.values && typeof data.values === "object" && !Array.isArray(data.values)
      ? (data.values as Record<string, unknown>)
      : {};
  const rawAssets =
    data?.assets && typeof data.assets === "object" && !Array.isArray(data.assets)
      ? (data.assets as Record<string, unknown>)
      : {};
  const assets = Object.fromEntries(
    Object.entries(rawAssets).map(([key, value]) => [key, normalizeAsset(value)]),
  );
  const version =
    typeof data?.version === "number" &&
    Number.isInteger(data.version) &&
    data.version > 0
      ? data.version
      : 1;
  return { version, values, assets };
}
