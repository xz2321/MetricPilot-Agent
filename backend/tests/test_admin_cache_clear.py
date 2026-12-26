"""Tests for query cache stats, invalidation, and admin cache clear API."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from metric_pilot.api.routers.admin import (
    AdminClearCacheRequest,
    clear_admin_query_cache,
)
from metric_pilot.cache.query_cache import QueryResultCache
from metric_pilot.db.models import AdminAuditLogModel, KnowledgeBaseModel
from metric_pilot.security.auth import CurrentUser


def test_query_cache_stats_and_targeted_invalidate() -> None:
    cache = QueryResultCache(ttl_seconds=300, max_entries=16)
    cache.set("kb_a", "auto", "q1", "none", {"answer": "A1"})
    cache.set("kb_a", "auto", "q2", "none", {"answer": "A2"})
    cache.set("kb_b", "auto", "q1", "none", {"answer": "B1"})

    st = cache.stats()
    assert st["enabled"] is True
    assert st["backend"] == "memory"
    assert st["memory_entries"] == 3
    assert st["max_entries"] == 16

    removed = cache.invalidate_kb("kb_a")
    assert removed == 2
    assert cache.get("kb_a", "auto", "q1", "none") is None
    assert cache.get("kb_a", "auto", "q2", "none") is None
    assert cache.get("kb_b", "auto", "q1", "none") == {"answer": "B1"}
    assert cache.stats()["memory_entries"] == 1

    removed_all = cache.invalidate_all(["kb_a", "kb_b", "kb_c"])
    assert removed_all == 1
    assert cache.get("kb_b", "auto", "q1", "none") is None
    st_after = cache.stats()
    assert st_after["memory_entries"] == 0
    assert st_after["tracked_kbs"] == 3


def test_query_cache_invalidate_all_bumps_redis_generations() -> None:
    cmds_sent: list[list[tuple]] = []

    class FakeRedis:
        def execute_pipeline(self, commands: list[tuple]) -> list[object]:
            cmds_sent.append(commands)
            return [1 for _ in commands]

    cache = QueryResultCache(ttl_seconds=300, max_entries=16)
    cache._redis = FakeRedis()  # type: ignore[assignment]
    cache.invalidate_all(["kb_2", "kb_1", "kb_1"])

    assert len(cmds_sent) == 1
    assert cmds_sent[0] == [
        ("INCR", "metricpilot:qcache:gen:kb_1"),
        ("INCR", "metricpilot:qcache:gen:kb_2"),
    ]


@pytest.mark.asyncio
async def test_admin_clear_cache_endpoint_single_kb_and_all() -> None:
    admin_user = CurrentUser(id="usr_admin", username="admin", display_name="Admin", role="admin")
    kb_row = KnowledgeBaseModel(
        id="kb_1",
        datasource_id="ds_1",
        name="零售演示库",
        description="",
    )
    added: list[object] = []

    class FakeResult:
        def scalars(self):
            return SimpleNamespace(all=lambda: ["kb_1", "kb_2"])

    class FakeSession:
        async def get(self, model: object, obj_id: object):
            if model is KnowledgeBaseModel and obj_id == "kb_1":
                return kb_row
            return None

        async def execute(self, _stmt: object):
            return FakeResult()

        def add(self, obj: object) -> None:
            added.append(obj)

        @asynccontextmanager
        async def begin(self):
            yield self

    class FakeDb:
        @asynccontextmanager
        async def session(self):
            yield FakeSession()

    # Single KB clear
    with (
        patch("metric_pilot.api.routers.admin.query_cache.invalidate_kb", return_value=3) as inv_kb,
        patch(
            "metric_pilot.api.routers.admin.query_cache.stats",
            return_value={
                "enabled": True,
                "backend": "memory",
                "ttl_seconds": 300,
                "max_entries": 256,
                "memory_entries": 1,
                "tracked_kbs": 2,
            },
        ),
        patch(
            "metric_pilot.api.routers.admin.record_admin_audit",
            new=AsyncMock(),
        ) as audit_mock,
    ):
        res_kb = await clear_admin_query_cache(
            admin=admin_user,
            db_manager=FakeDb(),  # type: ignore[arg-type]
            body=AdminClearCacheRequest(knowledge_base_id="kb_1"),
        )
    inv_kb.assert_called_once_with("kb_1")
    audit_mock.assert_awaited_once()
    assert res_kb["scope"] == "kb"
    assert res_kb["knowledge_base_id"] == "kb_1"
    assert res_kb["cleared_memory_entries"] == 3

    # Missing KB -> 404
    with pytest.raises(HTTPException) as exc_info:
        await clear_admin_query_cache(
            admin=admin_user,
            db_manager=FakeDb(),  # type: ignore[arg-type]
            body=AdminClearCacheRequest(knowledge_base_id="kb_missing"),
        )
    assert exc_info.value.status_code == 404

    # Global clear bumps every KB id
    with (
        patch("metric_pilot.api.routers.admin.query_cache.invalidate_all", return_value=5) as inv_all,
        patch(
            "metric_pilot.api.routers.admin.query_cache.stats",
            return_value={
                "enabled": True,
                "backend": "memory",
                "ttl_seconds": 300,
                "max_entries": 256,
                "memory_entries": 0,
                "tracked_kbs": 2,
            },
        ),
        patch(
            "metric_pilot.api.routers.admin.record_admin_audit",
            new=AsyncMock(),
        ) as audit_mock_all,
    ):
        res_all = await clear_admin_query_cache(
            admin=admin_user,
            db_manager=FakeDb(),  # type: ignore[arg-type]
            body=AdminClearCacheRequest(knowledge_base_id=None),
        )
    inv_all.assert_called_once_with(["kb_1", "kb_2"])
    audit_mock_all.assert_awaited_once()
    assert res_all["scope"] == "all"
    assert res_all["cleared_memory_entries"] == 5
    assert AdminAuditLogModel is not None
