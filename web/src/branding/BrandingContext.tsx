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

function applyBranding(branding: BrandingInfo, updateFavicon: boolean): void {
  const name = branding.name || "Blade Hub";
  document.title = name;
  // 用户级 favicon 可能包含租户/用户信息。匿名请求只用于渲染公开
  // branding，不应把它写入标签页；只有 /me（已登录）成功后才更新。
  if (updateFavicon) {
    const href = branding.logoUrl || "/favicon.png";
    document
      .querySelectorAll<HTMLLinkElement>('link[rel~="icon"][data-branding="true"]')
      .forEach((favicon) => {
        favicon.href = href;
      });
  }
}

function resetFavicon(): void {
  document
    .querySelectorAll<HTMLLinkElement>('link[rel~="icon"][data-branding="true"]')
    .forEach((favicon) => {
      favicon.href = "/favicon.png";
    });
}

export function BrandingProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const [branding, setBranding] = useState<BrandingInfo>(DEFAULT_BRANDING);

  useEffect(() => {
    let cancelled = false;
    if (!user) resetFavicon();
    const request = user ? readMyBranding() : readPublicBranding();
    void request
      .then((next) => {
        if (cancelled) return;
        setBranding(next);
        applyBranding(next, Boolean(user));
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
