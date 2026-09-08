export interface BrandingInfo {
  name: string | null;
  logoUrl: string | null;
  theme: string | null;
}

export const DEFAULT_BRANDING: BrandingInfo = {
  name: null,
  logoUrl: null,
  theme: null,
};

