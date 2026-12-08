import { useState } from "react";
import { Check, Pencil, SlidersHorizontal, Trash2, X } from "lucide-react";
import { deleteKnowledgeBase, renameKnowledgeBase } from "../../lib/api";
import type { KnowledgeBaseSummary } from "../../types/api";

interface KnowledgeBaseTabProps {
  knowledgeBases: KnowledgeBaseSummary[];
  onRefresh: () => Promise<void>;
  onEditKb: (kbId: string) => void;
}

export function KnowledgeBaseTab({
  knowledgeBases,
  onRefresh,
  onEditKb,
}: KnowledgeBaseTabProps) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftName, setDraftName] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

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
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-semibold text-slate-900">
                          {kb.name}
                        </span>
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                          {kb.dialect}
                        </span>
                        <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700">
                          {kb.table_count} 张表
                        </span>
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

                  <div className="flex items-center gap-1.5">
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
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
