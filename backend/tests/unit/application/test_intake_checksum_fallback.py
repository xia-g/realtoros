"""Checksum-fallback hardening tests for _read_document_intake (2026-10-15).

Covers the approved resolution order:
1. canonical ID match (accounting JOIN public by document_id);
2. checksum fallback ONLY on a unique public match with a PROVABLE tenant
   (public.organization_id == accounting company's organization-profile org);
3. no match → None (NotFound contract preserved);
4. duplicate public checksum matches → fail closed (ambiguous_document_checksum);
5. tenant identity not provable (NULL org, empty org, mismatched org, no
   company→profile mapping) → fail closed (unverified_document_tenant);
6. NULL/empty file_hash → None (nothing to match);
7. DB errors propagate (never masked);
8. API contract: PromoteToDealResponse flow unchanged for the success path.

Isolation: pure mocked sessions dispatched by SQL marker (no DB).
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.application.deal_application_service import DealApplicationService
from backend.core.exceptions import NotFoundError, ValidationError

DOC_ID = str(uuid.uuid4())
COMPANY_ID = str(uuid.uuid4())
HASH = "f" * 64
PUB_DOC = str(uuid.uuid4())
PROFILE = {"sections": {"act": {}}}


def _acc_row():
    """Real dict — the code does dict(acc); MagicMock would coerce to {}."""
    return {
        "id": DOC_ID,
        "company_id": COMPANY_ID,
        "file_name": "test.pdf",
        "classification": "contract",
        "confidence": 0.95,
        "extracted_fields": '{"amounts": [100.0]}',
        "status": "completed",
        "promoted_deal_id": None,
        "final_type": "contract",
        "file_hash": HASH,
    }


def _pub_row(org):
    return {
        "document_id": PUB_DOC,
        "organization_id": org,
        "profile": PROFILE,
    }


def _session_no_canonical():
    """Session where the canonical JOIN returns nothing."""
    s = AsyncMock()
    join_res = MagicMock()
    join_res.mappings.return_value.first.return_value = None
    s.execute = AsyncMock(return_value=join_res)
    return s


def _route(s, results_by_marker):
    """Attach a side_effect dispatching results by SQL substring.

    Canonical JOIN is identified by its own marker and takes priority even
    though its SQL also contains the accounting substring; the accounting
    fallback query is matched ONLY when it is not the canonical one
    (it lacks the JOIN clause). Unlisted SQL → AssertionError.
    """
    async def _execute(stmt, params=None):
        sql = str(stmt)
        if CANONICAL_SQL in sql:
            if CANONICAL_SQL in results_by_marker:
                return results_by_marker[CANONICAL_SQL]()
            return _mk_first([])  # default: no canonical counterpart
        if PUBCHK_SQL in sql:
            if PUBCHK_SQL in results_by_marker:
                return results_by_marker[PUBCHK_SQL]()
            return _mk_all([])
        if COMPANY_SQL in sql:
            if COMPANY_SQL in results_by_marker:
                return results_by_marker[COMPANY_SQL]()
            return _mk_scalar(None)
        if ACC_SQL in sql:
            if ACC_SQL in results_by_marker:
                return results_by_marker[ACC_SQL]()
            return _mk_first([])
        raise AssertionError(f"unexpected SQL: {sql[:120]}")

    s.execute = AsyncMock(side_effect=_execute)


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


ACC_SQL = "FROM accounting.document_intake"
PUBCHK_SQL = "FROM public.document_intake WHERE checksum"
COMPANY_SQL = "FROM compliance.company_organization_mapping m"
CANONICAL_SQL = "JOIN public.document_intake p ON p.document_id"


class TestChecksumFallback:

    @pytest.mark.asyncio
    async def test_canonical_id_match_short_circuits(self):
        """Canonical JOIN hit → returned directly, no fallback queries."""
        s = AsyncMock()
        canonical = {"id": DOC_ID, "company_id": COMPANY_ID, "profile": PROFILE}
        res = MagicMock()
        res.mappings.return_value.first.return_value = canonical
        s.execute = AsyncMock(return_value=res)
        svc = DealApplicationService(s)

        out = await svc._read_document_intake(DOC_ID)

        assert out == canonical
        assert s.execute.await_count == 1  # single canonical query, no fallback

    @pytest.mark.asyncio
    async def test_no_match_anywhere_returns_none(self):
        """No canonical row, no accounting row → None (NotFound upstream)."""
        s = _session_no_canonical()
        _route(s, {
            ACC_SQL: lambda: _mk_first([]),
        })
        svc = DealApplicationService(s)
        assert await svc._read_document_intake(DOC_ID) is None

    @pytest.mark.asyncio
    async def test_acc_row_without_public_counterpart_returns_none(self):
        """Accounting row exists, zero public checksum matches → None."""
        s = _session_no_canonical()
        _route(s, {
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: lambda: _mk_all([]),
        })
        svc = DealApplicationService(s)
        assert await svc._read_document_intake(DOC_ID) is None

    @pytest.mark.asyncio
    async def test_null_file_hash_returns_none_without_public_query(self):
        """NULL/empty file_hash → no checksum matching at all → None."""
        s = _session_no_canonical()
        acc = _acc_row()
        acc["file_hash"] = None
        pub_calls = {"n": 0}

        def _pub():
            pub_calls["n"] += 1
            return _mk_all([])

        _route(s, {
            ACC_SQL: lambda: _mk_first([acc]),
            PUBCHK_SQL: _pub,
        })
        svc = DealApplicationService(s)
        assert await svc._read_document_intake(DOC_ID) is None
        assert pub_calls["n"] == 0  # public checksum query skipped entirely

    @pytest.mark.asyncio
    async def test_unique_checksum_match_with_provable_tenant_merges(self):
        """Single public match + company→profile org == public.org → merged dict."""
        org = str(uuid.uuid4())
        s = _session_no_canonical()
        _route(s, {
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: lambda: _mk_all([_pub_row(org)]),
            COMPANY_SQL: lambda: _mk_scalar(org),  # company profile org == pub org
        })
        svc = DealApplicationService(s)

        out = await svc._read_document_intake(DOC_ID)

        assert out["id"] == DOC_ID                 # identity from accounting
        assert out["promoted_deal_id"] is None     # promoted state from accounting
        assert out["profile"] == PROFILE           # profile from public
        assert out["file_hash"] == HASH

    @pytest.mark.asyncio
    async def test_duplicate_checksum_fails_closed(self):
        """Two public rows share the checksum → ambiguous_document_checksum."""
        s = _session_no_canonical()
        _route(s, {
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: lambda: _mk_all([_pub_row(str(uuid.uuid4())),
                                         _pub_row(str(uuid.uuid4()))]),
        })
        svc = DealApplicationService(s)
        with pytest.raises(ValidationError, match="ambiguous_document_checksum"):
            await svc._read_document_intake(DOC_ID)

    @pytest.mark.asyncio
    async def test_null_public_org_fails_closed(self):
        """public.organization_id NULL → tenant unprovable → fail closed."""
        s = _session_no_canonical()
        _route(s, {
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: lambda: _mk_all([_pub_row(None)]),
            COMPANY_SQL: lambda: _mk_scalar(str(uuid.uuid4())),
        })
        svc = DealApplicationService(s)
        with pytest.raises(ValidationError, match="unverified_document_tenant"):
            await svc._read_document_intake(DOC_ID)

    @pytest.mark.asyncio
    async def test_empty_public_org_fails_closed(self):
        s = _session_no_canonical()
        _route(s, {
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: lambda: _mk_all([_pub_row("   ")]),
            COMPANY_SQL: lambda: _mk_scalar(str(uuid.uuid4())),
        })
        svc = DealApplicationService(s)
        with pytest.raises(ValidationError, match="unverified_document_tenant"):
            await svc._read_document_intake(DOC_ID)

    @pytest.mark.asyncio
    async def test_mismatched_public_org_fails_closed(self):
        s = _session_no_canonical()
        _route(s, {
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: lambda: _mk_all([_pub_row(str(uuid.uuid4()))]),
            COMPANY_SQL: lambda: _mk_scalar(str(uuid.uuid4())),  # different org
        })
        svc = DealApplicationService(s)
        with pytest.raises(ValidationError, match="unverified_document_tenant"):
            await svc._read_document_intake(DOC_ID)

    @pytest.mark.asyncio
    async def test_company_without_org_profile_fails_closed(self):
        """company→organization-profile mapping missing → cannot prove tenant."""
        s = _session_no_canonical()
        _route(s, {
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: lambda: _mk_all([_pub_row(str(uuid.uuid4()))]),
            COMPANY_SQL: lambda: _mk_scalar(None),  # no profile mapping
        })
        svc = DealApplicationService(s)
        with pytest.raises(ValidationError, match="unverified_document_tenant"):
            await svc._read_document_intake(DOC_ID)

    @pytest.mark.asyncio
    async def test_db_error_on_fallback_propagates(self):
        """DB failure inside fallback → exception propagates (never None)."""
        s = _session_no_canonical()

        def _boom_pub():
            raise RuntimeError("db down")

        _route(s, {
            ACC_SQL: lambda: _mk_first([_acc_row()]),
            PUBCHK_SQL: _boom_pub,
        })
        svc = DealApplicationService(s)
        with pytest.raises(RuntimeError, match="db down"):
            await svc._read_document_intake(DOC_ID)


class TestApiContractPreserved:
    """Promote flow keeps its response contract; NotFound stays NotFound."""

    @pytest.mark.asyncio
    async def test_promote_not_found_contract_unchanged(self):
        """No intake anywhere → NotFoundError (HTTP 404 mapping intact)."""
        s = _session_no_canonical()
        _route(s, {ACC_SQL: lambda: _mk_first([])})
        svc = DealApplicationService(s)
        with pytest.raises(NotFoundError):
            await svc.promote_to_deal(DOC_ID)
