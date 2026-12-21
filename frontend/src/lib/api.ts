import type {
  AdminOverview,
  AdminUserSummary,
  AuditLogResponse,
  AuthResponse,
  DataSourceSummary,
  DraftDetail,
  DraftSummary,
  ExternalDbForm,
  HealthStatus,
  IngestionJob,
  KnowledgeBaseCatalog,
  KnowledgeBaseEditorDetail,
  KnowledgeBaseSummary,
  McpServerConfig,
  McpServerSummary,
  McpToolDef,
  ReportPayload,
  SavedReportDetail,
  SavedReportSummary,
  SessionDetail,
  SessionSummary,
  SseEvent,
  UserProfile,
} from "../types/api";
import { getAuthToken, notifyUnauthorized } from "./auth";

function buildHeaders(extra?: HeadersInit): Headers {
  const headers = new Headers(extra);
  const token = getAuthToken();
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  return headers;
}

async function jsonRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    ...init,
    headers: buildHeaders(init?.headers),
  });
  if (!resp.ok) {
    if (
      resp.status === 401 &&
      !url.startsWith("/api/auth/login") &&
      !url.startsWith("/api/auth/register")
    ) {
      notifyUnauthorized();
    }
    let detail = `请求失败 (${resp.status})`;
    try {
      const err = (await resp.json()) as { detail?: string };
      if (err.detail) detail = err.detail;
    } catch {
      // ignore non-json errors
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export function loginUser(username: string, password: string): Promise<AuthResponse> {
  return jsonRequest<AuthResponse>("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
}

export function registerUser(
  username: string,
  password: string,
  displayName?: string
): Promise<AuthResponse> {
  return jsonRequest<AuthResponse>("/api/auth/register", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password, display_name: displayName || "" }),
  });
}

export function fetchCurrentUser(): Promise<UserProfile> {
  return jsonRequest<UserProfile>("/api/auth/me");
}

export function changeOwnPassword(
  oldPassword: string,
  newPassword: string
): Promise<{ status: string; access_token?: string }> {
  return jsonRequest("/api/auth/password", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
  });
}

export function updateKbVisibility(
  kbId: string,
  visibility: "public" | "private"
): Promise<{ id: string; visibility: "public" | "private" }> {
  return jsonRequest(`/api/knowledge-bases/${encodeURIComponent(kbId)}/visibility`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ visibility }),
  });
}

export function fetchAdminOverview(): Promise<AdminOverview> {
  return jsonRequest<AdminOverview>("/api/admin/overview");
}

export function fetchAdminAuditLogs(params?: {
  limit?: number;
  status?: string;
  keyword?: string;
}): Promise<AuditLogResponse> {
  const qs = new URLSearchParams();
  if (params?.limit) qs.set("limit", String(params.limit));
  if (params?.status) qs.set("status", params.status);
  if (params?.keyword?.trim()) qs.set("keyword", params.keyword.trim());
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return jsonRequest<AuditLogResponse>(`/api/admin/audit-logs${suffix}`);
}

export function fetchAdminUsers(): Promise<AdminUserSummary[]> {
  return jsonRequest<AdminUserSummary[]>("/api/admin/users");
}

export function adminCreateUser(payload: {
  username: string;
  password: string;
  display_name: string;
  role: "admin" | "user";
}): Promise<AdminUserSummary> {
  return jsonRequest<AdminUserSummary>("/api/admin/users", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function adminUpdateUser(
  userId: string,
  payload: { display_name?: string; role?: "admin" | "user"; is_active?: boolean }
): Promise<UserProfile> {
  return jsonRequest<UserProfile>(`/api/admin/users/${encodeURIComponent(userId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function adminResetUserPassword(
  userId: string,
  newPassword: string
): Promise<{ status: string }> {
  return jsonRequest(`/api/admin/users/${encodeURIComponent(userId)}/reset-password`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ new_password: newPassword }),
  });
}

export function fetchHealth(): Promise<HealthStatus> {
  return jsonRequest<HealthStatus>("/api/health");
}

export function fetchKnowledgeBases(): Promise<KnowledgeBaseSummary[]> {
  return jsonRequest<KnowledgeBaseSummary[]>("/api/knowledge-bases");
}

export function fetchKbCatalog(kbId: string): Promise<KnowledgeBaseCatalog> {
  return jsonRequest<KnowledgeBaseCatalog>(`/api/knowledge-bases/${encodeURIComponent(kbId)}/catalog`);
}

export function renameKnowledgeBase(kbId: string, name: string): Promise<{ id: string; name: string }> {
  return jsonRequest(`/api/knowledge-bases/${encodeURIComponent(kbId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
}

export function deleteKnowledgeBase(kbId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/knowledge-bases/${encodeURIComponent(kbId)}`, {
    method: "DELETE",
  });
}

export function fetchKbEditor(kbId: string): Promise<KnowledgeBaseEditorDetail> {
  return jsonRequest<KnowledgeBaseEditorDetail>(
    `/api/knowledge-bases/${encodeURIComponent(kbId)}/editor`
  );
}

export function updateKbEditor(
  kbId: string,
  payload: Pick<
    DraftDetail,
    | "publish_mode"
    | "knowledge_base_id"
    | "knowledge_base_name"
    | "knowledge_base_description"
    | "tables"
    | "metrics"
    | "suggested_joins"
  >
): Promise<{ knowledge_base_id: string; knowledge_base_name: string }> {
  return jsonRequest(`/api/knowledge-bases/${encodeURIComponent(kbId)}/editor`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function fetchSessions(): Promise<SessionSummary[]> {
  return jsonRequest<SessionSummary[]>("/api/sessions");
}

export function fetchSessionDetail(sessionId: string): Promise<SessionDetail> {
  return jsonRequest<SessionDetail>(`/api/sessions/${encodeURIComponent(sessionId)}`);
}

export function deleteSession(sessionId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
}

export function renameSession(
  sessionId: string,
  title: string
): Promise<{ id: string; title: string }> {
  return jsonRequest(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
}

export function batchDeleteSessions(
  sessionIds: string[]
): Promise<{ status: string; deleted_count: number }> {
  return jsonRequest("/api/sessions/batch-delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_ids: sessionIds }),
  });
}

export function clearAllSessions(): Promise<{ status: string; deleted_count: number }> {
  return jsonRequest("/api/sessions", {
    method: "DELETE",
  });
}

export async function streamChat(
  body: {
    query: string;
    knowledge_base_id: string;
    session_id?: string | null;
    resume_input?: string | null;
    mode?: "auto" | "report" | "autonomous";
    mcp_server?: McpServerConfig | null;
    mcp_server_ids?: string[];
    mcp_tool_overrides?: Record<string, string[]>;
  },
  onEvent: (evt: SseEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const resp = await fetch("/api/chat", {
    method: "POST",
    headers: buildHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok || !resp.body) {
    if (resp.status === 401) {
      notifyUnauthorized();
    }
    throw new Error(`问数接口请求失败 (${resp.status})`);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let sepIdx = buffer.indexOf("\n\n");
    while (sepIdx !== -1) {
      const frame = buffer.slice(0, sepIdx);
      buffer = buffer.slice(sepIdx + 2);
      for (const line of frame.split("\n")) {
        const trimmed = line.trim();
        if (!trimmed.startsWith("data:")) continue;
        const jsonStr = trimmed.slice(5).trim();
        if (!jsonStr) continue;
        try {
          onEvent(JSON.parse(jsonStr) as SseEvent);
        } catch {
          // skip malformed frames
        }
      }
      sepIdx = buffer.indexOf("\n\n");
    }
  }
}

export async function discoverMcpTools(
  url: string,
  token?: string | null
): Promise<McpToolDef[]> {
  const res = await jsonRequest<{ tools: McpToolDef[] }>("/api/mcp/tools", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url, token: token || null }),
  });
  return res.tools;
}

export function fetchMcpServers(): Promise<McpServerSummary[]> {
  return jsonRequest<McpServerSummary[]>("/api/mcp/servers");
}

export function createMcpServer(payload: {
  name: string;
  description?: string;
  url: string;
  token?: string | null;
  discovered_tools?: McpToolDef[];
  enabled_tools?: string[];
  is_enabled?: boolean;
  visibility?: "public" | "private";
}): Promise<McpServerSummary> {
  return jsonRequest<McpServerSummary>("/api/mcp/servers", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function updateMcpServer(
  serverId: string,
  payload: {
    name?: string;
    description?: string;
    url?: string;
    token?: string | null;
    clear_token?: boolean;
    discovered_tools?: McpToolDef[];
    enabled_tools?: string[];
    is_enabled?: boolean;
    visibility?: "public" | "private";
  }
): Promise<McpServerSummary> {
  return jsonRequest<McpServerSummary>(
    `/api/mcp/servers/${encodeURIComponent(serverId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export function discoverSavedMcpServer(serverId: string): Promise<McpServerSummary> {
  return jsonRequest<McpServerSummary>(
    `/api/mcp/servers/${encodeURIComponent(serverId)}/discover`,
    { method: "POST" }
  );
}

export function deleteMcpServer(serverId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/mcp/servers/${encodeURIComponent(serverId)}`, {
    method: "DELETE",
  });
}

export function uploadDataFile(
  file: File,
  kbName?: string,
  kbId?: string
): Promise<IngestionJob> {
  const form = new FormData();
  form.append("file", file);
  if (kbId && kbId.trim()) {
    form.append("knowledge_base_id", kbId.trim());
  }
  if (kbName && kbName.trim()) {
    form.append("knowledge_base_name", kbName.trim());
  }
  return jsonRequest<IngestionJob>("/api/ingestion/upload", {
    method: "POST",
    body: form,
  });
}

export function fetchJobs(): Promise<IngestionJob[]> {
  return jsonRequest<IngestionJob[]>("/api/ingestion/jobs");
}

export function retryJob(jobId: string): Promise<IngestionJob> {
  return jsonRequest<IngestionJob>(`/api/ingestion/jobs/${encodeURIComponent(jobId)}/retry`, {
    method: "POST",
  });
}

export function deleteJob(jobId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/ingestion/jobs/${encodeURIComponent(jobId)}`, {
    method: "DELETE",
  });
}

export function clearJobs(): Promise<{ status: string; deleted_count: number }> {
  return jsonRequest("/api/ingestion/jobs", {
    method: "DELETE",
  });
}

export function fetchDrafts(): Promise<DraftSummary[]> {
  return jsonRequest<DraftSummary[]>("/api/ingestion/drafts");
}

export function fetchDraft(draftId: string): Promise<DraftDetail> {
  return jsonRequest<DraftDetail>(`/api/ingestion/drafts/${encodeURIComponent(draftId)}`);
}

export function updateDraft(
  draftId: string,
  payload: Pick<
    DraftDetail,
    | "publish_mode"
    | "knowledge_base_id"
    | "knowledge_base_name"
    | "knowledge_base_description"
    | "tables"
    | "metrics"
    | "suggested_joins"
  >
): Promise<DraftDetail> {
  return jsonRequest<DraftDetail>(`/api/ingestion/drafts/${encodeURIComponent(draftId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function publishDraft(
  draftId: string,
  payload: Pick<
    DraftDetail,
    | "publish_mode"
    | "knowledge_base_id"
    | "knowledge_base_name"
    | "knowledge_base_description"
    | "tables"
    | "metrics"
    | "suggested_joins"
  >
): Promise<{ knowledge_base_id: string; knowledge_base_name: string }> {
  return jsonRequest(`/api/ingestion/drafts/${encodeURIComponent(draftId)}/publish`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function deleteDraft(draftId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/ingestion/drafts/${encodeURIComponent(draftId)}`, {
    method: "DELETE",
  });
}

export function clearDrafts(): Promise<{ status: string; deleted_count: number }> {
  return jsonRequest("/api/ingestion/drafts", {
    method: "DELETE",
  });
}

export function fetchDatasources(): Promise<DataSourceSummary[]> {
  return jsonRequest<DataSourceSummary[]>("/api/datasources");
}

export function testDatasource(cfg: ExternalDbForm): Promise<{ ok: boolean; version: string }> {
  return jsonRequest("/api/datasources/test", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(cfg),
  });
}

export function createDatasource(cfg: ExternalDbForm): Promise<DataSourceSummary> {
  return jsonRequest<DataSourceSummary>("/api/datasources", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(cfg),
  });
}

export function deleteDatasource(dsId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/datasources/${encodeURIComponent(dsId)}`, {
    method: "DELETE",
  });
}

export function fetchDatasourceTables(
  dsId: string
): Promise<Array<{ name: string; table_type: string }>> {
  return jsonRequest(`/api/datasources/${encodeURIComponent(dsId)}/tables`);
}

export function createExternalDraft(
  dsId: string,
  tables: string[],
  kbName?: string,
  kbId?: string
): Promise<DraftDetail> {
  return jsonRequest<DraftDetail>(`/api/datasources/${encodeURIComponent(dsId)}/draft`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      tables,
      knowledge_base_id: kbId || null,
      knowledge_base_name: kbName || null,
    }),
  });
}

export async function exportReportXlsx(report: ReportPayload): Promise<Blob> {
  const resp = await fetch("/api/reports/export-xlsx", {
    method: "POST",
    headers: buildHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(report),
  });
  if (!resp.ok) {
    if (resp.status === 401) {
      notifyUnauthorized();
    }
    throw new Error(`导出报表失败 (${resp.status})`);
  }
  return await resp.blob();
}

export function fetchSavedReports(): Promise<SavedReportSummary[]> {
  return jsonRequest<SavedReportSummary[]>("/api/reports");
}

export function saveReport(
  report: ReportPayload,
  knowledgeBaseId: string
): Promise<SavedReportDetail> {
  return jsonRequest<SavedReportDetail>("/api/reports", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      id: report.saved_report_id || null,
      report_id: report.report_id,
      report_kind: report.report_kind || "standard",
      knowledge_base_id: report.knowledge_base_id || knowledgeBaseId,
      title: report.title,
      subtitle: report.subtitle || "",
      scope_note: report.scope_note || "",
      kb_name: report.kb_name || "",
      generated_at: report.generated_at || "",
      executive_summary: report.executive_summary || "",
      key_findings: report.key_findings || [],
      recommendations: report.recommendations || [],
      anomalies: report.anomalies || [],
      hypotheses: report.hypotheses || [],
      action_items: report.action_items || [],
      verification_stats: report.verification_stats || null,
      follow_up_suggestions: report.follow_up_suggestions || [],
      sections: report.sections,
    }),
  });
}

export function fetchSavedReportDetail(reportId: string): Promise<SavedReportDetail> {
  return jsonRequest<SavedReportDetail>(`/api/reports/${encodeURIComponent(reportId)}`);
}

export function refreshSavedReport(reportId: string): Promise<SavedReportDetail> {
  return jsonRequest<SavedReportDetail>(
    `/api/reports/${encodeURIComponent(reportId)}/refresh`,
    { method: "POST" }
  );
}

export function deleteSavedReport(reportId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/reports/${encodeURIComponent(reportId)}`, {
    method: "DELETE",
  });
}
