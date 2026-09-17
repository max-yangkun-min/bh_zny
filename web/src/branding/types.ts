import type { ThemeId } from "./theme";

export interface BrandingInfo {
  name: string | null;
  subtitle: string | null;
  logoUrl: string | null;
  faviconUrl: string | null;
  theme: ThemeId;
}

export const DEFAULT_BRANDING: BrandingInfo = {
  name: null,
  subtitle: null,
  logoUrl: null,
  faviconUrl: null,
  theme: "blue",
};
