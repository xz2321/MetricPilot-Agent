import { useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Loader2,
  RefreshCw,
  Wrench,
} from "lucide-react";
import type { AgentStepEvent, ToolTraceItem } from "../types/api";

interface AgentStepRailProps {
  steps: AgentStepEvent[];
  toolTraces?: ToolTraceItem[];
  streaming?: boolean;
}

const AGENT_LABELS: Record<string, string> = {
  supervisor: "Supervisor 总控",
  sql_agent: "SQL 专家",
  analysis_agent: "分析与绘图",
  builtin_tool: "内置工具",
  mcp_agent: "MCP ReAct",
  synthesizer: "洞察汇总",
  report_planner: "报表规划师",
  report_worker: "卡片生成器",
  report_synthesizer: "报表汇总",
};

export function AgentStepRail({
  steps,
  toolTraces = [],
  streaming = false,
}: AgentStepRailProps) {
  const [expanded, setExpanded] = useState(streaming);

  if (steps.length === 0 && toolTraces.length === 0) return null;

  const doneCount = steps.filter((s) => s.status === "done").length;
  const hasError = steps.some((s) => s.status === "error");
  const builtinCount = toolTraces.filter((t) => t.agent === "builtin_tool").length;
  const mcpCount = toolTraces.length - builtinCount;

  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50/80 text-xs">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center justify-between px-3 py-2 text-left text-slate-600 hover:text-slate-900"
      >
        <div className="flex items-center gap-2">
          {streaming ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-600" />
          ) : hasError ? (
            <AlertCircle className="h-3.5 w-3.5 text-rose-500" />
          ) : (
            <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
          )}
          <span className="font-medium">
            {streaming
              ? `智能体协同执行中 (${doneCount}/${steps.length})`
              : `智能体执行轨迹 · ${steps.length} 步`}
          </span>
          {builtinCount > 0 && (
            <span className="rounded bg-indigo-100 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700">
              内置工具 {builtinCount} 次
            </span>
          )}
          {mcpCount > 0 && (
            <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-medium text-emerald-700">
              MCP 工具 {mcpCount} 次
            </span>
          )}
        </div>
        {expanded ? (
          <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
        )}
      </button>

      {expanded && (
        <div className="border-t border-slate-200 px-3 py-2.5 space-y-2">
          <div className="space-y-1.5">
            {steps.map((s, idx) => (
              <div
                key={`${s.agent}-${s.step}-${s.sub_query ?? ""}-${idx}`}
                className="flex items-start gap-2 text-[11px]"
              >
                {s.status === "running" && (
                  <Loader2 className="mt-0.5 h-3 w-3 shrink-0 animate-spin text-indigo-600" />
                )}
                {s.status === "done" && (
                  <CheckCircle2 className="mt-0.5 h-3 w-3 shrink-0 text-emerald-600" />
                )}
                {s.status === "retrying" && (
                  <RefreshCw className="mt-0.5 h-3 w-3 shrink-0 animate-spin text-amber-500" />
                )}
                {s.status === "error" && (
                  <AlertCircle className="mt-0.5 h-3 w-3 shrink-0 text-rose-500" />
                )}
                <div className="min-w-0 flex-1">
                  <span className="mr-1.5 rounded bg-white px-1.5 py-0.5 font-medium text-slate-700 ring-1 ring-slate-200">
                    {AGENT_LABELS[s.agent] || s.agent}
                  </span>
                  <span className="text-slate-700">{s.step}</span>
                  {s.sub_query && (
                    <span className="ml-1.5 text-slate-400">· {s.sub_query}</span>
                  )}
                  {s.intent && (
                    <span className="ml-1.5 rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] text-indigo-700">
                      {s.intent}
                    </span>
                  )}
                  {s.model_tier && (
                    <span
                      className={`ml-1.5 rounded px-1.5 py-0.5 text-[10px] font-medium ${
                        s.model_tier === "strong"
                          ? "bg-purple-50 text-purple-700"
                          : "bg-emerald-50 text-emerald-700"
                      }`}
                    >
                      {s.model_tier === "strong" ? "强模型" : "快模型"}
                    </span>
                  )}
                </div>
              </div>
            ))}
          </div>

          {toolTraces.length > 0 && (
            <div className="border-t border-slate-200 pt-2 space-y-1.5">
              {toolTraces.map((trace, idx) => (
                <div
                  key={`${trace.name}-${idx}`}
                  className="rounded-lg border border-slate-200 bg-white p-2 text-[11px]"
                >
                  <div className="flex items-center gap-1.5 font-medium text-slate-800">
                    <Wrench
                      className={`h-3 w-3 ${
                        trace.agent === "builtin_tool"
                          ? "text-indigo-600"
                          : "text-emerald-600"
                      }`}
                    />
                    <span>{trace.name}</span>
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                        trace.agent === "builtin_tool"
                          ? "bg-indigo-50 text-indigo-700"
                          : "bg-emerald-50 text-emerald-700"
                      }`}
                    >
                      {trace.agent === "builtin_tool" ? "内置" : "MCP"}
                    </span>
                    {trace.is_error && (
                      <span className="rounded bg-rose-50 px-1.5 py-0.5 text-[10px] text-rose-600">
                        失败
                      </span>
                    )}
                  </div>
                  <pre className="mt-1 overflow-x-auto text-[10px] text-slate-500">
                    {JSON.stringify(trace.args)}
                  </pre>
                  {trace.result && (
                    <div className="mt-1 max-h-24 overflow-y-auto rounded bg-slate-50 p-1.5 font-mono text-[10px] text-slate-600">
                      {trace.result}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
