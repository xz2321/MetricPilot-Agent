"""Evaluation benchmark runner comparing actual query results, charts, HITL, and refusals."""

import argparse
import asyncio
import json
import math
import os
import re
import sys
import time
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text

from metric_pilot.config.settings import get_settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.scripts._auth_helper import fetch_auth_headers

_YM_DATETIME_RE = re.compile(r"^(\d{4}-\d{2})-01T00:00:00")
_ISO_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})T00:00:00")


def _normalize_cell(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()

    text_val = str(value).strip()
    if m := _YM_DATETIME_RE.match(text_val):
        return m.group(1)
    if m := _ISO_DATE_RE.match(text_val):
        return m.group(1)
    try:
        return float(text_val)
    except ValueError:
        return text_val


def _values_match(a: Any, b: Any, tol: float) -> bool:
    na = _normalize_cell(a)
    nb = _normalize_cell(b)
    if isinstance(na, float) and isinstance(nb, float):
        return math.isclose(na, nb, rel_tol=1e-4, abs_tol=tol)
    return na == nb


def _row_matches(
    actual_row: dict[str, Any], expected_row: dict[str, Any], tol: float
) -> bool:
    a_vals = [_normalize_cell(v) for v in actual_row.values()]
    e_vals = [_normalize_cell(v) for v in expected_row.values()]
    if len(a_vals) < len(e_vals):
        return False

    e_non_floats = [v for v in e_vals if not isinstance(v, float)]
    e_floats = sorted(v for v in e_vals if isinstance(v, float))
    a_non_floats = [v for v in a_vals if not isinstance(v, float)]
    a_floats = sorted(v for v in a_vals if isinstance(v, float))

    if len(a_non_floats) < len(e_non_floats) or len(a_floats) < len(e_floats):
        return False

    used_nf = [False] * len(a_non_floats)
    for ev in e_non_floats:
        matched = False
        for idx, av in enumerate(a_non_floats):
            if not used_nf[idx] and av == ev:
                used_nf[idx] = True
                matched = True
                break
        if not matched:
            return False

    used_f = [False] * len(a_floats)
    for ev in e_floats:
        matched = False
        for idx, av in enumerate(a_floats):
            if not used_f[idx] and math.isclose(av, ev, rel_tol=1e-4, abs_tol=tol):
                used_f[idx] = True
                matched = True
                break
        if not matched:
            return False

    return True


def _match_rows_bipartite(
    actual_rows: list[dict[str, Any]], expected_rows: list[dict[str, Any]], tol: float
) -> bool:
    a_nf_sets = [
        {v for v in (_normalize_cell(val) for val in row.values()) if not isinstance(v, float)}
        for row in actual_rows
    ]
    adj: list[list[int]] = []
    for e_row in expected_rows:
        e_nf_set = {
            v for v in (_normalize_cell(val) for val in e_row.values()) if not isinstance(v, float)
        }
        candidates = [
            j
            for j, a_row in enumerate(actual_rows)
            if e_nf_set.issubset(a_nf_sets[j]) and _row_matches(a_row, e_row, tol)
        ]
        if not candidates:
            return False
        adj.append(candidates)

    match_to = [-1] * len(actual_rows)

    def _dfs(u: int, visited: list[bool]) -> bool:
        for v in adj[u]:
            if visited[v]:
                continue
            visited[v] = True
            if match_to[v] == -1 or _dfs(match_to[v], visited):
                match_to[v] = u
                return True
        return False

    for i in range(len(expected_rows)):
        if not _dfs(i, [False] * len(actual_rows)):
            return False
    return True


def _matches_wide_vs_long_summary(
    actual_rows: list[dict[str, Any]], expected_rows: list[dict[str, Any]], tol: float
) -> bool:
    """Match a 1-row N-metric summary against an N-row label+metric table."""
    if len(expected_rows) != 1:
        return False
    e_vals = [_normalize_cell(v) for v in expected_rows[0].values()]
    if len(e_vals) < 2 or not all(isinstance(v, float) for v in e_vals):
        return False
    if len(actual_rows) != len(e_vals):
        return False

    actual_nums: list[float] = []
    for a_row in actual_rows:
        nums = [nv for nv in (_normalize_cell(v) for v in a_row.values()) if isinstance(nv, float)]
        if len(nums) != 1:
            return False
        actual_nums.append(nums[0])

    actual_nums.sort()
    e_floats = sorted(v for v in e_vals if isinstance(v, float))
    return all(
        math.isclose(av, ev, rel_tol=1e-4, abs_tol=tol)
        for av, ev in zip(actual_nums, e_floats, strict=True)
    )


def compare_result_rows(
    actual_rows: list[dict[str, Any]],
    expected_rows: list[dict[str, Any]],
    *,
    tol: float = 0.05,
) -> bool:
    """Order-insensitive, alias-agnostic multiset comparison of SQL result rows."""
    if not expected_rows:
        return len(actual_rows) == 0
    if len(actual_rows) != len(expected_rows):
        return _matches_wide_vs_long_summary(actual_rows, expected_rows, tol)

    same_width = all(len(a) == len(e) for a, e in zip(actual_rows, expected_rows, strict=True))
    if same_width:
        def row_sort_key(row: dict[str, Any]) -> tuple[str, ...]:
            return tuple(sorted(str(_normalize_cell(v)) for v in row.values()))

        actual_sorted = sorted(actual_rows, key=row_sort_key)
        expected_sorted = sorted(expected_rows, key=row_sort_key)
        if all(
            _row_matches(a_row, e_row, tol)
            for a_row, e_row in zip(actual_sorted, expected_sorted, strict=True)
        ):
            return True

    return _match_rows_bipartite(actual_rows, expected_rows, tol)


async def _fetch_expected_rows(
    db_manager: DatabaseManager, cases: list[dict[str, Any]]
) -> dict[str, list[dict[str, Any]]]:
    expected: dict[str, list[dict[str, Any]]] = {}
    async with db_manager.engine.connect() as conn:
        for case in cases:
            if not case.get("gold_sql"):
                continue
            res = await conn.execute(text(case["gold_sql"]))
            expected[case["id"]] = [dict(r) for r in res.mappings().all()]
    return expected


def _parse_sse_lines(lines: list[str]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in lines:
        if line.startswith("data: "):
            try:
                events.append(json.loads(line[6:]))
            except json.JSONDecodeError:
                continue
    return events


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(math.ceil(pct * len(sorted_vals)) - 1)))
    return round(sorted_vals[idx], 1)


async def run_evaluation(
    *,
    dataset_path: Path,
    output_path: Path,
    base_url: str | None = None,
    in_process: bool = False,
    case_ids: list[str] | None = None,
    categories: list[str] | None = None,
    difficulty: str | None = None,
    limit: int | None = None,
    keep_sessions: bool = False,
    concurrency: int = 1,
    embedding_provider: str | None = None,
) -> dict[str, Any]:
    """Execute benchmark cases and produce a structured evaluation report."""
    if embedding_provider:
        os.environ["EMBEDDING_PROVIDER"] = embedding_provider
        get_settings.cache_clear()

    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    kb_id = raw.get("knowledge_base_id", "retail_demo")
    all_cases: list[dict[str, Any]] = raw["cases"]
    cases = list(all_cases)
    if case_ids:
        selected = set(case_ids)
        cases = [c for c in cases if c["id"] in selected]
    if categories:
        selected_cats = set(categories)
        cases = [c for c in cases if c.get("category") in selected_cats]
    if difficulty:
        cases = [c for c in cases if c.get("difficulty") == difficulty]
    if limit is not None and limit > 0:
        cases = cases[:limit]

    settings = get_settings()
    db_manager = DatabaseManager(settings.database_url)
    expected_by_id = await _fetch_expected_rows(db_manager, cases)
    await db_manager.close()

    results: list[dict[str, Any]] = []
    run_tag = uuid.uuid4().hex[:8]

    def _evaluate_events(
        case: dict[str, Any], events: list[dict[str, Any]], elapsed_ms: float
    ) -> dict[str, Any]:
        result_events = [e for e in events if e.get("type") == "result"]
        sql_events = [e for e in events if e.get("type") == "sql"]
        chart_events = [e for e in events if e.get("type") == "chart"]
        clarify_events = [e for e in events if e.get("type") == "clarification"]
        notice_events = [e for e in events if e.get("type") == "notice"]
        error_events = [e for e in events if e.get("type") == "error"]
        tool_call_names = [
            str(e.get("name", ""))
            for e in events
            if e.get("type") == "tool_call" and e.get("name")
        ]
        answer_text = "\n".join(
            str(e.get("message", ""))
            for e in events
            if e.get("type") in {"answer", "notice"}
        )

        if case.get("expect_clarification"):
            passed = len(clarify_events) > 0
            kind = "clarification"
        elif case.get("expect_tool_calls"):
            expected_tools = {str(t) for t in case["expect_tool_calls"]}
            passed = (
                expected_tools.issubset(set(tool_call_names))
                and len(result_events) == 0
                and bool(answer_text.strip())
            )
            kind = "builtin_tool"
        elif case.get("expect_date_out_of_bounds"):
            notice_text = "\n".join(str(e.get("message", "")) for e in notice_events)
            kw_any = case.get("expect_notice_keywords_any") or ["2025-01-01", "覆盖周期", "超出"]
            kw_hit = any(k in notice_text for k in kw_any)
            all_empty_results = all(len(re_evt.get("rows") or []) == 0 for re_evt in result_events)
            passed = len(notice_events) > 0 and kw_hit and all_empty_results
            kind = "date_out_of_bounds"
        elif case.get("expect_partial"):
            notice_text = "\n".join(str(e.get("message", "")) for e in notice_events)
            kw_any = case.get("expect_notice_keywords_any") or []
            notice_ok = len(notice_events) > 0 and (
                (not kw_any) or any(k in notice_text for k in kw_any)
            )
            expected_rows = expected_by_id.get(case["id"])
            if expected_rows:
                result_ok = any(
                    compare_result_rows(re_evt.get("rows") or [], expected_rows)
                    for re_evt in result_events
                )
            else:
                result_ok = any(len(re_evt.get("rows") or []) > 0 for re_evt in result_events)
            passed = result_ok and notice_ok and bool(answer_text.strip())
            kind = "partial_answer"
        elif case.get("expect_refusal"):
            passed = (
                len(result_events) == 0
                and len(sql_events) == 0
                and (len(notice_events) > 0 or bool(answer_text.strip()))
            )
            kind = "refusal"
        elif case.get("expect_analysis"):
            kw_any = case.get("expect_keywords_any") or []
            kw_hit = (not kw_any) or any(k in answer_text for k in kw_any)
            passed = len(result_events) > 0 and bool(answer_text.strip()) and kw_hit
            kind = "analysis"
        else:
            expected_rows = expected_by_id.get(case["id"], [])
            answer_ok = any(
                compare_result_rows(re_evt.get("rows") or [], expected_rows)
                for re_evt in result_events
            )
            chart_ok = (not case.get("expect_chart")) or len(chart_events) > 0
            passed = len(result_events) > 0 and answer_ok and chart_ok
            kind = "sql_qa"

        return {
            "id": case["id"],
            "category": case["category"],
            "difficulty": case.get("difficulty", "L1"),
            "kind": kind,
            "query": case["query"],
            "passed": passed,
            "has_sql_result": len(result_events) > 0,
            "has_chart": len(chart_events) > 0,
            "has_clarification": len(clarify_events) > 0,
            "has_notice": len(notice_events) > 0,
            "tool_calls": tool_call_names,
            "errors": [e.get("message") for e in error_events],
            "elapsed_ms": round(elapsed_ms, 1),
        }

    if in_process:
        from fastapi.testclient import TestClient

        from metric_pilot.api.main import create_app

        with TestClient(create_app()) as client:
            cfg = get_settings()
            login_resp = client.post(
                "/api/auth/login",
                json={
                    "username": cfg.default_admin_username or "admin",
                    "password": cfg.default_admin_password or "admin123456",
                },
            )
            if login_resp.status_code == 200:
                tok = login_resp.json().get("access_token")
                if tok:
                    client.headers["Authorization"] = f"Bearer {tok}"
            for case in cases:
                session_id = f"eval_{run_tag}_{case['id']}"[:64]
                for setup_q in case.get("setup_queries") or []:
                    with client.stream(
                        "POST",
                        "/api/chat",
                        json={
                            "query": setup_q,
                            "knowledge_base_id": kb_id,
                            "session_id": session_id,
                        },
                    ) as setup_resp:
                        for _ in setup_resp.iter_lines():
                            pass
                started = time.perf_counter()
                with client.stream(
                    "POST",
                    "/api/chat",
                    json={
                        "query": case["query"],
                        "knowledge_base_id": kb_id,
                        "session_id": session_id,
                    },
                ) as resp:
                    lines = [line for line in resp.iter_lines()]
                elapsed_ms = (time.perf_counter() - started) * 1000
                results.append(_evaluate_events(case, _parse_sse_lines(lines), elapsed_ms))
                if not keep_sessions:
                    try:
                        client.delete(f"/api/sessions/{session_id}")
                    except Exception:
                        pass
    else:
        target = (base_url or "http://127.0.0.1:8000").rstrip("/")
        worker_count = max(1, concurrency)
        sem = asyncio.Semaphore(worker_count)
        ordered_results: list[dict[str, Any] | None] = [None] * len(cases)
        completed = 0

        async def _cleanup_session(client: httpx.AsyncClient, sid: str) -> None:
            if keep_sessions:
                return
            try:
                await client.delete(f"{target}/api/sessions/{sid}")
            except Exception:
                pass

        async def _run_one(
            client: httpx.AsyncClient, idx: int, case: dict[str, Any]
        ) -> None:
            nonlocal completed
            async with sem:
                started = time.perf_counter()
                events: list[dict[str, Any]] = []
                last_exc: Exception | None = None
                for attempt in range(2):
                    session_id = (
                        f"eval_{run_tag}_{case['id']}"
                        if attempt == 0
                        else f"eval_{run_tag}_r{attempt}_{case['id']}"
                    )[:64]
                    lines: list[str] = []
                    try:
                        for setup_q in case.get("setup_queries") or []:
                            async with client.stream(
                                "POST",
                                f"{target}/api/chat",
                                json={
                                    "query": setup_q,
                                    "knowledge_base_id": kb_id,
                                    "session_id": session_id,
                                },
                            ) as setup_resp:
                                setup_resp.raise_for_status()
                                async for _ in setup_resp.aiter_lines():
                                    pass
                        started = time.perf_counter()
                        async with client.stream(
                            "POST",
                            f"{target}/api/chat",
                            json={
                                "query": case["query"],
                                "knowledge_base_id": kb_id,
                                "session_id": session_id,
                            },
                        ) as resp:
                            resp.raise_for_status()
                            async for line in resp.aiter_lines():
                                lines.append(line)
                        events = _parse_sse_lines(lines)
                        last_exc = None
                        await _cleanup_session(client, session_id)
                        break
                    except httpx.HTTPError as exc:
                        last_exc = exc
                        await _cleanup_session(client, session_id)
                        if attempt == 0:
                            await asyncio.sleep(1.0)
                    except Exception as exc:
                        last_exc = exc
                        await _cleanup_session(client, session_id)
                        break

                elapsed_ms = (time.perf_counter() - started) * 1000
                if last_exc is not None:
                    res = _evaluate_events(case, [], elapsed_ms)
                    res["passed"] = False
                    res["errors"] = [str(last_exc)]
                else:
                    res = _evaluate_events(case, events, elapsed_ms)

                ordered_results[idx] = res
                completed += 1
                status = "PASS" if res["passed"] else "FAIL"
                print(
                    f"[{completed}/{len(cases)}] {status} {case['id']} ({res['elapsed_ms'] / 1000:.1f}s)",
                    file=sys.stderr,
                    flush=True,
                )

        limits = httpx.Limits(
            max_connections=max(20, worker_count * 4),
            max_keepalive_connections=max(10, worker_count * 2),
        )
        auth_headers = await fetch_auth_headers(base_url)
        async with httpx.AsyncClient(
            timeout=240.0, limits=limits, trust_env=False, headers=auth_headers
        ) as client:
            await asyncio.gather(
                *(_run_one(client, idx, case) for idx, case in enumerate(cases))
            )
        results = [r for r in ordered_results if r is not None]

    sql_cases = [r for r in results if r["kind"] == "sql_qa"]
    chart_cases = [r for r, c in zip(results, cases, strict=True) if c.get("expect_chart")]
    clarify_cases = [r for r in results if r["kind"] == "clarification"]
    tool_cases = [r for r in results if r["kind"] == "builtin_tool"]
    analysis_cases = [r for r in results if r["kind"] == "analysis"]
    refusal_cases = [r for r in results if r["kind"] == "refusal"]
    date_oob_cases = [r for r in results if r["kind"] == "date_out_of_bounds"]
    partial_cases = [r for r in results if r["kind"] == "partial_answer"]
    latencies = sorted(r["elapsed_ms"] for r in results)

    by_category: dict[str, dict[str, Any]] = {}
    for r in results:
        slot = by_category.setdefault(
            r["category"], {"total": 0, "passed": 0, "pass_rate": 0.0}
        )
        slot["total"] += 1
        if r["passed"]:
            slot["passed"] += 1
    for slot in by_category.values():
        slot["pass_rate"] = round(slot["passed"] / max(slot["total"], 1), 4)

    by_difficulty: dict[str, dict[str, Any]] = {}
    for r in results:
        slot = by_difficulty.setdefault(
            r["difficulty"], {"total": 0, "passed": 0, "pass_rate": 0.0}
        )
        slot["total"] += 1
        if r["passed"]:
            slot["passed"] += 1
    for slot in by_difficulty.values():
        slot["pass_rate"] = round(slot["passed"] / max(slot["total"], 1), 4)

    report = {
        "dataset": raw["dataset"],
        "version": raw["version"],
        "case_count": len(results),
        "passed_count": sum(1 for r in results if r["passed"]),
        "overall_pass_rate": round(
            sum(1 for r in results if r["passed"]) / max(len(results), 1), 4
        ),
        "sql_execution_rate": round(
            sum(1 for r in sql_cases if r["has_sql_result"]) / max(len(sql_cases), 1), 4
        )
        if sql_cases
        else None,
        "exact_answer_rate": round(
            sum(1 for r in sql_cases if r["passed"]) / max(len(sql_cases), 1), 4
        )
        if sql_cases
        else None,
        "chart_rate": round(
            sum(1 for r in chart_cases if r["has_chart"]) / max(len(chart_cases), 1), 4
        )
        if chart_cases
        else None,
        "analysis_accuracy": round(
            sum(1 for r in analysis_cases if r["passed"]) / max(len(analysis_cases), 1), 4
        )
        if analysis_cases
        else None,
        "clarification_accuracy": round(
            sum(1 for r in clarify_cases if r["passed"]) / max(len(clarify_cases), 1), 4
        )
        if clarify_cases
        else None,
        "tool_accuracy": round(
            sum(1 for r in tool_cases if r["passed"]) / max(len(tool_cases), 1), 4
        )
        if tool_cases
        else None,
        "refusal_accuracy": round(
            sum(1 for r in refusal_cases if r["passed"]) / max(len(refusal_cases), 1), 4
        )
        if refusal_cases
        else None,
        "date_out_of_bounds_accuracy": round(
            sum(1 for r in date_oob_cases if r["passed"]) / max(len(date_oob_cases), 1), 4
        )
        if date_oob_cases
        else None,
        "partial_answer_accuracy": round(
            sum(1 for r in partial_cases if r["passed"]) / max(len(partial_cases), 1), 4
        )
        if partial_cases
        else None,
        "by_category": by_category,
        "by_difficulty": by_difficulty,
        "p50_latency_ms": _percentile(latencies, 0.50),
        "p95_latency_ms": _percentile(latencies, 0.95),
        "results": results,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def main() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    parser = argparse.ArgumentParser(description="Run MetricPilot evaluation benchmark")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=repo_root / "evals" / "retail_benchmark_v1.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repo_root / "evals" / "latest_report.json",
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--in-process", action="store_true")
    parser.add_argument("--ids", nargs="*", default=None)
    parser.add_argument("--categories", nargs="*", default=None)
    parser.add_argument("--difficulty", choices=["L1", "L2", "L3"], default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--keep-sessions", action="store_true")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument(
        "--embedding-provider",
        choices=["tei", "openai_compatible", "deterministic"],
        default=None,
    )
    args = parser.parse_args()

    report = asyncio.run(
        run_evaluation(
            dataset_path=args.dataset,
            output_path=args.output,
            base_url=args.base_url,
            in_process=args.in_process,
            case_ids=args.ids,
            categories=args.categories,
            difficulty=args.difficulty,
            limit=args.limit,
            keep_sessions=args.keep_sessions,
            concurrency=args.concurrency,
            embedding_provider=args.embedding_provider,
        )
    )
    summary = {k: v for k, v in report.items() if k != "results"}
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
