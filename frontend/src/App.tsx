import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { ArrowLeft, BookmarkCheck, Download, FileText, Loader2, Share2 } from "lucide-react";
import { AuthScreen } from "./components/AuthScreen";
import { CommandPaletteModal } from "./components/CommandPaletteModal";
import { Composer } from "./components/Composer";
import { EmptyState } from "./components/EmptyState";
import { MessageItem } from "./components/MessageItem";
import { MobileHeader } from "./components/MobileHeader";
import { PinToDashboardModal, type PinCardDraft } from "./components/PinToDashboardModal";
import { ReportDashboard } from "./components/ReportDashboard";
import { SharedReportView } from "./components/SharedReportView";
import { SharedSessionView } from "./components/SharedSessionView";
import { Sidebar } from "./components/Sidebar";
import { applyUiTheme, loadUiTheme, type UiTheme } from "./lib/uiTheme";
import type { HubTab } from "./components/data-hub/DataHubModal";
import { applyChatSseEvent, finalizeSteps } from "./hooks/useChatStream";
import {
  batchDeleteSessions,
  clearAllSessions,
  deleteSavedReport,
  deleteSession,
  exportSessionFile,
  fetchCurrentUser,
  fetchDrafts,
  fetchHealth,
  fetchKbCatalog,
  fetchKnowledgeBases,
  fetchMcpServers,
  fetchMetricAlertsSummary,
  fetchSavedReportDetail,
  fetchSavedReports,
  fetchSessionDetail,
  fetchSessions,
  logoutAccount,
  refreshAuthToken,
  renameSession,
  routeKnowledgeBase,
  streamChat,
} from "./lib/api";
import { setDynamicColumnLabels } from "./lib/labels";
import { mapSessionDetailToMessages } from "./lib/sessionMapper";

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
const MetricCatalogModal = lazy(() =>
  import("./components/MetricCatalogModal").then((m) => ({
    default: m.MetricCatalogModal,
  }))
);
const MetricAlertsModal = lazy(() =>
  import("./components/MetricAlertsModal").then((m) => ({
    default: m.MetricAlertsModal,
  }))
);
const SqlWorkbenchModal = lazy(() =>
  import("./components/SqlWorkbenchModal").then((m) => ({
    default: m.SqlWorkbenchModal,
  }))
);
const UserPreferencesModal = lazy(() =>
  import("./components/UserPreferencesModal").then((m) => ({
    default: m.UserPreferencesModal,
  }))
);
const ApiKeysAndChatOpsModal = lazy(() =>
  import("./components/ApiKeysAndChatOpsModal").then((m) => ({
    default: m.ApiKeysAndChatOpsModal,
  }))
);
const SessionShareModal = lazy(() =>
  import("./components/SessionShareModal").then((m) => ({
    default: m.SessionShareModal,
  }))
);
import type { MetricAlertPrefill } from "./components/MetricCatalogModal";
import {
  AUTH_UNAUTHORIZED_EVENT,
  TOKEN_KEY,
  clearAuthToken,
  getAuthToken,
  getTokenRefreshDelayMs,
  setAuthToken,
} from "./lib/auth";
import {
  loadAutoRouteKb,
  loadSelectedKbId,
  loadSelectedMcpTools,
  saveAutoRouteKb,
  saveSelectedKbId,
  saveSelectedMcpTools,
} from "./lib/storage";
import type {
  ChatMessage,
  HealthStatus,
  KnowledgeBaseCatalog,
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

export default function App() {
  const [currentUser, setCurrentUser] = useState<UserProfile | null>(null);
  const [authChecking, setAuthChecking] = useState(true);
  const [adminOpen, setAdminOpen] = useState(false);
  const [pwdModalOpen, setPwdModalOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () =>
      typeof window !== "undefined" &&
      window.innerWidth >= 1024 &&
      window.innerWidth < 1280
  );
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBaseSummary[]>([]);
  const [selectedKbId, setSelectedKbId] = useState<string>(loadSelectedKbId);
  const [activeKbCatalog, setActiveKbCatalog] = useState<KnowledgeBaseCatalog | null>(null);
  const [composerDraft, setComposerDraft] = useState<{ text: string; seq: number } | null>(null);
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
  const [autoRouteKb, setAutoRouteKb] = useState<boolean>(() => loadAutoRouteKb());
  const [autoRouteBanner, setAutoRouteBanner] = useState<string>("");
  const [savedReports, setSavedReports] = useState<SavedReportSummary[]>([]);
  const [activeSavedReport, setActiveSavedReport] = useState<SavedReportDetail | null>(null);
  const [uiTheme, setUiTheme] = useState<UiTheme>(() => loadUiTheme());
  const [cmdPaletteOpen, setCmdPaletteOpen] = useState(false);
  const [pinDraft, setPinDraft] = useState<PinCardDraft | null>(null);
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [catalogTarget, setCatalogTarget] = useState<{
    kbId?: string;
    tab: "metrics" | "tables";
    tableName?: string | null;
  }>({ tab: "metrics" });
  const [adminTarget, setAdminTarget] = useState<{
    tab?: "users" | "observability";
    subTab?: "metrics" | "traces";
    traceId?: string | null;
  }>({});
  const [alertsOpen, setAlertsOpen] = useState(false);
  const [alertPrefill, setAlertPrefill] = useState<MetricAlertPrefill | null>(null);
  const [unreadAlertCount, setUnreadAlertCount] = useState(0);
  const [sqlWorkbenchOpen, setSqlWorkbenchOpen] = useState(false);
  const [prefsOpen, setPrefsOpen] = useState(false);
  const [apiKeysOpen, setApiKeysOpen] = useState(false);
  const [sessionShareOpen, setSessionShareOpen] = useState(false);
  const [exportingSession, setExportingSession] = useState(false);

  const refreshAlertSummary = async () => {
    const res = await fetchMetricAlertsSummary();
    setUnreadAlertCount(res.unread_triggered || 0);
  };

  useEffect(() => {
    if (!currentUser) {
      setUnreadAlertCount(0);
      return;
    }
    void refreshAlertSummary();
  }, [currentUser?.id]);

  useEffect(() => {
    applyUiTheme(uiTheme);
  }, [uiTheme]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdPaletteOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const handleToggleUiTheme = () => {
    setUiTheme((prev) => (prev === "dark" ? "light" : "dark"));
  };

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
    setActiveKbCatalog(null);
    setComposerDraft(null);
    setDynamicColumnLabels({});
  };

  const handleLogout = () => {
    void logoutAccount().catch(() => undefined);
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

  useEffect(() => {
    if (!currentUser) return;
    const MAX_TIMEOUT_MS = 2_147_483_000;
    const RETRY_DELAY_MS = 60_000;
    let cancelled = false;
    let timerId: number | null = null;

    const clearTimer = () => {
      if (timerId !== null) {
        window.clearTimeout(timerId);
        timerId = null;
      }
    };

    const runRefresh = async () => {
      clearTimer();
      const res = await refreshAuthToken();
      if (cancelled) return;
      if (res?.access_token) {
        if (res.user) {
          setCurrentUser(res.user);
        }
        scheduleNext();
        return;
      }
      if (getAuthToken()) {
        timerId = window.setTimeout(() => {
          if (!cancelled) void runRefresh();
        }, RETRY_DELAY_MS);
      }
    };

    const scheduleNext = () => {
      clearTimer();
      const delay = getTokenRefreshDelayMs(getAuthToken());
      if (delay === null) return;
      if (delay === 0) {
        void runRefresh();
        return;
      }
      timerId = window.setTimeout(() => {
        if (!cancelled) scheduleNext();
      }, Math.min(delay, MAX_TIMEOUT_MS));
    };

    const onWake = () => {
      if (document.visibilityState !== "visible") return;
      if (getTokenRefreshDelayMs(getAuthToken()) === 0) {
        void runRefresh();
      }
    };

    const onStorage = (e: StorageEvent) => {
      if (e.key === TOKEN_KEY && e.newValue) {
        scheduleNext();
      }
    };

    scheduleNext();
    document.addEventListener("visibilitychange", onWake);
    window.addEventListener("focus", onWake);
    window.addEventListener("storage", onStorage);

    return () => {
      cancelled = true;
      clearTimer();
      document.removeEventListener("visibilitychange", onWake);
      window.removeEventListener("focus", onWake);
      window.removeEventListener("storage", onStorage);
    };
  }, [currentUser?.id]);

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
      setActiveKbCatalog(null);
      return;
    }
    let alive = true;
    fetchKbCatalog(selectedKbId)
      .then((catalog) => {
        if (alive) {
          setDynamicColumnLabels(catalog.column_labels || {});
          setActiveKbCatalog(catalog);
        }
      })
      .catch(() => {
        if (alive) {
          setDynamicColumnLabels({});
          setActiveKbCatalog(null);
        }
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
    forceNewSession?: boolean;
    bypassCacheOverride?: boolean;
  }) => {
    const targetSessionId = params.forceNewSession
      ? makeSessionId()
      : (params.sessionId ?? activeSessionId ?? makeSessionId());
    let targetKbId = params.knowledgeBaseId ?? selectedKbId;
    if (
      autoRouteKb &&
      !params.knowledgeBaseId &&
      !params.resumeInput &&
      params.query.trim() &&
      knowledgeBases.length > 1
    ) {
      try {
        const routed = await routeKnowledgeBase(params.query.trim(), targetKbId);
        if (routed.switched && routed.confidence >= 0.35 && routed.recommended_kb_id) {
          targetKbId = routed.recommended_kb_id;
          setSelectedKbId(routed.recommended_kb_id);
          saveSelectedKbId(routed.recommended_kb_id);
          setAutoRouteBanner(
            `已自动切换至「${routed.recommended_kb_name}」（匹配：${routed.reason}）`
          );
          window.setTimeout(() => setAutoRouteBanner(""), 4500);
        }
      } catch {
        // fallback gracefully to currently selected KB
      }
    }
    if (streamingSessions[targetSessionId] || !targetKbId) return;
    setActiveSavedReport(null);

    if (params.forceNewSession || (!params.sessionId && !activeSessionId)) {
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
      updateAssistant((msg) => applyChatSseEvent(msg, evt, targetSessionId));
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
          bypass_cache: params.bypassCacheOverride ?? bypassCache,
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
      const mapped = mapSessionDetailToMessages(detail, sessionId);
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
  const sessionShareToken =
    typeof window !== "undefined"
      ? new URLSearchParams(window.location.search).get("session_share")
      : null;
  if (sessionShareToken && sessionShareToken.trim()) {
    return <SharedSessionView token={sessionShareToken.trim()} />;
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
        onOpenMetricCatalog={() => {
          setCatalogTarget({ kbId: selectedKbId, tab: "metrics", tableName: null });
          setCatalogOpen(true);
        }}
        onOpenMetricAlerts={() => {
          setAlertPrefill(null);
          setAlertsOpen(true);
        }}
        onOpenSqlWorkbench={() => setSqlWorkbenchOpen(true)}
        onOpenPreferences={() => setPrefsOpen(true)}
        onOpenApiKeys={() => setApiKeysOpen(true)}
        unreadAlertCount={unreadAlertCount}
        currentUser={currentUser}
        onOpenAdmin={
          currentUser.role === "admin"
            ? () => {
                setAdminTarget({});
                setAdminOpen(true);
              }
            : undefined
        }
        onOpenChangePassword={() => setPwdModalOpen(true)}
        onLogout={handleLogout}
        uiTheme={uiTheme}
        onToggleTheme={handleToggleUiTheme}
        onOpenCommandPalette={() => setCmdPaletteOpen(true)}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <MobileHeader
          activeKbName={activeKb?.name}
          pendingDraftCount={pendingDraftCount}
          unreadAlertCount={unreadAlertCount}
          uiTheme={uiTheme}
          onOpenSidebar={() => setSidebarOpen(true)}
          onOpenDrafts={() => {
            setDataHubInitialTab("drafts");
            setDataHubOpen(true);
          }}
          onOpenCommandPalette={() => setCmdPaletteOpen(true)}
          onOpenAlerts={() => {
            setAlertPrefill(null);
            setAlertsOpen(true);
          }}
          onToggleTheme={handleToggleUiTheme}
        />

        {autoRouteBanner && (
          <div className="border-b border-sky-200 bg-sky-50 px-4 py-1.5 text-center text-[11px] font-medium text-sky-800">
            {autoRouteBanner}
          </div>
        )}

        <main className="flex-1 overflow-y-auto px-3 py-4 sm:px-4 sm:py-6">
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
              {activeSessionId && !streaming && (
                <div className="print:hidden flex flex-wrap items-center justify-end gap-1.5">
                  <button
                    type="button"
                    disabled={exportingSession}
                    onClick={async () => {
                      const title =
                        sessions.find((s) => s.id === activeSessionId)?.title || "analysis-review";
                      setExportingSession(true);
                      try {
                        await exportSessionFile(activeSessionId, "markdown", title, true);
                      } catch (err) {
                        window.alert(err instanceof Error ? err.message : "导出失败");
                      } finally {
                        setExportingSession(false);
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-600 hover:border-indigo-300 hover:text-indigo-700 disabled:opacity-50"
                  >
                    <FileText className="h-3 w-3" />
                    导出 Markdown
                  </button>
                  <button
                    type="button"
                    disabled={exportingSession}
                    onClick={async () => {
                      const title =
                        sessions.find((s) => s.id === activeSessionId)?.title || "analysis-review";
                      setExportingSession(true);
                      try {
                        await exportSessionFile(activeSessionId, "docx", title, true);
                      } catch (err) {
                        window.alert(err instanceof Error ? err.message : "导出失败");
                      } finally {
                        setExportingSession(false);
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-600 hover:border-indigo-300 hover:text-indigo-700 disabled:opacity-50"
                  >
                    <Download className="h-3 w-3" />
                    导出 Word
                  </button>
                  <button
                    type="button"
                    onClick={() => setSessionShareOpen(true)}
                    className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50/70 px-2.5 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100"
                  >
                    <Share2 className="h-3 w-3" />
                    分享对话
                  </button>
                </div>
              )}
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
                  onEditUserQuery={(q) =>
                    setComposerDraft({ text: q, seq: Date.now() })
                  }
                  onRegenerate={(q) =>
                    void runTurn({
                      displayUserText: q,
                      query: q,
                      bypassCacheOverride: true,
                    })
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
                  onPinCard={(draft) => setPinDraft(draft)}
                  onInspectLineageKb={(kbId) => {
                    setCatalogTarget({ kbId, tab: "metrics", tableName: null });
                    setCatalogOpen(true);
                  }}
                  onInspectLineageTable={(kbId, tableName) => {
                    setCatalogTarget({ kbId, tab: "tables", tableName });
                    setCatalogOpen(true);
                  }}
                  onInspectTrace={
                    currentUser.role === "admin"
                      ? (traceId) => {
                          setAdminTarget({
                            tab: "observability",
                            subTab: "traces",
                            traceId,
                          });
                          setAdminOpen(true);
                        }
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
          kbId={selectedKbId}
          kbName={activeKb?.name || selectedKbId}
          userId={currentUser.id}
          catalog={activeKbCatalog}
          draftPrompt={composerDraft}
          enabledMcpCount={enabledMcpCount}
          streaming={streaming}
          reportMode={reportMode}
          bypassCache={bypassCache}
          autoRouteKb={autoRouteKb}
          onToggleReportMode={() => setReportMode((v) => !v)}
          onToggleBypassCache={() => setBypassCache((v) => !v)}
          onToggleAutoRouteKb={() =>
            setAutoRouteKb((prev) => {
              const next = !prev;
              saveAutoRouteKb(next);
              return next;
            })
          }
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
            onClose={() => {
              setAdminOpen(false);
              setAdminTarget({});
            }}
            currentUser={currentUser}
            knowledgeBases={knowledgeBases}
            onRefreshKbs={() => refreshKbs()}
            mcpServers={mcpServers}
            onRefreshMcpServers={refreshMcpServers}
            initialTab={adminTarget.tab}
            initialObservabilitySubTab={adminTarget.subTab}
            initialTraceId={adminTarget.traceId}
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

        {catalogOpen && (
          <MetricCatalogModal
            open={catalogOpen}
            knowledgeBases={knowledgeBases}
            initialKbId={catalogTarget.kbId || selectedKbId}
            initialTab={catalogTarget.tab}
            initialTableName={catalogTarget.tableName}
            onClose={() => {
              setCatalogOpen(false);
              setCatalogTarget({ tab: "metrics" });
            }}
            onAskMetric={(kbId, prompt) => {
              const shouldStartNew =
                Boolean(activeSavedReport) || (Boolean(activeSessionId) && kbId !== selectedKbId);
              setSelectedKbId(kbId);
              saveSelectedKbId(kbId);
              setActiveSavedReport(null);
              void runTurn({
                displayUserText: prompt,
                query: prompt,
                knowledgeBaseId: kbId,
                forceNewSession: shouldStartNew,
              });
            }}
            onCreateAlert={(prefill) => {
              setCatalogOpen(false);
              setAlertPrefill(prefill);
              setAlertsOpen(true);
            }}
          />
        )}

        {alertsOpen && (
          <MetricAlertsModal
            open={alertsOpen}
            knowledgeBases={knowledgeBases}
            initialKbId={selectedKbId}
            initialDraft={alertPrefill}
            onClose={() => {
              setAlertsOpen(false);
              setAlertPrefill(null);
              void refreshAlertSummary();
            }}
            onChanged={() => void refreshAlertSummary()}
          />
        )}

        {sqlWorkbenchOpen && (
          <SqlWorkbenchModal
            open={sqlWorkbenchOpen}
            userId={currentUser.id}
            knowledgeBases={knowledgeBases}
            initialKbId={selectedKbId}
            onClose={() => setSqlWorkbenchOpen(false)}
            onPinCard={(draft) => setPinDraft(draft)}
          />
        )}

        {prefsOpen && (
          <UserPreferencesModal
            open={prefsOpen}
            onClose={() => setPrefsOpen(false)}
          />
        )}

        {apiKeysOpen && (
          <ApiKeysAndChatOpsModal
            open={apiKeysOpen}
            knowledgeBases={knowledgeBases}
            initialKbId={selectedKbId}
            onClose={() => setApiKeysOpen(false)}
          />
        )}

        {sessionShareOpen && activeSessionId && (
          <SessionShareModal
            open={sessionShareOpen}
            sessionId={activeSessionId}
            sessionTitle={sessions.find((s) => s.id === activeSessionId)?.title || "分析复盘对话"}
            onClose={() => setSessionShareOpen(false)}
          />
        )}
      </Suspense>

      <PinToDashboardModal
        open={Boolean(pinDraft)}
        draft={pinDraft}
        savedReports={savedReports}
        onClose={() => setPinDraft(null)}
        onPinned={(detail, openNow) => {
          void refreshSavedReportsList();
          if (openNow) {
            setActiveSavedReport(detail);
          }
        }}
      />

      <CommandPaletteModal
        open={cmdPaletteOpen}
        onClose={() => setCmdPaletteOpen(false)}
        sessions={sessions}
        savedReports={savedReports}
        knowledgeBases={knowledgeBases}
        uiTheme={uiTheme}
        isAdmin={currentUser.role === "admin"}
        onNewChat={() => {
          setActiveSavedReport(null);
          setActiveSessionId(null);
        }}
        onSelectSession={(id) => void handleSelectSession(id)}
        onSelectSavedReport={(id) => void handleSelectSavedReport(id)}
        onSelectKb={(id) => {
          setSelectedKbId(id);
          saveSelectedKbId(id);
        }}
        onToggleReportMode={() => setReportMode((v) => !v)}
        onOpenDataHub={() => {
          setDataHubInitialTab("knowledge-bases");
          setDataHubOpen(true);
        }}
        onOpenMetricCatalog={() => setCatalogOpen(true)}
        onOpenMetricAlerts={() => {
          setAlertPrefill(null);
          setAlertsOpen(true);
        }}
        onOpenSqlWorkbench={() => setSqlWorkbenchOpen(true)}
        onOpenPreferences={() => setPrefsOpen(true)}
        onOpenApiKeys={() => setApiKeysOpen(true)}
        onToggleTheme={handleToggleUiTheme}
        onOpenAdmin={currentUser.role === "admin" ? () => setAdminOpen(true) : undefined}
      />
    </div>
  );
}
