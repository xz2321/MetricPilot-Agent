import { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  ArrowDownUp,
  BookmarkPlus,
  Check,
  ChevronDown,
  ChevronUp,
  Clock,
  Code2,
  Database,
  Download,
  FileSpreadsheet,
  Loader2,
  Pin,
  Play,
  Search,
  Sparkles,
  Square,
  Table2,
  X,
} from "lucide-react";
import {
  assistCustomSql,
  createKbMetric,
  explainCustomSql,
  fetchKbCatalog,
  runCustomSql,
} from "../lib/api";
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
import {
  formatBilingualLabel,
  setDynamicColumnLabels,
  splitBilingualLabel,
} from "../lib/labels";
import { loadSqlHistory, saveSqlHistory, type SqlHistoryItem } from "../lib/storage";
import {
  computeTableSummary,
  filterTableRows,
  isDetailPreviewQuery,
} from "../lib/tableStats";
import type {
  AssistSqlResult,
  ChartPayload,
  ExplainSqlResult,
  KnowledgeBaseCatalog,
  KnowledgeBaseSummary,
} from "../types/api";
import { EChartsCanvas } from "./EChartsCanvas";
import { MarkdownView } from "./MarkdownView";
import type { PinCardDraft } from "./PinToDashboardModal";

function normalizeEscapedText(text: string): string {
  return text
    .replace(/\r\n/g, "\n")
    .replace(/\\r\\n/g, "\n")
    .replace(/\\n/g, "\n")
    .replace(/\\t/g, "  ")
    .trim();
}

interface SqlWorkbenchModalProps {
  open: boolean;
  userId: string;
  knowledgeBases: KnowledgeBaseSummary[];
  initialKbId: string;
  onClose: () => void;
  onPinCard: (draft: PinCardDraft) => void;
}

export function SqlWorkbenchModal({
  open,
  userId,
  knowledgeBases,
  initialKbId,
  onClose,
  onPinCard,
}: SqlWorkbenchModalProps) {
  const [kbId, setKbId] = useState(initialKbId);
  const [catalog, setCatalog] = useState<KnowledgeBaseCatalog | null>(null);
  const [sql, setSql] = useState("");
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<{
    sql: string;
    columns: string[];
    rows: Array<Record<string, unknown>>;
    row_count: number;
    chart?: ChartPayload | null;
    elapsed_ms: number;
  } | null>(null);
  const [viewMode, setViewMode] = useState<"chart" | "table">("table");
  const [history, setHistory] = useState<SqlHistoryItem[]>(() => loadSqlHistory(userId));
  const [showSaveMetric, setShowSaveMetric] = useState(false);
  const [metricName, setMetricName] = useState("");
  const [metricDesc, setMetricDesc] = useState("");
  const [savingMetric, setSavingMetric] = useState(false);
  const [explaining, setExplaining] = useState(false);
  const [explainResult, setExplainResult] = useState<ExplainSqlResult | null>(null);
  const [explainCollapsed, setExplainCollapsed] = useState(false);
  const [assisting, setAssisting] = useState<"explain" | "optimize" | null>(null);
  const [assistResult, setAssistResult] = useState<AssistSqlResult | null>(null);
  const [assistCollapsed, setAssistCollapsed] = useState(false);
  const [editorCollapsed, setEditorCollapsed] = useState(false);
  const [chartOverride, setChartOverride] = useState<ChartViewMode>("auto");
  const [tableSearch, setTableSearch] = useState("");
  const [sortCol, setSortCol] = useState<string | null>(null);
  const [sortAsc, setSortAsc] = useState(false);
  const [notice, setNotice] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const runAbortRef = useRef<AbortController | null>(null);

  const activeKb = knowledgeBases.find((k) => k.id === kbId);

  useEffect(() => {
    if (open) {
      setKbId(initialKbId || knowledgeBases[0]?.id || "");
      setHistory(loadSqlHistory(userId));
      setError(null);
      setNotice("");
    } else {
      runAbortRef.current?.abort();
      runAbortRef.current = null;
    }
  }, [open, initialKbId, userId]);

  useEffect(() => {
    return () => {
      runAbortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!open || !kbId) return;
    let alive = true;
    fetchKbCatalog(kbId)
      .then((res) => {
        if (!alive) return;
        setCatalog(res);
        const colLabels: Record<string, string> = {};
        for (const tbl of res.tables || []) {
          for (const col of tbl.columns || []) {
            if (col.name && col.description) {
              colLabels[col.name] = col.description;
            }
          }
        }
        setDynamicColumnLabels(colLabels);
        setSql((prev) =>
          prev.trim()
            ? prev
            : res.tables[0]
              ? `SELECT *\nFROM ${res.tables[0].name}\nLIMIT 50`
              : "SELECT 1 AS ok"
        );
      })
      .catch(() => {
        if (alive) setCatalog(null);
      });
    return () => {
      alive = false;
    };
  }, [open, kbId]);

  const kbHistory = useMemo(
    () => history.filter((h) => h.kbId === kbId).slice(0, 10),
    [history, kbId]
  );

  const availableModes = useMemo(() => {
    if (!result || result.rows.length <= 1) return [];
    const cols =
      result.columns.length > 0
        ? result.columns
        : Object.keys(result.rows[0] || {});
    return getAvailableChartModes(result.rows, cols);
  }, [result]);

  const filteredRows = useMemo(() => {
    if (!result) return [];
    return filterTableRows(result.rows, result.columns, tableSearch);
  }, [result, tableSearch]);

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
    if (!result) return null;
    const summary = computeTableSummary(sortedRows, result.columns);
    const hasAgg = result.columns.some((col) => summary[col]?.mode !== "none");
    return hasAgg ? summary : null;
  }, [result, sortedRows]);

  if (!open) return null;

  const toggleSort = (col: string) => {
    if (sortCol === col) {
      setSortAsc((prev) => !prev);
    } else {
      setSortCol(col);
      setSortAsc(false);
    }
  };

  const handleCancelRun = () => {
    runAbortRef.current?.abort();
    runAbortRef.current = null;
  };

  const insertToken = (token: string) => {
    const el = textareaRef.current;
    if (!el) {
      setSql((prev) => `${prev}${prev ? " " : ""}${token}`);
      return;
    }
    const start = el.selectionStart ?? sql.length;
    const end = el.selectionEnd ?? sql.length;
    const next = `${sql.slice(0, start)}${token}${sql.slice(end)}`;
    setSql(next);
    window.requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(start + token.length, start + token.length);
    });
  };

  const handleRun = async () => {
    if (!kbId || !sql.trim() || running) return;
    runAbortRef.current?.abort();
    const controller = new AbortController();
    runAbortRef.current = controller;
    setRunning(true);
    setError(null);
    setNotice("");
    setExplainResult(null);
    setAssistResult(null);
    try {
      const res = await runCustomSql(
        {
          knowledge_base_id: kbId,
          sql: sql.trim(),
          title: "SQL 工作台查询",
        },
        { signal: controller.signal }
      );
      setResult(res);
      setChartOverride("auto");
      setTableSearch("");
      setSortCol(null);
      const preferTable = isDetailPreviewQuery(res.sql, res.columns.length);
      setViewMode(
        !preferTable && res.chart && res.chart.chart_type !== "table_only"
          ? "chart"
          : "table"
      );
      const entry: SqlHistoryItem = {
        id: `${Date.now()}`,
        kbId,
        sql: res.sql,
        rowCount: res.row_count,
        elapsedMs: res.elapsed_ms,
        executedAt: new Date().toISOString(),
      };
      const nextHist = [entry, ...history.filter((h) => !(h.kbId === kbId && h.sql === res.sql))].slice(0, 30);
      setHistory(nextHist);
      saveSqlHistory(userId, nextHist);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        setNotice("已取消 SQL 执行");
      } else {
        setError(err instanceof Error ? err.message : "SQL 执行失败");
      }
    } finally {
      if (runAbortRef.current === controller) {
        runAbortRef.current = null;
      }
      setRunning(false);
    }
  };

  const handleExplain = async () => {
    if (!kbId || !sql.trim() || explaining) return;
    setExplaining(true);
    setError(null);
    setExplainResult(null);
    try {
      const res = await explainCustomSql({ knowledge_base_id: kbId, sql: sql.trim() });
      setExplainResult(res);
      setExplainCollapsed(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "执行计划体检失败");
    } finally {
      setExplaining(false);
    }
  };

  const handleAssist = async (action: "explain" | "optimize") => {
    if (!kbId || !sql.trim() || assisting) return;
    setAssisting(action);
    setError(null);
    setAssistResult(null);
    try {
      const res = await assistCustomSql({ knowledge_base_id: kbId, sql: sql.trim(), action });
      setAssistResult(res);
      setAssistCollapsed(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "AI SQL 副驾驶调用失败");
    } finally {
      setAssisting(null);
    }
  };

  const handleSaveOfficialMetric = async () => {
    if (!kbId || !metricName.trim() || !sql.trim()) return;
    setSavingMetric(true);
    setError(null);
    try {
      const saved = await createKbMetric(kbId, {
        name: metricName.trim(),
        description: metricDesc.trim() || metricName.trim(),
        formula_sql: sql.trim(),
        change_note: "来自 SQL 工作台沉淀",
      });
      setNotice(`已保存官方指标「${saved.name}」（口径版本 v${saved.version_no}）`);
      setShowSaveMetric(false);
      setMetricName("");
      setMetricDesc("");
      void fetchKbCatalog(kbId).then(setCatalog).catch(() => undefined);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存指标失败");
    } finally {
      setSavingMetric(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex flex-col bg-slate-900/45 p-2 sm:p-4 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        className="flex h-full w-full flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-3">
          <div className="flex items-center gap-2.5">
            <Code2 className="h-5 w-5 text-indigo-600" />
            <div>
              <h3 className="text-sm font-bold text-slate-900">轻量 SQL 工作台</h3>
              <p className="text-[11px] text-slate-500">
                自动经 sqlglot 只读校验与 RLS / 脱敏保护（0 Token），支持一键固定看板或沉淀官方指标
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <select
              value={kbId}
              onChange={(e) => {
                setKbId(e.target.value);
                setSql("");
                setResult(null);
              }}
              className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-700"
            >
              {knowledgeBases.map((kb) => (
                <option key={kb.id} value={kb.id}>
                  {kb.name} ({kb.dialect})
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-200 p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
              aria-label="关闭 SQL 工作台"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="flex min-h-0 flex-1 flex-col md:flex-row">
          <aside className="w-full shrink-0 overflow-y-auto border-b border-slate-200 bg-slate-50/70 p-3 md:w-64 md:border-b-0 md:border-r">
            <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold text-slate-600">
              <Database className="h-3.5 w-3.5 text-indigo-600" />
              表与字段（点击插入）
            </div>
            <div className="space-y-2">
              {(catalog?.tables || []).map((t) => (
                <div key={t.id} className="rounded-lg border border-slate-200 bg-white p-2">
                  <button
                    type="button"
                    onClick={() => insertToken(t.name)}
                    className="flex w-full items-center justify-between text-left text-xs font-semibold text-slate-800 hover:text-indigo-700"
                  >
                    <span className="truncate font-mono">{t.name}</span>
                    <span className="shrink-0 text-[10px] font-normal text-slate-400">
                      {t.row_count}
                    </span>
                  </button>
                  <div className="mt-1 flex flex-wrap gap-1">
                    {(t.columns || []).slice(0, 20).map((col) => (
                      <button
                        key={col.id}
                        type="button"
                        onClick={() => insertToken(col.name)}
                        className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600 hover:bg-indigo-50 hover:text-indigo-700"
                        title={col.description || col.data_type}
                      >
                        {col.name}
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </div>

            {kbHistory.length > 0 && (
              <div className="mt-4">
                <div className="mb-1.5 flex items-center gap-1 text-[11px] font-semibold text-slate-600">
                  <Clock className="h-3 w-3 text-slate-400" />
                  最近查询历史
                </div>
                <div className="space-y-1">
                  {kbHistory.map((h) => (
                    <button
                      key={h.id}
                      type="button"
                      onClick={() => setSql(h.sql)}
                      className="w-full rounded-md border border-slate-200 bg-white px-2 py-1.5 text-left hover:border-indigo-300"
                    >
                      <div className="truncate font-mono text-[10px] text-slate-700">
                        {h.sql.replace(/\s+/g, " ")}
                      </div>
                      <div className="text-[9px] text-slate-400">
                        {h.rowCount} 行 · {h.elapsedMs}ms
                      </div>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </aside>

          <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
            <div className="border-b border-slate-200 p-3 space-y-2">
              {!editorCollapsed && (
                <textarea
                  ref={textareaRef}
                  rows={7}
                  value={sql}
                  onChange={(e) => setSql(e.target.value)}
                  onKeyDown={(e) => {
                    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                      e.preventDefault();
                      void handleRun();
                    }
                  }}
                  placeholder="输入只读 SELECT / WITH 查询语句... (Ctrl+Enter 运行)"
                  className="w-full rounded-xl border border-slate-700 bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-100 outline-none focus:border-indigo-500"
                />
              )}
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={running || !sql.trim()}
                    onClick={() => void handleRun()}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                  >
                    {running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5 fill-current" />}
                    运行 SQL (Ctrl+Enter)
                  </button>
                  {running && (
                    <button
                      type="button"
                      onClick={handleCancelRun}
                      className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1.5 font-medium text-rose-700 hover:bg-rose-100"
                    >
                      <Square className="h-3 w-3 fill-current" />
                      取消
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={explaining || !sql.trim()}
                    onClick={() => void handleExplain()}
                    className="inline-flex items-center gap-1 rounded-lg border border-sky-200 bg-sky-50 px-2.5 py-1.5 font-medium text-sky-700 hover:bg-sky-100 disabled:opacity-50"
                    title="运行只读 EXPLAIN 检查全表扫描与预估扫描行数"
                  >
                    {explaining ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Activity className="h-3.5 w-3.5" />
                    )}
                    执行计划体检
                  </button>
                  <button
                    type="button"
                    disabled={Boolean(assisting) || !sql.trim()}
                    onClick={() => void handleAssist("explain")}
                    className="inline-flex items-center gap-1 rounded-lg border border-violet-200 bg-violet-50 px-2.5 py-1.5 font-medium text-violet-700 hover:bg-violet-100 disabled:opacity-50"
                  >
                    {assisting === "explain" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Sparkles className="h-3.5 w-3.5" />
                    )}
                    AI 解释
                  </button>
                  <button
                    type="button"
                    disabled={Boolean(assisting) || !sql.trim()}
                    onClick={() => void handleAssist("optimize")}
                    className="inline-flex items-center gap-1 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1.5 font-medium text-amber-800 hover:bg-amber-100 disabled:opacity-50"
                  >
                    {assisting === "optimize" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Sparkles className="h-3.5 w-3.5" />
                    )}
                    AI 优化
                  </button>
                  {result && (
                    <button
                      type="button"
                      onClick={() =>
                        onPinCard({
                          knowledgeBaseId: kbId,
                          cardTitle: "SQL 工作台分析卡片",
                          sql: result.sql,
                          columns: result.columns,
                          rows: result.rows,
                          chart: result.chart ?? null,
                        })
                      }
                      className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50 px-2.5 py-1.5 font-medium text-indigo-700 hover:bg-indigo-100"
                    >
                      <Pin className="h-3.5 w-3.5" />
                      固定到看板
                    </button>
                  )}
                  {activeKb?.can_edit && (
                    <button
                      type="button"
                      onClick={() => setShowSaveMetric((v) => !v)}
                      className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1.5 font-medium text-emerald-700 hover:bg-emerald-100"
                    >
                      <BookmarkPlus className="h-3.5 w-3.5" />
                      保存为官方指标
                    </button>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  {result && (
                    <span className="text-[11px] text-slate-500">
                      返回 {result.row_count} 行 · {result.elapsed_ms}ms
                    </span>
                  )}
                  <button
                    type="button"
                    onClick={() => setEditorCollapsed((v) => !v)}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                    title={editorCollapsed ? "展开 SQL 编辑区" : "收起 SQL 编辑区以便查看结果"}
                  >
                    {editorCollapsed ? (
                      <>
                        <ChevronDown className="h-3.5 w-3.5" />
                        展开编辑区
                      </>
                    ) : (
                      <>
                        <ChevronUp className="h-3.5 w-3.5" />
                        收起编辑区
                      </>
                    )}
                  </button>
                </div>
              </div>

              {showSaveMetric && (
                <div className="flex flex-wrap items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50/50 p-2.5 text-xs">
                  <input
                    type="text"
                    value={metricName}
                    onChange={(e) => setMetricName(e.target.value)}
                    placeholder="指标名称（如：近30天毛利率）"
                    className="min-w-[160px] flex-1 rounded-md border border-slate-200 bg-white px-2.5 py-1"
                  />
                  <input
                    type="text"
                    value={metricDesc}
                    onChange={(e) => setMetricDesc(e.target.value)}
                    placeholder="口径说明（可选）"
                    className="min-w-[200px] flex-1 rounded-md border border-slate-200 bg-white px-2.5 py-1"
                  />
                  <button
                    type="button"
                    disabled={savingMetric || !metricName.trim()}
                    onClick={() => void handleSaveOfficialMetric()}
                    className="rounded-md bg-emerald-600 px-3 py-1 font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                  >
                    {savingMetric ? "保存中..." : "确认入库"}
                  </button>
                </div>
              )}

              {error && (
                <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                  {error}
                </div>
              )}
              {notice && (
                <div className="flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
                  <Check className="h-3.5 w-3.5" />
                  {notice}
                </div>
              )}

              {explainResult && (
                <div className="rounded-lg border border-sky-200 bg-sky-50/70 px-2.5 py-2 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => setExplainCollapsed((v) => !v)}
                      className="flex min-w-0 items-center gap-1.5 text-left font-semibold text-sky-900 hover:text-sky-700"
                      title={explainCollapsed ? "展开执行计划体检" : "收起执行计划体检"}
                    >
                      {explainCollapsed ? (
                        <ChevronDown className="h-3.5 w-3.5 shrink-0" />
                      ) : (
                        <ChevronUp className="h-3.5 w-3.5 shrink-0" />
                      )}
                      <span>
                        EXPLAIN 体检（{explainResult.dialect} · {explainResult.elapsed_ms}ms）
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                          explainResult.has_seq_scan
                            ? "bg-amber-100 text-amber-800"
                            : "bg-emerald-100 text-emerald-700"
                        }`}
                      >
                        {explainResult.has_seq_scan ? "含全表扫描" : "无明显全表扫描"}
                      </span>
                    </button>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => setExplainCollapsed((v) => !v)}
                        className="rounded px-1.5 py-0.5 text-[10px] text-sky-700 hover:bg-sky-100"
                      >
                        {explainCollapsed ? "展开" : "收起"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setExplainResult(null)}
                        className="rounded p-0.5 text-slate-400 hover:bg-sky-100 hover:text-slate-700"
                        aria-label="关闭执行计划体检"
                        title="关闭"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                  {!explainCollapsed && (
                    <div className="mt-1.5 space-y-1.5">
                      <div className="flex flex-wrap gap-3 text-[11px] text-slate-600">
                        {explainResult.estimated_rows !== null && (
                          <span>预估行数：{explainResult.estimated_rows.toLocaleString()}</span>
                        )}
                        {explainResult.estimated_cost !== null && (
                          <span>预估代价：{explainResult.estimated_cost}</span>
                        )}
                      </div>
                      {explainResult.warnings.map((w, i) => (
                        <div key={i} className="text-[11px] text-slate-700">
                          • {w}
                        </div>
                      ))}
                      {explainResult.plan_lines.length > 0 && (
                        <pre className="max-h-28 overflow-auto rounded bg-slate-950 p-2 font-mono text-[10px] text-slate-200">
                          {explainResult.plan_lines.join("\n")}
                        </pre>
                      )}
                    </div>
                  )}
                </div>
              )}

              {assistResult && (
                <div className="rounded-lg border border-violet-200 bg-violet-50/60 px-2.5 py-2 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => setAssistCollapsed((v) => !v)}
                      className="flex min-w-0 items-center gap-1.5 text-left font-semibold text-violet-900 hover:text-violet-700"
                      title={assistCollapsed ? "展开 AI 分析内容" : "收起 AI 分析内容"}
                    >
                      {assistCollapsed ? (
                        <ChevronDown className="h-3.5 w-3.5 shrink-0" />
                      ) : (
                        <ChevronUp className="h-3.5 w-3.5 shrink-0" />
                      )}
                      <span>
                        AI SQL 副驾驶 ·{" "}
                        {assistResult.action === "explain" ? "逻辑解释" : "优化建议"}
                      </span>
                      {assistCollapsed && (
                        <span className="truncate text-[10px] font-normal text-slate-500">
                          （已收起，点击展开）
                        </span>
                      )}
                    </button>
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        onClick={() => setAssistCollapsed((v) => !v)}
                        className="rounded px-1.5 py-0.5 text-[10px] text-violet-700 hover:bg-violet-100"
                      >
                        {assistCollapsed ? "展开" : "收起"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setAssistResult(null)}
                        className="rounded p-0.5 text-slate-400 hover:bg-violet-100 hover:text-slate-700"
                        aria-label="关闭 AI 副驾驶"
                        title="关闭"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                  {!assistCollapsed && (
                    <div className="mt-1.5 space-y-1.5">
                      <div className="max-h-56 overflow-y-auto pr-1 text-xs leading-relaxed text-slate-700 [&_p]:my-1 [&_ol]:my-1 [&_ul]:my-1 [&_li]:my-0.5 [&_code]:text-[11px]">
                        <MarkdownView content={normalizeEscapedText(assistResult.explanation)} />
                      </div>
                      {assistResult.tips.length > 0 && (
                        <ul className="list-disc pl-4 text-[11px] text-slate-600 space-y-0.5">
                          {assistResult.tips.map((tip, i) => (
                            <li key={i}>{normalizeEscapedText(tip)}</li>
                          ))}
                        </ul>
                      )}
                      {assistResult.suggested_sql && (
                        <div className="space-y-1.5 pt-1">
                          <pre className="max-h-32 overflow-auto rounded bg-slate-950 p-2 font-mono text-[10px] text-emerald-300">
                            {normalizeEscapedText(assistResult.suggested_sql)}
                          </pre>
                          <button
                            type="button"
                            onClick={() => {
                              setSql(normalizeEscapedText(assistResult.suggested_sql));
                              setNotice("已将优化 SQL 填入编辑器");
                            }}
                            className="rounded-md bg-violet-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-violet-500"
                          >
                            应用优化 SQL
                          </button>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="flex-1 overflow-auto p-3">
              {!result ? (
                <div className="flex h-full items-center justify-center text-xs text-slate-400">
                  点击左侧表名/字段快速拼写 SQL，按 Ctrl+Enter 运行查看结果与图表
                </div>
              ) : (
                <div className="space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div className="flex items-center gap-1.5">
                      {((result.chart && result.chart.chart_type !== "table_only") ||
                        availableModes.length > 1) && (
                        <button
                          type="button"
                          onClick={() => setViewMode("chart")}
                          className={`rounded-md px-2.5 py-1 font-medium ${
                            viewMode === "chart"
                              ? "bg-indigo-100 text-indigo-700"
                              : "text-slate-600 hover:bg-slate-100"
                          }`}
                        >
                          图表预览
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => setViewMode("table")}
                        className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium ${
                          viewMode === "table"
                            ? "bg-indigo-100 text-indigo-700"
                            : "text-slate-600 hover:bg-slate-100"
                        }`}
                      >
                        <Table2 className="h-3.5 w-3.5" />
                        明细表 ({result.row_count})
                      </button>
                    </div>
                    {viewMode === "table" && (
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => exportRowsToCsv(result.columns, sortedRows)}
                          className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50"
                        >
                          <Download className="h-3 w-3" />
                          导出 CSV
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            const labels: Record<string, string> = {};
                            for (const c of result.columns) {
                              labels[c] = formatBilingualLabel(c);
                            }
                            exportRowsToExcel(
                              result.columns,
                              sortedRows,
                              "sql-workbench-export.xls",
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

                  {viewMode === "chart" ? (
                    <div className="space-y-2">
                      {availableModes.length > 1 && (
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
                      {(() => {
                        const overrideOption =
                          chartOverride !== "auto" && result.rows.length > 1
                            ? buildClientChartOption(
                                result.rows,
                                result.columns.length > 0
                                  ? result.columns
                                  : Object.keys(result.rows[0] || {}),
                                result.chart?.title || "SQL 工作台查询",
                                chartOverride
                              )
                            : null;
                        const activeOption = overrideOption || result.chart?.option;
                        if (!activeOption) {
                          return (
                            <div className="rounded-lg border border-dashed border-slate-200 py-8 text-center text-xs text-slate-400">
                              当前查询结果暂不支持自动绘图，请切换上方图表类型或查看明细表
                            </div>
                          );
                        }
                        return (
                          <EChartsCanvas
                            option={activeOption}
                            title={result.chart?.title || "SQL 工作台查询"}
                            note={chartOverride === "auto" ? result.chart?.note : undefined}
                          />
                        );
                      })()}
                    </div>
                  ) : (
                    <div className="space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="relative min-w-[180px] max-w-xs flex-1">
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
                            命中 {sortedRows.length} / {result.rows.length} 行
                          </span>
                        ) : (
                          <span className="text-[10px] text-slate-400">
                            共 {result.rows.length} 行 · 点击表头排序
                          </span>
                        )}
                      </div>
                      <div className="overflow-auto rounded-lg border border-slate-200">
                        <table className="min-w-full divide-y divide-slate-200 text-xs">
                          <thead className="sticky top-0 bg-slate-50">
                            <tr>
                              {result.columns.map((col) => {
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
                                          <span className="block font-semibold text-slate-800">
                                            {zh}
                                          </span>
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
                            {sortedRows.map((row, idx) => (
                              <tr key={idx} className="hover:bg-slate-50/70">
                                {result.columns.map((col) => {
                                  const val = row[col];
                                  const num = isNumericValue(val);
                                  return (
                                    <td
                                      key={col}
                                      className={`whitespace-nowrap px-3 py-1.5 text-slate-700 ${
                                        num ? "text-right font-mono tabular-nums" : "text-left"
                                      }`}
                                    >
                                      {formatCellValue(val)}
                                    </td>
                                  );
                                })}
                              </tr>
                            ))}
                          </tbody>
                          {tableSummary && (
                            <tfoot className="border-t-2 border-slate-200 bg-slate-50 font-semibold text-slate-700">
                              <tr>
                                {result.columns.map((col, idx) => {
                                  const stat = tableSummary[col];
                                  if (idx === 0 && (!stat || stat.mode === "none")) {
                                    return (
                                      <td
                                        key={col}
                                        className="whitespace-nowrap px-3 py-1.5 text-left text-[11px] text-slate-500"
                                      >
                                        汇总（{sortedRows.length} 行）
                                      </td>
                                    );
                                  }
                                  if (!stat || stat.mode === "none") {
                                    return <td key={col} className="px-3 py-1.5" />;
                                  }
                                  return (
                                    <td
                                      key={col}
                                      className="whitespace-nowrap px-3 py-1.5 text-right font-mono text-[11px] tabular-nums"
                                    >
                                      <span className="mr-1 font-sans text-[10px] font-normal text-slate-400">
                                        {stat.mode === "avg" ? "均值" : "合计"}
                                      </span>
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
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
