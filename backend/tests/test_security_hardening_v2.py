"""Regression tests for the 6 security hardening fixes."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from metric_pilot.api.dependencies import require_admin
from metric_pilot.api.routers.open_api import _run_sync_ask, create_api_key, list_api_keys
from metric_pilot.api.routers.reports import (
    PinCardRequest,
    SaveReportRequest,
    UpdateReportSectionsRequest,
    pin_card_to_report,
    save_report,
    update_report_sections,
)
from metric_pilot.api.routers.sql_workbench import (
    ExplainSqlRequest,
    RunCustomSqlRequest,
    explain_custom_sql,
    run_custom_sql,
)
from metric_pilot.config.settings import Settings
from metric_pilot.db.models import QueryAuditLogModel, SavedReportModel
from metric_pilot.reports.filters import sanitize_filter_options_for_policies
from metric_pilot.security.auth import CurrentUser
from metric_pilot.security.data_policy import (
    MaskRule,
    PolicyEnforcedQueryExecutor,
    RlsRule,
    resolve_sql_mask_targets,
)


def _fake_db_with_session(session):
    class FakeDb:
        @asynccontextmanager
        async def session(self):
            yield session

    return FakeDb()


def test_explain_enforces_rls_and_fails_closed():
    captured_sqls: list[str] = []

    class InnerExec:
        async def execute(self, sql, *, effective_limit, check_truncation):
            del effective_limit, check_truncation
            captured_sqls.append(sql)
            return {"columns": ["QUERY PLAN"], "rows": [{"QUERY PLAN": "Seq Scan"}]}

    rls = [RlsRule(table_name="fact_orders", column_name="region", allowed_values=("华东",))]
    policy_exec = PolicyEnforcedQueryExecutor(InnerExec(), dialect="postgres", rls_rules=rls)
    rewritten = policy_exec.rewrite_sql("SELECT * FROM fact_orders")
    assert "华东" in rewritten

    scope = SimpleNamespace(
        id="kb_1",
        name="零售库",
        owner_id="usr_1",
        visibility="public",
        dialect="postgres",
        schema_name="dw",
        allowed_tables=["fact_orders"],
        department_ids=[],
    )
    fake_repo = SimpleNamespace(get_knowledge_base_scope=AsyncMock(return_value=scope))
    user = CurrentUser(id="usr_1", username="u1", display_name="U1", role="user")

    # 1. Normal EXPLAIN must include RLS predicate
    with (
        patch("metric_pilot.api.routers.reports.MetadataRepository", return_value=fake_repo),
        patch("metric_pilot.api.routers.reports.load_user_kb_policies", AsyncMock(return_value=(rls, []))),
        patch("metric_pilot.api.routers.sql_workbench.resolve_query_executor", return_value=InnerExec()),
    ):
        res = asyncio.run(
            explain_custom_sql(
                ExplainSqlRequest(knowledge_base_id="kb_1", sql="SELECT * FROM fact_orders"),
                _fake_db_with_session(SimpleNamespace()),  # type: ignore[arg-type]
                Settings(),
                user,
            )
        )
    assert res["dialect"] == "postgres"
    assert len(captured_sqls) == 1
    assert "华东" in captured_sqls[0]

    # 2. Rewrite error must fail closed (never execute raw SQL)
    captured_sqls.clear()
    with (
        patch("metric_pilot.api.routers.reports.MetadataRepository", return_value=fake_repo),
        patch("metric_pilot.api.routers.reports.load_user_kb_policies", AsyncMock(return_value=(rls, []))),
        patch.object(PolicyEnforcedQueryExecutor, "rewrite_sql", side_effect=RuntimeError("boom")),
        patch("metric_pilot.api.routers.sql_workbench.resolve_query_executor", return_value=InnerExec()),
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                explain_custom_sql(
                    ExplainSqlRequest(knowledge_base_id="kb_1", sql="SELECT * FROM fact_orders"),
                    _fake_db_with_session(SimpleNamespace()),  # type: ignore[arg-type]
                    Settings(),
                    user,
                )
            )
    assert exc.value.status_code == 400
    assert "行级权限策略重写失败" in str(exc.value.detail)
    assert captured_sqls == []


def test_cte_subquery_and_union_masking_propagation():
    rules = [
        MaskRule(table_name="dim_customers", column_name="phone", strategy="phone"),
        MaskRule(table_name="dim_materials", column_name="unit_cost", strategy="redact"),
    ]

    # 1. CTE alias rename
    _, cte_strats = resolve_sql_mask_targets(
        "WITH t AS (SELECT phone AS p FROM dim_customers) SELECT p FROM t",
        dialect="postgres",
        rules=rules,
    )
    assert cte_strats.get("p") == "phone"

    # 2. Nested CTE + SELECT *
    _, nested_strats = resolve_sql_mask_targets(
        "WITH a AS (SELECT phone AS mobile FROM dim_customers), b AS (SELECT * FROM a) SELECT mobile AS c FROM b",
        dialect="postgres",
        rules=rules,
    )
    assert nested_strats.get("c") == "phone"

    # 3. Derived table subquery with expression
    _, sub_strats = resolve_sql_mask_targets(
        "SELECT x FROM (SELECT COALESCE(unit_cost, 0) AS x FROM dim_materials) s",
        dialect="postgres",
        rules=rules,
    )
    assert sub_strats.get("x") == "redact"

    # 4. UNION ALL
    _, union_strats = resolve_sql_mask_targets(
        "SELECT phone AS contact FROM dim_customers UNION ALL SELECT 'none' AS contact FROM dim_materials",
        dialect="postgres",
        rules=rules,
    )
    assert union_strats.get("contact") == "phone"


def test_api_key_scopes_block_admin_and_key_management():
    limited_admin_key = CurrentUser(
        id="adm_1",
        username="admin",
        display_name="Admin",
        role="admin",
        auth_via="api_key",
        api_key_scopes=["chat", "catalog"],
    )
    full_admin_key = CurrentUser(
        id="adm_1",
        username="admin",
        display_name="Admin",
        role="admin",
        auth_via="api_key",
        api_key_scopes=["admin", "query"],
    )

    with pytest.raises(HTTPException) as exc:
        require_admin(limited_admin_key)
    assert exc.value.status_code == 403

    assert require_admin(full_admin_key).id == "adm_1"

    with pytest.raises(HTTPException) as exc_list:
        asyncio.run(list_api_keys(full_admin_key, _fake_db_with_session(SimpleNamespace())))  # type: ignore[arg-type]
    assert exc_list.value.status_code == 403

    with pytest.raises(HTTPException) as exc_create:
        asyncio.run(
            create_api_key(
                SimpleNamespace(name="k", expires_days=7, scopes=["chat"]),  # type: ignore[arg-type]
                full_admin_key,
                _fake_db_with_session(SimpleNamespace()),  # type: ignore[arg-type]
            )
        )
    assert exc_create.value.status_code == 403

    with pytest.raises(HTTPException) as exc_sql:
        asyncio.run(
            run_custom_sql(
                RunCustomSqlRequest(knowledge_base_id="kb_1", sql="SELECT 1"),
                _fake_db_with_session(SimpleNamespace()),  # type: ignore[arg-type]
                Settings(),
                limited_admin_key,
            )
        )
    assert exc_sql.value.status_code == 403


def test_open_api_enforces_daily_token_quota_and_logs_audit():
    added_records: list[object] = []

    class FakeSession:
        def __init__(self, used_tokens: int, quota: int | None):
            self._used = used_tokens
            self._quota = quota

        async def get(self, model, key):
            del model, key
            return SimpleNamespace(preferences_json=None, daily_token_quota=self._quota)

        async def scalar(self, stmt):
            del stmt
            return self._used

        def add(self, obj):
            added_records.append(obj)

        @asynccontextmanager
        async def begin(self):
            yield

    scope = SimpleNamespace(
        id="kb_1",
        name="零售库",
        owner_id="usr_1",
        visibility="public",
        dialect="postgres",
        schema_name="dw",
        allowed_tables=["fact_orders"],
        department_ids=[],
    )
    repo = SimpleNamespace(
        get_knowledge_base_scope=AsyncMock(return_value=scope),
        get_knowledge_base_catalog=AsyncMock(return_value={"id": "kb_1", "name": "零售库", "tables": []}),
    )
    user = CurrentUser(id="usr_1", username="alice", display_name="Alice", role="user")

    class FakeGraph:
        async def astream(self, **kwargs):
            del kwargs
            yield {"type": "answer", "message": "本月GMV为100万"}

    # 1. Exhausted quota raises 429
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            _run_sync_ask(
                query="看GMV",
                knowledge_base_id="kb_1",
                mode="auto",
                current_user=user,
                repo=repo,  # type: ignore[arg-type]
                db_manager=_fake_db_with_session(FakeSession(used_tokens=1000, quota=500)),  # type: ignore[arg-type]
                orchestrator_graph=FakeGraph(),
                sql_runner=None,
                mcp_client=None,  # type: ignore[arg-type]
                llm=None,
                fast_llm=None,
                settings=Settings(),
                audit_mode="open_api",
            )
        )
    assert exc.value.status_code == 429

    # 2. Under quota succeeds and logs QueryAuditLogModel
    added_records.clear()
    res = asyncio.run(
        _run_sync_ask(
            query="看GMV",
            knowledge_base_id="kb_1",
            mode="auto",
            current_user=user,
            repo=repo,  # type: ignore[arg-type]
            db_manager=_fake_db_with_session(FakeSession(used_tokens=100, quota=5000)),  # type: ignore[arg-type]
            orchestrator_graph=FakeGraph(),
            sql_runner=None,
            mcp_client=None,  # type: ignore[arg-type]
            llm=None,
            fast_llm=None,
            settings=Settings(),
            audit_mode="open_api",
        )
    )
    assert res["answer"] == "本月GMV为100万"
    assert any(isinstance(r, QueryAuditLogModel) and r.mode == "open_api" for r in added_records)


def test_filter_options_strips_masked_columns_and_intersects_rls():
    opts = {
        "knowledge_base_id": "kb_1",
        "date_columns": [{"column": "order_date"}],
        "dimension_columns": [
            {"column": "phone", "label": "手机号", "tables": ["dim_customers"], "values": ["13800001111"]},
            {"column": "region", "label": "大区", "tables": ["dim_customers"], "values": ["华东", "华北", "华南"]},
            {"column": "category", "label": "品类", "tables": ["dim_products"], "values": ["音频", "穿戴"]},
        ],
    }
    sanitized = sanitize_filter_options_for_policies(
        opts,
        rls_rules=[RlsRule(table_name="dim_customers", column_name="region", allowed_values=("华东",))],
        mask_rules=[MaskRule(table_name="dim_customers", column_name="phone", strategy="phone")],
    )
    dims = {d["column"]: d["values"] for d in sanitized["dimension_columns"]}
    assert "phone" not in dims
    assert dims["region"] == ["华东"]
    assert dims["category"] == ["音频", "穿戴"]


def test_non_admin_cannot_take_over_orphan_saved_report():
    orphan = SavedReportModel(
        id="rep_orphan",
        knowledge_base_id="kb_1",
        owner_id=None,
        title="历史无主报表",
        subtitle="",
        scope_note="",
        report_json={"report_id": "rep_orphan", "title": "历史无主报表", "sections": []},
    )
    kb_obj = SimpleNamespace(id="kb_1", name="零售库", owner_id="adm_1", visibility="public")
    non_admin = CurrentUser(id="usr_2", username="bob", display_name="Bob", role="user")

    class FakeSession:
        async def get(self, model, key):
            if model is SavedReportModel and key == "rep_orphan":
                return orphan
            if key == "kb_1":
                return kb_obj
            return None

        @asynccontextmanager
        async def begin(self):
            yield

        async def refresh(self, obj):
            return obj

    scope = SimpleNamespace(
        id="kb_1",
        name="零售库",
        owner_id="adm_1",
        visibility="public",
        dialect="postgres",
        schema_name="dw",
        allowed_tables=["fact_orders"],
        department_ids=[],
    )
    fake_repo = SimpleNamespace(get_knowledge_base_scope=AsyncMock(return_value=scope))

    with patch("metric_pilot.api.routers.reports.MetadataRepository", return_value=fake_repo):
        with pytest.raises(HTTPException) as exc_save:
            asyncio.run(
                save_report(
                    SaveReportRequest(
                        id="rep_orphan",
                        knowledge_base_id="kb_1",
                        title="被篡改",
                    ),
                    _fake_db_with_session(FakeSession()),  # type: ignore[arg-type]
                    non_admin,
                )
            )
        assert exc_save.value.status_code == 403
        assert orphan.owner_id is None

        with pytest.raises(HTTPException) as exc_pin:
            asyncio.run(
                pin_card_to_report(
                    PinCardRequest(
                        knowledge_base_id="kb_1",
                        saved_report_id="rep_orphan",
                        card_title="偷塞卡片",
                    ),
                    _fake_db_with_session(FakeSession()),  # type: ignore[arg-type]
                    non_admin,
                )
            )
        assert exc_pin.value.status_code == 404

        with pytest.raises(HTTPException) as exc_sec:
            asyncio.run(
                update_report_sections(
                    "rep_orphan",
                    UpdateReportSectionsRequest(sections=[{"id": "s1", "title": "x"}]),
                    _fake_db_with_session(FakeSession()),  # type: ignore[arg-type]
                    non_admin,
                )
            )
        assert exc_sec.value.status_code == 404


def test_eval_dataset_upload_caps_read_size():
    from metric_pilot.api.routers.evals import upload_eval_dataset
    from metric_pilot.evals.service import MAX_DATASET_BYTES

    seen_limits: list[int] = []

    class FakeUpload:
        filename = "oversize.json"

        async def read(self, size: int = -1) -> bytes:
            seen_limits.append(size)
            return b"x" * (MAX_DATASET_BYTES + 1)

    admin = CurrentUser(id="adm_1", username="admin", display_name="Admin", role="admin")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(upload_eval_dataset(admin, FakeUpload()))  # type: ignore[arg-type]
    assert exc.value.status_code == 400
    assert seen_limits == [MAX_DATASET_BYTES + 1]


def test_list_golden_sql_examples_includes_department_scoped_kbs():
    from datetime import datetime, timezone

    from metric_pilot.api.routers.feedback import list_golden_sql_examples
    from metric_pilot.db.models import GoldenSqlExampleModel

    now = datetime.now(timezone.utc)
    gold = GoldenSqlExampleModel(
        id="gold_dept_1",
        knowledge_base_id="kb_dept",
        question="部门指标查询",
        sql="SELECT 1 AS v",
        business_rule="",
        created_by="adm",
        is_active=True,
        hit_count=0,
        created_at=now,
        updated_at=now,
    )

    class FakeResult:
        def scalars(self):
            return self

        def all(self):
            return [gold]

    class FakeSession:
        async def execute(self, stmt):
            del stmt
            return FakeResult()

    dept_user = CurrentUser(
        id="usr_d1",
        username="dept_user",
        display_name="Dept User",
        role="user",
        department_ids=["dept_fin"],
    )
    fake_repo = SimpleNamespace(
        list_knowledge_bases=AsyncMock(return_value=[{"id": "kb_dept", "name": "财务部门库"}])
    )
    with patch("metric_pilot.api.routers.feedback.MetadataRepository", return_value=fake_repo):
        items = asyncio.run(
            list_golden_sql_examples(
                _fake_db_with_session(FakeSession()),  # type: ignore[arg-type]
                dept_user,
                knowledge_base_id="kb_dept",
            )
        )
    assert len(items) == 1
    assert items[0]["id"] == "gold_dept_1"
    assert items[0]["kb_name"] == "财务部门库"
    fake_repo.list_knowledge_bases.assert_awaited_once_with(
        user_id="usr_d1",
        is_admin=False,
        user_department_ids=["dept_fin"],
    )
