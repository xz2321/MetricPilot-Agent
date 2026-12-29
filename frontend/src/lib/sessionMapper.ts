import type { ChatMessage, SessionDetail } from "../types/api";

export function mapSessionDetailToMessages(
  detail: SessionDetail,
  sessionId: string
): ChatMessage[] {
  return detail.messages.map((m, idx) => {
    const payload = (m.payload || {}) as Record<string, unknown>;
    const rawClarification = payload.clarification as
      | ChatMessage["clarification"]
      | undefined;
    let clarification = rawClarification;
    if (rawClarification) {
      const nextUserMsg = detail.messages
        .slice(idx + 1)
        .find((item) => item.role === "user");
      clarification = {
        ...rawClarification,
        session_id: rawClarification.session_id || sessionId,
        resolvedValue:
          rawClarification.resolvedValue ??
          (nextUserMsg ? nextUserMsg.content : undefined),
      };
    }
    const noticeText =
      typeof payload.notice === "string" && payload.notice
        ? payload.notice
        : undefined;
    const noticeMeta =
      payload.notice_meta && typeof payload.notice_meta === "object"
        ? (payload.notice_meta as Record<string, unknown>)
        : undefined;
    const errorText =
      typeof payload.error === "string" && payload.error
        ? payload.error
        : undefined;
    const suppressDuplicateContent =
      (noticeText && m.content === noticeText) ||
      (errorText && m.content === errorText) ||
      (clarification && m.content === clarification.question);
    return {
      id: m.id,
      serverMessageId: m.id,
      role: m.role,
      content: suppressDuplicateContent ? "" : m.content,
      feedback: m.feedback ?? null,
      feedbackRating: m.feedback?.rating,
      sqls: Array.isArray(payload.sqls)
        ? (payload.sqls as string[]).map((sql) => ({ sql }))
        : undefined,
      results: Array.isArray(payload.results)
        ? (payload.results as ChatMessage["results"])
        : undefined,
      chart: payload.chart as ChatMessage["chart"],
      report: payload.report as ChatMessage["report"],
      toolTraces: Array.isArray(payload.tool_calls)
        ? (payload.tool_calls as ChatMessage["toolTraces"])
        : undefined,
      clarification,
      notice: noticeText,
      suggestedKbs: Array.isArray(noticeMeta?.suggested_kbs)
        ? (noticeMeta.suggested_kbs as ChatMessage["suggestedKbs"])
        : undefined,
      canUploadData: Boolean(noticeMeta?.can_upload_data),
      noticeOriginalQuery:
        typeof noticeMeta?.original_query === "string"
          ? noticeMeta.original_query
          : undefined,
      error: errorText,
      followUpSuggestions: Array.isArray(payload.follow_up_suggestions)
        ? (payload.follow_up_suggestions as string[])
        : undefined,
      elapsedMs:
        typeof payload.elapsed_ms === "number" ? payload.elapsed_ms : undefined,
      cacheHit: Boolean(payload.cache_hit),
      lineage:
        payload.lineage && typeof payload.lineage === "object"
          ? (payload.lineage as ChatMessage["lineage"])
          : undefined,
      traceId:
        typeof payload.trace_id === "string" ? payload.trace_id : undefined,
      pythonRuns: Array.isArray(payload.python_runs)
        ? (payload.python_runs as ChatMessage["pythonRuns"])
        : undefined,
      usage:
        payload.usage && typeof payload.usage === "object"
          ? (payload.usage as ChatMessage["usage"])
          : undefined,
    };
  });
}
