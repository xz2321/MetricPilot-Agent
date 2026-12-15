import {
  Bookmark,
  Database,
  Loader2,
  MessageSquarePlus,
  Plug,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import type {
  HealthStatus,
  KnowledgeBaseSummary,
  SavedReportSummary,
  SessionSummary,
} from "../types/api";

interface SidebarProps {
  open: boolean;
  onClose: () => void;
  health: HealthStatus | null;
  knowledgeBases: KnowledgeBaseSummary[];
  selectedKbId: string;
  onSelectKb: (kbId: string) => void;
  savedReports: SavedReportSummary[];
  activeSavedReportId: string | null;
  onSelectSavedReport: (reportId: string) => void;
  onDeleteSavedReport: (reportId: string) => void | Promise<void>;
  sessions: SessionSummary[];
  activeSessionId: string | null;
  streamingSessions?: Record<string, boolean>;
  onNewChat: () => void;
  onSelectSession: (sessionId: string) => void;
  onDeleteSession: (sessionId: string) => void | Promise<void>;
  deletingSessionId?: string | null;
  onOpenDataHub: () => void;
  onOpenMcp: () => void;
  enabledMcpCount: number;
}

export function Sidebar({
  open,
  onClose,
  health,
  knowledgeBases,
  selectedKbId,
  onSelectKb,
  savedReports,
  activeSavedReportId,
  onSelectSavedReport,
  onDeleteSavedReport,
  sessions,
  activeSessionId,
  streamingSessions,
  onNewChat,
  onSelectSession,
  onDeleteSession,
  deletingSessionId,
  onOpenDataHub,
  onOpenMcp,
  enabledMcpCount,
}: SidebarProps) {
  const activeKb = knowledgeBases.find((kb) => kb.id === selectedKbId);

  const content = (
    <aside className="flex h-full w-72 flex-col border-r border-slate-200 bg-white">
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3.5">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white shadow-sm">
            <Sparkles className="h-4 w-4" />
          </div>
          <div>
            <div className="text-sm font-semibold tracking-tight text-slate-900">
              MetricPilot
            </div>
            <div className="flex items-center gap-1.5 text-[11px] text-slate-500">
              <span
                className={`inline-block h-1.5 w-1.5 rounded-full ${
                  health?.database === "ok" ? "bg-emerald-500" : "bg-amber-400"
                }`}
              />
              {health?.database === "ok" ? "引擎在线" : "连接检测中"}
            </div>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600 lg:hidden"
          aria-label="关闭侧边栏"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="border-b border-slate-100 p-3 space-y-2.5">
        <button
          type="button"
          onClick={() => {
            onNewChat();
            onClose();
          }}
          className="flex w-full items-center justify-center gap-2 rounded-lg bg-slate-900 px-3 py-2 text-xs font-medium text-white transition hover:bg-slate-800"
        >
          <MessageSquarePlus className="h-3.5 w-3.5" />
          新建分析对话
        </button>

        <div>
          <label className="mb-1 block text-[11px] font-medium text-slate-500">
            当前知识库
          </label>
          <select
            value={selectedKbId}
            onChange={(e) => onSelectKb(e.target.value)}
            className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-800 outline-none focus:border-indigo-500 focus:bg-white"
          >
            {knowledgeBases.map((kb) => (
              <option key={kb.id} value={kb.id}>
                {kb.name} ({kb.table_count}表 · {kb.dialect})
              </option>
            ))}
          </select>
          {activeKb && (
            <p className="mt-1 line-clamp-2 text-[11px] leading-relaxed text-slate-500">
              {activeKb.description}
            </p>
          )}
        </div>

        <div className="grid grid-cols-2 gap-2 pt-0.5">
          <button
            type="button"
            onClick={onOpenDataHub}
            className="flex items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
          >
            <Database className="h-3.5 w-3.5 text-indigo-600" />
            数据中心
          </button>
          <button
            type="button"
            onClick={onOpenMcp}
            className="flex items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
          >
            <Plug className="h-3.5 w-3.5 text-emerald-600" />
            MCP {enabledMcpCount > 0 ? `(${enabledMcpCount})` : ""}
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto px-2.5 py-3 space-y-4">
        <div>
          <div className="mb-1.5 flex items-center justify-between px-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-400">
            <span className="inline-flex items-center gap-1">
              <Bookmark className="h-3 w-3 text-indigo-500" />
              我的常用报表
            </span>
            {savedReports.length > 0 && <span>{savedReports.length}</span>}
          </div>
          {savedReports.length === 0 ? (
            <div className="px-2 py-1.5 text-[11px] text-slate-400">
              生成报表后点击“保存”，可 1 秒零成本刷新
            </div>
          ) : (
            <div className="space-y-1">
              {savedReports.map((rep) => {
                const active = rep.id === activeSavedReportId;
                return (
                  <div
                    key={rep.id}
                    className={`group flex items-center rounded-lg transition ${
                      active
                        ? "bg-indigo-50 text-indigo-900"
                        : "text-slate-700 hover:bg-slate-100"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => {
                        onSelectSavedReport(rep.id);
                        onClose();
                      }}
                      className="min-w-0 flex-1 px-2.5 py-2 text-left"
                    >
                      <div className="flex items-center gap-1.5">
                        <span className="truncate text-xs font-medium">{rep.title}</span>
                        {rep.report_kind === "autonomous_diagnosis" && (
                          <span className="shrink-0 rounded bg-violet-100 px-1.5 py-0.5 text-[9px] font-semibold text-violet-700">
                            自主体检
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 flex items-center gap-1.5 text-[10px] text-slate-400">
                        <span>{rep.section_count} 卡</span>
                        <span>·</span>
                        <span>
                          {new Date(rep.last_refreshed_at).toLocaleString("zh-CN", {
                            month: "2-digit",
                            day: "2-digit",
                            hour: "2-digit",
                            minute: "2-digit",
                          })}
                        </span>
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        if (window.confirm(`确认删除常用报表「${rep.title}」？`)) {
                          void onDeleteSavedReport(rep.id);
                        }
                      }}
                      aria-label="删除常用报表"
                      title="删除常用报表"
                      className={`mr-1.5 shrink-0 rounded-md p-1.5 text-slate-400 transition hover:bg-rose-50 hover:text-rose-600 ${
                        active
                          ? "opacity-100"
                          : "opacity-100 lg:opacity-0 lg:group-hover:opacity-100 lg:group-focus-within:opacity-100"
                      }`}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div>
          <div className="mb-2 px-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-400">
            历史会话
          </div>
        {sessions.length === 0 ? (
          <div className="px-2 py-4 text-xs text-slate-400">暂无持久化会话</div>
        ) : (
          <div className="space-y-1">
            {sessions.map((sess) => {
              const active = sess.id === activeSessionId;
              const isDeleting = deletingSessionId === sess.id;
              const isStreaming = Boolean(streamingSessions?.[sess.id]);
              return (
                <div
                  key={sess.id}
                  className={`group flex items-center rounded-lg transition ${
                    active
                      ? "bg-indigo-50 text-indigo-900"
                      : "text-slate-700 hover:bg-slate-100"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => {
                      onSelectSession(sess.id);
                      onClose();
                    }}
                    className="min-w-0 flex-1 px-2.5 py-2 text-left"
                  >
                    <div className="truncate text-xs font-medium">{sess.title}</div>
                    <div className="mt-0.5 flex items-center gap-2 text-[10px] text-slate-400">
                      <span>
                        {new Date(sess.updated_at).toLocaleString("zh-CN", {
                          month: "2-digit",
                          day: "2-digit",
                          hour: "2-digit",
                          minute: "2-digit",
                        })}
                      </span>
                      {isStreaming && (
                        <span className="inline-flex items-center gap-1 font-medium text-indigo-600">
                          <Loader2 className="h-2.5 w-2.5 animate-spin" />
                          执行中
                        </span>
                      )}
                    </div>
                  </button>
                  <button
                    type="button"
                    disabled={isDeleting}
                    onClick={(e) => {
                      e.stopPropagation();
                      if (window.confirm(`确认删除会话「${sess.title}」？`)) {
                        void onDeleteSession(sess.id);
                      }
                    }}
                    aria-label="删除会话"
                    title="删除会话"
                    className={`mr-1.5 shrink-0 rounded-md p-1.5 text-slate-400 transition hover:bg-rose-50 hover:text-rose-600 disabled:opacity-40 ${
                      active
                        ? "opacity-100"
                        : "opacity-100 lg:opacity-0 lg:group-hover:opacity-100 lg:group-focus-within:opacity-100"
                    }`}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              );
            })}
          </div>
        )}
        </div>
      </div>
    </aside>
  );

  return (
    <>
      <div className="hidden h-full lg:block">{content}</div>
      {open && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-slate-900/40 backdrop-blur-[1px]"
            onClick={onClose}
          />
          <div className="relative z-10 h-full">{content}</div>
        </div>
      )}
    </>
  );
}
