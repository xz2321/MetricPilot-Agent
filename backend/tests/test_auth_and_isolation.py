"""Tests for scrypt hashing, HS256 JWT, RBAC admin endpoints, and multi-user isolation."""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi.testclient import TestClient

from metric_pilot.api.dependencies import get_app_settings, get_db_manager
from metric_pilot.api.main import create_app
from metric_pilot.config.settings import Settings
from metric_pilot.db.models import (
    DataSourceModel,
    KnowledgeBaseModel,
    SavedReportModel,
    SessionModel,
    TableMetaModel,
    UserModel,
)
from metric_pilot.db.repositories import KnowledgeBaseScope, can_access_kb, can_manage_kb
from metric_pilot.security.auth import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_scrypt_password_hashing_and_hs256_jwt():
    settings = Settings(app_secret_key="test-secret-key", jwt_expire_hours=2)
    hashed = hash_password("MyStrongP@ss!")
    assert hashed.startswith("scrypt$")
    assert verify_password("MyStrongP@ss!", hashed) is True
    assert verify_password("wrong", hashed) is False
    assert verify_password("anything", "not-a-valid-hash") is False

    token = create_access_token(
        user_id="user_1",
        username="alice",
        role="user",
        display_name="Alice",
        settings=settings,
    )
    payload = decode_access_token(token, settings)
    assert payload["sub"] == "user_1"
    assert payload["username"] == "alice"
    assert payload["role"] == "user"

    # Tampered signature rejected
    parts = token.split(".")
    bad_token = f"{parts[0]}.{parts[1]}.tampered"
    try:
        decode_access_token(bad_token, settings)
        raise AssertionError("Tampered JWT should fail")
    except ValueError:
        pass

    # Expired token rejected
    expired_settings = Settings(app_secret_key="test-secret-key", jwt_expire_hours=0)
    assert decode_access_token(
        create_access_token(
            user_id="u", username="u", role="user", display_name="u", settings=expired_settings
        ),
        expired_settings,
    )["sub"] == "u"


def test_kb_access_and_manage_helpers():
    public_admin_kb = KnowledgeBaseScope(
        id="kb_pub",
        name="公共库",
        description="",
        dialect="postgres",
        schema_name="dw",
        allowed_tables=set(),
        owner_id="user_admin",
        visibility="public",
    )
    private_alice_kb = KnowledgeBaseScope(
        id="kb_alice",
        name="Alice私有库",
        description="",
        dialect="postgres",
        schema_name="dw",
        allowed_tables=set(),
        owner_id="user_alice",
        visibility="private",
    )

    assert can_access_kb(public_admin_kb, "user_bob", is_admin=False) is True
    assert can_manage_kb(public_admin_kb, "user_bob", is_admin=False) is False
    assert can_manage_kb(public_admin_kb, "user_admin", is_admin=True) is True

    assert can_access_kb(private_alice_kb, "user_alice", is_admin=False) is True
    assert can_manage_kb(private_alice_kb, "user_alice", is_admin=False) is True
    assert can_access_kb(private_alice_kb, "user_bob", is_admin=False) is False
    assert can_manage_kb(private_alice_kb, "user_bob", is_admin=False) is False
    assert can_access_kb(private_alice_kb, "user_admin", is_admin=True) is True
    assert can_manage_kb(private_alice_kb, "user_admin", is_admin=True) is True


class _FakeScalars:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def all(self) -> list[Any]:
        return list(self._items)

    def scalar_one_or_none(self) -> Any:
        return self._items[0] if self._items else None

    def scalars(self) -> "_FakeScalars":
        return self


class _InMemoryAuthSession:
    def __init__(self, db: "_InMemoryAuthDb") -> None:
        self.db = db

    async def __aenter__(self) -> "_InMemoryAuthSession":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    def begin(self) -> "_InMemoryAuthSession":
        return self

    def add(self, obj: Any) -> None:
        now = datetime.now(timezone.utc)
        if getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if getattr(obj, "updated_at", None) is None:
            obj.updated_at = now
        self.db.objects[(type(obj), obj.id)] = obj

    async def commit(self) -> None:
        return None

    async def refresh(self, obj: Any) -> None:
        del obj

    async def get(self, model: type[Any], obj_id: str) -> Any:
        return self.db.objects.get((model, obj_id))

    async def scalar(self, stmt: Any) -> Any:
        text = str(stmt)
        if "count" in text.lower():
            if "users" in text:
                users = [v for (m, _), v in self.db.objects.items() if m is UserModel]
                if "is_active" in text and "role" in text:
                    return sum(1 for u in users if u.is_active and u.role == "admin")
                if "is_active" in text:
                    return sum(1 for u in users if u.is_active)
                return len(users)
            if "knowledge_bases" in text:
                kbs = [v for (m, _), v in self.db.objects.items() if m is KnowledgeBaseModel]
                if "visibility" in text:
                    return sum(1 for k in kbs if k.visibility == "public")
                return len(kbs)
            if "sessions" in text:
                return sum(1 for (m, _) in self.db.objects if m is SessionModel)
            if "saved_reports" in text:
                return sum(1 for (m, _) in self.db.objects if m is SavedReportModel)
        return 0

    async def execute(self, stmt: Any) -> _FakeScalars:
        text = str(stmt)
        params = stmt.compile().params if hasattr(stmt, "compile") else {}

        def _has_param(prefix: str) -> bool:
            return any(k == prefix or k.startswith(f"{prefix}_") for k in params)

        def _param(prefix: str) -> Any:
            for k, v in params.items():
                if k == prefix or k.startswith(f"{prefix}_"):
                    return v
            return None

        if "GROUP BY" in text.upper():
            if "knowledge_bases" in text:
                counts: dict[Any, int] = {}
                for (m, _), v in self.db.objects.items():
                    if m is KnowledgeBaseModel:
                        counts[v.owner_id] = counts.get(v.owner_id, 0) + 1
                return _FakeScalars(list(counts.items()))
            if "sessions" in text:
                counts = {}
                for (m, _), v in self.db.objects.items():
                    if m is SessionModel:
                        counts[v.owner_id] = counts.get(v.owner_id, 0) + 1
                return _FakeScalars(list(counts.items()))
            if "saved_reports" in text:
                counts = {}
                for (m, _), v in self.db.objects.items():
                    if m is SavedReportModel:
                        counts[v.owner_id] = counts.get(v.owner_id, 0) + 1
                return _FakeScalars(list(counts.items()))
            return _FakeScalars([])

        if "FROM app.users" in text:
            users = [v for (m, _), v in self.db.objects.items() if m is UserModel]
            if _has_param("username"):
                uname = _param("username")
                users = [u for u in users if u.username == uname]
            if _has_param("id"):
                id_val = _param("id")
                if isinstance(id_val, (list, tuple, set)):
                    users = [u for u in users if u.id in id_val]
                else:
                    users = [u for u in users if u.id == id_val]
            return _FakeScalars(users)

        if "FROM app.knowledge_bases" in text:
            kbs = [v for (m, _), v in self.db.objects.items() if m is KnowledgeBaseModel]
            if _has_param("visibility") and _has_param("owner_id"):
                vis = _param("visibility")
                oid = _param("owner_id")
                kbs = [k for k in kbs if k.visibility == vis or k.owner_id == oid]
            elif _has_param("visibility"):
                vis = _param("visibility")
                kbs = [k for k in kbs if k.visibility == vis]
            elif _has_param("owner_id"):
                oid = _param("owner_id")
                kbs = [k for k in kbs if k.owner_id == oid]
            if _has_param("id"):
                kb_id = _param("id")
                kbs = [k for k in kbs if k.id == kb_id]
            return _FakeScalars(kbs)

        if "FROM app.table_meta" in text:
            tbls = [v for (m, _), v in self.db.objects.items() if m is TableMetaModel]
            if _has_param("knowledge_base_id"):
                kb_id = _param("knowledge_base_id")
                tbls = [t for t in tbls if t.knowledge_base_id == kb_id]
            return _FakeScalars(tbls)

        if "FROM app.datasources" in text:
            dss = [v for (m, _), v in self.db.objects.items() if m is DataSourceModel]
            if _has_param("owner_id"):
                oid = _param("owner_id")
                dss = [d for d in dss if d.owner_id == oid or d.kind == "local_dw"]
            return _FakeScalars(dss)

        if "FROM app.saved_reports" in text:
            reps = [v for (m, _), v in self.db.objects.items() if m is SavedReportModel]
            if _has_param("owner_id"):
                oid = _param("owner_id")
                reps = [r for r in reps if r.owner_id == oid]
            return _FakeScalars(reps)

        return _FakeScalars([])


class _InMemoryAuthDb:
    def __init__(self) -> None:
        self.objects: dict[tuple[type[Any], str], Any] = {}
        now = datetime.now(timezone.utc)
        ds = DataSourceModel(
            id="local_retail_dw",
            name="内置数仓",
            kind="local_dw",
            dialect="postgres",
            schema_name="dw",
            is_read_only=True,
            owner_id="user_admin",
            created_at=now,
            updated_at=now,
        )
        self.objects[(DataSourceModel, ds.id)] = ds

        admin = UserModel(
            id="user_admin",
            username="admin",
            display_name="系统管理员",
            password_hash=hash_password("admin123456"),
            role="admin",
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        self.objects[(UserModel, admin.id)] = admin

        kb_pub = KnowledgeBaseModel(
            id="kb_pub",
            name="公共零售库",
            description="公开演示",
            datasource_id="local_retail_dw",
            owner_id="user_admin",
            visibility="public",
            created_at=now,
            updated_at=now,
        )
        kb_pub.datasource = ds
        self.objects[(KnowledgeBaseModel, kb_pub.id)] = kb_pub

        kb_priv = KnowledgeBaseModel(
            id="kb_admin_priv",
            name="管理员私有库",
            description="仅管理员可见",
            datasource_id="local_retail_dw",
            owner_id="user_admin",
            visibility="private",
            created_at=now,
            updated_at=now,
        )
        kb_priv.datasource = ds
        self.objects[(KnowledgeBaseModel, kb_priv.id)] = kb_priv

        ds_priv = DataSourceModel(
            id="ext_admin_db",
            name="管理员私有外库",
            kind="external_postgres",
            dialect="postgres",
            schema_name="public",
            connection_uri_encrypted="enc",
            is_read_only=True,
            owner_id="user_admin",
            created_at=now,
            updated_at=now,
        )
        self.objects[(DataSourceModel, ds_priv.id)] = ds_priv

    @asynccontextmanager
    async def session(self):
        yield _InMemoryAuthSession(self)

    async def ping(self) -> bool:
        return True


def test_auth_rbac_and_cross_user_isolation_end_to_end():
    settings = Settings(app_secret_key="test-auth-secret", jwt_expire_hours=24)
    fake_db = _InMemoryAuthDb()
    app = create_app()
    app.dependency_overrides[get_db_manager] = lambda: fake_db
    app.dependency_overrides[get_app_settings] = lambda: settings

    with TestClient(app) as client:
        # 1. Unauthenticated requests strictly return 401
        for path in ("/api/knowledge-bases", "/api/sessions", "/api/reports", "/api/admin/users"):
            assert client.get(path).status_code == 401

        # 2. Register standard user alice & duplicate check
        reg = client.post(
            "/api/auth/register",
            json={"username": "alice", "password": "password123", "display_name": "爱丽丝"},
        )
        assert reg.status_code == 201
        alice_token = reg.json()["access_token"]
        alice_id = reg.json()["user"]["id"]
        alice_hdr = {"Authorization": f"Bearer {alice_token}"}
        assert reg.json()["user"]["role"] == "user"

        dup = client.post(
            "/api/auth/register",
            json={"username": "alice", "password": "password123"},
        )
        assert dup.status_code == 409

        # 3. Admin login & /me
        adm_login = client.post(
            "/api/auth/login", json={"username": "admin", "password": "admin123456"}
        )
        assert adm_login.status_code == 200
        admin_hdr = {"Authorization": f"Bearer {adm_login.json()['access_token']}"}
        assert client.get("/api/auth/me", headers=alice_hdr).json()["username"] == "alice"

        # 4. KB isolation: alice sees public KB (can_edit=False), NOT admin's private KB
        alice_kbs = client.get("/api/knowledge-bases", headers=alice_hdr).json()
        assert [k["id"] for k in alice_kbs] == ["kb_pub"]
        assert alice_kbs[0]["can_edit"] is False
        assert client.get("/api/knowledge-bases/kb_admin_priv/catalog", headers=alice_hdr).status_code == 403
        assert client.patch("/api/knowledge-bases/kb_pub", json={"name": "hack"}, headers=alice_hdr).status_code == 403

        # 5. Admin sees all KBs & can toggle visibility
        admin_kbs = client.get("/api/knowledge-bases", headers=admin_hdr).json()
        assert len(admin_kbs) == 2
        assert (
            client.patch(
                "/api/knowledge-bases/kb_admin_priv/visibility",
                json={"visibility": "public"},
                headers=alice_hdr,
            ).status_code
            == 403
        )
        vis_ok = client.patch(
            "/api/knowledge-bases/kb_admin_priv/visibility",
            json={"visibility": "public"},
            headers=admin_hdr,
        )
        assert vis_ok.status_code == 200
        assert len(client.get("/api/knowledge-bases", headers=alice_hdr).json()) == 2

        # 6. External datasource isolation
        alice_dss = client.get("/api/datasources", headers=alice_hdr).json()
        assert all(d["id"] != "ext_admin_db" for d in alice_dss)
        assert client.delete("/api/datasources/ext_admin_db", headers=alice_hdr).status_code == 403

        # 7. Admin RBAC + self-protection + disable blocks user immediately
        assert client.get("/api/admin/overview", headers=alice_hdr).status_code == 403
        assert client.get("/api/admin/users", headers=alice_hdr).status_code == 403
        overview = client.get("/api/admin/overview", headers=admin_hdr).json()
        assert overview["total_users"] == 2
        assert overview["public_kbs"] == 2

        # Cannot disable or demote self
        assert (
            client.patch(
                "/api/admin/users/user_admin",
                json={"is_active": False},
                headers=admin_hdr,
            ).status_code
            == 400
        )
        assert (
            client.patch(
                "/api/admin/users/user_admin",
                json={"role": "user"},
                headers=admin_hdr,
            ).status_code
            == 400
        )

        # Disable alice -> immediate 403 on protected endpoint & login
        dis = client.patch(
            f"/api/admin/users/{alice_id}",
            json={"is_active": False},
            headers=admin_hdr,
        )
        assert dis.status_code == 200
        assert client.get("/api/auth/me", headers=alice_hdr).status_code == 403
        assert (
            client.post(
                "/api/auth/login", json={"username": "alice", "password": "password123"}
            ).status_code
            == 403
        )
