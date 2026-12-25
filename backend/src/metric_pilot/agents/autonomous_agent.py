"""Autonomous Data Analyst Agent: profile -> macro scan -> anomaly scan -> hypothesize -> verify -> diagnose."""

import asyncio
import json
import uuid
from typing import Any, Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field, field_validator

from metric_pilot.agents.analysis_agent import run_analysis_and_viz
from metric_pilot.agents.report_agent import ReportSectionPlan, _extract_kpi_items
from metric_pilot.agents.sql_agent import _extract_text, _parse_json_object
from metric_pilot.agents.streaming import stream_json_field
from metric_pilot.analytics.diagnostics import (
    scan_deterministic_anomalies,
    should_trigger_reflection,
    verify_diagnosis_fidelity,
)
from metric_pilot.config.errors import reraise_if_fatal_llm_error
from metric_pilot.config.logging import get_logger
from metric_pilot.tools.time_tools import format_current_time_context

logger = get_logger(__name__)

# Backward-compatible export for tests & callers
_scan_deterministic_anomalies = scan_deterministic_anomalies


def _coerce_str(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _coerce_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


class MacroScanBlueprint(BaseModel):
    """Initial 3-card macro scan plan generated from the knowledge base catalog."""

    title: str = ""
    subtitle: str = ""
    scope_note: str = ""
    sections: list[ReportSectionPlan] = Field(default_factory=list)

    @field_validator("title", "subtitle", "scope_note", mode="before")
    @classmethod
    def _v_str(cls, value: Any) -> str:
        return _coerce_str(value)


class HypothesisPlanItem(BaseModel):
    """Falsifiable hypothesis and concrete drill-down SQL query."""

    id: str = "hyp_1"
    hypothesis: str = ""
    rationale: str = ""
    card_title: str = ""
    card_kind: Literal["chart", "table"] = "chart"
    drill_down_query: str = ""

    @field_validator("id", "hypothesis", "rationale", "card_title", "drill_down_query", mode="before")
    @classmethod
    def _v_str(cls, value: Any) -> str:
        return _coerce_str(value)


class HypothesisPlanOutput(BaseModel):
    """Structured hypotheses generated from macro scan data and anomaly signals."""

    anomalies_noticed: list[str] = Field(default_factory=list)
    hypotheses: list[HypothesisPlanItem] = Field(default_factory=list)

    @field_validator("anomalies_noticed", mode="before")
    @classmethod
    def _v_list(cls, value: Any) -> list[str]:
        return _coerce_str_list(value)


class DiagnosticHypothesisResult(BaseModel):
    """Verified hypothesis verdict anchored to an evidence card."""

    id: str = "hyp_1"
    hypothesis: str = ""
    verdict: Literal["confirmed", "partially_confirmed", "refuted"] = "partially_confirmed"
    evidence_section_id: str = ""
    evidence_summary: str = ""

    @field_validator("id", "hypothesis", "evidence_section_id", "evidence_summary", mode="before")
    @classmethod
    def _v_str(cls, value: Any) -> str:
        return _coerce_str(value)


class DiagnosticActionItem(BaseModel):
    """Prioritized business recommendation grounded in verified findings."""

    priority: Literal["P0", "P1", "P2"] = "P1"
    title: str = ""
    target: str = ""
    rationale: str = ""
    expected_impact: str = ""

    @field_validator("title", "target", "rationale", "expected_impact", mode="before")
    @classmethod
    def _v_str(cls, value: Any) -> str:
        return _coerce_str(value)


class AutonomousDiagnosisOutput(BaseModel):
    """Final synthesized diagnostic summary, verdicts, findings, and P0-P2 actions."""

    executive_summary: str = ""
    hypotheses: list[DiagnosticHypothesisResult] = Field(default_factory=list)
    key_findings: list[str] = Field(default_factory=list)
    action_items: list[DiagnosticActionItem] = Field(default_factory=list)
    follow_up_suggestions: list[str] = Field(default_factory=list)

    @field_validator("executive_summary", mode="before")
    @classmethod
    def _v_str(cls, value: Any) -> str:
        return _coerce_str(value)

    @field_validator("key_findings", "follow_up_suggestions", mode="before")
    @classmethod
    def _v_list(cls, value: Any) -> list[str]:
        return _coerce_str_list(value)


class ReflectionPlanOutput(BaseModel):
    """Bounded round-2 reflection decision to deepen drill-down or heal failed/empty cards."""

    should_deepen: bool = False
    reason: str = ""
    follow_up_cards: list[HypothesisPlanItem] = Field(default_factory=list)

    @field_validator("reason", mode="before")
    @classmethod
    def _v_reason(cls, value: Any) -> str:
        return _coerce_str(value)


REFLECTOR_SYSTEM = """你是 MetricPilot 的自主诊断反思官（Reflection Agent）。第一轮大盘摸底与第二轮假设下钻已经完成，系统检测到部分第一轮下钻【存在极度集中的重磅异常】或【部分查询未命中/失败】。

请你决定是否需要追加 **最多 1~2 张** 更深粒度的补充追查卡片（`follow_up_cards`）：
1. 如果第一轮下钻已定位到“高退款渠道×品类”或“高集中异常组合”，可继续顺藤摸瓜追查**具体商品 SKU、促销活动（campaign）或客户大区**，找出最终责任对象（排序取 Top 10）。
2. 如果第一轮某张下钻失败或 0 行返回，请换一个目录中真实存在的字段/角度补查，避免直接放弃。
3. 严禁幻想目录中不存在的表或字段；若已有证据已足够清晰回答核心问题，可设 `should_deepen=false`。

严格输出 JSON：
{
  "should_deepen": true,
  "reason": "一句话说明为什么要追加追查",
  "follow_up_cards": [
    {
      "id": "reflect_1",
      "hypothesis": "更深一层的归因聚焦问题",
      "rationale": "基于第一轮下钻结果的补充逻辑",
      "card_title": "深度追查卡片标题",
      "card_kind": "chart",
      "drill_down_query": "可直接交给 SQL 专家执行的深挖取数指令（按核心异常排序取 Top 10）"
    }
  ]
}"""


MACRO_SCAN_SYSTEM = """你是 MetricPilot 的自主经营体检规划师（Autonomous Profiler）。请阅读当前知识库的表结构、指标、日期边界与用户关注方向（如有），设计 **3 张全局摸底卡片** 以快速评估整体盘面并暴露潜在异常。

### 规划要求
1. 结合目录中的真实日期边界（如 min_date ~ max_date）锁定一个全局分析周期，写入 `scope_note` 并在 3 张卡片 `sub_query` 中保持一致口径。
2. 固定输出 **3 张互补卡片**：
   - 第 1 张：`kind="kpi"`, `span="full"`。查询单行多列核心汇总 KPI（例如总额、净额、利润、率类指标、订单数等，不要 GROUP BY）。
   - 第 2 张：`kind="chart"`, `span="full"`。若存在时间字段，按月/周查看核心指标与率类指标（如退款率/毛利率）走势；若无时间字段，按核心主维度排名前 10。
   - 第 3 张：`kind="chart"`, `span="half"`。按最重要业务维度（如渠道/品类/承运商/区域）对比规模、利润/效率或异常率指标。
3. `sub_query` 必须只引用目录中真实存在的表、维度和指标，保证 Text2SQL 专家可直接执行。

严格输出如下 JSON（不要输出额外文本）：
{
  "title": "知识库经营体检与深度诊断报告标题",
  "subtitle": "一句话副标题说明本次自主体检范围",
  "scope_note": "统一统计周期与核心口径说明",
  "sections": [
    {"id": "macro_kpi", "title": "全局核心指标概览", "kind": "kpi", "span": "full", "sub_query": "..."},
    {"id": "macro_trend", "title": "周期趋势与波动扫描", "kind": "chart", "span": "full", "sub_query": "..."},
    {"id": "macro_dim", "title": "核心维度结构与异常对比", "kind": "chart", "span": "half", "sub_query": "..."}
  ]
}"""


HYPOTHESIZER_SYSTEM = """你是 MetricPilot 的首席自主诊断分析师（Hypothesis Agent）。系统已经完成了对当前知识库的第一轮全局摸底和确定性异常扫描。请你结合【知识库目录】【摸底卡片真实数据】和【Python 检测到的异常信号】，提出 **1~3 个可验证、可证伪的具体诊断假设**，并为每个假设设计一条精准的下钻 SQL 问数指令。

### 核心准则
1. **针对真实异常下钻**：如果检测到某月骤降/飙升（如 3 月下跌）、某维度退款率异常高、毛利率偏低或头部高度集中，假设必须直指具体原因（例如拆解特定异常月 vs 正常月的各渠道/品类贡献度，或交叉对比异常维度的订单量/退款率/毛利率）。
2. **如果大盘整体平稳**：依然可以提出 1~2 个高价值深度探索假设（如“高价值客户/高毛利品类是否存在结构性增长机会？”或“头部渠道与区域是否存在交叉互补空间？”）。
3. **只查现有表和字段**：每条 `drill_down_query` 必须严格基于知识库目录真实存在的表与字段编写，绝不幻想不存在的字段（如无物流字段就不要查签收时长）。
4. 最多输出 **3** 个假设，每个假设配一张清晰的下钻证据卡片（`card_title` + `drill_down_query`）。
5. **控制下钻粒度，便于图表阅读**：每条 `drill_down_query` 聚焦 1~2 个核心维度；若做多维交叉（如渠道×品类、品类×区域），请明确指定按核心异常指标（如退款额、毛利额或降幅）排序并仅取 **Top 10** 重点组合，避免返回几十行笛卡尔积；同时优先覆盖“渠道、品类、大区”等最直接的归因维度。

严格输出 JSON：
{
  "anomalies_noticed": ["用一句话总结观察到的异常或关键信号（基于输入数字）"],
  "hypotheses": [
    {
      "id": "hyp_1",
      "hypothesis": "明确的可证伪业务假设（例如：2025年3月业绩骤降主要由特定渠道与音频品类高退款驱动）",
      "rationale": "为什么从摸底数据推断出这个假设",
      "card_title": "下钻证据卡片标题",
      "card_kind": "chart",
      "drill_down_query": "可直接交给 SQL 专家执行的完整下钻问数指令"
    }
  ]
}"""


DIAGNOSIS_SYNTHESIZER_SYSTEM = """你是 MetricPilot 的首席诊断报告官（Chief Diagnosis Synthesizer）。你现在拥有【第一轮摸底卡片】和【第二轮假设下钻证据卡片】的全部真实 SQL 结果。请输出一份结构严谨、结论可追溯、可直接落地的经营诊断报告。

### 严格约束
1. **绝对数字忠实**：`executive_summary`、`evidence_summary`、`key_findings`、`action_items` 中引用的所有数值、百分比、月份、维度名称必须严格来自输入的真实卡片数据，严禁编造。
2. **逐条裁定假设**：针对输入中的每一个待验证假设 `id`，结合对应下钻证据卡片真实结果给出裁定：
   - `"confirmed"`（已证实）
   - `"partially_confirmed"`（部分成立）
   - `"refuted"`（已证伪）
   并在 `evidence_section_id` 中填入对应证据卡片 `id`，在 `evidence_summary` 中写出支撑裁定的关键数字。
3. **可执行行动建议**：输出 2~4 条按 `P0`（紧急止血/高影响）、`P1`（重点优化）、`P2`（长期机制）分级的 `action_items`，每条必须明确指出具体动作对象（`target`）、量化依据（`rationale`）与预期收益方向（`expected_impact`）。

严格输出 JSON：
{
  "executive_summary": "2~3 句话概括全局表现、发现的核心问题与核心根因",
  "hypotheses": [
    {
      "id": "hyp_1",
      "hypothesis": "假设描述",
      "verdict": "confirmed",
      "evidence_section_id": "drill_hyp_1",
      "evidence_summary": "引用下钻卡片的真实数据说明为什么证实或证伪"
    }
  ],
  "key_findings": ["结合数字的发现1", "结合数字的发现2", "..."],
  "action_items": [
    {
      "priority": "P0",
      "title": "行动标题",
      "target": "聚焦渠道/品类/周期/对象",
      "rationale": "量化问题依据",
      "expected_impact": "预期改善方向"
    }
  ],
  "follow_up_suggestions": ["适合继续深挖的下一跳追问1", "追问2"]
}"""


def _build_fallback_macro_blueprint(kb_name: str, query: str) -> MacroScanBlueprint:
    focus = f"（重点关注：{query}）" if query else ""
    return MacroScanBlueprint(
        title=f"{kb_name} · AI 自主经营体检报告",
        subtitle=f"基于知识库数据自动完成大盘摸底、异常扫描与下钻归因{focus}",
        scope_note="按当前知识库可用数据周期统计全量核心指标",
        sections=[
            ReportSectionPlan(
                id="macro_kpi",
                title="全局核心指标概览",
                kind="kpi",
                span="full",
                sub_query=f"汇总统计{kb_name}全部可用周期的成交总额、净销售额、毛利额、毛利率（%）、退款率（%）和订单总数",
            ),
            ReportSectionPlan(
                id="macro_trend",
                title="周期趋势与波动扫描",
                kind="chart",
                span="full",
                sub_query=f"按月统计{kb_name}全部可用周期的成交总额和退款率（%）变化趋势",
            ),
            ReportSectionPlan(
                id="macro_dim",
                title="核心维度结构与异常对比",
                kind="chart",
                span="half",
                sub_query=f"按主要业务维度统计{kb_name}的成交总额、毛利率（%）和退款率（%）对比",
            ),
        ],
    )


def _compact_sections_for_prompt(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    compact: list[dict[str, Any]] = []
    for sec in sections:
        compact.append(
            {
                "id": sec.get("id"),
                "stage": sec.get("stage"),
                "hypothesis_id": sec.get("hypothesis_id"),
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
    return compact


async def _execute_section_plan(
    *,
    plan: ReportSectionPlan,
    stage: Literal["macro", "drilldown", "reflection"],
    hypothesis_id: str | None,
    state: dict[str, Any],
    runtime: Any,
    writer: Any,
    sql_runner: Any,
    report_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    agent_name = (
        "analyst_scanner"
        if stage == "macro"
        else ("analyst_reflector" if stage == "reflection" else "analyst_verifier")
    )
    prefix = (
        "摸底取数"
        if stage == "macro"
        else ("深度追查" if stage == "reflection" else "下钻验证")
    )
    step_label = f"{prefix}：{plan.title}"
    writer(
        {
            "type": "agent_step",
            "agent": agent_name,
            "step": step_label,
            "sub_query": plan.sub_query,
            "status": "running",
        }
    )

    def _scoped_writer(evt: dict[str, Any]) -> None:
        if isinstance(evt, dict) and evt.get("type") == "agent_step":
            writer({**evt, "sub_query": plan.sub_query})

    sec_out: dict[str, Any] = {
        "id": plan.id,
        "title": plan.title,
        "kind": plan.kind,
        "span": plan.span,
        "sub_query": plan.sub_query,
        "stage": stage,
        "status": "done",
        "columns": [],
        "rows": [],
        "row_count": 0,
        "truncated": False,
        "sql": "",
    }
    if hypothesis_id:
        sec_out["hypothesis_id"] = hypothesis_id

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
        logger.warning("autonomous_section_failed", section_id=plan.id, error=str(exc))
        sec_out["status"] = "error"
        sec_out["error"] = str(exc)
        sql_res = {"sub_query": plan.sub_query, "error": str(exc)}

    writer(
        {
            "type": "agent_step",
            "agent": agent_name,
            "step": step_label,
            "sub_query": plan.sub_query,
            "status": "error" if sec_out["status"] == "error" else "done",
        }
    )
    writer({"type": "report_section", "report_id": report_id, "section": sec_out})
    return sec_out, sql_res


async def run_autonomous_diagnosis(state: dict[str, Any], runtime: Any) -> dict[str, Any]:
    """Run 5-stage autonomous data analysis: profile -> macro scan -> hypothesize -> verify -> diagnose."""
    writer = runtime.stream_writer
    llm = runtime.context["llm"]
    fast_llm = runtime.context.get("fast_llm") or llm
    sql_runner = runtime.context["sql_runner"]

    query = (state.get("rewritten_query") or state.get("query") or "").strip()
    kb_id = state["knowledge_base_id"]
    kb_name = state.get("knowledge_base_name") or kb_id
    catalog_summary = state.get("catalog_summary", "")
    now_text = format_current_time_context()

    # --- Stage 1: Profile KB & plan 3 macro scan cards ---
    writer(
        {
            "type": "agent_step",
            "agent": "analyst_profiler",
            "step": "剖析知识库结构并规划全局摸底",
            "status": "running",
            "model_tier": "fast",
        }
    )
    try:
        human_msg = (
            f"当前系统时间：{now_text}\n"
            f"目标知识库：{kb_name}\n"
            f"用户重点关注：{query or '（未指定具体方向，请对全库核心经营指标做全面体检）'}\n\n"
            f"知识库目录摘要：\n{catalog_summary}"
        )
        plan_resp = await fast_llm.ainvoke(
            [SystemMessage(content=MACRO_SCAN_SYSTEM), HumanMessage(content=human_msg)]
        )
        blueprint = MacroScanBlueprint.model_validate(
            _parse_json_object(_extract_text(plan_resp.content))
        )
        if not blueprint.sections:
            blueprint = _build_fallback_macro_blueprint(kb_name, query)
    except Exception as exc:
        reraise_if_fatal_llm_error(exc)
        logger.warning("autonomous_profiler_fallback", error=str(exc))
        blueprint = _build_fallback_macro_blueprint(kb_name, query)

    seen_ids: set[str] = set()
    macro_plans: list[ReportSectionPlan] = []
    for idx, sec in enumerate(blueprint.sections[:3], start=1):
        sec_id = sec.id or f"macro_{idx}"
        if sec_id in seen_ids:
            sec_id = f"{sec_id}_{idx}"
        seen_ids.add(sec_id)
        span: Literal["full", "half"] = "full" if sec.kind == "kpi" else sec.span
        macro_plans.append(
            ReportSectionPlan(
                id=sec_id,
                title=sec.title or f"摸底卡片 {idx}",
                kind=sec.kind,
                span=span,
                sub_query=sec.sub_query or f"统计{kb_name}核心指标",
            )
        )

    report_id = uuid.uuid4().hex[:12]
    report_title = blueprint.title or f"{kb_name} · AI 自主经营体检报告"

    writer(
        {
            "type": "agent_step",
            "agent": "analyst_profiler",
            "step": "剖析知识库结构并规划全局摸底",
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
            "stage": "macro",
            "status": "loading",
        }
        for p in macro_plans
    ]
    writer(
        {
            "type": "report_blueprint",
            "report_id": report_id,
            "report_kind": "autonomous_diagnosis",
            "title": report_title,
            "subtitle": blueprint.subtitle or "AI 自主摸底、异常扫描、下钻验证与经营诊断",
            "scope_note": blueprint.scope_note,
            "knowledge_base_id": kb_id,
            "kb_name": kb_name,
            "generated_at": now_text,
            "sections": initial_sections,
        }
    )

    # --- Stage 2: Execute macro scan concurrently + deterministic anomaly scan ---
    macro_pairs = await asyncio.gather(
        *(
            _execute_section_plan(
                plan=p,
                stage="macro",
                hypothesis_id=None,
                state=state,
                runtime=runtime,
                writer=writer,
                sql_runner=sql_runner,
                report_id=report_id,
            )
            for p in macro_plans
        )
    )
    macro_sections = [pair[0] for pair in macro_pairs]
    all_sql_results = [pair[1] for pair in macro_pairs]

    anomalies = scan_deterministic_anomalies(macro_sections)
    writer(
        {
            "type": "agent_step",
            "agent": "analyst_scanner",
            "step": f"确定性异常扫描完成（捕获 {len(anomalies)} 条异动信号）",
            "status": "done",
        }
    )
    if anomalies:
        writer({"type": "report_anomalies", "report_id": report_id, "anomalies": anomalies})

    # --- Stage 3: Propose falsifiable hypotheses & drill-down queries ---
    writer(
        {
            "type": "agent_step",
            "agent": "analyst_hypothesizer",
            "step": "提出可验证诊断假设并规划下钻",
            "status": "running",
            "model_tier": "strong",
        }
    )
    hyp_plan = HypothesisPlanOutput()
    try:
        hyp_human = (
            f"当前系统时间：{now_text}\n"
            f"目标知识库：{kb_name}\n"
            f"用户关注焦点：{query or '全面体检与问题诊断'}\n\n"
            f"知识库目录摘要：\n{catalog_summary}\n\n"
            f"Python 确定性异常扫描信号：\n"
            f"{json.dumps(anomalies or ['未检测到剧烈环比突变，请进一步探索结构性增长机会或尾部风险'], ensure_ascii=False)}\n\n"
            f"第一轮摸底真实数据：\n"
            f"{json.dumps(_compact_sections_for_prompt(macro_sections), ensure_ascii=False, default=str)}"
        )
        hyp_resp = await llm.ainvoke(
            [SystemMessage(content=HYPOTHESIZER_SYSTEM), HumanMessage(content=hyp_human)]
        )
        hyp_plan = HypothesisPlanOutput.model_validate(
            _parse_json_object(_extract_text(hyp_resp.content))
        )
    except Exception as exc:
        reraise_if_fatal_llm_error(exc)
        logger.warning("autonomous_hypothesizer_fallback", error=str(exc))
        hyp_plan = HypothesisPlanOutput(anomalies_noticed=anomalies, hypotheses=[])

    merged_anomalies: list[str] = []
    for item in [*anomalies, *hyp_plan.anomalies_noticed]:
        if item and item not in merged_anomalies:
            merged_anomalies.append(item)
    merged_anomalies = merged_anomalies[:6]

    planned_hyps: list[HypothesisPlanItem] = []
    for idx, hyp in enumerate(hyp_plan.hypotheses[:3], start=1):
        if not hyp.drill_down_query:
            continue
        hyp_id = hyp.id or f"hyp_{idx}"
        if any(p.id == hyp_id for p in planned_hyps):
            hyp_id = f"{hyp_id}_{idx}"
        planned_hyps.append(
            HypothesisPlanItem(
                id=hyp_id,
                hypothesis=hyp.hypothesis or f"下钻验证假设 {idx}",
                rationale=hyp.rationale,
                card_title=hyp.card_title or f"假设 {idx} 验证证据",
                card_kind=hyp.card_kind,
                drill_down_query=hyp.drill_down_query,
            )
        )

    writer(
        {
            "type": "agent_step",
            "agent": "analyst_hypothesizer",
            "step": "提出可验证诊断假设并规划下钻",
            "intent": f"共 {len(planned_hyps)} 项假设",
            "status": "done",
            "model_tier": "strong",
        }
    )

    # --- Stage 4: Execute drill-down verification concurrently ---
    drilldown_sections: list[dict[str, Any]] = []
    if planned_hyps:
        drill_plans: list[tuple[HypothesisPlanItem, ReportSectionPlan]] = []
        for idx, hyp in enumerate(planned_hyps, start=1):
            sec_id = f"drill_{hyp.id}"
            if sec_id in seen_ids:
                sec_id = f"{sec_id}_{idx}"
            seen_ids.add(sec_id)
            sec_plan = ReportSectionPlan(
                id=sec_id,
                title=hyp.card_title,
                kind=hyp.card_kind,
                span="full" if (len(planned_hyps) == 2 and idx == 2) else "half",
                sub_query=hyp.drill_down_query,
            )
            drill_plans.append((hyp, sec_plan))
            writer(
                {
                    "type": "report_section",
                    "report_id": report_id,
                    "section": {
                        "id": sec_plan.id,
                        "title": sec_plan.title,
                        "kind": sec_plan.kind,
                        "span": sec_plan.span,
                        "sub_query": sec_plan.sub_query,
                        "stage": "drilldown",
                        "hypothesis_id": hyp.id,
                        "status": "loading",
                    },
                }
            )

        drill_pairs = await asyncio.gather(
            *(
                _execute_section_plan(
                    plan=sec_plan,
                    stage="drilldown",
                    hypothesis_id=hyp.id,
                    state=state,
                    runtime=runtime,
                    writer=writer,
                    sql_runner=sql_runner,
                    report_id=report_id,
                )
                for hyp, sec_plan in drill_plans
            )
        )
        drilldown_sections = [pair[0] for pair in drill_pairs]
        all_sql_results.extend(pair[1] for pair in drill_pairs)

    # --- Stage 4.5: Bounded multi-hop reflection round (max 1 round, up to 2 deep-dive cards) ---
    reflection_sections: list[dict[str, Any]] = []
    need_reflect, reflect_reason = should_trigger_reflection(drilldown_sections)
    max_extra_cards = max(0, 8 - len(macro_sections) - len(drilldown_sections))
    if need_reflect and drilldown_sections and max_extra_cards > 0:
        writer(
            {
                "type": "agent_step",
                "agent": "analyst_reflector",
                "step": "自主反思并决定是否追加深挖",
                "status": "running",
                "model_tier": "fast",
            }
        )
        reflect_plan = ReflectionPlanOutput()
        try:
            reflect_human = (
                f"当前系统时间：{now_text}\n"
                f"目标知识库：{kb_name}\n"
                f"触发反思原因：{reflect_reason}\n\n"
                f"知识库目录摘要：\n{catalog_summary}\n\n"
                f"已执行的摸底与第一轮下钻卡片结果：\n"
                f"{json.dumps(_compact_sections_for_prompt([*macro_sections, *drilldown_sections]), ensure_ascii=False, default=str)}"
            )
            reflect_resp = await fast_llm.ainvoke(
                [SystemMessage(content=REFLECTOR_SYSTEM), HumanMessage(content=reflect_human)]
            )
            reflect_plan = ReflectionPlanOutput.model_validate(
                _parse_json_object(_extract_text(reflect_resp.content))
            )
        except Exception as exc:
            reraise_if_fatal_llm_error(exc)
            logger.warning("autonomous_reflector_fallback", error=str(exc))
            reflect_plan = ReflectionPlanOutput()

        valid_reflect_items = [
            item
            for item in reflect_plan.follow_up_cards[: min(2, max_extra_cards)]
            if item.drill_down_query
        ]
        if reflect_plan.should_deepen and valid_reflect_items:
            reflect_plans: list[tuple[HypothesisPlanItem, ReportSectionPlan]] = []
            for idx, item in enumerate(valid_reflect_items, start=1):
                sec_id = f"reflect_{idx}"
                if sec_id in seen_ids:
                    sec_id = f"{sec_id}_{uuid.uuid4().hex[:4]}"
                seen_ids.add(sec_id)
                sec_plan = ReportSectionPlan(
                    id=sec_id,
                    title=item.card_title or f"深度追查 {idx}",
                    kind=item.card_kind,
                    span="full" if len(valid_reflect_items) == 1 else "half",
                    sub_query=item.drill_down_query,
                )
                reflect_plans.append((item, sec_plan))
                writer(
                    {
                        "type": "report_section",
                        "report_id": report_id,
                        "section": {
                            "id": sec_plan.id,
                            "title": sec_plan.title,
                            "kind": sec_plan.kind,
                            "span": sec_plan.span,
                            "sub_query": sec_plan.sub_query,
                            "stage": "reflection",
                            "status": "loading",
                        },
                    }
                )

            reflect_pairs = await asyncio.gather(
                *(
                    _execute_section_plan(
                        plan=sec_plan,
                        stage="reflection",
                        hypothesis_id=None,
                        state=state,
                        runtime=runtime,
                        writer=writer,
                        sql_runner=sql_runner,
                        report_id=report_id,
                    )
                    for _, sec_plan in reflect_plans
                )
            )
            reflection_sections = [pair[0] for pair in reflect_pairs]
            all_sql_results.extend(pair[1] for pair in reflect_pairs)

        writer(
            {
                "type": "agent_step",
                "agent": "analyst_reflector",
                "step": "自主反思并决定是否追加深挖",
                "intent": f"追加 {len(reflection_sections)} 张深挖卡"
                if reflection_sections
                else "现有证据充分，无需追加",
                "status": "done",
                "model_tier": "fast",
            }
        )

    all_sections = [*macro_sections, *drilldown_sections, *reflection_sections]
    post_anomalies = scan_deterministic_anomalies(all_sections)
    for sig in post_anomalies:
        if sig and sig not in merged_anomalies:
            merged_anomalies.append(sig)
    merged_anomalies = merged_anomalies[:8]
    if merged_anomalies:
        writer({"type": "report_anomalies", "report_id": report_id, "anomalies": merged_anomalies})

    # --- Stage 5: Synthesize verdicts, quantified findings, and P0-P2 recommendations ---
    writer(
        {
            "type": "agent_step",
            "agent": "analyst_synthesizer",
            "step": "综合证据链结论与 P0/P1/P2 行动建议",
            "status": "running",
            "model_tier": "strong",
        }
    )

    try:
        synth_human = (
            f"当前系统时间：{now_text}\n"
            f"目标知识库：{kb_name}\n"
            f"报告标题：{report_title}\n"
            f"统一口径：{blueprint.scope_note or '默认全周期'}\n\n"
            f"检测到的异常信号：\n{json.dumps(merged_anomalies, ensure_ascii=False)}\n\n"
            f"提出的假设列表：\n"
            f"{json.dumps([h.model_dump() for h in planned_hyps], ensure_ascii=False)}\n\n"
            f"全部卡片真实执行结果（包含宏观看板与下钻证据卡片）：\n"
            f"{json.dumps(_compact_sections_for_prompt(all_sections), ensure_ascii=False, default=str)}"
        )
        diag_result: AutonomousDiagnosisOutput | None = None
        last_raw_text = ""
        last_parse_err: Exception | None = None
        for attempt in range(2):
            if attempt == 0:
                messages = [
                    SystemMessage(content=DIAGNOSIS_SYNTHESIZER_SYSTEM),
                    HumanMessage(content=synth_human),
                ]
            else:
                logger.warning(
                    "autonomous_synthesizer_json_retry",
                    error=str(last_parse_err),
                )
                messages = [
                    SystemMessage(content=DIAGNOSIS_SYNTHESIZER_SYSTEM),
                    HumanMessage(content=synth_human),
                    AIMessage(content=last_raw_text[:6000]),
                    HumanMessage(
                        content=(
                            f"你刚才输出的 JSON 解析或校验失败：{last_parse_err}。"
                            "请严格修复为合法的 RFC 8259 纯 JSON 对象："
                            "不要包含多余尾逗号、字符串内的双引号必须转义、不要输出 Markdown 或额外解释。"
                        )
                    ),
                ]
            if attempt == 0:
                last_raw_text = await stream_json_field(
                    llm,
                    messages,
                    field_name="executive_summary",
                    writer=writer,
                    event_type="report_summary_delta",
                    extra_payload={"report_id": report_id},
                )
            else:
                synth_resp = await llm.ainvoke(messages)
                last_raw_text = _extract_text(synth_resp.content)
            try:
                diag_result = AutonomousDiagnosisOutput.model_validate(
                    _parse_json_object(last_raw_text)
                )
                break
            except (json.JSONDecodeError, ValueError) as parse_exc:
                last_parse_err = parse_exc
                if attempt == 1:
                    raise
        assert diag_result is not None
        diag = diag_result
    except Exception as exc:
        reraise_if_fatal_llm_error(exc)
        logger.warning("autonomous_synthesizer_fallback", error=str(exc))
        ok_count = sum(1 for s in all_sections if s["status"] == "done")
        diag = AutonomousDiagnosisOutput(
            executive_summary=f"已完成《{report_title}》共 {ok_count}/{len(all_sections)} 张摸底与下钻证据卡片的采集与诊断。",
            hypotheses=[
                DiagnosticHypothesisResult(
                    id=h.id,
                    hypothesis=h.hypothesis,
                    verdict="partially_confirmed",
                    evidence_section_id=f"drill_{h.id}",
                    evidence_summary="已完成对应下钻查询，请查看证据卡片数据明细。",
                )
                for h in planned_hyps
            ],
            key_findings=[
                f"{s['title']}：共返回 {s.get('row_count', 0)} 条数据。"
                for s in all_sections
                if s["status"] == "done"
            ][:4],
            action_items=[
                DiagnosticActionItem(
                    priority="P1",
                    title="针对异常维度做专项复盘",
                    target="异常波动渠道或品类",
                    rationale="结合上方异常扫描信号与下钻证据卡进行跟进",
                    expected_impact="提升整体经营稳定性与利润率",
                )
            ],
            follow_up_suggestions=[],
        )

    flat_recommendations = [
        f"[{item.priority}] {item.title}（{item.target or '核心业务'}）：{item.rationale}"
        + (f" → 预期：{item.expected_impact}" if item.expected_impact else "")
        for item in diag.action_items
    ]
    hypotheses_dump = [h.model_dump() for h in diag.hypotheses]
    actions_dump = [a.model_dump() for a in diag.action_items]
    suggestions = diag.follow_up_suggestions[:3]
    verification_stats = verify_diagnosis_fidelity(
        {
            "executive_summary": diag.executive_summary,
            "hypotheses": hypotheses_dump,
            "key_findings": diag.key_findings,
            "action_items": actions_dump,
        },
        all_sections,
    )

    writer(
        {
            "type": "agent_step",
            "agent": "analyst_synthesizer",
            "step": "综合证据链结论与 P0/P1/P2 行动建议",
            "status": "done",
            "model_tier": "strong",
        }
    )
    writer(
        {
            "type": "report_complete",
            "report_id": report_id,
            "executive_summary": diag.executive_summary,
            "key_findings": diag.key_findings,
            "recommendations": flat_recommendations,
            "anomalies": merged_anomalies,
            "hypotheses": hypotheses_dump,
            "action_items": actions_dump,
            "verification_stats": verification_stats,
            "reflection_count": len(reflection_sections),
            "follow_up_suggestions": suggestions,
        }
    )

    report_payload = {
        "report_id": report_id,
        "report_kind": "autonomous_diagnosis",
        "knowledge_base_id": kb_id,
        "title": report_title,
        "subtitle": blueprint.subtitle or "AI 自主摸底、异常扫描、下钻验证与经营诊断",
        "scope_note": blueprint.scope_note,
        "kb_name": kb_name,
        "generated_at": now_text,
        "sections": all_sections,
        "executive_summary": diag.executive_summary,
        "key_findings": diag.key_findings,
        "recommendations": flat_recommendations,
        "anomalies": merged_anomalies,
        "hypotheses": hypotheses_dump,
        "action_items": actions_dump,
        "verification_stats": verification_stats,
        "reflection_count": len(reflection_sections),
        "follow_up_suggestions": suggestions,
    }
    return {
        "sql_results": all_sql_results,
        "report_payload": report_payload,
        "final_answer": f"{report_title}：{diag.executive_summary}",
        "follow_up_suggestions": suggestions,
    }
