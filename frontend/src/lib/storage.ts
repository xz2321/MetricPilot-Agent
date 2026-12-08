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
