"""Autonomous Data Analyst evaluation suite measuring anomaly recall, SQL rate, and fidelity."""

import argparse
import asyncio
import json
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from metric_pilot.analytics.diagnostics import verify_diagnosis_fidelity
from metric_pilot.scripts._auth_helper import fetch_auth_headers


def _collect_report_corpus(report_payload: dict[str, Any]) -> str:
    parts: list[str] = [
        str(report_payload.get("title") or ""),
        str(report_payload.get("executive_summary") or ""),
    ]
    parts.extend(str(a) for a in (report_payload.get("anomalies") or []))
    parts.extend(str(k) for k in (report_payload.get("key_findings") or []))
    parts.extend(str(r) for r in (report_payload.get("recommendations") or []))
    for h in report_payload.get("hypotheses") or []:
        if isinstance(h, dict):
            parts.append(str(h.get("hypothesis") or ""))
            parts.append(str(h.get("evidence_summary") or ""))
    for act in report_payload.get("action_items") or []:
        if isinstance(act, dict):
            parts.append(str(act.get("title") or ""))
            parts.append(str(act.get("target") or ""))
            parts.append(str(act.get("rationale") or ""))
    for sec in report_payload.get("sections") or []:
        if isinstance(sec, dict):
            parts.append(str(sec.get("title") or ""))
    return "\n".join(parts)


def score_autonomous_report(
    report_payload: dict[str, Any],
    scenario: dict[str, Any],
) -> dict[str, Any]:
    """Deterministically score an autonomous diagnosis report against planted benchmark signals."""
    corpus = _collect_report_corpus(report_payload)
    expected = list(scenario.get("expected_signals") or [])
    matched_signals: list[str] = []
    missed_signals: list[str] = []

    for sig in expected:
        name = str(sig.get("name") or "")
        tokens = [str(t) for t in (sig.get("any_of") or []) if str(t)]
        if any(tok in corpus for tok in tokens):
            matched_signals.append(name)
        else:
            missed_signals.append(name)

    anomaly_recall_pct = (
        round(len(matched_signals) / len(expected) * 100.0, 1) if expected else 100.0
    )

    sections = list(report_payload.get("sections") or [])
    done_sections = [s for s in sections if isinstance(s, dict) and s.get("status") == "done"]
    sql_success_rate_pct = (
        round(len(done_sections) / len(sections) * 100.0, 1) if sections else 0.0
    )
    reflection_cards = sum(
        1 for s in sections if isinstance(s, dict) and s.get("stage") == "reflection"
    )

    v_stats = report_payload.get("verification_stats")
    if not isinstance(v_stats, dict):
        v_stats = verify_diagnosis_fidelity(report_payload, sections)
    fidelity_score_pct = float(v_stats.get("fidelity_score", 100.0))

    hypotheses = list(report_payload.get("hypotheses") or [])
    has_verdicts = bool(hypotheses) and all(
        isinstance(h, dict) and h.get("verdict") in {"confirmed", "partially_confirmed", "refuted"}
        for h in hypotheses
    )
    actions = list(report_payload.get("action_items") or [])
    has_p0_p2_actions = bool(actions) and all(
        isinstance(a, dict) and a.get("priority") in {"P0", "P1", "P2"}
        for a in actions
    )

    checked_numbers = int(v_stats.get("checked_numbers", 0))
    has_checked_numbers = (not done_sections) or checked_numbers > 0

    min_sql = float(scenario.get("min_sql_success_rate", 80.0))
    min_fidelity = float(scenario.get("min_fidelity_score", 85.0))
    passed = (
        anomaly_recall_pct >= 75.0
        and sql_success_rate_pct >= min_sql
        and fidelity_score_pct >= min_fidelity
        and has_verdicts
        and has_p0_p2_actions
        and has_checked_numbers
    )

    return {
        "scenario_id": scenario.get("id", ""),
        "name": scenario.get("name", ""),
        "section_count": len(sections),
        "reflection_cards": reflection_cards,
        "anomaly_recall_pct": anomaly_recall_pct,
        "matched_signals": matched_signals,
        "missed_signals": missed_signals,
        "sql_success_rate_pct": sql_success_rate_pct,
        "fidelity_score_pct": fidelity_score_pct,
        "checked_numbers": checked_numbers,
        "grounded_numbers": int(v_stats.get("grounded_numbers", 0)),
        "unverified_numbers": list(v_stats.get("unverified_numbers") or []),
        "has_verdicts": has_verdicts,
        "has_p0_p2_actions": has_p0_p2_actions,
        "has_checked_numbers": has_checked_numbers,
        "passed": passed,
    }


async def _run_single_scenario(
    client: httpx.AsyncClient,
    kb_id: str,
    scenario: dict[str, Any],
    *,
    keep_sessions: bool,
) -> dict[str, Any]:
    session_id = f"eval_auto_{uuid.uuid4().hex[:10]}"
    started = time.perf_counter()
    report_payload: dict[str, Any] = {}
    sections_map: dict[str, dict[str, Any]] = {}

    async with client.stream(
        "POST",
        "/api/chat",
        json={
            "query": scenario.get("query", ""),
            "knowledge_base_id": kb_id,
            "session_id": session_id,
            "mode": "autonomous",
        },
        timeout=240.0,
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
            if etype == "report_blueprint":
                report_payload = {
                    "report_id": payload.get("report_id"),
                    "report_kind": payload.get("report_kind"),
                    "title": payload.get("title"),
                    "sections": list(payload.get("sections") or []),
                }
                for sec in report_payload["sections"]:
                    if isinstance(sec, dict) and sec.get("id"):
                        sections_map[str(sec["id"])] = sec
            elif etype == "report_section":
                sec = payload.get("section")
                if isinstance(sec, dict) and sec.get("id"):
                    sections_map[str(sec["id"])] = sec
            elif etype == "report_anomalies":
                report_payload["anomalies"] = list(payload.get("anomalies") or [])
            elif etype == "report_complete":
                report_payload.update(
                    {
                        "executive_summary": payload.get("executive_summary", ""),
                        "key_findings": list(payload.get("key_findings") or []),
                        "recommendations": list(payload.get("recommendations") or []),
                        "anomalies": list(payload.get("anomalies") or report_payload.get("anomalies") or []),
                        "hypotheses": list(payload.get("hypotheses") or []),
                        "action_items": list(payload.get("action_items") or []),
                        "verification_stats": payload.get("verification_stats"),
                        "reflection_count": payload.get("reflection_count", 0),
                    }
                )

    report_payload["sections"] = list(sections_map.values())
    elapsed_ms = int((time.perf_counter() - started) * 1000)

    if not keep_sessions:
        try:
            await client.delete(f"/api/sessions/{session_id}")
        except Exception:
            pass

    scored = score_autonomous_report(report_payload, scenario)
    scored["latency_ms"] = elapsed_ms
    return scored


async def run_autonomous_evaluation(
    *,
    dataset_path: Path,
    output_path: Path,
    base_url: str,
    keep_sessions: bool,
) -> dict[str, Any]:
    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    kb_id = str(raw.get("knowledge_base_id") or "retail_demo")
    scenarios = list(raw.get("scenarios") or [])

    results: list[dict[str, Any]] = []
    auth_headers = await fetch_auth_headers(base_url)
    async with httpx.AsyncClient(base_url=base_url, headers=auth_headers) as client:
        for scenario in scenarios:
            res = await _run_single_scenario(
                client,
                kb_id,
                scenario,
                keep_sessions=keep_sessions,
            )
            results.append(res)

    n = max(len(results), 1)
    report = {
        "dataset": raw.get("dataset"),
        "version": raw.get("version"),
        "scenario_count": len(results),
        "passed_count": sum(1 for r in results if r["passed"]),
        "pass_rate_pct": round(sum(1 for r in results if r["passed"]) / n * 100.0, 1),
        "avg_anomaly_recall_pct": round(sum(r["anomaly_recall_pct"] for r in results) / n, 1),
        "avg_sql_success_rate_pct": round(sum(r["sql_success_rate_pct"] for r in results) / n, 1),
        "avg_fidelity_score_pct": round(sum(r["fidelity_score_pct"] for r in results) / n, 1),
        "avg_latency_ms": int(sum(r["latency_ms"] for r in results) / n),
        "results": results,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    parser = argparse.ArgumentParser(description="Run Autonomous Diagnosis evaluation suite")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=repo_root / "evals" / "autonomous_benchmark.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repo_root / "evals" / "autonomous_eval_report.json",
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--keep-sessions", action="store_true")
    args = parser.parse_args()

    report = asyncio.run(
        run_autonomous_evaluation(
            dataset_path=args.dataset,
            output_path=args.output,
            base_url=args.base_url,
            keep_sessions=args.keep_sessions,
        )
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
