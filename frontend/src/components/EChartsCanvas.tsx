import { useEffect, useMemo, useRef, useState } from "react";
import type { ECharts } from "echarts/core";
import echarts from "../lib/echarts";
import { Check, Compass, Download, Filter, Info, Maximize2, MousePointerClick, Palette, Sparkles, X } from "lucide-react";
import {
  CHART_PALETTES,
  CHART_THEME_CHANGE_EVENT,
  CHART_THEME_STORAGE_KEY,
  applyChartPalette,
  loadDefaultChartTheme,
  normalizeHex,
  resolveChartPalette,
  saveDefaultChartTheme,
  type ChartThemePref,
} from "../lib/chartThemes";
import {
  buildDrilldownActions,
  extractChartClickDatum,
  type ChartClickDatum,
} from "../lib/drilldown";
import { formatBilingualLabel } from "../lib/labels";
import { UI_THEME_CHANGE_EVENT, type UiTheme } from "../lib/uiTheme";

interface EChartsCanvasProps {
  option: Record<string, unknown>;
  title: string;
  note?: string;
  isDynamic?: boolean;
  onDrilldown?: (prompt: string) => void;
  onCrossFilter?: (datum: ChartClickDatum) => void;
  drilldownDisabled?: boolean;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function estimateLabelUnits(text: string): number {
  let units = 0;
  for (const ch of text) {
    units += /[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]/.test(ch) ? 1.7 : 1;
  }
  return units;
}

function extractCategoryLabels(option: Record<string, unknown>): string[] {
  if (!isRecord(option.xAxis) || option.xAxis.type !== "category") return [];
  if (!Array.isArray(option.xAxis.data)) return [];
  return option.xAxis.data.map((d) => String(d ?? ""));
}

function hasBottomLegend(option: Record<string, unknown>): boolean {
  const legend = option.legend;
  if (!isRecord(legend)) return false;
  if (legend.show === false) return false;
  if (legend.top === "bottom" || legend.bottom !== undefined) return true;
  return Array.isArray(legend.data) && legend.data.length > 0 && legend.top === undefined;
}

function buildRenderOption(
  option: Record<string, unknown>,
  containerWidth: number,
  opts?: {
    forExport?: boolean;
    exportTitle?: string;
    exportSubtext?: string;
    themePref?: ChartThemePref;
    darkMode?: boolean;
  }
): {
  renderOption: Record<string, unknown>;
  headerTitle: string;
  headerSubtext: string;
  xAxisLabel: string;
  extraHeightMode: "normal" | "tall" | "xtall";
} {
  const titleObj = isRecord(option.title) ? option.title : undefined;
  const headerTitle =
    typeof titleObj?.text === "string" && titleObj.text.trim() ? titleObj.text.trim() : "";
  const headerSubtext =
    typeof titleObj?.subtext === "string" && titleObj.subtext.trim() ? titleObj.subtext.trim() : "";

  const forExport = Boolean(opts?.forExport);
  const renderOption: Record<string, unknown> = {
    ...option,
    ...(forExport ? { animation: false } : {}),
    title:
      forExport && (opts?.exportTitle || headerTitle)
        ? {
            show: true,
            text: opts?.exportTitle || headerTitle,
            subtext: opts?.exportSubtext || headerSubtext || undefined,
            left: 20,
            top: 14,
            textStyle: { fontSize: 16, fontWeight: 600, color: "#0f172a" },
            subtextStyle: { fontSize: 12, color: "#64748b" },
          }
        : { show: false },
  };

  const series = Array.isArray(option.series)
    ? option.series.map((s) => {
        if (!isRecord(s)) return s;
        if (typeof s.name === "string" && s.name.trim()) {
          return { ...s, name: formatBilingualLabel(s.name) };
        }
        return s;
      })
    : [];
  renderOption.series = series;

  if (isRecord(option.legend) && Array.isArray(option.legend.data)) {
    renderOption.legend = {
      ...option.legend,
      data: option.legend.data.map((item) =>
        typeof item === "string" ? formatBilingualLabel(item) : item
      ),
    };
  }

  if (Array.isArray(option.yAxis)) {
    renderOption.yAxis = option.yAxis.map((axis) =>
      isRecord(axis) && typeof axis.name === "string" && axis.name.trim()
        ? { ...axis, name: formatBilingualLabel(axis.name) }
        : axis
    );
  } else if (isRecord(option.yAxis) && typeof option.yAxis.name === "string" && option.yAxis.name.trim()) {
    renderOption.yAxis = {
      ...option.yAxis,
      name: formatBilingualLabel(option.yAxis.name),
    };
  }
  const isNoGrid = series.some(
    (s) =>
      isRecord(s) &&
      ["pie", "funnel", "radar", "sankey", "treemap", "sunburst", "gauge"].includes(
        String(s.type || "")
      )
  );
  const isHeatmap = series.some((s) => isRecord(s) && s.type === "heatmap");
  const isScatter = series.some((s) => isRecord(s) && s.type === "scatter");

  let extraHeightMode: "normal" | "tall" | "xtall" = "normal";
  let xAxisLabel = "";
  let hasValueXAxisName = false;

  if (!isNoGrid && option.xAxis) {
    let isRotated = false;
    let computedGridLeft: number | string = "3%";

    if (isScatter && isRecord(renderOption.tooltip) && !renderOption.tooltip.formatter) {
      const xName =
        isRecord(option.xAxis) && typeof option.xAxis.name === "string" ? option.xAxis.name : "X";
      const yName =
        isRecord(option.yAxis) && typeof option.yAxis.name === "string" ? option.yAxis.name : "Y";
      renderOption.tooltip = {
        ...renderOption.tooltip,
        formatter: (params: unknown) => {
          if (!isRecord(params)) return "";
          const name = typeof params.name === "string" ? params.name : "";
          const val = Array.isArray(params.value) ? params.value : [];
          return `${name}<br/>${xName}: ${val[0] ?? ""}<br/>${yName}: ${val[1] ?? ""}`;
        },
      };
    }

    if (isRecord(option.xAxis)) {
      const xAxis = { ...option.xAxis };
      if (typeof xAxis.name === "string" && xAxis.name.trim()) {
        const formattedAxisName = formatBilingualLabel(xAxis.name);
        if (xAxis.type === "category") {
          xAxisLabel = formattedAxisName;
          delete xAxis.name;
          delete xAxis.nameLocation;
          delete xAxis.nameGap;
        } else {
          xAxis.name = formattedAxisName;
          hasValueXAxisName = true;
        }
      }
      const labels = Array.isArray(xAxis.data) ? xAxis.data.map((d) => String(d ?? "")) : [];
      const hasComposite = labels.some((lbl) => lbl.includes(" · "));

      if (xAxis.type === "category" && labels.length > 0) {
        const existingLabel = isRecord(xAxis.axisLabel) ? { ...xAxis.axisLabel } : {};
        delete existingLabel.overflow;
        delete existingLabel.width;

        const maxDisplayUnits = Math.max(
          ...labels.map((lbl) => {
            if (!lbl.includes(" · ")) return estimateLabelUnits(lbl);
            const parts = lbl
              .split(" · ")
              .map((p) => p.trim())
              .filter(Boolean);
            return Math.max(
              estimateLabelUnits(parts.join("·")),
              ...parts.map((p) => estimateLabelUnits(p))
            );
          }),
          1
        );
        const usableWidth = Math.max(240, containerWidth - 96);
        const slotWidth = usableWidth / Math.max(labels.length, 1);

        const twoLineUnits = hasComposite
          ? Math.max(
              ...labels.map((lbl) => {
                const parts = lbl
                  .split(" · ")
                  .map((p) => p.trim())
                  .filter(Boolean);
                if (parts.length <= 1) return estimateLabelUnits(lbl);
                return Math.max(
                  estimateLabelUnits(parts[0]),
                  estimateLabelUnits(parts.slice(1).join(" · "))
                );
              }),
              1
            )
          : maxDisplayUnits;

        const horizontalFits = slotWidth >= twoLineUnits * 7.5 + 14;
        const formattedLabels = labels.map((lbl) => lbl.replace(/\s*·\s*/g, "·"));
        const singleLineUnits = Math.max(
          ...formattedLabels.map((lbl) => estimateLabelUnits(lbl)),
          1
        );

        let rotateDeg = 0;
        let labelFontSize = forExport ? 12 : 11;

        if (horizontalFits) {
          isRotated = false;
          rotateDeg = 0;
          xAxis.axisLabel = {
            ...existingLabel,
            rotate: 0,
            interval: 0,
            hideOverlap: true,
            fontSize: labelFontSize,
            lineHeight: forExport ? 16 : 14,
            margin: 10,
            formatter: hasComposite
              ? (val: string) => {
                  const parts = String(val ?? "")
                    .split(" · ")
                    .map((p) => p.trim())
                    .filter(Boolean);
                  if (parts.length <= 1) return String(val ?? "");
                  return `${parts[0]}\n${parts.slice(1).join(" · ")}`;
                }
              : existingLabel.formatter,
          };
        } else if (slotWidth >= 26) {
          isRotated = true;
          rotateDeg = singleLineUnits >= 16 ? 45 : 40;
          xAxis.axisLabel = {
            ...existingLabel,
            rotate: rotateDeg,
            interval: 0,
            hideOverlap: true,
            fontSize: labelFontSize,
            lineHeight: forExport ? 15 : 13,
            margin: 10,
            formatter: (val: string) => String(val ?? "").replace(/\s*·\s*/g, "·"),
          };
        } else {
          isRotated = true;
          rotateDeg = 45;
          labelFontSize = 10;
          delete existingLabel.interval;
          xAxis.axisLabel = {
            ...existingLabel,
            rotate: 45,
            hideOverlap: true,
            fontSize: 10,
            lineHeight: 13,
            margin: 10,
            formatter: (val: string) => String(val ?? "").replace(/\s*·\s*/g, "·"),
          };
        }

        if (isRotated && rotateDeg > 0) {
          const rad = (rotateDeg * Math.PI) / 180;
          const charPx = labelFontSize * 0.66;
          let maxLeftOverhang = 0;
          for (let i = 0; i < Math.min(3, formattedLabels.length); i++) {
            const projLeft = estimateLabelUnits(formattedLabels[i]) * charPx * Math.cos(rad);
            const availRightOfYAxis = (i + 0.5) * slotWidth;
            maxLeftOverhang = Math.max(maxLeftOverhang, projLeft - availRightOfYAxis);
          }
          const yAxisBuffer = 36;
          const computedLeft =
            Math.ceil(Math.max(0, maxLeftOverhang - yAxisBuffer)) + (forExport ? 28 : 16);
          const maxAllowedLeft = Math.round(containerWidth * (forExport ? 0.3 : 0.28));
          computedGridLeft = Math.max(forExport ? 36 : 16, Math.min(maxAllowedLeft, computedLeft));

          const maxVerticalDrop = Math.ceil(singleLineUnits * charPx * Math.sin(rad));
          if (maxVerticalDrop >= 115) {
            extraHeightMode = "xtall";
          } else if (singleLineUnits >= 8) {
            extraHeightMode = "tall";
          }
        }
      }
      if (hasValueXAxisName) {
        const axisNameColor = opts?.darkMode && !forExport ? "#94a3b8" : "#64748b";
        const prevNameStyle = isRecord(xAxis.nameTextStyle) ? xAxis.nameTextStyle : {};
        xAxis.nameLocation = xAxis.nameLocation ?? "middle";
        xAxis.nameGap = xAxis.nameGap ?? 26;
        xAxis.nameTextStyle = {
          ...prevNameStyle,
          fontSize: forExport ? 12 : 11,
          color: axisNameColor,
        };
      }
      renderOption.xAxis = xAxis;
    }

    if (forExport && xAxisLabel && isRecord(renderOption.title) && renderOption.title.show === true) {
      const prevSubtext =
        typeof renderOption.title.subtext === "string" ? renderOption.title.subtext.trim() : "";
      const axisText = `横轴：${xAxisLabel}`;
      renderOption.title = {
        ...renderOption.title,
        subtext: prevSubtext ? `${prevSubtext} · ${axisText}` : axisText,
      };
    }

    const existingGrid = isRecord(option.grid) ? option.grid : {};
    const legendAtBottom = hasBottomLegend(option);
    const hasExportSubtext = Boolean(opts?.exportSubtext || headerSubtext || xAxisLabel);
    const topPad = forExport
      ? hasExportSubtext
        ? 86
        : 66
      : isHeatmap
        ? 18
        : 40;
    let bottomPad = isHeatmap
      ? 62
      : legendAtBottom
        ? isRotated
          ? 48
          : 42
        : isRotated
          ? 20
          : 16;
    if (!isHeatmap && hasValueXAxisName) {
      bottomPad += 20;
      if (legendAtBottom) {
        const baseLegend = isRecord(renderOption.legend)
          ? renderOption.legend
          : isRecord(option.legend)
            ? option.legend
            : undefined;
        if (baseLegend) {
          const nextLegend = { ...baseLegend };
          delete nextLegend.top;
          nextLegend.bottom = 0;
          renderOption.legend = nextLegend;
        }
      }
    }

    renderOption.grid = {
      ...existingGrid,
      left: computedGridLeft,
      right: "4%",
      top: topPad,
      bottom: bottomPad,
      containLabel: true,
    };
  }

  const paletteApplied = opts?.themePref
    ? applyChartPalette(renderOption, opts.themePref)
    : renderOption;

  const finalOption: Record<string, unknown> =
    opts?.darkMode && !forExport
      ? (() => {
          const patchAxis = (axis: unknown): unknown => {
            if (Array.isArray(axis)) return axis.map(patchAxis);
            if (!isRecord(axis)) return axis;
            const prevLabel = isRecord(axis.axisLabel) ? axis.axisLabel : {};
            const prevName = isRecord(axis.nameTextStyle) ? axis.nameTextStyle : {};
            const prevSplit = isRecord(axis.splitLine) ? axis.splitLine : {};
            const prevSplitStyle = isRecord(prevSplit.lineStyle) ? prevSplit.lineStyle : {};
            const prevLine = isRecord(axis.axisLine) ? axis.axisLine : {};
            const prevLineStyle = isRecord(prevLine.lineStyle) ? prevLine.lineStyle : {};
            return {
              ...axis,
              axisLabel: { ...prevLabel, color: "#cbd5e1" },
              nameTextStyle: { ...prevName, color: "#94a3b8" },
              axisLine: { ...prevLine, lineStyle: { ...prevLineStyle, color: "#334155" } },
              splitLine: { ...prevSplit, lineStyle: { ...prevSplitStyle, color: "#1e293b" } },
            };
          };
          const prevLegend = isRecord(paletteApplied.legend) ? paletteApplied.legend : undefined;
          const prevTooltip = isRecord(paletteApplied.tooltip) ? paletteApplied.tooltip : undefined;
          return {
            ...paletteApplied,
            textStyle: {
              ...(isRecord(paletteApplied.textStyle) ? paletteApplied.textStyle : {}),
              color: "#cbd5e1",
            },
            ...(paletteApplied.xAxis ? { xAxis: patchAxis(paletteApplied.xAxis) } : {}),
            ...(paletteApplied.yAxis ? { yAxis: patchAxis(paletteApplied.yAxis) } : {}),
            ...(prevLegend
              ? {
                  legend: {
                    ...prevLegend,
                    textStyle: {
                      ...(isRecord(prevLegend.textStyle) ? prevLegend.textStyle : {}),
                      color: "#cbd5e1",
                    },
                  },
                }
              : {}),
            ...(prevTooltip
              ? {
                  tooltip: {
                    ...prevTooltip,
                    backgroundColor: "#0f172a",
                    borderColor: "#334155",
                    textStyle: {
                      ...(isRecord(prevTooltip.textStyle) ? prevTooltip.textStyle : {}),
                      color: "#e2e8f0",
                    },
                  },
                }
              : {}),
          };
        })()
      : paletteApplied;

  return { renderOption: finalOption, headerTitle, headerSubtext, xAxisLabel, extraHeightMode };
}

export function EChartsCanvas({
  option,
  title,
  note,
  isDynamic,
  onDrilldown,
  onCrossFilter,
  drilldownDisabled = false,
}: EChartsCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const modalContainerRef = useRef<HTMLDivElement | null>(null);
  const paletteRef = useRef<HTMLDivElement | null>(null);
  const modalPaletteRef = useRef<HTMLDivElement | null>(null);
  const onDrilldownRef = useRef(onDrilldown);
  const onCrossFilterRef = useRef(onCrossFilter);
  const displayTitleRef = useRef(title);
  const [containerWidth, setContainerWidth] = useState(640);
  const [modalWidth, setModalWidth] = useState(960);
  const [enlarged, setEnlarged] = useState(false);
  const [clickedDatum, setClickedDatum] = useState<ChartClickDatum | null>(null);
  const [globalTheme, setGlobalTheme] = useState<ChartThemePref>(() => loadDefaultChartTheme());
  const [localOverride, setLocalOverride] = useState<ChartThemePref | null>(null);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [modalPaletteOpen, setModalPaletteOpen] = useState(false);
  const [darkMode, setDarkMode] = useState<boolean>(
    () => typeof document !== "undefined" && document.documentElement.classList.contains("dark")
  );

  useEffect(() => {
    const onUiTheme = (e: Event) => {
      const detail = (e as CustomEvent<UiTheme>).detail;
      setDarkMode(detail === "dark");
    };
    window.addEventListener(UI_THEME_CHANGE_EVENT, onUiTheme);
    return () => window.removeEventListener(UI_THEME_CHANGE_EVENT, onUiTheme);
  }, []);

  const activeTheme = localOverride ?? globalTheme;
  const activePalette = useMemo(() => resolveChartPalette(activeTheme), [activeTheme]);
  const customHex = normalizeHex(
    activeTheme.id === "custom" ? activeTheme.customColor : activePalette.colors[0]
  );

  useEffect(() => {
    const onThemeChange = (e: Event) => {
      const detail = (e as CustomEvent<ChartThemePref>).detail;
      if (detail && typeof detail.id === "string") {
        setGlobalTheme(detail);
      } else {
        setGlobalTheme(loadDefaultChartTheme());
      }
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === CHART_THEME_STORAGE_KEY) {
        setGlobalTheme(loadDefaultChartTheme());
      }
    };
    window.addEventListener(CHART_THEME_CHANGE_EVENT, onThemeChange);
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener(CHART_THEME_CHANGE_EVENT, onThemeChange);
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  useEffect(() => {
    if (!paletteOpen && !modalPaletteOpen) return;
    const onMouseDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (paletteOpen && paletteRef.current && !paletteRef.current.contains(target)) {
        setPaletteOpen(false);
      }
      if (
        modalPaletteOpen &&
        modalPaletteRef.current &&
        !modalPaletteRef.current.contains(target)
      ) {
        setModalPaletteOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setPaletteOpen(false);
        setModalPaletteOpen(false);
      }
    };
    document.addEventListener("mousedown", onMouseDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [paletteOpen, modalPaletteOpen]);

  const { renderOption, headerTitle, headerSubtext, xAxisLabel, extraHeightMode } = useMemo(
    () => buildRenderOption(option, containerWidth, { themePref: activeTheme, darkMode }),
    [option, containerWidth, activeTheme, darkMode]
  );
  const modalRenderOption = useMemo(
    () =>
      buildRenderOption(option, modalWidth, { themePref: activeTheme, darkMode }).renderOption,
    [option, modalWidth, activeTheme, darkMode]
  );
  const displayTitle = headerTitle || title;

  useEffect(() => {
    onDrilldownRef.current = onDrilldown;
  }, [onDrilldown]);

  useEffect(() => {
    onCrossFilterRef.current = onCrossFilter;
  }, [onCrossFilter]);

  useEffect(() => {
    displayTitleRef.current = displayTitle;
  }, [displayTitle]);

  useEffect(() => {
    setClickedDatum(null);
  }, [option]);

  const handleDrilldownAction = (prompt: string) => {
    if (!onDrilldown || drilldownDisabled) return;
    setClickedDatum(null);
    setEnlarged(false);
    onDrilldown(prompt);
  };

  const hasClickAction = Boolean(onDrilldown || onCrossFilter);

  const renderDrilldownBar = () => {
    if (!hasClickAction || !clickedDatum) return null;
    const actions = onDrilldown ? buildDrilldownActions(clickedDatum) : [];
    return (
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-indigo-200 bg-indigo-50/70 px-3 py-2 text-xs">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-indigo-900">
          <Compass className="h-3.5 w-3.5 shrink-0 text-indigo-600" />
          <span className="font-medium">已选中：</span>
          <span className="max-w-[200px] truncate rounded bg-white px-1.5 py-0.5 font-semibold text-indigo-700 ring-1 ring-indigo-200">
            {clickedDatum.name}
          </span>
          {clickedDatum.seriesName && (
            <span className="text-[11px] text-indigo-700/80">
              · {clickedDatum.seriesName}
            </span>
          )}
          {clickedDatum.value && (
            <span className="font-mono text-[11px] text-indigo-700">
              ({clickedDatum.value})
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {onCrossFilter && (
            <button
              type="button"
              disabled={drilldownDisabled}
              onClick={() => {
                const datum = clickedDatum;
                setClickedDatum(null);
                setEnlarged(false);
                onCrossFilter(datum);
              }}
              className="inline-flex items-center gap-1 rounded-md bg-indigo-600 px-2.5 py-1 text-[11px] font-medium text-white transition hover:bg-indigo-500 disabled:opacity-50"
            >
              <Filter className="h-3 w-3" />
              联动筛选看板
            </button>
          )}
          {actions.map((act) => (
            <button
              key={act.key}
              type="button"
              disabled={drilldownDisabled}
              onClick={() => handleDrilldownAction(act.prompt)}
              className="rounded-md border border-indigo-200 bg-white px-2.5 py-1 text-[11px] font-medium text-indigo-700 transition hover:bg-indigo-100 disabled:opacity-50"
            >
              {act.label}
            </button>
          ))}
          <button
            type="button"
            onClick={() => setClickedDatum(null)}
            className="rounded-md p-1 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
            aria-label="关闭下钻菜单"
            title="关闭"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    );
  };

  const renderPalettePopover = (onClose: () => void) => (
    <div
      className="absolute right-0 top-full z-30 mt-1.5 w-64 rounded-xl border border-slate-200 bg-white p-3 shadow-xl"
      onClick={(e) => e.stopPropagation()}
    >
      <div className="mb-2 flex items-center justify-between">
        <span className="text-xs font-semibold text-slate-800">图表配色</span>
        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-500">
          {localOverride ? "仅当前图" : "全局默认"}
        </span>
      </div>
      <div className="space-y-1">
        {CHART_PALETTES.map((pal) => {
          const isSelected = activeTheme.id === pal.id;
          return (
            <button
              key={pal.id}
              type="button"
              onClick={() => setLocalOverride({ id: pal.id })}
              className={`flex w-full items-center justify-between rounded-lg px-2 py-1.5 text-left text-xs transition ${
                isSelected
                  ? "bg-indigo-50 text-indigo-700 ring-1 ring-indigo-200"
                  : "text-slate-700 hover:bg-slate-50"
              }`}
            >
              <span className="flex items-center gap-1.5 font-medium">
                {pal.label}
                {isSelected && <Check className="h-3 w-3 text-indigo-600" />}
              </span>
              <span className="flex items-center gap-1">
                {pal.colors.slice(0, 5).map((c) => (
                  <span
                    key={c}
                    className="h-3 w-3 rounded-full ring-1 ring-black/10"
                    style={{ backgroundColor: c }}
                  />
                ))}
              </span>
            </button>
          );
        })}
      </div>

      <div className="mt-2.5 flex items-center justify-between rounded-lg border border-slate-200 bg-slate-50/70 px-2.5 py-1.5">
        <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-700">
          <input
            type="color"
            value={customHex}
            onChange={(e) => setLocalOverride({ id: "custom", customColor: e.target.value })}
            className="h-5 w-6 cursor-pointer rounded border-0 bg-transparent p-0"
            aria-label="自定义主色"
          />
          <span className="font-medium">自定义主色</span>
        </label>
        <span className="font-mono text-[11px] text-slate-500">{customHex}</span>
      </div>

      <div className="mt-2.5 flex items-center justify-between gap-2 border-t border-slate-100 pt-2">
        <button
          type="button"
          onClick={() => {
            saveDefaultChartTheme(activeTheme);
            setGlobalTheme(activeTheme);
            setLocalOverride(null);
            onClose();
          }}
          className="flex-1 rounded-lg bg-slate-900 px-2 py-1.5 text-[11px] font-medium text-white transition hover:bg-slate-800"
        >
          设为全局默认
        </button>
        {(activeTheme.id !== "default" || localOverride !== null) && (
          <button
            type="button"
            onClick={() => {
              if (globalTheme.id === "default") {
                setLocalOverride(null);
              } else {
                setLocalOverride({ id: "default" });
              }
            }}
            className="rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-[11px] font-medium text-slate-600 hover:bg-slate-50"
          >
            恢复默认
          </button>
        )}
      </div>
    </div>
  );

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const updateWidth = (w: number) => {
      if (w <= 0) return;
      const bucketed = Math.max(280, Math.round(w / 40) * 40);
      setContainerWidth((prev) => (prev === bucketed ? prev : bucketed));
    };

    const chart = echarts.init(el);
    updateWidth(el.clientWidth);
    try {
      chart.setOption(renderOption, true);
    } catch (err) {
      console.warn("ECharts render fallback:", err);
    }

    chart.on("click", (params: unknown) => {
      if (!onDrilldownRef.current && !onCrossFilterRef.current) return;
      const datum = extractChartClickDatum(params, displayTitleRef.current);
      if (datum) setClickedDatum(datum);
    });

    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect?.width ?? el.clientWidth;
      updateWidth(width);
      chart.resize();
    });
    observer.observe(el);

    return () => {
      observer.disconnect();
      chart.dispose();
    };
  }, [renderOption]);

  useEffect(() => {
    if (!enlarged) return;
    const el = modalContainerRef.current;
    if (!el) return;

    const updateModalWidth = (w: number) => {
      if (w <= 0) return;
      const bucketed = Math.max(480, Math.round(w / 40) * 40);
      setModalWidth((prev) => (prev === bucketed ? prev : bucketed));
    };

    const chart = echarts.init(el);
    updateModalWidth(el.clientWidth);
    try {
      chart.setOption(modalRenderOption, true);
    } catch (err) {
      console.warn("ECharts modal render fallback:", err);
    }

    chart.on("click", (params: unknown) => {
      if (!onDrilldownRef.current && !onCrossFilterRef.current) return;
      const datum = extractChartClickDatum(params, displayTitleRef.current);
      if (datum) setClickedDatum(datum);
    });

    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect?.width ?? el.clientWidth;
      updateModalWidth(width);
      chart.resize();
    });
    observer.observe(el);

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setEnlarged(false);
    };
    window.addEventListener("keydown", onKeyDown);

    return () => {
      window.removeEventListener("keydown", onKeyDown);
      observer.disconnect();
      chart.dispose();
    };
  }, [enlarged, modalRenderOption]);

  const handleExportPng = () => {
    const catLabels = extractCategoryLabels(option);
    const labelCount = catLabels.length;
    const maxUnits = Math.max(
      ...catLabels.map((lbl) => estimateLabelUnits(lbl.replace(/\s*·\s*/g, "·"))),
      1
    );
    const exportWidth = Math.min(2000, Math.max(1280, labelCount * 100 + Math.ceil(maxUnits * 5)));
    const exportHeight = Math.min(
      920,
      Math.max(660, 480 + Math.ceil(maxUnits * 7.5 * Math.SQRT1_2) + 60)
    );

    const offscreen = document.createElement("div");
    offscreen.style.position = "fixed";
    offscreen.style.left = "-99999px";
    offscreen.style.top = "0";
    offscreen.style.width = `${exportWidth}px`;
    offscreen.style.height = `${exportHeight}px`;
    document.body.appendChild(offscreen);

    let tempChart: ECharts | null = null;
    try {
      tempChart = echarts.init(offscreen, undefined, {
        width: exportWidth,
        height: exportHeight,
      });
      const { renderOption: exportOpt } = buildRenderOption(option, exportWidth, {
        forExport: true,
        exportTitle: displayTitle,
        exportSubtext: headerSubtext,
        themePref: activeTheme,
      });
      tempChart.setOption(exportOpt, true);
      const dataUrl = tempChart.getDataURL({
        type: "png",
        pixelRatio: 2,
        backgroundColor: "#ffffff",
      });
      const link = document.createElement("a");
      link.href = dataUrl;
      link.download = `${displayTitle || "metricpilot-chart"}.png`;
      link.click();
    } finally {
      tempChart?.dispose();
      offscreen.remove();
    }
  };

  return (
    <>
      <div className="rounded-lg border border-slate-200 bg-white p-3">
        <div className="mb-2 flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              {displayTitle && (
                <div className="break-words text-sm font-semibold leading-snug text-slate-800">
                  {displayTitle}
                </div>
              )}
              {isDynamic && (
                <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-violet-50 px-2 py-0.5 text-[10px] font-medium text-violet-700 ring-1 ring-violet-200/70">
                  <Sparkles className="h-2.5 w-2.5" />
                  AI 动态绘图
                </span>
              )}
              {onDrilldown && (
                <span
                  className="inline-flex shrink-0 items-center gap-1 rounded-full bg-indigo-50/70 px-2 py-0.5 text-[10px] font-medium text-indigo-700 ring-1 ring-indigo-200/70"
                  title="点击柱体、折线点或扇区即可快捷发起下钻追问"
                >
                  <MousePointerClick className="h-2.5 w-2.5" />
                  点击图表可下钻
                </span>
              )}
            </div>
            {headerSubtext && (
              <div className="mt-0.5 text-[11px] text-slate-500">{headerSubtext}</div>
            )}
            {note && (
              <div className="mt-1 inline-flex items-center gap-1 rounded bg-slate-50 px-2 py-0.5 text-[11px] text-slate-600 ring-1 ring-slate-200/70">
                <Info className="h-3 w-3 shrink-0 text-indigo-500" />
                <span>{note}</span>
              </div>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            <div ref={paletteRef} className="relative">
              <button
                type="button"
                onClick={() => setPaletteOpen((v) => !v)}
                className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                title="切换图表配色"
                aria-label="切换图表配色"
              >
                <Palette className="h-3 w-3" />
                <span
                  className="h-2.5 w-2.5 rounded-full ring-1 ring-black/10"
                  style={{ backgroundColor: activePalette.colors[0] }}
                />
                配色
              </button>
              {paletteOpen && renderPalettePopover(() => setPaletteOpen(false))}
            </div>
            <button
              type="button"
              onClick={() => setEnlarged(true)}
              className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900"
              title="放大查看图表"
            >
              <Maximize2 className="h-3 w-3" />
              放大
            </button>
            <button
              type="button"
              onClick={handleExportPng}
              className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900"
              title="导出宽幅高清 PNG"
            >
              <Download className="h-3 w-3" />
              PNG
            </button>
          </div>
        </div>
        <div
          ref={containerRef}
          className={`w-full ${onDrilldown ? "cursor-pointer" : ""} ${
            extraHeightMode === "xtall"
              ? "h-[430px]"
              : extraHeightMode === "tall"
                ? "h-96"
                : "h-80"
          }`}
        />
        {xAxisLabel && (
          <div className="mt-1 px-2 text-center text-[11px] leading-snug text-slate-500">
            <span className="font-medium text-slate-400">横轴：</span>
            {xAxisLabel}
          </div>
        )}
        {renderDrilldownBar()}
      </div>

      {enlarged && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-[1px]"
          onClick={() => setEnlarged(false)}
        >
          <div
            className="flex w-full max-w-6xl flex-col rounded-2xl border border-slate-200 bg-white p-5 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-3 flex items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="text-base font-semibold text-slate-900">
                  {displayTitle || "图表详情"}
                </div>
                {headerSubtext && (
                  <div className="mt-0.5 text-xs text-slate-500">{headerSubtext}</div>
                )}
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <div ref={modalPaletteRef} className="relative">
                  <button
                    type="button"
                    onClick={() => setModalPaletteOpen((v) => !v)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    title="切换图表配色"
                  >
                    <Palette className="h-3.5 w-3.5" />
                    <span
                      className="h-2.5 w-2.5 rounded-full ring-1 ring-black/10"
                      style={{ backgroundColor: activePalette.colors[0] }}
                    />
                    配色
                  </button>
                  {modalPaletteOpen && renderPalettePopover(() => setModalPaletteOpen(false))}
                </div>
                <button
                  type="button"
                  onClick={handleExportPng}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  <Download className="h-3.5 w-3.5" />
                  导出高清 PNG
                </button>
                <button
                  type="button"
                  onClick={() => setEnlarged(false)}
                  className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                  aria-label="关闭放大视图"
                >
                  <X className="h-5 w-5" />
                </button>
              </div>
            </div>
            <div
              ref={modalContainerRef}
              className={`h-[520px] w-full ${onDrilldown ? "cursor-pointer" : ""}`}
            />
            {xAxisLabel && (
              <div className="mt-1 px-2 text-center text-[11px] leading-snug text-slate-500">
                <span className="font-medium text-slate-400">横轴：</span>
                {xAxisLabel}
              </div>
            )}
            {renderDrilldownBar()}
          </div>
        </div>
      )}
    </>
  );
}
