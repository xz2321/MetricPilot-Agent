import { useEffect, useMemo, useState } from "react";
import {
  ArrowDownUp,
  BarChart2,
  Check,
  Code2,
  Copy,
  Download,
  FileSpreadsheet,
  Table as TableIcon,
} from "lucide-react";
import {
  buildClientChartOption,
  CHART_MODE_LABELS,
  getAvailableChartModes,
  type ChartViewMode,
} from "../lib/chartBuilder";
import {
  exportRowsToCsv,
  exportRowsToExcel,
  formatCellValue,
  isNumericValue,
} from "../lib/format";
import { formatBilingualLabel, splitBilingualLabel } from "../lib/labels";
import type { ChartPayload, ResultPayload, SqlEntry } from "../types/api";
import { EChartsCanvas } from "./EChartsCanvas";

interface DataResultPanelProps {
  chart?: ChartPayload;
  results?: ResultPayload[];
  sqls?: SqlEntry[];
}

export function DataResultPanel({
  chart,
  results = [],
  sqls = [],
}: DataResultPanelProps) {
  const hasChart = Boolean(chart && chart.chart_type !== "table_only");
  const hasTable = results.some((r) => r.rows.length > 0);
  const hasSql = sqls.length > 0;

  const [tab, setTab] = useState<"chart" | "table" | "sql">(
    hasChart ? "chart" : hasTable ? "table" : "sql"
  );
  const [userSelectedTab, setUserSelectedTab] = useState(false);
  const [activeResultIdx, setActiveResultIdx] = useState(0);

  useEffect(() => {
    if (userSelectedTab) return;
    if (hasChart) {
      setTab("chart");
    } else if (hasTable) {
      setTab("table");
    } else if (hasSql) {
      setTab("sql");
    }
  }, [hasChart, hasTable, hasSql, userSelectedTab]);
  const [sortCol, setSortCol] = useState<string | null>(null);
  const [sortAsc, setSortAsc] = useState(false);
  const [copiedIdx, setCopiedIdx] = useState<number | null>(null);
  const [chartOverride, setChartOverride] = useState<ChartViewMode>("auto");

  const currentResult = results[activeResultIdx] || results[0];
  const availableModes = useMemo(() => {
    if (!currentResult || currentResult.rows.length <= 1) return [];
    const cols =
      currentResult.columns.length > 0
        ? currentResult.columns
        : Object.keys(currentResult.rows[0] || {});
    return getAvailableChartModes(currentResult.rows, cols);
  }, [currentResult]);

  const sortedRows = useMemo(() => {
    if (!currentResult) return [];
    if (!sortCol) return currentResult.rows;
    return [...currentResult.rows].sort((a, b) => {
      const av = a[sortCol];
      const bv = b[sortCol];
      if (av === bv) return 0;
      if (av === null || av === undefined) return 1;
      if (bv === null || bv === undefined) return -1;
      if (typeof av === "number" && typeof bv === "number") {
        return sortAsc ? av - bv : bv - av;
      }
      return sortAsc
        ? String(av).localeCompare(String(bv), "zh-CN")
        : String(bv).localeCompare(String(av), "zh-CN");
    });
  }, [currentResult, sortCol, sortAsc]);

  if (!hasChart && !hasTable && !hasSql) return null;

  const toggleSort = (col: string) => {
    if (sortCol === col) {
      setSortAsc((prev) => !prev);
    } else {
      setSortCol(col);
      setSortAsc(false);
    }
  };

  const handleCopySql = async (sql: string, idx: number) => {
    await navigator.clipboard.writeText(sql);
    setCopiedIdx(idx);
    setTimeout(() => setCopiedIdx(null), 1500);
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-3 py-2">
        <div className="flex items-center gap-1">
          {hasChart && (
            <button
              type="button"
              onClick={() => {
                setUserSelectedTab(true);
                setTab("chart");
              }}
              className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium transition ${
                tab === "chart"
                  ? "bg-indigo-50 text-indigo-700"
                  : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              <BarChart2 className="h-3.5 w-3.5" />
              图表视图
            </button>
          )}
          {hasTable && (
            <button
              type="button"
              onClick={() => {
                setUserSelectedTab(true);
                setTab("table");
              }}
              className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium transition ${
                tab === "table"
                  ? "bg-indigo-50 text-indigo-700"
                  : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              <TableIcon className="h-3.5 w-3.5" />
              数据明细 ({currentResult?.row_count ?? 0})
            </button>
          )}
          {hasSql && (
            <button
              type="button"
              onClick={() => {
                setUserSelectedTab(true);
                setTab("sql");
              }}
              className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium transition ${
                tab === "sql"
                  ? "bg-indigo-50 text-indigo-700"
                  : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              <Code2 className="h-3.5 w-3.5" />
              SQL ({sqls.length})
            </button>
          )}
        </div>

        {tab === "table" && currentResult && (
          <div className="flex items-center gap-2">
            {results.length > 1 && (
              <select
                value={activeResultIdx}
                onChange={(e) => {
                  setActiveResultIdx(Number(e.target.value));
                  setSortCol(null);
                }}
                className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] text-slate-700"
              >
                {results.map((res, idx) => (
                  <option key={idx} value={idx}>
                    结果集 {idx + 1} ({res.row_count} 行)
                  </option>
                ))}
              </select>
            )}
            <button
              type="button"
              onClick={() =>
                exportRowsToCsv(currentResult.columns, currentResult.rows)
              }
              className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50"
            >
              <Download className="h-3 w-3" />
              导出 CSV
            </button>
            <button
              type="button"
              onClick={() => {
                const labels: Record<string, string> = {};
                for (const c of currentResult.columns) {
                  labels[c] = formatBilingualLabel(c);
                }
                exportRowsToExcel(
                  currentResult.columns,
                  currentResult.rows,
                  "metricpilot-export.xls",
                  labels
                );
              }}
              className="inline-flex items-center gap-1 rounded-md border border-emerald-200 bg-emerald-50/50 px-2 py-1 text-[11px] font-medium text-emerald-700 hover:bg-emerald-50"
            >
              <FileSpreadsheet className="h-3 w-3" />
              导出 Excel
            </button>
          </div>
        )}
      </div>

      <div className="p-3">
        {tab === "chart" && chart && (
          <div className="space-y-2">
            {currentResult && availableModes.length > 1 && (
              <div className="flex flex-wrap items-center justify-end gap-1 text-[10px]">
                <span className="text-slate-400">图表视图：</span>
                {availableModes.map((modeKey) => (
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
                  currentResult &&
                  currentResult.rows.length > 1 &&
                  buildClientChartOption(
                    currentResult.rows,
                    currentResult.columns.length > 0
                      ? currentResult.columns
                      : Object.keys(currentResult.rows[0] || {}),
                    chart.title,
                    chartOverride
                  )) ||
                chart.option
              }
              title={chart.title}
              note={chartOverride === "auto" ? chart.note : undefined}
              isDynamic={chartOverride === "auto" ? chart.is_dynamic : false}
            />
          </div>
        )}

        {tab === "table" && currentResult && (
          <div className="space-y-2">
            {currentResult.truncated && (
              <div className="rounded-lg bg-amber-50 px-3 py-1.5 text-[11px] text-amber-800">
                结果已达到单次返回上限（{currentResult.row_limit ?? 1000} 行），仅展示前{" "}
                {currentResult.row_count} 行。
              </div>
            )}
            <div className="max-h-80 overflow-auto rounded-lg border border-slate-200">
              <table className="min-w-full divide-y divide-slate-200 text-xs">
                <thead className="sticky top-0 bg-slate-50">
                  <tr>
                    {currentResult.columns.map((col) => {
                      const numericCol =
                        sortedRows.length > 0 && isNumericValue(sortedRows[0][col]);
                      const { zh, raw } = splitBilingualLabel(col);
                      return (
                        <th
                          key={col}
                          onClick={() => toggleSort(col)}
                          className={`cursor-pointer select-none whitespace-nowrap px-3 py-2 font-semibold text-slate-700 hover:bg-slate-100 ${
                            numericCol ? "text-right" : "text-left"
                          }`}
                        >
                          <span className="inline-flex items-center gap-1">
                            {zh ? (
                              <span className="leading-tight">
                                <span className="block font-semibold text-slate-800">{zh}</span>
                                <span className="block font-mono text-[10px] font-normal text-slate-400">
                                  {raw}
                                </span>
                              </span>
                            ) : (
                              raw
                            )}
                            <ArrowDownUp className="h-3 w-3 shrink-0 text-slate-400" />
                          </span>
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {sortedRows.map((row, rIdx) => (
                    <tr key={rIdx} className="hover:bg-slate-50/70">
                      {currentResult.columns.map((col) => {
                        const raw = row[col];
                        const numeric = isNumericValue(raw);
                        return (
                          <td
                            key={col}
                            className={`whitespace-nowrap px-3 py-1.5 text-slate-700 ${
                              numeric ? "text-right tabular-nums font-mono" : "text-left"
                            }`}
                          >
                            {formatCellValue(raw)}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === "sql" && (
          <div className="space-y-2.5">
            {sqls.map((entry, idx) => (
              <div
                key={idx}
                className="rounded-lg border border-slate-200 bg-slate-950 p-3 text-slate-100"
              >
                <div className="mb-1.5 flex items-start justify-between gap-2 text-[11px] text-slate-400">
                  <span className="min-w-0 flex-1 break-words">
                    {entry.sub_query ? `子查询：${entry.sub_query}` : `SQL #${idx + 1}`}
                    {entry.retry ? ` (第 ${entry.retry} 次修正)` : ""}
                  </span>
                  <button
                    type="button"
                    onClick={() => void handleCopySql(entry.sql, idx)}
                    className="inline-flex shrink-0 items-center gap-1 rounded bg-slate-800 px-2 py-0.5 text-slate-200 hover:bg-slate-700"
                  >
                    {copiedIdx === idx ? (
                      <>
                        <Check className="h-3 w-3 text-emerald-400" />
                        已复制
                      </>
                    ) : (
                      <>
                        <Copy className="h-3 w-3" />
                        复制
                      </>
                    )}
                  </button>
                </div>
                <pre className="overflow-x-auto font-mono text-xs leading-relaxed text-emerald-300">
                  {entry.sql}
                </pre>
                {entry.explanation && (
                  <div className="mt-2 border-t border-slate-800 pt-1.5 text-[11px] text-slate-400">
                    {entry.explanation}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
