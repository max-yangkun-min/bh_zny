import { createContext, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { useAuth } from "../AuthContext";
import { readMyBranding, readPublicBranding } from "./api";
import { DEFAULT_BRANDING, type BrandingInfo } from "./types";

interface BrandingContextValue {
  branding: BrandingInfo;
}

const BrandingContext = createContext<BrandingContextValue>({
  branding: DEFAULT_BRANDING,
});

function applyBranding(branding: BrandingInfo): void {
  const name = branding.name || "Blade Hub";
  document.title = name;
  const faviconUrl = new URL(branding.faviconUrl || "/favicon.png", window.location.origin);
  faviconUrl.searchParams.set("branding", Date.now().toString());
  const fallbackUrl = new URL("/favicon.png", window.location.origin);
  fallbackUrl.searchParams.set("branding", Date.now().toString());
  document
    .querySelectorAll<HTMLLinkElement>('link[rel~="icon"][data-branding="true"]')
    .forEach((favicon) => {
      favicon.removeAttribute("type");
      favicon.onerror = branding.faviconUrl
        ? () => {
            favicon.onerror = null;
            favicon.href = fallbackUrl.href;
          }
        : null;
      favicon.href = faviconUrl.href;
    });
}

export function BrandingProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const scope = user?.id || "public";
  const [loaded, setLoaded] = useState<{ scope: string; branding: BrandingInfo }>({
    scope: "public",
    branding: DEFAULT_BRANDING,
  });
  const branding = loaded.scope === scope ? loaded.branding : DEFAULT_BRANDING;

  useEffect(() => {
    let cancelled = false;
    applyBranding(DEFAULT_BRANDING);
    const request = user ? readMyBranding() : readPublicBranding();
    void request
      .then((next) => {
        if (cancelled) return;
        setLoaded({ scope, branding: next });
        applyBranding(next);
      })
      .catch(() => {
        // The built-in branding applied above is the failure fallback.
      });
    return () => {
      cancelled = true;
    };
  }, [scope, user]);

  const value = useMemo(() => ({ branding }), [branding]);
  return <BrandingContext.Provider value={value}>{children}</BrandingContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useBranding(): BrandingContextValue {
  return useContext(BrandingContext);
}
