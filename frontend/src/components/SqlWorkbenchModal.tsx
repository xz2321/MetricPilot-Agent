import { useEffect, useMemo, useRef, useState } from "react";
import {
  BookmarkPlus,
  Check,
  Clock,
  Code2,
  Database,
  Loader2,
  Pin,
  Play,
  Table2,
  X,
} from "lucide-react";
import { createKbMetric, fetchKbCatalog, runCustomSql } from "../lib/api";
import { formatCellValue, isNumericValue } from "../lib/format";
import { loadSqlHistory, saveSqlHistory, type SqlHistoryItem } from "../lib/storage";
import type { ChartPayload, KnowledgeBaseCatalog, KnowledgeBaseSummary } from "../types/api";
import { EChartsCanvas } from "./EChartsCanvas";
import type { PinCardDraft } from "./PinToDashboardModal";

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
  const [notice, setNotice] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const activeKb = knowledgeBases.find((k) => k.id === kbId);

  useEffect(() => {
    if (open) {
      setKbId(initialKbId || knowledgeBases[0]?.id || "");
      setHistory(loadSqlHistory(userId));
      setError(null);
      setNotice("");
    }
  }, [open, initialKbId, userId]);

  useEffect(() => {
    if (!open || !kbId) return;
    let alive = true;
    fetchKbCatalog(kbId)
      .then((res) => {
        if (!alive) return;
        setCatalog(res);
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

  if (!open) return null;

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
    setRunning(true);
    setError(null);
    setNotice("");
    try {
      const res = await runCustomSql({
        knowledge_base_id: kbId,
        sql: sql.trim(),
        title: "SQL 工作台查询",
      });
      setResult(res);
      setViewMode(res.chart && res.chart.chart_type !== "table_only" ? "chart" : "table");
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
      setError(err instanceof Error ? err.message : "SQL 执行失败");
    } finally {
      setRunning(false);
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
                {result && (
                  <span className="text-[11px] text-slate-500">
                    返回 {result.row_count} 行 · {result.elapsed_ms}ms
                  </span>
                )}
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
            </div>

            <div className="flex-1 overflow-auto p-3">
              {!result ? (
                <div className="flex h-full items-center justify-center text-xs text-slate-400">
                  点击左侧表名/字段快速拼写 SQL，按 Ctrl+Enter 运行查看结果与图表
                </div>
              ) : (
                <div className="space-y-2.5">
                  <div className="flex items-center gap-1.5 text-xs">
                    {result.chart && result.chart.chart_type !== "table_only" && (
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

                  {viewMode === "chart" && result.chart ? (
                    <EChartsCanvas option={result.chart.option} title={result.chart.title} />
                  ) : (
                    <div className="overflow-auto rounded-lg border border-slate-200">
                      <table className="min-w-full divide-y divide-slate-200 text-xs">
                        <thead className="sticky top-0 bg-slate-50">
                          <tr>
                            {result.columns.map((col) => (
                              <th
                                key={col}
                                className="whitespace-nowrap px-3 py-2 text-left font-semibold text-slate-700"
                              >
                                {col}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 bg-white">
                          {result.rows.map((row, idx) => (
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
                      </table>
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
