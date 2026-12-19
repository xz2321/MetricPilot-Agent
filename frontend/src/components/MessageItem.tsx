import { useState } from "react";
import {
  AlertTriangle,
  Bot,
  Clock,
  Database,
  FileSpreadsheet,
  Info,
  RefreshCw,
  RotateCcw,
  Server,
  Sparkles,
  User,
} from "lucide-react";
import type { ChatMessage, SavedReportDetail } from "../types/api";
import { AgentStepRail } from "./AgentStepRail";
import { ClarificationCard } from "./ClarificationCard";
import { DataResultPanel } from "./DataResultPanel";
import { MarkdownView } from "./MarkdownView";
import { ReportDashboard } from "./ReportDashboard";

interface MessageItemProps {
  message: ChatMessage;
  isBusy: boolean;
  knowledgeBaseId?: string;
  onConfirmClarification: (messageId: string, sessionId: string, value: string) => void;
  onFollowUp: (prompt: string) => void;
  onSwitchKbAndRetry?: (kbId: string, query: string) => void;
  onOpenDataHub?: (tab?: "upload" | "external-db") => void;
  onReportSaved?: (messageId: string, detail: SavedReportDetail) => void;
  onReportRefreshed?: (messageId: string, detail: SavedReportDetail) => void;
  onRecoverSession?: (sessionId: string) => Promise<boolean> | void;
}

export function MessageItem({
  message,
  isBusy,
  knowledgeBaseId,
  onConfirmClarification,
  onFollowUp,
  onSwitchKbAndRetry,
  onOpenDataHub,
  onReportSaved,
  onReportRefreshed,
  onRecoverSession,
}: MessageItemProps) {
  const [recovering, setRecovering] = useState(false);
  const [recoverHint, setRecoverHint] = useState("");
  if (message.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="flex max-w-[85%] items-start gap-2.5 sm:max-w-2xl">
          <div className="rounded-2xl rounded-tr-sm bg-slate-900 px-4 py-2.5 text-sm leading-relaxed text-white shadow-xs">
            {message.content}
          </div>
          <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-slate-200 text-slate-700">
            <User className="h-4 w-4" />
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex items-start gap-3">
      <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-indigo-600 text-white shadow-xs">
        <Bot className="h-4 w-4" />
      </div>

      <div className="min-w-0 flex-1 space-y-3">
        {(message.steps?.length || message.toolTraces?.length) ? (
          <AgentStepRail
            steps={message.steps || []}
            toolTraces={message.toolTraces}
            streaming={message.streaming}
          />
        ) : null}

        {message.clarification && (
          <ClarificationCard
            clarification={message.clarification}
            disabled={isBusy}
            onConfirm={(val) =>
              onConfirmClarification(
                message.id,
                message.clarification!.session_id,
                val
              )
            }
          />
        )}

        {message.report && (
          <ReportDashboard
            report={message.report}
            streaming={message.streaming}
            isBusy={isBusy}
            knowledgeBaseId={knowledgeBaseId}
            onSaved={(detail) => onReportSaved?.(message.id, detail)}
            onRefreshed={(detail) => onReportRefreshed?.(message.id, detail)}
            onFollowUp={onFollowUp}
          />
        )}

        {Boolean(message.chart || message.results?.length || message.sqls?.length) && (
          <DataResultPanel
            chart={message.chart}
            results={message.results}
            sqls={message.sqls}
          />
        )}

        {message.content && !message.report && (
          <div className="rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs">
            <MarkdownView content={message.content} />
          </div>
        )}

        {message.notice && (
          <div className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900 space-y-2">
            <div className="flex items-start gap-2">
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
              <span className="whitespace-pre-line leading-relaxed">{message.notice}</span>
            </div>
            {(Boolean(message.suggestedKbs?.length) || message.canUploadData) && (
              <div className="flex flex-wrap items-center gap-1.5 pl-6">
                {message.suggestedKbs?.map((kb) => (
                  <button
                    key={kb.kb_id}
                    type="button"
                    disabled={isBusy || !message.noticeOriginalQuery}
                    onClick={() => {
                      if (message.noticeOriginalQuery) {
                        onSwitchKbAndRetry?.(kb.kb_id, message.noticeOriginalQuery);
                      }
                    }}
                    title={
                      kb.matched_tables?.length
                        ? `匹配数据表：${kb.matched_tables.join(", ")}`
                        : kb.description || ""
                    }
                    className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-white px-2.5 py-1 text-[11px] font-medium text-indigo-700 shadow-2xs transition hover:border-indigo-400 hover:bg-indigo-50 disabled:opacity-40"
                  >
                    <Database className="h-3 w-3" />
                    切换到「{kb.kb_name}」重查
                  </button>
                ))}
                {message.canUploadData && onOpenDataHub && (
                  <>
                    <button
                      type="button"
                      onClick={() => onOpenDataHub("upload")}
                      className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-white px-2.5 py-1 text-[11px] font-medium text-amber-900 shadow-2xs transition hover:border-amber-400 hover:bg-amber-100/60"
                    >
                      <FileSpreadsheet className="h-3 w-3 text-emerald-600" />
                      上传补充数据 (Excel/CSV)
                    </button>
                    <button
                      type="button"
                      onClick={() => onOpenDataHub("external-db")}
                      className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-white px-2.5 py-1 text-[11px] font-medium text-amber-900 shadow-2xs transition hover:border-amber-400 hover:bg-amber-100/60"
                    >
                      <Server className="h-3 w-3 text-indigo-600" />
                      直连外部数据库
                    </button>
                  </>
                )}
              </div>
            )}
          </div>
        )}

        {message.error && (
          <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800 space-y-2">
            <div className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
              <span className="leading-relaxed">{message.error}</span>
            </div>
            {message.streamDisconnected &&
              (Boolean(message.sessionId && onRecoverSession) ||
                Boolean(message.retryQuery)) && (
                <div className="flex flex-wrap items-center gap-2 pl-6">
                  {message.sessionId && onRecoverSession && (
                    <button
                      type="button"
                      disabled={recovering}
                      onClick={() => {
                        if (!message.sessionId) return;
                        setRecovering(true);
                        setRecoverHint("");
                        Promise.resolve(onRecoverSession(message.sessionId))
                          .then((ok) => {
                            if (ok === false) {
                              setRecoverHint("暂未在后台发现新的已落库结果，可稍后再试或重新提问。");
                            }
                          })
                          .finally(() => setRecovering(false));
                      }}
                      className="inline-flex items-center gap-1 rounded-lg border border-rose-300 bg-white px-2.5 py-1 text-[11px] font-medium text-rose-800 shadow-2xs transition hover:bg-rose-100/60 disabled:opacity-50"
                    >
                      <RefreshCw
                        className={`h-3 w-3 ${recovering ? "animate-spin" : ""}`}
                      />
                      {recovering ? "正在拉取..." : "重新拉取会话结果"}
                    </button>
                  )}
                  {message.retryQuery && (
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => {
                        if (message.retryQuery) {
                          onFollowUp(message.retryQuery);
                        }
                      }}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 shadow-2xs transition hover:border-indigo-300 hover:text-indigo-700 disabled:opacity-40"
                    >
                      <RotateCcw className="h-3 w-3" />
                      重新提问
                    </button>
                  )}
                  {recoverHint && (
                    <span className="text-[11px] text-rose-700">{recoverHint}</span>
                  )}
                </div>
              )}
          </div>
        )}

        {message.followUpSuggestions && message.followUpSuggestions.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            <span className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-400">
              <Sparkles className="h-3 w-3" />
              继续追问：
            </span>
            {message.followUpSuggestions.map((item) => (
              <button
                key={item}
                type="button"
                disabled={isBusy}
                onClick={() => onFollowUp(item)}
                className="rounded-full border border-slate-200 bg-white px-2.5 py-1 text-[11px] text-slate-700 transition hover:border-indigo-300 hover:text-indigo-700 disabled:opacity-40"
              >
                {item}
              </button>
            ))}
          </div>
        )}

        {message.elapsedMs !== undefined && (
          <div className="flex items-center gap-1 text-[11px] text-slate-400">
            <Clock className="h-3 w-3" />
            耗时 {(message.elapsedMs / 1000).toFixed(1)}s
          </div>
        )}
      </div>
    </div>
  );
}
