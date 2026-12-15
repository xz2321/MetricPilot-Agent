import { useEffect, useMemo, useRef } from "react";
import * as echarts from "echarts";
import { Download } from "lucide-react";

interface EChartsCanvasProps {
  option: Record<string, unknown>;
  title: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function buildRenderOption(option: Record<string, unknown>): {
  renderOption: Record<string, unknown>;
  headerTitle: string;
  headerSubtext: string;
} {
  const titleObj = isRecord(option.title) ? option.title : undefined;
  const headerTitle =
    typeof titleObj?.text === "string" && titleObj.text.trim() ? titleObj.text.trim() : "";
  const headerSubtext =
    typeof titleObj?.subtext === "string" && titleObj.subtext.trim() ? titleObj.subtext.trim() : "";

  const renderOption: Record<string, unknown> = {
    ...option,
    title: { show: false },
  };

  const series = Array.isArray(option.series) ? option.series : [];
  const isPie = series.some((s) => isRecord(s) && s.type === "pie");

  if (!isPie && option.xAxis) {
    const existingGrid = isRecord(option.grid) ? option.grid : {};
    renderOption.grid = {
      ...existingGrid,
      top: 38,
    };

    if (isRecord(option.xAxis)) {
      const xAxis = { ...option.xAxis };
      const labels = Array.isArray(xAxis.data) ? xAxis.data.map((d) => String(d ?? "")) : [];
      const hasComposite = labels.some((lbl) => lbl.includes(" · "));
      if (xAxis.type === "category") {
        const existingLabel = isRecord(xAxis.axisLabel) ? { ...xAxis.axisLabel } : {};
        delete existingLabel.overflow;
        delete existingLabel.width;
        if (hasComposite) {
          xAxis.axisLabel = {
            ...existingLabel,
            interval: 0,
            rotate: labels.length >= 6 ? 20 : 0,
            fontSize: 10,
            lineHeight: 13,
            formatter: (val: string) => {
              const parts = String(val ?? "")
                .split(" · ")
                .map((p) => p.trim())
                .filter(Boolean);
              if (parts.length <= 1) return String(val ?? "");
              return `${parts[0]}\n${parts.slice(1).join(" · ")}`;
            },
          };
        } else if (Object.keys(existingLabel).length > 0) {
          xAxis.axisLabel = existingLabel;
        }
      }
      renderOption.xAxis = xAxis;
    }
  }

  return { renderOption, headerTitle, headerSubtext };
}

export function EChartsCanvas({ option, title }: EChartsCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const { renderOption, headerTitle, headerSubtext } = useMemo(
    () => buildRenderOption(option),
    [option]
  );
  const displayTitle = headerTitle || title;

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const chart = echarts.init(el);
    chartRef.current = chart;
    chart.setOption(renderOption, true);

    const observer = new ResizeObserver(() => {
      chart.resize();
    });
    observer.observe(el);

    return () => {
      observer.disconnect();
      chart.dispose();
      chartRef.current = null;
    };
  }, [renderOption]);

  const handleExportPng = () => {
    const chart = chartRef.current;
    if (!chart) return;
    const dataUrl = chart.getDataURL({
      type: "png",
      pixelRatio: 2,
      backgroundColor: "#ffffff",
    });
    const link = document.createElement("a");
    link.href = dataUrl;
    link.download = `${displayTitle || "metricpilot-chart"}.png`;
    link.click();
  };

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-3">
      <div className="mb-2 flex items-start justify-between gap-2">
        <div className="min-w-0">
          {displayTitle && (
            <div className="break-words text-sm font-semibold leading-snug text-slate-800">
              {displayTitle}
            </div>
          )}
          {headerSubtext && (
            <div className="mt-0.5 text-[11px] text-slate-500">{headerSubtext}</div>
          )}
        </div>
        <button
          type="button"
          onClick={handleExportPng}
          className="inline-flex shrink-0 items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900"
          title="导出图表 PNG"
        >
          <Download className="h-3 w-3" />
          PNG
        </button>
      </div>
      <div ref={containerRef} className="h-80 w-full" />
    </div>
  );
}
