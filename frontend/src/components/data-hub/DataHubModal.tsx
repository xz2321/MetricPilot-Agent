import { useEffect, useState } from "react";
import { Database, FileSpreadsheet, FileText, Server, X } from "lucide-react";
import { fetchDrafts } from "../../lib/api";
import type { DraftSummary, KnowledgeBaseSummary } from "../../types/api";
import { DraftReviewPane } from "./DraftReviewPane";
import { ExternalDbTab } from "./ExternalDbTab";
import { FileUploadTab } from "./FileUploadTab";
import { KnowledgeBaseTab } from "./KnowledgeBaseTab";

export type HubTab = "knowledge-bases" | "upload" | "external-db" | "drafts";

interface DataHubModalProps {
  open: boolean;
  initialTab?: HubTab;
  onClose: () => void;
  knowledgeBases: KnowledgeBaseSummary[];
  onRefreshKbs: (selectKbId?: string) => Promise<void>;
}

export function DataHubModal({
  open,
  initialTab = "knowledge-bases",
  onClose,
  knowledgeBases,
  onRefreshKbs,
}: DataHubModalProps) {
  const [tab, setTab] = useState<HubTab>(initialTab);
  const [activeDraftId, setActiveDraftId] = useState<string | null>(null);
  const [activeKbEditId, setActiveKbEditId] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<DraftSummary[]>([]);

  const loadDrafts = async () => {
    try {
      setDrafts(await fetchDrafts());
    } catch {
      // ignore
    }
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
                { id: "drafts", label: `待审核草稿 (${drafts.length})`, icon: FileText },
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
                  {item.label}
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
              onRefresh={() => onRefreshKbs()}
              onEditKb={(kbId) => setActiveKbEditId(kbId)}
            />
          ) : tab === "upload" ? (
            <FileUploadTab
              knowledgeBases={knowledgeBases}
              onOpenDraft={(id) => setActiveDraftId(id)}
            />
          ) : tab === "external-db" ? (
            <ExternalDbTab
              knowledgeBases={knowledgeBases}
              onOpenDraft={(id) => setActiveDraftId(id)}
            />
          ) : (
            <div className="space-y-2">
              {drafts.length === 0 ? (
                <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-xs text-slate-500">
                  暂无草稿记录
                </div>
              ) : (
                drafts.map((d) => (
                  <div
                    key={d.draft_id}
                    className="flex items-center justify-between rounded-xl border border-slate-200 bg-white p-3.5"
                  >
                    <div>
                      <div className="flex items-center gap-2 text-xs font-semibold text-slate-900">
                        <span>{d.knowledge_base_name || d.source_name}</span>
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-normal text-slate-600">
                          {d.source_kind} · {d.status}
                        </span>
                      </div>
                      <div className="mt-0.5 text-[11px] text-slate-400">
                        来源：{d.source_name}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => setActiveDraftId(d.draft_id)}
                      className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
                    >
                      打开审核
                    </button>
                  </div>
                ))
              )}
            </div>
          )}
          </div>
        </div>
    </div>
  );
}
