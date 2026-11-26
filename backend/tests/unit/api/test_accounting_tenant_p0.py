"""P0 tenant isolation tests for accounting/ledger/document routes.

DB-free: the database is replaced with fakes, so these tests prove the *control
flow* (who is allowed in, which company is used, when nothing is written) and
never touch PostgreSQL. They do not replace integration tests against a real DB.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.api import tenant_accounting as ta
from backend.api.dependencies import TenantContext, get_active_tenant_context, get_current_user_or_403
from backend.api.tenant_accounting import (
    AccountingTenant,
    get_accounting_tenant,
    reject_foreign_company,
)

TENANT_A = uuid.uuid4()
COMPANY_A = str(uuid.uuid4())
USER = uuid.uuid4()


# ── fakes ────────────────────────────────────────────────────────────────


class _FakeConn:
    def __init__(self, value):
        self._value = value
        self.executed: list = []

    async def fetchval(self, *args, **kwargs):
        return self._value

    async def fetch(self, *args, **kwargs):
        return []

    async def execute(self, *args, **kwargs):
        self.executed.append((args, kwargs))

    async def fetchrow(self, *args, **kwargs):
        return None


class _FakePool:
    def __init__(self, value=None):
        self._value = value
        self.conn = _FakeConn(value)

    def acquire(self):
        conn = self.conn

        class _Ctx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False

        return _Ctx()


def _tenant(company_id: str = COMPANY_A) -> AccountingTenant:
    return AccountingTenant(
        user_id=str(USER),
        organization_id=TENANT_A,
        company_id=company_id,
        role_code="admin",
        membership_id=uuid.uuid4(),
    )


@pytest.fixture
def ledger_app(monkeypatch):
    from backend.accounting.ledger.api.routes import router as ledger_router
    import backend.accounting.ledger.api.routes as ledger_routes

    app = FastAPI()
    app.include_router(ledger_router)
    app.dependency_overrides[get_accounting_tenant] = lambda: _tenant()

    state = {"engine": None}

    class _SpyEngine:
        def __init__(self):
            self.seeded = False
            self.evaluate_args = None
            state["engine"] = self

        async def seed_chart(self):
            self.seeded = True

        async def evaluate(self, decision_id, rules_version, company_id):
            self.evaluate_args = (decision_id, rules_version, company_id)
            return SimpleNamespace(
                batch_id="b", entry_id="e", posting_hash="h",
                lines=[], total_debit=0, total_credit=0,
            )

    monkeypatch.setattr(ledger_routes, "PostingEngine", _SpyEngine)
    return app, ledger_routes, state


# ── dependency unit tests ────────────────────────────────────────────────


class TestAccountingTenantResolution:
    @pytest.mark.asyncio
    async def test_unmapped_organization_fails_closed(self, monkeypatch):
        async def _no_mappings(_org):
            return []

        monkeypatch.setattr(ta, "resolve_accounting_companies", _no_mappings)
        with pytest.raises(HTTPException) as exc:
            await ta.get_accounting_tenant(
                TenantContext(user_id=USER, organization_id=TENANT_A,
                              role_code="admin", membership_id=uuid.uuid4())
            )
        assert exc.value.status_code == 403
        assert exc.value.detail == "ACCOUNTING_TENANT_UNMAPPED"

    @pytest.mark.asyncio
    async def test_mapped_organization_returns_company(self, monkeypatch):
        async def _mappings(_org):
            return [(COMPANY_A, False)]

        monkeypatch.setattr(ta, "resolve_accounting_companies", _mappings)
        tenant = await ta.get_accounting_tenant(
            TenantContext(user_id=USER, organization_id=TENANT_A,
                          role_code="admin", membership_id=uuid.uuid4())
        )
        assert tenant.company_id == COMPANY_A
        assert str(tenant.organization_id) == str(TENANT_A)

    @pytest.mark.asyncio
    async def test_multiple_companies_with_default(self, monkeypatch):
        async def _mappings(_org):
            return [(str(uuid.uuid4()), False), (COMPANY_A, True)]

        monkeypatch.setattr(ta, "resolve_accounting_companies", _mappings)
        tenant = await ta.get_accounting_tenant(
            TenantContext(user_id=USER, organization_id=TENANT_A,
                          role_code="admin", membership_id=uuid.uuid4())
        )
        assert tenant.company_id == COMPANY_A

    @pytest.mark.asyncio
    async def test_multiple_companies_without_default_requires_context(self, monkeypatch):
        async def _mappings(_org):
            return [(str(uuid.uuid4()), False), (str(uuid.uuid4()), False)]

        monkeypatch.setattr(ta, "resolve_accounting_companies", _mappings)
        with pytest.raises(HTTPException) as exc:
            await ta.get_accounting_tenant(
                TenantContext(user_id=USER, organization_id=TENANT_A,
                              role_code="admin", membership_id=uuid.uuid4())
            )
        assert exc.value.status_code == 400
        assert exc.value.detail == "COMPANY_CONTEXT_REQUIRED"

    @pytest.mark.asyncio
    async def test_explicit_company_hint_valid(self, monkeypatch):
        async def _mappings(_org):
            return [(COMPANY_A, False)]

        monkeypatch.setattr(ta, "resolve_accounting_companies", _mappings)
        tenant = await ta.get_accounting_tenant(
            TenantContext(user_id=USER, organization_id=TENANT_A,
                          role_code="admin", membership_id=uuid.uuid4()),
            company_hint=COMPANY_A,
        )
        assert tenant.company_id == COMPANY_A

    @pytest.mark.asyncio
    async def test_explicit_company_hint_invalid(self, monkeypatch):
        async def _mappings(_org):
            return [(COMPANY_A, False)]

        monkeypatch.setattr(ta, "resolve_accounting_companies", _mappings)
        with pytest.raises(HTTPException) as exc:
            await ta.get_accounting_tenant(
                TenantContext(user_id=USER, organization_id=TENANT_A,
                              role_code="admin", membership_id=uuid.uuid4()),
                company_hint=str(uuid.uuid4()),
            )
        assert exc.value.status_code == 403
        assert exc.value.detail == "TENANT_COMPANY_MISMATCH"

    def test_client_company_may_not_widen_scope(self):
        reject_foreign_company(None, COMPANY_A)
        reject_foreign_company("", COMPANY_A)
        reject_foreign_company(COMPANY_A, COMPANY_A)
        with pytest.raises(HTTPException) as exc:
            reject_foreign_company(str(uuid.uuid4()), COMPANY_A)
        assert exc.value.status_code == 403
        assert exc.value.detail == "TENANT_COMPANY_MISMATCH"


# ── HTTP-level: authentication gate ──────────────────────────────────────


def test_ledger_route_requires_authentication():
    """No overrides at all: the real dependency chain must reject before any DB call."""
    from backend.accounting.ledger.api.routes import router as ledger_router

    app = FastAPI()
    app.include_router(ledger_router)
    client = TestClient(app)
    resp = client.post("/ledger/post", json={"decision_id": "d1", "company_id": COMPANY_A})
    assert resp.status_code == 403


def test_upload_requires_authentication():
    from backend.api.routes.uploads import router as upload_router

    app = FastAPI()
    app.include_router(upload_router)
    client = TestClient(app)
    resp = client.post("/upload/document", files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")})
    assert resp.status_code == 403


# ── HTTP-level: ledger posting ownership ─────────────────────────────────


def test_foreign_decision_is_not_posted(ledger_app, monkeypatch):
    app, routes, state = ledger_app

    async def _pool():
        return _FakePool(value=None)  # ownership SELECT returns nothing

    monkeypatch.setattr(routes, "get_pool", _pool)
    client = TestClient(app)
    resp = client.post("/ledger/post", json={"decision_id": "foreign", "company_id": COMPANY_A})
    assert resp.status_code == 404
    assert state["engine"] is None, "PostingEngine must not run for a foreign decision"


def test_foreign_company_in_body_is_rejected(ledger_app, monkeypatch):
    app, routes, state = ledger_app

    async def _pool():
        return _FakePool(value=1)

    monkeypatch.setattr(routes, "get_pool", _pool)
    client = TestClient(app)
    resp = client.post(
        "/ledger/post",
        json={"decision_id": "d1", "company_id": str(uuid.uuid4())},
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == "TENANT_COMPANY_MISMATCH"
    assert state["engine"] is None


def test_own_decision_posts_with_tenant_company(ledger_app, monkeypatch):
    app, routes, state = ledger_app

    async def _pool():
        return _FakePool(value=1)

    monkeypatch.setattr(routes, "get_pool", _pool)
    client = TestClient(app)
    resp = client.post("/ledger/post", json={"decision_id": "d1"})
    assert resp.status_code == 200
    engine = state["engine"]
    assert engine is not None and engine.seeded
    assert engine.evaluate_args[2] == COMPANY_A, "posting must use the tenant company"


# ── static guards (no DB) ────────────────────────────────────────────────


def test_upload_has_no_first_active_company_fallback():
    from pathlib import Path

    src = Path("backend/api/routes/uploads.py").read_text(encoding="utf-8")
    assert "is_active = true ORDER BY name LIMIT 1" not in src
    assert "00000000-0000-0000-0000-000000000000" not in src


def test_every_accounting_router_requires_tenant():
    from pathlib import Path

    files = [
        "backend/accounting/api/routes.py",
        "backend/accounting/ledger/api/routes.py",
        "backend/accounting/report/routes.py",
        "backend/accounting/reconciliation/routes.py",
        "backend/accounting/tax/api/routes.py",
    ]
    for f in files:
        src = Path(f).read_text(encoding="utf-8")
        assert "dependencies=[Depends(get_accounting_tenant)]" in src, f
