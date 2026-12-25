import { Copy, RotateCcw, Trash2, X } from "lucide-react";
import type { ReportFilterOptions, ReportShareItem } from "../types/api";

interface ReportFilterBarProps {
  filterOptions: ReportFilterOptions | null;
  filterDateStart: string;
  filterDateEnd: string;
  filterDims: Record<string, string>;
  filterBusy: boolean;
  onDateStartChange: (val: string) => void;
  onDateEndChange: (val: string) => void;
  onDimChange: (col: string, val: string) => void;
  onApplyPreset: (preset: "all" | "7d" | "30d" | "month") => void;
  onApplyFilters: () => void;
  onResetFilters: () => void;
}

export function ReportFilterBar({
  filterOptions,
  filterDateStart,
  filterDateEnd,
  filterDims,
  filterBusy,
  onDateStartChange,
  onDateEndChange,
  onDimChange,
  onApplyPreset,
  onApplyFilters,
  onResetFilters,
}: ReportFilterBarProps) {
  return (
    <div className="print:hidden rounded-xl border border-indigo-200 bg-white p-3 shadow-2xs space-y-2.5">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="font-semibold text-slate-700">快捷日期：</span>
        {(
          [
            ["all", "全部"],
            ["7d", "近 7 天"],
            ["30d", "近 30 天"],
            ["month", "本月"],
          ] as const
        ).map(([k, lbl]) => (
          <button
            key={k}
            type="button"
            onClick={() => onApplyPreset(k)}
            className="rounded-md border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 hover:border-indigo-300 hover:text-indigo-700"
          >
            {lbl}
          </button>
        ))}
        <input
          type="date"
          value={filterDateStart}
          onChange={(e) => onDateStartChange(e.target.value)}
          className="rounded-md border border-slate-200 px-2 py-1 text-[11px] outline-none focus:border-indigo-500"
        />
        <span className="text-slate-400">至</span>
        <input
          type="date"
          value={filterDateEnd}
          onChange={(e) => onDateEndChange(e.target.value)}
          className="rounded-md border border-slate-200 px-2 py-1 text-[11px] outline-none focus:border-indigo-500"
        />
        {(filterOptions?.dimension_columns || []).slice(0, 2).map((dim) => (
          <select
            key={dim.column}
            value={filterDims[dim.column] || ""}
            onChange={(e) => onDimChange(dim.column, e.target.value)}
            className="rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] outline-none focus:border-indigo-500"
          >
            <option value="">{dim.label || dim.column}：全部</option>
            {dim.values.map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
        ))}
        <div className="ml-auto flex items-center gap-1.5">
          <button
            type="button"
            onClick={onResetFilters}
            className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
          >
            <RotateCcw className="h-3 w-3" />
            重置
          </button>
          <button
            type="button"
            disabled={filterBusy}
            onClick={onApplyFilters}
            className="rounded-md bg-indigo-600 px-3 py-1 text-[11px] font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            {filterBusy ? "筛选中..." : "应用筛选"}
          </button>
        </div>
      </div>
    </div>
  );
}

interface ReportShareModalProps {
  shares: ReportShareItem[];
  shareExpiryDays: number;
  shareHideSql: boolean;
  shareBusy: boolean;
  copiedToken: string | null;
  onExpiryChange: (days: number) => void;
  onHideSqlChange: (hide: boolean) => void;
  onCreateShare: () => void;
  onRevokeShare: (id: string) => void;
  onCopyUrl: (token: string, fullUrl: string) => void;
  onClose: () => void;
}

export function ReportShareModal({
  shares,
  shareExpiryDays,
  shareHideSql,
  shareBusy,
  copiedToken,
  onExpiryChange,
  onHideSqlChange,
  onCreateShare,
  onRevokeShare,
  onCopyUrl,
  onClose,
}: ReportShareModalProps) {
  return (
    <div className="fixed inset-0 z-[70] flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-[2px]">
      <div className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-5 shadow-2xl space-y-4">
        <div className="flex items-center justify-between">
          <div>
            <h4 className="text-sm font-bold text-slate-900">生成只读分享链接</h4>
            <p className="text-[11px] text-slate-500">外部免登录查看当前报表快照，可随时撤销</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-3 text-xs">
          <select
            value={shareExpiryDays}
            onChange={(e) => onExpiryChange(Number(e.target.value))}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none"
          >
            <option value={1}>有效期 1 天</option>
            <option value={7}>有效期 7 天</option>
            <option value={30}>有效期 30 天</option>
            <option value={0}>长期有效</option>
          </select>
          <label className="inline-flex items-center gap-1.5 text-slate-700">
            <input
              type="checkbox"
              checked={shareHideSql}
              onChange={(e) => onHideSqlChange(e.target.checked)}
              className="rounded border-slate-300"
            />
            公开页面隐藏 SQL 源码
          </label>
          <button
            type="button"
            disabled={shareBusy}
            onClick={onCreateShare}
            className="ml-auto rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            {shareBusy ? "生成中..." : "生成链接"}
          </button>
        </div>

        <div className="max-h-60 space-y-2 overflow-y-auto">
          {shares.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-200 py-5 text-center text-xs text-slate-400">
              暂无分享链接
            </div>
          ) : (
            shares.map((s) => {
              const fullUrl =
                typeof window !== "undefined"
                  ? `${window.location.origin}${s.share_path}`
                  : s.share_path;
              return (
                <div
                  key={s.id}
                  className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border p-2.5 text-xs ${
                    s.is_revoked
                      ? "border-slate-200 bg-slate-50 opacity-60"
                      : "border-slate-200 bg-white"
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-mono text-[11px] text-slate-700">{fullUrl}</div>
                    <div className="mt-0.5 text-[10px] text-slate-400">
                      浏览 {s.view_count} 次 ·{" "}
                      {s.is_revoked
                        ? "已撤销"
                        : s.expires_at
                          ? `至 ${s.expires_at.slice(0, 10)}`
                          : "长期有效"}{" "}
                      · {s.hide_sql ? "隐藏 SQL" : "含 SQL"}
                    </div>
                  </div>
                  {!s.is_revoked && (
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => onCopyUrl(s.token, fullUrl)}
                        className="inline-flex items-center gap-1 rounded border border-slate-200 px-2 py-1 text-[11px] text-slate-700 hover:bg-slate-50"
                      >
                        <Copy className="h-3 w-3" />
                        {copiedToken === s.token ? "已复制" : "复制"}
                      </button>
                      <button
                        type="button"
                        onClick={() => onRevokeShare(s.id)}
                        className="rounded border border-slate-200 p-1 text-slate-400 hover:border-rose-200 hover:text-rose-600"
                        title="撤销分享链接"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
