export interface HealthStatus {
  status: string;
  database: string;
  embedding_provider: string;
}

export interface UserProfile {
  id: string;
  username: string;
  display_name: string;
  role: "admin" | "user";
  is_active: boolean;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: UserProfile;
}

export interface AdminOverview {
  total_users: number;
  active_users: number;
  admin_count: number;
  total_kbs: number;
  public_kbs: number;
  private_kbs: number;
  total_sessions: number;
  total_saved_reports: number;
  total_mcp_servers?: number;
  public_mcp_servers?: number;
}

export interface AuditLogStats {
  total_queries: number;
  today_queries: number;
  error_count: number;
  avg_elapsed_ms: number;
  success_rate: number;
  today_tokens?: number;
  today_cost_cny?: number;
}

export interface AuditLogItem {
  id: string;
  user_id?: string | null;
  username: string;
  knowledge_base_id: string;
  session_id?: string | null;
  mode: string;
  query_text: string;
  sql_count: number;
  sql_preview: string;
  status: string;
  error_message?: string | null;
  elapsed_ms: number;
  prompt_tokens?: number;
  completion_tokens?: number;
  total_tokens?: number;
  llm_calls?: number;
  estimated_cost_cny?: number;
  created_at: string;
}

export interface TokenUsageSummary {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  llm_calls: number;
  estimated_cost_cny: number;
}

export interface ObservabilityDailyPoint {
  date: string;
  queries: number;
  tokens: number;
  cost_cny: number;
  errors: number;
}

export interface ObservabilityUserCost {
  user_id: string;
  username: string;
  queries: number;
  today_tokens: number;
  period_tokens: number;
  estimated_cost_cny: number;
  daily_token_quota?: number | null;
}

export interface ObservabilityKbCost {
  knowledge_base_id: string;
  queries: number;
  period_tokens: number;
  estimated_cost_cny: number;
}

export interface QueryCacheStats {
  enabled: boolean;
  backend: "redis" | "memory";
  ttl_seconds: number;
  max_entries: number;
  memory_entries: number;
  tracked_kbs: number;
}

export interface RuntimeMetricsSnapshot {
  uptime_seconds: number;
  active_chat_streams: number;
  http_total_requests: number;
  http_5xx_count: number;
  http_p50_ms: number;
  http_p95_ms: number;
  sql_total_executions: number;
  sql_p50_ms: number;
  sql_p95_ms: number;
  slow_sql_count: number;
  llm_total_calls: number;
  llm_error_count: number;
  llm_error_breakdown: Record<string, number>;
  llm_total_tokens: number;
  llm_total_cost_cny: number;
  quota_rejections: number;
  cache_hits?: number;
  cache_misses?: number;
  cache_hit_rate?: number;
}

export interface ObservabilityDashboard {
  summary: {
    days: number;
    today_tokens: number;
    today_cost_cny: number;
    period_tokens: number;
    period_cost_cny: number;
    today_queries: number;
    period_queries: number;
    p50_ms: number;
    p95_ms: number;
    error_rate: number;
    default_daily_token_quota: number;
    slow_sql_threshold_ms: number;
    metrics_protected: boolean;
  };
  daily_trend: ObservabilityDailyPoint[];
  top_users: ObservabilityUserCost[];
  top_kbs: ObservabilityKbCost[];
  runtime: RuntimeMetricsSnapshot;
  cache?: QueryCacheStats;
}

export interface AuditLogResponse {
  stats: AuditLogStats;
  items: AuditLogItem[];
}

export interface AuditLogDetail extends AuditLogItem {
  sql_entries: Array<{ title: string; sql: string }>;
  answer_text: string;
  cache_hit: boolean;
  session_deleted: boolean;
}

export interface AdminUserSummary extends UserProfile {
  kb_count: number;
  session_count: number;
  report_count: number;
  daily_token_quota?: number | null;
  department_ids?: string[];
  created_at: string;
}

export interface DepartmentItem {
  id: string;
  name: string;
  description: string;
  member_count: number;
  kb_count: number;
  created_at: string;
}

export interface KbAccessPolicyItem {
  id: string;
  knowledge_base_id: string;
  name: string;
  target_type: "all_users" | "role" | "department" | "user";
  target_id: string;
  policy_type: "rls" | "mask";
  table_name: string;
  column_name: string;
  allowed_values: string[];
  mask_strategy: "phone" | "email" | "id_card" | "bank_card" | "name" | "redact" | "hash";
  is_enabled: boolean;
  created_at: string;
}

export interface SensitiveColumnSuggestion {
  table_name: string;
  column_name: string;
  description: string;
  suggested_strategy: KbAccessPolicyItem["mask_strategy"];
  reason: string;
  already_protected: boolean;
}

export interface SsoProviderItem {
  id: string;
  name: string;
  login_url: string;
}

export interface SchemaDriftReport {
  knowledge_base_id: string;
  knowledge_base_name: string;
  has_drift: boolean;
  checked_tables: number;
  missing_tables: string[];
  added_columns: Array<{ table: string; column: string; live_type: string }>;
  removed_columns: Array<{ table: string; column: string; expected_type: string }>;
  type_changed_columns: Array<{
    table: string;
    column: string;
    expected_type: string;
    live_type: string;
  }>;
  checked_at: string;
}

export interface KnowledgeBaseSummary {
  id: string;
  name: string;
  description: string;
  dialect: string;
  table_count: number;
  tables: string[];
  datasource_id?: string;
  datasource_kind?: string;
  owner_id?: string | null;
  owner_name?: string;
  visibility?: "public" | "team" | "private";
  department_ids?: string[];
  can_edit?: boolean;
}

export interface KnowledgeBaseCatalog {
  id: string;
  name: string;
  description: string;
  dialect: string;
  column_labels?: Record<string, string>;
  tables: Array<{
    id: string;
    name: string;
    role: string;
    description: string;
    row_count: number;
    time_column?: string | null;
    min_date?: string | null;
    max_date?: string | null;
    columns?: Array<{
      id: string;
      name: string;
      data_type: string;
      role: string;
      description: string;
      aliases: string[];
      enum_values: string[];
    }>;
  }>;
  metrics: Array<{
    id: string;
    name: string;
    aliases: string[];
    description: string;
    formula_sql: string;
    dependent_columns?: string[];
    is_default: boolean;
  }>;
}

export interface McpServerConfig {
  url: string;
  token?: string | null;
  enabled_tools: string[];
}

export interface McpToolDef {
  name: string;
  description: string;
  input_schema: Record<string, unknown>;
}

export interface McpServerSummary {
  id: string;
  name: string;
  description: string;
  url: string;
  has_token: boolean;
  discovered_tools: McpToolDef[];
  enabled_tools: string[];
  is_enabled: boolean;
  owner_id?: string | null;
  owner_name?: string;
  visibility: "public" | "private";
  can_edit: boolean;
  last_discovered_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface AgentStepEvent {
  agent: string;
  step: string;
  status: "running" | "done" | "retrying" | "error";
  sub_query?: string;
  intent?: string;
  ambiguity_level?: string;
  model_tier?: "fast" | "strong";
}

export interface ToolTraceItem {
  agent?: string;
  name: string;
  args: Record<string, unknown>;
  result?: string;
  is_error?: boolean;
}

export interface ClarificationPayload {
  question: string;
  options: string[];
  round: number;
  session_id: string;
  resolvedValue?: string;
}

export interface SqlEntry {
  sql: string;
  explanation?: string;
  sub_query?: string;
  retry?: number;
}

export interface ResultPayload {
  columns: string[];
  rows: Array<Record<string, unknown>>;
  row_count: number;
  truncated: boolean;
  row_limit?: number;
  sql?: string;
  sub_query?: string;
}

export interface ChartPayload {
  chart_type:
    | "line"
    | "bar"
    | "horizontal_bar"
    | "pareto"
    | "dual_axis"
    | "pie"
    | "grouped_bar"
    | "stacked_bar"
    | "stacked_area"
    | "heatmap"
    | "scatter"
    | "funnel"
    | "waterfall"
    | "dynamic"
    | "table_only";
  title: string;
  option: Record<string, unknown>;
  note?: string;
  is_dynamic?: boolean;
}

export interface SuggestedKbItem {
  kb_id: string;
  kb_name: string;
  description?: string;
  matched_tables?: string[];
  matched_items?: string[];
}

export interface PythonRunItem {
  code: string;
  explanation?: string;
  stdout: string;
  summary: Record<string, unknown>;
  elapsed_ms: number;
  status: "ok" | "error";
  error?: string | null;
}

export interface TraceSpanItem {
  span_id: string;
  parent_span_id: string;
  name: string;
  agent: string;
  start_offset_ms: number;
  duration_ms: number;
  status: "ok" | "error";
  status_message?: string;
  attributes: Record<string, string | number | boolean>;
}

export interface TraceSummaryItem {
  trace_id: string;
  root_name: string;
  started_at: string;
  total_duration_ms: number;
  status: "ok" | "error";
  span_count: number;
  user: string;
  kb_id: string;
  mode: string;
  query_preview: string;
  spans: TraceSpanItem[];
}

export interface AdminTracesResponse {
  otel_enabled: boolean;
  otlp_configured: boolean;
  service_name: string;
  traces: TraceSummaryItem[];
}

export interface LineageMeta {
  kb_id?: string;
  kb_name: string;
  dialect: string;
  tables: string[];
  sql_count: number;
  rls_applied: boolean;
  masking_applied: boolean;
  trace_id?: string;
}

export type SseEvent =
  | { type: "agent_step"; agent?: string; step?: string; status?: "running" | "done" | "retrying" | "error"; sub_query?: string; intent?: string; ambiguity_level?: string; model_tier?: "fast" | "strong" }
  | { type: "step"; step?: string; status?: "running" | "done" | "retrying" | "error"; model_tier?: "fast" | "strong" }
  | { type: "sql"; sql: string; explanation?: string; sub_query?: string; retry?: number }
  | { type: "result"; columns: string[]; rows: Array<Record<string, unknown>>; row_count: number; truncated: boolean; row_limit?: number; sql?: string; sub_query?: string }
  | { type: "chart"; chart_type: ChartPayload["chart_type"]; title: string; option: Record<string, unknown>; note?: string; is_dynamic?: boolean }
  | { type: "analytics"; summary: Record<string, unknown> }
  | { type: "tool_call"; agent?: string; name: string; args: Record<string, unknown> }
  | { type: "tool_result"; agent?: string; name: string; result: string; is_error?: boolean }
  | { type: "clarification"; question: string; options: string[]; round: number; session_id: string }
  | { type: "report_blueprint"; report_id: string; report_kind?: "standard" | "autonomous_diagnosis"; knowledge_base_id?: string; title: string; subtitle?: string; scope_note?: string; kb_name?: string; generated_at?: string; sections: ReportSection[] }
  | { type: "report_section"; report_id: string; section: ReportSection }
  | { type: "report_anomalies"; report_id: string; anomalies: string[] }
  | { type: "report_summary_delta"; report_id: string; delta: string }
  | { type: "report_complete"; report_id: string; executive_summary: string; key_findings?: string[]; recommendations?: string[]; anomalies?: string[]; hypotheses?: DiagnosticHypothesis[]; action_items?: DiagnosticActionItem[]; verification_stats?: VerificationStats; reflection_count?: number; follow_up_suggestions?: string[] }
  | { type: "python_code"; code: string; explanation?: string; stdout: string; summary: Record<string, unknown>; elapsed_ms: number; status: "ok" | "error"; error?: string | null }
  | { type: "answer_delta"; delta: string }
  | { type: "answer"; message: string; follow_up_suggestions?: string[] }
  | { type: "notice"; message: string; missing_concepts?: string[]; suggested_alternatives?: string[]; suggested_kbs?: SuggestedKbItem[]; can_upload_data?: boolean; original_query?: string }
  | { type: "error"; message: string }
  | { type: "done"; session_id?: string; message_id?: string; elapsed_ms?: number; usage?: TokenUsageSummary; cache_hit?: boolean; lineage?: LineageMeta; trace_id?: string };

export interface ReportKpiItem {
  key: string;
  label: string;
  value: string;
  raw_value?: unknown;
}

export interface DiagnosticHypothesis {
  id: string;
  hypothesis: string;
  verdict: "confirmed" | "partially_confirmed" | "refuted";
  evidence_section_id?: string;
  evidence_summary: string;
}

export interface DiagnosticActionItem {
  priority: "P0" | "P1" | "P2";
  title: string;
  target: string;
  rationale: string;
  expected_impact: string;
}

export interface VerificationStats {
  checked_numbers: number;
  grounded_numbers: number;
  unverified_numbers: string[];
  fidelity_score: number;
}

export interface RefreshKpiDelta {
  key: string;
  label: string;
  previous: string;
  current: string;
  delta: number;
  delta_pct: number | null;
  direction: "up" | "down" | "flat";
}

export interface RefreshDiff {
  compared_at: string;
  kpi_deltas: RefreshKpiDelta[];
  new_anomalies: string[];
  resolved_anomalies: string[];
  persistent_count: number;
}

export interface ReportSection {
  id: string;
  title: string;
  kind: "kpi" | "chart" | "table";
  span: "full" | "half";
  sub_query: string;
  stage?: "macro" | "drilldown" | "reflection";
  hypothesis_id?: string;
  status: "loading" | "done" | "error";
  columns?: string[];
  rows?: Array<Record<string, unknown>>;
  row_count?: number;
  truncated?: boolean;
  sql?: string;
  base_sql?: string;
  explanation?: string;
  kpis?: ReportKpiItem[];
  chart?: ChartPayload;
  analytics_summary?: Record<string, unknown>;
  error?: string;
}

export interface ReportPayload {
  report_id: string;
  report_kind?: "standard" | "autonomous_diagnosis";
  saved_report_id?: string;
  knowledge_base_id?: string;
  title: string;
  subtitle?: string;
  scope_note?: string;
  kb_name?: string;
  generated_at?: string;
  last_refreshed_at?: string;
  refresh_elapsed_ms?: number;
  sections: ReportSection[];
  executive_summary?: string;
  key_findings?: string[];
  recommendations?: string[];
  anomalies?: string[];
  hypotheses?: DiagnosticHypothesis[];
  action_items?: DiagnosticActionItem[];
  verification_stats?: VerificationStats;
  reflection_count?: number;
  refresh_diff?: RefreshDiff;
  follow_up_suggestions?: string[];
}

export interface SavedReportSummary {
  id: string;
  knowledge_base_id: string;
  kb_name: string;
  report_kind?: "standard" | "autonomous_diagnosis";
  title: string;
  subtitle: string;
  section_count: number;
  last_refreshed_at: string;
  created_at: string;
  updated_at: string;
}

export interface SavedReportDetail {
  id: string;
  knowledge_base_id: string;
  report: ReportPayload;
  last_refreshed_at: string;
  refresh_elapsed_ms?: number | null;
  created_at: string;
  updated_at: string;
}

export interface MessageFeedbackState {
  id: string;
  rating: "up" | "down";
  status: "pending" | "approved" | "rejected";
  correction_note?: string;
  expected_sql?: string;
}

export interface ChatMessage {
  id: string;
  serverMessageId?: string;
  role: "user" | "assistant";
  content: string;
  streaming?: boolean;
  steps?: AgentStepEvent[];
  toolTraces?: ToolTraceItem[];
  clarification?: ClarificationPayload;
  sqls?: SqlEntry[];
  results?: ResultPayload[];
  chart?: ChartPayload;
  report?: ReportPayload;
  followUpSuggestions?: string[];
  notice?: string;
  suggestedKbs?: SuggestedKbItem[];
  canUploadData?: boolean;
  noticeOriginalQuery?: string;
  error?: string;
  streamDisconnected?: boolean;
  sessionId?: string;
  retryQuery?: string;
  elapsedMs?: number;
  usage?: TokenUsageSummary;
  cacheHit?: boolean;
  lineage?: LineageMeta;
  traceId?: string;
  pythonRuns?: PythonRunItem[];
  feedbackRating?: "up" | "down";
  feedback?: MessageFeedbackState | null;
}

export interface ReportSubscription {
  id: string;
  saved_report_id: string;
  name: string;
  channel_type: "feishu" | "dingtalk" | "wecom" | "webhook" | "email";
  webhook_preview: string;
  has_secret: boolean;
  schedule_kind: "daily" | "weekly" | "interval";
  schedule_time: string;
  schedule_weekday?: number | null;
  interval_minutes: number;
  only_on_anomaly: boolean;
  is_enabled: boolean;
  last_run_at?: string | null;
  next_run_at?: string | null;
  last_status?: "ok" | "skipped" | "error" | null;
  last_error?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ReportDeliveryLog {
  id: string;
  subscription_id: string;
  saved_report_id: string;
  trigger: "scheduled" | "manual";
  status: "ok" | "skipped" | "error";
  summary_text: string;
  error_message?: string | null;
  elapsed_ms: number;
  created_at: string;
}

export interface QueryFeedbackItem {
  id: string;
  knowledge_base_id: string;
  kb_name?: string;
  session_id?: string | null;
  message_id?: string | null;
  user_id?: string | null;
  username: string;
  rating: "up" | "down";
  query_text: string;
  generated_sql: string;
  correction_note: string;
  expected_sql: string;
  status: "pending" | "approved" | "rejected";
  golden_example_id?: string | null;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  created_at: string;
}

export interface QueryFeedbackStats {
  pending_count: number;
  up_count: number;
  down_count: number;
  golden_count: number;
}

export interface QueryFeedbackListResponse {
  stats: QueryFeedbackStats;
  items: QueryFeedbackItem[];
}

export interface GoldenSqlExample {
  id: string;
  knowledge_base_id: string;
  kb_name?: string;
  question: string;
  sql: string;
  business_rule: string;
  source_feedback_id?: string | null;
  created_by?: string | null;
  is_active: boolean;
  hit_count: number;
  created_at: string;
  updated_at: string;
}

export interface SessionSummary {
  id: string;
  title: string;
  knowledge_base_id?: string | null;
  created_at: string;
  updated_at: string;
}

export interface SessionDetail extends SessionSummary {
  messages: Array<{
    id: string;
    role: "user" | "assistant";
    content: string;
    payload?: Record<string, unknown>;
    feedback?: MessageFeedbackState | null;
    created_at: string;
  }>;
}

export interface IngestionJob {
  id: string;
  source_kind: string;
  filename: string;
  status: "queued" | "running" | "succeeded" | "failed";
  stage: string;
  progress: number;
  draft_id?: string | null;
  error_message?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ColumnProfile {
  name: string;
  original_name: string;
  data_type: string;
  role: "pk" | "fk" | "time" | "measure" | "dimension";
  description: string;
  aliases: string[];
  sample_values: unknown[];
  cardinality: number;
  null_ratio: number;
  is_enum_indexed: boolean;
  enum_values: string[];
  references_column_id?: string | null;
}

export interface TableProfile {
  name: string;
  source_name: string;
  role: "fact" | "dimension";
  description: string;
  row_count: number;
  time_column?: string | null;
  min_date?: string | null;
  max_date?: string | null;
  managed_upload?: boolean;
  columns: ColumnProfile[];
}

export interface MetricDraft {
  name: string;
  aliases: string[];
  description: string;
  formula_sql: string;
  dependent_columns: string[];
  is_default: boolean;
}

export interface SuggestedJoin {
  from_column: string;
  to_column: string;
  reason: string;
}

export interface DraftSummary {
  draft_id: string;
  source_kind: string;
  source_name: string;
  datasource_id?: string | null;
  knowledge_base_id?: string | null;
  knowledge_base_name?: string | null;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface DraftDetail {
  draft_id: string;
  source_kind: string;
  source_name: string;
  datasource_id?: string | null;
  status: string;
  publish_mode?: "create" | "append" | "replace";
  knowledge_base_id?: string | null;
  knowledge_base_name: string;
  knowledge_base_description: string;
  tables: TableProfile[];
  metrics: MetricDraft[];
  suggested_joins: SuggestedJoin[];
}

export interface KnowledgeBaseEditorDetail {
  knowledge_base_id: string;
  knowledge_base_name: string;
  knowledge_base_description: string;
  datasource_id: string;
  datasource_kind: string;
  dialect: string;
  tables: TableProfile[];
  metrics: MetricDraft[];
  suggested_joins: SuggestedJoin[];
}

export interface DataSourceSummary {
  id: string;
  name: string;
  kind: string;
  dialect: "postgres" | "mysql" | "starrocks" | "doris" | "clickhouse" | "mssql";
  schema_name: string;
  is_read_only: boolean;
  created_at?: string | null;
}

export interface ExternalDbForm {
  name: string;
  dialect: "postgres" | "mysql" | "starrocks" | "doris" | "clickhouse" | "mssql";
  host: string;
  port: number;
  database: string;
  username: string;
  password: string;
  schema_name?: string;
}

export interface LlmConfigItem {
  id: string;
  name: string;
  provider: string;
  tier: "strong" | "fast";
  base_url: string;
  model_name: string;
  has_api_key: boolean;
  api_key_preview: string;
  temperature: number;
  timeout_seconds: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface LlmEffectiveMeta {
  source: "db" | "env";
  id?: string | null;
  name: string;
  model_name: string;
  base_url: string;
}

export interface LlmConfigListResponse {
  effective: {
    strong: LlmEffectiveMeta;
    fast: LlmEffectiveMeta;
  };
  items: LlmConfigItem[];
}

export interface LlmConfigTestResponse {
  ok: boolean;
  latency_ms: number;
  model_name: string;
  reply_preview: string;
  error?: string | null;
}

export interface AdminActionAuditItem {
  id: string;
  actor_id?: string | null;
  actor_username: string;
  action: string;
  target_type: string;
  target_id: string;
  detail: Record<string, unknown>;
  created_at: string;
}

export interface AdminActionAuditResponse {
  total: number;
  items: AdminActionAuditItem[];
}

export interface PolicyPreviewResponse {
  user: {
    id: string;
    username: string;
    display_name: string;
    role: "admin" | "user";
    department_ids: string[];
  };
  knowledge_base_id: string;
  can_access_kb: boolean;
  rls_rules: Array<{
    table_name: string;
    column_name: string;
    allowed_values: string[];
  }>;
  mask_rules: Array<{
    table_name: string;
    column_name: string;
    strategy: string;
  }>;
  original_sql: string;
  validated_sql: string;
  rewritten_sql: string;
  sample_columns: string[];
  sample_rows: Array<Record<string, unknown>>;
  execution_error?: string | null;
}

export interface ReportFilterOptions {
  knowledge_base_id: string;
  date_columns: Array<{
    column: string;
    label: string;
    tables: string[];
    min_value?: string | null;
    max_value?: string | null;
  }>;
  dimension_columns: Array<{
    column: string;
    label: string;
    tables: string[];
    values: string[];
  }>;
}

export interface ReportFilterResponse {
  sections: ReportSection[];
  applied_count: number;
  elapsed_ms: number;
  filter_summary: string;
}

export interface ReportShareItem {
  id: string;
  token: string;
  saved_report_id: string;
  title: string;
  share_path: string;
  hide_sql: boolean;
  expires_at?: string | null;
  is_revoked: boolean;
  view_count: number;
  created_at: string;
}

export interface SharedReportPayload {
  id: string;
  title: string;
  hide_sql: boolean;
  expires_at?: string | null;
  view_count: number;
  created_at: string;
  report: ReportPayload;
}

export interface SchemaDriftAlert {
  id: string;
  knowledge_base_id: string;
  knowledge_base_name: string;
  severity: "high" | "medium";
  summary: string;
  drift: SchemaDriftReport;
  is_acknowledged: boolean;
  acknowledged_by?: string | null;
  created_at: string;
}

export interface ExtractedMetricCandidate {
  name: string;
  display_name: string;
  business_definition: string;
  sql_expression: string;
  synonyms: string[];
  caveats: string;
}

export interface MetricAlertRule {
  id: string;
  knowledge_base_id: string;
  kb_name?: string;
  name: string;
  metric_label: string;
  sql_query: string;
  value_column?: string | null;
  operator: ">" | ">=" | "<" | "<=" | "==" | "!=";
  threshold: number;
  unit: string;
  severity: "critical" | "warning" | "info";
  channel_type: "feishu" | "dingtalk" | "wecom" | "webhook" | "email";
  target_preview: string;
  has_secret: boolean;
  schedule_kind: "daily" | "weekly" | "interval";
  schedule_time: string;
  schedule_weekday?: number | null;
  interval_minutes: number;
  cooldown_minutes: number;
  is_enabled: boolean;
  last_checked_at?: string | null;
  last_triggered_at?: string | null;
  next_run_at?: string | null;
  last_value?: number | null;
  last_status?: "ok" | "triggered" | "cooldown" | "error" | null;
  last_message?: string | null;
  unread_count: number;
  created_at: string;
  updated_at: string;
}

export interface MetricAlertEvent {
  id: string;
  rule_id: string;
  trigger: "scheduled" | "manual";
  status: "ok" | "triggered" | "cooldown" | "error";
  observed_value?: number | null;
  threshold: number;
  operator: string;
  summary_text: string;
  error_message?: string | null;
  is_acknowledged: boolean;
  elapsed_ms: number;
  created_at: string;
}

export interface MetricAlertSummary {
  unread_triggered: number;
  active_rules: number;
}

// Session Shares (Feature 1)
export interface SessionShareItem {
  id: string;
  session_id: string;
  token: string;
  title: string;
  hide_sql: boolean;
  view_count: number;
  is_revoked: boolean;
  expires_at?: string | null;
  created_at: string;
}

export interface SharedSessionPayload {
  title: string;
  knowledge_base_id?: string | null;
  hide_sql: boolean;
  view_count: number;
  expires_at?: string | null;
  created_at: string;
  messages: Array<{
    id: string;
    role: "user" | "assistant";
    content: string;
    payload?: Record<string, unknown>;
    created_at?: string;
  }>;
}

// Official Metric Versioning (Feature 4B)
export interface MetricVersionItem {
  id: string;
  knowledge_base_id: string;
  version_no: number;
  actor_username: string;
  change_note: string;
  diff_summary: string;
  metric_count: number;
  metrics: Array<{
    id?: string;
    name: string;
    aliases?: string[];
    description?: string;
    formula_sql?: string;
    is_default?: boolean;
  }>;
  created_at: string;
}

// User Analysis Preferences (Feature 4A)
export interface UserPreferences {
  default_time_range: string;
  default_unit: string;
  concise_mode: boolean;
  max_bullets: number | null;
  preferred_dimensions: string[];
  custom_instructions: string;
}

// Online Eval Workbench (Feature 3)
export interface EvalDatasetSummary {
  name: string;
  label: string;
  version: string;
  knowledge_base_id: string;
  total_cases: number;
  gold_sql_cases: number;
}

export interface EvalCaseDetail {
  id: string;
  category: string;
  query: string;
  passed: boolean;
  faithfulness: number;
  latency_ms: number;
  row_count: number;
  sql: string;
  error?: string | null;
}

export interface EvalRunSummary {
  id: string;
  dataset_name: string;
  knowledge_base_id: string;
  model_label: string;
  mode: "sql_ground_truth" | "live_agent";
  status: "running" | "completed" | "failed";
  total_cases: number;
  passed_cases: number;
  pass_rate: number;
  avg_faithfulness: number;
  avg_latency_ms: number;
  total_tokens: number;
  estimated_cost_cny: number;
  created_by: string;
  error_message?: string | null;
  created_at: string;
  completed_at?: string | null;
  details?: EvalCaseDetail[];
}

// Open API Keys (Feature 5)
export interface ApiKeyItem {
  id: string;
  name: string;
  key_prefix: string;
  scopes: string[];
  is_active: boolean;
  expires_at?: string | null;
  last_used_at?: string | null;
  request_count: number;
  created_at: string;
  api_key?: string;
}

export interface KbRouteResult {
  recommended_kb_id: string;
  recommended_kb_name: string;
  confidence: number;
  reason: string;
  switched: boolean;
  candidates: Array<{
    kb_id: string;
    kb_name: string;
    score: number;
    hits: string[];
  }>;
}

export interface ExplainSqlResult {
  sql: string;
  dialect: string;
  elapsed_ms: number;
  has_seq_scan: boolean;
  estimated_rows: number | null;
  estimated_cost: number | null;
  warnings: string[];
  plan_lines: string[];
}

export interface AssistSqlResult {
  action: "explain" | "optimize";
  explanation: string;
  tips: string[];
  suggested_sql: string;
}
