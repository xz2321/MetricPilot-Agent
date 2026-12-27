export type UiTheme = "light" | "dark";

export const UI_THEME_STORAGE_KEY = "metricpilot.ui_theme";
export const UI_THEME_CHANGE_EVENT = "metricpilot:ui-theme-change";

export function loadUiTheme(): UiTheme {
  try {
    if (typeof window === "undefined" || !window.localStorage) return "light";
    const saved = window.localStorage.getItem(UI_THEME_STORAGE_KEY);
    return saved === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

export function applyUiTheme(theme: UiTheme): void {
  try {
    if (typeof document !== "undefined") {
      document.documentElement.classList.toggle("dark", theme === "dark");
    }
    if (typeof window !== "undefined") {
      window.localStorage?.setItem(UI_THEME_STORAGE_KEY, theme);
      window.dispatchEvent(new CustomEvent<UiTheme>(UI_THEME_CHANGE_EVENT, { detail: theme }));
    }
  } catch {
    // ignore storage errors
  }
}

export function toggleUiTheme(): UiTheme {
  const next: UiTheme = loadUiTheme() === "dark" ? "light" : "dark";
  applyUiTheme(next);
  return next;
}
