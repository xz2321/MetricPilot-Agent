import type {
  AgentStepEvent,
  ChatMessage,
  SseEvent,
  ToolTraceItem,
} from "../types/api";

export function finalizeSteps(
  steps: AgentStepEvent[] | undefined,
  finalStatus: "done" | "error"
): AgentStepEvent[] {
  return (steps || []).map((s) =>
    s.status === "running" || s.status === "retrying"
      ? { ...s, status: finalStatus }
      : s
  );
}

/**
 * Pure SSE event reducer for an assistant streaming message.
 * Keeps App.tsx lean and makes streaming state transitions directly unit-testable.
 */
export function applyChatSseEvent(
  msg: ChatMessage,
  evt: SseEvent,
  targetSessionId: string
): ChatMessage {
  if (evt.type === "agent_step" || evt.type === "step") {
    const agent = evt.type === "agent_step" ? evt.agent || "sql_agent" : "sql_agent";
    const stepName = evt.step || "";
    const status = evt.status || "running";
    const subQuery = evt.type === "agent_step" ? evt.sub_query : undefined;

    const nextSteps = [...(msg.steps || [])];
    const existingIdx = nextSteps.findIndex(
      (s) =>
        s.agent === agent &&
        s.step === stepName &&
        (s.sub_query || "") === (subQuery || "")
    );
    const item: AgentStepEvent = {
      agent,
      step: stepName,
      status,
      sub_query: subQuery,
      intent: evt.type === "agent_step" ? evt.intent : undefined,
      ambiguity_level: evt.type === "agent_step" ? evt.ambiguity_level : undefined,
      model_tier: evt.model_tier,
    };
    if (existingIdx >= 0) {
      nextSteps[existingIdx] = {
        ...nextSteps[existingIdx],
        ...item,
        model_tier: item.model_tier ?? nextSteps[existingIdx].model_tier,
      };
    } else {
      nextSteps.push(item);
    }
    return { ...msg, steps: nextSteps };
  }

  if (evt.type === "tool_call") {
    const trace: ToolTraceItem = {
      agent: evt.agent,
      name: evt.name,
      args: evt.args || {},
    };
    return { ...msg, toolTraces: [...(msg.toolTraces || []), trace] };
  }

  if (evt.type === "tool_result") {
    const nextTraces = [...(msg.toolTraces || [])];
    for (let i = nextTraces.length - 1; i >= 0; i--) {
      if (nextTraces[i].name === evt.name && nextTraces[i].result === undefined) {
        nextTraces[i] = {
          ...nextTraces[i],
          result: evt.result,
          is_error: evt.is_error,
        };
        break;
      }
    }
    return { ...msg, toolTraces: nextTraces };
  }

  if (evt.type === "sql") {
    return {
      ...msg,
      sqls: [
        ...(msg.sqls || []),
        {
          sql: evt.sql,
          explanation: evt.explanation,
          sub_query: evt.sub_query,
          retry: evt.retry,
        },
      ],
    };
  }

  if (evt.type === "result") {
    return {
      ...msg,
      results: [
        ...(msg.results || []),
        {
          columns: evt.columns,
          rows: evt.rows,
          row_count: evt.row_count,
          truncated: evt.truncated,
          row_limit: evt.row_limit,
          sql: evt.sql,
          sub_query: evt.sub_query,
        },
      ],
    };
  }

  if (evt.type === "chart") {
    return {
      ...msg,
      chart: {
        chart_type: evt.chart_type,
        title: evt.title,
        option: evt.option,
        note: evt.note,
        is_dynamic: evt.is_dynamic,
      },
    };
  }

  if (evt.type === "clarification") {
    return {
      ...msg,
      clarification: {
        question: evt.question,
        options: evt.options,
        round: evt.round,
        session_id: evt.session_id || targetSessionId,
      },
    };
  }

  if (evt.type === "report_blueprint") {
    return {
      ...msg,
      report: {
        report_id: evt.report_id,
        report_kind: evt.report_kind,
        title: evt.title,
        subtitle: evt.subtitle,
        scope_note: evt.scope_note,
        kb_name: evt.kb_name,
        generated_at: evt.generated_at,
        sections: evt.sections,
      },
    };
  }

  if (evt.type === "report_section") {
    const prevReport = msg.report;
    if (!prevReport) return msg;
    const nextSections = [...prevReport.sections];
    const idx = nextSections.findIndex((s) => s.id === evt.section.id);
    if (idx >= 0) {
      nextSections[idx] = evt.section;
    } else {
      nextSections.push(evt.section);
    }
    return { ...msg, report: { ...prevReport, sections: nextSections } };
  }

  if (evt.type === "report_anomalies") {
    return {
      ...msg,
      report: msg.report
        ? { ...msg.report, anomalies: evt.anomalies || [] }
        : msg.report,
    };
  }

  if (evt.type === "report_summary_delta") {
    return {
      ...msg,
      report: msg.report
        ? {
            ...msg.report,
            executive_summary: (msg.report.executive_summary || "") + evt.delta,
          }
        : msg.report,
    };
  }

  if (evt.type === "report_complete") {
    return {
      ...msg,
      followUpSuggestions: evt.follow_up_suggestions || msg.followUpSuggestions,
      report: msg.report
        ? {
            ...msg.report,
            executive_summary: evt.executive_summary,
            key_findings: evt.key_findings || [],
            recommendations: evt.recommendations || [],
            anomalies: evt.anomalies?.length
              ? evt.anomalies
              : msg.report.anomalies || [],
            hypotheses: evt.hypotheses || [],
            action_items: evt.action_items || [],
            verification_stats: evt.verification_stats,
            reflection_count: evt.reflection_count,
            follow_up_suggestions: evt.follow_up_suggestions || [],
          }
        : msg.report,
    };
  }

  if (evt.type === "python_code") {
    return {
      ...msg,
      pythonRuns: [
        ...(msg.pythonRuns || []),
        {
          code: evt.code,
          explanation: evt.explanation,
          stdout: evt.stdout,
          summary: evt.summary || {},
          elapsed_ms: evt.elapsed_ms,
          status: evt.status,
          error: evt.error,
        },
      ],
    };
  }

  if (evt.type === "answer_delta") {
    return { ...msg, content: (msg.content || "") + evt.delta };
  }

  if (evt.type === "answer") {
    return {
      ...msg,
      content: evt.message,
      followUpSuggestions: evt.follow_up_suggestions || [],
    };
  }

  if (evt.type === "notice") {
    const prev = msg.notice || "";
    const nextNotice = !prev
      ? evt.message
      : evt.message && !prev.includes(evt.message)
        ? `${prev}\n\n${evt.message}`
        : prev;
    return {
      ...msg,
      notice: nextNotice,
      suggestedKbs: evt.suggested_kbs?.length ? evt.suggested_kbs : msg.suggestedKbs,
      canUploadData: evt.can_upload_data ?? msg.canUploadData,
      noticeOriginalQuery: evt.original_query || msg.noticeOriginalQuery,
      followUpSuggestions:
        evt.suggested_alternatives && evt.suggested_alternatives.length > 0
          ? evt.suggested_alternatives
          : msg.followUpSuggestions,
    };
  }

  if (evt.type === "error") {
    return { ...msg, error: evt.message };
  }

  if (evt.type === "done") {
    return {
      ...msg,
      streaming: false,
      elapsedMs: evt.elapsed_ms,
      serverMessageId: evt.message_id || msg.serverMessageId,
      usage: evt.usage && evt.usage.total_tokens > 0 ? evt.usage : msg.usage,
      cacheHit: Boolean(evt.cache_hit) || msg.cacheHit,
      lineage: evt.lineage || msg.lineage,
      traceId: evt.trace_id || msg.traceId,
      steps: finalizeSteps(msg.steps, msg.error ? "error" : "done"),
    };
  }

  return msg;
}
