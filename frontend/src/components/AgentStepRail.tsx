import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Loader2,
  RefreshCw,
  Wrench,
} from "lucide-react";
import { formatBilingualLabel } from "../lib/labels";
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
  analyst_profiler: "自主画像规划",
  analyst_scanner: "大盘摸底扫描",
  analyst_hypothesizer: "假设推理引擎",
  analyst_verifier: "下钻证伪验证",
  analyst_reflector: "深度反思追查",
  analyst_synthesizer: "诊断报告官",
};

const PHASE_AGENTS = new Set([
  "report_planner",
  "report_synthesizer",
  "analyst_profiler",
  "analyst_scanner",
  "analyst_hypothesizer",
  "analyst_verifier",
  "analyst_reflector",
  "analyst_synthesizer",
]);

interface StepPhaseGroup {
  key: string;
  agent: string;
  label: string;
  items: AgentStepEvent[];
  status: AgentStepEvent["status"];
  intent?: string;
}

function groupStepsByPhase(steps: AgentStepEvent[], streaming: boolean): StepPhaseGroup[] {
  const groups: StepPhaseGroup[] = [];
  const byAgent = new Map<string, StepPhaseGroup>();
  let currentPhaseKey = "";

  for (const s of steps) {
    const effStatus: AgentStepEvent["status"] =
      !streaming && (s.status === "running" || s.status === "retrying") ? "done" : s.status;
    let groupKey: string;
    let groupAgent: string;

    if (PHASE_AGENTS.has(s.agent)) {
      groupKey = s.agent;
      groupAgent = s.agent;
      currentPhaseKey = s.agent;
    } else if (currentPhaseKey) {
      groupKey = currentPhaseKey;
      groupAgent = currentPhaseKey;
    } else {
      groupKey = s.agent;
      groupAgent = s.agent;
    }

    let group = byAgent.get(groupKey);
    if (!group) {
      group = {
        key: groupKey,
        agent: groupAgent,
        label: AGENT_LABELS[groupAgent] || groupAgent,
        items: [],
        status: effStatus,
        intent: s.intent,
      };
      byAgent.set(groupKey, group);
      groups.push(group);
    }
    group.items.push({ ...s, status: effStatus });
    if (s.intent) {
      group.intent = s.intent;
    }
    const statuses = group.items.map((item) => item.status);
    if (statuses.includes("error")) {
      group.status = "error";
    } else if (statuses.includes("running") || statuses.includes("retrying")) {
      group.status = "running";
    } else {
      group.status = "done";
    }
  }
  return groups;
}

export function AgentStepRail({
  steps,
  toolTraces = [],
  streaming = false,
}: AgentStepRailProps) {
  const [expanded, setExpanded] = useState(streaming);
  const [showRawSteps, setShowRawSteps] = useState(false);
  const prevStreamingRef = useRef(streaming);

  useEffect(() => {
    if (prevStreamingRef.current && !streaming) {
      setExpanded(false);
    } else if (!prevStreamingRef.current && streaming) {
      setExpanded(true);
    }
    prevStreamingRef.current = streaming;
  }, [streaming]);

  if (steps.length === 0 && toolTraces.length === 0) return null;

  const doneCount = steps.filter((s) => s.status === "done").length;
  const hasError = steps.some((s) => s.status === "error");
  const builtinCount = toolTraces.filter((t) => t.agent === "builtin_tool").length;
  const mcpCount = toolTraces.length - builtinCount;
  const phaseGroups = groupStepsByPhase(steps, streaming);
  const usePhaseSummary = !showRawSteps && steps.length > 6 && phaseGroups.length >= 2;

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
          {steps.length > 6 && phaseGroups.length >= 2 && (
            <div className="flex items-center justify-between text-[11px] text-slate-500">
              <span>{usePhaseSummary ? `已按 ${phaseGroups.length} 个分析阶段聚合展示` : `已展开全部 ${steps.length} 条子步骤`}</span>
              <button
                type="button"
                onClick={() => setShowRawSteps((v) => !v)}
                className="font-medium text-indigo-600 hover:text-indigo-800"
              >
                {usePhaseSummary ? `查看全部 ${steps.length} 条明细` : "收起为阶段视图"}
              </button>
            </div>
          )}

          {usePhaseSummary ? (
            <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2 lg:grid-cols-3">
              {phaseGroups.map((g) => (
                <div
                  key={g.key}
                  className="flex items-center justify-between gap-2 rounded-lg border border-slate-200/80 bg-white px-2.5 py-1.5 text-[11px]"
                >
                  <div className="flex min-w-0 items-center gap-1.5">
                    {g.status === "running" && (
                      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-indigo-600" />
                    )}
                    {g.status === "done" && (
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
                    )}
                    {g.status === "error" && (
                      <AlertCircle className="h-3.5 w-3.5 shrink-0 text-rose-500" />
                    )}
                    <span className="font-medium text-slate-800">{g.label}</span>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    {g.intent && (
                      <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] text-indigo-700">
                        {formatBilingualLabel(g.intent)}
                      </span>
                    )}
                    <span className="text-[10px] text-slate-400">{g.items.length}步</span>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="space-y-1.5">
            {steps.map((s, idx) => {
              const effectiveStatus =
                !streaming && (s.status === "running" || s.status === "retrying")
                  ? "done"
                  : s.status;
              return (
                <div
                  key={`${s.agent}-${s.step}-${s.sub_query ?? ""}-${idx}`}
                  className="flex items-start gap-2 text-[11px]"
                >
                  {effectiveStatus === "running" && (
                    <Loader2 className="mt-0.5 h-3 w-3 shrink-0 animate-spin text-indigo-600" />
                  )}
                  {effectiveStatus === "done" && (
                    <CheckCircle2 className="mt-0.5 h-3 w-3 shrink-0 text-emerald-600" />
                  )}
                  {effectiveStatus === "retrying" && (
                    <RefreshCw className="mt-0.5 h-3 w-3 shrink-0 animate-spin text-amber-500" />
                  )}
                  {effectiveStatus === "error" && (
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
                        {formatBilingualLabel(s.intent)}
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
              );
            })}
          </div>
          )}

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
