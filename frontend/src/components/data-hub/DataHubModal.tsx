import { useEffect, useState } from "react";
import { Database, FileSpreadsheet, FileText, Server, Trash2, X } from "lucide-react";
import { clearDrafts, deleteDraft, fetchDrafts } from "../../lib/api";
import { formatBilingualLabel } from "../../lib/labels";
import type { DraftSummary, KnowledgeBaseSummary } from "../../types/api";
import { DraftReviewPane } from "./DraftReviewPane";
import { ExternalDbTab } from "./ExternalDbTab";
import { FileUploadTab } from "./FileUploadTab";
import { KnowledgeBaseTab } from "./KnowledgeBaseTab";

export type HubTab = "knowledge-bases" | "upload" | "external-db" | "drafts";

interface DataHubModalProps {
  open: boolean;
  initialTab?: HubTab;
  isAdmin?: boolean;
  onClose: () => void;
  knowledgeBases: KnowledgeBaseSummary[];
  onRefreshKbs: (selectKbId?: string) => Promise<void>;
  onDraftCountChange?: (count: number) => void;
}

export function DataHubModal({
  open,
  initialTab = "knowledge-bases",
  isAdmin = false,
  onClose,
  knowledgeBases,
  onRefreshKbs,
  onDraftCountChange,
}: DataHubModalProps) {
  const [tab, setTab] = useState<HubTab>(initialTab);
  const [activeDraftId, setActiveDraftId] = useState<string | null>(null);
  const [activeKbEditId, setActiveKbEditId] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<DraftSummary[]>([]);
  const [selectedDraftIds, setSelectedDraftIds] = useState<string[]>([]);

  const loadDrafts = async () => {
    try {
      const list = await fetchDrafts();
      setDrafts(list);
      onDraftCountChange?.(list.length);
      const validIds = new Set(list.map((d) => d.draft_id));
      setSelectedDraftIds((prev) => prev.filter((id) => validIds.has(id)));
    } catch {
      // ignore
    }
  };

  const toggleDraftSelect = (draftId: string) => {
    setSelectedDraftIds((prev) =>
      prev.includes(draftId) ? prev.filter((id) => id !== draftId) : [...prev, draftId]
    );
  };

  const allDraftsSelected = drafts.length > 0 && selectedDraftIds.length === drafts.length;
  const someDraftsSelected = selectedDraftIds.length > 0 && !allDraftsSelected;

  const handleToggleAllDrafts = () => {
    if (allDraftsSelected) {
      setSelectedDraftIds([]);
    } else {
      setSelectedDraftIds(drafts.map((d) => d.draft_id));
    }
  };

  const handleDeleteSelectedDrafts = async () => {
    if (selectedDraftIds.length === 0) return;
    if (
      !window.confirm(
        `确认删除选中的 ${selectedDraftIds.length} 条待审核草稿？关联的暂存表和导入记录也将同步清理。`
      )
    ) {
      return;
    }
    await Promise.all(selectedDraftIds.map((id) => deleteDraft(id)));
    setSelectedDraftIds([]);
    await loadDrafts();
  };

  useEffect(() => {
    if (open) {
      setTab(initialTab);
      void loadDrafts();
    } else {
      setActiveDraftId(null);
      setActiveKbEditId(null);
    }
  }, [open, initialTab]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex h-screen w-screen flex-col bg-slate-50">
      <div className="flex items-center justify-between border-b border-slate-200 bg-white px-6 py-3.5">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            MetricPilot 数据接入与知识库中心
          </h2>
          <p className="text-xs text-slate-500">
            管理知识库、导入 Excel/CSV、直连外部 PostgreSQL/MySQL 并审核指标口径
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900"
        >
          <X className="h-3.5 w-3.5" />
          返回对话
        </button>
      </div>

      {!activeDraftId && !activeKbEditId && (
        <div className="flex flex-wrap gap-1 border-b border-slate-200 bg-white px-6 py-2.5">
            {(
              [
                { id: "knowledge-bases", label: "知识库管理", icon: Database },
                { id: "upload", label: "Excel / CSV 导入", icon: FileSpreadsheet },
                { id: "external-db", label: "外部数据库直连", icon: Server },
                { id: "drafts", label: "待审核草稿", icon: FileText },
              ] as const
            ).map((item) => {
              const Icon = item.icon;
              const active = tab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    setTab(item.id);
                    if (item.id === "drafts") void loadDrafts();
                  }}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                    active
                      ? "bg-white text-indigo-700 shadow-2xs ring-1 ring-slate-200"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>{item.label}</span>
                  {item.id === "drafts" && drafts.length > 0 && (
                    <span className="ml-0.5 inline-flex min-w-[18px] items-center justify-center rounded-full bg-rose-500 px-1.5 py-0.5 text-[10px] font-bold leading-none text-white">
                      {drafts.length}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        )}

        <div className="flex-1 overflow-y-auto px-6 py-5">
          <div className="mx-auto w-full max-w-[1600px]">
          {activeDraftId ? (
            <DraftReviewPane
              mode="draft"
              draftId={activeDraftId}
              onBack={() => {
                setActiveDraftId(null);
                void loadDrafts();
              }}
              onPublished={async (kbId) => {
                await onRefreshKbs(kbId);
                void loadDrafts();
                setActiveDraftId(null);
                setTab("knowledge-bases");
                onClose();
              }}
            />
          ) : activeKbEditId ? (
            <DraftReviewPane
              mode="kb"
              kbId={activeKbEditId}
              onBack={() => {
                setActiveKbEditId(null);
              }}
              onPublished={async (kbId) => {
                await onRefreshKbs(kbId);
                setActiveKbEditId(null);
                setTab("knowledge-bases");
              }}
            />
          ) : tab === "knowledge-bases" ? (
            <KnowledgeBaseTab
              knowledgeBases={knowledgeBases}
              isAdmin={isAdmin}
              onRefresh={() => onRefreshKbs()}
              onEditKb={(kbId) => setActiveKbEditId(kbId)}
            />
          ) : tab === "upload" ? (
            <FileUploadTab
              knowledgeBases={knowledgeBases.filter((kb) => kb.can_edit !== false)}
              onOpenDraft={(id) => setActiveDraftId(id)}
              onJobsChanged={() => void loadDrafts()}
            />
          ) : tab === "external-db" ? (
            <ExternalDbTab
              knowledgeBases={knowledgeBases.filter((kb) => kb.can_edit !== false)}
              onOpenDraft={(id) => setActiveDraftId(id)}
            />
          ) : (
            <div className="space-y-2">
              {drafts.length > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
                  <label className="inline-flex cursor-pointer items-center gap-2 text-slate-600">
                    <input
                      type="checkbox"
                      checked={allDraftsSelected}
                      ref={(el) => {
                        if (el) el.indeterminate = someDraftsSelected;
                      }}
                      onChange={handleToggleAllDrafts}
                      className="cursor-pointer"
                    />
                    <span>全选（共 {drafts.length} 条待审核草稿）</span>
                  </label>
                  <div className="flex items-center gap-2">
                    {selectedDraftIds.length > 0 && (
                      <button
                        type="button"
                        onClick={() => void handleDeleteSelectedDrafts()}
                        className="inline-flex items-center gap-1 rounded-md bg-rose-600 px-2.5 py-1 text-[11px] font-medium text-white transition hover:bg-rose-500"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        删除所选 ({selectedDraftIds.length})
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => {
                        if (
                          !window.confirm(
                            `确认一键清空全部 ${drafts.length} 条待审核草稿？关联的暂存表和导入记录也将同步清理。`
                          )
                        ) {
                          return;
                        }
                        void clearDrafts().then(() => loadDrafts());
                      }}
                      className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium text-rose-600 transition hover:bg-rose-50"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      一键清空草稿
                    </button>
                  </div>
                </div>
              )}
              {drafts.length === 0 ? (
                <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-xs text-slate-500">
                  暂无草稿记录
                </div>
              ) : (
                drafts.map((d) => {
                  const isSelected = selectedDraftIds.includes(d.draft_id);
                  return (
                    <div
                      key={d.draft_id}
                      className={`flex items-center justify-between gap-3 rounded-xl border p-3.5 transition ${
                        isSelected
                          ? "border-rose-300 bg-rose-50/30"
                          : "border-slate-200 bg-white"
                      }`}
                    >
                      <div className="flex min-w-0 flex-1 items-center gap-3">
                        <input
                          type="checkbox"
                          checked={isSelected}
                          onChange={() => toggleDraftSelect(d.draft_id)}
                          aria-label={`勾选草稿 ${d.knowledge_base_name || d.source_name}`}
                          className="cursor-pointer"
                        />
                        <div className="min-w-0">
                          <div className="flex items-center gap-2 text-xs font-semibold text-slate-900">
                            <span className="truncate">
                              {d.knowledge_base_name || d.source_name}
                            </span>
                            <span className="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-normal text-slate-600">
                              {formatBilingualLabel(d.source_kind)} ·{" "}
                              {formatBilingualLabel(d.status)}
                            </span>
                          </div>
                          <div className="mt-0.5 truncate text-[11px] text-slate-400">
                            来源：{d.source_name}
                          </div>
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => setActiveDraftId(d.draft_id)}
                          className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
                        >
                          打开审核
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            if (
                              !window.confirm(
                                `确认丢弃草稿「${d.knowledge_base_name || d.source_name}」？`
                              )
                            ) {
                              return;
                            }
                            void deleteDraft(d.draft_id).then(() => loadDrafts());
                          }}
                          title="丢弃草稿"
                          aria-label="丢弃草稿"
                          className="rounded-lg border border-slate-200 p-1.5 text-slate-400 transition hover:border-rose-200 hover:bg-rose-50 hover:text-rose-600"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          )}
          </div>
        </div>
    </div>
  );
}
