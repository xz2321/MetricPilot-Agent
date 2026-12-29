import type { McpServerConfig } from "../types/api";

const MCP_KEY = "metricpilot.mcp.v1";
const KB_KEY = "metricpilot.kb.v1";

export function loadMcpConfig(): McpServerConfig {
  try {
    const raw = localStorage.getItem(MCP_KEY);
    if (!raw) return { url: "", token: "", enabled_tools: [] };
    const parsed = JSON.parse(raw) as Partial<McpServerConfig>;
    return {
      url: typeof parsed.url === "string" ? parsed.url : "",
      token: typeof parsed.token === "string" ? parsed.token : "",
      enabled_tools: Array.isArray(parsed.enabled_tools)
        ? parsed.enabled_tools.filter((x): x is string => typeof x === "string")
        : [],
    };
  } catch {
    return { url: "", token: "", enabled_tools: [] };
  }
}

export function saveMcpConfig(config: McpServerConfig): void {
  localStorage.setItem(MCP_KEY, JSON.stringify(config));
}

export function loadSelectedKbId(): string {
  try {
    return localStorage.getItem(KB_KEY) || "retail_demo";
  } catch {
    return "retail_demo";
  }
}

export function saveSelectedKbId(kbId: string): void {
  localStorage.setItem(KB_KEY, kbId);
}

function mcpSelectedKey(userId: string): string {
  return `metricpilot.mcp_selected.v2.${userId || "anon"}`;
}

export function loadSelectedMcpIds(userId: string): string[] {
  try {
    const raw = localStorage.getItem(mcpSelectedKey(userId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed)
      ? parsed.filter((x): x is string => typeof x === "string")
      : [];
  } catch {
    return [];
  }
}

export function saveSelectedMcpIds(userId: string, ids: string[]): void {
  try {
    localStorage.setItem(mcpSelectedKey(userId), JSON.stringify(ids));
  } catch {
    // ignore storage quota errors
  }
}

function mcpToolsKey(userId: string): string {
  return `metricpilot.mcp_tools.v3.${userId || "anon"}`;
}

export function loadSelectedMcpTools(userId: string): Record<string, string[]> {
  try {
    const raw = localStorage.getItem(mcpToolsKey(userId));
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    const result: Record<string, string[]> = {};
    for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) {
      if (Array.isArray(v)) {
        result[k] = v.filter((x): x is string => typeof x === "string");
      }
    }
    return result;
  } catch {
    return {};
  }
}

export function saveSelectedMcpTools(
  userId: string,
  map: Record<string, string[]>
): void {
  try {
    localStorage.setItem(mcpToolsKey(userId), JSON.stringify(map));
  } catch {
    // ignore storage quota errors
  }
}

export interface SavedPromptTemplate {
  id: string;
  kbId: string;
  title: string;
  prompt: string;
  createdAt: string;
}

function promptTemplatesKey(userId: string): string {
  return `metricpilot.prompt_templates.v1.${userId || "anon"}`;
}

export function loadPromptTemplates(userId: string): SavedPromptTemplate[] {
  try {
    const raw = localStorage.getItem(promptTemplatesKey(userId));
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is SavedPromptTemplate =>
        Boolean(item) &&
        typeof item === "object" &&
        typeof (item as SavedPromptTemplate).id === "string" &&
        typeof (item as SavedPromptTemplate).kbId === "string" &&
        typeof (item as SavedPromptTemplate).title === "string" &&
        typeof (item as SavedPromptTemplate).prompt === "string"
    );
  } catch {
    return [];
  }
}

export function savePromptTemplates(
  userId: string,
  templates: SavedPromptTemplate[]
): void {
  try {
    localStorage.setItem(promptTemplatesKey(userId), JSON.stringify(templates));
  } catch {
    // ignore storage quota errors
  }
}

export interface SqlHistoryItem {
  id: string;
  kbId: string;
  sql: string;
  rowCount: number;
  elapsedMs: number;
  executedAt: string;
}

function sqlHistoryKey(userId: string): string {
  return `metricpilot.sql_history.v1.${userId || "anon"}`;
}

export function loadSqlHistory(userId: string): SqlHistoryItem[] {
  try {
    const raw = localStorage.getItem(sqlHistoryKey(userId));
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    return Array.isArray(parsed) ? (parsed as SqlHistoryItem[]) : [];
  } catch {
    return [];
  }
}

export function saveSqlHistory(userId: string, items: SqlHistoryItem[]): void {
  try {
    localStorage.setItem(sqlHistoryKey(userId), JSON.stringify(items.slice(0, 30)));
  } catch {
    // ignore storage quota errors
  }
}

const AUTO_ROUTE_KB_KEY = "metricpilot.auto_route_kb.v1";

export function loadAutoRouteKb(): boolean {
  try {
    return localStorage.getItem(AUTO_ROUTE_KB_KEY) === "1";
  } catch {
    return false;
  }
}

export function saveAutoRouteKb(enabled: boolean): void {
  try {
    localStorage.setItem(AUTO_ROUTE_KB_KEY, enabled ? "1" : "0");
  } catch {
    // ignore storage quota errors
  }
}
