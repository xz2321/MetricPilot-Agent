"""Tests for multi-turn session Markdown/Word export and read-only share helpers."""

import io

from docx import Document

from metric_pilot.reports.exporters import build_session_docx, build_session_markdown

SAMPLE_SESSION = {
    "id": "sess_demo_1",
    "title": "2025年3月GMV下滑复盘",
    "knowledge_base_id": "retail_demo",
    "updated_at": "2026-12-29T12:00:00+00:00",
    "messages": [
        {"id": "m1", "role": "user", "content": "3月GMV为什么下降？", "payload": {}},
        {
            "id": "m2",
            "role": "assistant",
            "content": "## 核心结论\n- **抖音直播间**下滑最明显。",
            "payload": {
                "sqls": [{"sql": "SELECT channel, SUM(gmv) FROM fact_orders GROUP BY channel"}],
                "results": [
                    {
                        "columns": ["channel", "gmv"],
                        "rows": [
                            {"channel": "抖音直播间", "gmv": 8794.93},
                            {"channel": "天猫旗舰店", "gmv": 33266.82},
                        ],
                    }
                ],
            },
        },
    ],
}


def test_build_session_markdown_with_and_without_sql():
    md_with_sql = build_session_markdown(SAMPLE_SESSION, include_sql=True)
    assert "# 2025年3月GMV下滑复盘" in md_with_sql
    assert "## Q1. 3月GMV为什么下降？" in md_with_sql
    assert "| 抖音直播间 | 8794.93 |" in md_with_sql
    assert "```sql" in md_with_sql

    md_no_sql = build_session_markdown(SAMPLE_SESSION, include_sql=False)
    assert "```sql" not in md_no_sql
    assert "抖音直播间" in md_no_sql


def test_build_session_docx_valid_document():
    raw = build_session_docx(SAMPLE_SESSION, include_sql=True)
    assert len(raw) > 1000
    doc = Document(io.BytesIO(raw))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert "2025年3月GMV下滑复盘" in full_text
    assert "Q1. 3月GMV为什么下降？" in full_text
    assert "SQL #1:" in full_text
    assert len(doc.tables) == 1
    assert doc.tables[0].cell(1, 0).text == "抖音直播间"
