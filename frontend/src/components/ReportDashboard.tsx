import { useState } from "react";
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  BarChart3,
  BookmarkCheck,
  BookmarkPlus,
  CheckCircle2,
  Code2,
  Compass,
  Download,
  FileSpreadsheet,
  FlaskConical,
  HelpCircle,
  Lightbulb,
  Maximize2,
  Minimize2,
  Printer,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Table2,
  TrendingUp,
  Zap,
} from "lucide-react";
import { exportReportXlsx, refreshSavedReport, saveReport } from "../lib/api";
import { formatCellValue } from "../lib/format";
import type { ReportPayload, ReportSection, SavedReportDetail } from "../types/api";
import { EChartsCanvas } from "./EChartsCanvas";

interface ReportDashboardProps {
  report: ReportPayload;
  streaming?: boolean;
  isBusy: boolean;
  knowledgeBaseId?: string;
  onSaved?: (detail: SavedReportDetail) => void;
  onRefreshed?: (detail: SavedReportDetail) => void;
  onFollowUp: (prompt: string) => void;
}

function buildCustomChartOption(
  rows: Array<Record<string, unknown>>,
  cols: string[],
  title: string,
  kind: "bar" | "line" | "pie"
): Record<string, unknown> | null {
  if (!rows.length || cols.length < 2) return null;
  const numCols = cols.filter((c) => {
    const val = rows[0]?.[c];
    return typeof val === "number" || (typeof val === "string" && val.trim() !== "" && !Number.isNaN(Number(val)));
  });
  const nonNumCols = cols.filter((c) => !numCols.includes(c));
  const xCols = nonNumCols.length ? nonNumCols.slice(0, 3) : [cols[0]];
  const formatX = (r: Record<string, unknown>) =>
    xCols
      .map((c) => String(r[c] ?? "").trim())
      .filter(Boolean)
      .join(" · ") || "未知";
  const metricCols = numCols.filter((c) => !xCols.includes(c));
  if (!metricCols.length) return null;

  const plotRows = rows.slice(0, 12);

  if (kind === "pie") {
    const m = metricCols[0];
    return {
      title: { text: title, left: "center" },
      tooltip: { trigger: "item", formatter: "{b}: {c} ({d}%)" },
      legend: { type: "scroll", orient: "horizontal", bottom: 0 },
      series: [
        {
          name: m,
          type: "pie",
          center: ["50%", "44%"],
          radius: ["36%", "58%"],
          data: plotRows.map((r) => ({
            name: formatX(r),
            value: Number(r[m]) || 0,
          })),
        },
      ],
    };
  }

  const xLabels = plotRows.map(formatX);
  return {
    title: {
      text: title,
      left: "left",
      ...(rows.length > 12 ? { subtext: `展示前 12 项（共 ${rows.length} 项）` } : {}),
    },
    tooltip: { trigger: "axis" },
    legend: metricCols.length > 1 ? { data: metricCols.slice(0, 3), top: "bottom" } : undefined,
    grid: {
      left: "4%",
      right: "4%",
      top: rows.length > 12 ? 86 : 66,
      bottom: metricCols.length > 1 ? 52 : 44,
      containLabel: true,
    },
    xAxis: {
      type: "category",
      data: xLabels,
      boundaryGap: kind !== "line",
      axisLabel: {
        interval: 0,
        rotate: plotRows.length >= 6 ? 22 : 0,
      },
    },
    yAxis: { type: "value" },
    series: metricCols.slice(0, 3).map((m) => ({
      name: m,
      type: kind,
      smooth: kind === "line",
      data: plotRows.map((r) => Number(r[m]) || 0),
    })),
  };
}

function SectionCard({
  section,
  highlighted = false,
  isBusy,
  onFollowUp,
}: {
  section: ReportSection;
  highlighted?: boolean;
  isBusy: boolean;
  onFollowUp: (prompt: string) => void;
}) {
  const hasChart = Boolean(section.chart && section.chart.chart_type !== "table_only");
  const [selectedTab, setTab] = useState<"chart" | "table" | "sql" | null>(null);
  const [chartOverride, setChartOverride] = useState<"auto" | "bar" | "line" | "pie">("auto");
  const tab = selectedTab ?? (section.kind === "chart" && hasChart ? "chart" : "table");
  const [showKpiSql, setShowKpiSql] = useState(false);

  const cols =
    section.columns && section.columns.length > 0
      ? section.columns
      : section.rows && section.rows.length > 0
        ? Object.keys(section.rows[0])
        : [];

  const colSpanClass =
    section.span === "full" || section.kind === "kpi" ? "lg:col-span-2" : "lg:col-span-1";

  if (section.status === "loading") {
    return (
      <div
        className={`${colSpanClass} rounded-xl border border-slate-200 bg-white p-4 shadow-xs`}
      >
        <div className="flex items-center justify-between">
          <div className="text-sm font-semibold text-slate-800">{section.title}</div>
          <span className="inline-flex items-center rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-600">
            SQL 取数与计算中...
          </span>
        </div>
        <div className="mt-4 space-y-2.5 animate-pulse">
          <div className="h-4 w-2/3 rounded bg-slate-100" />
          <div className="h-36 w-full rounded-lg bg-slate-100" />
        </div>
      </div>
    );
  }

  if (section.kind === "kpi") {
    return (
      <div
        className={`${colSpanClass} rounded-xl border border-slate-200 bg-white p-4 shadow-xs`}
      >
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <TrendingUp className="h-4 w-4 text-indigo-600" />
            <h4 className="text-sm font-semibold text-slate-900">{section.title}</h4>
          </div>
          {section.sql && (
            <button
              type="button"
              onClick={() => setShowKpiSql((v) => !v)}
              className="print:hidden inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-0.5 text-[11px] text-slate-500 hover:bg-slate-50 hover:text-slate-800"
            >
              <Code2 className="h-3 w-3" />
              {showKpiSql ? "收起 SQL" : "查看口径 SQL"}
            </button>
          )}
        </div>

        {section.status === "error" ? (
          <div className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{section.error || "指标卡片执行失败"}</span>
          </div>
        ) : section.kpis && section.kpis.length > 0 ? (
          <div
            className={`grid grid-cols-2 gap-3 sm:grid-cols-3 ${
              section.kpis.length === 4
                ? "lg:grid-cols-4"
                : section.kpis.length === 5
                  ? "lg:grid-cols-5"
                  : section.kpis.length === 6
                    ? "lg:grid-cols-3"
                    : "lg:grid-cols-4"
            }`}
          >
            {section.kpis.map((item) => (
              <div
                key={item.key}
                className="rounded-lg border border-slate-100 bg-slate-50/70 px-3.5 py-3"
              >
                <div className="break-words text-[11px] font-medium leading-snug text-slate-500">
                  {item.label}
                </div>
                <div className="mt-1.5 text-lg font-bold tracking-tight text-slate-900 tabular-nums">
                  {item.value}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="text-xs text-slate-500">暂无汇总 KPI 数据</div>
        )}

        {showKpiSql && section.sql && (
          <pre className="mt-3 overflow-x-auto rounded-lg bg-slate-900 p-3 font-mono text-[11px] leading-relaxed text-slate-100">
            {section.sql}
          </pre>
        )}
      </div>
    );
  }

  return (
    <div
      id={`report-sec-${section.id}`}
      className={`${colSpanClass} rounded-xl border bg-white shadow-xs transition-all duration-300 ${
        highlighted
          ? "border-violet-400 ring-2 ring-violet-300/70"
          : "border-slate-200"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <h4 className="break-words text-sm font-semibold leading-snug text-slate-900">
              {section.title}
            </h4>
            {section.stage === "drilldown" && (
              <span className="shrink-0 rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-medium text-amber-700 ring-1 ring-amber-200/70">
                下钻证据卡
              </span>
            )}
            {section.stage === "reflection" && (
              <span className="shrink-0 rounded-full bg-violet-50 px-2 py-0.5 text-[10px] font-medium text-violet-700 ring-1 ring-violet-200/70">
                深度追查卡
              </span>
            )}
          </div>
          {section.explanation && (
            <p className="mt-0.5 break-words text-[11px] leading-relaxed text-slate-400">
              {section.explanation}
            </p>
          )}
        </div>

        <div className="print:hidden flex items-center gap-1">
          {hasChart && (
            <button
              type="button"
              onClick={() => setTab("chart")}
              className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium ${
                tab === "chart"
                  ? "bg-indigo-50 text-indigo-700"
                  : "text-slate-500 hover:bg-slate-100"
              }`}
            >
              <BarChart3 className="h-3 w-3" />
              图表
            </button>
          )}
          <button
            type="button"
            onClick={() => setTab("table")}
            className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium ${
              tab === "table"
                ? "bg-indigo-50 text-indigo-700"
                : "text-slate-500 hover:bg-slate-100"
            }`}
          >
            <Table2 className="h-3 w-3" />
            明细 ({section.row_count ?? 0})
          </button>
          {section.sql && (
            <button
              type="button"
              onClick={() => setTab("sql")}
              className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium ${
                tab === "sql"
                  ? "bg-indigo-50 text-indigo-700"
                  : "text-slate-500 hover:bg-slate-100"
              }`}
            >
              <Code2 className="h-3 w-3" />
              SQL
            </button>
          )}
          <button
            type="button"
            disabled={isBusy}
            onClick={() =>
              onFollowUp(`请基于「${section.title}」（${section.sub_query}）继续深入下钻拆解分析`)
            }
            className="ml-1 inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-600 hover:border-indigo-300 hover:text-indigo-700 disabled:opacity-40"
            title="基于此卡片继续下钻分析"
          >
            <Compass className="h-3 w-3" />
            下钻
          </button>
        </div>
      </div>

      <div className="p-3">
        {section.status === "error" ? (
          <div className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{section.error || "该卡片执行失败"}</span>
          </div>
        ) : tab === "chart" && hasChart && section.chart ? (
          <div className="space-y-2">
            {section.rows && section.rows.length > 1 && cols.length >= 2 && (
              <div className="print:hidden flex items-center justify-end gap-1 text-[10px]">
                <span className="text-slate-400">视图：</span>
                {(
                  [
                    ["auto", "自动"],
                    ["bar", "柱状"],
                    ["line", "折线"],
                    ["pie", "环形"],
                  ] as const
                ).map(([modeKey, label]) => (
                  <button
                    key={modeKey}
                    type="button"
                    onClick={() => setChartOverride(modeKey)}
                    className={`rounded px-1.5 py-0.5 font-medium transition ${
                      chartOverride === modeKey
                        ? "bg-indigo-100 text-indigo-700"
                        : "text-slate-500 hover:bg-slate-100"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            )}
            <EChartsCanvas
              option={
                (chartOverride !== "auto" &&
                  section.rows &&
                  buildCustomChartOption(section.rows, cols, section.title, chartOverride)) ||
                section.chart.option
              }
              title={section.title}
            />
          </div>
        ) : tab === "sql" && section.sql ? (
          <pre className="max-h-72 overflow-auto rounded-lg bg-slate-900 p-3 font-mono text-xs leading-relaxed text-slate-100">
            {section.sql}
          </pre>
        ) : !section.rows || section.rows.length === 0 ? (
          <div className="py-8 text-center text-xs text-slate-400">查询结果为空</div>
        ) : (
          <div className="overflow-hidden rounded-lg border border-slate-200">
            <div className="max-h-72 overflow-auto">
              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                <thead className="sticky top-0 bg-slate-50 text-slate-600">
                  <tr>
                    {cols.map((col) => (
                      <th key={col} className="whitespace-nowrap px-3 py-2 font-semibold">
                        {col}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {section.rows.slice(0, 50).map((row, rIdx) => (
                    <tr key={rIdx} className="hover:bg-slate-50/70">
                      {cols.map((col) => (
                        <td
                          key={col}
                          className="whitespace-nowrap px-3 py-1.5 text-slate-700 tabular-nums"
                        >
                          {formatCellValue(row[col])}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export function ReportDashboard({
  report,
  streaming = false,
  isBusy,
  knowledgeBaseId,
  onSaved,
  onRefreshed,
  onFollowUp,
}: ReportDashboardProps) {
  const [fullscreen, setFullscreen] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [highlightedSectionId, setHighlightedSectionId] = useState<string | null>(null);

  const handleJumpToSection = (sectionId?: string) => {
    if (!sectionId) return;
    const el = document.getElementById(`report-sec-${sectionId}`);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
    setHighlightedSectionId(sectionId);
    window.setTimeout(() => {
      setHighlightedSectionId((prev) => (prev === sectionId ? null : prev));
    }, 2400);
  };

  const handleSaveReport = async () => {
    const kbId = report.knowledge_base_id || knowledgeBaseId || "";
    if (!kbId) return;
    setSaving(true);
    try {
      const detail = await saveReport(report, kbId);
      onSaved?.(detail);
    } catch (err) {
      window.alert(err instanceof Error ? err.message : "保存常用报表失败");
    } finally {
      setSaving(false);
    }
  };

  const handleRefreshReport = async () => {
    if (!report.saved_report_id) return;
    setRefreshing(true);
    try {
      const detail = await refreshSavedReport(report.saved_report_id);
      onRefreshed?.(detail);
    } catch (err) {
      window.alert(err instanceof Error ? err.message : "刷新报表数据失败");
    } finally {
      setRefreshing(false);
    }
  };

  const handleExportXlsx = async () => {
    setExporting(true);
    try {
      const blob = await exportReportXlsx(report);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${report.title || "metricpilot-report"}.xlsx`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      window.alert(err instanceof Error ? err.message : "导出 Excel 失败");
    } finally {
      setExporting(false);
    }
  };

  const content = (
    <div className="space-y-4 rounded-2xl border border-indigo-200/80 bg-gradient-to-b from-indigo-50/50 to-slate-50/60 p-4 shadow-xs">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-indigo-100 pb-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            {report.report_kind === "autonomous_diagnosis" ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-violet-600 px-2.5 py-0.5 text-[11px] font-medium text-white">
                <FlaskConical className="h-3 w-3" />
                AI 自主深度诊断
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 rounded-full bg-indigo-600 px-2.5 py-0.5 text-[11px] font-medium text-white">
                <Sparkles className="h-3 w-3" />
                一句话智能报表
              </span>
            )}
            {report.kb_name && (
              <span className="rounded-full border border-slate-200 bg-white px-2.5 py-0.5 text-[11px] text-slate-600">
                {report.kb_name}
              </span>
            )}
            {report.generated_at && (
              <span className="text-[11px] text-slate-400">生成于 {report.generated_at}</span>
            )}
            {report.refresh_elapsed_ms !== undefined && report.refresh_elapsed_ms !== null && (
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-emerald-200/70">
                <Zap className="h-3 w-3" />
                零模型刷新 · {(report.refresh_elapsed_ms / 1000).toFixed(2)}s
              </span>
            )}
          </div>
          <h3 className="mt-2 text-lg font-bold tracking-tight text-slate-900">
            {report.title}
          </h3>
          {report.subtitle && (
            <p className="mt-0.5 text-xs text-slate-600">{report.subtitle}</p>
          )}
          {report.scope_note && (
            <p className="mt-1.5 inline-block rounded-md bg-white/90 px-2.5 py-1 text-[11px] text-slate-600 ring-1 ring-slate-200/70">
              统一口径：{report.scope_note.replace(/^统一口径[:：]\s*/, "")}
            </p>
          )}
        </div>

        <div className="print:hidden flex flex-wrap items-center gap-1.5">
          {report.saved_report_id ? (
            <button
              type="button"
              disabled={streaming || refreshing}
              onClick={() => void handleRefreshReport()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-indigo-600 px-2.5 py-1.5 text-xs font-medium text-white shadow-2xs transition hover:bg-indigo-500 disabled:opacity-50"
              title="直接并发重跑已验证 SQL，零 LLM 成本秒级更新"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
              {refreshing ? "刷新中..." : "刷新数据"}
            </button>
          ) : (
            <button
              type="button"
              disabled={streaming || saving}
              onClick={() => void handleSaveReport()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-xs font-medium text-indigo-700 shadow-2xs transition hover:bg-indigo-50 disabled:opacity-50"
              title="收藏至侧边栏“我的常用报表”，下次可 1 秒零成本刷新"
            >
              {saving ? (
                <BookmarkCheck className="h-3.5 w-3.5" />
              ) : (
                <BookmarkPlus className="h-3.5 w-3.5" />
              )}
              {saving ? "保存中..." : "保存报表"}
            </button>
          )}
          <button
            type="button"
            disabled={streaming || exporting}
            onClick={() => void handleExportXlsx()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 shadow-2xs transition hover:border-indigo-300 hover:text-indigo-700 disabled:opacity-50"
          >
            <FileSpreadsheet className="h-3.5 w-3.5 text-emerald-600" />
            {exporting ? "导出中..." : "导出 Excel"}
          </button>
          <button
            type="button"
            disabled={streaming}
            onClick={() => window.print()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 shadow-2xs transition hover:border-indigo-300 hover:text-indigo-700 disabled:opacity-50"
          >
            <Printer className="h-3.5 w-3.5 text-slate-600" />
            打印 / PDF
          </button>
          <button
            type="button"
            onClick={() => setFullscreen((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 shadow-2xs transition hover:border-indigo-300 hover:text-indigo-700"
            title={fullscreen ? "退出全屏" : "全屏演示"}
          >
            {fullscreen ? (
              <>
                <Minimize2 className="h-3.5 w-3.5" />
                退出全屏
              </>
            ) : (
              <>
                <Maximize2 className="h-3.5 w-3.5" />
                全屏演示
              </>
            )}
          </button>
        </div>
      </div>

      {report.refresh_diff && report.refresh_diff.kpi_deltas.length > 0 && (
        <div className="rounded-xl border border-emerald-200/80 bg-emerald-50/40 p-3 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-semibold text-emerald-900">
            <div className="flex items-center gap-1.5">
              <RefreshCw className="h-3.5 w-3.5 text-emerald-600" />
              复查对比（本次 vs 上次刷新）
            </div>
            <span className="text-[11px] font-normal text-emerald-700">
              新增异动 {report.refresh_diff.new_anomalies.length} 条 · 已消除{" "}
              {report.refresh_diff.resolved_anomalies.length} 条 · 持续{" "}
              {report.refresh_diff.persistent_count} 条
            </span>
          </div>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
            {report.refresh_diff.kpi_deltas.map((d) => (
              <div
                key={d.key}
                className="rounded-lg border border-emerald-100 bg-white px-2.5 py-2 text-[11px]"
              >
                <div className="text-slate-500">{d.label}</div>
                <div className="mt-0.5 font-semibold text-slate-900 tabular-nums">{d.current}</div>
                <div
                  className={`mt-0.5 inline-flex items-center gap-0.5 font-medium tabular-nums ${
                    d.direction === "up"
                      ? "text-emerald-600"
                      : d.direction === "down"
                        ? "text-rose-600"
                        : "text-slate-400"
                  }`}
                >
                  {d.direction === "up" && <ArrowUpRight className="h-3 w-3" />}
                  {d.direction === "down" && <ArrowDownRight className="h-3 w-3" />}
                  {d.direction === "flat"
                    ? "无变化"
                    : `${d.delta >= 0 ? "+" : ""}${d.delta}${d.delta_pct !== null ? ` (${d.delta_pct >= 0 ? "+" : ""}${d.delta_pct}%)` : ""}`}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {report.anomalies && report.anomalies.length > 0 && (
        <div className="rounded-xl border border-amber-200/80 bg-amber-50/50 p-3 space-y-1.5">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-900">
            <AlertTriangle className="h-3.5 w-3.5 text-amber-600" />
            实时异动预警扫描（{report.anomalies.length} 条信号）
          </div>
          <ul className="space-y-1 text-xs leading-relaxed text-amber-950/90 list-disc pl-4">
            {report.anomalies.map((anom, idx) => (
              <li key={idx}>{anom.replace(/`/g, "")}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {report.sections.map((section) => (
          <SectionCard
            key={section.id}
            section={section}
            highlighted={highlightedSectionId === section.id}
            isBusy={isBusy}
            onFollowUp={onFollowUp}
          />
        ))}
      </div>

      {report.executive_summary ? (
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <Lightbulb className="h-4 w-4 text-amber-500" />
              管理层总结与行动建议
            </div>
            {report.verification_stats && report.verification_stats.checked_numbers > 0 && (
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-medium ring-1 ${
                  report.verification_stats.fidelity_score >= 90
                    ? "bg-emerald-50 text-emerald-700 ring-emerald-200"
                    : "bg-amber-50 text-amber-700 ring-amber-200"
                }`}
                title={`共核验 ${report.verification_stats.checked_numbers} 个数字，${report.verification_stats.grounded_numbers} 个严格匹配底层 SQL 结果${
                  report.verification_stats.unverified_numbers.length
                    ? `（未直接匹配：${report.verification_stats.unverified_numbers.join("、")}）`
                    : ""
                }`}
              >
                <ShieldCheck className="h-3.5 w-3.5" />
                数字核验 {report.verification_stats.fidelity_score}%（
                {report.verification_stats.grounded_numbers}/
                {report.verification_stats.checked_numbers}）
              </span>
            )}
          </div>
          <p className="text-sm leading-relaxed text-slate-700">{report.executive_summary}</p>

          {(report.key_findings?.length ||
            report.recommendations?.length ||
            report.hypotheses?.length ||
            report.action_items?.length) ? (
            <div className="space-y-3 pt-1">
              {report.hypotheses && report.hypotheses.length > 0 && (
                <div className="rounded-xl border border-violet-100 bg-violet-50/40 p-3 space-y-2">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-violet-900">
                    <FlaskConical className="h-3.5 w-3.5 text-violet-600" />
                    自主假设验证与证据链
                  </div>
                  <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                    {report.hypotheses.map((h, idx) => {
                      const spanFull =
                        report.hypotheses!.length % 2 === 1 &&
                        idx === report.hypotheses!.length - 1;
                      const badge =
                        h.verdict === "confirmed"
                          ? {
                              label: "已证实",
                              cls: "bg-emerald-50 text-emerald-700 ring-emerald-200",
                              Icon: CheckCircle2,
                            }
                          : h.verdict === "refuted"
                            ? {
                                label: "已证伪",
                                cls: "bg-slate-100 text-slate-600 ring-slate-200",
                                Icon: HelpCircle,
                              }
                            : {
                                label: "部分成立",
                                cls: "bg-amber-50 text-amber-700 ring-amber-200",
                                Icon: AlertTriangle,
                              };
                      const VerdictIcon = badge.Icon;
                      return (
                        <div
                          key={h.id}
                          className={`${spanFull ? "md:col-span-2" : ""} rounded-lg border border-white bg-white/90 p-2.5 shadow-2xs`}
                        >
                          <div className="flex items-start justify-between gap-2">
                            <span className="text-xs font-medium text-slate-900">
                              {h.hypothesis}
                            </span>
                            <span
                              className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ring-1 ${badge.cls}`}
                            >
                              <VerdictIcon className="h-3 w-3" />
                              {badge.label}
                            </span>
                          </div>
                          {h.evidence_summary && (
                            <p className="mt-1.5 text-[11px] leading-relaxed text-slate-600">
                              {h.evidence_summary}
                            </p>
                          )}
                          {h.evidence_section_id &&
                            report.sections.some((s) => s.id === h.evidence_section_id) && (
                              <button
                                type="button"
                                onClick={() => handleJumpToSection(h.evidence_section_id)}
                                className="print:hidden mt-2 inline-flex items-center gap-1 rounded-md border border-violet-200 bg-violet-50/70 px-2 py-0.5 text-[11px] font-medium text-violet-700 hover:bg-violet-100"
                              >
                                <Compass className="h-3 w-3" />
                                定位对应证据卡
                              </button>
                            )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {report.key_findings && report.key_findings.length > 0 && (
                  <div className="rounded-lg bg-slate-50 p-3">
                    <div className="mb-1.5 text-xs font-semibold text-slate-700">关键数据发现</div>
                    <ul className="space-y-1 text-xs leading-relaxed text-slate-600 list-disc pl-4">
                      {report.key_findings.map((f, idx) => (
                        <li key={idx}>{f}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {report.action_items && report.action_items.length > 0 ? (
                  <div className="rounded-lg bg-indigo-50/60 p-3 space-y-2">
                    <div className="text-xs font-semibold text-indigo-900">优先级行动建议</div>
                    <div className="space-y-1.5">
                      {report.action_items.map((item, idx) => {
                        const pCls =
                          item.priority === "P0"
                            ? "bg-rose-100 text-rose-700"
                            : item.priority === "P2"
                              ? "bg-slate-200 text-slate-700"
                              : "bg-amber-100 text-amber-800";
                        return (
                          <div
                            key={idx}
                            className="rounded-md bg-white/90 px-2.5 py-2 text-xs text-slate-800 shadow-2xs"
                          >
                            <div className="flex items-center gap-1.5 font-medium">
                              <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${pCls}`}>
                                {item.priority}
                              </span>
                              <span>{item.title}</span>
                              {item.target && (
                                <span className="text-[11px] font-normal text-slate-500">
                                  · {item.target}
                                </span>
                              )}
                            </div>
                            {item.rationale && (
                              <p className="mt-1 text-[11px] leading-relaxed text-slate-600">
                                {item.rationale}
                              </p>
                            )}
                            {item.expected_impact && (
                              <p className="mt-0.5 text-[11px] text-indigo-700">
                                预期收益：{item.expected_impact}
                              </p>
                            )}
                            <div className="print:hidden mt-1.5 flex justify-end">
                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() =>
                                  onFollowUp(
                                    `针对行动建议「${item.title}」（目标对象：${item.target || "核心业务"}），请进一步下钻拆解具体 SKU、活动或区域表现，并给出量化改善测算`
                                  )
                                }
                                className="inline-flex items-center gap-1 rounded border border-indigo-200 bg-indigo-50/80 px-2 py-0.5 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-40"
                              >
                                <Compass className="h-3 w-3" />
                                一键深挖
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ) : (
                  report.recommendations &&
                  report.recommendations.length > 0 && (
                    <div className="rounded-lg bg-indigo-50/60 p-3">
                      <div className="mb-1.5 text-xs font-semibold text-indigo-900">下一步行动建议</div>
                      <ul className="space-y-1 text-xs leading-relaxed text-indigo-950/80 list-disc pl-4">
                        {report.recommendations.map((rec, idx) => (
                          <li key={idx}>{rec}</li>
                        ))}
                      </ul>
                    </div>
                  )
                )}
              </div>
            </div>
          ) : null}
        </div>
      ) : streaming ? (
        <div className="flex items-center gap-2 rounded-xl border border-indigo-100 bg-white px-4 py-3 text-xs text-indigo-700">
          <Download className="h-3.5 w-3.5 animate-bounce" />
          正在汇集各卡片真实数据并撰写管理层总结...
        </div>
      ) : null}
    </div>
  );

  if (fullscreen) {
    return (
      <div className="fixed inset-0 z-50 overflow-y-auto bg-slate-100 p-4 sm:p-6">
        <div className="mx-auto max-w-6xl">{content}</div>
      </div>
    );
  }

  return content;
}
