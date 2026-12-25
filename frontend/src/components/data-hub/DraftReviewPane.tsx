import { useEffect, useState } from "react";
import { ArrowLeft, CheckCircle2, GitFork, Link2, Loader2, Plus, Save, SlidersHorizontal, Trash2 } from "lucide-react";
import { SchemaErDiagram } from "./SchemaErDiagram";
import {
  deleteDraft,
  fetchDraft,
  fetchKbEditor,
  publishDraft,
  updateDraft,
  updateKbEditor,
} from "../../lib/api";
import type { DraftDetail, MetricDraft, SuggestedJoin, TableProfile } from "../../types/api";

interface DraftReviewPaneProps {
  mode?: "draft" | "kb";
  draftId?: string;
  kbId?: string;
  onBack: () => void;
  onPublished: (kbId: string) => Promise<void>;
}

interface EditorState {
  source_kind: string;
  publish_mode: "create" | "append" | "replace";
  knowledge_base_id?: string | null;
  knowledge_base_name: string;
  knowledge_base_description: string;
  tables: TableProfile[];
  metrics: MetricDraft[];
  suggested_joins: SuggestedJoin[];
}

const PG_TYPE_OPTIONS = [
  "text",
  "bigint",
  "numeric(18,4)",
  "date",
  "timestamp",
  "boolean",
] as const;

function fromDraft(d: DraftDetail): EditorState {
  return {
    source_kind: d.source_kind,
    publish_mode: d.publish_mode || "create",
    knowledge_base_id: d.knowledge_base_id ?? null,
    knowledge_base_name: d.knowledge_base_name,
    knowledge_base_description: d.knowledge_base_description,
    tables: d.tables,
    metrics: d.metrics,
    suggested_joins: d.suggested_joins,
  };
}

export function DraftReviewPane({
  mode = "draft",
  draftId,
  kbId,
  onBack,
  onPublished,
}: DraftReviewPaneProps) {
  const [editor, setEditor] = useState<EditorState | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<"editor" | "er">("editor");

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 3000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    setNotice(null);

    if (mode === "kb" && kbId) {
      fetchKbEditor(kbId)
        .then((data) => {
          if (!active) return;
          setEditor({
            source_kind: data.datasource_kind,
            publish_mode: "replace",
            knowledge_base_id: data.knowledge_base_id,
            knowledge_base_name: data.knowledge_base_name,
            knowledge_base_description: data.knowledge_base_description,
            tables: data.tables,
            metrics: data.metrics,
            suggested_joins: data.suggested_joins,
          });
        })
        .catch((err) => {
          if (active) setError(err instanceof Error ? err.message : "读取知识库元数据失败");
        })
        .finally(() => {
          if (active) setLoading(false);
        });
    } else if (draftId) {
      fetchDraft(draftId)
        .then((data) => {
          if (active) setEditor(fromDraft(data));
        })
        .catch((err) => {
          if (active) setError(err instanceof Error ? err.message : "读取草稿失败");
        })
        .finally(() => {
          if (active) setLoading(false);
        });
    } else {
      setLoading(false);
      setError("缺少草稿或知识库标识");
    }

    return () => {
      active = false;
    };
  }, [mode, draftId, kbId]);

  if (loading) {
    return (
      <div className="flex items-center justify-center py-16 text-xs text-slate-500">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        {mode === "kb" ? "加载知识库结构中..." : "加载审核草稿中..."}
      </div>
    );
  }

  if (!editor) {
    return (
      <div className="space-y-3">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1 text-xs text-slate-600 hover:text-slate-900"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          返回
        </button>
        <div className="rounded-lg bg-rose-50 p-4 text-xs text-rose-700">
          {error || "内容不存在"}
        </div>
      </div>
    );
  }

  const isAppendMode = mode === "draft" && editor.publish_mode === "append";
  const isKbMode = mode === "kb";

  const buildPayload = () => ({
    publish_mode: editor.publish_mode,
    knowledge_base_id: editor.knowledge_base_id ?? null,
    knowledge_base_name: editor.knowledge_base_name,
    knowledge_base_description: editor.knowledge_base_description,
    tables: editor.tables,
    metrics: editor.metrics,
    suggested_joins: editor.suggested_joins,
  });

  const handleSaveDraft = async () => {
    if (!draftId) return;
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await updateDraft(draftId, buildPayload());
      setEditor(fromDraft(updated));
      setNotice("草稿已保存");
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const handleSubmitPrimary = async () => {
    setPublishing(true);
    setError(null);
    setNotice(null);
    try {
      if (isKbMode && kbId) {
        const res = await updateKbEditor(kbId, buildPayload());
        await onPublished(res.knowledge_base_id);
      } else if (draftId) {
        const res = await publishDraft(draftId, buildPayload());
        await onPublished(res.knowledge_base_id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "提交失败");
    } finally {
      setPublishing(false);
    }
  };

  const handleDiscard = async () => {
    if (!draftId) return;
    if (!window.confirm("确认丢弃此草稿？相关上传暂存表也将被删除。")) return;
    await deleteDraft(draftId);
    onBack();
  };

  const handleRemoveTable = (tbl: TableProfile) => {
    if (editor.tables.length <= 1) return;
    const tip = tbl.managed_upload
      ? `确认从知识库移除表「${tbl.name}」？该表属于上传托管表，保存后物理表也会同步清理。`
      : `确认从知识库移除表「${tbl.name}」？保存后将取消该表的元数据与向量索引（不会删除原始库表）。`;
    if (!window.confirm(tip)) return;
    setEditor({
      ...editor,
      tables: editor.tables.filter((t) => t.name !== tbl.name),
    });
  };

  const addMetric = () => {
    const next: MetricDraft = {
      name: "新业务指标",
      aliases: [],
      description: "",
      formula_sql: "",
      dependent_columns: [],
      is_default: false,
    };
    setEditor({ ...editor, metrics: [...editor.metrics, next] });
  };

  const primaryLabel = isKbMode
    ? publishing
      ? "保存并重建索引中..."
      : "保存修改并重建索引"
    : isAppendMode
      ? publishing
        ? "追加并索引中..."
        : "确认并追加到知识库"
      : publishing
        ? "原子发布中..."
        : "确认并发布知识库";

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1 text-xs font-medium text-slate-600 hover:text-slate-900"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          返回列表
        </button>

        <div className="inline-flex items-center rounded-lg border border-slate-200 bg-slate-100 p-0.5 text-[11px]">
          <button
            type="button"
            onClick={() => setViewMode("editor")}
            className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition ${
              viewMode === "editor"
                ? "bg-white text-indigo-700 shadow-2xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <SlidersHorizontal className="h-3 w-3" />
            字段编辑
          </button>
          <button
            type="button"
            onClick={() => setViewMode("er")}
            className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition ${
              viewMode === "er"
                ? "bg-white text-indigo-700 shadow-2xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <GitFork className="h-3 w-3" />
            表关系图 (ER)
          </button>
        </div>

        <div className="flex items-center gap-2">
          {!isKbMode && (
            <>
              <button
                type="button"
                onClick={() => void handleDiscard()}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-rose-600 hover:bg-rose-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                丢弃
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => void handleSaveDraft()}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <Save className="h-3.5 w-3.5" />
                {saving ? "保存中..." : "保存草稿"}
              </button>
            </>
          )}
          <button
            type="button"
            disabled={publishing}
            onClick={() => void handleSubmitPrimary()}
            className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            {publishing ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <CheckCircle2 className="h-3.5 w-3.5" />
            )}
            {primaryLabel}
          </button>
        </div>
      </div>

      {isAppendMode && (
        <div className="rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-2 text-xs text-indigo-800">
          当前为增量追加模式：本次审核的数据表与指标将追加到已有知识库「
          <span className="font-semibold">{editor.knowledge_base_name}</span>
          」，原有表和指标不会被覆盖。
        </div>
      )}

      {error && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
          {error}
        </div>
      )}
      {notice && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
          {notice}
        </div>
      )}

      {viewMode === "er" && (
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <SchemaErDiagram tables={editor.tables} joins={editor.suggested_joins} />
        </div>
      )}

      <div className={viewMode === "er" ? "hidden" : "space-y-4"}>
      <div className="grid gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 sm:grid-cols-2">
        <div>
          <label className="mb-1 block text-[11px] font-medium text-slate-600">
            知识库名称
          </label>
          <input
            disabled={isAppendMode}
            value={editor.knowledge_base_name}
            onChange={(e) =>
              setEditor({ ...editor, knowledge_base_name: e.target.value })
            }
            className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium outline-none focus:border-indigo-500 disabled:bg-slate-100 disabled:text-slate-500"
          />
        </div>
        <div>
          <label className="mb-1 block text-[11px] font-medium text-slate-600">
            知识库业务说明
          </label>
          <input
            disabled={isAppendMode}
            value={editor.knowledge_base_description}
            onChange={(e) =>
              setEditor({ ...editor, knowledge_base_description: e.target.value })
            }
            className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500 disabled:bg-slate-100 disabled:text-slate-500"
          />
        </div>
      </div>

      {editor.suggested_joins.length > 0 && (
        <div className="rounded-xl border border-indigo-100 bg-indigo-50/60 p-3">
          <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-indigo-900">
            <Link2 className="h-3.5 w-3.5" />
            推荐表关联关系
          </div>
          <div className="flex flex-wrap gap-2">
            {editor.suggested_joins.map((j, idx) => (
              <span
                key={idx}
                className="rounded-md border border-indigo-200 bg-white px-2 py-1 font-mono text-[11px] text-indigo-800"
              >
                {j.from_column} → {j.to_column}
              </span>
            ))}
          </div>
        </div>
      )}

      {editor.tables.map((tbl, tIdx) => {
        const allowTypeEdit =
          (mode === "draft" && editor.source_kind === "file_upload") ||
          editor.source_kind === "local_dw" ||
          tbl.managed_upload === true;
        return (
          <div key={tbl.name} className="rounded-xl border border-slate-200 bg-white p-3.5">
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-xs font-semibold text-slate-900">
                  {tbl.name}
                </span>
                <select
                  value={tbl.role}
                  onChange={(e) => {
                    const nextTables = [...editor.tables];
                    nextTables[tIdx] = {
                      ...tbl,
                      role: e.target.value as "fact" | "dimension",
                    };
                    setEditor({ ...editor, tables: nextTables });
                  }}
                  className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[11px] font-medium text-slate-700"
                >
                  <option value="fact">fact (事实表)</option>
                  <option value="dimension">dimension (维度表)</option>
                </select>
                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                  {tbl.row_count} 行
                </span>
                {tbl.min_date && tbl.max_date && (
                  <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] text-indigo-700">
                    {tbl.min_date} ~ {tbl.max_date}
                  </span>
                )}
              </div>

              <div className="flex flex-1 items-center justify-end gap-2">
                <input
                  value={tbl.description}
                  onChange={(e) => {
                    const nextTables = [...editor.tables];
                    nextTables[tIdx] = { ...tbl, description: e.target.value };
                    setEditor({ ...editor, tables: nextTables });
                  }}
                  className="min-w-[280px] flex-1 max-w-2xl rounded-lg border border-slate-200 px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  placeholder="表业务描述"
                />
                {isKbMode && editor.tables.length > 1 && (
                  <button
                    type="button"
                    onClick={() => handleRemoveTable(tbl)}
                    className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-rose-600 hover:bg-rose-50"
                    title="移除此表"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    移除此表
                  </button>
                )}
              </div>
            </div>

            <div className="overflow-x-auto rounded-lg border border-slate-200">
              <table className="min-w-full divide-y divide-slate-200 text-xs">
                <thead className="bg-slate-50">
                  <tr>
                    <th className="min-w-[140px] px-2.5 py-2 text-left font-medium text-slate-600">字段</th>
                    <th className="min-w-[140px] px-2.5 py-2 text-left font-medium text-slate-600">字段类型</th>
                    <th className="min-w-[115px] px-2.5 py-2 text-left font-medium text-slate-600">角色</th>
                    <th className="min-w-[300px] px-2.5 py-2 text-left font-medium text-slate-600">中文说明</th>
                    <th className="min-w-[240px] px-2.5 py-2 text-left font-medium text-slate-600">别名(逗号分隔)</th>
                    <th className="min-w-[210px] px-2.5 py-2 text-left font-medium text-slate-600">外键关联</th>
                    <th className="w-20 px-2.5 py-2 text-center font-medium text-slate-600">枚举索引</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {tbl.columns.map((col, cIdx) => {
                    const typeInOptions = PG_TYPE_OPTIONS.includes(
                      col.data_type as (typeof PG_TYPE_OPTIONS)[number]
                    );
                    return (
                      <tr key={col.name} className="align-top">
                        <td className="whitespace-nowrap px-2.5 py-2 font-mono text-xs font-medium text-slate-800">
                          {col.name}
                        </td>
                        <td className="px-2.5 py-1.5">
                          {allowTypeEdit ? (
                            <select
                              value={col.data_type}
                              onChange={(e) => {
                                const nextTables = [...editor.tables];
                                const nextCols = [...tbl.columns];
                                nextCols[cIdx] = {
                                  ...col,
                                  data_type: e.target.value,
                                };
                                nextTables[tIdx] = { ...tbl, columns: nextCols };
                                setEditor({ ...editor, tables: nextTables });
                              }}
                              className="w-full rounded-md border border-slate-200 bg-white px-2 py-1.5 font-mono text-xs text-slate-700 outline-none focus:border-indigo-500"
                            >
                              {!typeInOptions && (
                                <option value={col.data_type}>{col.data_type}</option>
                              )}
                              {PG_TYPE_OPTIONS.map((t) => (
                                <option key={t} value={t}>
                                  {t}
                                </option>
                              ))}
                            </select>
                          ) : (
                            <span
                              title="外部只读数据源表不支持修改物理字段类型"
                              className="inline-block rounded bg-slate-100 px-2 py-1 font-mono text-[11px] text-slate-500"
                            >
                              {col.data_type}
                            </span>
                          )}
                        </td>
                        <td className="px-2.5 py-1.5">
                          <select
                            value={col.role}
                            onChange={(e) => {
                              const nextTables = [...editor.tables];
                              const nextCols = [...tbl.columns];
                              nextCols[cIdx] = {
                                ...col,
                                role: e.target.value as typeof col.role,
                              };
                              nextTables[tIdx] = { ...tbl, columns: nextCols };
                              setEditor({ ...editor, tables: nextTables });
                            }}
                            className="w-full rounded-md border border-slate-200 bg-white px-2 py-1.5 text-xs outline-none focus:border-indigo-500"
                          >
                            <option value="pk">pk</option>
                            <option value="fk">fk</option>
                            <option value="time">time</option>
                            <option value="measure">measure</option>
                            <option value="dimension">dimension</option>
                          </select>
                        </td>
                        <td className="px-2.5 py-1.5">
                          <textarea
                            rows={2}
                            value={col.description}
                            onChange={(e) => {
                              const nextTables = [...editor.tables];
                              const nextCols = [...tbl.columns];
                              nextCols[cIdx] = { ...col, description: e.target.value };
                              nextTables[tIdx] = { ...tbl, columns: nextCols };
                              setEditor({ ...editor, tables: nextTables });
                            }}
                            className="w-full resize-y rounded-md border border-slate-200 px-2.5 py-1.5 text-xs leading-relaxed outline-none focus:border-indigo-500"
                          />
                        </td>
                        <td className="px-2.5 py-1.5">
                          <textarea
                            rows={2}
                            value={col.aliases.join(", ")}
                            onChange={(e) => {
                              const nextTables = [...editor.tables];
                              const nextCols = [...tbl.columns];
                              nextCols[cIdx] = {
                                ...col,
                                aliases: e.target.value
                                  .split(/[,，]/)
                                  .map((s) => s.trim())
                                  .filter(Boolean),
                              };
                              nextTables[tIdx] = { ...tbl, columns: nextCols };
                              setEditor({ ...editor, tables: nextTables });
                            }}
                            className="w-full resize-y rounded-md border border-slate-200 px-2.5 py-1.5 text-xs leading-relaxed outline-none focus:border-indigo-500"
                          />
                        </td>
                        <td className="px-2.5 py-1.5">
                          <input
                            value={col.references_column_id || ""}
                            placeholder="表.字段"
                            onChange={(e) => {
                              const nextTables = [...editor.tables];
                              const nextCols = [...tbl.columns];
                              const val = e.target.value.trim();
                              nextCols[cIdx] = {
                                ...col,
                                references_column_id: val || null,
                              };
                              nextTables[tIdx] = { ...tbl, columns: nextCols };
                              setEditor({ ...editor, tables: nextTables });
                            }}
                            className="w-full rounded-md border border-slate-200 px-2.5 py-1.5 font-mono text-xs outline-none focus:border-indigo-500"
                          />
                        </td>
                        <td className="px-2.5 py-2.5 text-center">
                          <input
                            type="checkbox"
                            checked={col.is_enum_indexed}
                            onChange={(e) => {
                              const nextTables = [...editor.tables];
                              const nextCols = [...tbl.columns];
                              nextCols[cIdx] = {
                                ...col,
                                is_enum_indexed: e.target.checked,
                              };
                              nextTables[tIdx] = { ...tbl, columns: nextCols };
                              setEditor({ ...editor, tables: nextTables });
                            }}
                            className="h-4 w-4 rounded border-slate-300 text-indigo-600"
                          />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        );
      })}

      <div className="rounded-xl border border-slate-200 bg-white p-3.5 space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-slate-800">
            业务指标口径 ({editor.metrics.length})
          </span>
          <button
            type="button"
            onClick={addMetric}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50"
          >
            <Plus className="h-3 w-3" />
            新增指标
          </button>
        </div>

        <div className="space-y-3">
          {editor.metrics.map((m, idx) => (
            <div
              key={idx}
              className="grid gap-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3 sm:grid-cols-12"
            >
              <div className="sm:col-span-3">
                <label className="mb-1 block text-[11px] font-medium text-slate-600">
                  指标名称
                </label>
                <input
                  value={m.name}
                  placeholder="指标名称"
                  onChange={(e) => {
                    const next = [...editor.metrics];
                    next[idx] = { ...m, name: e.target.value };
                    setEditor({ ...editor, metrics: next });
                  }}
                  className="w-full rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium outline-none focus:border-indigo-500"
                />
              </div>
              <div className="sm:col-span-5">
                <label className="mb-1 block text-[11px] font-medium text-slate-600">
                  依赖字段 (表.列, 逗号分隔)
                </label>
                <input
                  value={m.dependent_columns.join(", ")}
                  placeholder="例如 fact_orders.gmv, fact_orders.order_id"
                  onChange={(e) => {
                    const next = [...editor.metrics];
                    next[idx] = {
                      ...m,
                      dependent_columns: e.target.value
                        .split(/[,，]/)
                        .map((s) => s.trim())
                        .filter(Boolean),
                    };
                    setEditor({ ...editor, metrics: next });
                  }}
                  className="w-full rounded-md border border-slate-200 bg-white px-2.5 py-1.5 font-mono text-xs outline-none focus:border-indigo-500"
                />
              </div>
              <div className="flex items-end justify-end sm:col-span-4">
                <button
                  type="button"
                  onClick={() =>
                    setEditor({
                      ...editor,
                      metrics: editor.metrics.filter((_, i) => i !== idx),
                    })
                  }
                  className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-rose-600 hover:bg-rose-50"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  删除指标
                </button>
              </div>

              <div className="sm:col-span-6">
                <label className="mb-1 block text-[11px] font-medium text-slate-600">
                  SQL 公式
                </label>
                <input
                  value={m.formula_sql}
                  placeholder="SQL 公式"
                  onChange={(e) => {
                    const next = [...editor.metrics];
                    next[idx] = { ...m, formula_sql: e.target.value };
                    setEditor({ ...editor, metrics: next });
                  }}
                  className="w-full rounded-md border border-slate-200 bg-white px-2.5 py-1.5 font-mono text-xs outline-none focus:border-indigo-500"
                />
              </div>
              <div className="sm:col-span-6">
                <label className="mb-1 block text-[11px] font-medium text-slate-600">
                  业务口径说明
                </label>
                <input
                  value={m.description}
                  placeholder="业务口径说明"
                  onChange={(e) => {
                    const next = [...editor.metrics];
                    next[idx] = { ...m, description: e.target.value };
                    setEditor({ ...editor, metrics: next });
                  }}
                  className="w-full rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
                />
              </div>
            </div>
          ))}
        </div>
      </div>
      </div>
    </div>
  );
}
