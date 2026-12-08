import { useEffect, useRef } from "react";
import * as echarts from "echarts";
import { Download } from "lucide-react";

interface EChartsCanvasProps {
  option: Record<string, unknown>;
  title: string;
}

export function EChartsCanvas({ option, title }: EChartsCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const chart = echarts.init(el);
    chartRef.current = chart;
    chart.setOption(option, true);

    const observer = new ResizeObserver(() => {
      chart.resize();
    });
    observer.observe(el);

    return () => {
      observer.disconnect();
      chart.dispose();
      chartRef.current = null;
    };
  }, [option]);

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
    link.download = `${title || "metricpilot-chart"}.png`;
    link.click();
  };

  return (
    <div className="relative rounded-lg border border-slate-200 bg-white p-3">
      <button
        type="button"
        onClick={handleExportPng}
        className="absolute right-3 top-3 z-10 inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white/90 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900"
        title="导出图表 PNG"
      >
        <Download className="h-3 w-3" />
        PNG
      </button>
      <div ref={containerRef} className="h-72 w-full" />
    </div>
  );
}
