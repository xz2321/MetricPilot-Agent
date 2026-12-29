import { useEffect, useMemo, useState } from "react";
import {
  BellRing,
  BookOpen,
  ChevronDown,
  ChevronUp,
  Database,
  History,
  Loader2,
  RotateCcw,
  Search,
  Sparkles,
  Table2,
  X,
} from "lucide-react";
import { fetchKbCatalog, fetchMetricVersions, rollbackMetricVersion } from "../lib/api";
import type { KnowledgeBaseCatalog, KnowledgeBaseSummary, MetricVersionItem } from "../types/api";

export interface MetricAlertPrefill {
  kbId: string;
  name: string;
  metricLabel: string;
  sqlQuery: string;
}

interface MetricCatalogModalProps {
  open: boolean;
  knowledgeBases: KnowledgeBaseSummary[];
  initialKbId: string;
  initialTab?: "metrics" | "tables";
  initialTableName?: string | null;
  onClose: () => void;
  onAskMetric: (kbId: string, prompt: string) => void;
  onCreateAlert: (prefill: MetricAlertPrefill) => void;
}

const ROLE_LABELS: Record<string, string> = {
  pk: "主键",
  fk: "外键",
  time: "时间",
  measure: "度量",
  dimension: "维度",
};

export function MetricCatalogModal({
  open,
  knowledgeBases,
  initialKbId,
  initialTab = "metrics",
  initialTableName = null,
  onClose,
  onAskMetric,
  onCreateAlert,
}: MetricCatalogModalProps) {
  const [kbId, setKbId] = useState(initialKbId);
  const [tab, setTab] = useState<"metrics" | "tables" | "versions">(initialTab);
  const [query, setQuery] = useState("");
  const [catalog, setCatalog] = useState<KnowledgeBaseCatalog | null>(null);
  const [versions, setVersions] = useState<MetricVersionItem[]>([]);
  const [rollingBackId, setRollingBackId] = useState<string | null>(null);
  const [versionNotice, setVersionNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expandedTableId, setExpandedTableId] = useState<string | null>(null);
  const activeKbSummary = knowledgeBases.find((k) => k.id === kbId);

  const loadVersions = async (targetKb: string) => {
    try {
      setVersions(await fetchMetricVersions(targetKb));
    } catch {
      setVersions([]);
    }
  };

  useEffect(() => {
    if (open && kbId && tab === "versions") {
      void loadVersions(kbId);
    }
  }, [open, kbId, tab]);

  useEffect(() => {
    if (open) {
      setKbId(initialKbId || knowledgeBases[0]?.id || "");
      setTab(initialTab);
      setQuery("");
    }
  }, [open, initialKbId, initialTab, knowledgeBases]);

  useEffect(() => {
    if (!open || !kbId) return;
    let active = true;
    setLoading(true);
    setError(null);
    fetchKbCatalog(kbId)
      .then((res) => {
        if (!active) return;
        setCatalog(res);
        if (initialTableName) {
          const cleanTarget = initialTableName.trim().toLowerCase().split(".").pop() || "";
          const matched = res.tables.find(
            (t) =>
              t.name.toLowerCase() === initialTableName.trim().toLowerCase() ||
              t.name.toLowerCase().split(".").pop() === cleanTarget
          );
          if (matched) {
            setTab("tables");
            setExpandedTableId(matched.id);
            window.setTimeout(() => {
              document
                .getElementById(`catalog-tbl-${matched.id}`)
                ?.scrollIntoView({ behavior: "smooth", block: "center" });
            }, 80);
            return;
          }
        }
        setExpandedTableId(res.tables[0]?.id ?? null);
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : "加载指标目录失败");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open, kbId, initialTableName]);

  const filteredMetrics = useMemo(() => {
    const list = catalog?.metrics ?? [];
    const q = query.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (m) =>
        m.name.toLowerCase().includes(q) ||
        m.description.toLowerCase().includes(q) ||
        m.formula_sql.toLowerCase().includes(q) ||
        m.aliases.some((a) => a.toLowerCase().includes(q))
    );
  }, [catalog, query]);

  const filteredTables = useMemo(() => {
    const list = catalog?.tables ?? [];
    const q = query.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (t) =>
        t.name.toLowerCase().includes(q) ||
        t.description.toLowerCase().includes(q) ||
        (t.columns ?? []).some(
          (c) =>
            c.name.toLowerCase().includes(q) ||
            c.description.toLowerCase().includes(q) ||
            c.aliases.some((a) => a.toLowerCase().includes(q))
        )
    );
  }, [catalog, query]);

  if (!open) return null;

  const firstFactTable =
    catalog?.tables.find((t) => t.role === "fact")?.name || catalog?.tables[0]?.name || "";

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        className="flex h-[84vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-6 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600">
              <BookOpen className="h-4.5 w-4.5" />
            </div>
            <div>
              <h2 className="text-base font-bold text-slate-900">指标字典与数据目录</h2>
              <p className="text-xs text-slate-500">
                面向业务人员查看官方指标口径、计算公式与表字段说明，一键发起问数或配置告警
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <select
              value={kbId}
              onChange={(e) => setKbId(e.target.value)}
              className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-800 outline-none focus:border-indigo-500"
            >
              {knowledgeBases.map((kb) => (
                <option key={kb.id} value={kb.id}>
                  {kb.name}（{kb.table_count} 表）
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              aria-label="关闭指标目录"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        {/* Filter bar */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 bg-slate-50/70 px-6 py-2.5">
          <div className="inline-flex items-center gap-1 rounded-lg bg-slate-200/70 p-0.5">
            <button
              type="button"
              onClick={() => setTab("metrics")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1 text-xs font-medium transition ${
                tab === "metrics"
                  ? "bg-white text-indigo-700 shadow-2xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Sparkles className="h-3.5 w-3.5" />
              官方指标口径 ({catalog?.metrics.length ?? 0})
            </button>
            <button
              type="button"
              onClick={() => setTab("tables")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1 text-xs font-medium transition ${
                tab === "tables"
                  ? "bg-white text-indigo-700 shadow-2xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Table2 className="h-3.5 w-3.5" />
              数据表与字段 ({catalog?.tables.length ?? 0})
            </button>
            <button
              type="button"
              onClick={() => setTab("versions")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1 text-xs font-medium transition ${
                tab === "versions"
                  ? "bg-white text-indigo-700 shadow-2xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <History className="h-3.5 w-3.5" />
              口径版本 ({versions.length})
            </button>
          </div>

          <div className="relative w-full sm:w-72">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={tab === "metrics" ? "搜索指标名称、别名或公式..." : "搜索表名、字段名或业务含义..."}
              className="w-full rounded-lg border border-slate-200 bg-white py-1.5 pl-8 pr-3 text-xs outline-none focus:border-indigo-500"
            />
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-6">
          {loading ? (
            <div className="flex items-center justify-center py-16 text-xs text-slate-400">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              正在加载指标目录...
            </div>
          ) : error ? (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-700">
              {error}
            </div>
          ) : tab === "versions" ? (
            <div className="space-y-3">
              {versionNotice && (
                <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs text-emerald-700">
                  {versionNotice}
                </div>
              )}
              {versions.length === 0 ? (
                <div className="py-16 text-center text-xs text-slate-400">
                  暂无口径变更历史版本；每次编辑指标、导入知识包或 SQL 工作台沉淀指标时会自动生成快照。
                </div>
              ) : (
                versions.map((ver) => (
                  <div
                    key={ver.id}
                    className="rounded-xl border border-slate-200 bg-white p-4 space-y-2"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 font-mono font-semibold text-indigo-700">
                          v{ver.version_no}
                        </span>
                        <span className="font-semibold text-slate-800">
                          {ver.change_note || "口径快照"}
                        </span>
                        <span className="text-[11px] text-slate-500">
                          @{ver.actor_username} ·{" "}
                          {ver.created_at ? new Date(ver.created_at).toLocaleString() : ""}
                        </span>
                      </div>
                      {activeKbSummary?.can_edit && (
                        <button
                          type="button"
                          disabled={rollingBackId === ver.id}
                          onClick={async () => {
                            if (!window.confirm(`确认将官方指标口径回滚至 v${ver.version_no}？`)) return;
                            setRollingBackId(ver.id);
                            setVersionNotice(null);
                            try {
                              const res = await rollbackMetricVersion(kbId, ver.id);
                              setVersionNotice(
                                `已回滚至 v${res.target_version_no}（生成新快照 v${res.new_version_no}，恢复 ${res.restored_count} 项指标）`
                              );
                              await Promise.all([loadVersions(kbId), fetchKbCatalog(kbId).then(setCatalog)]);
                            } catch (err) {
                              setError(err instanceof Error ? err.message : "回滚失败");
                            } finally {
                              setRollingBackId(null);
                            }
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1 text-[11px] font-medium text-amber-800 hover:bg-amber-100 disabled:opacity-50"
                        >
                          <RotateCcw className="h-3 w-3" />
                          回滚到此版本
                        </button>
                      )}
                    </div>
                    <div className="text-[11px] text-slate-600">{ver.diff_summary}</div>
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {ver.metrics.slice(0, 12).map((m, idx) => (
                        <span
                          key={`${ver.id}-${idx}`}
                          className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[10px] text-slate-600"
                          title={m.formula_sql || m.description}
                        >
                          {m.name}
                        </span>
                      ))}
                      {ver.metrics.length > 12 && (
                        <span className="text-[10px] text-slate-400">
                          +{ver.metrics.length - 12} 项
                        </span>
                      )}
                    </div>
                  </div>
                ))
              )}
            </div>
          ) : tab === "metrics" ? (
            filteredMetrics.length === 0 ? (
              <div className="py-16 text-center text-xs text-slate-400">
                当前筛选下暂无官方指标
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                {filteredMetrics.map((m) => (
                  <div
                    key={m.id}
                    className="flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-4 shadow-2xs transition hover:border-indigo-200"
                  >
                    <div className="space-y-2">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="text-sm font-semibold text-slate-900">{m.name}</span>
                            {m.is_default && (
                              <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-[10px] font-medium text-indigo-700 ring-1 ring-indigo-200">
                                默认口径
                              </span>
                            )}
                          </div>
                          {m.aliases.length > 0 && (
                            <div className="mt-0.5 text-[11px] text-slate-400">
                              同义词：{m.aliases.join(" / ")}
                            </div>
                          )}
                        </div>
                      </div>
                      {m.description && (
                        <p className="text-xs leading-relaxed text-slate-600">{m.description}</p>
                      )}
                      {m.formula_sql && (
                        <div className="rounded-lg bg-slate-900 px-3 py-2 font-mono text-[11px] text-emerald-300 overflow-x-auto">
                          {m.formula_sql}
                        </div>
                      )}
                      {m.dependent_columns && m.dependent_columns.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1 text-[10px] text-slate-500">
                          <span>依赖字段：</span>
                          {m.dependent_columns.slice(0, 6).map((c) => (
                            <span
                              key={c}
                              className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-600"
                            >
                              {c}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>

                    <div className="mt-3 flex items-center justify-end gap-2 border-t border-slate-100 pt-2.5">
                      <button
                        type="button"
                        onClick={() => {
                          const sqlTpl =
                            m.formula_sql && firstFactTable
                              ? `SELECT ${m.formula_sql} AS metric_value FROM ${firstFactTable}`
                              : firstFactTable
                                ? `SELECT COUNT(*) AS metric_value FROM ${firstFactTable}`
                                : "";
                          onCreateAlert({
                            kbId,
                            name: `${m.name} 阈值告警`,
                            metricLabel: m.name,
                            sqlQuery: sqlTpl,
                          });
                        }}
                        className="inline-flex items-center gap-1 rounded-lg border border-amber-200 bg-amber-50/70 px-2.5 py-1 text-[11px] font-medium text-amber-800 hover:bg-amber-100"
                      >
                        <BellRing className="h-3 w-3" />
                        设阈值告警
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          onAskMetric(
                            kbId,
                            `请按月度趋势与核心维度分析「${m.name}」的整体表现及异常波动`
                          );
                          onClose();
                        }}
                        className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-indigo-500"
                      >
                        <Sparkles className="h-3 w-3" />
                        立即分析
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )
          ) : filteredTables.length === 0 ? (
            <div className="py-16 text-center text-xs text-slate-400">
              当前筛选下暂无匹配数据表
            </div>
          ) : (
            <div className="space-y-3">
              {filteredTables.map((tbl) => {
                const isOpen = expandedTableId === tbl.id;
                const cols = tbl.columns ?? [];
                return (
                  <div
                    key={tbl.id}
                    id={`catalog-tbl-${tbl.id}`}
                    className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xs"
                  >
                    <button
                      type="button"
                      onClick={() => setExpandedTableId(isOpen ? null : tbl.id)}
                      className="flex w-full flex-wrap items-center justify-between gap-2 px-4 py-3 text-left transition hover:bg-slate-50"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <Database className="h-3.5 w-3.5 text-indigo-500" />
                          <span className="font-mono text-xs font-semibold text-slate-900">
                            {tbl.name}
                          </span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                              tbl.role === "fact"
                                ? "bg-indigo-50 text-indigo-700"
                                : "bg-emerald-50 text-emerald-700"
                            }`}
                          >
                            {tbl.role === "fact" ? "事实表" : "维度表"}
                          </span>
                          <span className="text-[11px] text-slate-400">
                            {tbl.row_count.toLocaleString()} 行 · {cols.length} 字段
                          </span>
                          {tbl.min_date && tbl.max_date && (
                            <span className="text-[11px] text-slate-400">
                              · {tbl.min_date} ~ {tbl.max_date}
                            </span>
                          )}
                        </div>
                        {tbl.description && (
                          <p className="mt-1 text-xs text-slate-500">{tbl.description}</p>
                        )}
                      </div>
                      <span className="inline-flex items-center gap-2">
                        <span
                          role="button"
                          tabIndex={0}
                          onClick={(e) => {
                            e.stopPropagation();
                            onAskMetric(
                              kbId,
                              `请先概览数据表「${tbl.name}」的核心指标分布与数据趋势`
                            );
                            onClose();
                          }}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.stopPropagation();
                              onAskMetric(kbId, `请先概览数据表「${tbl.name}」的核心指标分布与数据趋势`);
                              onClose();
                            }
                          }}
                          className="rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[10px] font-medium text-indigo-700 hover:bg-indigo-100"
                        >
                          分析此表
                        </span>
                        {isOpen ? (
                          <ChevronUp className="h-4 w-4 text-slate-400" />
                        ) : (
                          <ChevronDown className="h-4 w-4 text-slate-400" />
                        )}
                      </span>
                    </button>
                    {isOpen && cols.length > 0 && (
                      <div className="overflow-x-auto border-t border-slate-100">
                        <table className="min-w-full divide-y divide-slate-100 text-xs">
                          <thead className="bg-slate-50 text-left text-[11px] text-slate-500">
                            <tr>
                              <th className="px-4 py-2 font-medium">字段名</th>
                              <th className="px-4 py-2 font-medium">类型</th>
                              <th className="px-4 py-2 font-medium">角色</th>
                              <th className="px-4 py-2 font-medium">业务含义说明</th>
                              <th className="px-4 py-2 font-medium">常见枚举值</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100">
                            {cols.map((col) => (
                              <tr key={col.id} className="hover:bg-slate-50/70">
                                <td className="whitespace-nowrap px-4 py-2 font-mono text-[11px] font-medium text-slate-800">
                                  {col.name}
                                </td>
                                <td className="whitespace-nowrap px-4 py-2 font-mono text-[10px] text-slate-500">
                                  {col.data_type}
                                </td>
                                <td className="whitespace-nowrap px-4 py-2">
                                  <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                                    {ROLE_LABELS[col.role] || col.role}
                                  </span>
                                </td>
                                <td className="px-4 py-2 text-[11px] text-slate-600">
                                  {col.description || col.aliases.join(" / ") || "-"}
                                </td>
                                <td className="px-4 py-2 text-[10px] text-slate-500">
                                  {col.enum_values.length > 0 ? col.enum_values.join("、") : "-"}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
