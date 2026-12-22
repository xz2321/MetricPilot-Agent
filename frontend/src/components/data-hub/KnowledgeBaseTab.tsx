import { useState } from "react";
import {
  Activity,
  Building2,
  Check,
  CheckCircle2,
  Globe,
  Loader2,
  Lock,
  Pencil,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import {
  checkKbSchemaDrift,
  deleteKnowledgeBase,
  renameKnowledgeBase,
  updateKbVisibility,
} from "../../lib/api";
import type { KnowledgeBaseSummary, SchemaDriftReport } from "../../types/api";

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
    </div>
  );
}
