import { createContext, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { useConfig } from "./config/ConfigContext";
import { resolveTheme } from "./branding/theme";

type Theme = "dark" | "light";

const THEME_OVERRIDE_KEY = "blade-hub.theme-mode-override.v1";
const LEGACY_THEME_KEY = "theme";

interface ThemeContextValue {
  theme: Theme;
  toggle: () => void;
}

const ThemeContext = createContext<ThemeContextValue>({
  theme: "light",
  toggle: () => {},
});

// eslint-disable-next-line react-refresh/only-export-components
export function useTheme() {
  return useContext(ThemeContext);
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const { branding } = useConfig();
  const preset = resolveTheme(branding.theme);
  const [modeOverride, setModeOverride] = useState<Theme | null>(() => {
    const stored = localStorage.getItem(THEME_OVERRIDE_KEY);
    localStorage.removeItem(LEGACY_THEME_KEY);
    return stored === "dark" || stored === "light" ? stored : null;
  });
  const theme = modeOverride ?? preset.mode;

  useEffect(() => {
    document.documentElement.setAttribute("data-branding-theme", preset.id);
    document.documentElement.style.setProperty("--primary", preset.primaryRgb);
    document.documentElement.style.setProperty("--primary-strong", preset.primaryStrongRgb);
    document.documentElement.style.setProperty("--primary-soft", preset.primarySoftRgb);
    document.documentElement.style.setProperty("--ring", preset.primaryRgb);
    document.documentElement.style.setProperty("--color-primary", preset.primary);
  }, [preset]);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    if (modeOverride) {
      localStorage.setItem(THEME_OVERRIDE_KEY, modeOverride);
    } else {
      localStorage.removeItem(THEME_OVERRIDE_KEY);
    }
  }, [theme, modeOverride]);

  const toggle = () => setModeOverride((current) => {
    const active = current ?? preset.mode;
    return active === "dark" ? "light" : "dark";
  });

  return (
    <ThemeContext.Provider value={{ theme, toggle }}>
      {children}
    </ThemeContext.Provider>
  );
}
