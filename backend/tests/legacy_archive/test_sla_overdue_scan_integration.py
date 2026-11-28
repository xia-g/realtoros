"""ARCHIVED — written against the pre-canonical schema, not collected.

Kept for reference only: it targets ``deals.id``/``deals.status`` and an
unqualified ``deal_slas`` from before the canonical ``app`` schema
(``deal_id``/``deal_stage``, ``app.deal_slas`` with ``tenant_id`` and RLS).

Live coverage of the reader against PostgreSQL with RLS lives in
``backend/tests/integration/test_sla_scan_reader_postgres.py``.

Original docstring follows.

PostgreSQL integration tests for B5 / STG-08 SLA overdue scan stack.

Validates the real SQLAlchemy candidate reader, atomic CAS breach emitter,
transactional outbox atomicity, concurrency under PostgreSQL row-locking,
and tenant isolation without mocks.

Strict database safety requirements:
- Executes ONLY against a disposable test cluster (configured via B5_TEST_PG_DSN).
- Fail-closed guard: missing or non-compliant DSN skips or fails before connection.
- Multi-factor preflight establishes cluster isolation before any write.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import os
from typing import Any
from urllib.parse import urlparse
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.compliance.infrastructure.persistence.tables import OrganizationProfileTable
from backend.infrastructure.automation.adapters import SQLAlchemyDealGateway
from backend.infrastructure.automation.sla_scan import (
    SQLAlchemySLAOverdueCandidateReader,
    SLAServiceBreachEmitter,
    build_sla_overdue_scan_handler,
)
from backend.models.deal import Deal
from backend.models.deal_sla import DealSLA
from backend.models.property import Property
from backend.models.role import Role
from backend.models.user import User
from backend.services.automation.domain.execution import (
    ExecutionContext,
    ExecutionOutcomeStatus,
    ExecutionWork,
    WorkType,
)
from backend.services.automation.domain.primitives import IdempotencyKey
from backend.services.automation.ports import AuditEntry, Clock, UTCClock
from backend.services.automation.sla.scan import (
    AUDIT_SKIP_NO_ORG,
    SLAOverdueScanHandler,
    SLAScanCandidate,
    SLAScanCursor,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

TEST_DSN_ENV_VAR = "B5_TEST_PG_DSN"
EXPECTED_SYSID_ENV_VAR = "B5_TEST_EXPECTED_SYSTEM_IDENTIFIER"
ALLOWED_SCHEME = "postgresql+asyncpg"
ALLOWED_HOSTS = frozenset({"127.0.0.1"})
FORBIDDEN_PORTS = frozenset({5432})
FORBIDDEN_DATABASES = frozenset({"realtoros", "postgres", "template0", "template1", ""})
ALLOWED_DB_PREFIXES = ("b5_test_", "realtoros_test_")


class CollectingAuditWriter:
    """In-memory collector for audit events during handler integration tests."""

    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def write(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


# ---------------------------------------------------------------------------
# Database Safety & Preflight Verification
# ---------------------------------------------------------------------------


def _validate_dsn_static_allowlist(raw_dsn: str) -> None:
    """Fail-closed static validation of test DSN before any socket connection."""
    try:
        url = make_url(raw_dsn)
    except Exception as exc:
        pytest.fail(f"SAFETY VIOLATION: Malformed B5_TEST_PG_DSN: {type(exc).__name__}")

    safe_repr = url.render_as_string(hide_password=True)

    if url.drivername != ALLOWED_SCHEME:
        pytest.fail(
            f"SAFETY VIOLATION: Scheme '{url.drivername}' not allowed in {safe_repr}; "
            f"must be strictly '{ALLOWED_SCHEME}'."
        )

    if not url.host or url.host not in ALLOWED_HOSTS:
        pytest.fail(
            f"SAFETY VIOLATION: Host '{url.host}' not allowed in {safe_repr}; "
            f"must be strictly '127.0.0.1'."
        )

    if url.port is None:
        pytest.fail(
            f"SAFETY VIOLATION: Port must be explicitly specified in {safe_repr}; "
            "implicit default port 5432 is strictly prohibited."
        )

    if url.port in FORBIDDEN_PORTS:
        pytest.fail(
            f"SAFETY VIOLATION: Port {url.port} is forbidden in {safe_repr}; "
            "port 5432 is reserved for shared/production PostgreSQL."
        )

    db_name = (url.database or "").strip()
    if not db_name or db_name in FORBIDDEN_DATABASES:
        pytest.fail(
            f"SAFETY VIOLATION: Database '{db_name}' is forbidden in {safe_repr}."
        )

    if not any(db_name.startswith(p) for p in ALLOWED_DB_PREFIXES):
        pytest.fail(
            f"SAFETY VIOLATION: Database '{db_name}' must start with one of {ALLOWED_DB_PREFIXES}."
        )

    if url.query:
        pytest.fail(
            f"SAFETY VIOLATION: Query parameters forbidden in {safe_repr}: {list(url.query.keys())}"
        )


async def _verify_cluster_identity_preflight(engine: Any) -> None:
    """Positive cluster identity verification confirming target is the authorized disposable instance.

    Fails closed without executing any writes:
    - Requires B5_TEST_EXPECTED_SYSTEM_IDENTIFIER to be set with the provisioned disposable cluster ID.
    - Queries pg_control_system() and positively matches system_identifier.
    - Confirms connected database is an authorized test database.
    - Rejects any mismatch, query error, or missing configuration immediately before writes.
    """
    expected_cluster_id = (os.environ.get(EXPECTED_SYSID_ENV_VAR) or "").strip()
    if not expected_cluster_id:
        pytest.fail(
            f"SAFETY VIOLATION: Positive identity guard {EXPECTED_SYSID_ENV_VAR} is not set. "
            "A verified disposable cluster system_identifier must be provided before any integration test runs."
        )

    async with engine.connect() as conn:
        try:
            res = await conn.execute(text("SELECT system_identifier::text FROM pg_control_system()"))
            actual_cluster_id = (res.scalar_one_or_none() or "").strip()
        except Exception as exc:
            pytest.fail(
                f"SAFETY VIOLATION: Unable to query pg_control_system() on test target: "
                f"{type(exc).__name__}: {exc}. Aborting to prevent unverified writes."
            )

        if not actual_cluster_id:
            pytest.fail(
                "SAFETY VIOLATION: pg_control_system() returned empty system_identifier. Aborting."
            )

        if actual_cluster_id != expected_cluster_id:
            pytest.fail(
                f"SAFETY VIOLATION: Cluster system_identifier mismatch! "
                f"Expected disposable cluster '{expected_cluster_id}', but connected to '{actual_cluster_id}'. "
                "Aborting to protect unauthorized PostgreSQL instances."
            )

        # Positive database allowlist check
        res_db = await conn.execute(text("SELECT current_database()"))
        current_db = (res_db.scalar_one_or_none() or "").strip()
        if not any(current_db.startswith(p) for p in ALLOWED_DB_PREFIXES) or current_db in FORBIDDEN_DATABASES:
            pytest.fail(
                f"SAFETY VIOLATION: Connected to unauthorized database '{current_db}'."
            )

        # Concurrent activity check
        res_act = await conn.execute(
            text(
                """
                SELECT count(*)
                FROM pg_stat_activity
                WHERE datname = current_database()
                  AND pid != pg_backend_pid()
                """
            )
        )
        concurrent_clients = res_act.scalar_one_or_none() or 0
        if concurrent_clients > 0:
            pytest.fail(
                f"SAFETY VIOLATION: Detected {concurrent_clients} concurrent connection(s) on '{current_db}'; "
                "disposable test database must not have foreign activity."
            )


@pytest_asyncio.fixture(scope="session")
async def pg_engine():
    """Fail-closed engine fixture providing connection to verified disposable PG."""
    raw_dsn = os.environ.get(TEST_DSN_ENV_VAR)
    if not raw_dsn or not raw_dsn.strip():
        pytest.skip(
            f"{TEST_DSN_ENV_VAR} is not configured; skipping PostgreSQL integration tests."
        )

    _validate_dsn_static_allowlist(raw_dsn)

    engine = create_async_engine(raw_dsn, poolclass=NullPool)
    try:
        await _verify_cluster_identity_preflight(engine)
    except Exception as exc:
        await engine.dispose()
        if isinstance(exc, pytest.fail.Exception):
            raise
        pytest.fail(
            f"SAFETY VIOLATION: Preflight cluster identity check failed: {type(exc).__name__}: {exc}"
        )

    engine.info["cluster_identity_verified"] = True
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def session_factory(pg_engine):
    """Yields a sessionmaker bound to the verified disposable engine."""
    return async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture
async def db_session(session_factory):
    """Provides a transactional session with automatic closure."""
    async with session_factory() as session:
        yield session


# ---------------------------------------------------------------------------
# Fixture Helpers
# ---------------------------------------------------------------------------


async def _create_test_hierarchy(
    session: AsyncSession,
    *,
    num_deals: int = 1,
    with_org: bool = True,
    deal_status: str = "initiated",
    deleted_deal: bool = False,
) -> tuple[Role, User, Property, OrganizationProfileTable | None, list[Deal]]:
    """Creates a valid, referentially-complete hierarchy of test entities."""
    now = datetime.now(timezone.utc)
    tag = uuid4().hex[:8]

    role = Role(
        id=uuid4(),
        name=f"role_{tag}",
        permissions={},
        is_system=False,
    )
    session.add(role)
    await session.flush()

    user = User(
        id=uuid4(),
        role_id=role.id,
        status="active",
        full_name=f"User {tag}",
        password_hash="test_hash",
        settings={},
    )
    session.add(user)
    await session.flush()

    prop = Property(
        id=uuid4(),
        property_type="apartment",
        deal_type="sale",
        status="available",
        title=f"Property {tag}",
        address="123 Test St",
        price=5_000_000.0,
        price_currency="RUB",
        created_by=user.id,
    )
    session.add(prop)
    await session.flush()

    org = None
    if with_org:
        org = OrganizationProfileTable(
            organization_id=uuid4(),
            name=f"Org {tag}",
            entity_type="llc",
            inn=f"77{uuid4().int % 1000000000:010d}",
            tax_regime="general",
            has_employees=False,
            has_vat=False,
            region_code="77",
            region_system="okato",
            reporting_period="yearly",
            settings={},
            version=1,
            status="active",
            created_at=now,
            updated_at=now,
        )
        session.add(org)
        await session.flush()

    deals: list[Deal] = []
    for i in range(num_deals):
        deal = Deal(
            id=uuid4(),
            deal_type="sale",
            status=deal_status,
            lifecycle_stage="deal_candidate",
            property_id=prop.id,
            title=f"Deal {tag}_{i}",
            price=5_000_000.0,
            price_currency="RUB",
            start_date=date.today(),
            created_by=user.id,
            organization_id=org.organization_id if org is not None else None,
            deleted_at=now if deleted_deal else None,
        )
        session.add(deal)
        deals.append(deal)

    await session.commit()
    return role, user, prop, org, deals


async def _cleanup_test_hierarchy(
    session: AsyncSession,
    *,
    deal_ids: list[UUID],
    prop_id: UUID | None = None,
    user_id: UUID | None = None,
    role_id: UUID | None = None,
    org_id: UUID | None = None,
) -> None:
    """Cleans up created rows in exact reverse foreign key dependency order.

    Guarded: fails closed if invoked on an unverified database engine.
    """
    bind = session.bind
    if bind is None or not getattr(bind, "info", {}).get("cluster_identity_verified", False):
        pytest.fail("SAFETY VIOLATION: Cleanup invoked on unverified database engine.")

    deal_str_ids = [str(d) for d in deal_ids]
    if deal_str_ids:
        await session.execute(
            text("DELETE FROM event_outbox WHERE aggregate_id = ANY(:ids)"),
            {"ids": deal_str_ids},
        )
        await session.execute(
            text("DELETE FROM deal_slas WHERE deal_id = ANY(:ids)"),
            {"ids": deal_ids},
        )
        await session.execute(
            text("DELETE FROM deals WHERE id = ANY(:ids)"),
            {"ids": deal_ids},
        )
    if prop_id is not None:
        await session.execute(
            text("DELETE FROM properties WHERE id = :id"),
            {"id": prop_id},
        )
    if user_id is not None:
        await session.execute(
            text("DELETE FROM users WHERE id = :id"),
            {"id": user_id},
        )
    if role_id is not None:
        await session.execute(
            text("DELETE FROM roles WHERE id = :id"),
            {"id": role_id},
        )
    if org_id is not None:
        await session.execute(
            text("DELETE FROM compliance.organization_profiles WHERE organization_id = :id"),
            {"id": org_id},
        )
    await session.commit()


# ---------------------------------------------------------------------------
# Test Scenarios
# ---------------------------------------------------------------------------


async def test_keyset_pagination_identical_due_dates(db_session: AsyncSession):
    """Scenario 1: Keyset pagination with identical due_dates and deterministic tie-breaking."""
    yesterday = date.today() - timedelta(days=1)
    role, user, prop, org, deals = await _create_test_hierarchy(
        db_session, num_deals=5, with_org=True, deal_status="initiated"
    )

    # Sort UUIDs ascending to guarantee expected ordering
    sorted_deal_ids = sorted(d.id for d in deals)
    created_slas: list[DealSLA] = []
    for d_id in sorted_deal_ids:
        sla = DealSLA(
            id=uuid4(),
            deal_id=d_id,
            stage_key="STAGE_1",
            sla_type="stage",
            due_date=yesterday,
            status="pending",
            progress=0.0,
        )
        db_session.add(sla)
        created_slas.append(sla)
    await db_session.commit()

    created_slas_sorted = sorted(created_slas, key=lambda s: s.id)
    reader = SQLAlchemySLAOverdueCandidateReader(db_session)

    try:
        # Page 1 (limit 2)
        page1 = await reader.find_overdue_candidates(before=date.today(), limit=2)
        assert len(page1.candidates) == 2
        assert page1.next_cursor is not None
        assert page1.candidates[0].sla_id == created_slas_sorted[0].id
        assert page1.candidates[1].sla_id == created_slas_sorted[1].id
        assert page1.next_cursor.sla_id == created_slas_sorted[1].id

        # Page 2 (limit 2, with cursor)
        page2 = await reader.find_overdue_candidates(
            before=date.today(), limit=2, cursor=page1.next_cursor
        )
        assert len(page2.candidates) == 2
        assert page2.next_cursor is not None
        assert page2.candidates[0].sla_id == created_slas_sorted[2].id
        assert page2.candidates[1].sla_id == created_slas_sorted[3].id
        assert page2.next_cursor.sla_id == created_slas_sorted[3].id

        # Page 3 (limit 2, with cursor)
        page3 = await reader.find_overdue_candidates(
            before=date.today(), limit=2, cursor=page2.next_cursor
        )
        assert len(page3.candidates) == 1
        assert page3.next_cursor is None  # Page exhausted
        assert page3.candidates[0].sla_id == created_slas_sorted[4].id
    finally:
        await _cleanup_test_hierarchy(
            db_session,
            deal_ids=[d.id for d in deals],
            prop_id=prop.id,
            user_id=user.id,
            role_id=role.id,
            org_id=org.organization_id if org else None,
        )


async def test_candidate_filtering_and_deal_status_exclusions(db_session: AsyncSession):
    """Scenario 2: Filtering overdue SLAs and excluding closed, cancelled, soft-deleted, or future objects."""
    today = date.today()
    yesterday = today - timedelta(days=1)
    tomorrow = today + timedelta(days=1)

    role, user, prop, org, deals = await _create_test_hierarchy(
        db_session, num_deals=7, with_org=True, deal_status="initiated"
    )

    # 0: Eligible candidate
    deals[0].status = "initiated"
    # 1: Completed deal (excluded)
    deals[1].status = "completed"
    # 2: Cancelled deal (excluded)
    deals[2].status = "cancelled"
    # 3: Archived deal (excluded)
    deals[3].status = "archived"
    # 4: Soft-deleted deal (excluded)
    deals[4].deleted_at = datetime.now(timezone.utc)
    # 5: Future SLA (excluded)
    deals[5].status = "initiated"
    # 6: Completed SLA (excluded)
    deals[6].status = "initiated"

    slas = [
        DealSLA(id=uuid4(), deal_id=deals[0].id, stage_key="S1", due_date=yesterday, status="pending"),
        DealSLA(id=uuid4(), deal_id=deals[1].id, stage_key="S2", due_date=yesterday, status="pending"),
        DealSLA(id=uuid4(), deal_id=deals[2].id, stage_key="S3", due_date=yesterday, status="active"),
        DealSLA(id=uuid4(), deal_id=deals[3].id, stage_key="S4", due_date=yesterday, status="active"),
        DealSLA(id=uuid4(), deal_id=deals[4].id, stage_key="S5", due_date=yesterday, status="warning"),
        DealSLA(id=uuid4(), deal_id=deals[5].id, stage_key="S6", due_date=tomorrow, status="pending"),
        DealSLA(id=uuid4(), deal_id=deals[6].id, stage_key="S7", due_date=yesterday, status="completed"),
    ]
    for s in slas:
        db_session.add(s)
    await db_session.commit()

    reader = SQLAlchemySLAOverdueCandidateReader(db_session)
    try:
        page = await reader.find_overdue_candidates(before=today, limit=20)
        # Only deals[0] is eligible
        eligible_deal_ids = [c.deal_id for c in page.candidates]
        assert deals[0].id in eligible_deal_ids
        assert deals[1].id not in eligible_deal_ids
        assert deals[2].id not in eligible_deal_ids
        assert deals[3].id not in eligible_deal_ids
        assert deals[4].id not in eligible_deal_ids
        assert deals[5].id not in eligible_deal_ids
        assert deals[6].id not in eligible_deal_ids
    finally:
        await _cleanup_test_hierarchy(
            db_session,
            deal_ids=[d.id for d in deals],
            prop_id=prop.id,
            user_id=user.id,
            role_id=role.id,
            org_id=org.organization_id if org else None,
        )


async def test_successful_cas_breach_and_outbox_emission(db_session: AsyncSession):
    """Scenario 3: Successful CAS transition to breached and transactional outbox emission."""
    yesterday = date.today() - timedelta(days=1)
    role, user, prop, org, deals = await _create_test_hierarchy(
        db_session, num_deals=1, with_org=True, deal_status="initiated"
    )
    deal = deals[0]

    sla = DealSLA(
        id=uuid4(),
        deal_id=deal.id,
        stage_key="STAGE_REVIEW",
        sla_type="stage",
        due_date=yesterday,
        status="pending",
        progress=0.0,
    )
    db_session.add(sla)
    await db_session.commit()

    candidate = SLAScanCandidate(
        sla_id=sla.id,
        deal_id=deal.id,
        stage_key=sla.stage_key,
        sla_type=sla.sla_type,
        due_date=sla.due_date,
        status=sla.status,
    )
    occurrence_key = IdempotencyKey.sla_breach_occurrence(deal.id, sla.sla_type, sla.due_date)

    emitter = SLAServiceBreachEmitter(db_session)
    try:
        emitted = await emitter.emit_breach(candidate, occurrence_key=occurrence_key)
        assert emitted is True

        # Query database directly from PostgreSQL to verify persisted state
        res_sla = await db_session.execute(
            text("SELECT status, breached_at FROM deal_slas WHERE id = :id"),
            {"id": sla.id},
        )
        persisted_status, breached_at = res_sla.one()
        assert persisted_status == "breached"
        assert breached_at is not None

        res_outbox = await db_session.execute(
            text(
                """
                SELECT event_type, aggregate_type, aggregate_id, status, payload, metadata
                FROM event_outbox
                WHERE aggregate_id = :deal_id
                """
            ),
            {"deal_id": str(deal.id)},
        )
        row = res_outbox.first()
        assert row is not None
        event_type, agg_type, agg_id, outbox_status, payload, metadata = row
        assert event_type == "sla.breached"
        assert agg_type == "Deal"
        assert agg_id == str(deal.id)
        assert outbox_status == "pending"
        assert str(org.organization_id) in str(payload)
        assert occurrence_key.value in str(metadata)
    finally:
        await _cleanup_test_hierarchy(
            db_session,
            deal_ids=[deal.id],
            prop_id=prop.id,
            user_id=user.id,
            role_id=role.id,
            org_id=org.organization_id if org else None,
        )


async def test_concurrent_race_and_cas_exclusion_full_path(session_factory):
    """Scenario 4: Concurrent race and CAS exclusion across distinct database sessions.

    Scope and evidence boundaries:
    - WHAT THIS PROVES: When two concurrent coroutines using distinct database sessions
      and distinct PostgreSQL backend PIDs race through the full emit_breach() path
      against the same candidate row, the execution is mutually exclusive:
      exactly one coroutine succeeds (returns True), the other is excluded (returns False),
      and exactly one 'sla.breached' event is committed to event_outbox.
    - WHAT REMAINS UNVERIFIED: This test demonstrates application CAS exclusion and
      event-emission idempotency under concurrency. It does NOT affirmatively prove that
      a PostgreSQL-level row-lock wait (e.g. pg_locks wait event or lock queue contention)
      occurred, because coroutine scheduling may allow the winner to commit before the
      contender reads the status in Python.
    """
    yesterday = date.today() - timedelta(days=1)

    async with session_factory() as setup_session:
        role, user, prop, org, deals = await _create_test_hierarchy(
            setup_session, num_deals=1, with_org=True, deal_status="initiated"
        )
        deal = deals[0]
        sla = DealSLA(
            id=uuid4(),
            deal_id=deal.id,
            stage_key="CONCURRENT_STAGE",
            sla_type="stage",
            due_date=yesterday,
            status="active",
        )
        setup_session.add(sla)
        await setup_session.commit()

    candidate = SLAScanCandidate(
        sla_id=sla.id,
        deal_id=deal.id,
        stage_key=sla.stage_key,
        sla_type=sla.sla_type,
        due_date=sla.due_date,
        status="active",
    )
    occurrence_key = IdempotencyKey.sla_breach_occurrence(deal.id, sla.sla_type, sla.due_date)

    async with session_factory() as session1, session_factory() as session2:
        # Assert distinct PostgreSQL backend PIDs
        res1 = await session1.execute(text("SELECT pg_backend_pid()"))
        pid1 = res1.scalar_one()
        res2 = await session2.execute(text("SELECT pg_backend_pid()"))
        pid2 = res2.scalar_one()
        assert pid1 != pid2, "Concurrency test requires distinct PostgreSQL connections."

        emitter1 = SLAServiceBreachEmitter(session1)
        emitter2 = SLAServiceBreachEmitter(session2)

        # Note on evidence: distinct backend PIDs guarantee that execution traverses
        # separate PostgreSQL connections. The assert verifies CAS/status mutual exclusion
        # and outbox single-insertion. Direct database lock-wait observation is unverified.
        results = await asyncio.gather(
            emitter1.emit_breach(candidate, occurrence_key=occurrence_key),
            emitter2.emit_breach(candidate, occurrence_key=occurrence_key),
        )

    # Exactly one must succeed and one must be excluded (CAS or status guard)
    assert sorted(results) == [False, True]

    async with session_factory() as verify_session:
        try:
            res = await verify_session.execute(
                text("SELECT count(*) FROM event_outbox WHERE aggregate_id = :id"),
                {"id": str(deal.id)},
            )
            count = res.scalar_one()
            assert count == 1, "Exactly one sla.breached event must be written to event_outbox."
        finally:
            await _cleanup_test_hierarchy(
                verify_session,
                deal_ids=[deal.id],
                prop_id=prop.id,
                user_id=user.id,
                role_id=role.id,
                org_id=org.organization_id if org else None,
            )


async def test_transactional_rollback_on_outbox_failure(session_factory):
    """Scenario 5: Transactional atomicity: outbox failure rolls back the SLA status transition.

    Scope and evidence boundaries:
    - WHAT THIS PROVES: Verifies that SLAServiceBreachEmitter.emit_breach() executes
      the SLA status CAS transition (mark_breached) and event_outbox insertion inside
      a single database transaction; when the outbox insertion fails deterministically,
      the transaction aborts, rollback is executed, and neither the status change nor
      the outbox record persists in PostgreSQL.
    - WHAT REMAINS UNVERIFIED: This test does not exercise server-side crash recovery or
      PostgreSQL foreign key / check constraints; failure injection is achieved via
      process-local, connection-scoped SQLAlchemy cursor interception without schema DDL.
    """
    yesterday = date.today() - timedelta(days=1)

    async with session_factory() as setup_session:
        role, user, prop, org, deals = await _create_test_hierarchy(
            setup_session, num_deals=1, with_org=True, deal_status="initiated"
        )
        deal = deals[0]
        sla = DealSLA(
            id=uuid4(),
            deal_id=deal.id,
            stage_key="FAIL_STAGE",
            sla_type="stage",
            due_date=yesterday,
            status="active",
        )
        setup_session.add(sla)
        await setup_session.commit()

    candidate = SLAScanCandidate(
        sla_id=sla.id,
        deal_id=deal.id,
        stage_key=sla.stage_key,
        sla_type=sla.sla_type,
        due_date=sla.due_date,
        status="active",
    )
    occurrence_key = IdempotencyKey.sla_breach_occurrence(deal.id, sla.sla_type, sla.due_date)

    try:
        async with session_factory() as fail_session:
            # Scoped process-local interception: attach listener to this connection only.
            # Zero database DDL, zero triggers, zero persistent objects in PostgreSQL.
            conn = await fail_session.connection()
            sync_conn = conn.sync_connection

            def _intercept_outbox_insert(
                _conn, _cursor, statement, _parameters, _context, _executemany
            ):
                if "event_outbox" in statement and "INSERT INTO" in statement:
                    raise RuntimeError("SIMULATED_OUTBOX_TRANSACTION_FAILURE")

            event.listen(sync_conn, "before_cursor_execute", _intercept_outbox_insert)
            try:
                emitter = SLAServiceBreachEmitter(fail_session)
                with pytest.raises(Exception) as exc_info:
                    await emitter.emit_breach(candidate, occurrence_key=occurrence_key)
                assert "SIMULATED_OUTBOX_TRANSACTION_FAILURE" in str(exc_info.value)
                await fail_session.rollback()
            finally:
                event.remove(sync_conn, "before_cursor_execute", _intercept_outbox_insert)

        # Independently verify from fresh session that SLA status was NOT persisted as breached
        async with session_factory() as verify_session:
            res_sla = await verify_session.execute(
                text("SELECT status, breached_at FROM deal_slas WHERE id = :id"),
                {"id": sla.id},
            )
            persisted_status, breached_at = res_sla.one()
            assert persisted_status == "active", (
                "SLA status transition must be rolled back on outbox failure."
            )
            assert breached_at is None

            res_outbox = await verify_session.execute(
                text("SELECT count(*) FROM event_outbox WHERE aggregate_id = :id"),
                {"id": str(deal.id)},
            )
            assert res_outbox.scalar_one() == 0, (
                "No event_outbox row must be committed on failure."
            )
    finally:
        async with session_factory() as cleanup_session:
            await _cleanup_test_hierarchy(
                cleanup_session,
                deal_ids=[deal.id],
                prop_id=prop.id,
                user_id=user.id,
                role_id=role.id,
                org_id=org.organization_id if org else None,
            )


async def test_tenant_attribution_and_orgless_deal_skip(db_session: AsyncSession):
    """Scenario 6: Correct tenant attribution and audit-skip for deals without organization."""
    yesterday = date.today() - timedelta(days=1)

    # Deal A with organization
    role_a, user_a, prop_a, org_a, deals_a = await _create_test_hierarchy(
        db_session, num_deals=1, with_org=True, deal_status="initiated"
    )
    deal_a = deals_a[0]
    sla_a = DealSLA(
        id=uuid4(), deal_id=deal_a.id, stage_key="STAGE_ORG", due_date=yesterday, status="pending"
    )
    db_session.add(sla_a)

    # Deal B without organization
    role_b, user_b, prop_b, _, deals_b = await _create_test_hierarchy(
        db_session, num_deals=1, with_org=False, deal_status="initiated"
    )
    deal_b = deals_b[0]
    sla_b = DealSLA(
        id=uuid4(), deal_id=deal_b.id, stage_key="STAGE_NO_ORG", due_date=yesterday, status="pending"
    )
    db_session.add(sla_b)
    await db_session.commit()

    audit_collector = CollectingAuditWriter()
    handler = build_sla_overdue_scan_handler(db_session, audit_writer=audit_collector)

    work = ExecutionWork(
        work_type=WorkType.SLA_OVERDUE_SCAN,
        work_id="system-sla-scan",
        organization_id=None,
        scheduled_for=datetime.now(timezone.utc),
        idempotency_key=IdempotencyKey("test:scan:tenant-isolation"),
    )
    context = ExecutionContext(claim_token="test-token", attempt_number=1, clock=UTCClock())

    try:
        outcome = await handler.execute(work, context)
        assert outcome.status == ExecutionOutcomeStatus.SUCCEEDED

        # Deal A should have breached and emitted outbox event
        res_sla_a = await db_session.execute(
            text("SELECT status FROM deal_slas WHERE id = :id"), {"id": sla_a.id}
        )
        assert res_sla_a.scalar_one() == "breached"

        res_outbox_a = await db_session.execute(
            text("SELECT count(*) FROM event_outbox WHERE aggregate_id = :id"),
            {"id": str(deal_a.id)},
        )
        assert res_outbox_a.scalar_one() == 1

        # Deal B should be untouched (skipped)
        res_sla_b = await db_session.execute(
            text("SELECT status FROM deal_slas WHERE id = :id"), {"id": sla_b.id}
        )
        assert res_sla_b.scalar_one() == "pending"

        res_outbox_b = await db_session.execute(
            text("SELECT count(*) FROM event_outbox WHERE aggregate_id = :id"),
            {"id": str(deal_b.id)},
        )
        assert res_outbox_b.scalar_one() == 0

        # Audit log must contain automation_skip_no_org for Deal B
        skip_audits = [
            e for e in audit_collector.entries
            if e.event_name == AUDIT_SKIP_NO_ORG and e.deal_id == deal_b.id
        ]
        assert len(skip_audits) == 1
    finally:
        await _cleanup_test_hierarchy(
            db_session,
            deal_ids=[deal_a.id],
            prop_id=prop_a.id,
            user_id=user_a.id,
            role_id=role_a.id,
            org_id=org_a.organization_id if org_a else None,
        )
        await _cleanup_test_hierarchy(
            db_session,
            deal_ids=[deal_b.id],
            prop_id=prop_b.id,
            user_id=user_b.id,
            role_id=role_b.id,
            org_id=None,
        )


async def test_repeat_scan_idempotency_self_contained(db_session: AsyncSession):
    """Scenario 7: Repeated scanner execution over the same state produces zero duplicates."""
    yesterday = date.today() - timedelta(days=1)
    role, user, prop, org, deals = await _create_test_hierarchy(
        db_session, num_deals=1, with_org=True, deal_status="initiated"
    )
    deal = deals[0]
    sla = DealSLA(
        id=uuid4(), deal_id=deal.id, stage_key="IDEMPOTENCY_STAGE", due_date=yesterday, status="pending"
    )
    db_session.add(sla)
    await db_session.commit()

    audit_collector = CollectingAuditWriter()
    handler = build_sla_overdue_scan_handler(db_session, audit_writer=audit_collector)

    work1 = ExecutionWork(
        work_type=WorkType.SLA_OVERDUE_SCAN,
        work_id="system-sla-scan",
        organization_id=None,
        scheduled_for=datetime.now(timezone.utc),
        idempotency_key=IdempotencyKey("test:scan:idempotency-1"),
    )
    context1 = ExecutionContext(claim_token="token-1", attempt_number=1, clock=UTCClock())

    try:
        # Run 1: processes the overdue SLA
        outcome1 = await handler.execute(work1, context1)
        assert outcome1.status == ExecutionOutcomeStatus.SUCCEEDED

        res_outbox1 = await db_session.execute(
            text("SELECT count(*) FROM event_outbox WHERE aggregate_id = :id"),
            {"id": str(deal.id)},
        )
        assert res_outbox1.scalar_one() == 1

        # Run 2: immediate second scan run
        work2 = ExecutionWork(
            work_type=WorkType.SLA_OVERDUE_SCAN,
            work_id="system-sla-scan",
            organization_id=None,
            scheduled_for=datetime.now(timezone.utc),
            idempotency_key=IdempotencyKey("test:scan:idempotency-2"),
        )
        context2 = ExecutionContext(claim_token="token-2", attempt_number=1, clock=UTCClock())

        outcome2 = await handler.execute(work2, context2)
        assert outcome2.status == ExecutionOutcomeStatus.SUCCEEDED

        # Still exactly 1 event in outbox
        res_outbox2 = await db_session.execute(
            text("SELECT count(*) FROM event_outbox WHERE aggregate_id = :id"),
            {"id": str(deal.id)},
        )
        assert res_outbox2.scalar_one() == 1, "Repeated scanner execution must not emit duplicate events."
    finally:
        await _cleanup_test_hierarchy(
            db_session,
            deal_ids=[deal.id],
            prop_id=prop.id,
            user_id=user.id,
            role_id=role.id,
            org_id=org.organization_id if org else None,
        )
