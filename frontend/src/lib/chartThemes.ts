export type ChartThemeId =
  | "default"
  | "ocean"
  | "emerald"
  | "sunset"
  | "morandi"
  | "contrast"
  | "colorblind"
  | "custom";

export interface ChartThemePref {
  id: ChartThemeId;
  customColor?: string;
}

export interface ChartPalette {
  id: ChartThemeId;
  label: string;
  colors: string[];
  heatmap: string[];
}

export const CHART_THEME_STORAGE_KEY = "metricpilot.chart_theme";
export const CHART_THEME_CHANGE_EVENT = "metricpilot:chart-theme-change";

const DEFAULT_PRIMARY_HEX = "#4f46e5";

export const CHART_PALETTES: ChartPalette[] = [
  {
    id: "default",
    label: "默认靛蓝",
    colors: ["#4f46e5", "#0ea5e9", "#10b981", "#f59e0b", "#f43f5e", "#8b5cf6"],
    heatmap: ["#eef2ff", "#c7d2fe", "#818cf8", "#4f46e5", "#312e81"],
  },
  {
    id: "ocean",
    label: "商务深蓝",
    colors: ["#1d4ed8", "#0284c7", "#0f766e", "#38bdf8", "#6366f1", "#475569"],
    heatmap: ["#eff6ff", "#bfdbfe", "#60a5fa", "#2563eb", "#1e3a8a"],
  },
  {
    id: "emerald",
    label: "翡翠青绿",
    colors: ["#059669", "#0d9488", "#10b981", "#0284c7", "#65a30d", "#f59e0b"],
    heatmap: ["#ecfdf5", "#a7f3d0", "#34d399", "#059669", "#064e3b"],
  },
  {
    id: "sunset",
    label: "暖阳橙红",
    colors: ["#ea580c", "#e11d48", "#d97706", "#9333ea", "#f97316", "#0ea5e9"],
    heatmap: ["#fff7ed", "#fed7aa", "#fb923c", "#ea580c", "#9a3412"],
  },
  {
    id: "morandi",
    label: "莫兰迪柔和",
    colors: ["#5b7c99", "#8da47e", "#c9967a", "#9b89b3", "#d4b483", "#7e9ea8"],
    heatmap: ["#f4f6f8", "#d5dfe8", "#9eb3c5", "#5b7c99", "#374f66"],
  },
  {
    id: "contrast",
    label: "高对比汇报",
    colors: ["#1e3a8a", "#dc2626", "#047857", "#d97706", "#7c3aed", "#0891b2"],
    heatmap: ["#eff6ff", "#93c5fd", "#2563eb", "#1d4ed8", "#172554"],
  },
  {
    id: "colorblind",
    label: "色盲友好",
    colors: ["#0072b2", "#e69f00", "#009e73", "#cc79a7", "#56b4e9", "#d55e00"],
    heatmap: ["#f0f9ff", "#bae6fd", "#38bdf8", "#0284c7", "#0c4a6e"],
  },
];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isTransparentColor(val: unknown): boolean {
  if (typeof val !== "string") return false;
  const cleaned = val.trim().toLowerCase().replace(/\s+/g, "");
  return cleaned === "transparent" || cleaned === "none" || cleaned === "rgba(0,0,0,0)";
}

export function normalizeHex(raw?: string): string {
  if (typeof raw !== "string") return DEFAULT_PRIMARY_HEX;
  const trimmed = raw.trim().toLowerCase();
  if (/^#[0-9a-f]{6}$/.test(trimmed)) return trimmed;
  if (/^#[0-9a-f]{3}$/.test(trimmed)) {
    const r = trimmed[1];
    const g = trimmed[2];
    const b = trimmed[3];
    return `#${r}${r}${g}${g}${b}${b}`;
  }
  return DEFAULT_PRIMARY_HEX;
}

function hexToRgb(hex: string): [number, number, number] {
  const norm = normalizeHex(hex);
  const r = parseInt(norm.slice(1, 3), 16);
  const g = parseInt(norm.slice(3, 5), 16);
  const b = parseInt(norm.slice(5, 7), 16);
  return [r, g, b];
}

export function hexToRgba(hex: string, alpha: number): string {
  const [r, g, b] = hexToRgb(hex);
  const clamped = Math.max(0, Math.min(1, alpha));
  return `rgba(${r}, ${g}, ${b}, ${clamped})`;
}

function rgbToHsl(r: number, g: number, b: number): [number, number, number] {
  const rn = r / 255;
  const gn = g / 255;
  const bn = b / 255;
  const max = Math.max(rn, gn, bn);
  const min = Math.min(rn, gn, bn);
  const l = (max + min) / 2;
  let h = 0;
  let s = 0;
  if (max !== min) {
    const d = max - min;
    s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
    switch (max) {
      case rn:
        h = (gn - bn) / d + (gn < bn ? 6 : 0);
        break;
      case gn:
        h = (bn - rn) / d + 2;
        break;
      default:
        h = (rn - gn) / d + 4;
        break;
    }
    h *= 60;
  }
  return [h, s * 100, l * 100];
}

function hslToHex(h: number, s: number, l: number): string {
  const hue = ((h % 360) + 360) % 360;
  const sat = Math.max(0, Math.min(100, s)) / 100;
  const lig = Math.max(0, Math.min(100, l)) / 100;

  const c = (1 - Math.abs(2 * lig - 1)) * sat;
  const x = c * (1 - Math.abs(((hue / 60) % 2) - 1));
  const m = lig - c / 2;

  let rn = 0;
  let gn = 0;
  let bn = 0;
  if (hue < 60) {
    [rn, gn, bn] = [c, x, 0];
  } else if (hue < 120) {
    [rn, gn, bn] = [x, c, 0];
  } else if (hue < 180) {
    [rn, gn, bn] = [0, c, x];
  } else if (hue < 240) {
    [rn, gn, bn] = [0, x, c];
  } else if (hue < 300) {
    [rn, gn, bn] = [x, 0, c];
  } else {
    [rn, gn, bn] = [c, 0, x];
  }

  const toHex = (v: number) =>
    Math.round((v + m) * 255)
      .toString(16)
      .padStart(2, "0");
  return `#${toHex(rn)}${toHex(gn)}${toHex(bn)}`;
}

export function buildCustomPalette(primaryHex?: string): ChartPalette {
  const primary = normalizeHex(primaryHex);
  const [r, g, b] = hexToRgb(primary);
  const [h, s] = rgbToHsl(r, g, b);
  const baseSat = Math.max(42, Math.min(82, s));
  const shifts = [34, 160, 215, -40, 95];
  const colors = [
    primary,
    ...shifts.map((delta, idx) =>
      hslToHex(h + delta, Math.max(38, baseSat - idx * 2), idx % 2 === 0 ? 48 : 54)
    ),
  ];
  const hmSat = Math.max(35, Math.min(85, s));
  const heatmap = [95, 82, 66, 48, 34].map((lum) => hslToHex(h, hmSat, lum));
  return {
    id: "custom",
    label: "自定义",
    colors,
    heatmap,
  };
}

export function resolveChartPalette(pref: ChartThemePref): ChartPalette {
  if (pref.id === "custom") {
    return buildCustomPalette(pref.customColor);
  }
  return CHART_PALETTES.find((p) => p.id === pref.id) ?? CHART_PALETTES[0];
}

export function applyChartPalette(
  option: Record<string, unknown>,
  pref: ChartThemePref
): Record<string, unknown> {
  if (pref.id === "default") return option;

  const palette = resolveChartPalette(pref);
  const next: Record<string, unknown> = {
    ...option,
    color: [...palette.colors],
  };

  if (Array.isArray(option.series)) {
    let visibleIdx = 0;
    next.series = option.series.map((rawSeries) => {
      if (!isRecord(rawSeries)) return rawSeries;
      if (isRecord(rawSeries.itemStyle) && isTransparentColor(rawSeries.itemStyle.color)) {
        return rawSeries;
      }
      const seriesColor = palette.colors[visibleIdx % palette.colors.length];
      visibleIdx += 1;

      let updated: Record<string, unknown> = { ...rawSeries };
      if (
        isRecord(rawSeries.itemStyle) &&
        typeof rawSeries.itemStyle.color === "string" &&
        !isTransparentColor(rawSeries.itemStyle.color)
      ) {
        updated.itemStyle = { ...rawSeries.itemStyle, color: seriesColor };
      }
      if (
        isRecord(rawSeries.lineStyle) &&
        typeof rawSeries.lineStyle.color === "string" &&
        !isTransparentColor(rawSeries.lineStyle.color)
      ) {
        updated.lineStyle = { ...rawSeries.lineStyle, color: seriesColor };
      }
      if (isRecord(rawSeries.areaStyle)) {
        updated.areaStyle = {
          ...rawSeries.areaStyle,
          color: hexToRgba(seriesColor, 0.16),
        };
      }
      if (Array.isArray(rawSeries.data)) {
        updated.data = rawSeries.data.map((item, dataIdx) => {
          if (
            isRecord(item) &&
            isRecord(item.itemStyle) &&
            typeof item.itemStyle.color === "string" &&
            !isTransparentColor(item.itemStyle.color)
          ) {
            return {
              ...item,
              itemStyle: {
                ...item.itemStyle,
                color: palette.colors[dataIdx % palette.colors.length],
              },
            };
          }
          return item;
        });
      }
      return updated;
    });
  }

  const remapVisualMap = (vm: unknown): unknown => {
    if (!isRecord(vm)) return vm;
    const existingInRange = isRecord(vm.inRange) ? vm.inRange : {};
    return {
      ...vm,
      inRange: {
        ...existingInRange,
        color: [...palette.heatmap],
      },
    };
  };

  if (Array.isArray(option.visualMap)) {
    next.visualMap = option.visualMap.map(remapVisualMap);
  } else if (isRecord(option.visualMap)) {
    next.visualMap = remapVisualMap(option.visualMap);
  }

  return next;
}

const VALID_THEME_IDS = new Set<ChartThemeId>([
  "default",
  "ocean",
  "emerald",
  "sunset",
  "morandi",
  "contrast",
  "colorblind",
  "custom",
]);

export function loadDefaultChartTheme(): ChartThemePref {
  try {
    if (typeof window === "undefined" || !window.localStorage) {
      return { id: "default" };
    }
    const raw = window.localStorage.getItem(CHART_THEME_STORAGE_KEY);
    if (!raw) return { id: "default" };
    const parsed = JSON.parse(raw) as unknown;
    if (isRecord(parsed) && typeof parsed.id === "string" && VALID_THEME_IDS.has(parsed.id as ChartThemeId)) {
      const id = parsed.id as ChartThemeId;
      return id === "custom"
        ? { id, customColor: normalizeHex(typeof parsed.customColor === "string" ? parsed.customColor : undefined) }
        : { id };
    }
  } catch {
    // ignore storage / parse errors
  }
  return { id: "default" };
}

export function saveDefaultChartTheme(pref: ChartThemePref): void {
  const clean: ChartThemePref =
    pref.id === "custom" ? { id: "custom", customColor: normalizeHex(pref.customColor) } : { id: pref.id };
  try {
    if (typeof window === "undefined") return;
    window.localStorage?.setItem(CHART_THEME_STORAGE_KEY, JSON.stringify(clean));
    window.dispatchEvent(
      new CustomEvent<ChartThemePref>(CHART_THEME_CHANGE_EVENT, { detail: clean })
    );
  } catch {
    // ignore storage quota errors
  }
}
