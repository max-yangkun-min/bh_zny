import type { ThemeId } from "./theme";

export interface BrandingInfo {
  name: string | null;
  logoUrl: string | null;
  theme: ThemeId;
}

export const DEFAULT_BRANDING: BrandingInfo = {
  name: null,
  logoUrl: null,
  theme: "blue",
};
