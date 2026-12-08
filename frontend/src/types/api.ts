export interface HealthStatus {
  status: string;
  database: string;
  embedding_provider: string;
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
}

export interface KnowledgeBaseCatalog {
  id: string;
  name: string;
  description: string;
  dialect: string;
  tables: Array<{
    id: string;
    name: string;
    role: string;
    description: string;
    row_count: number;
    time_column?: string | null;
    min_date?: string | null;
    max_date?: string | null;
  }>;
  metrics: Array<{
    id: string;
    name: string;
    aliases: string[];
    description: string;
    formula_sql: string;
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

export interface AgentStepEvent {
  agent: string;
  step: string;
  status: "running" | "done" | "retrying" | "error";
  sub_query?: string;
  intent?: string;
  ambiguity_level?: string;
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
  chart_type: "line" | "bar" | "dual_axis" | "pie" | "grouped_bar" | "table_only";
  title: string;
  option: Record<string, unknown>;
}

export type SseEvent =
  | { type: "agent_step"; agent?: string; step?: string; status?: "running" | "done" | "retrying" | "error"; sub_query?: string; intent?: string; ambiguity_level?: string }
  | { type: "step"; step?: string; status?: "running" | "done" | "retrying" | "error" }
  | { type: "sql"; sql: string; explanation?: string; sub_query?: string; retry?: number }
  | { type: "result"; columns: string[]; rows: Array<Record<string, unknown>>; row_count: number; truncated: boolean; row_limit?: number; sql?: string; sub_query?: string }
  | { type: "chart"; chart_type: ChartPayload["chart_type"]; title: string; option: Record<string, unknown> }
  | { type: "analytics"; summary: Record<string, unknown> }
  | { type: "tool_call"; agent?: string; name: string; args: Record<string, unknown> }
  | { type: "tool_result"; agent?: string; name: string; result: string; is_error?: boolean }
  | { type: "clarification"; question: string; options: string[]; round: number; session_id: string }
  | { type: "answer"; message: string; follow_up_suggestions?: string[] }
  | { type: "notice"; message: string }
  | { type: "error"; message: string }
  | { type: "done"; session_id?: string; elapsed_ms?: number };

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  streaming?: boolean;
  steps?: AgentStepEvent[];
  toolTraces?: ToolTraceItem[];
  clarification?: ClarificationPayload;
  sqls?: SqlEntry[];
  results?: ResultPayload[];
  chart?: ChartPayload;
  followUpSuggestions?: string[];
  notice?: string;
  error?: string;
  elapsedMs?: number;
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
  dialect: "postgres" | "mysql";
  schema_name: string;
  is_read_only: boolean;
  created_at?: string | null;
}

export interface ExternalDbForm {
  name: string;
  dialect: "postgres" | "mysql";
  host: string;
  port: number;
  database: string;
  username: string;
  password: string;
  schema_name?: string;
}
