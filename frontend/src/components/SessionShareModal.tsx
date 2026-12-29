import { useEffect, useState } from "react";
import { Check, Copy, Link2, Loader2, Share2, Trash2, X } from "lucide-react";
import { createSessionShare, listSessionShares, revokeSessionShare } from "../lib/api";
import type { SessionShareItem } from "../types/api";

interface SessionShareModalProps {
  open: boolean;
  sessionId: string;
  sessionTitle: string;
  onClose: () => void;
}

export function SessionShareModal({
  open,
  sessionId,
  sessionTitle,
  onClose,
}: SessionShareModalProps) {
  const [shares, setShares] = useState<SessionShareItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [expiresDays, setExpiresDays] = useState(7);
  const [hideSql, setHideSql] = useState(true);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const rows = await listSessionShares(sessionId);
      setShares(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载分享列表失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open && sessionId) {
      void load();
    }
  }, [open, sessionId]);

  if (!open) return null;

  const makeUrl = (token: string) =>
    `${window.location.origin}${window.location.pathname}?session_share=${encodeURIComponent(token)}`;

  const handleCreate = async () => {
    setCreating(true);
    setError(null);
    try {
      const created = await createSessionShare(sessionId, {
        expires_days: expiresDays,
        hide_sql: hideSql,
        title: sessionTitle,
      });
      setShares((prev) => [created, ...prev]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "生成分享链接失败");
    } finally {
      setCreating(false);
    }
  };

  const handleRevoke = async (id: string) => {
    try {
      await revokeSessionShare(sessionId, id);
      setShares((prev) => prev.filter((s) => s.id !== id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "撤销失败");
    }
  };

  const handleCopy = (item: SessionShareItem) => {
    void navigator.clipboard.writeText(makeUrl(item.token)).then(() => {
      setCopiedId(item.id);
      window.setTimeout(() => setCopiedId(null), 1800);
    });
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <Share2 className="h-4 w-4 text-indigo-600" />
            <h3 className="text-sm font-bold text-slate-900">分享当前分析对话</h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="关闭分享弹窗"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 p-5">
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-3">
            <div className="text-xs font-medium text-slate-700 truncate">
              会话：{sessionTitle || "当前分析对话"}
            </div>
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <label className="flex items-center gap-1.5 text-slate-600">
                <span>有效期</span>
                <select
                  value={expiresDays}
                  onChange={(e) => setExpiresDays(Number(e.target.value))}
                  className="rounded-md border border-slate-200 bg-white px-2 py-1 text-xs"
                >
                  <option value={1}>1 天</option>
                  <option value={7}>7 天</option>
                  <option value={30}>30 天</option>
                  <option value={90}>90 天</option>
                </select>
              </label>
              <label className="flex items-center gap-1.5 text-slate-600">
                <input
                  type="checkbox"
                  checked={hideSql}
                  onChange={(e) => setHideSql(e.target.checked)}
                  className="rounded border-slate-300"
                />
                隐藏 SQL 代码
              </label>
              <button
                type="button"
                disabled={creating}
                onClick={() => void handleCreate()}
                className="ml-auto inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                {creating ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Link2 className="h-3.5 w-3.5" />
                )}
                生成只读链接
              </button>
            </div>
          </div>

          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
              {error}
            </div>
          )}

          <div className="space-y-2">
            <div className="text-xs font-semibold text-slate-700">
              生效中的分享链接 ({shares.length})
            </div>
            {loading ? (
              <div className="flex items-center gap-2 py-4 text-xs text-slate-500">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                加载中...
              </div>
            ) : shares.length === 0 ? (
              <div className="rounded-lg bg-slate-50 px-3 py-4 text-center text-xs text-slate-500">
                暂未生成分享链接
              </div>
            ) : (
              <div className="max-h-56 space-y-2 overflow-y-auto">
                {shares.map((item) => (
                  <div
                    key={item.id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-mono text-[11px] text-slate-700">
                        ?session_share={item.token.slice(0, 14)}…
                      </div>
                      <div className="mt-0.5 text-[10px] text-slate-500">
                        {item.hide_sql ? "隐藏 SQL" : "含 SQL"} · {item.view_count} 次访问
                        {item.expires_at &&
                          ` · 至 ${new Date(item.expires_at).toLocaleDateString()}`}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleCopy(item)}
                      className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-[11px] text-slate-700 hover:bg-slate-50"
                    >
                      {copiedId === item.id ? (
                        <>
                          <Check className="h-3 w-3 text-emerald-600" />
                          已复制
                        </>
                      ) : (
                        <>
                          <Copy className="h-3 w-3" />
                          复制
                        </>
                      )}
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleRevoke(item.id)}
                      className="rounded-md p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                      title="撤销链接"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
