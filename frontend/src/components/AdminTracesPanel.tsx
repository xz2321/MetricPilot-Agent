import { useEffect, useMemo, useState } from "react";
import { Activity, AlertCircle, CheckCircle2, Loader2, RefreshCw } from "lucide-react";
import { fetchAdminTraces } from "../lib/api";
import type { AdminTracesResponse, TraceSpanItem } from "../types/api";

const AGENT_COLORS: Record<string, string> = {
  api: "bg-slate-600",
  supervisor: "bg-indigo-600",
  sql_agent: "bg-blue-500",
  viz_agent: "bg-emerald-500",
  python_sandbox: "bg-violet-600",
  report_agent: "bg-amber-500",
  autonomous_agent: "bg-fuchsia-600",
  synthesizer: "bg-teal-600",
};

function agentBarColor(agent: string, status: string): string {
  if (status === "error") return "bg-rose-500";
  return AGENT_COLORS[agent] || "bg-indigo-500";
}

function computeDepths(spans: TraceSpanItem[]): Record<string, number> {
  const byId = new Map<string, TraceSpanItem>();
  for (const s of spans) byId.set(s.span_id, s);
  const memo: Record<string, number> = {};
  const depthOf = (span: TraceSpanItem, seen = new Set<string>()): number => {
    if (memo[span.span_id] !== undefined) return memo[span.span_id];
    if (!span.parent_span_id || !byId.has(span.parent_span_id) || seen.has(span.span_id)) {
      memo[span.span_id] = 0;
      return 0;
    }
    seen.add(span.span_id);
    const d = Math.min(5, depthOf(byId.get(span.parent_span_id)!, seen) + 1);
    memo[span.span_id] = d;
    return d;
  };
  for (const s of spans) depthOf(s);
  return memo;
}

export function AdminTracesPanel({
  initialTraceId = null,
}: {
  initialTraceId?: string | null;
} = {}) {
  const [data, setData] = useState<AdminTracesResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(initialTraceId);
  const [selectedSpan, setSelectedSpan] = useState<TraceSpanItem | null>(null);

  useEffect(() => {
    if (initialTraceId) {
      setSelectedTraceId(initialTraceId);
      setSelectedSpan(null);
    }
  }, [initialTraceId]);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchAdminTraces(30);
      setData(res);
      const preferred =
        initialTraceId && res.traces.some((t) => t.trace_id === initialTraceId)
          ? initialTraceId
          : null;
      if (preferred) {
        setSelectedTraceId(preferred);
        setSelectedSpan(null);
      } else if (res.traces.length > 0 && !res.traces.some((t) => t.trace_id === selectedTraceId)) {
        setSelectedTraceId(res.traces[0].trace_id);
        setSelectedSpan(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载链路追踪数据失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const activeTrace = useMemo(
    () => data?.traces.find((t) => t.trace_id === selectedTraceId) || data?.traces[0] || null,
    [data, selectedTraceId]
  );

  const depths = useMemo(
    () => (activeTrace ? computeDepths(activeTrace.spans) : {}),
    [activeTrace]
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-4 py-3">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <Activity className="h-4 w-4 text-indigo-600" />
          <span className="font-semibold text-slate-800">OpenTelemetry 分布式链路追踪</span>
          {data && (
            <>
              <span className="rounded-full bg-slate-100 px-2 py-0.5 font-mono text-[10px] text-slate-600">
                service: {data.service_name}
              </span>
              <span
                className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                  data.otlp_configured
                    ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200"
                    : "bg-indigo-50 text-indigo-700 ring-1 ring-indigo-200"
                }`}
              >
                {data.otlp_configured
                  ? "OTLP 远端导出 + 内置瀑布图"
                  : "内置 RingBuffer 瀑布图（可配 OTEL_EXPORTER_OTLP_ENDPOINT 对接 Jaeger / Langfuse）"}
              </span>
            </>
          )}
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          {loading ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <RefreshCw className="h-3.5 w-3.5" />
          )}
          刷新链路
        </button>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
          {error}
        </div>
      )}

      {!data || data.traces.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-200 bg-white py-12 text-center text-xs text-slate-400">
          {loading
            ? "正在加载链路数据..."
            : "暂无采集到的请求链路。发起一次问数、报表或 Python 建模请求后刷新即可查看瀑布耗时图。"}
        </div>
      ) : (
        <div className="grid gap-4 lg:grid-cols-12">
          <div className="lg:col-span-4 space-y-2 max-h-[520px] overflow-y-auto pr-1">
            {data.traces.map((tr) => {
              const active = activeTrace?.trace_id === tr.trace_id;
              return (
                <button
                  key={tr.trace_id}
                  type="button"
                  onClick={() => {
                    setSelectedTraceId(tr.trace_id);
                    setSelectedSpan(null);
                  }}
                  className={`w-full rounded-xl border p-3 text-left text-xs transition ${
                    active
                      ? "border-indigo-400 bg-indigo-50/50 shadow-2xs"
                      : "border-slate-200 bg-white hover:border-slate-300"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1 font-mono text-[11px] font-semibold text-slate-800">
                      {tr.status === "error" ? (
                        <AlertCircle className="h-3.5 w-3.5 text-rose-500" />
                      ) : (
                        <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />
                      )}
                      {tr.root_name}
                    </span>
                    <span className="font-mono text-[11px] font-semibold text-indigo-700">
                      {tr.total_duration_ms.toFixed(1)} ms
                    </span>
                  </div>
                  <div className="mt-1 truncate text-[11px] text-slate-600">
                    {tr.query_preview || `trace ${tr.trace_id.slice(0, 12)}`}
                  </div>
                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10px] text-slate-400">
                    <span className="font-mono">{tr.trace_id.slice(0, 8)}</span>
                    <span>·</span>
                    <span>{tr.span_count} spans</span>
                    {tr.user && (
                      <>
                        <span>·</span>
                        <span>@{tr.user}</span>
                      </>
                    )}
                    {tr.mode && (
                      <>
                        <span>·</span>
                        <span>{tr.mode}</span>
                      </>
                    )}
                  </div>
                </button>
              );
            })}
          </div>

          <div className="lg:col-span-8 space-y-3">
            {activeTrace && (
              <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2">
                  <div>
                    <div className="text-xs font-semibold text-slate-900">
                      {activeTrace.query_preview || activeTrace.root_name}
                    </div>
                    <div className="mt-0.5 font-mono text-[10px] text-slate-400">
                      Trace ID: {activeTrace.trace_id} · 总耗时{" "}
                      {activeTrace.total_duration_ms.toFixed(2)} ms · {activeTrace.span_count} 个 Span
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-1.5 text-[10px]">
                    {["supervisor", "sql_agent", "viz_agent", "python_sandbox", "synthesizer"].map(
                      (ag) => (
                        <span key={ag} className="inline-flex items-center gap-1 text-slate-500">
                          <span className={`h-2 w-2 rounded-sm ${AGENT_COLORS[ag]}`} />
                          {ag}
                        </span>
                      )
                    )}
                  </div>
                </div>

                <div className="space-y-1.5">
                  {activeTrace.spans.map((span) => {
                    const total = Math.max(1, activeTrace.total_duration_ms);
                    const leftPct = Math.min(98, (span.start_offset_ms / total) * 100);
                    const widthPct = Math.max(1.5, Math.min(100 - leftPct, (span.duration_ms / total) * 100));
                    const depth = depths[span.span_id] || 0;
                    const isPicked = selectedSpan?.span_id === span.span_id;
                    return (
                      <button
                        key={span.span_id}
                        type="button"
                        onClick={() => setSelectedSpan(span)}
                        className={`grid w-full grid-cols-12 items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[11px] transition ${
                          isPicked ? "bg-indigo-50 ring-1 ring-indigo-300" : "hover:bg-slate-50"
                        }`}
                      >
                        <div
                          className="col-span-5 flex items-center gap-1 truncate font-mono text-slate-700"
                          style={{ paddingLeft: `${depth * 14}px` }}
                          title={span.name}
                        >
                          <span
                            className={`h-2 w-2 shrink-0 rounded-full ${agentBarColor(span.agent, span.status)}`}
                          />
                          <span className="truncate">{span.name}</span>
                        </div>
                        <div className="col-span-5 relative h-5 rounded bg-slate-100">
                          <div
                            className={`absolute top-1 h-3 rounded ${agentBarColor(span.agent, span.status)}`}
                            style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                          />
                        </div>
                        <div className="col-span-2 text-right font-mono text-[10px] text-slate-500">
                          {span.duration_ms.toFixed(1)} ms
                        </div>
                      </button>
                    );
                  })}
                </div>

                {selectedSpan && (
                  <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-[11px] space-y-1.5">
                    <div className="flex items-center justify-between font-mono font-semibold text-slate-800">
                      <span>{selectedSpan.name}</span>
                      <span className="text-indigo-700">
                        offset +{selectedSpan.start_offset_ms.toFixed(1)}ms · dur{" "}
                        {selectedSpan.duration_ms.toFixed(2)}ms
                      </span>
                    </div>
                    {selectedSpan.status_message && (
                      <div className="text-rose-600">{selectedSpan.status_message}</div>
                    )}
                    <div className="flex flex-wrap gap-1.5">
                      {Object.entries(selectedSpan.attributes || {}).map(([k, v]) => (
                        <span
                          key={k}
                          className="rounded bg-white px-2 py-0.5 font-mono text-[10px] text-slate-600 ring-1 ring-slate-200"
                        >
                          {k}={String(v)}
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
