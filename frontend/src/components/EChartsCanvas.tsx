import { useEffect, useMemo, useRef, useState } from "react";
import type { ECharts } from "echarts/core";
import echarts from "../lib/echarts";
import {
  Compass,
  Download,
  Filter,
  Info,
  Maximize2,
  MousePointerClick,
  Palette,
  Sparkles,
  X,
} from "lucide-react";
import {
  buildRenderOption,
  estimateLabelUnits,
  extractCategoryLabels,
  extractToggleableSeriesNames,
  filterOptionSeries,
} from "../lib/chartLayout";
import {
  CHART_THEME_CHANGE_EVENT,
  CHART_THEME_STORAGE_KEY,
  loadDefaultChartTheme,
  normalizeHex,
  resolveChartPalette,
  type ChartThemePref,
} from "../lib/chartThemes";
import {
  buildDrilldownActions,
  extractChartClickDatum,
  type ChartClickDatum,
} from "../lib/drilldown";
import { formatBilingualLabel } from "../lib/labels";
import { UI_THEME_CHANGE_EVENT, type UiTheme } from "../lib/uiTheme";
import { ChartPalettePopover } from "./ChartPalettePopover";

interface EChartsCanvasProps {
  option: Record<string, unknown>;
  title: string;
  note?: string;
  isDynamic?: boolean;
  onDrilldown?: (prompt: string) => void;
  onCrossFilter?: (datum: ChartClickDatum) => void;
  drilldownDisabled?: boolean;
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
  const [hiddenSeries, setHiddenSeries] = useState<Set<string>>(() => new Set());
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

  const toggleableSeries = useMemo(() => extractToggleableSeriesNames(option), [option]);
  const filteredOption = useMemo(
    () => filterOptionSeries(option, hiddenSeries),
    [option, hiddenSeries]
  );

  const { renderOption, headerTitle, headerSubtext, xAxisLabel, extraHeightMode } = useMemo(
    () => buildRenderOption(filteredOption, containerWidth, { themePref: activeTheme, darkMode }),
    [filteredOption, containerWidth, activeTheme, darkMode]
  );
  const modalRenderOption = useMemo(
    () =>
      buildRenderOption(filteredOption, modalWidth, { themePref: activeTheme, darkMode })
        .renderOption,
    [filteredOption, modalWidth, activeTheme, darkMode]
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
    setHiddenSeries(new Set());
  }, [option]);

  const toggleSeriesName = (rawName: string) => {
    setHiddenSeries((prev) => {
      const next = new Set(prev);
      if (next.has(rawName)) {
        next.delete(rawName);
      } else {
        const visibleCount = toggleableSeries.filter((n) => !prev.has(n)).length;
        if (visibleCount <= 1) return prev;
        next.add(rawName);
      }
      return next;
    });
  };

  const renderSeriesFilterBar = () => {
    if (toggleableSeries.length < 2) return null;
    return (
      <div className="mb-2 flex flex-wrap items-center gap-1.5 text-[10px]">
        <span className="text-slate-400">指标：</span>
        {toggleableSeries.map((rawName) => {
          const isHidden = hiddenSeries.has(rawName);
          return (
            <button
              key={rawName}
              type="button"
              onClick={() => toggleSeriesName(rawName)}
              title={isHidden ? "点击显示该指标" : "点击隐藏该指标（自动重算 Y 轴刻度）"}
              className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-medium transition ${
                isHidden
                  ? "border-slate-200 bg-slate-50 text-slate-400 line-through hover:bg-slate-100"
                  : "border-indigo-200 bg-indigo-50/70 text-indigo-700 hover:bg-indigo-100"
              }`}
            >
              {formatBilingualLabel(rawName)}
            </button>
          );
        })}
        {hiddenSeries.size > 0 && (
          <button
            type="button"
            onClick={() => setHiddenSeries(new Set())}
            className="rounded px-1.5 py-0.5 text-slate-500 underline hover:text-indigo-600"
          >
            显示全部
          </button>
        )}
      </div>
    );
  };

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
            <span className="text-[11px] text-indigo-700/80">· {clickedDatum.seriesName}</span>
          )}
          {clickedDatum.value && (
            <span className="font-mono text-[11px] text-indigo-700">({clickedDatum.value})</span>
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
    const catLabels = extractCategoryLabels(filteredOption);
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
      const { renderOption: exportOpt } = buildRenderOption(filteredOption, exportWidth, {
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
              {paletteOpen && (
                <ChartPalettePopover
                  activeTheme={activeTheme}
                  globalTheme={globalTheme}
                  localOverride={localOverride}
                  customHex={customHex}
                  onSelectLocal={setLocalOverride}
                  onSaveGlobal={(pref) => {
                    setGlobalTheme(pref);
                    setLocalOverride(null);
                  }}
                  onClose={() => setPaletteOpen(false)}
                />
              )}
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
        {renderSeriesFilterBar()}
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
                  {modalPaletteOpen && (
                    <ChartPalettePopover
                      activeTheme={activeTheme}
                      globalTheme={globalTheme}
                      localOverride={localOverride}
                      customHex={customHex}
                      onSelectLocal={setLocalOverride}
                      onSaveGlobal={(pref) => {
                        setGlobalTheme(pref);
                        setLocalOverride(null);
                      }}
                      onClose={() => setModalPaletteOpen(false)}
                    />
                  )}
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
            {renderSeriesFilterBar()}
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
