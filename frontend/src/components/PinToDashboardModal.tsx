import { useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Loader2, Pin, Plus, X } from "lucide-react";
import { pinCardToReport } from "../lib/api";
import type { ChartPayload, SavedReportDetail, SavedReportSummary } from "../types/api";

export interface PinCardDraft {
  knowledgeBaseId: string;
  cardTitle: string;
  sql: string;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  chart?: ChartPayload | null;
}

interface PinToDashboardModalProps {
  open: boolean;
  draft: PinCardDraft | null;
  savedReports: SavedReportSummary[];
  onClose: () => void;
  onPinned: (detail: SavedReportDetail, openNow: boolean) => void;
}

export function PinToDashboardModal({
  open,
  draft,
  savedReports,
  onClose,
  onPinned,
}: PinToDashboardModalProps) {
  const [cardTitle, setCardTitle] = useState("");
  const [targetMode, setTargetMode] = useState<"existing" | "new">("new");
  const [selectedReportId, setSelectedReportId] = useState("");
  const [newReportTitle, setNewReportTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedDetail, setSavedDetail] = useState<SavedReportDetail | null>(null);

  const compatibleReports = draft
    ? savedReports.filter((r) => r.knowledge_base_id === draft.knowledgeBaseId)
    : [];

  useEffect(() => {
    if (!open || !draft) return;
    setCardTitle(draft.cardTitle || "固定分析卡片");
    setNewReportTitle(`${(draft.cardTitle || "自定义分析").slice(0, 28)} · 看板`);
    const matches = savedReports.filter((r) => r.knowledge_base_id === draft.knowledgeBaseId);
    if (matches.length > 0) {
      setTargetMode("existing");
      setSelectedReportId(matches[0].id);
    } else {
      setTargetMode("new");
      setSelectedReportId("");
    }
    setError(null);
    setSavedDetail(null);
  }, [open, draft, savedReports]);

  if (!open || !draft) return null;

  const handleSubmit = async () => {
    if (!cardTitle.trim()) {
      setError("请填写卡片标题");
      return;
    }
    if (targetMode === "existing" && !selectedReportId) {
      setError("请选择目标看板或改为新建看板");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const detail = await pinCardToReport({
        knowledge_base_id: draft.knowledgeBaseId,
        saved_report_id: targetMode === "existing" ? selectedReportId : null,
        new_report_title: targetMode === "new" ? newReportTitle.trim() : "",
        card_title: cardTitle.trim(),
        sql: draft.sql,
        columns: draft.columns,
        rows: draft.rows,
        chart: draft.chart ?? null,
      });
      setSavedDetail(detail);
      onPinned(detail, false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "固定到看板失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <Pin className="h-4 w-4 text-indigo-600" />
            固定到看板
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="关闭"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-3.5 p-5">
          {error && (
            <div className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {savedDetail ? (
            <div className="space-y-3 text-center">
              <div className="mx-auto flex h-10 w-10 items-center justify-center rounded-full bg-emerald-50 text-emerald-600">
                <CheckCircle2 className="h-5 w-5" />
              </div>
              <div className="text-sm font-semibold text-slate-900">
                已固定至「{savedDetail.report.title}」
              </div>
              <p className="text-xs text-slate-500">
                现在该看板共包含 {savedDetail.report.sections?.length ?? 0} 张卡片，支持零模型秒级刷新、排序、只读分享与定时推送。
              </p>
              <div className="flex items-center justify-center gap-2 pt-1">
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-lg border border-slate-200 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  留在对话
                </button>
                <button
                  type="button"
                  onClick={() => {
                    onPinned(savedDetail, true);
                    onClose();
                  }}
                  className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
                >
                  立即打开看板
                </button>
              </div>
            </div>
          ) : (
            <>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-slate-600">
                  卡片标题
                </label>
                <input
                  value={cardTitle}
                  onChange={(e) => setCardTitle(e.target.value)}
                  placeholder="例如：各渠道 GMV 趋势"
                  className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                />
              </div>

              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={compatibleReports.length === 0}
                  onClick={() => setTargetMode("existing")}
                  className={`flex-1 rounded-lg border px-3 py-1.5 text-xs font-medium transition disabled:opacity-40 ${
                    targetMode === "existing"
                      ? "border-indigo-400 bg-indigo-50 text-indigo-700"
                      : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                  }`}
                >
                  追加到已有看板 ({compatibleReports.length})
                </button>
                <button
                  type="button"
                  onClick={() => setTargetMode("new")}
                  className={`flex-1 inline-flex items-center justify-center gap-1 rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                    targetMode === "new"
                      ? "border-indigo-400 bg-indigo-50 text-indigo-700"
                      : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                  }`}
                >
                  <Plus className="h-3.5 w-3.5" />
                  新建看板
                </button>
              </div>

              {targetMode === "existing" ? (
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-600">
                    选择目标看板（仅显示同知识库）
                  </label>
                  <select
                    value={selectedReportId}
                    onChange={(e) => setSelectedReportId(e.target.value)}
                    className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  >
                    {compatibleReports.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.title}（{r.section_count} 张卡）
                      </option>
                    ))}
                  </select>
                </div>
              ) : (
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-600">
                    新看板名称
                  </label>
                  <input
                    value={newReportTitle}
                    onChange={(e) => setNewReportTitle(e.target.value)}
                    placeholder="例如：我的每周经营看板"
                    className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  />
                </div>
              )}

              <div className="flex items-center justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-lg border border-slate-200 px-3.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50"
                >
                  取消
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleSubmit()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Pin className="h-3.5 w-3.5" />}
                  确认固定
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
