"""Tests for LLM metadata enrichment fallback and ingestion/datasource FastAPI endpoints."""

import json
from datetime import datetime, timezone
from typing import Any

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from test_api_smoke import TEST_ADMIN, FakeMetadataRepo

from metric_pilot.api.dependencies import (
    get_app_settings,
    get_current_user,
    get_db_manager,
    get_embedding_provider,
    get_external_db_connector,
    get_job_runner,
    get_metadata_repository,
)
from metric_pilot.api.main import create_app
from metric_pilot.config.settings import Settings
from metric_pilot.db.models import DataSourceModel, IngestionDraftModel, IngestionJobModel
from metric_pilot.ingestion.enricher import DraftReviewPayload, enrich_profiles_with_llm
from metric_pilot.ingestion.job_runner import IngestionJobRunner
from metric_pilot.ingestion.profiler import ColumnProfile, TableProfile
from metric_pilot.ingestion.publisher import (
    _alter_dw_column_type,
    _build_vector_specs,
    _sync_managed_table_types_and_stats,
)


class _StubLlm:
    def __init__(self, payload: dict[str, Any] | None = None, *, fail: bool = False) -> None:
        self.payload = payload or {}
        self.fail = fail

    async def ainvoke(self, messages: Any) -> AIMessage:
        if self.fail:
            raise RuntimeError("llm unavailable")
        return AIMessage(content=json.dumps(self.payload, ensure_ascii=False))


async def test_enrich_profiles_with_llm_and_offline_fallback():
    profile = TableProfile(
        name="up_store_123456",
        source_name="store.csv",
        role="fact",
        row_count=10,
        columns=[
            ColumnProfile(name="order_id", original_name="订单号", data_type="text", role="pk", cardinality=10),
            ColumnProfile(name="amount", original_name="金额", data_type="numeric(18,4)", role="measure", cardinality=10),
        ],
    )

    fallback = await enrich_profiles_with_llm(
        [profile], [], _StubLlm(fail=True), source_name="store.csv"  # type: ignore[arg-type]
    )
    assert fallback.knowledge_base_name == "store"
    assert len(fallback.metrics) >= 1

    enriched = await enrich_profiles_with_llm(
        [profile],
        [],
        _StubLlm(  # type: ignore[arg-type]
            {
                "knowledge_base_name": "门店销售数据集",
                "knowledge_base_description": "门店每日成交明细",
                "tables": [{"name": "up_store_123456", "role": "fact", "description": "门店订单表"}],
                "columns": [
                    {
                        "table_name": "up_store_123456",
                        "column_name": "amount",
                        "role": "measure",
                        "description": "订单金额",
                        "aliases": ["成交额", "销售额"],
                    }
                ],
                "metrics": [
                    {
                        "name": "总销售额",
                        "aliases": ["GMV"],
                        "description": "门店成交总金额",
                        "formula_sql": "SUM(up_store_123456.amount)",
                        "dependent_columns": ["up_store_123456.amount"],
                        "is_default": True,
                    }
                ],
            }
        ),
        source_name="store.csv",
    )
    assert enriched.knowledge_base_name == "门店销售数据集"
    assert enriched.metrics[0].name == "总销售额"
    assert "成交额" in enriched.tables[0].columns[1].aliases


class _FakeSession:
    def __init__(self, store: dict[tuple[type, str], Any]) -> None:
        self.store = store

    async def __aenter__(self) -> "_FakeSession":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    def begin(self) -> "_FakeSession":
        return self

    def add(self, obj: Any) -> None:
        self.store[(type(obj), obj.id)] = obj

    async def get(self, model_cls: type, key: str) -> Any:
        return self.store.get((model_cls, key))

    async def refresh(self, obj: Any) -> None:
        if getattr(obj, "created_at", None) is None:
            obj.created_at = datetime.now(timezone.utc)


class _FakeDbMgr:
    def __init__(self) -> None:
        self.store: dict[tuple[type, str], Any] = {}

    def session(self) -> _FakeSession:
        return _FakeSession(self.store)


class _FakeConnector:
    async def test_connection(self, uri: str, dialect: str) -> dict[str, Any]:
        return {"ok": True, "version": f"{dialect} 16.0"}


class _FakeJobRunner:
    async def submit_file_job(self, filename: str, content: bytes, **kwargs: Any) -> dict[str, Any]:
        return {"id": "job_1", "filename": filename, "status": "queued", "progress": 5}


def test_ingestion_upload_and_datasource_endpoints():
    test_app = create_app()
    fake_db = _FakeDbMgr()
    fake_db.store[(IngestionDraftModel, "draft_1")] = IngestionDraftModel(
        id="draft_1",
        source_kind="file_upload",
        source_name="demo.csv",
        datasource_id="local_retail_dw",
        knowledge_base_id=None,
        knowledge_base_name="测试知识库",
        owner_id="user_admin",
        status="pending_review",
        draft_json={"knowledge_base_name": "测试知识库", "tables": [], "metrics": []},
        staging_tables_json=[],
    )
    settings = Settings(app_secret_key=Fernet.generate_key().decode())

    test_app.dependency_overrides[get_db_manager] = lambda: fake_db
    test_app.dependency_overrides[get_current_user] = lambda: TEST_ADMIN
    test_app.dependency_overrides[get_app_settings] = lambda: settings
    test_app.dependency_overrides[get_external_db_connector] = lambda: _FakeConnector()
    test_app.dependency_overrides[get_job_runner] = lambda: _FakeJobRunner()

    try:
        with TestClient(test_app) as client:
            bad = client.post(
                "/api/ingestion/upload",
                files={"file": ("notes.txt", b"hello", "text/plain")},
            )
            assert bad.status_code == 400

            ok = client.post(
                "/api/ingestion/upload",
                files={"file": ("sales.csv", b"a,b\n1,2\n", "text/csv")},
            )
            assert ok.status_code == 202
            assert ok.json()["id"] == "job_1"

            draft = client.get("/api/ingestion/drafts/draft_1")
            assert draft.status_code == 200
            assert draft.json()["knowledge_base_name"] == "测试知识库"

            conn_payload = {
                "name": "测试外部库",
                "dialect": "postgres",
                "host": "1.1.1.1",
                "port": 5432,
                "database": "metricpilot",
                "username": "ro",
                "password": "super_secret_password",
                "schema_name": "dw",
            }
            tested = client.post("/api/datasources/test", json=conn_payload)
            assert tested.status_code == 200
            assert tested.json()["ok"] is True

            # SSRF guards: cloud metadata & platform DB must be rejected
            blocked_meta = client.post(
                "/api/datasources/test",
                json={**conn_payload, "host": "169.254.169.254"},
            )
            assert blocked_meta.status_code == 400
            blocked_self = client.post(
                "/api/datasources",
                json={**conn_payload, "host": "localhost", "port": 5433},
            )
            assert blocked_self.status_code == 400

            created = client.post("/api/datasources", json=conn_payload)
            assert created.status_code == 201
            body = created.json()
            assert body["kind"] == "external_postgres"
            assert "super_secret_password" not in json.dumps(body)
            assert "connection_uri_encrypted" not in body
            saved_ds = fake_db.store[(DataSourceModel, body["id"])]
            assert saved_ds.connection_uri_encrypted is not None
            assert "super_secret_password" not in saved_ds.connection_uri_encrypted
    finally:
        test_app.dependency_overrides.clear()


async def test_alter_dw_column_type_generates_safe_using_sql():
    executed: list[str] = []

    class _FakeConn:
        async def execute(self, stmt: Any) -> None:
            executed.append(str(stmt))

    conn = _FakeConn()
    await _alter_dw_column_type(conn, "up_sales_123", "amount", "numeric(18,4)")
    assert len(executed) == 1
    assert 'ALTER TABLE dw."up_sales_123"' in executed[0]
    assert 'ALTER COLUMN "amount" TYPE numeric(18,4)' in executed[0]
    assert 'NULLIF(TRIM("amount"::text), \'\')::numeric(18,4)' in executed[0]

    try:
        await _alter_dw_column_type(conn, "up_sales_123", "amount", "varchar(99); DROP TABLE x")
    except ValueError as exc:
        assert "不支持的字段类型" in str(exc)
    else:
        raise AssertionError("Expected ValueError for unsupported pg type")


async def test_sync_managed_table_types_skips_untouched_legacy_types():
    executed: list[str] = []

    class _FakeResult:
        def __init__(self, rows: list[tuple[Any, ...]]) -> None:
            self._rows = rows

        def all(self) -> list[tuple[Any, ...]]:
            return self._rows

        def first(self) -> tuple[Any, ...] | None:
            return self._rows[0] if self._rows else None

    class _FakeConn:
        async def execute(self, stmt: Any, params: Any = None) -> _FakeResult:
            sql = str(stmt)
            executed.append(sql)
            if "information_schema.tables" in sql:
                return _FakeResult([(1,)])
            if "information_schema.columns" in sql:
                return _FakeResult([("code", "character varying"), ("qty", "integer")])
            return _FakeResult([])

    class _FakeBegin:
        def __init__(self, conn: _FakeConn) -> None:
            self._conn = conn

        async def __aenter__(self) -> _FakeConn:
            return self._conn

        async def __aexit__(self, *args: Any) -> None:
            return None

    class _FakeEngine:
        def begin(self) -> _FakeBegin:
            return _FakeBegin(_FakeConn())

    class _FakeDb:
        engine = _FakeEngine()

    tbl = TableProfile(
        name="fact_orders",
        role="fact",
        row_count=10,
        columns=[
            ColumnProfile(name="code", data_type="varchar(32)", role="dimension"),
            ColumnProfile(name="qty", data_type="numeric(18,4)", role="measure"),
        ],
    )
    await _sync_managed_table_types_and_stats(
        _FakeDb(),  # type: ignore[arg-type]
        [tbl],
        allow_type_alter=True,
        existing_types_by_col={"fact_orders.code": "varchar(32)", "fact_orders.qty": "integer"},
    )
    assert tbl.columns[0].data_type == "varchar(32)"
    assert tbl.columns[1].data_type == "numeric(18,4)"
    alter_stmts = [s for s in executed if s.startswith("ALTER TABLE")]
    assert len(alter_stmts) == 1
    assert 'ALTER COLUMN "qty" TYPE numeric(18,4)' in alter_stmts[0]


async def test_sync_managed_table_types_raises_clear_error_when_dw_table_missing():
    class _EmptyResult:
        def first(self) -> None:
            return None

    class _MissingConn:
        async def execute(self, stmt: Any, params: Any = None) -> _EmptyResult:
            return _EmptyResult()

    class _FakeBegin:
        async def __aenter__(self) -> _MissingConn:
            return _MissingConn()

        async def __aexit__(self, *args: Any) -> None:
            return None

    class _FakeEngine:
        def begin(self) -> _FakeBegin:
            return _FakeBegin()

    class _FakeDb:
        engine = _FakeEngine()

    tbl = TableProfile(name="up_deleted_tbl", role="fact", row_count=5, columns=[])
    try:
        await _sync_managed_table_types_and_stats(_FakeDb(), [tbl])  # type: ignore[arg-type]
    except ValueError as exc:
        assert "已不存在" in str(exc)
    else:
        raise AssertionError("Expected ValueError when dw staging table does not exist")


def test_kb_editor_endpoints_and_publish_mode_validation(monkeypatch: Any):
    import metric_pilot.api.routers.knowledge_bases as kb_router_mod
    from metric_pilot.retrieval.embeddings import DeterministicEmbeddingProvider

    test_app = create_app()
    fake_db = _FakeDbMgr()
    test_app.dependency_overrides[get_db_manager] = lambda: fake_db
    test_app.dependency_overrides[get_current_user] = lambda: TEST_ADMIN
    test_app.dependency_overrides[get_metadata_repository] = lambda: FakeMetadataRepo()
    test_app.dependency_overrides[get_embedding_provider] = (
        lambda: DeterministicEmbeddingProvider(dim=8)
    )

    sample_editor = {
        "knowledge_base_id": "retail_demo",
        "knowledge_base_name": "全渠道零售经营数据",
        "knowledge_base_description": "demo",
        "datasource_id": "local_retail_dw",
        "datasource_kind": "local_dw",
        "dialect": "postgres",
        "tables": [
            {
                "name": "fact_orders",
                "source_name": "",
                "role": "fact",
                "description": "订单事实表",
                "row_count": 100,
                "managed_upload": False,
                "columns": [
                    {
                        "name": "order_id",
                        "data_type": "text",
                        "role": "pk",
                        "description": "订单号",
                        "aliases": [],
                        "sample_values": ["ORD01"],
                        "cardinality": 100,
                        "null_ratio": 0.0,
                        "is_enum_indexed": False,
                        "enum_values": [],
                    }
                ],
            }
        ],
        "metrics": [],
        "suggested_joins": [],
    }

    async def _fake_get_editor(db: Any, kb_id: str) -> dict[str, Any] | None:
        return sample_editor if kb_id == "retail_demo" else None

    async def _fake_update_editor(
        db: Any, emb: Any, kb_id: str, body: DraftReviewPayload
    ) -> dict[str, Any]:
        if kb_id != "retail_demo":
            raise KeyError("missing")
        if body.knowledge_base_name == "duplicate":
            raise ValueError("知识库名称已存在，请使用其他名称")
        return {
            "knowledge_base_id": kb_id,
            "knowledge_base_name": body.knowledge_base_name,
            "tables": len(body.tables),
            "metrics": len(body.metrics),
            "vectors": 2,
            "enum_values": 0,
            "removed_tables": 0,
        }

    monkeypatch.setattr(kb_router_mod, "get_knowledge_base_editor_payload", _fake_get_editor)
    monkeypatch.setattr(kb_router_mod, "update_knowledge_base_atomically", _fake_update_editor)

    try:
        with TestClient(test_app) as client:
            r404 = client.get("/api/knowledge-bases/nonexistent/editor")
            assert r404.status_code == 404

            r200 = client.get("/api/knowledge-bases/retail_demo/editor")
            assert r200.status_code == 200
            assert r200.json()["knowledge_base_id"] == "retail_demo"
            assert r200.json()["tables"][0]["managed_upload"] is False

            put_dup = client.put(
                "/api/knowledge-bases/retail_demo/editor",
                json={
                    "knowledge_base_name": "duplicate",
                    "knowledge_base_description": "desc",
                    "tables": sample_editor["tables"],
                    "metrics": [],
                    "suggested_joins": [],
                },
            )
            assert put_dup.status_code == 409

            put_ok = client.put(
                "/api/knowledge-bases/retail_demo/editor",
                json={
                    "publish_mode": "append",
                    "knowledge_base_name": "新名称",
                    "knowledge_base_description": "desc",
                    "tables": sample_editor["tables"],
                    "metrics": [],
                    "suggested_joins": [],
                },
            )
            assert put_ok.status_code == 200
            assert put_ok.json()["knowledge_base_name"] == "新名称"
    finally:
        test_app.dependency_overrides.clear()


def test_build_vector_specs_scopes_column_entity_ids():
    tbl = TableProfile(
        name="orders",
        role="fact",
        row_count=10,
        columns=[
            ColumnProfile(
                name="amount",
                data_type="numeric",
                role="measure",
                description="订单金额",
                aliases=["销售额"],
            )
        ],
    )
    specs_a = _build_vector_specs("kb_alpha", [tbl], [], metric_ids=[])
    specs_b = _build_vector_specs("kb_beta", [tbl], [], metric_ids=[])

    col_ids_a = {s["entity_id"] for s in specs_a if s["entity_type"] == "column"}
    col_ids_b = {s["entity_id"] for s in specs_b if s["entity_type"] == "column"}
    assert col_ids_a == {"kb_alpha.orders.amount"}
    assert col_ids_b == {"kb_beta.orders.amount"}


async def test_ingestion_job_runner_retry_preserves_target_kb(tmp_path: Any, monkeypatch: Any):
    sample_csv = tmp_path / "retry_append.csv"
    sample_csv.write_text("col_a\n1\n", encoding="utf-8")

    now = datetime.now(timezone.utc)
    fake_db = _FakeDbMgr()
    fake_db.store[(IngestionJobModel, "job_fail_1")] = IngestionJobModel(
        id="job_fail_1",
        source_kind="file_upload",
        filename="retry_append.csv",
        file_path=str(sample_csv),
        knowledge_base_id="kb_append",
        knowledge_base_name="追加目标库",
        status="failed",
        stage="失败",
        progress=35,
        error_message="模拟超时",
        created_at=now,
        updated_at=now,
    )

    runner = IngestionJobRunner(
        db_manager=fake_db,  # type: ignore[arg-type]
        llm=None,
        uploads_dir=tmp_path,
    )

    spawned: list[dict[str, Any]] = []

    def _capture_spawn(job_id: str, **kwargs: Any) -> None:
        spawned.append({"job_id": job_id, **kwargs})

    monkeypatch.setattr(runner, "_spawn", _capture_spawn)

    retried = await runner.retry_job("job_fail_1")
    assert retried["knowledge_base_id"] == "kb_append"
    assert retried["knowledge_base_name"] == "追加目标库"
    assert len(spawned) == 1
    assert spawned[0]["job_id"] == "job_fail_1"
    assert spawned[0]["knowledge_base_id"] == "kb_append"
    assert spawned[0]["knowledge_base_name"] == "追加目标库"


async def test_list_jobs_hides_orphaned_and_normalizes_published_drafts(tmp_path: Any):
    now = datetime.now(timezone.utc)

    class _JobListSession:
        def __init__(self, store: dict[tuple[type[Any], str], Any]) -> None:
            self.store = store

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args: Any):
            return None

        async def execute(self, stmt: Any):
            text = str(stmt)

            class _Res:
                def __init__(self, rows: list[Any]) -> None:
                    self._rows = rows

                def scalars(self):
                    return self

                def all(self):
                    return list(self._rows)

            if "FROM app.ingestion_jobs" in text:
                return _Res(
                    [v for (m, _), v in self.store.items() if m is IngestionJobModel]
                )
            if "FROM app.ingestion_drafts" in text:
                return _Res(
                    [
                        (v.id, v.status)
                        for (m, _), v in self.store.items()
                        if m is IngestionDraftModel
                    ]
                )
            return _Res([])

    class _JobListDb:
        def __init__(self) -> None:
            self.store: dict[tuple[type[Any], str], Any] = {
                (IngestionJobModel, "j_orphan"): IngestionJobModel(
                    id="j_orphan",
                    source_kind="file_upload",
                    filename="deleted_kb.csv",
                    status="succeeded",
                    stage="等待人工审核",
                    progress=100,
                    draft_id="d_missing",
                    created_at=now,
                    updated_at=now,
                ),
                (IngestionJobModel, "j_pub"): IngestionJobModel(
                    id="j_pub",
                    source_kind="file_upload",
                    filename="published.csv",
                    status="succeeded",
                    stage="等待人工审核",
                    progress=100,
                    draft_id="d_pub",
                    created_at=now,
                    updated_at=now,
                ),
                (IngestionJobModel, "j_pending"): IngestionJobModel(
                    id="j_pending",
                    source_kind="file_upload",
                    filename="pending.csv",
                    status="succeeded",
                    stage="等待人工审核",
                    progress=100,
                    draft_id="d_pending",
                    created_at=now,
                    updated_at=now,
                ),
                (IngestionDraftModel, "d_pub"): IngestionDraftModel(
                    id="d_pub",
                    source_kind="file_upload",
                    source_name="published.csv",
                    status="published",
                    created_at=now,
                    updated_at=now,
                ),
                (IngestionDraftModel, "d_pending"): IngestionDraftModel(
                    id="d_pending",
                    source_kind="file_upload",
                    source_name="pending.csv",
                    status="pending_review",
                    created_at=now,
                    updated_at=now,
                ),
            }

        def session(self):
            return _JobListSession(self.store)

    runner = IngestionJobRunner(
        db_manager=_JobListDb(),  # type: ignore[arg-type]
        llm=None,
        uploads_dir=tmp_path,
    )
    items = await runner.list_jobs()
    by_id = {it["id"]: it for it in items}
    assert "j_orphan" not in by_id
    assert by_id["j_pub"]["stage"] == "已发布"
    assert by_id["j_pub"]["draft_id"] is None
    assert by_id["j_pending"]["draft_id"] == "d_pending"


def test_delete_job_endpoint_rbac_and_running_guard():
    from metric_pilot.security.auth import CurrentUser

    class _StubJobRunner:
        def __init__(self) -> None:
            self.jobs: dict[str, dict[str, Any]] = {
                "job_owner": {"id": "job_owner", "owner_id": "u_alice", "status": "succeeded"},
                "job_run": {"id": "job_run", "owner_id": "u_alice", "status": "running"},
            }

        async def get_job(self, job_id: str):
            return self.jobs.get(job_id)

        async def delete_job(self, job_id: str) -> bool:
            job = self.jobs.get(job_id)
            if job is None:
                return False
            if job["status"] in {"queued", "running"}:
                raise ValueError("任务正在执行中，暂不可删除")
            del self.jobs[job_id]
            return True

        async def clear_jobs(
            self, *, owner_id: str | None = None, is_admin: bool = False
        ) -> int:
            to_del = [
                jid
                for jid, j in self.jobs.items()
                if j["status"] not in {"queued", "running"}
                and (is_admin or j.get("owner_id") == owner_id)
            ]
            for jid in to_del:
                del self.jobs[jid]
            return len(to_del)

    alice = CurrentUser(id="u_alice", username="alice", display_name="Alice", role="user")
    bob = CurrentUser(id="u_bob", username="bob", display_name="Bob", role="user")
    ref = {"user": bob}
    runner = _StubJobRunner()

    app = create_app()
    app.dependency_overrides[get_job_runner] = lambda: runner
    app.dependency_overrides[get_current_user] = lambda: ref["user"]

    with TestClient(app) as client:
        assert client.delete("/api/ingestion/jobs/job_owner").status_code == 403
        ref["user"] = alice
        assert client.delete("/api/ingestion/jobs/job_run").status_code == 409
        ok = client.delete("/api/ingestion/jobs/job_owner")
        assert ok.status_code == 200
        assert ok.json() == {"status": "deleted"}
        assert client.delete("/api/ingestion/jobs/job_owner").status_code == 404

        runner.jobs["job_a2"] = {"id": "job_a2", "owner_id": "u_alice", "status": "failed"}
        runner.jobs["job_bob"] = {"id": "job_bob", "owner_id": "u_bob", "status": "succeeded"}
        cleared = client.delete("/api/ingestion/jobs")
        assert cleared.status_code == 200
        assert cleared.json() == {"status": "deleted", "deleted_count": 1}
        assert "job_bob" in runner.jobs
        assert "job_run" in runner.jobs
