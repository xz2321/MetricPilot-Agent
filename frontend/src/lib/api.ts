import type {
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
  McpToolDef,
  ReportPayload,
  SavedReportDetail,
  SavedReportSummary,
  SessionDetail,
  SessionSummary,
  SseEvent,
} from "../types/api";

async function jsonRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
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

export async function streamChat(
  body: {
    query: string;
    knowledge_base_id: string;
    session_id?: string | null;
    resume_input?: string | null;
    mode?: "auto" | "report" | "autonomous";
    mcp_server?: McpServerConfig | null;
  },
  onEvent: (evt: SseEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const resp = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok || !resp.body) {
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
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(report),
  });
  if (!resp.ok) {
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
