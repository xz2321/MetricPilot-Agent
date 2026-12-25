import { useEffect, useState } from "react";
import { AlertTriangle, Eye, Loader2, LogIn, Printer, Shield } from "lucide-react";
import { fetchSharedReport } from "../lib/api";
import type { SharedReportPayload } from "../types/api";
import { ReportDashboard } from "./ReportDashboard";

interface SharedReportViewProps {
  token: string;
}

export function SharedReportView({ token }: SharedReportViewProps) {
  const [payload, setPayload] = useState<SharedReportPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    fetchSharedReport(token)
      .then((res) => {
        if (!cancelled) setPayload(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "无法加载该分享报表");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="print:hidden sticky top-0 z-20 border-b border-slate-200 bg-white/95 backdrop-blur-xs">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white">
              <Shield className="h-4 w-4" />
            </div>
            <div>
              <div className="text-sm font-bold text-slate-900">
                MetricPilot · 只读报表分享
              </div>
              {payload && (
                <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                  <span className="inline-flex items-center gap-1">
                    <Eye className="h-3 w-3" />
                    已浏览 {payload.view_count} 次
                  </span>
                  <span>
                    {payload.expires_at
                      ? `有效期至 ${payload.expires_at.slice(0, 10)}`
                      : "长期有效"}
                  </span>
                  {payload.hide_sql && (
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                      已隐藏 SQL 源码
                    </span>
                  )}
                </div>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2">
            {payload && (
              <button
                type="button"
                onClick={() => window.print()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <Printer className="h-3.5 w-3.5" />
                打印 / 导出 PDF
              </button>
            )}
            <a
              href="/"
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
            >
              <LogIn className="h-3.5 w-3.5" />
              前往系统登录
            </a>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-6">
        {loading ? (
          <div className="flex flex-col items-center justify-center gap-2 py-24 text-sm text-slate-500">
            <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
            正在加载分享报表快照...
          </div>
        ) : error ? (
          <div className="mx-auto max-w-md rounded-2xl border border-rose-200 bg-white p-6 text-center shadow-xs">
            <AlertTriangle className="mx-auto h-8 w-8 text-rose-500" />
            <h2 className="mt-3 text-base font-semibold text-slate-900">无法访问该分享链接</h2>
            <p className="mt-1.5 text-xs text-slate-600">{error}</p>
            <a
              href="/"
              className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500"
            >
              返回首页
            </a>
          </div>
        ) : payload ? (
          <ReportDashboard
            report={payload.report}
            isBusy={false}
            readOnly
            onFollowUp={() => {}}
          />
        ) : null}
      </main>
    </div>
  );
}
