import { useState } from "react";
import { Check, Copy, Loader2, Plug, X } from "lucide-react";
import { discoverMcpTools } from "../lib/api";
import type { McpServerConfig, McpToolDef } from "../types/api";

interface McpSettingsModalProps {
  open: boolean;
  onClose: () => void;
  config: McpServerConfig;
  onSave: (cfg: McpServerConfig) => void;
}

export function McpSettingsModal({
  open,
  onClose,
  config,
  onSave,
}: McpSettingsModalProps) {
  const [url, setUrl] = useState(config.url);
  const [token, setToken] = useState(config.token || "");
  const [enabledTools, setEnabledTools] = useState<string[]>(config.enabled_tools);
  const [tools, setTools] = useState<McpToolDef[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copiedEndpoint, setCopiedEndpoint] = useState(false);

  if (!open) return null;

  const serverEndpoint = `${window.location.origin.replace(":5173", ":8000")}/mcp`;

  const handleDiscover = async () => {
    setLoading(true);
    setError(null);
    try {
      const discovered = await discoverMcpTools(url, token);
      setTools(discovered);
      const validNames = new Set(discovered.map((t) => t.name));
      setEnabledTools((prev) => prev.filter((n) => validNames.has(n)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "连接 MCP 服务失败");
    } finally {
      setLoading(false);
    }
  };

  const toggleTool = (name: string) => {
    setEnabledTools((prev) =>
      prev.includes(name) ? prev.filter((t) => t !== name) : [...prev, name]
    );
  };

  const handleSave = () => {
    onSave({
      url: url.trim(),
      token: token.trim() || null,
      enabled_tools: enabledTools,
    });
    onClose();
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-3 backdrop-blur-xs">
      <div className="flex max-h-[88vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <Plug className="h-4 w-4 text-emerald-600" />
            <h2 className="text-base font-semibold text-slate-900">
              双向 MCP 工具连接中心
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5 space-y-5">
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5">
            <div className="text-xs font-semibold text-slate-800">
              MetricPilot 对外 MCP 服务端（Streamable HTTP）
            </div>
            <p className="mt-1 text-[11px] text-slate-500">
              可在 Cursor / Claude Desktop 或其他 Agent 中挂载，调用{" "}
              <code className="font-mono">list_knowledge_bases</code>、
              <code className="font-mono">query_data</code>、
              <code className="font-mono">analyze_question</code> 与{" "}
              <code className="font-mono">kb://&#123;kb_id&#125;/schema</code>。
            </p>
            <div className="mt-2 flex items-center gap-2">
              <code className="flex-1 truncate rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-800">
                {serverEndpoint}
              </code>
              <button
                type="button"
                onClick={async () => {
                  await navigator.clipboard.writeText(serverEndpoint);
                  setCopiedEndpoint(true);
                  setTimeout(() => setCopiedEndpoint(false), 1500);
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                {copiedEndpoint ? (
                  <>
                    <Check className="h-3.5 w-3.5 text-emerald-600" />
                    已复制
                  </>
                ) : (
                  <>
                    <Copy className="h-3.5 w-3.5" />
                    复制
                  </>
                )}
              </button>
            </div>
          </div>

          <div className="space-y-3">
            <div className="text-xs font-semibold text-slate-800">
              挂载外部 MCP 服务（供 MCP ReAct Agent 协同调用）
            </div>

            {error && (
              <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                {error}
              </div>
            )}

            <div className="space-y-2">
              <input
                type="url"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://your-mcp-server/mcp 或 http://localhost:9001/mcp"
                className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs outline-none focus:border-indigo-500"
              />
              <div className="flex gap-2">
                <input
                  type="password"
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                  placeholder="可选 Bearer Token"
                  className="flex-1 rounded-lg border border-slate-200 px-3 py-2 text-xs outline-none focus:border-indigo-500"
                />
                <button
                  type="button"
                  disabled={loading || !url.trim()}
                  onClick={() => void handleDiscover()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-40"
                >
                  {loading && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  发现工具
                </button>
              </div>
            </div>

            {tools.length > 0 && (
              <div className="space-y-1.5 rounded-xl border border-slate-200 p-3">
                <div className="text-[11px] font-medium text-slate-500">
                  勾选允许大模型调用的外部工具：
                </div>
                {tools.map((tool) => (
                  <label
                    key={tool.name}
                    className="flex cursor-pointer items-start gap-2 rounded-lg p-2 hover:bg-slate-50"
                  >
                    <input
                      type="checkbox"
                      checked={enabledTools.includes(tool.name)}
                      onChange={() => toggleTool(tool.name)}
                      className="mt-0.5"
                    />
                    <div className="text-xs">
                      <div className="font-mono font-semibold text-slate-900">
                        {tool.name}
                      </div>
                      <div className="text-[11px] text-slate-500">
                        {tool.description || "无描述"}
                      </div>
                    </div>
                  </label>
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="flex justify-end gap-2 border-t border-slate-200 px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-200 px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            取消
          </button>
          <button
            type="button"
            onClick={handleSave}
            className="rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
          >
            保存配置
          </button>
        </div>
      </div>
    </div>
  );
}
