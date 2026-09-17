export type ThemeId = "blue" | "green" | "purple" | "orange" | "dark";

export interface ThemePreset {
  id: ThemeId;
  mode: "light" | "dark";
  primary: string;
  primaryRgb: string;
  primaryStrongRgb: string;
  primarySoftRgb: string;
}

export const THEME_PRESETS: Record<ThemeId, ThemePreset> = {
  blue: { id: "blue", mode: "light", primary: "#1677ff", primaryRgb: "22 119 255", primaryStrongRgb: "0 80 179", primarySoftRgb: "147 197 253" },
  green: { id: "green", mode: "light", primary: "#16a34a", primaryRgb: "22 163 74", primaryStrongRgb: "22 101 52", primarySoftRgb: "134 239 172" },
  purple: { id: "purple", mode: "light", primary: "#7c3aed", primaryRgb: "124 58 237", primaryStrongRgb: "109 40 217", primarySoftRgb: "196 181 253" },
  orange: { id: "orange", mode: "light", primary: "#ea580c", primaryRgb: "234 88 12", primaryStrongRgb: "154 52 18", primarySoftRgb: "253 186 116" },
  dark: { id: "dark", mode: "dark", primary: "#1677ff", primaryRgb: "22 119 255", primaryStrongRgb: "0 80 179", primarySoftRgb: "147 197 253" },
};

export function resolveTheme(value: unknown): ThemePreset {
  if (typeof value !== "string") return THEME_PRESETS.blue;
  return THEME_PRESETS[value as ThemeId] ?? THEME_PRESETS.blue;
}
