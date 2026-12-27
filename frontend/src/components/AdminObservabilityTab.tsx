import { useEffect, useState } from "react";
import {
  Activity,
  Check,
  Copy,
  Gauge,
  Loader2,
  RefreshCw,
  Save,
  ShieldAlert,
  Trash2,
  Zap,
} from "lucide-react";
import {
  adminUpdateUser,
  clearAdminQueryCache,
  fetchAdminObservability,
} from "../lib/api";
import type { KnowledgeBaseSummary, ObservabilityDashboard } from "../types/api";
import { AdminTracesPanel } from "./AdminTracesPanel";

interface AdminObservabilityTabProps {
  knowledgeBases?: KnowledgeBaseSummary[];
  initialSubTab?: "metrics" | "traces";
  initialTraceId?: string | null;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

function formatUptime(sec: number): string {
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${sec % 60}s`;
  return `${sec}s`;
}

export function AdminObservabilityTab({
  knowledgeBases = [],
  initialSubTab = "metrics",
  initialTraceId = null,
  onError,
  onNotice,
}: AdminObservabilityTabProps) {
  const [days, setDays] = useState(7);
  const [subTab, setSubTab] = useState<"metrics" | "traces">(initialSubTab);

  useEffect(() => {
    setSubTab(initialSubTab);
  }, [initialSubTab]);
  const [data, setData] = useState<ObservabilityDashboard | null>(null);
  const [loading, setLoading] = useState(false);
  const [quotaDrafts, setQuotaDrafts] = useState<Record<string, string>>({});
  const [savingUserId, setSavingUserId] = useState<string | null>(null);
  const [copiedMetrics, setCopiedMetrics] = useState(false);
  const [clearKbId, setClearKbId] = useState("");
  const [clearingCache, setClearingCache] = useState(false);

  const load = async (targetDays = days) => {
    setLoading(true);
    try {
      const res = await fetchAdminObservability(targetDays);
      setData(res);
      const drafts: Record<string, string> = {};
      for (const u of res.top_users) {
        drafts[u.user_id] =
          u.daily_token_quota !== null && u.daily_token_quota !== undefined
            ? String(u.daily_token_quota)
            : "";
      }
      setQuotaDrafts(drafts);
    } catch (err) {
      onError(err instanceof Error ? err.message : "加载成本与监控数据失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load(days);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days]);

  const handleSaveQuota = async (userId: string, username: string) => {
    const raw = (quotaDrafts[userId] ?? "").trim();
    setSavingUserId(userId);
    onError(null);
    onNotice(null);
    try {
      if (raw === "") {
        await adminUpdateUser(userId, { clear_daily_token_quota: true });
        onNotice(`已将「${username}」的配额恢复为跟随全局默认`);
      } else {
        const parsed = Number(raw);
        if (!Number.isFinite(parsed) || parsed < 0) {
          onError("每日 Token 配额须为非负整数（0 表示不限制）");
          return;
        }
        await adminUpdateUser(userId, { daily_token_quota: Math.floor(parsed) });
        onNotice(
          parsed === 0
            ? `已取消「${username}」的每日 Token 配额限制`
            : `已将「${username}」的每日配额设为 ${Math.floor(parsed).toLocaleString()} tokens`
        );
      }
      await load(days);
    } catch (err) {
      onError(err instanceof Error ? err.message : "保存配额失败");
    } finally {
      setSavingUserId(null);
    }
  };

  const metricsUrl = `${window.location.origin}/metrics`;
  const handleCopyMetrics = () => {
    void navigator.clipboard.writeText(metricsUrl).then(() => {
      setCopiedMetrics(true);
      window.setTimeout(() => setCopiedMetrics(false), 1800);
    });
  };

  const handleClearCache = async () => {
    const targetName = clearKbId
      ? knowledgeBases.find((k) => k.id === clearKbId)?.name || clearKbId
      : "全部知识库";
    if (!window.confirm(`确定清空「${targetName}」的热点问数缓存吗？`)) return;
    setClearingCache(true);
    onError(null);
    onNotice(null);
    try {
      const res = await clearAdminQueryCache(clearKbId || null);
      if (res.scope === "kb") {
        onNotice(
          `已清空知识库「${targetName}」的热点缓存（释放 ${res.cleared_memory_entries} 条本地条目，并递增缓存版本）`
        );
      } else {
        onNotice(
          `已清空全部热点缓存（释放 ${res.cleared_memory_entries} 条本地条目，并递增全部知识库缓存版本）`
        );
      }
      await load(days);
    } catch (err) {
      onError(err instanceof Error ? err.message : "清空热点缓存失败");
    } finally {
      setClearingCache(false);
    }
  };

  if (subTab === "traces") {
    return (
      <div className="space-y-4">
        <div className="inline-flex items-center gap-1 rounded-lg bg-slate-100 p-1">
          <button
            type="button"
            onClick={() => setSubTab("metrics")}
            className="rounded-md px-3 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
          >
            成本与监控
          </button>
          <button
            type="button"
            onClick={() => setSubTab("traces")}
            className="rounded-md bg-white px-3 py-1 text-xs font-medium text-indigo-700 shadow-2xs"
          >
            链路追踪 (OTel)
          </button>
        </div>
        <AdminTracesPanel initialTraceId={initialTraceId} />
      </div>
    );
  }

  if (loading && !data) {
    return (
      <div className="flex items-center justify-center py-12 text-xs text-slate-400">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        正在加载成本与可观测性指标...
      </div>
    );
  }

  if (!data) return null;

  const { summary, daily_trend, top_users, top_kbs, runtime, cache } = data;
  const maxTrendTokens = Math.max(1, ...daily_trend.map((d) => d.tokens));
  const maxTrendQueries = Math.max(1, ...daily_trend.map((d) => d.queries));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex items-center gap-1 rounded-lg bg-slate-100 p-1">
            <button
              type="button"
              onClick={() => setSubTab("metrics")}
              className="rounded-md bg-white px-3 py-1 text-xs font-medium text-indigo-700 shadow-2xs"
            >
              成本与监控
            </button>
            <button
              type="button"
              onClick={() => setSubTab("traces")}
              className="rounded-md px-3 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
            >
              链路追踪 (OTel)
            </button>
          </div>
          <div className="inline-flex items-center gap-1 rounded-lg bg-slate-100 p-1">
            {[7, 14, 30].map((d) => (
              <button
                key={d}
                type="button"
                onClick={() => setDays(d)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                  days === d ? "bg-white text-indigo-700 shadow-2xs" : "text-slate-600"
                }`}
              >
                近 {d} 天
              </button>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={handleCopyMetrics}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-mono text-[11px] text-slate-600 hover:bg-slate-50"
            title="复制 Prometheus 抓取端点（可接入 Grafana）"
          >
            {copiedMetrics ? (
              <Check className="h-3.5 w-3.5 text-emerald-600" />
            ) : (
              <Copy className="h-3.5 w-3.5 text-slate-400" />
            )}
            <span>/metrics</span>
            {summary.metrics_protected && (
              <span className="rounded bg-emerald-50 px-1 py-0.5 font-sans text-[10px] text-emerald-700">
                Bearer 鉴权
              </span>
            )}
          </button>
          <button
            type="button"
            onClick={() => void load(days)}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            刷新
          </button>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
        <div className="rounded-xl border border-indigo-200 bg-indigo-50/40 p-3">
          <div className="text-[11px] text-indigo-700">今日 Token / 预估费用</div>
          <div className="mt-1 text-base font-bold text-indigo-950">
            {summary.today_tokens.toLocaleString()}
          </div>
          <div className="text-[10px] text-indigo-600">
            约 ¥{summary.today_cost_cny.toFixed(4)} · {summary.today_queries} 次问数
          </div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-3">
          <div className="text-[11px] text-slate-500">近 {summary.days} 天累计</div>
          <div className="mt-1 text-base font-bold text-slate-900">
            {summary.period_tokens.toLocaleString()}
          </div>
          <div className="text-[10px] text-slate-500">
            约 ¥{summary.period_cost_cny.toFixed(4)} · {summary.period_queries} 次
          </div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-3">
          <div className="text-[11px] text-slate-500">耗时中位 / P95</div>
          <div className="mt-1 text-base font-bold text-slate-900">
            {(summary.p50_ms / 1000).toFixed(2)}s
            <span className="mx-1 text-xs font-normal text-slate-400">/</span>
            {(summary.p95_ms / 1000).toFixed(2)}s
          </div>
          <div className="text-[10px] text-slate-500">失败率 {summary.error_rate}%</div>
        </div>
        <div className="rounded-xl border border-amber-200 bg-amber-50/40 p-3">
          <div className="text-[11px] text-amber-700">慢 SQL / LLM 异常</div>
          <div className="mt-1 text-base font-bold text-amber-900">
            {runtime.slow_sql_count}
            <span className="mx-1 text-xs font-normal text-amber-400">/</span>
            {runtime.llm_error_count}
          </div>
          <div className="text-[10px] text-amber-700">
            阈值 ≥ {summary.slow_sql_threshold_ms}ms · 限额拦截 {runtime.quota_rejections}
          </div>
        </div>
        <div className="rounded-xl border border-emerald-200 bg-emerald-50/40 p-3">
          <div className="text-[11px] text-emerald-700">活跃流式 / 运行时长</div>
          <div className="mt-1 text-base font-bold text-emerald-900">
            {runtime.active_chat_streams}
          </div>
          <div className="text-[10px] text-emerald-700">
            已运行 {formatUptime(runtime.uptime_seconds)} · HTTP P95 {runtime.http_p95_ms}ms
          </div>
        </div>
      </div>

      {/* Query Cache Management */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3">
        <div className="flex flex-wrap items-center gap-2.5 text-xs">
          <span className="inline-flex items-center gap-1.5 font-semibold text-slate-800">
            <Zap className="h-3.5 w-3.5 text-amber-500" />
            热点问数缓存
          </span>
          <span
            className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
              cache?.enabled === false
                ? "bg-slate-100 text-slate-500"
                : "bg-emerald-50 text-emerald-700"
            }`}
          >
            {cache?.enabled === false
              ? "已关闭"
              : cache?.backend === "redis"
                ? "Redis 共享"
                : "进程内存"}
          </span>
          <span className="text-[11px] text-slate-500">
            TTL {cache?.ttl_seconds ?? 300}s · 本地条目{" "}
            <strong className="font-mono text-slate-700">
              {cache?.memory_entries ?? 0}/{cache?.max_entries ?? 256}
            </strong>{" "}
            · 命中{" "}
            <strong className="font-mono text-slate-700">
              {runtime.cache_hits ?? 0}
            </strong>{" "}
            次（命中率 {runtime.cache_hit_rate ?? 0}%）
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={clearKbId}
            onChange={(e) => setClearKbId(e.target.value)}
            className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-700 focus:border-indigo-400 focus:bg-white focus:outline-none"
            aria-label="选择要清理缓存的知识库"
          >
            <option value="">全部知识库</option>
            {knowledgeBases.map((kb) => (
              <option key={kb.id} value={kb.id}>
                {kb.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={clearingCache}
            onClick={() => void handleClearCache()}
            className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-700 transition hover:bg-rose-100 disabled:opacity-50"
          >
            {clearingCache ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Trash2 className="h-3.5 w-3.5" />
            )}
            清空缓存
          </button>
        </div>
      </div>

      {/* Daily Trend */}
      <div className="rounded-xl border border-slate-200 bg-white p-4">
        <div className="mb-3 flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
            <Gauge className="h-3.5 w-3.5 text-indigo-600" />
            近 {summary.days} 天 Token 消耗趋势
          </div>
          <span className="text-[10px] text-slate-400">
            全局默认配额：
            {summary.default_daily_token_quota > 0
              ? `${summary.default_daily_token_quota.toLocaleString()} / 天`
              : "不限制"}
          </span>
        </div>
        <div className="flex h-28 items-end gap-1.5">
          {daily_trend.map((pt) => {
            const pct =
              pt.tokens > 0
                ? Math.max(8, Math.round((pt.tokens / maxTrendTokens) * 100))
                : pt.queries > 0
                  ? Math.max(6, Math.round((pt.queries / maxTrendQueries) * 40))
                  : 3;
            return (
              <div
                key={pt.date}
                className="group flex flex-1 flex-col items-center gap-1"
                title={`${pt.date}：${pt.tokens.toLocaleString()} tokens · ¥${pt.cost_cny.toFixed(4)} · ${pt.queries} 次（失败 ${pt.errors}）`}
              >
                <div className="flex h-20 w-full items-end">
                  <div
                    className={`w-full rounded-t transition ${
                      pt.errors > 0
                        ? "bg-amber-400 group-hover:bg-amber-500"
                        : pt.tokens > 0
                          ? "bg-indigo-500 group-hover:bg-indigo-600"
                          : pt.queries > 0
                            ? "bg-indigo-200"
                            : "bg-slate-100"
                    }`}
                    style={{ height: `${pct}%` }}
                  />
                </div>
                <span className="text-[9px] text-slate-400">{pt.date.slice(5)}</span>
              </div>
            );
          })}
        </div>
      </div>

      {/* Per-user cost & quota management */}
      <div className="rounded-xl border border-slate-200 bg-white overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-100 px-4 py-2.5">
          <div className="text-xs font-semibold text-slate-800">
            用户 Token 消耗与每日配额管理（0=不限，留空=跟随全局）
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-100 text-xs">
            <thead className="bg-slate-50 text-left text-[11px] text-slate-500">
              <tr>
                <th className="px-3 py-2 font-medium">用户</th>
                <th className="px-3 py-2 text-right font-medium">问数次数</th>
                <th className="px-3 py-2 text-right font-medium">今日 Tokens</th>
                <th className="px-3 py-2 text-right font-medium">近 {summary.days} 天 Tokens</th>
                <th className="px-3 py-2 text-right font-medium">预估费用</th>
                <th className="px-3 py-2 text-right font-medium">每日 Token 配额</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {top_users.map((u) => (
                <tr key={u.user_id} className="hover:bg-slate-50/70">
                  <td className="px-3 py-2 font-medium text-slate-800">{u.username}</td>
                  <td className="px-3 py-2 text-right font-mono text-slate-600">{u.queries}</td>
                  <td className="px-3 py-2 text-right font-mono text-slate-700">
                    {u.today_tokens.toLocaleString()}
                  </td>
                  <td className="px-3 py-2 text-right font-mono text-slate-700">
                    {u.period_tokens.toLocaleString()}
                  </td>
                  <td className="px-3 py-2 text-right font-mono text-indigo-700">
                    ¥{u.estimated_cost_cny.toFixed(4)}
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex items-center justify-end gap-1.5">
                      <input
                        type="number"
                        min={0}
                        value={quotaDrafts[u.user_id] ?? ""}
                        onChange={(e) =>
                          setQuotaDrafts((prev) => ({
                            ...prev,
                            [u.user_id]: e.target.value,
                          }))
                        }
                        placeholder="全局默认"
                        className="w-24 rounded-md border border-slate-200 px-2 py-1 text-right font-mono text-[11px] outline-none focus:border-indigo-500"
                      />
                      <button
                        type="button"
                        disabled={savingUserId === u.user_id}
                        onClick={() => void handleSaveQuota(u.user_id, u.username)}
                        className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] text-slate-700 hover:border-indigo-300 hover:text-indigo-700 disabled:opacity-50"
                      >
                        {savingUserId === u.user_id ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <Save className="h-3 w-3" />
                        )}
                        保存
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Bottom 2 columns: KB cost ranking & Runtime metrics */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <div className="rounded-xl border border-slate-200 bg-white p-3.5">
          <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-slate-800">
            <Activity className="h-3.5 w-3.5 text-emerald-600" />
            知识库成本排行
          </div>
          {top_kbs.length === 0 ? (
            <div className="py-4 text-center text-[11px] text-slate-400">暂无查询记录</div>
          ) : (
            <div className="space-y-1.5 text-xs">
              {top_kbs.slice(0, 6).map((kb) => (
                <div
                  key={kb.knowledge_base_id}
                  className="flex items-center justify-between rounded-md bg-slate-50 px-2.5 py-1.5"
                >
                  <span className="truncate font-mono text-[11px] text-slate-700">
                    {kb.knowledge_base_id}
                  </span>
                  <span className="shrink-0 font-mono text-[11px] text-slate-600">
                    {kb.period_tokens.toLocaleString()} tok · ¥{kb.estimated_cost_cny.toFixed(4)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-3.5">
          <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-slate-800">
            <ShieldAlert className="h-3.5 w-3.5 text-amber-600" />
            进程实时指标（Prometheus）
          </div>
          <div className="grid grid-cols-2 gap-2 text-[11px]">
            <div className="rounded-md bg-slate-50 px-2.5 py-1.5">
              <div className="text-slate-400">HTTP 请求 / 5xx</div>
              <div className="font-mono font-semibold text-slate-800">
                {runtime.http_total_requests} / {runtime.http_5xx_count}
              </div>
            </div>
            <div className="rounded-md bg-slate-50 px-2.5 py-1.5">
              <div className="text-slate-400">SQL 执行 / P95</div>
              <div className="font-mono font-semibold text-slate-800">
                {runtime.sql_total_executions} / {runtime.sql_p95_ms}ms
              </div>
            </div>
            <div className="rounded-md bg-slate-50 px-2.5 py-1.5">
              <div className="text-slate-400">LLM 调用 / Tokens</div>
              <div className="font-mono font-semibold text-slate-800">
                {runtime.llm_total_calls} / {runtime.llm_total_tokens.toLocaleString()}
              </div>
            </div>
            <div className="rounded-md bg-slate-50 px-2.5 py-1.5">
              <div className="text-slate-400">进程累计预估费用</div>
              <div className="font-mono font-semibold text-indigo-700">
                ¥{runtime.llm_total_cost_cny.toFixed(4)}
              </div>
            </div>
          </div>
          {Object.keys(runtime.llm_error_breakdown).length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {Object.entries(runtime.llm_error_breakdown).map(([k, v]) => (
                <span
                  key={k}
                  className="rounded bg-rose-50 px-1.5 py-0.5 font-mono text-[10px] text-rose-700"
                >
                  {k}: {v}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
