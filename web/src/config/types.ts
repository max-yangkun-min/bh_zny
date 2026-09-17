import type { ThemeId } from "../branding/theme";

export interface PublicAsset {
  url: string | null;
}

export interface PublicConfig {
  version: number;
  values: Record<string, unknown>;
  assets: Record<string, PublicAsset>;
}

export interface BrandingInfo {
  name: string | null;
  subtitle: string | null;
  browserTitle: string | null;
  logoUrl: string | null;
  faviconUrl: string | null;
  theme: ThemeId;
}

export const EMPTY_PUBLIC_CONFIG: PublicConfig = {
  version: 1,
  values: {},
  assets: {},
};

export const DEFAULT_BRANDING: BrandingInfo = {
  name: null,
  subtitle: null,
  browserTitle: null,
  logoUrl: null,
  faviconUrl: null,
  theme: "blue",
};
