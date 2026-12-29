import { useState } from "react";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  BarChart3,
  Code2,
  Compass,
  Loader2,
  Pencil,
  Play,
  Table2,
  Trash2,
  TrendingUp,
} from "lucide-react";
import { runCustomSql } from "../lib/api";
import {
  buildClientChartOption,
  CHART_MODE_LABELS,
  getAvailableChartModes,
  type ChartViewMode,
} from "../lib/chartBuilder";
import type { ChartClickDatum } from "../lib/drilldown";
import { formatCellValue } from "../lib/format";
import { splitBilingualLabel } from "../lib/labels";
import type { ReportSection } from "../types/api";
import { EChartsCanvas } from "./EChartsCanvas";

export interface ReportSectionCardProps {
  section: ReportSection;
  highlighted?: boolean;
  isBusy: boolean;
  readOnly?: boolean;
  canManage?: boolean;
  isFirst?: boolean;
  isLast?: boolean;
  knowledgeBaseId?: string;
  savedReportId?: string;
  onMove?: (dir: -1 | 1) => void;
  onDelete?: () => void;
  onSectionUpdated?: (updated: ReportSection) => void;
  onCrossFilter?: (datum: ChartClickDatum, section: ReportSection) => void;
  onFollowUp: (prompt: string) => void;
}

export function ReportSectionCard({
  section,
  highlighted = false,
  isBusy,
  readOnly = false,
  canManage = false,
  isFirst = false,
  isLast = false,
  knowledgeBaseId,
  savedReportId,
  onMove,
  onDelete,
  onSectionUpdated,
  onCrossFilter,
  onFollowUp,
}: ReportSectionCardProps) {
  const hasChart = Boolean(section.chart && section.chart.chart_type !== "table_only");
  const [selectedTab, setTab] = useState<"chart" | "table" | "sql" | null>(null);
  const [chartOverride, setChartOverride] = useState<ChartViewMode>("auto");
  const tab = selectedTab ?? (hasChart ? "chart" : "table");
  const [showKpiSql, setShowKpiSql] = useState(false);
  const [editingSql, setEditingSql] = useState(false);
  const [draftSql, setDraftSql] = useState(section.sql || "");
  const [sqlBusy, setSqlBusy] = useState(false);
  const [sqlErr, setSqlErr] = useState<string | null>(null);

  const handleRunSectionSql = async () => {
    if (!knowledgeBaseId || !draftSql.trim()) return;
    setSqlBusy(true);
    setSqlErr(null);
    try {
      const res = await runCustomSql({
        knowledge_base_id: knowledgeBaseId,
        sql: draftSql,
        title: section.title,
        kind: section.kind,
        saved_report_id: savedReportId || null,
        section_id: section.id,
      });
      const updated: ReportSection = {
        ...section,
        status: "done",
        error: undefined,
        sql: res.sql,
        columns: res.columns,
        rows: res.rows,
        row_count: res.row_count,
        truncated: res.truncated,
        chart: res.chart ?? undefined,
        kpis: res.kpis?.length ? (res.kpis as unknown as ReportSection["kpis"]) : section.kpis,
      };
      onSectionUpdated?.(updated);
      setEditingSql(false);
      setTab(res.chart && res.chart.chart_type !== "table_only" ? "chart" : "table");
    } catch (err) {
      setSqlErr(err instanceof Error ? err.message : "SQL 执行失败");
    } finally {
      setSqlBusy(false);
    }
  };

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
      data-section-id={section.id}
      className={`${colSpanClass} print-avoid-break rounded-xl border bg-white shadow-xs transition-all duration-300 ${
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
          {!readOnly && (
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
          )}
          {canManage && (
            <div className="ml-1 inline-flex items-center gap-0.5 rounded-md border border-slate-200 bg-slate-50 p-0.5">
              <button
                type="button"
                disabled={isFirst}
                onClick={() => onMove?.(-1)}
                className="rounded p-0.5 text-slate-500 hover:bg-white hover:text-slate-900 disabled:opacity-30"
                title="上移卡片"
              >
                <ArrowUp className="h-3 w-3" />
              </button>
              <button
                type="button"
                disabled={isLast}
                onClick={() => onMove?.(1)}
                className="rounded p-0.5 text-slate-500 hover:bg-white hover:text-slate-900 disabled:opacity-30"
                title="下移卡片"
              >
                <ArrowDown className="h-3 w-3" />
              </button>
              <button
                type="button"
                onClick={() => onDelete?.()}
                className="rounded p-0.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                title="从看板移除此卡片"
              >
                <Trash2 className="h-3 w-3" />
              </button>
            </div>
          )}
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
              <div className="print:hidden flex flex-wrap items-center justify-end gap-1 text-[10px]">
                <span className="text-slate-400">视图：</span>
                {getAvailableChartModes(section.rows, cols).map((modeKey) => (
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
                    {CHART_MODE_LABELS[modeKey]}
                  </button>
                ))}
              </div>
            )}
            <EChartsCanvas
              option={
                (chartOverride !== "auto" &&
                  section.rows &&
                  buildClientChartOption(section.rows, cols, section.title, chartOverride)) ||
                section.chart.option
              }
              title={section.title}
              note={chartOverride === "auto" ? section.chart.note : undefined}
              isDynamic={chartOverride === "auto" ? section.chart.is_dynamic : false}
              onDrilldown={!readOnly ? onFollowUp : undefined}
              onCrossFilter={
                !readOnly && onCrossFilter
                  ? (datum) => onCrossFilter(datum, section)
                  : undefined
              }
              drilldownDisabled={isBusy}
            />
          </div>
        ) : tab === "sql" && section.sql ? (
          <div className="space-y-2 rounded-lg bg-slate-900 p-3">
            {!readOnly && knowledgeBaseId && (
              <div className="flex items-center justify-between text-[11px] text-slate-400">
                <span>自动经 sqlglot 只读校验与 RLS/脱敏保护（0 Token）</span>
                <button
                  type="button"
                  onClick={() => {
                    if (editingSql) {
                      setEditingSql(false);
                      setSqlErr(null);
                    } else {
                      setDraftSql(section.sql || "");
                      setEditingSql(true);
                      setSqlErr(null);
                    }
                  }}
                  className="inline-flex items-center gap-1 rounded bg-indigo-600 px-2 py-0.5 text-white hover:bg-indigo-500"
                >
                  <Pencil className="h-3 w-3" />
                  {editingSql ? "取消" : "微调重跑"}
                </button>
              </div>
            )}
            {editingSql ? (
              <div className="space-y-2">
                <textarea
                  value={draftSql}
                  onChange={(e) => setDraftSql(e.target.value)}
                  rows={6}
                  spellCheck={false}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 p-2.5 font-mono text-xs leading-relaxed text-emerald-300 outline-none focus:border-indigo-400"
                />
                {sqlErr && (
                  <div className="rounded border border-rose-500/40 bg-rose-950/60 px-2.5 py-1.5 text-[11px] text-rose-300">
                    {sqlErr}
                  </div>
                )}
                <div className="flex justify-end">
                  <button
                    type="button"
                    disabled={sqlBusy || !draftSql.trim()}
                    onClick={() => void handleRunSectionSql()}
                    className="inline-flex items-center gap-1 rounded-md bg-emerald-600 px-3 py-1 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                  >
                    {sqlBusy ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Play className="h-3 w-3" />
                    )}
                    执行并更新卡片
                  </button>
                </div>
              </div>
            ) : (
              <pre className="max-h-72 overflow-auto font-mono text-xs leading-relaxed text-slate-100">
                {section.sql}
              </pre>
            )}
          </div>
        ) : !section.rows || section.rows.length === 0 ? (
          <div className="py-8 text-center text-xs text-slate-400">查询结果为空</div>
        ) : (
          <div className="overflow-hidden rounded-lg border border-slate-200">
            <div className="print-expand max-h-72 overflow-auto">
              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                <thead className="sticky top-0 bg-slate-50 text-slate-600">
                  <tr>
                    {cols.map((col) => {
                      const { zh, raw } = splitBilingualLabel(col);
                      return (
                        <th key={col} className="whitespace-nowrap px-3 py-2 font-semibold">
                          {zh ? (
                            <div className="leading-tight">
                              <div className="font-semibold text-slate-800">{zh}</div>
                              <div className="font-mono text-[10px] font-normal text-slate-400">
                                {raw}
                              </div>
                            </div>
                          ) : (
                            raw
                          )}
                        </th>
                      );
                    })}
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
