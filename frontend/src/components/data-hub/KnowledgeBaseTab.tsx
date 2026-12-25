import { useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Building2,
  Check,
  CheckCircle2,
  Download,
  FileText,
  Globe,
  Loader2,
  Lock,
  Pencil,
  SlidersHorizontal,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import {
  ackDriftAlert,
  batchSaveKbMetrics,
  checkKbSchemaDrift,
  deleteKnowledgeBase,
  exportKbBundle,
  extractMetricsFromDocument,
  fetchDriftAlerts,
  importKbBundle,
  renameKnowledgeBase,
  updateKbVisibility,
} from "../../lib/api";
import type {
  ExtractedMetricCandidate,
  KnowledgeBaseSummary,
  SchemaDriftAlert,
  SchemaDriftReport,
} from "../../types/api";

interface KnowledgeBaseTabProps {
  knowledgeBases: KnowledgeBaseSummary[];
  isAdmin?: boolean;
  onRefresh: () => Promise<void>;
  onEditKb: (kbId: string) => void;
}

export function KnowledgeBaseTab({
  knowledgeBases,
  isAdmin = false,
  onRefresh,
  onEditKb,
}: KnowledgeBaseTabProps) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftName, setDraftName] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [driftByKb, setDriftByKb] = useState<Record<string, SchemaDriftReport>>({});
  const [driftAlerts, setDriftAlerts] = useState<SchemaDriftAlert[]>([]);
  const [docKb, setDocKb] = useState<KnowledgeBaseSummary | null>(null);
  const [docCandidates, setDocCandidates] = useState<ExtractedMetricCandidate[]>([]);
  const [docSelected, setDocSelected] = useState<Record<number, boolean>>({});
  const [docBusy, setDocBusy] = useState(false);
  const [docNotice, setDocNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!docNotice) return;
    const timer = window.setTimeout(() => setDocNotice(null), 3000);
    return () => window.clearTimeout(timer);
  }, [docNotice]);

  useEffect(() => {
    void fetchDriftAlerts(true)
      .then((items) => setDriftAlerts(items))
      .catch(() => {});
  }, []);

  const handleAckAlert = async (alertId: string) => {
    try {
      await ackDriftAlert(alertId);
      setDriftAlerts((prev) => prev.filter((a) => a.id !== alertId));
    } catch {
      // ignore
    }
  };

  const handleExtractDoc = async (file: File) => {
    if (!docKb) return;
    setDocBusy(true);
    setDocNotice(null);
    setError(null);
    try {
      const res = await extractMetricsFromDocument(docKb.id, file);
      setDocCandidates(res.candidates);
      const checks: Record<number, boolean> = {};
      res.candidates.forEach((_, idx) => {
        checks[idx] = true;
      });
      setDocSelected(checks);
      setDocNotice(
        `已从「${res.filename}」提取 ${res.candidates.length} 条候选指标，请核对后一键入库`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "口径文档解析失败");
    } finally {
      setDocBusy(false);
    }
  };

  const handleSaveExtractedMetrics = async () => {
    if (!docKb) return;
    const picked = docCandidates.filter((_, idx) => docSelected[idx]);
    if (picked.length === 0) {
      setError("请至少勾选一条要导入的指标");
      return;
    }
    setDocBusy(true);
    setError(null);
    try {
      const res = await batchSaveKbMetrics(docKb.id, picked);
      setDocNotice(`已成功入库 ${res.total} 条指标（新增 ${res.added}，更新 ${res.updated}）`);
      await onRefresh();
      window.setTimeout(() => {
        setDocKb(null);
        setDocCandidates([]);
        setDocNotice(null);
      }, 1200);
    } catch (err) {
      setError(err instanceof Error ? err.message : "批量保存指标失败");
    } finally {
      setDocBusy(false);
    }
  };

  const handleCheckDrift = async (kbId: string) => {
    setBusyId(`drift-${kbId}`);
    setError(null);
    try {
      const report = await checkKbSchemaDrift(kbId);
      setDriftByKb((prev) => ({ ...prev, [kbId]: report }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "表结构巡检失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleRename = async (kbId: string) => {
    const trimmed = draftName.trim();
    if (!trimmed) return;
    setBusyId(kbId);
    setError(null);
    try {
      await renameKnowledgeBase(kbId, trimmed);
      setEditingId(null);
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "重命名失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (kb: KnowledgeBaseSummary) => {
    if (!window.confirm(`确认删除知识库「${kb.name}」？受管上传表将被同步清理。`)) {
      return;
    }
    setBusyId(kb.id);
    setError(null);
    try {
      await deleteKnowledgeBase(kb.id);
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleVisibility = async (kb: KnowledgeBaseSummary) => {
    const nextVis = kb.visibility === "public" ? "private" : "public";
    setBusyId(kb.id);
    setError(null);
    try {
      await updateKbVisibility(kb.id, nextVis);
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "切换可见性失败");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-3">
      {error && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
          {error}
        </div>
      )}
      {driftAlerts.length > 0 && (
        <div className="space-y-1.5 rounded-xl border border-amber-200 bg-amber-50/80 p-3">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-900">
            <AlertTriangle className="h-3.5 w-3.5 text-amber-600" />
            表结构漂移告警（{driftAlerts.length} 条未读）
          </div>
          {driftAlerts.map((alert) => (
            <div
              key={alert.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-white/80 px-2.5 py-1.5 text-[11px] text-amber-950"
            >
              <div>
                <span className="font-semibold">「{alert.knowledge_base_name}」</span>
                <span className="ml-1">{alert.summary}</span>
              </div>
              <button
                type="button"
                onClick={() => void handleAckAlert(alert.id)}
                className="rounded border border-amber-300 bg-white px-2 py-0.5 text-[10px] font-medium text-amber-800 hover:bg-amber-100"
              >
                知道了
              </button>
            </div>
          ))}
        </div>
      )}
      {knowledgeBases.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-xs text-slate-500">
          暂无知识库，请先上传 Excel/CSV 或连接外部数据库。
        </div>
      ) : (
        <div className="space-y-2.5">
          {knowledgeBases.map((kb) => {
            const isEditing = editingId === kb.id;
            return (
              <div
                key={kb.id}
                className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    {isEditing ? (
                      <div className="flex items-center gap-1.5">
                        <input
                          value={draftName}
                          onChange={(e) => setDraftName(e.target.value)}
                          className="rounded-md border border-indigo-400 px-2 py-1 text-sm font-medium outline-none"
                        />
                        <button
                          type="button"
                          disabled={busyId === kb.id}
                          onClick={() => void handleRename(kb.id)}
                          className="rounded-md bg-indigo-600 p-1 text-white hover:bg-indigo-500"
                        >
                          <Check className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => setEditingId(null)}
                          className="rounded-md border border-slate-200 p-1 text-slate-500 hover:bg-slate-50"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    ) : (
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-semibold text-slate-900">
                          {kb.name}
                        </span>
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                          {kb.dialect}
                        </span>
                        <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700">
                          {kb.table_count} 张表
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                            kb.visibility === "public"
                              ? "bg-emerald-50 text-emerald-700"
                              : kb.visibility === "team"
                                ? "bg-violet-50 text-violet-700"
                                : "bg-amber-50 text-amber-700"
                          }`}
                        >
                          {kb.visibility === "public" ? (
                            <>
                              <Globe className="h-2.5 w-2.5" />
                              公共
                            </>
                          ) : kb.visibility === "team" ? (
                            <>
                              <Building2 className="h-2.5 w-2.5" />
                              部门共享
                            </>
                          ) : (
                            <>
                              <Lock className="h-2.5 w-2.5" />
                              私有
                            </>
                          )}
                        </span>
                        {kb.owner_name && (
                          <span className="text-[11px] text-slate-400">
                            所有者：{kb.owner_name}
                          </span>
                        )}
                      </div>
                    )}
                    <p className="mt-1 text-xs text-slate-500">
                      {kb.description || "暂无描述"}
                    </p>
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {kb.tables.map((t) => (
                        <span
                          key={t}
                          className="rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-slate-700"
                        >
                          {t}
                        </span>
                      ))}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    {isAdmin && (
                      <button
                        type="button"
                        disabled={busyId === kb.id}
                        onClick={() => void handleToggleVisibility(kb)}
                        className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium transition ${
                          kb.visibility === "public"
                            ? "border-amber-200 bg-amber-50/70 text-amber-700 hover:bg-amber-100"
                            : "border-emerald-200 bg-emerald-50/70 text-emerald-700 hover:bg-emerald-100"
                        }`}
                        title={kb.visibility === "public" ? "设为仅自己/管理员可见" : "设为全员可读"}
                      >
                        {kb.visibility === "public" ? (
                          <>
                            <Lock className="h-3 w-3" />
                            设为私有
                          </>
                        ) : (
                          <>
                            <Globe className="h-3 w-3" />
                            设为公共
                          </>
                        )}
                      </button>
                    )}
                    {kb.can_edit !== false ? (
                      <>
                        <button
                          type="button"
                          disabled={busyId === `drift-${kb.id}`}
                          onClick={() => void handleCheckDrift(kb.id)}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 hover:border-indigo-300 hover:text-indigo-700"
                          title="巡检底层物理表字段变更"
                        >
                          {busyId === `drift-${kb.id}` ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <Activity className="h-3 w-3 text-emerald-600" />
                          )}
                          结构巡检
                        </button>
                        <button
                          type="button"
                          disabled={busyId === kb.id}
                          onClick={() => {
                            setDocKb(kb);
                            setDocCandidates([]);
                            setDocNotice(null);
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border border-violet-200 bg-violet-50/70 px-2 py-1 text-[11px] font-medium text-violet-700 hover:bg-violet-100"
                          title="上传 MD/TXT/PDF/DOCX 口径文档自动提炼业务指标"
                        >
                          <FileText className="h-3 w-3" />
                          导入口径文档
                        </button>
                        <button
                          type="button"
                          disabled={busyId === `exp-${kb.id}`}
                          onClick={() => {
                            setBusyId(`exp-${kb.id}`);
                            setError(null);
                            void exportKbBundle(kb.id)
                              .then((bundle) => {
                                const blob = new Blob([JSON.stringify(bundle, null, 2)], {
                                  type: "application/json;charset=utf-8;",
                                });
                                const url = URL.createObjectURL(blob);
                                const a = document.createElement("a");
                                a.href = url;
                                a.download = `${kb.id}-metadata.json`;
                                document.body.appendChild(a);
                                a.click();
                                document.body.removeChild(a);
                                URL.revokeObjectURL(url);
                                setDocNotice(`已导出知识库「${kb.name}」配置包`);
                              })
                              .catch((err) => {
                                setError(err instanceof Error ? err.message : "导出配置包失败");
                              })
                              .finally(() => setBusyId(null));
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 hover:border-indigo-300 hover:text-indigo-700"
                          title="导出表描述、指标与黄金 SQL 配置包 (JSON)"
                        >
                          <Download className="h-3 w-3" />
                          导出配置
                        </button>
                        <label
                          className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 hover:border-indigo-300 hover:text-indigo-700"
                          title="导入 JSON 配置包（迁移指标/描述/黄金 SQL）"
                        >
                          <Upload className="h-3 w-3" />
                          导入配置
                          <input
                            type="file"
                            accept=".json,application/json"
                            className="hidden"
                            onChange={(e) => {
                              const file = e.target.files?.[0];
                              e.target.value = "";
                              if (!file) return;
                              setBusyId(`imp-${kb.id}`);
                              setError(null);
                              void file
                                .text()
                                .then((raw) => JSON.parse(raw) as Record<string, unknown>)
                                .then((parsed) => importKbBundle(kb.id, parsed))
                                .then((res) => {
                                  setDocNotice(
                                    `已导入配置：表 ${res.tables_updated} / 列 ${res.columns_updated} / 指标 ${res.metrics_upserted} / 黄金SQL ${res.golden_sqls_imported}（跳过 ${res.golden_sqls_skipped}）`
                                  );
                                  return onRefresh();
                                })
                                .catch((err) => {
                                  setError(err instanceof Error ? err.message : "导入配置包失败");
                                })
                                .finally(() => setBusyId(null));
                            }}
                          />
                        </label>
                        <button
                          type="button"
                          disabled={busyId === kb.id}
                          onClick={() => onEditKb(kb.id)}
                          className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50/70 px-2 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100"
                          title="编辑表、字段与指标"
                        >
                          <SlidersHorizontal className="h-3 w-3" />
                          编辑表与指标
                        </button>
                        <button
                          type="button"
                          disabled={busyId === kb.id}
                          onClick={() => {
                            setEditingId(kb.id);
                            setDraftName(kb.name);
                          }}
                          className="rounded-lg border border-slate-200 p-1.5 text-slate-500 hover:bg-slate-50 hover:text-slate-800"
                          title="重命名"
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={busyId === kb.id}
                          onClick={() => void handleDelete(kb)}
                          className="rounded-lg border border-slate-200 p-1.5 text-slate-500 hover:border-rose-200 hover:bg-rose-50 hover:text-rose-600"
                          title="删除知识库"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </>
                    ) : (
                      <span className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] text-slate-500">
                        只读公共库
                      </span>
                    )}
                  </div>
                </div>
                {driftByKb[kb.id] && (
                  <div
                    className={`mt-3 rounded-lg border px-3 py-2 text-[11px] ${
                      driftByKb[kb.id].has_drift
                        ? "border-amber-200 bg-amber-50 text-amber-900"
                        : "border-emerald-200 bg-emerald-50 text-emerald-800"
                    }`}
                  >
                    {driftByKb[kb.id].has_drift ? (
                      <div className="space-y-1">
                        <div className="font-semibold">
                          检测到表结构变更（已巡检 {driftByKb[kb.id].checked_tables} 张表）：
                        </div>
                        {driftByKb[kb.id].missing_tables.length > 0 && (
                          <div>缺失物理表：{driftByKb[kb.id].missing_tables.join(", ")}</div>
                        )}
                        {driftByKb[kb.id].added_columns.length > 0 && (
                          <div>
                            新增字段：
                            {driftByKb[kb.id].added_columns
                              .map((c) => `${c.table}.${c.column}(${c.live_type})`)
                              .join("、")}
                          </div>
                        )}
                        {driftByKb[kb.id].removed_columns.length > 0 && (
                          <div>
                            已删除字段：
                            {driftByKb[kb.id].removed_columns
                              .map((c) => `${c.table}.${c.column}`)
                              .join("、")}
                          </div>
                        )}
                        {driftByKb[kb.id].type_changed_columns.length > 0 && (
                          <div>
                            类型变化：
                            {driftByKb[kb.id].type_changed_columns
                              .map(
                                (c) =>
                                  `${c.table}.${c.column}(${c.expected_type}→${c.live_type})`
                              )
                              .join("、")}
                          </div>
                        )}
                      </div>
                    ) : (
                      <div className="flex items-center gap-1.5">
                        <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                        <span>
                          表结构巡检一致（共 {driftByKb[kb.id].checked_tables} 张表，无新增/缺失/类型变更）
                        </span>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {docKb && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4">
          <div className="flex max-h-[85vh] w-full max-w-3xl flex-col rounded-2xl border border-slate-200 bg-white p-5 shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div>
                <h4 className="text-sm font-bold text-slate-900">
                  导入口径文档自动提炼指标 · {docKb.name}
                </h4>
                <p className="text-[11px] text-slate-500">
                  支持 .md / .txt / .pdf / .docx（最大 10MB），自动结合当前表结构提取指标口径并向量化入库
                </p>
              </div>
              <button
                type="button"
                onClick={() => setDocKb(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mt-3 flex flex-wrap items-center gap-2">
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500">
                <Upload className="h-3.5 w-3.5" />
                {docBusy ? "正在解析文档..." : "选择口径文档"}
                <input
                  type="file"
                  accept=".md,.markdown,.txt,.pdf,.docx"
                  disabled={docBusy}
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) void handleExtractDoc(f);
                    e.target.value = "";
                  }}
                />
              </label>
              {docNotice && <span className="text-xs text-emerald-700">{docNotice}</span>}
            </div>

            <div className="mt-3 flex-1 space-y-2 overflow-y-auto pr-1">
              {docCandidates.map((cand, idx) => (
                <div
                  key={`${cand.name}-${idx}`}
                  className="rounded-xl border border-slate-200 bg-slate-50/50 p-3 text-xs space-y-1.5"
                >
                  <div className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={Boolean(docSelected[idx])}
                      onChange={(e) =>
                        setDocSelected((prev) => ({ ...prev, [idx]: e.target.checked }))
                      }
                      className="rounded border-slate-300"
                    />
                    <input
                      value={cand.display_name}
                      onChange={(e) =>
                        setDocCandidates((prev) =>
                          prev.map((c, i) =>
                            i === idx ? { ...c, display_name: e.target.value } : c
                          )
                        )
                      }
                      className="rounded border border-slate-200 bg-white px-2 py-0.5 font-semibold text-slate-900"
                    />
                    <input
                      value={cand.name}
                      onChange={(e) =>
                        setDocCandidates((prev) =>
                          prev.map((c, i) => (i === idx ? { ...c, name: e.target.value } : c))
                        )
                      }
                      className="rounded border border-slate-200 bg-white px-2 py-0.5 font-mono text-[11px] text-slate-600"
                    />
                  </div>
                  <input
                    value={cand.business_definition}
                    onChange={(e) =>
                      setDocCandidates((prev) =>
                        prev.map((c, i) =>
                          i === idx ? { ...c, business_definition: e.target.value } : c
                        )
                      )
                    }
                    placeholder="业务口径说明"
                    className="w-full rounded border border-slate-200 bg-white px-2 py-1 text-[11px]"
                  />
                  <input
                    value={cand.sql_expression}
                    onChange={(e) =>
                      setDocCandidates((prev) =>
                        prev.map((c, i) =>
                          i === idx ? { ...c, sql_expression: e.target.value } : c
                        )
                      )
                    }
                    placeholder="SQL 聚合表达式或公式"
                    className="w-full rounded border border-slate-200 bg-white px-2 py-1 font-mono text-[11px]"
                  />
                </div>
              ))}
            </div>

            {docCandidates.length > 0 && (
              <div className="mt-3 flex items-center justify-end gap-2 border-t border-slate-100 pt-3">
                <button
                  type="button"
                  onClick={() => setDocKb(null)}
                  className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
                >
                  取消
                </button>
                <button
                  type="button"
                  disabled={docBusy}
                  onClick={() => void handleSaveExtractedMetrics()}
                  className="rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                >
                  确认入库已选指标
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
