"""Report Planner, Parallel Section Executors, and Executive Synthesizer for One-Sentence Reports."""

import asyncio
import json
import uuid
from typing import Any, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, field_validator

from metric_pilot.agents.analysis_agent import run_analysis_and_viz
from metric_pilot.agents.sql_agent import _extract_text, _parse_json_object
from metric_pilot.agents.streaming import stream_json_field
from metric_pilot.config.errors import reraise_if_fatal_llm_error
from metric_pilot.config.logging import get_logger
from metric_pilot.tools.time_tools import format_current_time_context

logger = get_logger(__name__)

_KPI_LABEL_MAP = {
    "total_gmv": "成交总额 (GMV)",
    "gmv": "成交总额 (GMV)",
    "net_sales": "净销售额",
    "total_net_sales": "净销售额",
    "gross_profit": "毛利额",
    "total_gross_profit": "毛利额",
    "gross_margin": "毛利率",
    "gross_profit_rate": "毛利率",
    "gross_margin_rate": "毛利率",
    "profit_rate": "毛利率",
    "margin": "毛利率",
    "order_count": "订单总数",
    "orders": "订单总数",
    "total_orders": "订单总数",
    "aov": "客单价",
    "avg_order_value": "客单价",
    "refund_amount": "退款金额",
    "total_refund": "退款金额",
    "total_refund_amount": "退款金额",
    "refund_rate": "退款率",
    "total_quantity": "总销量",
    "quantity": "总销量",
    "active_customers": "下单客户数",
}

_PCT_KEYWORDS = ("rate", "margin", "pct", "ratio", "率", "占比", "同比", "环比")


class ReportSectionPlan(BaseModel):
    """Single card specification inside a planned multi-card report blueprint."""

    id: str = "sec_1"
    title: str
    kind: Literal["kpi", "chart", "table"] = "chart"
    span: Literal["full", "half"] = "half"
    sub_query: str

    @field_validator("id", "title", "sub_query", mode="before")
    @classmethod
    def _coerce_str(cls, value: Any) -> str:
        return "" if value is None else str(value).strip()


class ReportBlueprint(BaseModel):
    """Structured multi-card dashboard blueprint produced by Report Planner."""

    title: str
    subtitle: str = ""
    scope_note: str = ""
    sections: list[ReportSectionPlan] = Field(default_factory=list)

    @field_validator("title", "subtitle", "scope_note", mode="before")
    @classmethod
    def _coerce_str(cls, value: Any) -> str:
        return "" if value is None else str(value).strip()


class ReportSynthesisOutput(BaseModel):
    """Executive summary, findings, recommendations, and follow-up prompts."""

    executive_summary: str
    key_findings: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    follow_up_suggestions: list[str] = Field(default_factory=list)

    @field_validator("executive_summary", mode="before")
    @classmethod
    def _coerce_str(cls, value: Any) -> str:
        return "" if value is None else str(value).strip()

    @field_validator("key_findings", "recommendations", "follow_up_suggestions", mode="before")
    @classmethod
    def _coerce_list(cls, value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()]


REPORT_PLANNER_SYSTEM = """你是 MetricPilot 的「一句话报表」总规划师（Report Planner）。请根据用户的一句话报表诉求与当前知识库目录摘要，规划一份结构完整、可直接用于管理层汇报的 **3~4 张互补卡片** 的分析报表蓝图。

### 规划核心准则（务必遵守）
1. **跨卡片口径严格一致**：如果用户没有指定精确日期，请结合当前知识库时间范围与`当前系统时间`锁定一个明确的全局分析周期（写入 `scope_note`，并在每一张卡片的 `sub_query` 中显式写出相同的时间范围条件，保证顶部 KPI 汇总与下方拆解之和一致）。
2. **卡片数量固定为 4 张（最多 4 张，最少 3 张）**：
   - 第 1 张：`kind="kpi"`, `span="full"`。`sub_query` 必须请求**单行多列核心汇总指标**（例如：成交总额GMV、净销售额、毛利额、毛利率、订单总数、客单价等，注意不要 GROUP BY）。
   - 第 2 张：`kind="chart"`, `span="full"`。`sub_query` 聚焦**时间趋势分析**（例如按月查看核心指标变化趋势）。
   - 第 3 张：`kind="chart"`, `span="half"`。`sub_query` 聚焦**核心业务维度结构对比**（例如各渠道或各品类的销售额、毛利率/占比对比）。
   - 第 4 张：`kind="table"` 或 `kind="chart"`, `span="half"`。`sub_query` 聚焦**TopN 排名、大区分布或问题定位拆解**（如 Top5 商品或各客户大区与退款率表现）。
3. 每张卡片的 `sub_query` 必须是可直接由 Text2SQL 专家独立执行的完整中文问数指令，仅引用知识库目录中真实存在的业务概念。

严格输出如下 JSON（不要输出额外说明）：
{
  "title": "简洁专业的报表主标题",
  "subtitle": "一句话副标题说明分析主题",
  "scope_note": "统一数据范围与指标口径说明（如：统计周期 2025-01-01 至 2025-12-31，覆盖全部渠道订单）",
  "sections": [
    {
      "id": "kpi_overview",
      "title": "核心经营指标概览",
      "kind": "kpi",
      "span": "full",
      "sub_query": "..."
    },
    {
      "id": "monthly_trend",
      "title": "月度业绩走势",
      "kind": "chart",
      "span": "full",
      "sub_query": "..."
    },
    {
      "id": "channel_structure",
      "title": "渠道贡献对比",
      "kind": "chart",
      "span": "half",
      "sub_query": "..."
    },
    {
      "id": "top_products",
      "title": "重点商品排行",
      "kind": "table",
      "span": "half",
      "sub_query": "..."
    }
  ]
}"""


def build_report_planner_human(
    *,
    query: str,
    kb_name: str,
    catalog_summary: str,
    current_time: str = "",
) -> str:
    now_text = current_time or format_current_time_context()
    return (
        f"当前系统时间：{now_text}\n"
        f"目标知识库：{kb_name}\n\n"
        f"知识库目录摘要：\n{catalog_summary}\n\n"
        f"用户报表需求：{query}"
    )


REPORT_SYNTHESIZER_SYSTEM = """你是 MetricPilot 的管理层报表首席分析师（Report Synthesizer）。请综合报表各卡片实际查出的真实 SQL 数据与确定性统计摘要，撰写一份可直接放入周报/复盘会的管理层总结。

### 必须遵守的准则
1. **绝对数字忠实**：`executive_summary`、`key_findings`、`recommendations` 中引用的所有数字、百分比、月份、渠道/商品/大区名称必须严格来源于输入中实际出现的卡片数据，严禁编造或推测未出现的数字。
2. `executive_summary`：1~2 句话高度凝练整体表现（含核心总额/订单量/整体走势）。
3. `key_findings`：3~4 条有具体数字支撑的关键发现（重点指出最高贡献方、月度拐点、结构差异或异常波动）。
4. `recommendations`：2~3 条可执行、贴合发现的业务优化建议。
5. `follow_up_suggestions`：2~3 条适合继续深挖的下一跳追问。

严格输出 JSON 对象：
{
  "executive_summary": "...",
  "key_findings": ["...", "..."],
  "recommendations": ["...", "..."],
  "follow_up_suggestions": ["...", "..."]
}"""


def build_report_synthesizer_human(
    *,
    query: str,
    title: str,
    scope_note: str,
    sections: list[dict[str, Any]],
    current_time: str = "",
) -> str:
    now_text = current_time or format_current_time_context()
    compact_sections = []
    for sec in sections:
        compact_sections.append(
            {
                "id": sec.get("id"),
                "title": sec.get("title"),
                "kind": sec.get("kind"),
                "status": sec.get("status"),
                "kpis": sec.get("kpis"),
                "row_count": sec.get("row_count", 0),
                "rows_preview": list(sec.get("rows") or [])[:15],
                "analytics_summary": sec.get("analytics_summary") or {},
                "error": sec.get("error"),
            }
        )
    return (
        f"当前系统时间：{now_text}\n"
        f"用户原始需求：{query}\n"
        f"报表标题：{title}\n"
        f"统一口径：{scope_note or '默认全周期'}\n\n"
        f"各卡片真实执行结果：\n{json.dumps(compact_sections, ensure_ascii=False, default=str)}"
    )


def _format_kpi_value(col_name: str, val: Any) -> str:
    if val is None:
        return "-"
    if isinstance(val, bool):
        return str(val)
    is_pct = any(k in col_name.lower() for k in _PCT_KEYWORDS)
    if isinstance(val, int):
        return f"{val}%" if is_pct else f"{val:,}"
    if isinstance(val, float):
        if is_pct:
            return f"{val:.2f}%"
        return f"{int(val):,}" if val.is_integer() else f"{val:,.2f}"
    return str(val)


def _extract_kpi_items(columns: list[str], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        return []
    row = rows[0]
    cols = columns or list(row.keys())
    items: list[dict[str, Any]] = []
    for col in cols[:6]:
        raw = row.get(col)
        label = _KPI_LABEL_MAP.get(col.lower(), col)
        items.append(
            {
                "key": col,
                "label": label,
                "value": _format_kpi_value(col, raw),
                "raw_value": raw,
            }
        )
    return items


def _build_fallback_blueprint(query: str, kb_name: str) -> ReportBlueprint:
    return ReportBlueprint(
        title=f"{kb_name} 综合经营分析报表",
        subtitle=query[:80],
        scope_note="按知识库默认可用周期统计核心业务指标",
        sections=[
            ReportSectionPlan(
                id="sec_1_kpi",
                title="核心经营指标概览",
                kind="kpi",
                span="full",
                sub_query=f"汇总统计{kb_name}全部可用周期的成交总额、净销售额、毛利额、毛利率（%）和订单总数",
            ),
            ReportSectionPlan(
                id="sec_2_trend",
                title="月度趋势变化",
                kind="chart",
                span="full",
                sub_query=f"按月查看{kb_name}全部可用周期的核心指标销售趋势",
            ),
            ReportSectionPlan(
                id="sec_3_breakdown",
                title="结构对比拆解",
                kind="chart",
                span="half",
                sub_query=f"按主要业务维度统计{kb_name}的销售规模与占比分布",
            ),
            ReportSectionPlan(
                id="sec_4_ranking",
                title="重点项目明细排行",
                kind="table",
                span="half",
                sub_query=f"统计{kb_name}排名前10的重点明细表现",
            ),
        ],
    )


async def run_report_pipeline(
    state: dict[str, Any], runtime: Any
) -> dict[str, Any]:
    """Plan a multi-card dashboard blueprint, run cards in parallel, and synthesize findings."""
    writer = runtime.stream_writer
    llm = runtime.context["llm"]
    fast_llm = runtime.context.get("fast_llm") or llm
    sql_runner = runtime.context["sql_runner"]

    query = state.get("rewritten_query") or state["query"]
    kb_name = state.get("knowledge_base_name") or state["knowledge_base_id"]

    writer(
        {
            "type": "agent_step",
            "agent": "report_planner",
            "step": "规划报表蓝图与指标口径",
            "status": "running",
            "model_tier": "fast",
        }
    )

    try:
        plan_resp = await fast_llm.ainvoke(
            [
                SystemMessage(content=REPORT_PLANNER_SYSTEM),
                HumanMessage(
                    content=build_report_planner_human(
                        query=query,
                        kb_name=kb_name,
                        catalog_summary=state.get("catalog_summary", ""),
                    )
                ),
            ]
        )
        blueprint = ReportBlueprint.model_validate(
            _parse_json_object(_extract_text(plan_resp.content))
        )
        if not blueprint.sections:
            blueprint = _build_fallback_blueprint(query, kb_name)
    except Exception as exc:
        reraise_if_fatal_llm_error(exc)
        logger.warning("report_planner_fallback", error=str(exc))
        blueprint = _build_fallback_blueprint(query, kb_name)

    # Normalize sections (cap 4 cards, unique IDs, force KPI full-width)
    seen_ids: set[str] = set()
    normalized_plans: list[ReportSectionPlan] = []
    for idx, sec in enumerate(blueprint.sections[:4], start=1):
        sec_id = sec.id or f"sec_{idx}"
        if sec_id in seen_ids:
            sec_id = f"{sec_id}_{idx}"
        seen_ids.add(sec_id)
        span: Literal["full", "half"] = "full" if sec.kind == "kpi" else sec.span
        normalized_plans.append(
            ReportSectionPlan(
                id=sec_id,
                title=sec.title or f"分析卡片 {idx}",
                kind=sec.kind,
                span=span,
                sub_query=sec.sub_query or query,
            )
        )

    report_id = uuid.uuid4().hex[:12]
    generated_at = format_current_time_context()

    writer(
        {
            "type": "agent_step",
            "agent": "report_planner",
            "step": "规划报表蓝图与指标口径",
            "status": "done",
            "model_tier": "fast",
        }
    )

    initial_sections = [
        {
            "id": p.id,
            "title": p.title,
            "kind": p.kind,
            "span": p.span,
            "sub_query": p.sub_query,
            "status": "loading",
        }
        for p in normalized_plans
    ]
    writer(
        {
            "type": "report_blueprint",
            "report_id": report_id,
            "title": blueprint.title or f"{kb_name} 经营分析报表",
            "subtitle": blueprint.subtitle,
            "scope_note": blueprint.scope_note,
            "knowledge_base_id": state["knowledge_base_id"],
            "kb_name": kb_name,
            "generated_at": generated_at,
            "sections": initial_sections,
        }
    )

    async def _run_section(plan: ReportSectionPlan) -> tuple[dict[str, Any], dict[str, Any]]:
        step_label = f"生成卡片：{plan.title}"
        writer(
            {
                "type": "agent_step",
                "agent": "report_worker",
                "step": step_label,
                "sub_query": plan.sub_query,
                "status": "running",
            }
        )

        def _scoped_writer(evt: dict[str, Any]) -> None:
            # Forward progress steps cleanly without leaking raw per-card sql/result/chart into chat panel
            if isinstance(evt, dict) and evt.get("type") == "agent_step":
                writer({**evt, "sub_query": plan.sub_query})

        sec_out: dict[str, Any] = {
            "id": plan.id,
            "title": plan.title,
            "kind": plan.kind,
            "span": plan.span,
            "sub_query": plan.sub_query,
            "status": "done",
            "columns": [],
            "rows": [],
            "row_count": 0,
            "truncated": False,
            "sql": "",
        }
        sql_res: dict[str, Any] = {"sub_query": plan.sub_query}

        try:
            sql_res = await sql_runner(plan.sub_query, state, _scoped_writer)
            if sql_res.get("error") or sql_res.get("notice"):
                sec_out["status"] = "error"
                sec_out["error"] = str(sql_res.get("error") or sql_res.get("notice"))
                sec_out["sql"] = str(sql_res.get("sql") or "")
            else:
                cols = list(sql_res.get("columns") or [])
                rows = list(sql_res.get("rows") or [])
                sec_out["columns"] = cols
                sec_out["rows"] = rows
                sec_out["row_count"] = int(sql_res.get("row_count", len(rows)))
                sec_out["truncated"] = bool(sql_res.get("truncated", False))
                sec_out["sql"] = str(sql_res.get("sql") or "")
                sec_out["explanation"] = str(sql_res.get("explanation") or "")

                if plan.kind == "kpi":
                    sec_out["kpis"] = _extract_kpi_items(cols, rows)
                elif rows:
                    viz = run_analysis_and_viz(
                        plan.title,
                        [{**sql_res, "sub_query": plan.title}],
                        stream_writer=None,
                    )
                    if viz.get("analytics_summary"):
                        sec_out["analytics_summary"] = viz["analytics_summary"]
                    chart_spec = viz.get("chart_spec") or {}
                    if chart_spec.get("chart_type") and chart_spec.get("chart_type") != "table_only":
                        sec_out["chart"] = {
                            "chart_type": chart_spec["chart_type"],
                            "title": plan.title,
                            "option": chart_spec.get("echarts_option") or {},
                        }
        except Exception as exc:
            reraise_if_fatal_llm_error(exc)
            logger.warning("report_section_failed", section_id=plan.id, error=str(exc))
            sec_out["status"] = "error"
            sec_out["error"] = str(exc)
            sql_res = {"sub_query": plan.sub_query, "error": str(exc)}

        writer(
            {
                "type": "agent_step",
                "agent": "report_worker",
                "step": step_label,
                "sub_query": plan.sub_query,
                "status": "error" if sec_out["status"] == "error" else "done",
            }
        )
        writer({"type": "report_section", "report_id": report_id, "section": sec_out})
        return sec_out, sql_res

    section_pairs = await asyncio.gather(*(_run_section(p) for p in normalized_plans))
    completed_sections = [pair[0] for pair in section_pairs]
    sql_results = [pair[1] for pair in section_pairs]

    writer(
        {
            "type": "agent_step",
            "agent": "report_synthesizer",
            "step": "生成管理层结论与行动建议",
            "status": "running",
            "model_tier": "strong",
        }
    )

    report_title = blueprint.title or f"{kb_name} 经营分析报表"
    try:
        raw_synth_text = await stream_json_field(
            llm,
            [
                SystemMessage(content=REPORT_SYNTHESIZER_SYSTEM),
                HumanMessage(
                    content=build_report_synthesizer_human(
                        query=query,
                        title=report_title,
                        scope_note=blueprint.scope_note,
                        sections=completed_sections,
                    )
                ),
            ],
            field_name="executive_summary",
            writer=writer,
            event_type="report_summary_delta",
            extra_payload={"report_id": report_id},
        )
        synth = ReportSynthesisOutput.model_validate(
            _parse_json_object(raw_synth_text)
        )
    except Exception as exc:
        reraise_if_fatal_llm_error(exc)
        logger.warning("report_synthesizer_fallback", error=str(exc))
        ok_count = sum(1 for s in completed_sections if s["status"] == "done")
        synth = ReportSynthesisOutput(
            executive_summary=f"已完成《{report_title}》共 {ok_count}/{len(completed_sections)} 张卡片的数据采集与统计分析。",
            key_findings=[
                f"{s['title']}：共返回 {s.get('row_count', 0)} 条明细数据。"
                for s in completed_sections
                if s["status"] == "done"
            ][:3],
            recommendations=["可点击任意卡片右上角“下钻追问”针对特定维度继续深入分析。"],
            follow_up_suggestions=[],
        )

    writer(
        {
            "type": "agent_step",
            "agent": "report_synthesizer",
            "step": "生成管理层结论与行动建议",
            "status": "done",
            "model_tier": "strong",
        }
    )

    suggestions = synth.follow_up_suggestions[:3]
    writer(
        {
            "type": "report_complete",
            "report_id": report_id,
            "executive_summary": synth.executive_summary,
            "key_findings": synth.key_findings,
            "recommendations": synth.recommendations,
            "follow_up_suggestions": suggestions,
        }
    )

    report_payload = {
        "report_id": report_id,
        "knowledge_base_id": state["knowledge_base_id"],
        "title": report_title,
        "subtitle": blueprint.subtitle,
        "scope_note": blueprint.scope_note,
        "kb_name": kb_name,
        "generated_at": generated_at,
        "sections": completed_sections,
        "executive_summary": synth.executive_summary,
        "key_findings": synth.key_findings,
        "recommendations": synth.recommendations,
        "follow_up_suggestions": suggestions,
    }
    return {
        "sql_results": sql_results,
        "report_payload": report_payload,
        "final_answer": f"{report_title}：{synth.executive_summary}",
        "follow_up_suggestions": suggestions,
    }
