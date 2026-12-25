import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { ArrowLeft, BookmarkCheck, Loader2, Menu } from "lucide-react";
import { AuthScreen } from "./components/AuthScreen";
import { Composer } from "./components/Composer";
import { EmptyState } from "./components/EmptyState";
import { MessageItem } from "./components/MessageItem";
import { ReportDashboard } from "./components/ReportDashboard";
import { SharedReportView } from "./components/SharedReportView";
import { Sidebar } from "./components/Sidebar";
import type { HubTab } from "./components/data-hub/DataHubModal";
import {
  batchDeleteSessions,
  clearAllSessions,
  deleteSavedReport,
  deleteSession,
  fetchCurrentUser,
  fetchDrafts,
  fetchHealth,
  fetchKbCatalog,
  fetchKnowledgeBases,
  fetchMcpServers,
  fetchSavedReportDetail,
  fetchSavedReports,
  fetchSessionDetail,
  fetchSessions,
  renameSession,
  streamChat,
} from "./lib/api";
import { setDynamicColumnLabels } from "./lib/labels";

const DataHubModal = lazy(() =>
  import("./components/data-hub/DataHubModal").then((m) => ({ default: m.DataHubModal }))
);
const AdminModal = lazy(() =>
  import("./components/AdminModal").then((m) => ({ default: m.AdminModal }))
);
const McpSettingsModal = lazy(() =>
  import("./components/McpSettingsModal").then((m) => ({ default: m.McpSettingsModal }))
);
const ChangePasswordModal = lazy(() =>
  import("./components/ChangePasswordModal").then((m) => ({
    default: m.ChangePasswordModal,
  }))
);
import {
  AUTH_UNAUTHORIZED_EVENT,
  clearAuthToken,
  getAuthToken,
  setAuthToken,
} from "./lib/auth";
import {
  loadSelectedKbId,
  loadSelectedMcpTools,
  saveSelectedKbId,
  saveSelectedMcpTools,
} from "./lib/storage";
import type {
  AgentStepEvent,
  ChatMessage,
  HealthStatus,
  KnowledgeBaseSummary,
  McpServerSummary,
  SavedReportDetail,
  SavedReportSummary,
  SessionSummary,
  SseEvent,
  UserProfile,
} from "./types/api";

const EMPTY_MESSAGES: ChatMessage[] = [];

function makeId() {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function makeSessionId() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID().replace(/-/g, "");
  }
  return Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16)).join("");
}

function finalizeSteps(
  steps: AgentStepEvent[] | undefined,
  terminal: "done" | "error" = "done"
): AgentStepEvent[] | undefined {
  if (!steps) return steps;
  return steps.map((s) =>
    s.status === "running" || s.status === "retrying"
      ? { ...s, status: terminal }
      : s
  );
}

export default function App() {
  const [currentUser, setCurrentUser] = useState<UserProfile | null>(null);
  const [authChecking, setAuthChecking] = useState(true);
  const [adminOpen, setAdminOpen] = useState(false);
  const [pwdModalOpen, setPwdModalOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBaseSummary[]>([]);
  const [selectedKbId, setSelectedKbId] = useState<string>(loadSelectedKbId);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [deletingSessionId, setDeletingSessionId] = useState<string | null>(null);
  const [messagesBySession, setMessagesBySession] = useState<Record<string, ChatMessage[]>>({});
  const [streamingSessions, setStreamingSessions] = useState<Record<string, boolean>>({});
  const [dataHubOpen, setDataHubOpen] = useState(false);
  const [dataHubInitialTab, setDataHubInitialTab] = useState<HubTab>("knowledge-bases");
  const [pendingDraftCount, setPendingDraftCount] = useState(0);
  const [mcpOpen, setMcpOpen] = useState(false);
  const [mcpServers, setMcpServers] = useState<McpServerSummary[]>([]);
  const [selectedMcpTools, setSelectedMcpTools] = useState<Record<string, string[]>>({});
  const [reportMode, setReportMode] = useState(false);
  const [bypassCache, setBypassCache] = useState(false);
  const [savedReports, setSavedReports] = useState<SavedReportSummary[]>([]);
  const [activeSavedReport, setActiveSavedReport] = useState<SavedReportDetail | null>(null);

  const abortControllersRef = useRef<Record<string, AbortController>>({});
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const messages = activeSessionId
    ? (messagesBySession[activeSessionId] ?? EMPTY_MESSAGES)
    : EMPTY_MESSAGES;
  const streaming = Boolean(activeSessionId && streamingSessions[activeSessionId]);

  const refreshKbs = async (preferKbId?: string) => {
    const list = await fetchKnowledgeBases();
    setKnowledgeBases(list);
    if (preferKbId && list.some((k) => k.id === preferKbId)) {
      setSelectedKbId(preferKbId);
      saveSelectedKbId(preferKbId);
    } else if (list.length > 0 && !list.some((k) => k.id === selectedKbId)) {
      setSelectedKbId(list[0].id);
      saveSelectedKbId(list[0].id);
    }
  };

  const refreshSessions = async () => {
    try {
      const remote = await fetchSessions();
      setSessions((prev) => {
        const remoteIds = new Set(remote.map((s) => s.id));
        const pendingOptimistic = prev.filter(
          (s) => !remoteIds.has(s.id) && Boolean(abortControllersRef.current[s.id])
        );
        return [...pendingOptimistic, ...remote];
      });
    } catch {
      // ignore
    }
  };

  const refreshSavedReportsList = async () => {
    try {
      const remote = await fetchSavedReports();
      setSavedReports(remote);
    } catch {
      // ignore
    }
  };

  const resetUserWorkspace = () => {
    for (const ctrl of Object.values(abortControllersRef.current)) {
      ctrl.abort();
    }
    abortControllersRef.current = {};
    setSessions([]);
    setMessagesBySession({});
    setStreamingSessions({});
    setSavedReports([]);
    setActiveSavedReport(null);
    setActiveSessionId(null);
    setKnowledgeBases([]);
    setPendingDraftCount(0);
    setMcpServers([]);
    setSelectedMcpTools({});
    setDataHubOpen(false);
    setAdminOpen(false);
    setPwdModalOpen(false);
    setMcpOpen(false);
    setDynamicColumnLabels({});
  };

  const handleLogout = () => {
    clearAuthToken();
    resetUserWorkspace();
    setCurrentUser(null);
  };

  useEffect(() => {
    let active = true;
    // Pick up stateless SSO JWT fragment if redirected from /api/auth/sso/callback
    const hash = window.location.hash || "";
    if (hash.startsWith("#sso_token=")) {
      const ssoToken = decodeURIComponent(hash.slice("#sso_token=".length).split("&")[0]);
      if (ssoToken) {
        setAuthToken(ssoToken);
      }
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
    }
    const token = getAuthToken();
    if (!token) {
      setAuthChecking(false);
      return;
    }
    fetchCurrentUser()
      .then((user) => {
        if (active) setCurrentUser(user);
      })
      .catch(() => {
        clearAuthToken();
        if (active) setCurrentUser(null);
      })
      .finally(() => {
        if (active) setAuthChecking(false);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const onUnauthorized = () => {
      clearAuthToken();
      resetUserWorkspace();
      setCurrentUser(null);
    };
    window.addEventListener(AUTH_UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(AUTH_UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  const refreshMcpServers = async () => {
    try {
      const list = await fetchMcpServers();
      setMcpServers(list);
      const serverById = new Map(
        list.filter((s) => s.is_enabled && s.enabled_tools.length > 0).map((s) => [s.id, s])
      );
      setSelectedMcpTools((prev) => {
        const next: Record<string, string[]> = {};
        let changed = false;
        for (const [sid, tools] of Object.entries(prev)) {
          const srv = serverById.get(sid);
          if (!srv) {
            changed = true;
            continue;
          }
          const allowed = new Set(srv.enabled_tools);
          const filtered = tools.filter((t) => allowed.has(t));
          if (filtered.length !== tools.length) changed = true;
          if (filtered.length > 0) next[sid] = filtered;
        }
        if (currentUser?.id && changed) {
          saveSelectedMcpTools(currentUser.id, next);
        }
        return changed ? next : prev;
      });
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    if (!currentUser) return;
    setSelectedMcpTools(loadSelectedMcpTools(currentUser.id));
    fetchHealth().then(setHealth).catch(() => undefined);
    void refreshKbs().catch(() => undefined);
    void refreshMcpServers();
    void fetchDrafts()
      .then((list) => setPendingDraftCount(list.length))
      .catch(() => undefined);
    void refreshSessions();
    void refreshSavedReportsList();
  }, [currentUser?.id]);

  useEffect(() => {
    if (!currentUser || !selectedKbId) {
      setDynamicColumnLabels({});
      return;
    }
    let alive = true;
    fetchKbCatalog(selectedKbId)
      .then((catalog) => {
        if (alive) {
          setDynamicColumnLabels(catalog.column_labels || {});
        }
      })
      .catch(() => {
        if (alive) setDynamicColumnLabels({});
      });
    return () => {
      alive = false;
    };
  }, [currentUser?.id, selectedKbId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const activeKb = knowledgeBases.find((k) => k.id === selectedKbId);

  const runTurn = async (params: {
    displayUserText: string;
    query: string;
    sessionId?: string | null;
    knowledgeBaseId?: string;
    resumeInput?: string | null;
    mode?: "auto" | "report" | "autonomous";
  }) => {
    const targetSessionId = params.sessionId ?? activeSessionId ?? makeSessionId();
    const targetKbId = params.knowledgeBaseId ?? selectedKbId;
    if (streamingSessions[targetSessionId] || !targetKbId) return;
    setActiveSavedReport(null);

    if (!params.sessionId && !activeSessionId) {
      const now = new Date().toISOString();
      setActiveSessionId(targetSessionId);
      setSessions((prev) => {
        if (prev.some((s) => s.id === targetSessionId)) return prev;
        return [
          {
            id: targetSessionId,
            title: params.displayUserText.trim().slice(0, 80) || "新会话",
            knowledge_base_id: targetKbId,
            created_at: now,
            updated_at: now,
          },
          ...prev,
        ];
      });
    }

    const userMsg: ChatMessage = {
      id: makeId(),
      role: "user",
      content: params.displayUserText,
    };
    const assistantId = makeId();
    const assistantPlaceholder: ChatMessage = {
      id: assistantId,
      role: "assistant",
      content: "",
      streaming: true,
      steps: [],
      toolTraces: [],
      sqls: [],
      results: [],
    };

    setMessagesBySession((prev) => ({
      ...prev,
      [targetSessionId]: [...(prev[targetSessionId] || []), userMsg, assistantPlaceholder],
    }));
    setStreamingSessions((prev) => ({ ...prev, [targetSessionId]: true }));

    const controller = new AbortController();
    abortControllersRef.current[targetSessionId] = controller;

    const updateAssistant = (updater: (msg: ChatMessage) => ChatMessage) => {
      setMessagesBySession((prev) => {
        const current = prev[targetSessionId];
        if (!current) return prev;
        return {
          ...prev,
          [targetSessionId]: current.map((m) => (m.id === assistantId ? updater(m) : m)),
        };
      });
    };

    const handleEvent = (evt: SseEvent) => {
      if (evt.type === "agent_step" || evt.type === "step") {
        const agent = evt.type === "agent_step" ? evt.agent || "sql_agent" : "sql_agent";
        const stepName = evt.step || "";
        const status = evt.status || "running";
        const subQuery = evt.type === "agent_step" ? evt.sub_query : undefined;

        updateAssistant((msg) => {
          const nextSteps = [...(msg.steps || [])];
          const existingIdx = nextSteps.findIndex(
            (s) =>
              s.agent === agent &&
              s.step === stepName &&
              (s.sub_query || "") === (subQuery || "")
          );
          const item: AgentStepEvent = {
            agent,
            step: stepName,
            status,
            sub_query: subQuery,
            intent: evt.type === "agent_step" ? evt.intent : undefined,
            ambiguity_level:
              evt.type === "agent_step" ? evt.ambiguity_level : undefined,
            model_tier: evt.model_tier,
          };
          if (existingIdx >= 0) {
            nextSteps[existingIdx] = item;
          } else {
            nextSteps.push(item);
          }
          return { ...msg, steps: nextSteps };
        });
      } else if (evt.type === "sql") {
        updateAssistant((msg) => ({
          ...msg,
          sqls: [
            ...(msg.sqls || []),
            {
              sql: evt.sql,
              explanation: evt.explanation,
              sub_query: evt.sub_query,
              retry: evt.retry,
            },
          ],
        }));
      } else if (evt.type === "result") {
        updateAssistant((msg) => ({
          ...msg,
          results: [
            ...(msg.results || []),
            {
              columns: evt.columns,
              rows: evt.rows,
              row_count: evt.row_count,
              truncated: evt.truncated,
              row_limit: evt.row_limit,
              sql: evt.sql,
              sub_query: evt.sub_query,
            },
          ],
        }));
      } else if (evt.type === "chart") {
        updateAssistant((msg) => ({
          ...msg,
          chart: {
            chart_type: evt.chart_type,
            title: evt.title,
            option: evt.option,
            note: evt.note,
            is_dynamic: evt.is_dynamic,
          },
        }));
      } else if (evt.type === "tool_call") {
        updateAssistant((msg) => ({
          ...msg,
          toolTraces: [
            ...(msg.toolTraces || []),
            { agent: evt.agent, name: evt.name, args: evt.args },
          ],
        }));
      } else if (evt.type === "tool_result") {
        updateAssistant((msg) => {
          const traces = [...(msg.toolTraces || [])];
          for (let i = traces.length - 1; i >= 0; i--) {
            if (traces[i].name === evt.name && traces[i].result === undefined) {
              traces[i] = {
                ...traces[i],
                result: evt.result,
                is_error: evt.is_error,
              };
              break;
            }
          }
          return { ...msg, toolTraces: traces };
        });
      } else if (evt.type === "clarification") {
        updateAssistant((msg) => ({
          ...msg,
          clarification: {
            question: evt.question,
            options: evt.options,
            round: evt.round,
            session_id: evt.session_id || targetSessionId,
          },
        }));
      } else if (evt.type === "report_blueprint") {
        updateAssistant((msg) => ({
          ...msg,
          report: {
            report_id: evt.report_id,
            report_kind: evt.report_kind,
            title: evt.title,
            subtitle: evt.subtitle,
            scope_note: evt.scope_note,
            kb_name: evt.kb_name,
            generated_at: evt.generated_at,
            sections: evt.sections,
          },
        }));
      } else if (evt.type === "report_section") {
        updateAssistant((msg) => {
          const prevReport = msg.report;
          if (!prevReport) return msg;
          const nextSections = [...prevReport.sections];
          const idx = nextSections.findIndex((s) => s.id === evt.section.id);
          if (idx >= 0) {
            nextSections[idx] = evt.section;
          } else {
            nextSections.push(evt.section);
          }
          return {
            ...msg,
            report: { ...prevReport, sections: nextSections },
          };
        });
      } else if (evt.type === "report_anomalies") {
        updateAssistant((msg) => ({
          ...msg,
          report: msg.report
            ? {
                ...msg.report,
                anomalies: evt.anomalies || [],
              }
            : msg.report,
        }));
      } else if (evt.type === "report_complete") {
        updateAssistant((msg) => ({
          ...msg,
          followUpSuggestions: evt.follow_up_suggestions || msg.followUpSuggestions,
          report: msg.report
            ? {
                ...msg.report,
                executive_summary: evt.executive_summary,
                key_findings: evt.key_findings || [],
                recommendations: evt.recommendations || [],
                anomalies: evt.anomalies?.length ? evt.anomalies : msg.report.anomalies || [],
                hypotheses: evt.hypotheses || [],
                action_items: evt.action_items || [],
                verification_stats: evt.verification_stats,
                reflection_count: evt.reflection_count,
                follow_up_suggestions: evt.follow_up_suggestions || [],
              }
            : msg.report,
        }));
      } else if (evt.type === "answer_delta") {
        updateAssistant((msg) => ({
          ...msg,
          content: (msg.content || "") + evt.delta,
        }));
      } else if (evt.type === "answer") {
        updateAssistant((msg) => ({
          ...msg,
          content: evt.message,
          followUpSuggestions: evt.follow_up_suggestions || [],
        }));
      } else if (evt.type === "notice") {
        updateAssistant((msg) => {
          const prev = msg.notice || "";
          const nextNotice = !prev
            ? evt.message
            : evt.message && !prev.includes(evt.message)
              ? `${prev}\n\n${evt.message}`
              : prev;
          return {
            ...msg,
            notice: nextNotice,
            suggestedKbs: evt.suggested_kbs?.length ? evt.suggested_kbs : msg.suggestedKbs,
            canUploadData: evt.can_upload_data ?? msg.canUploadData,
            noticeOriginalQuery: evt.original_query || msg.noticeOriginalQuery,
            followUpSuggestions:
              evt.suggested_alternatives && evt.suggested_alternatives.length > 0
                ? evt.suggested_alternatives
                : msg.followUpSuggestions,
          };
        });
      } else if (evt.type === "error") {
        updateAssistant((msg) => ({ ...msg, error: evt.message }));
      } else if (evt.type === "done") {
        updateAssistant((msg) => ({
          ...msg,
          streaming: false,
          elapsedMs: evt.elapsed_ms,
          serverMessageId: evt.message_id || msg.serverMessageId,
          usage: evt.usage && evt.usage.total_tokens > 0 ? evt.usage : msg.usage,
          cacheHit: Boolean(evt.cache_hit) || msg.cacheHit,
          steps: finalizeSteps(msg.steps, msg.error ? "error" : "done"),
        }));
      }
    };

    try {
      const activeMcpIds: string[] = [];
      const activeToolOverrides: Record<string, string[]> = {};
      for (const srv of mcpServers) {
        if (!srv.is_enabled) continue;
        const allowed = new Set(srv.enabled_tools);
        const picked = (selectedMcpTools[srv.id] || []).filter((t) => allowed.has(t));
        if (picked.length > 0) {
          activeMcpIds.push(srv.id);
          activeToolOverrides[srv.id] = picked;
        }
      }
      await streamChat(
        {
          query: params.query,
          knowledge_base_id: targetKbId,
          session_id: targetSessionId,
          resume_input: params.resumeInput ?? null,
          mode: params.mode ?? (reportMode ? "report" : "auto"),
          bypass_cache: bypassCache,
          mcp_server_ids: activeMcpIds,
          mcp_tool_overrides: activeToolOverrides,
        },
        handleEvent,
        controller.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        const rawMsg = err instanceof Error ? err.message : "请求异常";
        const isDisconnect =
          err instanceof TypeError ||
          /fetch|network|stream|aborted|load failed|chunk/i.test(rawMsg);
        const friendlyErr = isDisconnect
          ? "与服务端的实时连接已中断（可能因网络波动、设备休眠或长任务超时）。若后台分析仍在运行或已完成，可点击下方「重新拉取会话结果」恢复，或点击「重新提问」。"
          : rawMsg;
        updateAssistant((msg) => ({
          ...msg,
          streaming: false,
          steps: finalizeSteps(msg.steps, "error"),
          error: friendlyErr,
          streamDisconnected: true,
          sessionId: targetSessionId,
          retryQuery: params.query,
        }));
      } else {
        updateAssistant((msg) => ({
          ...msg,
          streaming: false,
          steps: finalizeSteps(msg.steps, "done"),
        }));
      }
    } finally {
      setStreamingSessions((prev) => {
        const next = { ...prev };
        delete next[targetSessionId];
        return next;
      });
      delete abortControllersRef.current[targetSessionId];
      void refreshSessions();
    }
  };

  const handleConfirmClarification = (
    messageId: string,
    sessionId: string,
    value: string
  ) => {
    setMessagesBySession((prev) => {
      const list = prev[sessionId];
      if (!list) return prev;
      return {
        ...prev,
        [sessionId]: list.map((m) =>
          m.id === messageId && m.clarification
            ? {
                ...m,
                clarification: { ...m.clarification, resolvedValue: value },
              }
            : m
        ),
      };
    });
    void runTurn({
      displayUserText: value,
      query: "",
      sessionId,
      resumeInput: value,
    });
  };

  const reloadSessionFromServer = async (
    sessionId: string,
    force = false
  ): Promise<boolean> => {
    try {
      const detail = await fetchSessionDetail(sessionId);
      if (abortControllersRef.current[sessionId]) return false;
      if (
        detail.knowledge_base_id &&
        knowledgeBases.some((k) => k.id === detail.knowledge_base_id)
      ) {
        setSelectedKbId(detail.knowledge_base_id);
        saveSelectedKbId(detail.knowledge_base_id);
      }
      const mapped: ChatMessage[] = detail.messages.map((m, idx) => {
        const payload = (m.payload || {}) as Record<string, unknown>;
        const rawClarification = payload.clarification as
          | ChatMessage["clarification"]
          | undefined;
        let clarification = rawClarification;
        if (rawClarification) {
          const nextUserMsg = detail.messages
            .slice(idx + 1)
            .find((item) => item.role === "user");
          clarification = {
            ...rawClarification,
            session_id: rawClarification.session_id || sessionId,
            resolvedValue:
              rawClarification.resolvedValue ??
              (nextUserMsg ? nextUserMsg.content : undefined),
          };
        }
        const noticeText =
          typeof payload.notice === "string" && payload.notice
            ? payload.notice
            : undefined;
        const noticeMeta =
          payload.notice_meta && typeof payload.notice_meta === "object"
            ? (payload.notice_meta as Record<string, unknown>)
            : undefined;
        const errorText =
          typeof payload.error === "string" && payload.error
            ? payload.error
            : undefined;
        const suppressDuplicateContent =
          (noticeText && m.content === noticeText) ||
          (errorText && m.content === errorText) ||
          (clarification && m.content === clarification.question);
        return {
          id: m.id,
          serverMessageId: m.id,
          role: m.role,
          content: suppressDuplicateContent ? "" : m.content,
          feedback: m.feedback ?? null,
          feedbackRating: m.feedback?.rating,
          sqls: Array.isArray(payload.sqls)
            ? (payload.sqls as string[]).map((sql) => ({ sql }))
            : undefined,
          results: Array.isArray(payload.results)
            ? (payload.results as ChatMessage["results"])
            : undefined,
          chart: payload.chart as ChatMessage["chart"],
          report: payload.report as ChatMessage["report"],
          toolTraces: Array.isArray(payload.tool_calls)
            ? (payload.tool_calls as ChatMessage["toolTraces"])
            : undefined,
          clarification,
          notice: noticeText,
          suggestedKbs: Array.isArray(noticeMeta?.suggested_kbs)
            ? (noticeMeta.suggested_kbs as ChatMessage["suggestedKbs"])
            : undefined,
          canUploadData: Boolean(noticeMeta?.can_upload_data),
          noticeOriginalQuery:
            typeof noticeMeta?.original_query === "string"
              ? noticeMeta.original_query
              : undefined,
          error: errorText,
          followUpSuggestions: Array.isArray(payload.follow_up_suggestions)
            ? (payload.follow_up_suggestions as string[])
            : undefined,
          elapsedMs:
            typeof payload.elapsed_ms === "number" ? payload.elapsed_ms : undefined,
          cacheHit: Boolean(payload.cache_hit),
          usage:
            payload.usage && typeof payload.usage === "object"
              ? (payload.usage as ChatMessage["usage"])
              : undefined,
        };
      });
      const lastMsg = mapped[mapped.length - 1];
      const hasRecoveredAssistant = Boolean(
        lastMsg &&
          lastMsg.role === "assistant" &&
          (lastMsg.content ||
            lastMsg.report ||
            lastMsg.results?.length ||
            lastMsg.chart ||
            lastMsg.notice ||
            lastMsg.clarification ||
            lastMsg.error)
      );
      if (force && !hasRecoveredAssistant) {
        return false;
      }
      setMessagesBySession((prev) =>
        !force && prev[sessionId] ? prev : { ...prev, [sessionId]: mapped }
      );
      return force ? hasRecoveredAssistant : true;
    } catch {
      return false;
    }
  };

  const handleSelectSession = async (sessionId: string) => {
    setActiveSavedReport(null);
    setActiveSessionId(sessionId);
    const knownSession = sessions.find((s) => s.id === sessionId);
    if (
      knownSession?.knowledge_base_id &&
      knowledgeBases.some((k) => k.id === knownSession.knowledge_base_id)
    ) {
      setSelectedKbId(knownSession.knowledge_base_id);
      saveSelectedKbId(knownSession.knowledge_base_id);
    }

    if (abortControllersRef.current[sessionId] || messagesBySession[sessionId]) {
      return;
    }

    await reloadSessionFromServer(sessionId, false);
  };

  const handleDeleteSession = async (sessionId: string) => {
    setDeletingSessionId(sessionId);
    abortControllersRef.current[sessionId]?.abort();
    delete abortControllersRef.current[sessionId];
    setStreamingSessions((prev) => {
      if (!prev[sessionId]) return prev;
      const next = { ...prev };
      delete next[sessionId];
      return next;
    });
    try {
      await deleteSession(sessionId);
      setSessions((prev) => prev.filter((s) => s.id !== sessionId));
      setMessagesBySession((prev) => {
        if (!(sessionId in prev)) return prev;
        const next = { ...prev };
        delete next[sessionId];
        return next;
      });
      setActiveSessionId((prev) => (prev === sessionId ? null : prev));
    } catch (err) {
      window.alert(err instanceof Error ? err.message : "删除会话失败");
    } finally {
      setDeletingSessionId(null);
    }
  };

  const handleSelectSavedReport = async (reportId: string) => {
    try {
      const detail = await fetchSavedReportDetail(reportId);
      setActiveSavedReport(detail);
      if (
        detail.knowledge_base_id &&
        knowledgeBases.some((k) => k.id === detail.knowledge_base_id)
      ) {
        setSelectedKbId(detail.knowledge_base_id);
        saveSelectedKbId(detail.knowledge_base_id);
      }
    } catch (err) {
      window.alert(err instanceof Error ? err.message : "加载常用报表失败");
    }
  };

  const handleDeleteSavedReport = async (reportId: string) => {
    try {
      await deleteSavedReport(reportId);
      setSavedReports((prev) => prev.filter((r) => r.id !== reportId));
      setActiveSavedReport((prev) => (prev?.id === reportId ? null : prev));
    } catch (err) {
      window.alert(err instanceof Error ? err.message : "删除常用报表失败");
    }
  };

  const patchChatMessageReport = (
    sessionId: string,
    messageId: string,
    detail: SavedReportDetail
  ) => {
    setMessagesBySession((prev) => {
      const list = prev[sessionId];
      if (!list) return prev;
      return {
        ...prev,
        [sessionId]: list.map((msg) =>
          msg.id === messageId
            ? {
                ...msg,
                report: {
                  ...detail.report,
                  knowledge_base_id: detail.knowledge_base_id,
                  saved_report_id: detail.id,
                  last_refreshed_at: detail.last_refreshed_at,
                  refresh_elapsed_ms:
                    detail.report.refresh_elapsed_ms ??
                    detail.refresh_elapsed_ms ??
                    undefined,
                },
              }
            : msg
        ),
      };
    });
    void refreshSavedReportsList();
  };

  const handleRenameSession = async (sessionId: string, title: string) => {
    try {
      await renameSession(sessionId, title);
      setSessions((prev) =>
        prev.map((s) => (s.id === sessionId ? { ...s, title } : s))
      );
    } catch (err) {
      window.alert(err instanceof Error ? err.message : "重命名失败");
    }
  };

  const handleBatchDeleteSessions = async (sessionIds: string[]) => {
    try {
      await batchDeleteSessions(sessionIds);
      const removed = new Set(sessionIds);
      for (const sid of removed) {
        abortControllersRef.current[sid]?.abort();
        delete abortControllersRef.current[sid];
      }
      setSessions((prev) => prev.filter((s) => !removed.has(s.id)));
      setMessagesBySession((prev) => {
        const next = { ...prev };
        for (const sid of removed) delete next[sid];
        return next;
      });
      if (activeSessionId && removed.has(activeSessionId)) {
        setActiveSessionId(null);
      }
    } catch (err) {
      window.alert(err instanceof Error ? err.message : "批量删除失败");
    }
  };

  const handleClearAllSessions = async () => {
    try {
      await clearAllSessions();
      for (const ctrl of Object.values(abortControllersRef.current)) {
        ctrl.abort();
      }
      abortControllersRef.current = {};
      setSessions([]);
      setMessagesBySession({});
      setStreamingSessions({});
      setActiveSessionId(null);
    } catch (err) {
      window.alert(err instanceof Error ? err.message : "清空会话失败");
    }
  };

  const enabledMcpCount = mcpServers
    .filter((s) => s.is_enabled)
    .reduce((sum, s) => {
      const allowed = new Set(s.enabled_tools);
      return sum + (selectedMcpTools[s.id] || []).filter((t) => allowed.has(t)).length;
    }, 0);

  const shareToken =
    typeof window !== "undefined"
      ? new URLSearchParams(window.location.search).get("share")
      : null;
  if (shareToken && shareToken.trim()) {
    return <SharedReportView token={shareToken.trim()} />;
  }

  if (authChecking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 text-slate-500">
        <div className="flex items-center gap-2 text-sm">
          <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
          <span>正在校验登录状态...</span>
        </div>
      </div>
    );
  }

  if (!currentUser) {
    return (
      <AuthScreen
        onAuthenticated={(user) => {
          resetUserWorkspace();
          setCurrentUser(user);
        }}
      />
    );
  }

  return (
    <div className="flex h-screen overflow-hidden bg-slate-50">
      <Sidebar
        open={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((v) => !v)}
        health={health}
        knowledgeBases={knowledgeBases}
        selectedKbId={selectedKbId}
        onSelectKb={(id) => {
          setSelectedKbId(id);
          saveSelectedKbId(id);
        }}
        savedReports={savedReports}
        activeSavedReportId={activeSavedReport?.id ?? null}
        onSelectSavedReport={(id) => void handleSelectSavedReport(id)}
        onDeleteSavedReport={(id) => void handleDeleteSavedReport(id)}
        sessions={sessions}
        activeSessionId={activeSavedReport ? null : activeSessionId}
        streamingSessions={streamingSessions}
        onNewChat={() => {
          setActiveSavedReport(null);
          setActiveSessionId(null);
        }}
        onSelectSession={(id) => void handleSelectSession(id)}
        onDeleteSession={(id) => void handleDeleteSession(id)}
        onRenameSession={handleRenameSession}
        onBatchDeleteSessions={handleBatchDeleteSessions}
        onClearAllSessions={handleClearAllSessions}
        deletingSessionId={deletingSessionId}
        onOpenDataHub={() => {
          setDataHubInitialTab("knowledge-bases");
          setDataHubOpen(true);
        }}
        onOpenDrafts={() => {
          setDataHubInitialTab("drafts");
          setDataHubOpen(true);
        }}
        pendingDraftCount={pendingDraftCount}
        onOpenMcp={() => setMcpOpen(true)}
        enabledMcpCount={enabledMcpCount}
        currentUser={currentUser}
        onOpenAdmin={currentUser.role === "admin" ? () => setAdminOpen(true) : undefined}
        onOpenChangePassword={() => setPwdModalOpen(true)}
        onLogout={handleLogout}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-2.5 lg:hidden">
          <button
            type="button"
            onClick={() => setSidebarOpen(true)}
            className="relative rounded-lg p-1.5 text-slate-600 hover:bg-slate-100"
            aria-label="打开侧边栏"
          >
            <Menu className="h-5 w-5" />
            {pendingDraftCount > 0 && (
              <span className="absolute -top-0.5 -right-0.5 inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-rose-500 px-1 text-[10px] font-bold leading-none text-white ring-2 ring-white">
                {pendingDraftCount}
              </span>
            )}
          </button>
          <span className="text-sm font-semibold text-slate-900">MetricPilot</span>
          {pendingDraftCount > 0 ? (
            <button
              type="button"
              onClick={() => {
                setDataHubInitialTab("drafts");
                setDataHubOpen(true);
              }}
              className="rounded-full bg-rose-500 px-2 py-0.5 text-[10px] font-bold text-white transition hover:bg-rose-600"
            >
              待审核 {pendingDraftCount}
            </button>
          ) : (
            <div className="w-8" />
          )}
        </header>

        <main className="flex-1 overflow-y-auto px-4 py-6">
          {activeSavedReport ? (
            <div className="mx-auto max-w-6xl space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-indigo-200/80 bg-indigo-50/70 px-4 py-2.5">
                <div className="flex items-center gap-2 text-xs font-medium text-indigo-800">
                  <BookmarkCheck className="h-4 w-4 text-indigo-600" />
                  <span>我的常用报表</span>
                  <span className="text-indigo-300">·</span>
                  <span>
                    {activeSavedReport.report.kb_name ||
                      activeSavedReport.knowledge_base_id}
                  </span>
                  {activeSavedReport.last_refreshed_at && (
                    <>
                      <span className="text-indigo-300">·</span>
                      <span className="text-indigo-600">
                        最近刷新{" "}
                        {new Date(activeSavedReport.last_refreshed_at).toLocaleString()}
                      </span>
                    </>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => setActiveSavedReport(null)}
                  className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-white px-2.5 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-50"
                >
                  <ArrowLeft className="h-3.5 w-3.5" />
                  <span>返回对话</span>
                </button>
              </div>
              <ReportDashboard
                report={{
                  ...activeSavedReport.report,
                  knowledge_base_id: activeSavedReport.knowledge_base_id,
                  saved_report_id: activeSavedReport.id,
                  last_refreshed_at: activeSavedReport.last_refreshed_at,
                }}
                isBusy={false}
                knowledgeBaseId={activeSavedReport.knowledge_base_id}
                onSaved={(detail) => {
                  setActiveSavedReport(detail);
                  void refreshSavedReportsList();
                }}
                onRefreshed={(detail) => {
                  setActiveSavedReport(detail);
                  void refreshSavedReportsList();
                }}
                onFollowUp={(prompt) => {
                  setActiveSavedReport(null);
                  setActiveSessionId(null);
                  void runTurn({ displayUserText: prompt, query: prompt });
                }}
              />
            </div>
          ) : messages.length === 0 ? (
            <EmptyState
              activeKb={activeKb}
              onSelectPrompt={(prompt, mode) =>
                void runTurn({
                  displayUserText:
                    prompt ||
                    (mode === "autonomous"
                      ? `对「${activeKb?.name || selectedKbId}」进行 AI 自主经营体检与深度诊断`
                      : ""),
                  query: prompt,
                  mode,
                })
              }
            />
          ) : (
            <div
              className={`mx-auto space-y-6 ${
                messages.some((m) => m.report) ? "max-w-6xl" : "max-w-4xl"
              }`}
            >
              {messages.map((msg, idx) => {
                let prevUserQuery = "";
                for (let j = idx - 1; j >= 0; j -= 1) {
                  if (messages[j].role === "user" && messages[j].content) {
                    prevUserQuery = messages[j].content;
                    break;
                  }
                }
                return (
                <MessageItem
                  key={msg.id}
                  message={msg}
                  isBusy={streaming}
                  knowledgeBaseId={selectedKbId}
                  sessionId={activeSessionId}
                  userQuery={prevUserQuery}
                  onConfirmClarification={handleConfirmClarification}
                  onFollowUp={(prompt) =>
                    void runTurn({ displayUserText: prompt, query: prompt })
                  }
                  onRecoverSession={(sid) => reloadSessionFromServer(sid, true)}
                  onSwitchKbAndRetry={(kbId, prompt) => {
                    setSelectedKbId(kbId);
                    saveSelectedKbId(kbId);
                    void runTurn({
                      displayUserText: prompt,
                      query: prompt,
                      knowledgeBaseId: kbId,
                    });
                  }}
                  onOpenDataHub={(tab) => {
                    setDataHubInitialTab(tab ?? "upload");
                    setDataHubOpen(true);
                  }}
                  onReportSaved={
                    activeSessionId
                      ? (messageId, detail) =>
                          patchChatMessageReport(activeSessionId, messageId, detail)
                      : undefined
                  }
                  onReportRefreshed={
                    activeSessionId
                      ? (messageId, detail) =>
                          patchChatMessageReport(activeSessionId, messageId, detail)
                      : undefined
                  }
                />
                );
              })}
              <div ref={bottomRef} />
            </div>
          )}
        </main>

        <Composer
          kbName={activeKb?.name || selectedKbId}
          enabledMcpCount={enabledMcpCount}
          streaming={streaming}
          reportMode={reportMode}
          bypassCache={bypassCache}
          onToggleReportMode={() => setReportMode((v) => !v)}
          onToggleBypassCache={() => setBypassCache((v) => !v)}
          onRunAutonomous={(focusQuery) =>
            void runTurn({
              displayUserText:
                focusQuery ||
                `对「${activeKb?.name || selectedKbId}」进行 AI 自主经营体检与深度诊断`,
              query: focusQuery,
              mode: "autonomous",
            })
          }
          onSend={(q) => void runTurn({ displayUserText: q, query: q })}
          onStop={() => {
            if (activeSessionId) {
              abortControllersRef.current[activeSessionId]?.abort();
            }
          }}
        />
      </div>

      <Suspense fallback={null}>
        {dataHubOpen && (
          <DataHubModal
            open={dataHubOpen}
            initialTab={dataHubInitialTab}
            isAdmin={currentUser.role === "admin"}
            onClose={() => setDataHubOpen(false)}
            knowledgeBases={knowledgeBases}
            onRefreshKbs={refreshKbs}
            onDraftCountChange={setPendingDraftCount}
          />
        )}

        {currentUser.role === "admin" && adminOpen && (
          <AdminModal
            open={adminOpen}
            onClose={() => setAdminOpen(false)}
            currentUser={currentUser}
            knowledgeBases={knowledgeBases}
            onRefreshKbs={() => refreshKbs()}
            mcpServers={mcpServers}
            onRefreshMcpServers={refreshMcpServers}
          />
        )}

        {mcpOpen && (
          <McpSettingsModal
            open={mcpOpen}
            onClose={() => setMcpOpen(false)}
            isAdmin={currentUser.role === "admin"}
            servers={mcpServers}
            selectedToolsByServer={selectedMcpTools}
            onChangeSelectedTools={(next) => {
              setSelectedMcpTools(next);
              if (currentUser?.id) {
                saveSelectedMcpTools(currentUser.id, next);
              }
            }}
            onRefresh={refreshMcpServers}
          />
        )}

        {pwdModalOpen && (
          <ChangePasswordModal
            open={pwdModalOpen}
            onClose={() => setPwdModalOpen(false)}
          />
        )}
      </Suspense>
    </div>
  );
}
