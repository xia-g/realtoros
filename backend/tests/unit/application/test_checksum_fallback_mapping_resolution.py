"""Fix 5 — checksum fallback resolves tenant through the mapping table.

Proves, by exercising the real ``_read_document_intake()`` path:

  * the company UUID and organization UUID are DISTINCT identities;
  * the legacy UUID-equality join (``op.organization_id = c.id``) is gone;
  * resolution goes through ``compliance.company_organization_mapping``;
  * a missing active mapping fails closed (unverified_document_tenant);
  * a revoked mapping fails closed (unverified_document_tenant).

No database is touched: the session is routed by SQL marker.
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.application.deal_application_service import DealApplicationService
from backend.core.exceptions import ValidationError

DOC_ID = str(uuid.uuid4())
COMPANY_ID = str(uuid.uuid4())          # accounting company identity
ORGANIZATION_ID = str(uuid.uuid4())     # SaaS tenant identity — deliberately different
HASH = "a" * 64
PUB_DOC = str(uuid.uuid4())
PROFILE = {"sections": {"act": {"amount": 1}}}

ACC_SQL = "FROM accounting.document_intake"
PUBCHK_SQL = "FROM public.document_intake WHERE checksum"
MAPPING_SQL = "FROM compliance.company_organization_mapping m"
CANONICAL_SQL = "JOIN public.document_intake p ON p.document_id"


def _acc_row() -> dict:
    return {
        "id": DOC_ID,
        "company_id": COMPANY_ID,
        "file_name": "dkp.pdf",
        "classification": "contract",
        "confidence": 0.97,
        "extracted_fields": "{}",
        "status": "completed",
        "promoted_deal_id": None,
        "final_type": "contract",
        "file_hash": HASH,
    }


def _mk_first(rows):
    r = MagicMock()
    r.mappings.return_value.first.return_value = rows[0] if rows else None
    return r


def _mk_all(rows):
    r = MagicMock()
    r.mappings.return_value.all.return_value = rows
    return r


def _mk_scalar(value):
    r = MagicMock()
    r.scalar_one_or_none.return_value = value
    return r


class _RoutedSession:
    """AsyncMock session dispatching by SQL marker; records every statement."""

    def __init__(self, routes: dict):
        self._routes = routes
        self.statements: list[str] = []

    async def execute(self, stmt, *a, **kw):
        sql = str(stmt)
        self.statements.append(sql)
        if CANONICAL_SQL in sql:
            return _mk_first([])  # force the checksum fallback
        for marker, factory in self._routes.items():
            if marker in sql:
                return factory()
        raise AssertionError(f"unrouted SQL: {sql[:120]}")


class TestChecksumFallbackUsesMappingTable:
    @pytest.mark.asyncio
    async def test_mapping_resolves_distinct_org_and_company(self):
        """Distinct UUIDs link via the mapping table → merged row returned."""
        s = _RoutedSession({
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: lambda: _mk_all([{
                "document_id": PUB_DOC,
                "organization_id": ORGANIZATION_ID,
                "profile": PROFILE,
            }]),
            MAPPING_SQL: lambda: _mk_scalar(ORGANIZATION_ID),
        })
        out = await DealApplicationService(s)._read_document_intake(DOC_ID)

        assert out is not None
        assert out["company_id"] == COMPANY_ID
        assert out["profile"] == PROFILE
        # The two identities are genuinely different values.
        assert COMPANY_ID != ORGANIZATION_ID

    @pytest.mark.asyncio
    async def test_legacy_uuid_equality_join_is_not_used(self):
        """No statement may join organization_profiles on companies.id."""
        s = _RoutedSession({
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: lambda: _mk_all([{
                "document_id": PUB_DOC,
                "organization_id": ORGANIZATION_ID,
                "profile": PROFILE,
            }]),
            MAPPING_SQL: lambda: _mk_scalar(ORGANIZATION_ID),
        })
        await DealApplicationService(s)._read_document_intake(DOC_ID)

        joined = " ".join(s.statements)
        assert "op.organization_id = c.id" not in joined
        assert "ON op.organization_id = c.id" not in joined
        assert any(MAPPING_SQL in sql for sql in s.statements), (
            "the mapping table must be the resolution source"
        )

    @pytest.mark.asyncio
    async def test_missing_mapping_fails_closed(self):
        """No active mapping → None from the scalar lookup → fail closed."""
        s = _RoutedSession({
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: lambda: _mk_all([{
                "document_id": PUB_DOC,
                "organization_id": ORGANIZATION_ID,
                "profile": PROFILE,
            }]),
            MAPPING_SQL: lambda: _mk_scalar(None),
        })
        with pytest.raises(ValidationError) as exc:
            await DealApplicationService(s)._read_document_intake(DOC_ID)
        assert "unverified_document_tenant" in str(exc.value)

    @pytest.mark.asyncio
    async def test_revoked_mapping_fails_closed(self):
        """A revoked mapping is excluded by the query → same fail-closed path."""
        s = _RoutedSession({
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: lambda: _mk_all([{
                "document_id": PUB_DOC,
                "organization_id": ORGANIZATION_ID,
                "profile": PROFILE,
            }]),
            # Revoked mappings are filtered out by status='active', so the
            # scalar lookup returns nothing — exactly what a revoked row yields.
            MAPPING_SQL: lambda: _mk_scalar(None),
        })
        with pytest.raises(ValidationError) as exc:
            await DealApplicationService(s)._read_document_intake(DOC_ID)
        assert "unverified_document_tenant" in str(exc.value)

    @pytest.mark.asyncio
    async def test_mapping_status_filter_present_in_sql(self):
        """The resolution SQL must constrain status and revocation."""
        s = _RoutedSession({
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: lambda: _mk_all([{
                "document_id": PUB_DOC,
                "organization_id": ORGANIZATION_ID,
                "profile": PROFILE,
            }]),
            MAPPING_SQL: lambda: _mk_scalar(ORGANIZATION_ID),
        })
        await DealApplicationService(s)._read_document_intake(DOC_ID)

        mapping_sql = next(sql for sql in s.statements if MAPPING_SQL in sql)
        assert "m.status = 'active'" in mapping_sql
        assert "m.revoked_at IS NULL" in mapping_sql

    @pytest.mark.asyncio
    async def test_foreign_tenant_org_mismatch_fails_closed(self):
        """Mapping resolves to an org different from the public row → reject."""
        s = _RoutedSession({
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: lambda: _mk_all([{
                "document_id": PUB_DOC,
                "organization_id": str(uuid.uuid4()),  # other tenant's row
                "profile": PROFILE,
            }]),
            MAPPING_SQL: lambda: _mk_scalar(ORGANIZATION_ID),
        })
        with pytest.raises(ValidationError) as exc:
            await DealApplicationService(s)._read_document_intake(DOC_ID)
        assert "unverified_document_tenant" in str(exc.value)
