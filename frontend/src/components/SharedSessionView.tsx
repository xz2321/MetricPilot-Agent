import { useEffect, useState } from "react";
import { Bot, Eye, Loader2, ShieldCheck, User } from "lucide-react";
import { fetchSharedSession } from "../lib/api";
import type { ChartPayload, ResultPayload, SharedSessionPayload, SqlEntry } from "../types/api";
import { DataResultPanel } from "./DataResultPanel";
import { MarkdownView } from "./MarkdownView";

export function SharedSessionView({ token }: { token: string }) {
  const [data, setData] = useState<SharedSessionPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    fetchSharedSession(token)
      .then((res) => {
        if (alive) setData(res);
      })
      .catch((err) => {
        if (alive) setError(err instanceof Error ? err.message : "加载分享对话失败");
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [token]);

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 text-slate-500">
        <div className="flex items-center gap-2 text-sm">
          <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
          正在加载分享的分析复盘...
        </div>
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
        <div className="max-w-md rounded-2xl border border-rose-200 bg-white p-6 text-center shadow-sm">
          <div className="text-base font-semibold text-rose-700">无法打开该分享链接</div>
          <p className="mt-2 text-xs text-slate-500">{error || "链接可能已过期或被撤销"}</p>
          <a
            href="/"
            className="mt-4 inline-block rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
          >
            返回 MetricPilot
          </a>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-50 px-4 py-6">
      <div className="mx-auto max-w-4xl space-y-5">
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2 py-0.5 text-[10px] font-medium text-indigo-700">
                <ShieldCheck className="h-3 w-3" />
                MetricPilot 只读复盘分享
              </span>
              <h1 className="mt-2 text-lg font-bold text-slate-900">{data.title}</h1>
              <div className="mt-1 flex flex-wrap items-center gap-3 text-[11px] text-slate-500">
                {data.knowledge_base_id && <span>知识库：{data.knowledge_base_id}</span>}
                <span className="inline-flex items-center gap-1">
                  <Eye className="h-3 w-3" />
                  {data.view_count} 次浏览
                </span>
                {data.hide_sql && <span>已隐藏 SQL 明细</span>}
                {data.expires_at && (
                  <span>有效期至 {new Date(data.expires_at).toLocaleString()}</span>
                )}
              </div>
            </div>
            <a
              href="/"
              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              进入分析台
            </a>
          </div>
        </div>

        <div className="space-y-4">
          {data.messages.map((msg) => {
            if (msg.role === "user") {
              return (
                <div key={msg.id} className="flex justify-end">
                  <div className="flex max-w-[85%] items-start gap-2.5">
                    <div className="rounded-2xl rounded-tr-sm bg-slate-900 px-4 py-2.5 text-sm text-white">
                      {msg.content}
                    </div>
                    <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-slate-200 text-slate-700">
                      <User className="h-4 w-4" />
                    </div>
                  </div>
                </div>
              );
            }
            const payload = (msg.payload || {}) as Record<string, unknown>;
            const rawSqls = Array.isArray(payload.sqls)
              ? (payload.sqls as unknown[]).map((s) =>
                  typeof s === "string" ? { sql: s } : (s as SqlEntry)
                )
              : [];
            const results = Array.isArray(payload.results)
              ? (payload.results as ResultPayload[])
              : [];
            const chart = payload.chart as ChartPayload | undefined;
            return (
              <div key={msg.id} className="flex items-start gap-3">
                <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-indigo-600 text-white">
                  <Bot className="h-4 w-4" />
                </div>
                <div className="min-w-0 flex-1 space-y-3">
                  {Boolean(chart || results.length || (!data.hide_sql && rawSqls.length)) && (
                    <DataResultPanel
                      chart={chart}
                      results={results}
                      sqls={data.hide_sql ? [] : rawSqls}
                    />
                  )}
                  {msg.content && (
                    <div className="rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs">
                      <MarkdownView content={msg.content} />
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
