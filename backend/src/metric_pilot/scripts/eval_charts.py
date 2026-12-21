"""Evaluation suite for built-in analyst charts, dynamic LLM ECharts fallback, and graceful degradation."""

import argparse
import asyncio
import json
import statistics
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from metric_pilot.analytics.dynamic_charts import (
    _contains_unsafe_js,
    sanitize_and_validate_echarts_option,
)
from metric_pilot.scripts._auth_helper import fetch_auth_headers


def score_chart_case(
    case: dict[str, Any],
    *,
    rows: list[dict[str, Any]],
    chart: dict[str, Any] | None,
    steps: list[dict[str, Any]],
) -> dict[str, Any]:
    """Deterministically score a single chart benchmark case across SQL, chart type, safety, and grounding."""
    reasons: list[str] = []

    sql_ok = len(rows) >= 1
    if not sql_ok:
        reasons.append("SQL 未返回有效数据行")

    option = chart.get("option") if isinstance(chart, dict) else None
    series_raw = option.get("series") if isinstance(option, dict) else None
    if isinstance(series_raw, dict):
        series_list: list[Any] = [series_raw]
    elif isinstance(series_raw, list):
        series_list = list(series_raw)
    else:
        series_list = []

    expect_chart_present = bool(case.get("expect_chart_present", True))
    chart_present = (
        isinstance(chart, dict)
        and chart.get("chart_type") != "table_only"
        and isinstance(option, dict)
        and bool(series_list)
    )
    actual_chart_type = str(chart.get("chart_type") or "") if isinstance(chart, dict) else ""
    expect_dynamic = bool(case.get("expect_dynamic"))
    actual_is_dynamic = bool(chart.get("is_dynamic")) if isinstance(chart, dict) else False
    series_types = [str(s.get("type") or "") for s in series_list if isinstance(s, dict)]
    actual_note = str(chart.get("note") or "") if isinstance(chart, dict) else ""

    if not expect_chart_present:
        chart_type_match = not chart_present
        if chart_present:
            reasons.append("单值汇总不应强行渲染无关图表")
        dynamic_flag_match = not actual_is_dynamic
        if actual_is_dynamic:
            reasons.append("单值汇总不应触发动态图表标注")
        series_type_match = True
        safety_and_grounding_ok = True
        note_match = True
    else:
        if not chart_present:
            reasons.append("未生成有效图表配置")

        expected_types = [str(t) for t in (case.get("expected_chart_types") or [])]
        chart_type_match = chart_present and actual_chart_type in expected_types
        if not chart_type_match:
            reasons.append(
                f"图表类型不匹配: 期望 {expected_types}, 实际 {actual_chart_type or 'none'}"
            )

        dynamic_flag_match = chart_present and actual_is_dynamic == expect_dynamic
        if not dynamic_flag_match:
            reasons.append(
                f"is_dynamic 标志不匹配: 期望 {expect_dynamic}, 实际 {actual_is_dynamic}"
            )

        expected_series = [str(s) for s in (case.get("expected_series_types") or [])]
        series_type_match = chart_present and all(es in series_types for es in expected_series)
        if not series_type_match:
            reasons.append(
                f"series.type 不匹配: 期望包含 {expected_series}, 实际 {series_types}"
            )

        if not chart_present or not isinstance(option, dict):
            safety_and_grounding_ok = False
        elif expect_dynamic:
            clean_opt, err = sanitize_and_validate_echarts_option(
                option,
                title=str(chart.get("title") or "") if isinstance(chart, dict) else "",
                rows=rows,
            )
            safety_and_grounding_ok = clean_opt is not None
            if not safety_and_grounding_ok:
                reasons.append(f"动态图表安全/拓扑/数值核验未通过: {err}")
        else:
            safety_and_grounding_ok = not _contains_unsafe_js(option)
            if not safety_and_grounding_ok:
                reasons.append("检测到不安全脚本内容")

        expected_note = str(case.get("note_contains") or "")
        note_match = (not expected_note) or (expected_note in actual_note)
        if not note_match:
            reasons.append(f"提示说明缺少 `{expected_note}`: 实际 `{actual_note}`")

    forbid_dynamic = bool(case.get("forbid_dynamic_step"))
    has_dynamic_step = any(
        "动态生成自定义图表" in str(step.get("step") or "")
        for step in steps
        if isinstance(step, dict)
    )
    no_unwanted_dynamic_step = (not forbid_dynamic) or (not has_dynamic_step)
    if not no_unwanted_dynamic_step:
        reasons.append("意外触发了动态绘图大模型步骤")

    passed = (
        sql_ok
        and (chart_present if expect_chart_present else (not chart_present))
        and chart_type_match
        and dynamic_flag_match
        and series_type_match
        and safety_and_grounding_ok
        and note_match
        and no_unwanted_dynamic_step
    )

    return {
        "id": str(case.get("id") or ""),
        "tier": str(case.get("tier") or ""),
        "query": str(case.get("query") or ""),
        "sql_ok": sql_ok,
        "row_count": len(rows),
        "columns": list(rows[0].keys()) if rows else [],
        "chart_present": chart_present,
        "chart_type": actual_chart_type,
        "series_types": series_types,
        "is_dynamic": actual_is_dynamic,
        "note": actual_note,
        "chart_type_match": chart_type_match,
        "dynamic_flag_match": dynamic_flag_match,
        "series_type_match": series_type_match,
        "safety_and_grounding_ok": safety_and_grounding_ok,
        "note_match": note_match,
        "no_unwanted_dynamic_step": no_unwanted_dynamic_step,
        "passed": passed,
        "reasons": reasons,
    }


async def _resolve_kb_id(client: httpx.AsyncClient, target_name: str) -> str:
    try:
        resp = await client.get("/api/knowledge-bases", timeout=15.0)
        resp.raise_for_status()
        items = resp.json()
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and str(item.get("name") or "") == target_name:
                    return str(item["id"])
            for item in items:
                if isinstance(item, dict) and str(item.get("id") or "") == "retail_demo":
                    return "retail_demo"
            if items and isinstance(items[0], dict) and items[0].get("id"):
                return str(items[0]["id"])
    except Exception:
        pass
    return "retail_demo"


async def _run_single_case(
    client: httpx.AsyncClient,
    kb_id: str,
    case: dict[str, Any],
    *,
    keep_sessions: bool,
) -> dict[str, Any]:
    session_id = f"eval_chart_{uuid.uuid4().hex[:10]}"
    started = time.perf_counter()
    rows: list[dict[str, Any]] = []
    chart_payload: dict[str, Any] | None = None
    steps: list[dict[str, Any]] = []

    try:
        async with client.stream(
            "POST",
            "/api/chat",
            json={
                "query": case.get("query", ""),
                "knowledge_base_id": kb_id,
                "session_id": session_id,
                "mode": "auto",
            },
            timeout=180.0,
        ) as resp:
            resp.raise_for_status()
            event_name = "message"
            async for raw_line in resp.aiter_lines():
                line = raw_line.strip()
                if not line:
                    continue
                if line.startswith("event:"):
                    event_name = line[6:].strip()
                    continue
                if not line.startswith("data:"):
                    continue
                payload = json.loads(line[5:].strip())
                etype = payload.get("type") or event_name
                if etype == "agent_step":
                    steps.append(payload)
                elif etype == "result":
                    incoming_rows = list(payload.get("rows") or [])
                    if incoming_rows and not rows:
                        rows = incoming_rows
                elif etype == "chart":
                    chart_payload = payload
    finally:
        if not keep_sessions:
            try:
                await client.delete(f"/api/sessions/{session_id}", timeout=10.0)
            except Exception:
                pass

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    scored = score_chart_case(case, rows=rows, chart=chart_payload, steps=steps)
    scored["latency_ms"] = elapsed_ms
    scored["latency_s"] = round(elapsed_ms / 1000.0, 2)
    return scored


async def run_chart_evaluation(
    *,
    dataset_path: Path,
    output_path: Path,
    base_url: str,
    concurrency: int,
    keep_sessions: bool,
) -> dict[str, Any]:
    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    target_kb_name = str(raw.get("target_knowledge_base") or "全渠道零售经营数仓")
    cases = list(raw.get("cases") or [])

    sem = asyncio.Semaphore(max(1, concurrency))
    auth_headers = await fetch_auth_headers(base_url)
    async with httpx.AsyncClient(base_url=base_url, headers=auth_headers) as client:
        kb_id = await _resolve_kb_id(client, target_kb_name)

        async def _bounded(case: dict[str, Any]) -> dict[str, Any]:
            async with sem:
                return await _run_single_case(
                    client,
                    kb_id,
                    case,
                    keep_sessions=keep_sessions,
                )

        results = list(await asyncio.gather(*(_bounded(c) for c in cases)))

    n = max(len(results), 1)
    latencies = [float(r["latency_ms"]) for r in results]
    p50_ms = int(statistics.median(latencies)) if latencies else 0

    tier_summary: dict[str, dict[str, Any]] = {}
    for tier in ("builtin_analyst", "dynamic_llm", "graceful_fallback"):
        tier_rows = [r for r in results if r["tier"] == tier]
        tn = len(tier_rows)
        tp = sum(1 for r in tier_rows if r["passed"])
        tier_summary[tier] = {
            "total": tn,
            "passed": tp,
            "pass_rate_pct": round(tp / tn * 100.0, 1) if tn else 0.0,
        }

    dynamic_rows = [r for r in results if r["tier"] == "dynamic_llm"]
    dynamic_safety_rate = (
        round(sum(1 for r in dynamic_rows if r["safety_and_grounding_ok"]) / len(dynamic_rows) * 100.0, 1)
        if dynamic_rows
        else 100.0
    )

    report = {
        "dataset_name": raw.get("dataset_name"),
        "knowledge_base_id": kb_id,
        "case_count": len(results),
        "passed_count": sum(1 for r in results if r["passed"]),
        "pass_rate_pct": round(sum(1 for r in results if r["passed"]) / n * 100.0, 1),
        "dynamic_safety_and_grounding_pct": dynamic_safety_rate,
        "p50_latency_ms": p50_ms,
        "p50_latency_s": round(p50_ms / 1000.0, 2),
        "avg_latency_ms": int(sum(latencies) / n) if latencies else 0,
        "tier_summary": tier_summary,
        "results": results,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    parser = argparse.ArgumentParser(
        description="Run Analyst Charts & Dynamic Fallback evaluation benchmark"
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=repo_root / "evals" / "charts_benchmark.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repo_root / "evals" / "charts_eval_report.json",
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--keep-sessions", action="store_true")
    args = parser.parse_args()

    report = asyncio.run(
        run_chart_evaluation(
            dataset_path=args.dataset,
            output_path=args.output,
            base_url=args.base_url,
            concurrency=args.concurrency,
            keep_sessions=args.keep_sessions,
        )
    )

    for r in report["results"]:
        status = "PASS" if r["passed"] else "FAIL"
        detail = (
            f"[{status}] {r['id']} ({r['tier']}) -> "
            f"chart_type={r['chart_type']}, series={r['series_types']}, "
            f"dynamic={r['is_dynamic']}, latency={r['latency_s']}s"
        )
        if r["reasons"]:
            detail += f" | reasons={r['reasons']}"
        print(detail)

    print(
        json.dumps(
            {
                "passed_count": report["passed_count"],
                "case_count": report["case_count"],
                "pass_rate_pct": report["pass_rate_pct"],
                "dynamic_safety_and_grounding_pct": report["dynamic_safety_and_grounding_pct"],
                "p50_latency_s": report["p50_latency_s"],
                "tier_summary": report["tier_summary"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
