import type {
  AdminActionAuditResponse,
  AdminOverview,
  AdminTracesResponse,
  AdminUserSummary,
  ApiKeyItem,
  AssistSqlResult,
  AuditLogDetail,
  AuditLogResponse,
  AuthResponse,
  ChartPayload,
  DataSourceSummary,
  DepartmentItem,
  DraftDetail,
  DraftSummary,
  EvalDatasetSummary,
  EvalRunSummary,
  ExplainSqlResult,
  ExternalDbForm,
  ExtractedMetricCandidate,
  GoldenSqlExample,
  HealthStatus,
  IngestionJob,
  KbAccessPolicyItem,
  KbRouteResult,
  KnowledgeBaseCatalog,
  KnowledgeBaseEditorDetail,
  KnowledgeBaseSummary,
  LlmConfigItem,
  LlmConfigListResponse,
  LlmConfigTestResponse,
  McpServerConfig,
  McpServerSummary,
  McpToolDef,
  MetricAlertEvent,
  MetricAlertRule,
  MetricAlertSummary,
  MetricVersionItem,
  ObservabilityDashboard,
  PolicyPreviewResponse,
  SensitiveColumnSuggestion,
  QueryCacheStats,
  QueryFeedbackItem,
  QueryFeedbackListResponse,
  ReportDeliveryLog,
  ReportFilterOptions,
  ReportFilterResponse,
  ReportPayload,
  ReportSection,
  ReportShareItem,
  ReportSubscription,
  SavedReportDetail,
  SavedReportSummary,
  SchemaDriftAlert,
  SchemaDriftReport,
  SessionDetail,
  SessionShareItem,
  SessionSummary,
  SharedReportPayload,
  SharedSessionPayload,
  SseEvent,
  SsoProviderItem,
  UserPreferences,
  UserProfile,
} from "../types/api";
import { getAuthToken, notifyUnauthorized, setAuthToken } from "./auth";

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

let refreshAuthInFlight: Promise<AuthResponse | null> | null = null;

export function refreshAuthToken(): Promise<AuthResponse | null> {
  if (refreshAuthInFlight) return refreshAuthInFlight;
  const tokenBefore = getAuthToken();
  if (!tokenBefore) return Promise.resolve(null);

  refreshAuthInFlight = (async () => {
    try {
      const resp = await fetch("/api/auth/refresh", {
        method: "POST",
        headers: { Authorization: `Bearer ${tokenBefore}` },
      });
      if (resp.ok) {
        const data = (await resp.json()) as AuthResponse;
        if (data?.access_token && getAuthToken() === tokenBefore) {
          setAuthToken(data.access_token);
        }
        return data;
      }
      if (resp.status === 401 && getAuthToken() === tokenBefore) {
        notifyUnauthorized();
      }
      return null;
    } catch {
      return null;
    } finally {
      refreshAuthInFlight = null;
    }
  })();

  return refreshAuthInFlight;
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
  visibility: "public" | "team" | "private",
  departmentIds?: string[]
): Promise<{ id: string; visibility: "public" | "team" | "private"; department_ids?: string[] }> {
  const payload: Record<string, unknown> = { visibility };
  if (departmentIds !== undefined) {
    payload.department_ids = departmentIds;
  }
  return jsonRequest(`/api/knowledge-bases/${encodeURIComponent(kbId)}/visibility`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function checkKbSchemaDrift(kbId: string): Promise<SchemaDriftReport> {
  return jsonRequest<SchemaDriftReport>(
    `/api/knowledge-bases/${encodeURIComponent(kbId)}/check-drift`,
    { method: "POST" }
  );
}

export function fetchSsoProviders(): Promise<SsoProviderItem[]> {
  return fetch("/api/auth/sso/providers")
    .then((r) => (r.ok ? (r.json() as Promise<SsoProviderItem[]>) : []))
    .catch(() => []);
}

export function fetchAdminDepartments(): Promise<DepartmentItem[]> {
  return jsonRequest<DepartmentItem[]>("/api/admin/departments");
}

export function createAdminDepartment(
  name: string,
  description = ""
): Promise<DepartmentItem> {
  return jsonRequest<DepartmentItem>("/api/admin/departments", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, description }),
  });
}

export function deleteAdminDepartment(deptId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/admin/departments/${encodeURIComponent(deptId)}`, {
    method: "DELETE",
  });
}

export function setAdminUserDepartments(
  userId: string,
  departmentIds: string[]
): Promise<{ user_id: string; department_ids: string[] }> {
  return jsonRequest(`/api/admin/users/${encodeURIComponent(userId)}/departments`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ department_ids: departmentIds }),
  });
}

export function fetchAdminPolicies(kbId?: string): Promise<KbAccessPolicyItem[]> {
  const suffix = kbId ? `?knowledge_base_id=${encodeURIComponent(kbId)}` : "";
  return jsonRequest<KbAccessPolicyItem[]>(`/api/admin/policies${suffix}`);
}

export function createAdminPolicy(payload: {
  knowledge_base_id: string;
  name: string;
  target_type: KbAccessPolicyItem["target_type"];
  target_id: string;
  policy_type: KbAccessPolicyItem["policy_type"];
  table_name: string;
  column_name: string;
  allowed_values: string[];
  mask_strategy: KbAccessPolicyItem["mask_strategy"];
  is_enabled: boolean;
}): Promise<KbAccessPolicyItem> {
  return jsonRequest<KbAccessPolicyItem>("/api/admin/policies", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function updateAdminPolicy(
  policyId: string,
  payload: Partial<{
    name: string;
    allowed_values: string[];
    mask_strategy: KbAccessPolicyItem["mask_strategy"];
    is_enabled: boolean;
  }>
): Promise<KbAccessPolicyItem> {
  return jsonRequest<KbAccessPolicyItem>(
    `/api/admin/policies/${encodeURIComponent(policyId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export function deleteAdminPolicy(policyId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/admin/policies/${encodeURIComponent(policyId)}`, {
    method: "DELETE",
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

export function fetchAdminAuditLogDetail(logId: string): Promise<AuditLogDetail> {
  return jsonRequest<AuditLogDetail>(
    `/api/admin/audit-logs/${encodeURIComponent(logId)}`
  );
}

export function batchDeleteAdminAuditLogs(
  ids: string[]
): Promise<{ status: string; deleted_count: number }> {
  return jsonRequest("/api/admin/audit-logs/batch-delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids }),
  });
}

export function clearAdminAuditLogs(): Promise<{ status: string; deleted_count: number }> {
  return jsonRequest("/api/admin/audit-logs", {
    method: "DELETE",
  });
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
  payload: {
    display_name?: string;
    role?: "admin" | "user";
    is_active?: boolean;
    daily_token_quota?: number | null;
    clear_daily_token_quota?: boolean;
  }
): Promise<UserProfile> {
  return jsonRequest<UserProfile>(`/api/admin/users/${encodeURIComponent(userId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function fetchAdminObservability(days = 7): Promise<ObservabilityDashboard> {
  return jsonRequest<ObservabilityDashboard>(`/api/admin/observability?days=${days}`);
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
    bypass_cache?: boolean;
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

export async function exportReportDocx(
  report: ReportPayload,
  chartImages: Record<string, string> = {}
): Promise<Blob> {
  const resp = await fetch("/api/reports/export-docx", {
    method: "POST",
    headers: buildHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ ...report, chart_images: chartImages }),
  });
  if (!resp.ok) {
    if (resp.status === 401) notifyUnauthorized();
    throw new Error(`导出 Word 失败 (${resp.status})`);
  }
  return await resp.blob();
}

export async function exportReportPptx(
  report: ReportPayload,
  chartImages: Record<string, string> = {}
): Promise<Blob> {
  const resp = await fetch("/api/reports/export-pptx", {
    method: "POST",
    headers: buildHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ ...report, chart_images: chartImages }),
  });
  if (!resp.ok) {
    if (resp.status === 401) notifyUnauthorized();
    throw new Error(`导出 PPT 失败 (${resp.status})`);
  }
  return await resp.blob();
}

export function pinCardToReport(payload: {
  knowledge_base_id: string;
  saved_report_id?: string | null;
  new_report_title?: string;
  card_title: string;
  sql?: string;
  sub_query?: string;
  explanation?: string;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  chart?: ChartPayload | null;
}): Promise<SavedReportDetail> {
  return jsonRequest<SavedReportDetail>("/api/reports/pin-card", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function updateSavedReportSections(
  reportId: string,
  sections: ReportSection[],
  title?: string
): Promise<SavedReportDetail> {
  return jsonRequest<SavedReportDetail>(`/api/reports/${encodeURIComponent(reportId)}/sections`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sections, title }),
  });
}

export function runCustomSql(
  payload: {
    knowledge_base_id: string;
    sql: string;
    title?: string;
    kind?: string;
    saved_report_id?: string | null;
    section_id?: string | null;
  },
  opts?: { signal?: AbortSignal }
): Promise<{
  sql: string;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  row_count: number;
  truncated: boolean;
  chart?: ChartPayload | null;
  kpis?: Array<Record<string, unknown>>;
  elapsed_ms: number;
  persisted: boolean;
}> {
  return jsonRequest("/api/reports/run-sql", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal: opts?.signal,
  });
}

export function fetchPolicySuggestions(knowledgeBaseId: string): Promise<{
  knowledge_base_id: string;
  suggestions: SensitiveColumnSuggestion[];
}> {
  return jsonRequest(
    `/api/admin/policies/suggest?knowledge_base_id=${encodeURIComponent(knowledgeBaseId)}`
  );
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

// Report Subscriptions & Webhook Delivery
export function fetchReportSubscriptions(reportId: string): Promise<ReportSubscription[]> {
  return jsonRequest<ReportSubscription[]>(
    `/api/reports/${encodeURIComponent(reportId)}/subscriptions`
  );
}

export function createReportSubscription(
  reportId: string,
  payload: {
    name: string;
    channel_type: ReportSubscription["channel_type"];
    webhook_url: string;
    secret?: string | null;
    schedule_kind: ReportSubscription["schedule_kind"];
    schedule_time: string;
    schedule_weekday?: number | null;
    interval_minutes?: number;
    only_on_anomaly?: boolean;
    is_enabled?: boolean;
  }
): Promise<ReportSubscription> {
  return jsonRequest<ReportSubscription>(
    `/api/reports/${encodeURIComponent(reportId)}/subscriptions`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export function updateReportSubscription(
  subId: string,
  payload: Partial<{
    name: string;
    channel_type: ReportSubscription["channel_type"];
    webhook_url: string;
    secret: string;
    clear_secret: boolean;
    schedule_kind: ReportSubscription["schedule_kind"];
    schedule_time: string;
    schedule_weekday: number | null;
    interval_minutes: number;
    only_on_anomaly: boolean;
    is_enabled: boolean;
  }>
): Promise<ReportSubscription> {
  return jsonRequest<ReportSubscription>(
    `/api/report-subscriptions/${encodeURIComponent(subId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export function deleteReportSubscription(subId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/report-subscriptions/${encodeURIComponent(subId)}`, {
    method: "DELETE",
  });
}

export function runReportSubscription(
  subId: string
): Promise<ReportDeliveryLog & { next_run_at?: string; share_url?: string | null }> {
  return jsonRequest(`/api/report-subscriptions/${encodeURIComponent(subId)}/run`, {
    method: "POST",
  });
}

export function fetchSubscriptionLogs(subId: string): Promise<ReportDeliveryLog[]> {
  return jsonRequest<ReportDeliveryLog[]>(
    `/api/report-subscriptions/${encodeURIComponent(subId)}/logs`
  );
}

// Query Feedback & Golden SQL Few-Shot Flywheel
export function submitQueryFeedback(payload: {
  knowledge_base_id: string;
  session_id?: string | null;
  message_id?: string | null;
  rating: "up" | "down";
  query_text: string;
  generated_sql?: string;
  correction_note?: string;
  expected_sql?: string;
}): Promise<QueryFeedbackItem> {
  return jsonRequest<QueryFeedbackItem>("/api/feedback", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function fetchQueryFeedbacks(params?: {
  status?: string;
  rating?: string;
  knowledge_base_id?: string;
  limit?: number;
}): Promise<QueryFeedbackListResponse> {
  const qs = new URLSearchParams();
  if (params?.status) qs.set("status", params.status);
  if (params?.rating) qs.set("rating", params.rating);
  if (params?.knowledge_base_id) qs.set("knowledge_base_id", params.knowledge_base_id);
  if (params?.limit) qs.set("limit", String(params.limit));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return jsonRequest<QueryFeedbackListResponse>(`/api/feedback${suffix}`);
}

export function reviewQueryFeedback(
  feedbackId: string,
  payload: {
    action: "approve" | "reject";
    question?: string;
    sql?: string;
    business_rule?: string;
  }
): Promise<{ feedback: QueryFeedbackItem; golden_example: GoldenSqlExample | null }> {
  return jsonRequest(`/api/feedback/${encodeURIComponent(feedbackId)}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function fetchGoldenSqlExamples(kbId?: string): Promise<GoldenSqlExample[]> {
  const suffix = kbId ? `?knowledge_base_id=${encodeURIComponent(kbId)}` : "";
  return jsonRequest<GoldenSqlExample[]>(`/api/feedback/golden${suffix}`);
}

export function createGoldenSqlExample(payload: {
  knowledge_base_id: string;
  question: string;
  sql: string;
  business_rule?: string;
  is_active?: boolean;
}): Promise<GoldenSqlExample> {
  return jsonRequest<GoldenSqlExample>("/api/feedback/golden", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function updateGoldenSqlExample(
  exampleId: string,
  payload: Partial<{
    question: string;
    sql: string;
    business_rule: string;
    is_active: boolean;
  }>
): Promise<GoldenSqlExample> {
  return jsonRequest<GoldenSqlExample>(
    `/api/feedback/golden/${encodeURIComponent(exampleId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export function deleteGoldenSqlExample(exampleId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/feedback/golden/${encodeURIComponent(exampleId)}`, {
    method: "DELETE",
  });
}

export function deleteQueryFeedback(feedbackId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/feedback/${encodeURIComponent(feedbackId)}`, {
    method: "DELETE",
  });
}

// Admin Action Audit & Policy Preview Sandbox
export function fetchAdminActionAuditLogs(params?: {
  q?: string;
  action?: string;
  limit?: number;
}): Promise<AdminActionAuditResponse> {
  const qs = new URLSearchParams();
  if (params?.q?.trim()) qs.set("q", params.q.trim());
  if (params?.action?.trim()) qs.set("action", params.action.trim());
  if (params?.limit) qs.set("limit", String(params.limit));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return jsonRequest<AdminActionAuditResponse>(`/api/admin/admin-audit-logs${suffix}`);
}

export function batchDeleteAdminActionAuditLogs(
  ids: string[]
): Promise<{ status: string; deleted_count: number }> {
  return jsonRequest("/api/admin/admin-audit-logs/batch-delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids }),
  });
}

export function clearAdminActionAuditLogs(): Promise<{ status: string; deleted_count: number }> {
  return jsonRequest("/api/admin/admin-audit-logs", {
    method: "DELETE",
  });
}

export function previewAdminAccessPolicy(payload: {
  user_id: string;
  knowledge_base_id: string;
  sql: string;
  execute_sample?: boolean;
}): Promise<PolicyPreviewResponse> {
  return jsonRequest<PolicyPreviewResponse>("/api/admin/policies/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

// Report Global Filters & Read-Only Share Links
export function fetchReportFilterOptions(kbId: string): Promise<ReportFilterOptions> {
  return jsonRequest<ReportFilterOptions>(
    `/api/reports/filter-options/${encodeURIComponent(kbId)}`
  );
}

export function applyReportFilters(payload: {
  knowledge_base_id: string;
  sections: ReportSection[];
  date_start?: string | null;
  date_end?: string | null;
  date_column?: string | null;
  dimension_filters?: Array<{ column: string; value: string }>;
}): Promise<ReportFilterResponse> {
  return jsonRequest<ReportFilterResponse>("/api/reports/filter", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function createReportShare(
  reportId: string,
  payload: { expires_in_days: number; hide_sql: boolean }
): Promise<ReportShareItem> {
  return jsonRequest<ReportShareItem>(
    `/api/reports/${encodeURIComponent(reportId)}/share`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export function fetchReportShares(reportId: string): Promise<ReportShareItem[]> {
  return jsonRequest<ReportShareItem[]>(
    `/api/reports/${encodeURIComponent(reportId)}/shares`
  );
}

export function revokeReportShare(shareId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/reports/shares/${encodeURIComponent(shareId)}`, {
    method: "DELETE",
  });
}

export async function fetchSharedReport(token: string): Promise<SharedReportPayload> {
  const resp = await fetch(`/api/reports/shared/${encodeURIComponent(token)}`);
  if (!resp.ok) {
    let msg = `加载分享报表失败 (${resp.status})`;
    try {
      const data = (await resp.json()) as { detail?: string };
      if (data?.detail) msg = data.detail;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return resp.json() as Promise<SharedReportPayload>;
}

// Automated Schema Drift Alerts
export function fetchDriftAlerts(onlyUnread = true): Promise<SchemaDriftAlert[]> {
  return jsonRequest<SchemaDriftAlert[]>(
    `/api/knowledge-bases/drift-alerts?only_unread=${onlyUnread ? "true" : "false"}`
  );
}

export function ackDriftAlert(alertId: string): Promise<{ status: string }> {
  return jsonRequest(
    `/api/knowledge-bases/drift-alerts/${encodeURIComponent(alertId)}/ack`,
    { method: "POST" }
  );
}

// Metric Definition Document Extractor
export function extractMetricsFromDocument(
  kbId: string,
  file: File
): Promise<{
  filename: string;
  text_length: number;
  candidates: ExtractedMetricCandidate[];
}> {
  const form = new FormData();
  form.append("file", file);
  return jsonRequest(`/api/knowledge-bases/${encodeURIComponent(kbId)}/extract-metrics`, {
    method: "POST",
    body: form,
  });
}

export function batchSaveKbMetrics(
  kbId: string,
  metrics: ExtractedMetricCandidate[]
): Promise<{ added: number; updated: number; total: number }> {
  return jsonRequest(`/api/knowledge-bases/${encodeURIComponent(kbId)}/metrics/batch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ metrics }),
  });
}

// Runtime Online LLM Provider Configuration
export function fetchAdminLlmConfigs(): Promise<LlmConfigListResponse> {
  return jsonRequest<LlmConfigListResponse>("/api/admin/llm-configs");
}

export function createAdminLlmConfig(payload: {
  name: string;
  provider: string;
  tier: "strong" | "fast";
  base_url: string;
  model_name: string;
  api_key: string;
  temperature: number;
  timeout_seconds: number;
  is_active: boolean;
}): Promise<LlmConfigItem> {
  return jsonRequest<LlmConfigItem>("/api/admin/llm-configs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function updateAdminLlmConfig(
  cfgId: string,
  payload: Partial<{
    name: string;
    provider: string;
    tier: "strong" | "fast";
    base_url: string;
    model_name: string;
    api_key: string;
    clear_api_key: boolean;
    temperature: number;
    timeout_seconds: number;
    is_active: boolean;
  }>
): Promise<LlmConfigItem> {
  return jsonRequest<LlmConfigItem>(`/api/admin/llm-configs/${encodeURIComponent(cfgId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function deleteAdminLlmConfig(cfgId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/admin/llm-configs/${encodeURIComponent(cfgId)}`, {
    method: "DELETE",
  });
}

export function testAdminLlmConfig(payload: {
  config_id?: string;
  base_url?: string;
  model_name?: string;
  api_key?: string;
  timeout_seconds?: number;
}): Promise<LlmConfigTestResponse> {
  return jsonRequest<LlmConfigTestResponse>("/api/admin/llm-configs/test", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function exportKbBundle(kbId: string): Promise<Record<string, unknown>> {
  return jsonRequest<Record<string, unknown>>(
    `/api/knowledge-bases/${encodeURIComponent(kbId)}/export-bundle`
  );
}

export function importKbBundle(
  kbId: string,
  bundle: Record<string, unknown>
): Promise<{
  tables_updated: number;
  columns_updated: number;
  metrics_upserted: number;
  golden_sqls_imported: number;
  golden_sqls_skipped: number;
}> {
  return jsonRequest(`/api/knowledge-bases/${encodeURIComponent(kbId)}/import-bundle`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(bundle),
  });
}

export function logoutAccount(): Promise<{ status: string }> {
  return jsonRequest<{ status: string }>("/api/auth/logout", { method: "POST" });
}

export function fetchAdminTraces(limit = 30): Promise<AdminTracesResponse> {
  return jsonRequest<AdminTracesResponse>(`/api/admin/traces?limit=${encodeURIComponent(String(limit))}`);
}

export function clearAdminQueryCache(knowledgeBaseId?: string | null): Promise<{
  status: string;
  scope: "all" | "kb";
  knowledge_base_id: string | null;
  cleared_memory_entries: number;
  cache: QueryCacheStats;
}> {
  return jsonRequest("/api/admin/cache/clear", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ knowledge_base_id: knowledgeBaseId || null }),
  });
}

// Custom Metric Threshold Alerts
export function fetchMetricAlertsSummary(): Promise<MetricAlertSummary> {
  return fetch("/api/alerts/summary", { headers: buildHeaders() })
    .then((r) => (r.ok ? (r.json() as Promise<MetricAlertSummary>) : { unread_triggered: 0, active_rules: 0 }))
    .catch(() => ({ unread_triggered: 0, active_rules: 0 }));
}

export function fetchMetricAlerts(kbId?: string): Promise<MetricAlertRule[]> {
  const qs = kbId ? `?knowledge_base_id=${encodeURIComponent(kbId)}` : "";
  return jsonRequest<MetricAlertRule[]>(`/api/alerts${qs}`);
}

export function createMetricAlert(payload: {
  knowledge_base_id: string;
  name: string;
  metric_label?: string;
  sql_query: string;
  value_column?: string | null;
  operator: MetricAlertRule["operator"];
  threshold: number;
  unit?: string;
  severity: MetricAlertRule["severity"];
  channel_type: MetricAlertRule["channel_type"];
  target: string;
  secret?: string | null;
  schedule_kind: MetricAlertRule["schedule_kind"];
  schedule_time: string;
  schedule_weekday?: number | null;
  interval_minutes?: number;
  cooldown_minutes?: number;
  is_enabled?: boolean;
}): Promise<MetricAlertRule> {
  return jsonRequest<MetricAlertRule>("/api/alerts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function updateMetricAlert(
  ruleId: string,
  payload: Partial<{
    name: string;
    is_enabled: boolean;
    operator: MetricAlertRule["operator"];
    threshold: number;
    cooldown_minutes: number;
  }>
): Promise<MetricAlertRule> {
  return jsonRequest<MetricAlertRule>(`/api/alerts/${encodeURIComponent(ruleId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function deleteMetricAlert(ruleId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/alerts/${encodeURIComponent(ruleId)}`, {
    method: "DELETE",
  });
}

export function runMetricAlert(ruleId: string): Promise<MetricAlertEvent> {
  return jsonRequest<MetricAlertEvent>(`/api/alerts/${encodeURIComponent(ruleId)}/run`, {
    method: "POST",
  });
}

export function fetchMetricAlertEvents(ruleId: string): Promise<MetricAlertEvent[]> {
  return jsonRequest<MetricAlertEvent[]>(`/api/alerts/${encodeURIComponent(ruleId)}/events`);
}

export function ackMetricAlertEvent(eventId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/alerts/events/${encodeURIComponent(eventId)}/ack`, {
    method: "POST",
  });
}

// Session Export & Read-Only Sharing (Feature 1)
export async function exportSessionFile(
  sessionId: string,
  format: "markdown" | "docx",
  title = "analysis-review",
  includeSql = true
): Promise<void> {
  const resp = await fetch(
    `/api/sessions/${encodeURIComponent(sessionId)}/export?format=${format}&include_sql=${includeSql ? "true" : "false"}`,
    { headers: buildHeaders() }
  );
  if (!resp.ok) {
    throw new Error(`导出失败 (${resp.status})`);
  }
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${title.slice(0, 50) || "analysis-review"}.${format === "docx" ? "docx" : "md"}`;
  link.click();
  URL.revokeObjectURL(url);
}

export function listSessionShares(sessionId: string): Promise<SessionShareItem[]> {
  return jsonRequest<SessionShareItem[]>(
    `/api/sessions/${encodeURIComponent(sessionId)}/shares`
  );
}

export function createSessionShare(
  sessionId: string,
  payload: { expires_days?: number; hide_sql?: boolean; title?: string }
): Promise<SessionShareItem> {
  return jsonRequest<SessionShareItem>(
    `/api/sessions/${encodeURIComponent(sessionId)}/shares`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export function revokeSessionShare(
  sessionId: string,
  shareId: string
): Promise<{ status: string }> {
  return jsonRequest(
    `/api/sessions/${encodeURIComponent(sessionId)}/shares/${encodeURIComponent(shareId)}`,
    { method: "DELETE" }
  );
}

export async function fetchSharedSession(token: string): Promise<SharedSessionPayload> {
  const resp = await fetch(`/api/sessions/shared/${encodeURIComponent(token)}`);
  if (!resp.ok) {
    let msg = `加载分享对话失败 (${resp.status})`;
    try {
      const data = (await resp.json()) as { detail?: string };
      if (data?.detail) msg = data.detail;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return resp.json() as Promise<SharedSessionPayload>;
}

// Single Metric Upsert & Versioning (Features 2 & 4B)
export function createKbMetric(
  kbId: string,
  payload: {
    name: string;
    description: string;
    formula_sql: string;
    aliases?: string[];
    change_note?: string;
  }
): Promise<{ id: string; name: string; action: string; version_no: number }> {
  return jsonRequest(`/api/knowledge-bases/${encodeURIComponent(kbId)}/metrics`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function fetchMetricVersions(kbId: string): Promise<MetricVersionItem[]> {
  return jsonRequest<MetricVersionItem[]>(
    `/api/knowledge-bases/${encodeURIComponent(kbId)}/metric-versions`
  );
}

export function rollbackMetricVersion(
  kbId: string,
  versionId: string
): Promise<{ status: string; target_version_no: number; new_version_no: number; restored_count: number }> {
  return jsonRequest(
    `/api/knowledge-bases/${encodeURIComponent(kbId)}/metric-versions/${encodeURIComponent(versionId)}/rollback`,
    { method: "POST" }
  );
}

// User Analysis Preferences (Feature 4A)
export function fetchUserPreferences(): Promise<UserPreferences> {
  return jsonRequest<UserPreferences>("/api/auth/preferences");
}

export function saveUserPreferences(prefs: UserPreferences): Promise<UserPreferences> {
  return jsonRequest<UserPreferences>("/api/auth/preferences", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(prefs),
  });
}

// Online Eval Workbench (Feature 3)
export function fetchEvalDatasets(): Promise<EvalDatasetSummary[]> {
  return jsonRequest<EvalDatasetSummary[]>("/api/admin/evals/datasets");
}

export function fetchEvalRuns(): Promise<EvalRunSummary[]> {
  return jsonRequest<EvalRunSummary[]>("/api/admin/evals/runs");
}

export function fetchEvalRunDetail(runId: string): Promise<EvalRunSummary> {
  return jsonRequest<EvalRunSummary>(`/api/admin/evals/runs/${encodeURIComponent(runId)}`);
}

export function startEvalRun(payload: {
  dataset_name: string;
  knowledge_base_id: string;
  mode: "sql_ground_truth" | "live_agent";
  limit: number;
}): Promise<EvalRunSummary> {
  return jsonRequest<EvalRunSummary>("/api/admin/evals/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function deleteEvalRun(runId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/admin/evals/runs/${encodeURIComponent(runId)}`, {
    method: "DELETE",
  });
}

// Open API Keys & ChatOps (Feature 5)
export function fetchApiKeys(): Promise<ApiKeyItem[]> {
  return jsonRequest<ApiKeyItem[]>("/api/api-keys");
}

export function createApiKey(payload: {
  name: string;
  expires_days?: number;
  scopes?: string[];
}): Promise<ApiKeyItem> {
  return jsonRequest<ApiKeyItem>("/api/api-keys", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function revokeApiKey(keyId: string): Promise<{ status: string }> {
  return jsonRequest(`/api/api-keys/${encodeURIComponent(keyId)}`, {
    method: "DELETE",
  });
}

export function testChatOpsWebhook(
  platform: "feishu" | "dingtalk" | "wecom",
  query: string,
  knowledgeBaseId: string
): Promise<Record<string, unknown>> {
  const body =
    platform === "feishu"
      ? { event: { message: { content: JSON.stringify({ text: `@机器人 ${query}` }) } } }
      : { text: { content: `@机器人 ${query}` } };
  return jsonRequest(
    `/api/open/v1/chatops/${platform}?knowledge_base_id=${encodeURIComponent(knowledgeBaseId)}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }
  );
}

// Polish v6: Eval dataset upload, KB auto-routing, SQL EXPLAIN & AI Copilot
export function uploadEvalDataset(file: File): Promise<EvalDatasetSummary> {
  const form = new FormData();
  form.append("file", file);
  return jsonRequest<EvalDatasetSummary>("/api/admin/evals/datasets/upload", {
    method: "POST",
    body: form,
  });
}

export function routeKnowledgeBase(
  query: string,
  currentKbId?: string
): Promise<KbRouteResult> {
  return jsonRequest<KbRouteResult>("/api/knowledge-bases/route", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query, current_kb_id: currentKbId || null }),
  });
}

export function explainCustomSql(payload: {
  knowledge_base_id: string;
  sql: string;
}): Promise<ExplainSqlResult> {
  return jsonRequest<ExplainSqlResult>("/api/reports/explain-sql", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function assistCustomSql(payload: {
  knowledge_base_id: string;
  sql: string;
  action: "explain" | "optimize";
}): Promise<AssistSqlResult> {
  return jsonRequest<AssistSqlResult>("/api/reports/assist-sql", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}
