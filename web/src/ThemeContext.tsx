import { createContext, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { useBranding } from "./branding/BrandingContext";
import { resolveTheme } from "./branding/theme";

type Theme = "dark" | "light";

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
  const { branding } = useBranding();
  const preset = resolveTheme(branding.theme);
  const [modeOverride, setModeOverride] = useState<Theme | null>(() => {
    const stored = localStorage.getItem("theme");
    return stored === "dark" || stored === "light" ? stored : null;
  });
  const theme = modeOverride ?? preset.mode;

  useEffect(() => {
    document.documentElement.setAttribute("data-branding-theme", preset.id);
    document.documentElement.style.setProperty("--primary", preset.primaryRgb);
    document.documentElement.style.setProperty("--ring", preset.primaryRgb);
    document.documentElement.style.setProperty("--color-primary", preset.primary);
  }, [preset]);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    if (modeOverride) {
      localStorage.setItem("theme", modeOverride);
    } else {
      localStorage.removeItem("theme");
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
