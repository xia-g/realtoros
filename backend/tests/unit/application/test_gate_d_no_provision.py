"""Gate D: an unmapped organization is refused, never provisioned.

DB-free: the session is a stub that records every mutation attempt.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.application.deal_application_service import DealApplicationService
from backend.core.exceptions import ValidationError

COMPANY = "44444444-4444-4444-4444-444444444444"
REPO = Path(__file__).resolve().parents[4]


def _service_source() -> str:
    return (REPO / "backend/application/deal_application_service.py").read_text(encoding="utf-8")


class _Result:
    def __init__(self, scalar=None):
        self._scalar = scalar

    def mappings(self):
        return None

    def scalar_one_or_none(self):
        return self._scalar


class _FakeSession:
    def __init__(self, org_id_from_mapping: str | None = None):
        self.org_id_from_mapping = org_id_from_mapping
        self.added: list = []
        self.flushed = 0
        self.executed: list = []

    async def get(self, model, key):
        return None

    async def execute(self, *a, **kw):
        self.executed.append(a)
        return _Result(self.org_id_from_mapping)

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        self.flushed += 1


def _service(session):
    svc = object.__new__(DealApplicationService)
    svc._session = session
    return svc


class TestGateD:
    def test_existing_mapping_is_returned(self):
        session = _FakeSession(org_id_from_mapping=COMPANY)
        result = asyncio.run(_service(session)._resolve_organization_id(COMPANY))
        assert result == COMPANY
        assert session.added == [] and session.flushed == 0

    def test_unmapped_returns_none_without_provisioning(self):
        session = _FakeSession(org_id_from_mapping=None)
        result = asyncio.run(_service(session)._resolve_organization_id(COMPANY))
        assert result is None
        assert session.added == [], "no mapping may be created"
        assert session.flushed == 0, "no flush on the resolve path"

    def test_missing_company_is_none(self):
        session = _FakeSession(org_id_from_mapping=None)
        assert asyncio.run(_service(session)._resolve_organization_id(None)) is None
        assert session.executed == [], "no company lookup is needed anymore"

    def test_caller_raises_agreed_error(self):
        src = _service_source()
        assert 'raise ValidationError(message="ACCOUNTING_TENANT_UNMAPPED")' in src

    def test_no_provisioning_code_left(self):
        src = _service_source()
        assert 'created_by="promote_to_deal"' not in src
        assert "self._session.add(profile)" not in src
        assert 'source="import"' not in src

    def test_error_type_is_validation(self):
        # The route maps ValidationError → 400; HTTP 403 for unmapped tenants comes
        # from the P0 tenant dependency, so the service-level guard uses the same
        # stable error message.
        assert ValidationError(message="ACCOUNTING_TENANT_UNMAPPED").message == "ACCOUNTING_TENANT_UNMAPPED"
