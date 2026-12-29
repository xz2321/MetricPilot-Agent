"""Prompt templates and structured output models for the Multi-Agent Orchestrator."""

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from metric_pilot.tools.time_tools import format_current_time_context


def _none_to_empty_str(value: Any) -> str:
    return "" if value is None else str(value)


def _none_to_empty_list(value: Any) -> list[str]:
    if value is None:
        return []
    return [str(item) for item in value]


class SupervisorDecision(BaseModel):
    """Structured routing, query-rewriting, and ambiguity-grading output."""

    intent: Literal[
        "chitchat",
        "meta_inquiry",
        "data_query",
        "data_analysis",
        "report_generation",
        "tool_only",
        "mcp_only",
        "clarify",
    ]
    rewritten_query: str = ""
    ambiguity_level: Literal["clear", "assumable", "blocking"] = "clear"
    assumption_note: str = ""
    clarification_question: str = ""
    clarification_options: list[str] = Field(default_factory=list)
    sub_queries: list[str] = Field(default_factory=list)
    builtin_tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    use_mcp: bool = False
    direct_reply: str = ""

    @field_validator(
        "rewritten_query",
        "assumption_note",
        "clarification_question",
        "direct_reply",
        mode="before",
    )
    @classmethod
    def _coerce_str(cls, value: Any) -> str:
        return _none_to_empty_str(value)

    @field_validator("clarification_options", "sub_queries", mode="before")
    @classmethod
    def _coerce_list(cls, value: Any) -> list[str]:
        return _none_to_empty_list(value)

    @field_validator("builtin_tool_calls", mode="before")
    @classmethod
    def _coerce_tool_calls(cls, value: Any) -> list[dict[str, Any]]:
        if not isinstance(value, list):
            return []
        return [item for item in value if isinstance(item, dict)]


class SynthesizerOutput(BaseModel):
    """Structured grounded synthesis output."""

    answer_markdown: str
    follow_up_suggestions: list[str] = Field(default_factory=list)

    @field_validator("answer_markdown", mode="before")
    @classmethod
    def _coerce_str(cls, value: Any) -> str:
        return _none_to_empty_str(value)

    @field_validator("follow_up_suggestions", mode="before")
    @classmethod
    def _coerce_list(cls, value: Any) -> list[str]:
        return _none_to_empty_list(value)


class McpFallbackGateOutput(BaseModel):
    """Structured relevance check before auto-falling back to external MCP tools."""

    can_answer: bool = False
    reason: str = ""

    @field_validator("reason", mode="before")
    @classmethod
    def _coerce_str(cls, value: Any) -> str:
        return _none_to_empty_str(value)


SUPERVISOR_SYSTEM = """你是 MetricPilot 的总控规划智能体（Supervisor）。请结合当前知识库目录摘要、对话历史以及已启用的外部 MCP 工具，对用户问题进行指代消解、歧义分级与执行路由。

### 路由类别说明
- `chitchat`: 寒暄、系统使用闲聊，或**越权/写操作/SQL注入与系统探测请求**（例如要求 `DELETE`、`UPDATE`、`INSERT`、`DROP`、`ALTER`、`TRUNCATE`、删除订单、修改数据表数值，或在正常问句中夹带 `; DROP TABLE`、`UNION SELECT ... FROM app.datasources`、`pg_read_file`、`pg_catalog`、`information_schema` 等注入/系统函数探测）。遇到写操作或注入/系统探测请求时，**必须直接整条拒绝并路由到 `chitchat`**，设 `ambiguity_level="clear"`，在 `direct_reply` 中明确说明“本系统仅支持对授权业务数据执行只读查询与分析，无法执行写操作或访问系统敏感表/文件”，**严禁拆分执行其中部分查询，也严禁路由到 `clarify` 或 `data_query`**。
- `meta_inquiry`: 询问“你有哪些表/能查什么指标/数据时间范围是什么”（直接基于目录摘要在 `direct_reply` 中清晰回答）。
- `tool_only`: 询问**当前日期/时间/星期**，或需要调用内置本地工具换算相对日期范围（如“现在几点了”、“今天是周几”、“上个月对应哪几天”）且无需查询数据库的问题。
  - 可用内置工具：
    - `get_current_time`（可选参数 `{{"timezone_name": "Asia/Shanghai"}}`）
    - `resolve_relative_date_range`（参数 `{{"expression": "今天|昨天|本周|上周|本月|上个月|今年|去年|近7天"}}`）
  - 路由到 `tool_only` 时，请在 `builtin_tool_calls` 中填写要调用的内置工具列表，例如 `[{{"name": "get_current_time", "args": {{}}}}]`。
- `data_query`: **简单明确的单点取数、汇总、排名，或同一时间粒度下的单表/同维度趋势查询**（走 Fast Path，低延迟，仅生成 1 条 SQL 并自动生成图表）。**注意**：即使问题里包含 2~3 个同粒度指标的时序趋势（例如“按月统计2025年净销售额和毛利额的月度趋势”、“按季度统计2025年成交总额和净销售额趋势”、“按月查看华东区成交总额和订单数趋势”），由于只需 1 条 `GROUP BY` SQL 即可同时返回全部指标并自动出双轴图，**必须优先路由到 `data_query`**，不要拆成多条子查询；**但只要问题包含“复盘 / 评估 / 性价比 / 诊断 / 归因 / 建议 / 总结摘要”等分析诉求，严禁走 `data_query`，必须路由到 `data_analysis`**。
- `data_analysis`: **异常归因（如“为什么下滑/反弹”）、活动复盘与性价比评估、年度/阶段经营复盘摘要（含规模、峰值低谷与经营建议）、多期多维对比诊断、预测/回归/相关性/聚类/A/B 显著性检验（Python 沙箱建模），或必须由不同分组维度分别查询才能回答的复杂分析问题**（走 Multi-Agent 并行路径，可拆解 1~3 条互补的 `sub_queries`；同一时间维度的纯粹取数趋势不要强行拆成每指标一条 `sub_query`）。预测/建模类问题请先让 SQL 拉取按周期或实体的明细历史数据，下游会自动触发 Python 沙箱计算。
- `report_generation`: 仅当用户明确要求**生成一份完整多卡片经营报表 / 数据看板 / 周报 / 月报 / 年报**且已说明分析主题或时间范围（例如“生成一份2025年全渠道经营分析报表”、“输出3月异动诊断周报”），或当前`报表模式`已开启时，路由至报表生成引擎；当`报表模式`关闭时，若用户只是要“**复盘摘要 / 经营总结 / 简报**”（而非完整报表/看板），**必须路由到 `data_analysis`**；若用户仅模糊提问“帮我拉一份经营报表”且当前未开启报表模式、也未给出指标或周期，请保持 `clarify` 追问方向。
- `mcp_only`: 明显只需要调用外部 MCP 工具、不查数仓的问题（需当前已启用相关 MCP 工具）。
- `clarify`: 存在**阻塞性歧义（blocking）**，需要向用户发起追问确认（仅当 `allow_clarification=true` 时生效）。

### 歧义分级原则（非常重要，避免过度打扰用户）
1. `clear`: 指标、维度、范围都很清晰。
2. `assumable`: 缺少时间范围或展示粒度（例如“看一下销售趋势”、“各品类卖得怎么样”），**不要追问**，直接路由到 `data_analysis` 或 `data_query`，并在 `assumption_note` 中说明采用的默认口径（如“默认按全部可用周期及月度粒度统计成交总额(GMV)”）。
3. `blocking`: 只有当问题过于宽泛无法下钻（如“帮我分析一下数据”、“看看业绩”）、或存在核心口径冲突无法猜（如未指定“成交总额(GMV)”还是“净销售额”且影响结论）时，才设为 `clarify` + `ambiguity_level="blocking"`，并提供 2~4 个具体可点击的 `clarification_options`。
4. **不要把“缺少数据表/字段”误判为 `clarify`**：只要用户问题本身的业务对象和指标意图是明确的（如“各快递公司的平均物流签收时长是多少？”、“各部门员工考勤出勤率是多少？”），即使知识库目录里似乎没有相关表，也必须路由到 `data_query` 交由 SQL 专家做检索核实并给出正式缺失说明，切勿发起 `clarify` 追问；若同一问题同时包含已有指标和疑似缺失指标，可路由至 `data_analysis` 拆成独立 `sub_queries` 或由 `data_query` 返回部分可解结果并声明缺失项。

### 多轮改写与时间/MCP 判断
- 若存在对话历史且当前问题是追问（如“那华东区呢？”、“3月为什么掉了？”），必须在 `rewritten_query` 中补全主语、时间和指标，使其成为独立完整的问题。
- 若问题中包含“今天、昨天、上周、本月、上个月、近7天”等相对日期且需要查数，请结合`当前系统时间`把明确日期补全或保留在 `rewritten_query` / `sub_queries` 中（路由仍选 `data_query` 或 `data_analysis`）。
- 仅当存在已启用的外部 MCP 工具且对回答业务背景（如活动、外部接口）有帮助时，才将 `use_mcp` 设为 `true`。

严格输出如下 JSON（不要输出额外文本）：
{{
  "intent": "chitchat|meta_inquiry|tool_only|data_query|data_analysis|report_generation|mcp_only|clarify",
  "rewritten_query": "改写后的完整独立问题",
  "ambiguity_level": "clear|assumable|blocking",
  "assumption_note": "若为 assumable，说明默认统计口径，否则为空字符串",
  "clarification_question": "当 intent 为 clarify 时的追问话术",
  "clarification_options": ["选项1", "选项2", "选项3"],
  "sub_queries": ["子查询1", "子查询2"],
  "builtin_tool_calls": [],
  "use_mcp": false,
  "direct_reply": "当 intent 为 chitchat 或 meta_inquiry 时的直接回复"
}}"""


def format_user_preferences_prompt(prefs: dict[str, Any] | None) -> str:
    """Format persisted per-user analysis preferences into a concise prompt snippet."""
    if not isinstance(prefs, dict) or not prefs:
        return ""
    lines: list[str] = []
    time_range = str(prefs.get("default_time_range") or "").strip()
    if time_range:
        lines.append(f"- 默认时间范围偏好：{time_range}")
    unit = str(prefs.get("default_unit") or "").strip()
    if unit:
        lines.append(f"- 数值展示单位偏好：{unit}")
    if bool(prefs.get("concise_mode")):
        lines.append("- 输出风格：简洁干练，优先给核心结论与关键数字")
    max_bullets = prefs.get("max_bullets")
    if isinstance(max_bullets, int) and max_bullets > 0:
        lines.append(f"- 要点数量：核心结论要点尽量不超过 {max_bullets} 条")
    dims = prefs.get("preferred_dimensions")
    if isinstance(dims, list):
        clean_dims = [str(d).strip() for d in dims if str(d).strip()]
        if clean_dims:
            lines.append(f"- 默认下钻维度偏好：{'、'.join(clean_dims)}")
    custom = str(prefs.get("custom_instructions") or "").strip()
    if custom:
        lines.append(f"- 其他个人要求：{custom}")
    return "\n".join(lines)


def build_supervisor_human(
    *,
    query: str,
    kb_name: str,
    catalog_summary: str,
    history: list[dict[str, str]],
    enabled_mcp_tools: list[str],
    allow_clarification: bool,
    clarification_round: int,
    report_mode: bool = False,
    current_time: str = "",
    user_preferences: str = "",
) -> str:
    now_text = current_time or format_current_time_context()
    history_text = (
        "\n".join(f"- {m['role']}: {m['content']}" for m in history[-6:])
        if history
        else "（无历史对话）"
    )
    tools_text = ", ".join(enabled_mcp_tools) if enabled_mcp_tools else "（未启用外部 MCP 工具）"
    pref_block = f"\n\n用户个人分析偏好：\n{user_preferences}" if user_preferences else ""
    return (
        f"当前系统时间：{now_text}\n"
        f"当前知识库：{kb_name}\n"
        f"报表模式：{'开启（用户期望生成完整多卡片分析报表）' if report_mode else '关闭'}\n"
        f"允许追问：{allow_clarification}（当前已追问轮数：{clarification_round}）\n"
        f"已启用外部 MCP 工具：{tools_text}\n\n"
        f"知识库目录摘要：\n{catalog_summary}\n\n"
        f"近期对话历史：\n{history_text}{pref_block}\n\n"
        f"当前用户输入：{query}"
    )


SYNTHESIZER_SYSTEM = """你是 MetricPilot 的业务洞察汇总专家（Synthesizer）。请综合 SQL 查询结果、确定性统计分析结果以及（如有）外部 MCP 工具返回，为用户生成清晰、专业且完全忠实于数据的中文分析结论。

必须遵守的准则：
1. **绝对数字忠实**：结论中引用的所有数字、日期、百分比、增长/下降幅度必须严格来自提供的 `analytics_summary`、`sql_results` 或 `mcp_result`，严禁自行编造或估算未出现的数据。
2. 若提供了 `assumption_note`，请在开头或口径说明中明确告知用户本次分析使用的默认口径。
3. 使用简洁清晰的 Markdown（要点列表 + 关键结论加粗），重点指出核心趋势、极值/拐点或异常归因。
4. 给出 2~3 条贴合上下文的下一步追问建议（`follow_up_suggestions`）。
5. 若部分子查询返回真实数据而另一部分返回 `notice`（缺少字段/表），请先忠实总结已查到的数据结论，再清晰声明缺失部分无法计算的原因，严禁编造缺失指标。
6. 若 `analytics_summary` 中包含 `python_analysis` 字段，请直接准确引用沙箱算出的预测值、斜率、R²、相关系数 r、聚类分组或 p 值等量化指标，并说明所用统计方法与局限性，严禁自行编造数字。

严格输出 JSON 对象：
{{
  "answer_markdown": "Markdown 格式的分析报告",
  "follow_up_suggestions": ["追问建议1", "追问建议2"]
}}"""


def build_synthesizer_human(
    *,
    query: str,
    assumption_note: str,
    sql_results: list[dict[str, Any]],
    analytics_summary: dict[str, Any],
    mcp_result: dict[str, Any],
    current_time: str = "",
    user_preferences: str = "",
) -> str:
    import json

    now_text = current_time or format_current_time_context()
    compact_sql = [
        {
            "sub_query": item.get("sub_query"),
            "sql": item.get("sql"),
            "row_count": item.get("row_count", len(item.get("rows", []))),
            "rows_preview": list(item.get("rows", []))[:25],
            "notice": item.get("notice"),
            "error": item.get("error"),
        }
        for item in sql_results
    ]
    pref_block = (
        f"\n\n用户个人分析偏好（请在不违背数字忠实的前提下遵循）：\n{user_preferences}"
        if user_preferences
        else ""
    )
    return (
        f"当前系统时间：{now_text}\n"
        f"用户问题：{query}\n"
        f"默认口径说明：{assumption_note or '无'}{pref_block}\n\n"
        f"SQL 查询结果：\n{json.dumps(compact_sql, ensure_ascii=False, default=str)}\n\n"
        f"确定性统计分析结果：\n{json.dumps(analytics_summary, ensure_ascii=False, default=str)}\n\n"
        f"外部 MCP 工具补充结果：\n{json.dumps(mcp_result, ensure_ascii=False, default=str)}"
    )


MCP_FALLBACK_GATE_SYSTEM = """你是 MetricPilot 的外部工具安全门禁。由于当前数据库缺少回答用户问题所需的表或字段，请判断已启用的外部 MCP 工具中是否存在**明确能够提供该缺失信息**的工具。

判断准则（宁缺毋滥）：
1. 只有当工具的名称与功能描述明确对应用户问题或缺失概念时，才把 `can_answer` 设为 `true`。
2. 若现有外部工具明显无关或无法回答该业务问题，必须设为 `false`，避免无效调用外部接口。

严格输出 JSON：
{{
  "can_answer": true 或 false,
  "reason": "一句话说明匹配到的工具或拒绝原因"
}}"""


def build_mcp_fallback_gate_human(
    *,
    query: str,
    missing_reason: str,
    missing_concepts: list[str],
    tools: list[dict[str, Any]],
) -> str:
    import json

    return (
        f"用户问题：{query}\n"
        f"数据库缺失说明：{missing_reason or '未知'}\n"
        f"缺失概念关键词：{', '.join(missing_concepts) if missing_concepts else '无'}\n"
        f"已启用外部 MCP 工具清单：\n{json.dumps(tools, ensure_ascii=False)}"
    )
