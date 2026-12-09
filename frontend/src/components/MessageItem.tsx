import { AlertTriangle, Bot, Clock, Info, Sparkles, User } from "lucide-react";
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
  onReportSaved?: (messageId: string, detail: SavedReportDetail) => void;
  onReportRefreshed?: (messageId: string, detail: SavedReportDetail) => void;
}

export function MessageItem({
  message,
  isBusy,
  knowledgeBaseId,
  onConfirmClarification,
  onFollowUp,
  onReportSaved,
  onReportRefreshed,
}: MessageItemProps) {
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
          <div className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
            <span>{message.notice}</span>
          </div>
        )}

        {message.error && (
          <div className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
            <span>{message.error}</span>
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
