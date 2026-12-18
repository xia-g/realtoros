"""HTTP contract tests for GET /reports/tax-summary (ADR-060 rev.2).

DB-free: the session and TaxProjection are fakes. Proves the route contract:
period validation, tenant scoping, response shape and the pending count query.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.dependencies import TenantContext, get_active_tenant_context
from backend.api.deals import get_bound_deal_session
from backend.api.routes.tax_projection import router as tax_projection_router

TENANT_ID = uuid.uuid4()
USER_ID = uuid.uuid4()


class _Result:
    def __init__(self, scalar_value=0):
        self._scalar = scalar_value

    def scalar(self):
        return self._scalar


class _FakeSession:
    def __init__(self, pending=0):
        self.pending = pending
        self.executed: list = []

    async def execute(self, stmt, params=None):
        self.executed.append((str(stmt), params))
        if "pending_confirmation" in str(stmt):
            return _Result(self.pending)
        raise AssertionError("unexpected query: TaxProjection must own summary SQL")


class _FakeProjection:
    calls: list = []

    def __init__(self, session):
        self._session = session

    async def tax_summary(self, tenant_id, *, date_from, date_to):
        _FakeProjection.calls.append(
            {"tenant_id": tenant_id, "date_from": date_from, "date_to": date_to}
        )
        return {
            "income": Decimal("100000.00"),
            "refunds": Decimal("10000.00"),
            "expense": Decimal("20000.00"),
            "usn_tax_base": Decimal("70000.00"),
            "excluded": Decimal("5000.00"),
        }


def _tenant(tenant_id=TENANT_ID) -> TenantContext:
    return TenantContext(
        user_id=USER_ID,
        organization_id=uuid.uuid4(),
        role_code="admin",
        membership_id=uuid.uuid4(),
        tenant_id=tenant_id,
    )


@pytest.fixture
def client(monkeypatch):
    import backend.api.routes.tax_projection as route

    _FakeProjection.calls = []
    monkeypatch.setattr(route, "TaxProjection", _FakeProjection)
    session = _FakeSession(pending=3)

    app = FastAPI()
    app.include_router(tax_projection_router)
    app.dependency_overrides[get_bound_deal_session] = lambda: session
    app.dependency_overrides[get_active_tenant_context] = lambda: _tenant()
    return TestClient(app), session


def test_tax_summary_returns_projection_and_pending_count(client):
    http, session = client
    resp = http.get(
        "/reports/tax-summary",
        params={"date_from": "2026-01-01", "date_to": "2026-03-31"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body == {
        "date_from": "2026-01-01",
        "date_to": "2026-03-31",
        "income": "100000.00",
        "refunds": "10000.00",
        "expense": "20000.00",
        "usn_tax_base": "70000.00",
        "excluded": "5000.00",
        "pending_confirmation_count": 3,
    }
    assert _FakeProjection.calls == [
        {
            "tenant_id": TENANT_ID,
            "date_from": date(2026, 1, 1),
            "date_to": date(2026, 3, 31),
        }
    ]
    assert len(session.executed) == 1
    assert session.executed[0][1]["tenant_id"] == str(TENANT_ID)


def test_tax_summary_rejects_reversed_period(client):
    http, session = client
    resp = http.get(
        "/reports/tax-summary",
        params={"date_from": "2026-03-31", "date_to": "2026-01-01"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "DATE_TO_BEFORE_DATE_FROM"
    assert _FakeProjection.calls == []
    assert session.executed == []


def test_tax_summary_requires_date_range(client):
    http, _ = client
    resp = http.get("/reports/tax-summary")
    assert resp.status_code == 422


def test_tax_summary_requires_tenant_claim(monkeypatch):
    import backend.api.routes.tax_projection as route

    monkeypatch.setattr(route, "TaxProjection", _FakeProjection)
    session = _FakeSession()
    app = FastAPI()
    app.include_router(tax_projection_router)
    app.dependency_overrides[get_bound_deal_session] = lambda: session
    app.dependency_overrides[get_active_tenant_context] = lambda: _tenant(tenant_id=None)
    http = TestClient(app)

    resp = http.get(
        "/reports/tax-summary",
        params={"date_from": "2026-01-01", "date_to": "2026-03-31"},
    )
    assert resp.status_code == 403
    assert _FakeProjection.calls == []
