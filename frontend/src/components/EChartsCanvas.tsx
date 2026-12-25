import { useEffect, useMemo, useRef, useState } from "react";
import type { ECharts } from "echarts/core";
import echarts from "../lib/echarts";
import { Download, Info, Maximize2, Sparkles, X } from "lucide-react";
import { formatBilingualLabel } from "../lib/labels";

interface EChartsCanvasProps {
  option: Record<string, unknown>;
  title: string;
  note?: string;
  isDynamic?: boolean;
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
  opts?: { forExport?: boolean; exportTitle?: string; exportSubtext?: string }
): {
  renderOption: Record<string, unknown>;
  headerTitle: string;
  headerSubtext: string;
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
        xAxis.name = formatBilingualLabel(xAxis.name);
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
      renderOption.xAxis = xAxis;
    }

    const existingGrid = isRecord(option.grid) ? option.grid : {};
    const legendAtBottom = hasBottomLegend(option);
    const hasExportSubtext = Boolean(opts?.exportSubtext || headerSubtext);
    const topPad = forExport
      ? hasExportSubtext
        ? 86
        : 66
      : isHeatmap
        ? 18
        : 40;
    const bottomPad = legendAtBottom ? (isRotated ? 54 : 44) : isRotated ? 24 : 18;

    renderOption.grid = {
      ...existingGrid,
      left: computedGridLeft,
      right: "4%",
      top: topPad,
      bottom: bottomPad,
      containLabel: true,
    };
  }

  return { renderOption, headerTitle, headerSubtext, extraHeightMode };
}

export function EChartsCanvas({ option, title, note, isDynamic }: EChartsCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const modalContainerRef = useRef<HTMLDivElement | null>(null);
  const [containerWidth, setContainerWidth] = useState(640);
  const [modalWidth, setModalWidth] = useState(960);
  const [enlarged, setEnlarged] = useState(false);

  const { renderOption, headerTitle, headerSubtext, extraHeightMode } = useMemo(
    () => buildRenderOption(option, containerWidth),
    [option, containerWidth]
  );
  const modalRenderOption = useMemo(
    () => buildRenderOption(option, modalWidth).renderOption,
    [option, modalWidth]
  );
  const displayTitle = headerTitle || title;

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
          className={`w-full ${
            extraHeightMode === "xtall"
              ? "h-[430px]"
              : extraHeightMode === "tall"
                ? "h-96"
                : "h-80"
          }`}
        />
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
            <div ref={modalContainerRef} className="h-[520px] w-full" />
          </div>
        </div>
      )}
    </>
  );
}
