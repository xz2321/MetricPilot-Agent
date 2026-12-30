import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Bot,
  Check,
  ChevronDown,
  ChevronUp,
  Clock,
  Code2,
  Copy,
  Database,
  FileSpreadsheet,
  Info,
  RefreshCw,
  RotateCcw,
  Server,
  ShieldCheck,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  User,
} from "lucide-react";
import { deleteQueryFeedback, submitQueryFeedback } from "../lib/api";
import type { ChatMessage, SavedReportDetail } from "../types/api";
import { AgentStepRail } from "./AgentStepRail";
import { ClarificationCard } from "./ClarificationCard";
import { DataResultPanel } from "./DataResultPanel";
import { MarkdownView } from "./MarkdownView";
import type { PinCardDraft } from "./PinToDashboardModal";
import { ReportDashboard } from "./ReportDashboard";

interface MessageItemProps {
  message: ChatMessage;
  isBusy: boolean;
  knowledgeBaseId?: string;
  sessionId?: string | null;
  userQuery?: string;
  onConfirmClarification: (messageId: string, sessionId: string, value: string) => void;
  onFollowUp: (prompt: string) => void;
  onEditUserQuery?: (query: string) => void;
  onRegenerate?: (query: string) => void;
  onSwitchKbAndRetry?: (kbId: string, query: string) => void;
  onOpenDataHub?: (tab?: "upload" | "external-db") => void;
  onReportSaved?: (messageId: string, detail: SavedReportDetail) => void;
  onReportRefreshed?: (messageId: string, detail: SavedReportDetail) => void;
  onRecoverSession?: (sessionId: string) => Promise<boolean> | void;
  onPinCard?: (draft: PinCardDraft) => void;
  onInspectLineageKb?: (kbId: string) => void;
  onInspectLineageTable?: (kbId: string, tableName: string) => void;
  onInspectTrace?: (traceId: string) => void;
}

export function MessageItem({
  message,
  isBusy,
  knowledgeBaseId,
  sessionId,
  userQuery,
  onConfirmClarification,
  onFollowUp,
  onEditUserQuery,
  onRegenerate,
  onSwitchKbAndRetry,
  onOpenDataHub,
  onReportSaved,
  onReportRefreshed,
  onRecoverSession,
  onPinCard,
  onInspectLineageKb,
  onInspectLineageTable,
  onInspectTrace,
}: MessageItemProps) {
  const [recovering, setRecovering] = useState(false);
  const [recoverHint, setRecoverHint] = useState("");
  const [copiedMd, setCopiedMd] = useState(false);
  const [copiedUser, setCopiedUser] = useState(false);
  const [copiedTrace, setCopiedTrace] = useState(false);
  const [focusSqlSignal, setFocusSqlSignal] = useState(0);
  const [openPyIdx, setOpenPyIdx] = useState<number | null>(null);
  const [feedbackRating, setFeedbackRating] = useState<"up" | "down" | null>(
    message.feedback?.rating ?? message.feedbackRating ?? null
  );
  const [feedbackId, setFeedbackId] = useState<string | null>(message.feedback?.id ?? null);
  const [feedbackStatus, setFeedbackStatus] = useState<"pending" | "approved" | "rejected">(
    message.feedback?.status ?? "pending"
  );
  const [feedbackOpen, setFeedbackOpen] = useState(false);
  const [correctionNote, setCorrectionNote] = useState(
    message.feedback?.correction_note ?? ""
  );
  const [expectedSql, setExpectedSql] = useState(message.feedback?.expected_sql ?? "");
  const [feedbackBusy, setFeedbackBusy] = useState(false);
  const [feedbackHint, setFeedbackHint] = useState("");
  const feedbackTimerRef = useRef<number | null>(null);

  useEffect(() => {
    if (message.feedback) {
      setFeedbackRating(message.feedback.rating);
      setFeedbackId(message.feedback.id);
      setFeedbackStatus(message.feedback.status);
      setCorrectionNote(message.feedback.correction_note ?? "");
      setExpectedSql(message.feedback.expected_sql ?? "");
    }
  }, [message.feedback]);

  const isFeedbackLocked = feedbackStatus === "approved" || feedbackStatus === "rejected";
  const effectiveMessageId = message.serverMessageId || message.id;

  const showFeedbackHint = (msg: string) => {
    if (feedbackTimerRef.current !== null) {
      window.clearTimeout(feedbackTimerRef.current);
      feedbackTimerRef.current = null;
    }
    setFeedbackHint(msg);
    if (msg) {
      feedbackTimerRef.current = window.setTimeout(() => {
        setFeedbackHint("");
        feedbackTimerRef.current = null;
      }, 2500);
    }
  };

  useEffect(() => {
    return () => {
      if (feedbackTimerRef.current !== null) {
        window.clearTimeout(feedbackTimerRef.current);
      }
    };
  }, []);

  const canGiveFeedback = Boolean(
    !message.streaming &&
      !message.error &&
      !message.clarification &&
      knowledgeBaseId &&
      (message.sqls?.length || message.content)
  );
  const firstSql = message.sqls?.[0]?.sql || "";

  const handleThumbUp = async () => {
    if (!knowledgeBaseId || feedbackBusy) return;
    if (isFeedbackLocked) {
      showFeedbackHint("管理员已审核，不可修改或撤回");
      return;
    }
    setFeedbackBusy(true);
    showFeedbackHint("");
    try {
      if (feedbackRating === "up") {
        if (feedbackId) {
          await deleteQueryFeedback(feedbackId);
        }
        setFeedbackRating(null);
        setFeedbackId(null);
        setFeedbackStatus("pending");
        setCorrectionNote("");
        setExpectedSql("");
        showFeedbackHint("已取消点赞");
        return;
      }
      const prevWasDown = feedbackRating === "down";
      const saved = await submitQueryFeedback({
        knowledge_base_id: knowledgeBaseId,
        session_id: sessionId || message.sessionId || null,
        message_id: effectiveMessageId,
        rating: "up",
        query_text: userQuery || "",
        generated_sql: firstSql,
      });
      setFeedbackRating("up");
      setFeedbackId(saved.id);
      setFeedbackStatus(saved.status || "pending");
      setFeedbackOpen(false);
      setCorrectionNote("");
      showFeedbackHint(
        prevWasDown ? "已改为点赞（再次点击可取消）" : "已点赞（再次点击可取消）"
      );
    } catch (err) {
      showFeedbackHint(err instanceof Error ? err.message : "操作失败");
    } finally {
      setFeedbackBusy(false);
    }
  };

  const handleOpenCorrection = () => {
    if (isFeedbackLocked) {
      showFeedbackHint("管理员已审核，不可修改或撤回");
      return;
    }
    const nextOpen = !feedbackOpen;
    setFeedbackOpen(nextOpen);
    if (nextOpen && !expectedSql && firstSql) {
      setExpectedSql(firstSql);
    }
    showFeedbackHint("");
  };

  const handleSubmitCorrection = async () => {
    if (!knowledgeBaseId || feedbackBusy || isFeedbackLocked) return;
    if (!correctionNote.trim() && !expectedSql.trim()) {
      showFeedbackHint("请至少填写口径纠偏说明或参考 SQL");
      return;
    }
    setFeedbackBusy(true);
    showFeedbackHint("");
    try {
      const wasDown = feedbackRating === "down";
      const saved = await submitQueryFeedback({
        knowledge_base_id: knowledgeBaseId,
        session_id: sessionId || message.sessionId || null,
        message_id: effectiveMessageId,
        rating: "down",
        query_text: userQuery || "",
        generated_sql: firstSql,
        correction_note: correctionNote.trim(),
        expected_sql: expectedSql.trim(),
      });
      setFeedbackRating("down");
      setFeedbackId(saved.id);
      setFeedbackStatus(saved.status || "pending");
      setFeedbackOpen(false);
      showFeedbackHint(
        wasDown ? "纠偏内容已更新" : "已提交纠偏，审核后自动沉淀为黄金案例"
      );
    } catch (err) {
      showFeedbackHint(err instanceof Error ? err.message : "提交纠偏失败");
    } finally {
      setFeedbackBusy(false);
    }
  };

  const handleWithdrawCorrection = async () => {
    if (!feedbackId || feedbackBusy || isFeedbackLocked) return;
    setFeedbackBusy(true);
    showFeedbackHint("");
    try {
      await deleteQueryFeedback(feedbackId);
      setFeedbackRating(null);
      setFeedbackId(null);
      setFeedbackStatus("pending");
      setCorrectionNote("");
      setExpectedSql("");
      setFeedbackOpen(false);
      showFeedbackHint("已撤回纠偏");
    } catch (err) {
      showFeedbackHint(err instanceof Error ? err.message : "撤回失败");
    } finally {
      setFeedbackBusy(false);
    }
  };
  if (message.role === "user") {
    return (
      <div className="group flex justify-end">
        <div className="flex max-w-[90%] flex-col items-end gap-1 sm:max-w-2xl">
          <div className="flex items-start gap-2.5">
            <div className="rounded-2xl rounded-tr-sm bg-slate-900 px-4 py-2.5 text-sm leading-relaxed text-white shadow-xs">
              {message.content}
            </div>
            <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-slate-200 text-slate-700">
              <User className="h-4 w-4" />
            </div>
          </div>
          {message.content && (
            <div className="mr-9 flex items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
              {onEditUserQuery && (
                <button
                  type="button"
                  onClick={() => onEditUserQuery(message.content)}
                  className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-slate-400 transition hover:bg-slate-100 hover:text-indigo-700"
                  title="填入输入框编辑重问"
                >
                  <RotateCcw className="h-3 w-3" />
                  <span>编辑重问</span>
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  void navigator.clipboard.writeText(message.content).then(() => {
                    setCopiedUser(true);
                    window.setTimeout(() => setCopiedUser(false), 1500);
                  });
                }}
                className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
                title="复制提问内容"
              >
                {copiedUser ? (
                  <>
                    <Check className="h-3 w-3 text-emerald-600" />
                    <span className="text-emerald-700">已复制</span>
                  </>
                ) : (
                  <>
                    <Copy className="h-3 w-3" />
                    <span>复制</span>
                  </>
                )}
              </button>
            </div>
          )}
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
            knowledgeBaseId={knowledgeBaseId}
            defaultCardTitle={userQuery || message.chart?.title}
            focusSqlSignal={focusSqlSignal}
            isBusy={isBusy}
            onDrilldown={onFollowUp}
            onPinCard={onPinCard}
          />
        )}

        {message.content && !message.report && (
          <div className="group rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs">
            <div className="mb-1.5 flex justify-end">
              <button
                type="button"
                onClick={() => {
                  void navigator.clipboard.writeText(message.content).then(() => {
                    setCopiedMd(true);
                    window.setTimeout(() => setCopiedMd(false), 1500);
                  });
                }}
                className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white/95 px-2 py-0.5 text-[10px] font-medium text-slate-500 opacity-80 shadow-2xs transition hover:border-indigo-300 hover:text-indigo-700"
                title="复制完整 Markdown 回答"
              >
                {copiedMd ? (
                  <>
                    <Check className="h-3 w-3 text-emerald-600" />
                    <span className="text-emerald-700">已复制</span>
                  </>
                ) : (
                  <>
                    <Copy className="h-3 w-3" />
                    <span>复制 Markdown</span>
                  </>
                )}
              </button>
            </div>
            <MarkdownView content={message.content} />
          </div>
        )}

        {message.pythonRuns && message.pythonRuns.length > 0 && (
          <div className="space-y-2">
            {message.pythonRuns.map((run, idx) => {
              const isOpen = openPyIdx === idx;
              const summaryEntries = Object.entries(run.summary || {}).slice(0, 8);
              return (
                <div
                  key={idx}
                  className="overflow-hidden rounded-xl border border-violet-200 bg-violet-50/40 shadow-2xs"
                >
                  <button
                    type="button"
                    onClick={() => setOpenPyIdx(isOpen ? null : idx)}
                    className="flex w-full flex-wrap items-center justify-between gap-2 px-3 py-2 text-left text-xs transition hover:bg-violet-50"
                  >
                    <span className="inline-flex items-center gap-1.5 font-semibold text-violet-900">
                      <Code2 className="h-3.5 w-3.5 text-violet-600" />
                      Python 沙箱建模代码与计算结果
                      <span
                        className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${
                          run.status === "ok"
                            ? "bg-emerald-100 text-emerald-700"
                            : "bg-rose-100 text-rose-700"
                        }`}
                      >
                        {run.status === "ok" ? "执行成功" : "执行异常"}
                      </span>
                      <span className="font-mono text-[10px] font-normal text-violet-600">
                        {run.elapsed_ms}ms
                      </span>
                    </span>
                    <span className="inline-flex items-center gap-1 text-[11px] text-violet-700">
                      {isOpen ? (
                        <>
                          收起代码 <ChevronUp className="h-3.5 w-3.5" />
                        </>
                      ) : (
                        <>
                          展开代码与输出 <ChevronDown className="h-3.5 w-3.5" />
                        </>
                      )}
                    </span>
                  </button>
                  {run.explanation && (
                    <div className="border-t border-violet-100 px-3 py-1.5 text-[11px] text-slate-600">
                      {run.explanation}
                    </div>
                  )}
                  {summaryEntries.length > 0 && (
                    <div className="flex flex-wrap gap-1.5 border-t border-violet-100 px-3 py-2">
                      {summaryEntries.map(([k, v]) => (
                        <span
                          key={k}
                          className="rounded-md bg-white px-2 py-0.5 font-mono text-[10px] text-slate-700 ring-1 ring-violet-200/80"
                        >
                          {k}: {typeof v === "object" ? JSON.stringify(v) : String(v)}
                        </span>
                      ))}
                    </div>
                  )}
                  {run.error && (
                    <div className="border-t border-rose-200 bg-rose-50 px-3 py-2 font-mono text-[11px] text-rose-700">
                      {run.error}
                    </div>
                  )}
                  {isOpen && (
                    <div className="space-y-2 border-t border-violet-100 bg-slate-900 p-3">
                      <div className="flex items-center justify-between text-[10px] text-slate-400">
                        <span>隔离沙箱 · 仅允许 numpy / math / statistics</span>
                        <button
                          type="button"
                          onClick={() => void navigator.clipboard.writeText(run.code)}
                          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-slate-300 hover:bg-slate-800"
                        >
                          <Copy className="h-3 w-3" />
                          复制代码
                        </button>
                      </div>
                      <pre className="max-h-64 overflow-auto font-mono text-[11px] leading-relaxed text-emerald-300">
                        {run.code}
                      </pre>
                      {run.stdout && (
                        <div className="rounded border border-slate-700 bg-slate-950 p-2">
                          <div className="mb-1 text-[10px] text-slate-400">标准输出 (stdout)</div>
                          <pre className="max-h-32 overflow-auto font-mono text-[10px] text-slate-200">
                            {run.stdout}
                          </pre>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {message.lineage && !message.streaming && !message.error && (() => {
          const lineageKbId = message.lineage.kb_id || knowledgeBaseId || "";
          const tid = message.lineage.trace_id || message.traceId || "";
          return (
            <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-slate-200/80 bg-slate-50/80 px-2.5 py-1.5 text-[10px] text-slate-600">
              <span className="inline-flex items-center gap-1 font-medium text-slate-500">
                <Database className="h-3 w-3 text-indigo-500" />
                口径来源
              </span>
              {lineageKbId && onInspectLineageKb ? (
                <button
                  type="button"
                  onClick={() => onInspectLineageKb(lineageKbId)}
                  className="rounded bg-white px-1.5 py-0.5 ring-1 ring-slate-200 transition hover:text-indigo-700 hover:ring-indigo-300"
                  title="点击查看该知识库的官方指标口径目录"
                >
                  知识库: {message.lineage.kb_name}
                </button>
              ) : (
                <span className="rounded bg-white px-1.5 py-0.5 ring-1 ring-slate-200">
                  知识库: {message.lineage.kb_name}
                </span>
              )}
              <span className="rounded bg-white px-1.5 py-0.5 font-mono ring-1 ring-slate-200">
                {message.lineage.dialect}
              </span>
              {message.lineage.tables.length > 0 && (
                <span className="inline-flex flex-wrap items-center gap-1">
                  <span className="text-slate-400">表:</span>
                  {message.lineage.tables.map((tbl) =>
                    lineageKbId && onInspectLineageTable ? (
                      <button
                        key={tbl}
                        type="button"
                        onClick={() => onInspectLineageTable(lineageKbId, tbl)}
                        className="rounded bg-white px-1.5 py-0.5 font-mono ring-1 ring-slate-200 transition hover:text-indigo-700 hover:ring-indigo-300"
                        title={`点击查看表「${tbl}」的字段字典`}
                      >
                        {tbl}
                      </button>
                    ) : (
                      <span
                        key={tbl}
                        className="rounded bg-white px-1.5 py-0.5 font-mono ring-1 ring-slate-200"
                      >
                        {tbl}
                      </span>
                    )
                  )}
                </span>
              )}
              {message.sqls && message.sqls.length > 0 ? (
                <button
                  type="button"
                  onClick={() => setFocusSqlSignal((n) => n + 1)}
                  className="rounded bg-white px-1.5 py-0.5 ring-1 ring-slate-200 transition hover:text-indigo-700 hover:ring-indigo-300"
                  title="点击切换并定位到上方 SQL 面板"
                >
                  SQL ×{message.lineage.sql_count}
                </button>
              ) : (
                <span className="rounded bg-white px-1.5 py-0.5 ring-1 ring-slate-200">
                  SQL ×{message.lineage.sql_count}
                </span>
              )}
              {message.lineage.rls_applied && (
                <span className="inline-flex items-center gap-0.5 rounded bg-emerald-50 px-1.5 py-0.5 font-medium text-emerald-700 ring-1 ring-emerald-200">
                  <ShieldCheck className="h-3 w-3" />
                  RLS 行级过滤生效
                </span>
              )}
              {message.lineage.masking_applied && (
                <span className="inline-flex items-center gap-0.5 rounded bg-emerald-50 px-1.5 py-0.5 font-medium text-emerald-700 ring-1 ring-emerald-200">
                  <ShieldCheck className="h-3 w-3" />
                  敏感字段已脱敏
                </span>
              )}
              {tid && (
                <span className="inline-flex items-center overflow-hidden rounded bg-white ring-1 ring-slate-200">
                  <button
                    type="button"
                    onClick={() => {
                      if (onInspectTrace) {
                        onInspectTrace(tid);
                      } else {
                        void navigator.clipboard.writeText(tid).then(() => {
                          setCopiedTrace(true);
                          window.setTimeout(() => setCopiedTrace(false), 1500);
                        });
                      }
                    }}
                    className="inline-flex items-center gap-1 px-1.5 py-0.5 font-mono text-slate-500 transition hover:text-indigo-700"
                    title={
                      onInspectTrace
                        ? `点击跳转至管理后台查看 Trace 瀑布图：${tid}`
                        : `点击复制完整 OpenTelemetry Trace ID：${tid}`
                    }
                  >
                    {!onInspectTrace &&
                      (copiedTrace ? (
                        <Check className="h-2.5 w-2.5 text-emerald-600" />
                      ) : (
                        <Copy className="h-2.5 w-2.5" />
                      ))}
                    Trace: {tid.slice(0, 8)}
                  </button>
                  {onInspectTrace && (
                    <button
                      type="button"
                      onClick={() => {
                        void navigator.clipboard.writeText(tid).then(() => {
                          setCopiedTrace(true);
                          window.setTimeout(() => setCopiedTrace(false), 1500);
                        });
                      }}
                      className="border-l border-slate-200 px-1 py-0.5 text-slate-400 hover:bg-slate-50 hover:text-indigo-700"
                      title={`复制完整 Trace ID：${tid}`}
                      aria-label="复制 Trace ID"
                    >
                      {copiedTrace ? (
                        <Check className="h-2.5 w-2.5 text-emerald-600" />
                      ) : (
                        <Copy className="h-2.5 w-2.5" />
                      )}
                    </button>
                  )}
                </span>
              )}
            </div>
          );
        })()}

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

        {(message.elapsedMs !== undefined ||
          message.cacheHit ||
          (message.usage && message.usage.total_tokens > 0) ||
          canGiveFeedback ||
          (!message.streaming && !message.clarification && Boolean(userQuery && onRegenerate))) && (
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-400">
              {(message.elapsedMs !== undefined ||
                message.cacheHit ||
                (message.usage && message.usage.total_tokens > 0)) && (
                <span className="inline-flex items-center gap-1">
                  <Clock className="h-3 w-3" />
                  {message.elapsedMs !== undefined && (
                    <span>耗时 {(message.elapsedMs / 1000).toFixed(1)}s</span>
                  )}
                  {message.cacheHit ? (
                    <span className="ml-1 inline-flex items-center rounded-full bg-emerald-50 px-1.5 py-0.5 text-[10px] font-medium text-emerald-700 ring-1 ring-emerald-200/70">
                      ⚡ 热点缓存命中 · 0 Token
                    </span>
                  ) : (
                    message.usage &&
                    message.usage.total_tokens > 0 && (
                      <span
                        className="text-slate-400"
                        title={`输入 ${message.usage.prompt_tokens.toLocaleString()} / 输出 ${message.usage.completion_tokens.toLocaleString()} tokens · ${message.usage.llm_calls} 次模型调用 · 约 ¥${message.usage.estimated_cost_cny.toFixed(4)}`}
                      >
                        {message.elapsedMs !== undefined ? "· " : ""}
                        {message.usage.total_tokens.toLocaleString()} tokens
                      </span>
                    )
                  )}
                </span>
              )}
              {canGiveFeedback && (
                <div className="inline-flex items-center gap-1">
                  <button
                    type="button"
                    disabled={feedbackBusy || isFeedbackLocked}
                    onClick={() => void handleThumbUp()}
                    className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 transition disabled:opacity-60 ${
                      feedbackRating === "up"
                        ? "bg-emerald-50 font-medium text-emerald-700 hover:bg-emerald-100"
                        : "text-slate-400 hover:bg-slate-100 hover:text-emerald-700"
                    }`}
                    title={
                      isFeedbackLocked
                        ? "管理员已审核，不可修改或撤回"
                        : feedbackRating === "up"
                          ? "再次点击可取消点赞"
                          : feedbackRating === "down"
                            ? "点击改为点赞（覆盖原纠偏）"
                            : "准确有帮助，沉淀正向反馈"
                    }
                  >
                    <ThumbsUp className="h-3 w-3" />
                    <span>{feedbackRating === "up" ? "已点赞" : "准确"}</span>
                  </button>
                  <button
                    type="button"
                    disabled={feedbackBusy || isFeedbackLocked}
                    onClick={handleOpenCorrection}
                    className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 transition disabled:opacity-60 ${
                      feedbackRating === "down" || feedbackOpen
                        ? "bg-amber-50 font-medium text-amber-700 hover:bg-amber-100"
                        : "text-slate-400 hover:bg-slate-100 hover:text-amber-700"
                    }`}
                    title={
                      isFeedbackLocked
                        ? "管理员已审核，不可修改或撤回"
                        : feedbackRating === "down"
                          ? "点击修改或撤回已提交的纠偏"
                          : "口径或 SQL 不准？提交纠偏建议"
                    }
                  >
                    <ThumbsDown className="h-3 w-3" />
                    <span>{feedbackRating === "down" ? "已纠偏" : "纠偏"}</span>
                  </button>
                  {isFeedbackLocked && (
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">
                      {feedbackStatus === "approved" ? "已收录" : "已审核"}
                    </span>
                  )}
                </div>
              )}
              {!message.streaming && !message.clarification && userQuery && onRegenerate && (
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => onRegenerate(userQuery)}
                  className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-slate-400 transition hover:bg-slate-100 hover:text-indigo-700 disabled:opacity-40"
                  title="跳过缓存并重新生成此问题的分析结果"
                >
                  <RefreshCw className="h-3 w-3" />
                  <span>重新生成</span>
                </button>
              )}
              {feedbackHint && (
                <span className="inline-flex items-center gap-1 text-[11px] text-emerald-600">
                  <Check className="h-3 w-3" />
                  {feedbackHint}
                </span>
              )}
            </div>

            {feedbackOpen && (
              <div className="rounded-xl border border-amber-200 bg-amber-50/50 p-3 space-y-2">
                <div className="text-xs font-medium text-amber-900">
                  口径纠偏反馈（审核通过后将自动加入该知识库的黄金 SQL 案例库）
                </div>
                <textarea
                  rows={2}
                  value={correctionNote}
                  onChange={(e) => setCorrectionNote(e.target.value)}
                  placeholder="说明哪里算错了，例如：毛利率应该剔除已退款订单，分母用净销售额..."
                  className="w-full rounded-lg border border-amber-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-amber-400"
                />
                <textarea
                  rows={3}
                  value={expectedSql}
                  onChange={(e) => setExpectedSql(e.target.value)}
                  placeholder="可选：填写您期望的标准 SQL"
                  className="w-full rounded-lg border border-amber-200 bg-white px-2.5 py-1.5 font-mono text-[11px] outline-none focus:border-amber-400"
                />
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    {feedbackRating === "down" && feedbackId && (
                      <button
                        type="button"
                        disabled={feedbackBusy}
                        onClick={() => void handleWithdrawCorrection()}
                        className="rounded-md border border-rose-200 bg-white px-2.5 py-1 text-[11px] font-medium text-rose-600 hover:bg-rose-50 disabled:opacity-50"
                      >
                        撤回纠偏
                      </button>
                    )}
                  </div>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => setFeedbackOpen(false)}
                      className="rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
                    >
                      取消
                    </button>
                    <button
                      type="button"
                      disabled={feedbackBusy}
                      onClick={() => void handleSubmitCorrection()}
                      className="rounded-md bg-amber-600 px-3 py-1 text-[11px] font-medium text-white hover:bg-amber-500 disabled:opacity-50"
                    >
                      {feedbackBusy
                        ? "提交中..."
                        : feedbackRating === "down"
                          ? "保存修改"
                          : "提交纠偏"}
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
