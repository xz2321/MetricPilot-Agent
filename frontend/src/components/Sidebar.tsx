import { useEffect, useState } from "react";
import {
  BellRing,
  Bookmark,
  BookOpen,
  Check,
  Code2,
  Database,
  KeyRound,
  Loader2,
  LogOut,
  MessageSquarePlus,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Plug,
  Search,
  Shield,
  SlidersHorizontal,
  Sparkles,
  Sun,
  Trash2,
  X,
} from "lucide-react";
import type { UiTheme } from "../lib/uiTheme";
import type {
  HealthStatus,
  KnowledgeBaseSummary,
  SavedReportSummary,
  SessionSummary,
  UserProfile,
} from "../types/api";

interface SidebarProps {
  open: boolean;
  onClose: () => void;
  collapsed?: boolean;
  onToggleCollapse?: () => void;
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
  onRenameSession?: (sessionId: string, title: string) => Promise<void>;
  onBatchDeleteSessions?: (sessionIds: string[]) => Promise<void>;
  onClearAllSessions?: () => Promise<void>;
  deletingSessionId?: string | null;
  onOpenDataHub: () => void;
  onOpenDrafts?: () => void;
  pendingDraftCount?: number;
  onOpenMcp: () => void;
  enabledMcpCount: number;
  onOpenMetricCatalog?: () => void;
  onOpenMetricAlerts?: () => void;
  onOpenSqlWorkbench?: () => void;
  onOpenPreferences?: () => void;
  onOpenApiKeys?: () => void;
  unreadAlertCount?: number;
  currentUser: UserProfile;
  onOpenAdmin?: () => void;
  onOpenChangePassword?: () => void;
  onLogout: () => void;
  uiTheme?: UiTheme;
  onToggleTheme?: () => void;
  onOpenCommandPalette?: () => void;
}

export function Sidebar({
  open,
  onClose,
  collapsed = false,
  onToggleCollapse,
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
  onRenameSession,
  onBatchDeleteSessions,
  onClearAllSessions,
  deletingSessionId,
  onOpenDataHub,
  onOpenDrafts,
  pendingDraftCount = 0,
  onOpenMcp,
  enabledMcpCount,
  onOpenMetricCatalog,
  onOpenMetricAlerts,
  onOpenSqlWorkbench,
  onOpenPreferences,
  onOpenApiKeys,
  unreadAlertCount = 0,
  currentUser,
  onOpenAdmin,
  onOpenChangePassword,
  onLogout,
  uiTheme = "light",
  onToggleTheme,
  onOpenCommandPalette,
}: SidebarProps) {
  const activeKb = knowledgeBases.find((kb) => kb.id === selectedKbId);
  const [sessionQuery, setSessionQuery] = useState("");
  const [editingSessId, setEditingSessId] = useState<string | null>(null);
  const [editingSessTitle, setEditingSessTitle] = useState("");
  const [managingSessions, setManagingSessions] = useState(false);
  const [selectedSessIds, setSelectedSessIds] = useState<string[]>([]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  const filteredSessions = sessionQuery.trim()
    ? sessions.filter((s) =>
        s.title.toLowerCase().includes(sessionQuery.trim().toLowerCase())
      )
    : sessions;

  const toggleSessSelect = (id: string) => {
    setSelectedSessIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const commitRename = async (sessId: string) => {
    const trimmed = editingSessTitle.trim();
    if (!trimmed || !onRenameSession) {
      setEditingSessId(null);
      return;
    }
    await onRenameSession(sessId, trimmed);
    setEditingSessId(null);
  };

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
        <div className="flex items-center gap-1">
          {onOpenCommandPalette && (
            <button
              type="button"
              onClick={() => {
                onOpenCommandPalette();
                onClose();
              }}
              className="rounded-md p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
              title="全局快捷搜索 (Ctrl+K)"
              aria-label="全局快捷搜索"
            >
              <Search className="h-4 w-4" />
            </button>
          )}
          {onToggleTheme && (
            <button
              type="button"
              onClick={onToggleTheme}
              className="rounded-md p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
              aria-label={uiTheme === "dark" ? "切换到浅色模式" : "切换到暗色模式"}
              title={uiTheme === "dark" ? "切换到浅色模式" : "切换到暗色模式"}
            >
              {uiTheme === "dark" ? (
                <Sun className="h-4 w-4 text-amber-400" />
              ) : (
                <Moon className="h-4 w-4" />
              )}
            </button>
          )}
          {onToggleCollapse && (
            <button
              type="button"
              onClick={onToggleCollapse}
              className="hidden rounded-md p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 lg:inline-flex"
              aria-label="收起侧边栏"
              title="收起侧边栏"
            >
              <PanelLeftClose className="h-4 w-4" />
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600 lg:hidden"
            aria-label="关闭侧边栏"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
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
                {kb.name} ({kb.table_count}表 · {kb.dialect}) ·{" "}
                {kb.visibility === "public" ? "[公共]" : "[私有]"}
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
            onClick={() => {
              onOpenDataHub();
              onClose();
            }}
            className="relative flex items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
          >
            <Database className="h-3.5 w-3.5 text-indigo-600" />
            <span>数据中心</span>
            {pendingDraftCount > 0 && (
              <span
                className="ml-0.5 inline-flex min-w-[16px] items-center justify-center rounded-full bg-rose-500 px-1 text-[10px] font-bold leading-4 text-white"
                title={`有 ${pendingDraftCount} 条待审核草稿`}
              >
                {pendingDraftCount}
              </span>
            )}
          </button>
          <button
            type="button"
            onClick={() => {
              onOpenMcp();
              onClose();
            }}
            className="flex items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
          >
            <Plug className="h-3.5 w-3.5 text-emerald-600" />
            MCP {enabledMcpCount > 0 ? `(${enabledMcpCount})` : ""}
          </button>
          {onOpenMetricCatalog && (
            <button
              type="button"
              onClick={() => {
                onOpenMetricCatalog();
                onClose();
              }}
              className="flex items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
              title="查看官方指标口径与表字段字典"
            >
              <BookOpen className="h-3.5 w-3.5 text-sky-600" />
              指标目录
            </button>
          )}
          {onOpenMetricAlerts && (
            <button
              type="button"
              onClick={() => {
                onOpenMetricAlerts();
                onClose();
              }}
              className="relative flex items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
              title="配置自定义指标阈值告警（主动盯盘）"
            >
              <BellRing className="h-3.5 w-3.5 text-amber-600" />
              指标告警
              {unreadAlertCount > 0 && (
                <span className="ml-0.5 inline-flex min-w-[16px] items-center justify-center rounded-full bg-rose-500 px-1 text-[10px] font-bold leading-4 text-white">
                  {unreadAlertCount}
                </span>
              )}
            </button>
          )}
          {onOpenSqlWorkbench && (
            <button
              type="button"
              onClick={() => {
                onOpenSqlWorkbench();
                onClose();
              }}
              className="flex items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
              title="轻量 SQL 工作台（只读校验 + 图表预览 + 沉淀官方指标）"
            >
              <Code2 className="h-3.5 w-3.5 text-violet-600" />
              SQL 工作台
            </button>
          )}
          {onOpenApiKeys && (
            <button
              type="button"
              onClick={() => {
                onOpenApiKeys();
                onClose();
              }}
              className="flex items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
              title="开放 API Key 与飞书/钉钉/企微群机器人双向问数"
            >
              <KeyRound className="h-3.5 w-3.5 text-orange-600" />
              API / 机器人
            </button>
          )}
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
          <div className="mb-1.5 flex items-center justify-between px-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-400">
            <span>历史会话 {sessions.length > 0 ? `(${sessions.length})` : ""}</span>
            {sessions.length > 0 && (onBatchDeleteSessions || onClearAllSessions) && (
              <button
                type="button"
                onClick={() => {
                  setManagingSessions((v) => !v);
                  setSelectedSessIds([]);
                }}
                className="text-[10px] font-medium normal-case text-indigo-600 hover:text-indigo-800"
              >
                {managingSessions ? "完成" : "管理"}
              </button>
            )}
          </div>

          {sessions.length > 0 && (
            <div className="relative mb-2 px-0.5">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3 w-3 -translate-y-1/2 text-slate-400" />
              <input
                type="text"
                value={sessionQuery}
                onChange={(e) => setSessionQuery(e.target.value)}
                placeholder="搜索会话标题..."
                className="w-full rounded-lg border border-slate-200 bg-slate-50 py-1 pr-2 pl-7 text-[11px] text-slate-700 outline-none focus:border-indigo-400 focus:bg-white"
              />
            </div>
          )}

          {managingSessions && sessions.length > 0 && (
            <div className="mb-2 flex flex-wrap items-center justify-between gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1.5 text-[10px]">
              <button
                type="button"
                onClick={() =>
                  setSelectedSessIds((prev) =>
                    prev.length === filteredSessions.length
                      ? []
                      : filteredSessions.map((s) => s.id)
                  )
                }
                className="font-medium text-slate-600 hover:text-slate-900"
              >
                {selectedSessIds.length === filteredSessions.length && filteredSessions.length > 0
                  ? "取消全选"
                  : "全选"}
              </button>
              <div className="flex items-center gap-1.5">
                {selectedSessIds.length > 0 && onBatchDeleteSessions && (
                  <button
                    type="button"
                    onClick={() => {
                      if (
                        !window.confirm(`确认删除选中的 ${selectedSessIds.length} 条会话？`)
                      ) {
                        return;
                      }
                      void onBatchDeleteSessions(selectedSessIds).then(() => {
                        setSelectedSessIds([]);
                      });
                    }}
                    className="rounded bg-rose-600 px-1.5 py-0.5 font-medium text-white hover:bg-rose-500"
                  >
                    删所选({selectedSessIds.length})
                  </button>
                )}
                {onClearAllSessions && (
                  <button
                    type="button"
                    onClick={() => {
                      if (!window.confirm(`确认清空全部 ${sessions.length} 条历史会话？`)) {
                        return;
                      }
                      void onClearAllSessions().then(() => {
                        setSelectedSessIds([]);
                        setManagingSessions(false);
                      });
                    }}
                    className="font-medium text-rose-600 hover:text-rose-700"
                  >
                    清空全部
                  </button>
                )}
              </div>
            </div>
          )}

        {sessions.length === 0 ? (
          <div className="px-2 py-4 text-xs text-slate-400">暂无持久化会话</div>
        ) : filteredSessions.length === 0 ? (
          <div className="px-2 py-4 text-xs text-slate-400">未找到匹配的会话</div>
        ) : (
          <div className="space-y-1">
            {filteredSessions.map((sess) => {
              const active = sess.id === activeSessionId;
              const isDeleting = deletingSessionId === sess.id;
              const isStreaming = Boolean(streamingSessions?.[sess.id]);
              const isEditing = editingSessId === sess.id;
              const isChecked = selectedSessIds.includes(sess.id);
              return (
                <div
                  key={sess.id}
                  className={`group flex items-center rounded-lg transition ${
                    isChecked
                      ? "bg-rose-50/70 text-rose-900"
                      : active
                        ? "bg-indigo-50 text-indigo-900"
                        : "text-slate-700 hover:bg-slate-100"
                  }`}
                >
                  {managingSessions && (
                    <input
                      type="checkbox"
                      checked={isChecked}
                      onChange={() => toggleSessSelect(sess.id)}
                      className="ml-2 shrink-0 cursor-pointer"
                    />
                  )}
                  {isEditing ? (
                    <div className="flex min-w-0 flex-1 items-center gap-1 px-2 py-1.5">
                      <input
                        autoFocus
                        value={editingSessTitle}
                        onChange={(e) => setEditingSessTitle(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") void commitRename(sess.id);
                          if (e.key === "Escape") setEditingSessId(null);
                        }}
                        className="min-w-0 flex-1 rounded border border-indigo-400 bg-white px-1.5 py-0.5 text-xs outline-none"
                      />
                      <button
                        type="button"
                        onClick={() => void commitRename(sess.id)}
                        className="rounded bg-indigo-600 p-1 text-white hover:bg-indigo-500"
                        aria-label="确认重命名"
                      >
                        <Check className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setEditingSessId(null)}
                        className="rounded p-1 text-slate-400 hover:bg-slate-200"
                        aria-label="取消重命名"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </div>
                  ) : (
                    <>
                      <button
                        type="button"
                        onClick={() => {
                          if (managingSessions) {
                            toggleSessSelect(sess.id);
                          } else {
                            onSelectSession(sess.id);
                            onClose();
                          }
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
                      {!managingSessions && (
                        <div
                          className={`mr-1 flex shrink-0 items-center transition ${
                            active
                              ? "opacity-100"
                              : "opacity-100 lg:opacity-0 lg:group-hover:opacity-100 lg:group-focus-within:opacity-100"
                          }`}
                        >
                          {onRenameSession && (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setEditingSessId(sess.id);
                                setEditingSessTitle(sess.title);
                              }}
                              aria-label="重命名会话"
                              title="重命名"
                              className="rounded-md p-1 text-slate-400 transition hover:bg-indigo-50 hover:text-indigo-600"
                            >
                              <Pencil className="h-3 w-3" />
                            </button>
                          )}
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
                            className="rounded-md p-1 text-slate-400 transition hover:bg-rose-50 hover:text-rose-600 disabled:opacity-40"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      )}
                    </>
                  )}
                </div>
              );
            })}
          </div>
        )}
        </div>
      </div>

      <div className="border-t border-slate-200 bg-slate-50/70 p-3">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-indigo-600 text-xs font-semibold text-white">
            {(currentUser.display_name || currentUser.username || "U")
              .trim()
              .slice(0, 1)
              .toUpperCase()}
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5">
              <span className="truncate text-xs font-semibold text-slate-900">
                {currentUser.display_name || currentUser.username}
              </span>
              <span
                className={`shrink-0 rounded px-1.5 py-0.5 text-[9px] font-semibold ${
                  currentUser.role === "admin"
                    ? "bg-indigo-100 text-indigo-700"
                    : "bg-slate-200 text-slate-600"
                }`}
              >
                {currentUser.role === "admin" ? "管理员" : "成员"}
              </span>
            </div>
            <div className="truncate font-mono text-[10px] text-slate-500">
              @{currentUser.username}
            </div>
          </div>
        </div>
        <div className="mt-2.5 flex items-center gap-1.5">
          {currentUser.role === "admin" && onOpenAdmin && (
            <button
              type="button"
              onClick={() => {
                onOpenAdmin();
                onClose();
              }}
              className="flex flex-1 items-center justify-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50 px-2 py-1.5 text-[11px] font-medium text-indigo-700 transition hover:bg-indigo-100"
            >
              <Shield className="h-3.5 w-3.5" />
              后台
            </button>
          )}
          {onOpenPreferences && (
            <button
              type="button"
              onClick={() => {
                onOpenPreferences();
                onClose();
              }}
              className="flex items-center justify-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-[11px] font-medium text-slate-600 transition hover:bg-slate-50 hover:text-slate-900"
              title="个人分析偏好记忆"
              aria-label="分析偏好"
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
            </button>
          )}
          {onOpenChangePassword && (
            <button
              type="button"
              onClick={() => {
                onOpenChangePassword();
                onClose();
              }}
              className="flex items-center justify-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-[11px] font-medium text-slate-600 transition hover:bg-slate-50 hover:text-slate-900"
              title="修改密码"
              aria-label="修改密码"
            >
              <KeyRound className="h-3.5 w-3.5" />
              <span className={currentUser.role === "admin" ? "hidden sm:inline" : ""}>改密</span>
            </button>
          )}
          <button
            type="button"
            onClick={onLogout}
            className="flex flex-1 items-center justify-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-[11px] font-medium text-slate-600 transition hover:border-rose-200 hover:bg-rose-50 hover:text-rose-600"
          >
            <LogOut className="h-3.5 w-3.5" />
            退出
          </button>
        </div>
      </div>
    </aside>
  );

  const collapsedRail = (
    <aside className="flex h-full w-14 flex-col items-center justify-between border-r border-slate-200 bg-white py-3">
      <div className="flex flex-col items-center gap-2.5">
        <button
          type="button"
          onClick={onToggleCollapse}
          className="relative flex h-9 w-9 items-center justify-center rounded-lg text-slate-500 transition hover:bg-slate-100 hover:text-slate-900"
          aria-label="展开侧边栏"
          title="展开侧边栏"
        >
          <PanelLeftOpen className="h-4.5 w-4.5" />
        </button>

        <button
          type="button"
          onClick={onNewChat}
          className="flex h-9 w-9 items-center justify-center rounded-lg bg-slate-900 text-white transition hover:bg-slate-800"
          aria-label="新建分析对话"
          title="新建分析对话"
        >
          <MessageSquarePlus className="h-4 w-4" />
        </button>

        <button
          type="button"
          onClick={pendingDraftCount > 0 && onOpenDrafts ? onOpenDrafts : onOpenDataHub}
          className="relative flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-indigo-600 transition hover:border-slate-300 hover:bg-slate-50"
          aria-label={
            pendingDraftCount > 0
              ? `数据中心（${pendingDraftCount} 条待审核草稿）`
              : "数据中心"
          }
          title={
            pendingDraftCount > 0
              ? `数据中心（有 ${pendingDraftCount} 条待审核草稿，点击直达）`
              : "数据中心"
          }
        >
          <Database className="h-4 w-4" />
          {pendingDraftCount > 0 && (
            <span className="absolute -top-1.5 -right-1.5 inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-rose-500 px-1 text-[10px] font-bold leading-none text-white ring-2 ring-white">
              {pendingDraftCount}
            </span>
          )}
        </button>

        <button
          type="button"
          onClick={onOpenMcp}
          className="relative flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-emerald-600 transition hover:border-slate-300 hover:bg-slate-50"
          aria-label="MCP 工具"
          title={enabledMcpCount > 0 ? `MCP 工具（已启用 ${enabledMcpCount} 个）` : "MCP 工具"}
        >
          <Plug className="h-4 w-4" />
          {enabledMcpCount > 0 && (
            <span className="absolute -top-1.5 -right-1.5 inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-emerald-500 px-1 text-[10px] font-bold leading-none text-white ring-2 ring-white">
              {enabledMcpCount}
            </span>
          )}
        </button>
        {onOpenMetricCatalog && (
          <button
            type="button"
            onClick={onOpenMetricCatalog}
            className="flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-sky-600 transition hover:border-slate-300 hover:bg-slate-50"
            aria-label="指标目录"
            title="指标字典与数据目录"
          >
            <BookOpen className="h-4 w-4" />
          </button>
        )}
        {onOpenMetricAlerts && (
          <button
            type="button"
            onClick={onOpenMetricAlerts}
            className="relative flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-amber-600 transition hover:border-slate-300 hover:bg-slate-50"
            aria-label="指标告警"
            title={unreadAlertCount > 0 ? `指标阈值告警（${unreadAlertCount} 条未读）` : "指标阈值告警"}
          >
            <BellRing className="h-4 w-4" />
            {unreadAlertCount > 0 && (
              <span className="absolute -top-1.5 -right-1.5 inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-rose-500 px-1 text-[10px] font-bold leading-none text-white ring-2 ring-white">
                {unreadAlertCount}
              </span>
            )}
          </button>
        )}
        {onOpenSqlWorkbench && (
          <button
            type="button"
            onClick={onOpenSqlWorkbench}
            className="flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-violet-600 transition hover:border-slate-300 hover:bg-slate-50"
            aria-label="SQL 工作台"
            title="轻量 SQL 工作台（EXPLAIN / AI 解释优化）"
          >
            <Code2 className="h-4 w-4" />
          </button>
        )}
        {onOpenApiKeys && (
          <button
            type="button"
            onClick={onOpenApiKeys}
            className="flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-orange-600 transition hover:border-slate-300 hover:bg-slate-50"
            aria-label="API / 机器人"
            title="开放 API Key 与群机器人双向问数"
          >
            <KeyRound className="h-4 w-4" />
          </button>
        )}
        {onOpenPreferences && (
          <button
            type="button"
            onClick={onOpenPreferences}
            className="flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-indigo-600 transition hover:border-slate-300 hover:bg-slate-50"
            aria-label="分析偏好"
            title="个人分析偏好记忆"
          >
            <SlidersHorizontal className="h-4 w-4" />
          </button>
        )}
      </div>

      <div className="flex flex-col items-center gap-2.5">
        {onOpenCommandPalette && (
          <button
            type="button"
            onClick={onOpenCommandPalette}
            className="flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-500 transition hover:bg-slate-50 hover:text-slate-900"
            aria-label="全局快捷搜索"
            title="全局快捷搜索 (Ctrl+K)"
          >
            <Search className="h-4 w-4" />
          </button>
        )}
        {onToggleTheme && (
          <button
            type="button"
            onClick={onToggleTheme}
            className="flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-500 transition hover:bg-slate-50 hover:text-slate-900"
            aria-label={uiTheme === "dark" ? "切换到浅色模式" : "切换到暗色模式"}
            title={uiTheme === "dark" ? "切换到浅色模式" : "切换到暗色模式"}
          >
            {uiTheme === "dark" ? (
              <Sun className="h-4 w-4 text-amber-400" />
            ) : (
              <Moon className="h-4 w-4" />
            )}
          </button>
        )}
        {currentUser.role === "admin" && onOpenAdmin && (
          <button
            type="button"
            onClick={onOpenAdmin}
            className="flex h-9 w-9 items-center justify-center rounded-lg border border-indigo-200 bg-indigo-50 text-indigo-700 transition hover:bg-indigo-100"
            aria-label="管理后台"
            title="管理后台"
          >
            <Shield className="h-4 w-4" />
          </button>
        )}
        <div
          className="flex h-8 w-8 items-center justify-center rounded-full bg-indigo-600 text-xs font-semibold text-white"
          title={`${currentUser.display_name || currentUser.username} (@${currentUser.username})`}
        >
          {(currentUser.display_name || currentUser.username || "U")
            .trim()
            .slice(0, 1)
            .toUpperCase()}
        </div>
        {onOpenChangePassword && (
          <button
            type="button"
            onClick={onOpenChangePassword}
            className="flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-500 transition hover:bg-slate-50 hover:text-slate-900"
            aria-label="修改密码"
            title="修改密码"
          >
            <KeyRound className="h-4 w-4" />
          </button>
        )}
        <button
          type="button"
          onClick={onLogout}
          className="flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-500 transition hover:border-rose-200 hover:bg-rose-50 hover:text-rose-600"
          aria-label="退出登录"
          title="退出登录"
        >
          <LogOut className="h-4 w-4" />
        </button>
      </div>
    </aside>
  );

  return (
    <>
      <div className="hidden h-full lg:block">{collapsed ? collapsedRail : content}</div>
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
