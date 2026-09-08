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
  if (branding.logoUrl) {
    const favicon = document.querySelector<HTMLLinkElement>(
      'link[rel="icon"][data-branding="true"]',
    );
    if (favicon) favicon.href = branding.logoUrl;
  }
}

export function BrandingProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const [branding, setBranding] = useState<BrandingInfo>(DEFAULT_BRANDING);

  useEffect(() => {
    let cancelled = false;
    const request = user ? readMyBranding() : readPublicBranding();
    void request
      .then((next) => {
        if (cancelled) return;
        setBranding(next);
        applyBranding(next);
      })
      .catch(() => {
        // Keep the current branding when the request fails.
      });
    return () => {
      cancelled = true;
    };
  }, [user]);

  const value = useMemo(() => ({ branding }), [branding]);
  return <BrandingContext.Provider value={value}>{children}</BrandingContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useBranding(): BrandingContextValue {
  return useContext(BrandingContext);
}
