import { useEffect, useState } from "react";
import { Copy, Eye, Loader2, RefreshCw, Search, Trash2, X } from "lucide-react";
import {
  batchDeleteAdminActionAuditLogs,
  batchDeleteAdminAuditLogs,
  clearAdminActionAuditLogs,
  clearAdminAuditLogs,
  fetchAdminActionAuditLogs,
  fetchAdminAuditLogDetail,
  fetchAdminAuditLogs,
} from "../lib/api";
import { formatBilingualLabel } from "../lib/labels";
import type {
  AdminActionAuditItem,
  AuditLogDetail,
  AuditLogItem,
  AuditLogStats,
} from "../types/api";

interface AdminAuditTabProps {
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

export function AdminAuditTab({ onError, onNotice }: AdminAuditTabProps) {
  const [auditSubTab, setAuditSubTab] = useState<"sql" | "admin">("sql");
  const [auditStats, setAuditStats] = useState<AuditLogStats | null>(null);
  const [auditLogs, setAuditLogs] = useState<AuditLogItem[]>([]);
  const [auditStatus, setAuditStatus] = useState("");
  const [auditKeyword, setAuditKeyword] = useState("");
  const [auditLoading, setAuditLoading] = useState(false);

  const [adminActionLogs, setAdminActionLogs] = useState<AdminActionAuditItem[]>([]);
  const [adminActionTotal, setAdminActionTotal] = useState(0);
  const [adminActionQuery, setAdminActionQuery] = useState("");
  const [adminActionLoading, setAdminActionLoading] = useState(false);

  const [selectedSqlLog, setSelectedSqlLog] = useState<AuditLogItem | null>(null);
  const [sqlLogDetail, setSqlLogDetail] = useState<AuditLogDetail | null>(null);
  const [sqlLogDetailLoading, setSqlLogDetailLoading] = useState(false);
  const [sqlLogDetailError, setSqlLogDetailError] = useState<string | null>(null);
  const [selectedAdminLog, setSelectedAdminLog] = useState<AdminActionAuditItem | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const [selectedSqlLogIds, setSelectedSqlLogIds] = useState<string[]>([]);
  const [selectedAdminLogIds, setSelectedAdminLogIds] = useState<string[]>([]);
  const [deleteBusy, setDeleteBusy] = useState(false);

  const loadAuditLogs = async (opts?: { status?: string; keyword?: string }) => {
    setAuditLoading(true);
    try {
      const data = await fetchAdminAuditLogs({
        limit: 80,
        status: (opts?.status ?? auditStatus) || undefined,
        keyword: (opts?.keyword ?? auditKeyword) || undefined,
      });
      setAuditStats(data.stats);
      setAuditLogs(data.items);
      setSelectedSqlLogIds([]);
    } catch (err) {
      onError(err instanceof Error ? err.message : "加载审计日志失败");
    } finally {
      setAuditLoading(false);
    }
  };

  const loadAdminActionLogs = async (qOverride?: string) => {
    setAdminActionLoading(true);
    try {
      const data = await fetchAdminActionAuditLogs({
        q: (qOverride ?? adminActionQuery) || undefined,
        limit: 80,
      });
      setAdminActionLogs(data.items);
      setAdminActionTotal(data.total);
      setSelectedAdminLogIds([]);
    } catch (err) {
      onError(err instanceof Error ? err.message : "加载管理操作审计失败");
    } finally {
      setAdminActionLoading(false);
    }
  };

  useEffect(() => {
    void loadAuditLogs();
    void loadAdminActionLogs();
  }, []);

  const copyText = (key: string, text: string) => {
    void navigator.clipboard?.writeText(text);
    setCopiedKey(key);
    window.setTimeout(() => setCopiedKey((prev) => (prev === key ? null : prev)), 1800);
  };

  const openSqlDetail = async (log: AuditLogItem) => {
    setSelectedSqlLog(log);
    setSqlLogDetail(null);
    setSqlLogDetailError(null);
    setSqlLogDetailLoading(true);
    try {
      setSqlLogDetail(await fetchAdminAuditLogDetail(log.id));
    } catch (err) {
      setSqlLogDetailError(err instanceof Error ? err.message : "加载审计详情失败");
    } finally {
      setSqlLogDetailLoading(false);
    }
  };

  const handleBatchDeleteSql = async () => {
    if (!selectedSqlLogIds.length) return;
    if (!window.confirm(`确认删除选中的 ${selectedSqlLogIds.length} 条问数 SQL 审计日志？`)) return;
    setDeleteBusy(true);
    onError(null);
    try {
      const res = await batchDeleteAdminAuditLogs(selectedSqlLogIds);
      onNotice(`已删除 ${res.deleted_count} 条问数 SQL 审计日志`);
      setSelectedSqlLogIds([]);
      await Promise.all([loadAuditLogs(), loadAdminActionLogs()]);
    } catch (err) {
      onError(err instanceof Error ? err.message : "删除审计日志失败");
    } finally {
      setDeleteBusy(false);
    }
  };

  const handleClearSql = async () => {
    if (!window.confirm("确认一键清空全部问数 SQL 审计日志？清空后无法恢复。")) return;
    setDeleteBusy(true);
    onError(null);
    try {
      const res = await clearAdminAuditLogs();
      onNotice(`已清空 ${res.deleted_count} 条问数 SQL 审计日志`);
      setSelectedSqlLogIds([]);
      await Promise.all([loadAuditLogs(), loadAdminActionLogs()]);
    } catch (err) {
      onError(err instanceof Error ? err.message : "清空审计日志失败");
    } finally {
      setDeleteBusy(false);
    }
  };

  const handleBatchDeleteAdmin = async () => {
    if (!selectedAdminLogIds.length) return;
    if (!window.confirm(`确认删除选中的 ${selectedAdminLogIds.length} 条管理操作审计日志？`)) return;
    setDeleteBusy(true);
    onError(null);
    try {
      const res = await batchDeleteAdminActionAuditLogs(selectedAdminLogIds);
      onNotice(`已删除 ${res.deleted_count} 条管理操作审计日志`);
      setSelectedAdminLogIds([]);
      await loadAdminActionLogs();
    } catch (err) {
      onError(err instanceof Error ? err.message : "删除管理操作审计失败");
    } finally {
      setDeleteBusy(false);
    }
  };

  const handleClearAdmin = async () => {
    if (!window.confirm("确认一键清空全部管理操作审计日志？清空后无法恢复。")) return;
    setDeleteBusy(true);
    onError(null);
    try {
      const res = await clearAdminActionAuditLogs();
      onNotice(`已清空 ${res.deleted_count} 条管理操作审计日志`);
      setSelectedAdminLogIds([]);
      await loadAdminActionLogs();
    } catch (err) {
      onError(err instanceof Error ? err.message : "清空管理操作审计失败");
    } finally {
      setDeleteBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 border-b border-slate-200 pb-2">
        <button
          type="button"
          onClick={() => setAuditSubTab("sql")}
          className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
            auditSubTab === "sql"
              ? "bg-indigo-600 text-white"
              : "bg-slate-100 text-slate-600 hover:bg-slate-200"
          }`}
        >
          问数 SQL 审计
        </button>
        <button
          type="button"
          onClick={() => {
            setAuditSubTab("admin");
            void loadAdminActionLogs();
          }}
          className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
            auditSubTab === "admin"
              ? "bg-indigo-600 text-white"
              : "bg-slate-100 text-slate-600 hover:bg-slate-200"
          }`}
        >
          管理操作审计 ({adminActionTotal})
        </button>
      </div>

      {auditSubTab === "admin" ? (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[200px] flex-1">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
              <input
                value={adminActionQuery}
                onChange={(e) => setAdminActionQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void loadAdminActionLogs();
                }}
                placeholder="按操作人、动作（如 policy.create）、目标 ID 搜索..."
                className="w-full rounded-lg border border-slate-200 bg-white py-1.5 pr-3 pl-8 text-xs outline-none focus:border-indigo-500"
              />
            </div>
            <button
              type="button"
              onClick={() => void loadAdminActionLogs()}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              {adminActionLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
              刷新
            </button>
            {selectedAdminLogIds.length > 0 && (
              <button
                type="button"
                disabled={deleteBusy}
                onClick={() => void handleBatchDeleteAdmin()}
                className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-100 disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                删除所选 ({selectedAdminLogIds.length})
              </button>
            )}
            {adminActionLogs.length > 0 && (
              <button
                type="button"
                disabled={deleteBusy}
                onClick={() => void handleClearAdmin()}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-rose-600 hover:border-rose-200 hover:bg-rose-50 disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                一键清空
              </button>
            )}
          </div>

          <div className="overflow-x-auto rounded-xl border border-slate-200">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
              <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                <tr>
                  <th className="w-9 px-3 py-2">
                    <input
                      type="checkbox"
                      checked={adminActionLogs.length > 0 && selectedAdminLogIds.length === adminActionLogs.length}
                      onChange={() =>
                        setSelectedAdminLogIds(
                          adminActionLogs.length > 0 && selectedAdminLogIds.length === adminActionLogs.length
                            ? []
                            : adminActionLogs.map((l) => l.id)
                        )
                      }
                      className="rounded border-slate-300"
                    />
                  </th>
                  <th className="px-3 py-2">时间</th>
                  <th className="px-3 py-2">操作人</th>
                  <th className="px-3 py-2">动作</th>
                  <th className="px-3 py-2">目标对象</th>
                  <th className="px-3 py-2">变更摘要</th>
                  <th className="px-3 py-2 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {adminActionLogs.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="px-4 py-8 text-center text-slate-400">
                      暂无管理操作审计记录
                    </td>
                  </tr>
                ) : (
                  adminActionLogs.map((item) => (
                    <tr
                      key={item.id}
                      onClick={() => setSelectedAdminLog(item)}
                      className="cursor-pointer align-top transition hover:bg-indigo-50/40"
                    >
                      <td className="px-3 py-2" onClick={(e) => e.stopPropagation()}>
                        <input
                          type="checkbox"
                          checked={selectedAdminLogIds.includes(item.id)}
                          onChange={() =>
                            setSelectedAdminLogIds((prev) =>
                              prev.includes(item.id)
                                ? prev.filter((id) => id !== item.id)
                                : [...prev, item.id]
                            )
                          }
                          className="rounded border-slate-300"
                        />
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 font-mono text-[10px] text-slate-500">
                        {item.created_at ? new Date(item.created_at).toLocaleString("zh-CN") : "-"}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 font-medium text-slate-800">
                        @{item.actor_username || "-"}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2">
                        <span className="rounded bg-indigo-50 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-indigo-700">
                          {item.action}
                        </span>
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 font-mono text-[10px] text-slate-600">
                        {item.target_type}:{item.target_id}
                      </td>
                      <td className="max-w-md truncate px-3 py-2 font-mono text-[10px] text-slate-500">
                        {JSON.stringify(item.detail || {})}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-right">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setSelectedAdminLog(item);
                          }}
                          className="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-0.5 text-[10px] font-medium text-indigo-700 hover:border-indigo-300 hover:bg-indigo-50"
                        >
                          <Eye className="h-3 w-3" />
                          查看
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        <>
          {auditStats && (
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3">
                <div className="text-[11px] text-slate-500">累计问数</div>
                <div className="mt-1 text-lg font-bold text-slate-900">{auditStats.total_queries}</div>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3">
                <div className="text-[11px] text-slate-500">今日问数</div>
                <div className="mt-1 text-lg font-bold text-indigo-700">{auditStats.today_queries}</div>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3">
                <div className="text-[11px] text-slate-500">成功率</div>
                <div className="mt-1 text-lg font-bold text-emerald-700">{auditStats.success_rate}%</div>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3">
                <div className="text-[11px] text-slate-500">平均耗时</div>
                <div className="mt-1 text-lg font-bold text-slate-900">
                  {(auditStats.avg_elapsed_ms / 1000).toFixed(1)}s
                </div>
              </div>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[200px] flex-1">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
              <input
                value={auditKeyword}
                onChange={(e) => setAuditKeyword(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void loadAuditLogs();
                }}
                placeholder="按用户、问题关键词、知识库或 SQL 搜索..."
                className="w-full rounded-lg border border-slate-200 bg-white py-1.5 pr-3 pl-8 text-xs outline-none focus:border-indigo-500"
              />
            </div>
            <select
              value={auditStatus}
              onChange={(e) => {
                setAuditStatus(e.target.value);
                void loadAuditLogs({ status: e.target.value });
              }}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
            >
              <option value="">全部状态</option>
              <option value="ok">成功</option>
              <option value="error">失败</option>
              <option value="clarification">需澄清</option>
            </select>
            <button
              type="button"
              onClick={() => void loadAuditLogs()}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              {auditLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
              查询
            </button>
            {selectedSqlLogIds.length > 0 && (
              <button
                type="button"
                disabled={deleteBusy}
                onClick={() => void handleBatchDeleteSql()}
                className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-100 disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                删除所选 ({selectedSqlLogIds.length})
              </button>
            )}
            {auditLogs.length > 0 && (
              <button
                type="button"
                disabled={deleteBusy}
                onClick={() => void handleClearSql()}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-rose-600 hover:border-rose-200 hover:bg-rose-50 disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                一键清空
              </button>
            )}
          </div>

          <div className="overflow-x-auto rounded-xl border border-slate-200">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
              <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                <tr>
                  <th className="w-9 px-3 py-2">
                    <input
                      type="checkbox"
                      checked={auditLogs.length > 0 && selectedSqlLogIds.length === auditLogs.length}
                      onChange={() =>
                        setSelectedSqlLogIds(
                          auditLogs.length > 0 && selectedSqlLogIds.length === auditLogs.length
                            ? []
                            : auditLogs.map((l) => l.id)
                        )
                      }
                      className="rounded border-slate-300"
                    />
                  </th>
                  <th className="px-3 py-2">时间</th>
                  <th className="px-3 py-2">用户</th>
                  <th className="px-3 py-2">模式 / 库</th>
                  <th className="px-3 py-2">问题与 SQL 摘要</th>
                  <th className="px-3 py-2 text-right">耗时</th>
                  <th className="px-3 py-2">状态</th>
                  <th className="px-3 py-2 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {auditLogs.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="px-4 py-8 text-center text-slate-400">
                      暂无审计日志记录
                    </td>
                  </tr>
                ) : (
                  auditLogs.map((log) => (
                    <tr
                      key={log.id}
                      onClick={() => void openSqlDetail(log)}
                      className="cursor-pointer align-top transition hover:bg-indigo-50/40"
                    >
                      <td className="px-3 py-2" onClick={(e) => e.stopPropagation()}>
                        <input
                          type="checkbox"
                          checked={selectedSqlLogIds.includes(log.id)}
                          onChange={() =>
                            setSelectedSqlLogIds((prev) =>
                              prev.includes(log.id)
                                ? prev.filter((id) => id !== log.id)
                                : [...prev, log.id]
                            )
                          }
                          className="rounded border-slate-300"
                        />
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 font-mono text-[10px] text-slate-500">
                        {log.created_at ? new Date(log.created_at).toLocaleString("zh-CN") : "-"}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 font-medium text-slate-800">
                        @{log.username || "-"}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-[11px] text-slate-600">
                        <div>{formatBilingualLabel(log.mode)}</div>
                        <div className="font-mono text-[10px] text-slate-400">{log.knowledge_base_id}</div>
                      </td>
                      <td className="max-w-sm px-3 py-2">
                        <div className="truncate font-medium text-slate-800" title={log.query_text}>
                          {log.query_text || "（自主体检）"}
                        </div>
                        {log.sql_preview && (
                          <div className="mt-0.5 truncate font-mono text-[10px] text-slate-400">
                            SQL({log.sql_count}): {log.sql_preview}
                          </div>
                        )}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-[11px] text-slate-600">
                        {(log.elapsed_ms / 1000).toFixed(1)}s
                      </td>
                      <td className="whitespace-nowrap px-3 py-2">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                            log.status === "ok"
                              ? "bg-emerald-50 text-emerald-700"
                              : log.status === "error"
                                ? "bg-rose-50 text-rose-700"
                                : "bg-amber-50 text-amber-700"
                          }`}
                        >
                          {log.status === "ok" ? "成功" : log.status === "error" ? "失败" : "需澄清"}
                        </span>
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-right">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            void openSqlDetail(log);
                          }}
                          className="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-0.5 text-[10px] font-medium text-indigo-700 hover:border-indigo-300 hover:bg-indigo-50"
                        >
                          <Eye className="h-3 w-3" />
                          查看
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </>
      )}

      {selectedSqlLog && (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-slate-900/50 p-4"
          onClick={() => setSelectedSqlLog(null)}
        >
          <div
            className="flex max-h-[88vh] w-full max-w-3xl flex-col rounded-2xl border border-slate-200 bg-white shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
              <div>
                <h4 className="text-sm font-bold text-slate-900">问数 SQL 审计详情</h4>
                <div className="mt-0.5 font-mono text-[10px] text-slate-400">ID: {selectedSqlLog.id}</div>
              </div>
              <button
                type="button"
                onClick={() => setSelectedSqlLog(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4 text-xs">
              <div className="flex flex-wrap items-center gap-2 text-[11px]">
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-medium text-slate-700">
                  用户：@{selectedSqlLog.username || "-"}
                </span>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-slate-700">
                  耗时：{(selectedSqlLog.elapsed_ms / 1000).toFixed(2)}s
                </span>
                <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 font-mono text-indigo-700">
                  Tokens：{(sqlLogDetail?.total_tokens ?? selectedSqlLog.total_tokens ?? 0).toLocaleString()}
                </span>
                <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 font-mono text-emerald-700">
                  费用：¥{(sqlLogDetail?.estimated_cost_cny ?? selectedSqlLog.estimated_cost_cny ?? 0).toFixed(4)}
                </span>
                {sqlLogDetail?.cache_hit && (
                  <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 font-medium text-emerald-700 ring-1 ring-emerald-200">
                    ⚡ 热点缓存命中 · 0 Token
                  </span>
                )}
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3">
                <div className="text-[10px] font-semibold text-slate-500">原始提问</div>
                <div className="mt-1 whitespace-pre-wrap text-sm font-medium text-slate-900">
                  {selectedSqlLog.query_text || "（自主体检）"}
                </div>
              </div>
              {sqlLogDetailLoading ? (
                <div className="flex items-center justify-center gap-2 py-8 text-slate-500">
                  <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
                  <span>正在加载完整 SQL 与回复摘要...</span>
                </div>
              ) : sqlLogDetailError ? (
                <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-800">
                  {sqlLogDetailError}
                </div>
              ) : (
                <>
                  <div className="space-y-2">
                    <div className="text-[11px] font-semibold text-slate-700">
                      执行 SQL 明细（{sqlLogDetail?.sql_entries?.length || 0} 条）
                    </div>
                    {(sqlLogDetail?.sql_entries || []).map((entry, idx) => (
                      <div key={idx} className="overflow-hidden rounded-xl border border-slate-200">
                        <div className="flex items-center justify-between bg-slate-50 px-3 py-1.5 text-[11px]">
                          <span className="font-medium text-slate-700">{entry.title}</span>
                          <button
                            type="button"
                            onClick={() => copyText(`sql-${idx}`, entry.sql)}
                            className="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-0.5 text-[10px] text-slate-600 hover:border-indigo-300"
                          >
                            <Copy className="h-3 w-3" />
                            {copiedKey === `sql-${idx}` ? "已复制" : "复制 SQL"}
                          </button>
                        </div>
                        <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-all bg-slate-900 p-3 font-mono text-[11px] text-slate-100">
                          {entry.sql}
                        </pre>
                      </div>
                    ))}
                  </div>
                  {sqlLogDetail?.answer_text && (
                    <div className="space-y-1.5">
                      <div className="text-[11px] font-semibold text-slate-700">回复内容摘要</div>
                      <div className="max-h-56 overflow-y-auto whitespace-pre-wrap rounded-xl border border-slate-200 bg-slate-50/70 p-3 text-xs text-slate-700">
                        {sqlLogDetail.answer_text}
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
          </div>
        </div>
      )}

      {selectedAdminLog && (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-slate-900/50 p-4"
          onClick={() => setSelectedAdminLog(null)}
        >
          <div
            className="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-2xl border border-slate-200 bg-white shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
              <div>
                <h4 className="text-sm font-bold text-slate-900">管理操作审计详情</h4>
                <div className="mt-0.5 font-mono text-[10px] text-slate-400">ID: {selectedAdminLog.id}</div>
              </div>
              <button
                type="button"
                onClick={() => setSelectedAdminLog(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex-1 space-y-3 overflow-y-auto px-5 py-4 text-xs">
              <div className="flex flex-wrap items-center gap-2 text-[11px]">
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-medium text-slate-700">
                  操作人：@{selectedAdminLog.actor_username || "-"}
                </span>
                <span className="rounded bg-indigo-50 px-2 py-0.5 font-mono font-semibold text-indigo-700">
                  {selectedAdminLog.action}
                </span>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-slate-600">
                  {selectedAdminLog.target_type}:{selectedAdminLog.target_id}
                </span>
              </div>
              <div className="overflow-hidden rounded-xl border border-slate-200">
                <div className="flex items-center justify-between bg-slate-50 px-3 py-1.5 text-[11px]">
                  <span className="font-medium text-slate-700">变更详情（JSON）</span>
                  <button
                    type="button"
                    onClick={() => copyText("adm-json", JSON.stringify(selectedAdminLog.detail || {}, null, 2))}
                    className="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-0.5 text-[10px] text-slate-600 hover:border-indigo-300"
                  >
                    <Copy className="h-3 w-3" />
                    {copiedKey === "adm-json" ? "已复制" : "复制 JSON"}
                  </button>
                </div>
                <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-all bg-slate-900 p-3 font-mono text-[11px] text-slate-100">
                  {JSON.stringify(selectedAdminLog.detail || {}, null, 2)}
                </pre>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
