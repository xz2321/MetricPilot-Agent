"""FastAPI smoke tests for health, knowledge-bases, Multi-Agent SSE, HITL resume, and MCP."""

import json
from typing import Any

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from test_mcp_security_and_client import FakeMcpClient
from test_orchestrator_multi_agent import QueueLLM, _fake_sql_runner

from metric_pilot.agents.orchestrator import build_orchestrator_graph
from metric_pilot.api.dependencies import (
    get_current_user,
    get_db_manager,
    get_llm,
    get_mcp_client,
    get_metadata_repository,
    get_orchestrator_graph,
    get_sql_runner,
)
from metric_pilot.api.main import create_app
from metric_pilot.db.repositories import KnowledgeBaseScope
from metric_pilot.security.auth import CurrentUser

TEST_ADMIN = CurrentUser(
    id="user_admin",
    username="admin",
    display_name="测试管理员",
    role="admin",
)


class FakeDbManager:
    async def ping(self) -> bool:
        return True


class FakeMetadataRepo:
    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {
            "sess_existing": {
                "id": "sess_existing",
                "title": "测试历史会话",
                "knowledge_base_id": "retail_demo",
                "created_at": "2026-12-08T00:00:00+00:00",
                "updated_at": "2026-12-08T00:00:00+00:00",
                "messages": [],
            }
        }
        self.appended_messages: list[dict[str, Any]] = []

    async def list_knowledge_bases(self, **kwargs: Any) -> list[dict[str, Any]]:
        del kwargs
        return [
            {
                "id": "retail_demo",
                "name": "全渠道零售经营数据",
                "description": "演示数据集",
                "dialect": "postgres",
                "table_count": 1,
                "tables": ["fact_orders"],
                "owner_id": "user_admin",
                "owner_name": "测试管理员",
                "visibility": "public",
                "can_edit": True,
            }
        ]

    async def get_knowledge_base_scope(self, kb_id: str) -> KnowledgeBaseScope | None:
        if kb_id != "retail_demo":
            return None
        return KnowledgeBaseScope(
            id="retail_demo",
            name="全渠道零售经营数据",
            description="演示数据集",
            dialect="postgres",
            schema_name="dw",
            allowed_tables={"fact_orders"},
            owner_id="user_admin",
            visibility="public",
        )

    async def get_knowledge_base_catalog(self, kb_id: str) -> dict[str, Any] | None:
        if kb_id != "retail_demo":
            return None
        return {
            "id": "retail_demo",
            "name": "全渠道零售经营数据",
            "description": "演示数据集",
            "dialect": "postgres",
            "tables": [{"name": "fact_orders", "role": "fact"}],
            "metrics": [{"name": "成交总额", "formula_sql": "SUM(fact_orders.gmv)"}],
        }

    async def get_recent_messages(self, session_id: str, limit: int = 8) -> list[dict[str, str]]:
        return []

    async def ensure_session(
        self,
        session_id: str | None,
        knowledge_base_id: str | None,
        title: str,
        **kwargs: Any,
    ) -> str:
        del kwargs
        return session_id or "sess_test_1"

    async def append_message(
        self, session_id: str, role: str, content: str, payload: dict | None = None
    ) -> str:
        self.appended_messages.append(
            {
                "session_id": session_id,
                "role": role,
                "content": content,
                "payload": payload or {},
            }
        )
        return "msg_1"

    async def list_sessions(self, **kwargs: Any) -> list[dict[str, Any]]:
        del kwargs
        return [
            {k: v for k, v in item.items() if k != "messages"}
            for item in self.sessions.values()
        ]

    async def get_session_messages(
        self, session_id: str, **kwargs: Any
    ) -> dict[str, Any] | None:
        del kwargs
        return self.sessions.get(session_id)

    async def delete_session(self, session_id: str, **kwargs: Any) -> bool:
        del kwargs
        return self.sessions.pop(session_id, None) is not None


def _collect_sse(client: TestClient, payload: dict[str, Any]) -> list[dict[str, Any]]:
    with client.stream("POST", "/api/chat", json=payload) as resp:
        assert resp.status_code == 200
        return [
            json.loads(line.removeprefix("data: "))
            for line in resp.iter_lines()
            if line.startswith("data: ")
        ]


def test_api_health_kb_docs_and_mcp_validation():
    test_app = create_app()
    test_app.dependency_overrides[get_db_manager] = lambda: FakeDbManager()
    test_app.dependency_overrides[get_current_user] = lambda: TEST_ADMIN
    test_app.dependency_overrides[get_metadata_repository] = lambda: FakeMetadataRepo()
    test_app.dependency_overrides[get_mcp_client] = lambda: FakeMcpClient()

    try:
        with TestClient(test_app) as client:
            health = client.get("/api/health")
            assert health.status_code == 200
            assert health.json()["status"] == "ok"

            docs = client.get("/docs")
            assert docs.status_code == 200

            kbs = client.get("/api/knowledge-bases")
            assert kbs.status_code == 200
            assert kbs.json()[0]["id"] == "retail_demo"

            bad_mcp = client.post(
                "/api/mcp/tools", json={"url": "https://169.254.169.254/mcp"}
            )
            assert bad_mcp.status_code == 400

            ok_mcp = client.post(
                "/api/mcp/tools", json={"url": "http://localhost:9001/mcp"}
            )
            assert ok_mcp.status_code == 200
            assert len(ok_mcp.json()["tools"]) == 2
    finally:
        test_app.dependency_overrides.clear()


def test_api_chat_hitl_clarify_and_resume():
    test_app = create_app()
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    repo = FakeMetadataRepo()
    llm = QueueLLM(
        [
            {
                "intent": "clarify",
                "rewritten_query": "帮我看看数据",
                "ambiguity_level": "blocking",
                "clarification_question": "您想分析哪个指标？",
                "clarification_options": ["月度GMV趋势", "各渠道订单数"],
            },
            {
                "intent": "data_query",
                "rewritten_query": "2025年各月GMV趋势",
                "ambiguity_level": "clear",
                "sub_queries": ["2025年各月GMV趋势"],
            },
        ]
    )
    runner, _ = _fake_sql_runner({})

    test_app.dependency_overrides[get_db_manager] = lambda: FakeDbManager()
    test_app.dependency_overrides[get_current_user] = lambda: TEST_ADMIN
    test_app.dependency_overrides[get_metadata_repository] = lambda: repo
    test_app.dependency_overrides[get_orchestrator_graph] = lambda: graph
    test_app.dependency_overrides[get_sql_runner] = lambda: runner
    test_app.dependency_overrides[get_mcp_client] = lambda: FakeMcpClient()
    test_app.dependency_overrides[get_llm] = lambda: llm

    try:
        with TestClient(test_app) as client:
            frames1 = _collect_sse(
                client,
                {
                    "query": "帮我看看数据",
                    "knowledge_base_id": "retail_demo",
                    "session_id": "sess_hitl_1",
                },
            )
            clarifies = [f for f in frames1 if f.get("type") == "clarification"]
            assert len(clarifies) == 1
            assert clarifies[0]["options"] == ["月度GMV趋势", "各渠道订单数"]
            assert frames1[-1]["type"] == "done"
            first_assistant = [m for m in repo.appended_messages if m["role"] == "assistant"][0]
            assert first_assistant["payload"]["clarification"]["question"] == "您想分析哪个指标？"

            frames2 = _collect_sse(
                client,
                {
                    "knowledge_base_id": "retail_demo",
                    "session_id": "sess_hitl_1",
                    "resume_input": "2025年各月GMV趋势",
                },
            )
            types2 = [f["type"] for f in frames2]
            assert "result" in types2
            assert "chart" in types2
            assert "answer" in types2
            assert types2[-1] == "done"

            assistant_msgs = [m for m in repo.appended_messages if m["role"] == "assistant"]
            assert assistant_msgs
            last_payload = assistant_msgs[-1]["payload"]
            assert isinstance(last_payload.get("results"), list)
            assert len(last_payload["results"]) == 1
            assert len(last_payload["results"][0]["rows"]) == 3
    finally:
        test_app.dependency_overrides.clear()


def test_api_delete_session():
    test_app = create_app()
    repo = FakeMetadataRepo()
    test_app.dependency_overrides[get_db_manager] = lambda: FakeDbManager()
    test_app.dependency_overrides[get_current_user] = lambda: TEST_ADMIN
    test_app.dependency_overrides[get_metadata_repository] = lambda: repo

    try:
        with TestClient(test_app) as client:
            listed = client.get("/api/sessions")
            assert listed.status_code == 200
            assert len(listed.json()) == 1

            deleted = client.delete("/api/sessions/sess_existing")
            assert deleted.status_code == 200
            assert deleted.json() == {"status": "ok"}

            missing_get = client.get("/api/sessions/sess_existing")
            assert missing_get.status_code == 404

            missing_delete = client.delete("/api/sessions/sess_existing")
            assert missing_delete.status_code == 404
    finally:
        test_app.dependency_overrides.clear()


def test_api_chat_persists_tool_traces():
    test_app = create_app()
    graph = build_orchestrator_graph(checkpointer=MemorySaver())
    repo = FakeMetadataRepo()
    llm = QueueLLM(
        [
            {
                "intent": "tool_only",
                "rewritten_query": "现在几点了",
                "ambiguity_level": "clear",
                "builtin_tool_calls": [
                    {"name": "get_current_time", "args": {"timezone_name": "Asia/Shanghai"}}
                ],
            }
        ]
    )
    runner, _ = _fake_sql_runner({})

    test_app.dependency_overrides[get_db_manager] = lambda: FakeDbManager()
    test_app.dependency_overrides[get_current_user] = lambda: TEST_ADMIN
    test_app.dependency_overrides[get_metadata_repository] = lambda: repo
    test_app.dependency_overrides[get_orchestrator_graph] = lambda: graph
    test_app.dependency_overrides[get_sql_runner] = lambda: runner
    test_app.dependency_overrides[get_mcp_client] = lambda: FakeMcpClient()
    test_app.dependency_overrides[get_llm] = lambda: llm

    try:
        with TestClient(test_app) as client:
            frames = _collect_sse(
                client,
                {
                    "query": "现在几点了",
                    "knowledge_base_id": "retail_demo",
                    "session_id": "sess_tool_persist",
                },
            )
            assert any(f.get("type") == "tool_call" for f in frames)
            assert any(f.get("type") == "tool_result" for f in frames)
            assert frames[-1]["type"] == "done"

            assistant_msgs = [m for m in repo.appended_messages if m["role"] == "assistant"]
            assert assistant_msgs
            tool_calls = assistant_msgs[-1]["payload"]["tool_calls"]
            assert len(tool_calls) == 1
            assert tool_calls[0]["agent"] == "builtin_tool"
            assert tool_calls[0]["name"] == "get_current_time"
            assert "result" in tool_calls[0]
            assert tool_calls[0]["is_error"] is False
    finally:
        test_app.dependency_overrides.clear()
