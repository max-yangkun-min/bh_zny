import { createContext, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { readPublicConfig } from "./api";
import { selectBranding } from "./selectors";
import {
  DEFAULT_BRANDING,
  EMPTY_PUBLIC_CONFIG,
  type BrandingInfo,
  type PublicConfig,
} from "./types";

interface ConfigContextValue {
  config: PublicConfig;
  branding: BrandingInfo;
}

const ConfigContext = createContext<ConfigContextValue>({
  config: EMPTY_PUBLIC_CONFIG,
  branding: DEFAULT_BRANDING,
});

function updateFavicon(url: string | null): void {
  const resolved = new URL(url || "/favicon.png", window.location.origin);
  if (!resolved.searchParams.has("v")) {
    resolved.searchParams.set("config", Date.now().toString());
  }
  const fallback = new URL("/favicon.png", window.location.origin);
  document
    .querySelectorAll<HTMLLinkElement>('link[rel~="icon"][data-branding="true"]')
    .forEach((favicon) => {
      favicon.removeAttribute("type");
      favicon.onerror = url
        ? () => {
            favicon.onerror = null;
            favicon.href = fallback.href;
          }
        : null;
      favicon.href = resolved.href;
    });
}

function applyBranding(branding: BrandingInfo): void {
  document.title = branding.browserTitle || branding.name || "Blade Hub";
  updateFavicon(branding.faviconUrl);
}

export function ConfigProvider({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState<PublicConfig>(EMPTY_PUBLIC_CONFIG);
  const branding = useMemo(() => selectBranding(config), [config]);

  useEffect(() => {
    let cancelled = false;
    applyBranding(DEFAULT_BRANDING);
    void readPublicConfig()
      .then((next) => {
        if (cancelled) return;
        setConfig(next);
        applyBranding(selectBranding(next));
      })
      .catch(() => {
        // The built-in configuration applied above is the failure fallback.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const value = useMemo(() => ({ config, branding }), [config, branding]);
  return <ConfigContext.Provider value={value}>{children}</ConfigContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useConfig(): ConfigContextValue {
  return useContext(ConfigContext);
}
