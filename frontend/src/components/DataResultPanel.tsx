import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowDownUp,
  BarChart2,
  Check,
  Code2,
  Copy,
  Download,
  FileSpreadsheet,
  Loader2,
  Pencil,
  Pin,
  Play,
  RotateCcw,
  Search,
  Table as TableIcon,
  X,
} from "lucide-react";
import { runCustomSql } from "../lib/api";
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
import { computeTableSummary, filterTableRows } from "../lib/tableStats";
import type { ChartPayload, ResultPayload, SqlEntry } from "../types/api";
import { EChartsCanvas } from "./EChartsCanvas";

interface DataResultPanelProps {
  chart?: ChartPayload;
  results?: ResultPayload[];
  sqls?: SqlEntry[];
  knowledgeBaseId?: string;
  defaultCardTitle?: string;
  focusSqlSignal?: number;
  isBusy?: boolean;
  onDrilldown?: (prompt: string) => void;
  onPinCard?: (payload: {
    knowledgeBaseId: string;
    cardTitle: string;
    sql: string;
    columns: string[];
    rows: Array<Record<string, unknown>>;
    chart?: ChartPayload | null;
  }) => void;
}

export function DataResultPanel({
  chart,
  results = [],
  sqls = [],
  knowledgeBaseId,
  defaultCardTitle,
  focusSqlSignal = 0,
  isBusy = false,
  onDrilldown,
  onPinCard,
}: DataResultPanelProps) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const [editedIdx, setEditedIdx] = useState<number | null>(null);
  const [draftSql, setDraftSql] = useState("");
  const [sqlRunning, setSqlRunning] = useState(false);
  const [sqlRunError, setSqlRunError] = useState<string | null>(null);
  const [overrideData, setOverrideData] = useState<{
    sql: string;
    chart?: ChartPayload | null;
    result: ResultPayload;
    elapsedMs: number;
  } | null>(null);

  const effectiveChart = overrideData ? overrideData.chart ?? undefined : chart;
  const effectiveResults = overrideData ? [overrideData.result] : results;
  const effectiveSqls = overrideData
    ? [{ sql: overrideData.sql, sub_query: "手动微调 SQL" }]
    : sqls;

  const hasChart = Boolean(effectiveChart && effectiveChart.chart_type !== "table_only");
  const hasTable = effectiveResults.some((r) => r.rows.length > 0);
  const hasSql = effectiveSqls.length > 0;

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

  useEffect(() => {
    if (!focusSqlSignal || focusSqlSignal <= 0 || !hasSql) return;
    setUserSelectedTab(true);
    setTab("sql");
    panelRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [focusSqlSignal, hasSql]);
  const [sortCol, setSortCol] = useState<string | null>(null);
  const [sortAsc, setSortAsc] = useState(false);
  const [tableSearch, setTableSearch] = useState("");
  const [copiedIdx, setCopiedIdx] = useState<number | null>(null);
  const [chartOverride, setChartOverride] = useState<ChartViewMode>("auto");

  const currentResult = effectiveResults[activeResultIdx] || effectiveResults[0];
  const availableModes = useMemo(() => {
    if (!currentResult || currentResult.rows.length <= 1) return [];
    const cols =
      currentResult.columns.length > 0
        ? currentResult.columns
        : Object.keys(currentResult.rows[0] || {});
    return getAvailableChartModes(currentResult.rows, cols);
  }, [currentResult]);

  const filteredRows = useMemo(() => {
    if (!currentResult) return [];
    return filterTableRows(currentResult.rows, currentResult.columns, tableSearch);
  }, [currentResult, tableSearch]);

  const sortedRows = useMemo(() => {
    if (!sortCol) return filteredRows;
    return [...filteredRows].sort((a, b) => {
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
  }, [filteredRows, sortCol, sortAsc]);

  const tableSummary = useMemo(() => {
    if (!currentResult) return null;
    const summary = computeTableSummary(sortedRows, currentResult.columns);
    const hasAgg = currentResult.columns.some((col) => summary[col]?.mode !== "none");
    return hasAgg ? summary : null;
  }, [currentResult, sortedRows]);

  if (!hasChart && !hasTable && !hasSql) return null;

  const toggleSort = (col: string) => {
    if (sortCol === col) {
      setSortAsc((prev) => !prev);
    } else {
      setSortCol(col);
      setSortAsc(false);
    }
  };

  const handleRunEditedSql = async (idx: number) => {
    if (!knowledgeBaseId || !draftSql.trim()) return;
    setSqlRunning(true);
    setSqlRunError(null);
    try {
      const res = await runCustomSql({
        knowledge_base_id: knowledgeBaseId,
        sql: draftSql,
        title: defaultCardTitle || effectiveChart?.title || "自定义 SQL 查询",
      });
      setOverrideData({
        sql: res.sql,
        chart: res.chart ?? null,
        result: {
          sub_query: "手动微调 SQL",
          sql: res.sql,
          columns: res.columns,
          rows: res.rows,
          row_count: res.row_count,
          truncated: res.truncated,
        },
        elapsedMs: res.elapsed_ms,
      });
      setEditedIdx(null);
      setActiveResultIdx(0);
      setSortCol(null);
      setChartOverride("auto");
      setUserSelectedTab(true);
      setTab(res.chart && res.chart.chart_type !== "table_only" ? "chart" : "table");
    } catch (err) {
      setSqlRunError(err instanceof Error ? err.message : "SQL 执行失败");
    } finally {
      setSqlRunning(false);
    }
    void idx;
  };

  const handleCopySql = async (sql: string, idx: number) => {
    await navigator.clipboard.writeText(sql);
    setCopiedIdx(idx);
    setTimeout(() => setCopiedIdx(null), 1500);
  };

  return (
    <div ref={panelRef} className="rounded-xl border border-slate-200 bg-white shadow-xs">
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
              SQL ({effectiveSqls.length})
            </button>
          )}
          {overrideData && (
            <button
              type="button"
              onClick={() => {
                setOverrideData(null);
                setSqlRunError(null);
              }}
              className="ml-1 inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700 ring-1 ring-emerald-200 hover:bg-emerald-100"
              title={`已按微调 SQL 刷新（${overrideData.elapsedMs}ms），点击还原`}
            >
              <RotateCcw className="h-2.5 w-2.5" />
              已微调 · 还原
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {onPinCard && knowledgeBaseId && (hasChart || hasTable) && (
            <button
              type="button"
              onClick={() =>
                onPinCard({
                  knowledgeBaseId,
                  cardTitle: effectiveChart?.title || defaultCardTitle || "分析卡片",
                  sql: effectiveSqls[0]?.sql || "",
                  columns: currentResult?.columns || [],
                  rows: currentResult?.rows || [],
                  chart: effectiveChart ?? null,
                })
              }
              className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50/70 px-2 py-1 text-[11px] font-medium text-indigo-700 transition hover:bg-indigo-100"
              title="将此卡片固定到常用看板，支持零模型刷新与分享"
            >
              <Pin className="h-3 w-3" />
              固定到看板
            </button>
          )}
        {tab === "table" && currentResult && (
          <div className="flex items-center gap-2">
            {effectiveResults.length > 1 && (
              <select
                value={activeResultIdx}
                onChange={(e) => {
                  setActiveResultIdx(Number(e.target.value));
                  setSortCol(null);
                  setTableSearch("");
                }}
                className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] text-slate-700"
              >
                {effectiveResults.map((res, idx) => (
                  <option key={idx} value={idx}>
                    结果集 {idx + 1} ({res.row_count} 行)
                  </option>
                ))}
              </select>
            )}
            <button
              type="button"
              onClick={() =>
                exportRowsToCsv(currentResult.columns, sortedRows)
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
                  sortedRows,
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
      </div>

      <div className="p-3">
        {tab === "chart" && effectiveChart && (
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
                    effectiveChart.title,
                    chartOverride
                  )) ||
                effectiveChart.option
              }
              title={effectiveChart.title}
              note={chartOverride === "auto" ? effectiveChart.note : undefined}
              isDynamic={chartOverride === "auto" ? effectiveChart.is_dynamic : false}
              onDrilldown={onDrilldown}
              drilldownDisabled={isBusy}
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
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="relative flex-1 min-w-[180px] max-w-xs">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                <input
                  type="text"
                  value={tableSearch}
                  onChange={(e) => setTableSearch(e.target.value)}
                  placeholder="表内筛选关键词..."
                  className="w-full rounded-lg border border-slate-200 bg-slate-50 py-1 pl-8 pr-7 text-[11px] text-slate-700 outline-none focus:border-indigo-400 focus:bg-white"
                />
                {tableSearch && (
                  <button
                    type="button"
                    onClick={() => setTableSearch("")}
                    className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-700"
                    aria-label="清空筛选"
                  >
                    <X className="h-3 w-3" />
                  </button>
                )}
              </div>
              {tableSearch.trim() ? (
                <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-[10px] font-medium text-indigo-700">
                  命中 {sortedRows.length} / {currentResult.rows.length} 行
                </span>
              ) : (
                <span className="text-[10px] text-slate-400">
                  共 {currentResult.rows.length} 行 · 点击表头排序
                </span>
              )}
            </div>
            <div className="max-h-80 overflow-auto rounded-lg border border-slate-200">
              <table className="min-w-full divide-y divide-slate-200 text-xs">
                <thead className="sticky top-0 z-10 bg-slate-50">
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
                  {sortedRows.length === 0 ? (
                    <tr>
                      <td
                        colSpan={Math.max(1, currentResult.columns.length)}
                        className="px-3 py-6 text-center text-xs text-slate-400"
                      >
                        未找到匹配「{tableSearch}」的数据行
                      </td>
                    </tr>
                  ) : (
                    sortedRows.map((row, rIdx) => (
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
                    ))
                  )}
                </tbody>
                {tableSummary && sortedRows.length >= 2 && (
                  <tfoot className="sticky bottom-0 z-10 border-t border-slate-200 bg-slate-50/95 font-semibold text-slate-800 backdrop-blur-[1px]">
                    <tr>
                      {currentResult.columns.map((col, cIdx) => {
                        const stat = tableSummary[col];
                        const isLabelCol =
                          cIdx === 0 && (!stat || stat.mode === "none");
                        if (isLabelCol) {
                          return (
                            <td
                              key={col}
                              className="whitespace-nowrap px-3 py-1.5 text-left text-[11px] font-semibold text-slate-700"
                            >
                              合计 / 均值
                              <span className="ml-1 font-normal text-slate-400">
                                ({sortedRows.length} 行)
                              </span>
                            </td>
                          );
                        }
                        if (!stat || stat.mode === "none" || stat.value === null) {
                          return (
                            <td
                              key={col}
                              className="whitespace-nowrap px-3 py-1.5 text-right text-[11px] text-slate-400"
                            >
                              —
                            </td>
                          );
                        }
                        return (
                          <td
                            key={col}
                            className="whitespace-nowrap px-3 py-1.5 text-right font-mono tabular-nums text-[11px] text-slate-900"
                            title={
                              stat.mode === "avg"
                                ? `按 ${stat.count} 行计算平均值`
                                : `按 ${stat.count} 行求和`
                            }
                          >
                            {stat.mode === "avg" && (
                              <span className="mr-1 font-sans text-[10px] font-normal text-slate-400">
                                均值
                              </span>
                            )}
                            {formatCellValue(stat.value)}
                          </td>
                        );
                      })}
                    </tr>
                  </tfoot>
                )}
              </table>
            </div>
          </div>
        )}

        {tab === "sql" && (
          <div className="space-y-2.5">
            {effectiveSqls.map((entry, idx) => {
              const isEditing = editedIdx === idx;
              return (
                <div
                  key={idx}
                  className="rounded-lg border border-slate-200 bg-slate-950 p-3 text-slate-100"
                >
                  <div className="mb-1.5 flex items-start justify-between gap-2 text-[11px] text-slate-400">
                    <span className="min-w-0 flex-1 break-words">
                      {entry.sub_query ? `子查询：${entry.sub_query}` : `SQL #${idx + 1}`}
                      {entry.retry ? ` (第 ${entry.retry} 次修正)` : ""}
                    </span>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {knowledgeBaseId && (
                        <button
                          type="button"
                          onClick={() => {
                            if (isEditing) {
                              setEditedIdx(null);
                              setSqlRunError(null);
                            } else {
                              setEditedIdx(idx);
                              setDraftSql(entry.sql);
                              setSqlRunError(null);
                            }
                          }}
                          className="inline-flex items-center gap-1 rounded bg-indigo-600/90 px-2 py-0.5 text-white hover:bg-indigo-500"
                        >
                          <Pencil className="h-3 w-3" />
                          {isEditing ? "取消" : "编辑重跑"}
                        </button>
                      )}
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
                  </div>
                  {isEditing ? (
                    <div className="space-y-2">
                      <textarea
                        value={draftSql}
                        onChange={(e) => setDraftSql(e.target.value)}
                        rows={6}
                        className="w-full rounded-lg border border-slate-700 bg-slate-900 p-2.5 font-mono text-xs leading-relaxed text-emerald-300 outline-none focus:border-indigo-400"
                        spellCheck={false}
                      />
                      {sqlRunError && (
                        <div className="rounded border border-rose-500/40 bg-rose-950/50 px-2.5 py-1.5 text-[11px] text-rose-300">
                          {sqlRunError}
                        </div>
                      )}
                      <div className="flex items-center justify-between text-[11px] text-slate-400">
                        <span>自动经过 sqlglot 只读校验与 RLS/脱敏保护（0 Token）</span>
                        <button
                          type="button"
                          disabled={sqlRunning || !draftSql.trim()}
                          onClick={() => void handleRunEditedSql(idx)}
                          className="inline-flex items-center gap-1 rounded-md bg-emerald-600 px-3 py-1 font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                        >
                          {sqlRunning ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <Play className="h-3 w-3" />
                          )}
                          执行并刷新图表
                        </button>
                      </div>
                    </div>
                  ) : (
                    <pre className="overflow-x-auto font-mono text-xs leading-relaxed text-emerald-300">
                      {entry.sql}
                    </pre>
                  )}
                  {entry.explanation && !isEditing && (
                    <div className="mt-2 border-t border-slate-800 pt-1.5 text-[11px] text-slate-400">
                      {entry.explanation}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
