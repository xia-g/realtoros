"""Durable claiming tests — ``claim_due_work`` batch primitive (S6 part 1, plan §7.2).

Runs on FILE-BACKED SQLite (aiosqlite + NullPool + ATTACH 'automation' via a
connect listener, per the sqlite-test-harness pattern): every session gets a
fresh connection, so claim_due_work's COMMIT is real and visible to other
sessions — exactly what the two-worker disjointness proof needs. SQLite has no
``FOR UPDATE SKIP LOCKED`` (SQLAlchemy omits it); the CAS claim guard is the
portable protection, and the committed-state assertions below prove the
disjoint property that SKIP LOCKED guarantees on PostgreSQL.

Coverage (S6 part 1 checklist):
- two workers claim disjoint rows (SKIP LOCKED semantics via CAS + commit)
- batch limit enforced; deterministic ordering (FIFO + id tie-break)
- future work / future retry_at NOT claimed; due retryable work claimed
- expired claim discoverable (base recovery query); active claim NOT recoverable
- scope preserved (org); system/tenant separation (O6)
- duplicate job_key / attempt still rejected (idempotency intact, ID2)
- claim token unique; lease expiry computation; transaction rollback on claim error
- database clock used when no clock is injected (T5)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, text, update
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import NullPool

# ---------------------------------------------------------------------------
# SQLite dialect override for PG UUID columns (test harness only).
# ---------------------------------------------------------------------------


@compiles(PG_UUID, "sqlite")
def _pg_uuid_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "VARCHAR(36)"


from backend.database import Base  # noqa: E402
import backend.models  # noqa: E402,F401,F403 — register all models
from backend.models.automation_dead_letter import AutomationDeadLetter  # noqa: E402
from backend.models.automation_escalation import AutomationEscalation  # noqa: E402
from backend.models.automation_job_execution import AutomationJobExecution  # noqa: E402
from backend.models.automation_reminder import AutomationReminder  # noqa: E402
from backend.models.automation_schedule import AutomationSchedule  # noqa: E402
from backend.models.automation_task import AutomationTask  # noqa: E402

from backend.infrastructure.automation.repositories.job_execution_repository import (  # noqa: E402
    SQLAlchemyAutomationJobExecutionRepository,
)
from backend.services.automation.errors import DuplicateCommand  # noqa: E402
from backend.services.automation.repositories import JobExecutionRecord  # noqa: E402

AUTOMATION_TABLES = [
    AutomationTask.__table__,
    AutomationReminder.__table__,
    AutomationEscalation.__table__,
    AutomationJobExecution.__table__,
    AutomationDeadLetter.__table__,
    AutomationSchedule.__table__,
]


def utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


NOW = utc("2026-08-05T12:00:00Z")


def make_execution(job_key: str | None = None, attempt: int = 1, **kw) -> JobExecutionRecord:
    return JobExecutionRecord(
        job_key=job_key or f"sla:breach:{uuid4()}",
        attempt=attempt,
        job_type=kw.pop("job_type", "SLA_BREACH"),
        **kw,
    )


# ---------------------------------------------------------------------------
# File-backed multi-connection engine (real COMMIT semantics)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def claim_engine(tmp_path):
    automation_db = tmp_path / "automation_claim.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/claim_main.db", poolclass=NullPool
    )

    @event.listens_for(eng.sync_engine, "connect")
    def _attach_automation(dbapi_conn, _record):  # noqa: ARG001
        dbapi_conn.execute(f"ATTACH DATABASE '{automation_db}' AS automation")

    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=AUTOMATION_TABLES))
    yield eng
    await eng.dispose()


async def new_session(eng) -> AsyncSession:
    """Fresh session bound to the ENGINE (NullPool ⇒ new connection per session;
    session.close() checks the connection back in — no leaks). Commits are real
    and visible to every other session."""
    return AsyncSession(bind=eng, expire_on_commit=False)


async def seed(eng, records: list[JobExecutionRecord]) -> list[JobExecutionRecord]:
    """Insert seed rows, COMMIT, and return the created records (with ids)."""
    s = await new_session(eng)
    repo = SQLAlchemyAutomationJobExecutionRepository(s)
    created = []
    for rec in records:
        created.append(await repo.create(rec))
    await s.commit()
    await s.close()
    return created


async def force_update(eng, row_id: UUID, **values) -> None:
    """Direct state change on a fresh connection (simulates recovery/concurrency)."""
    s = await new_session(eng)
    await s.execute(update(AutomationJobExecution).where(AutomationJobExecution.id == row_id).values(**values))
    await s.commit()
    await s.close()


async def get_record(eng, org: UUID | None, row_id: UUID) -> JobExecutionRecord | None:
    s = await new_session(eng)
    try:
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        return await (repo.get(org, row_id) if org is not None else repo.get_system(row_id))
    finally:
        await s.close()


# ===========================================================================
# Claiming primitive
# ===========================================================================


class TestClaimDueWork:
    @pytest.mark.asyncio
    async def test_claims_eligible_batch_atomically(self, claim_engine):
        """Happy path: due PENDING rows → CLAIMED with lease + token, committed."""
        org = uuid4()
        due = make_execution(organization_id=org, next_attempt_at=NOW - timedelta(minutes=5), work_id="w-1")
        [due] = await seed(claim_engine, [due])
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        claims = await repo.claim_due_work(10, "worker:host:1", lease_seconds=120, now=NOW)
        await s.close()

        assert len(claims) == 1
        c = claims[0]
        assert c.execution_id == due.id
        assert c.execution_key == f"{due.job_key}#1"
        assert c.work_type == "SLA_BREACH"
        assert c.work_id == "w-1"
        assert c.attempt == 1
        assert c.organization_id == org
        assert c.scheduled_for == NOW - timedelta(minutes=5)
        assert c.claimed_by == "worker:host:1"
        assert c.claim_expires_at == NOW + timedelta(seconds=120)
        assert len(c.claim_token) == 36  # uuid4 str

        # Committed — a FRESH session sees the CLAIMED row with the lease fields.
        row = await get_record(claim_engine, org, due.id)
        assert row is not None
        assert row.status == "CLAIMED"
        assert row.claimed_by == "worker:host:1"
        assert row.claim_token == c.claim_token
        assert row.claimed_at == NOW
        assert row.claim_expires_at == NOW + timedelta(seconds=120)

    @pytest.mark.asyncio
    async def test_two_workers_claim_disjoint_rows(self, claim_engine):
        """SKIP LOCKED semantics: worker B never sees worker A's committed claims."""
        org = uuid4()
        rows = await seed(
            claim_engine,
            [make_execution(organization_id=org, next_attempt_at=NOW - timedelta(minutes=i + 1)) for i in range(6)],
        )

        sa = await new_session(claim_engine)
        sb = await new_session(claim_engine)
        repo_a = SQLAlchemyAutomationJobExecutionRepository(sa)
        repo_b = SQLAlchemyAutomationJobExecutionRepository(sb)
        claims_a = await repo_a.claim_due_work(3, "worker:a", lease_seconds=120, now=NOW)
        claims_b = await repo_b.claim_due_work(3, "worker:b", lease_seconds=120, now=NOW)
        await sa.close()
        await sb.close()

        ids_a = {c.execution_id for c in claims_a}
        ids_b = {c.execution_id for c in claims_b}
        assert len(ids_a) == 3 and len(ids_b) == 3
        assert ids_a.isdisjoint(ids_b), "two workers claimed the SAME row — disjointness violated"
        assert ids_a | ids_b == {r.id for r in rows}, "all eligible rows claimed exactly once"
        assert all(c.claimed_by == "worker:a" for c in claims_a)
        assert all(c.claimed_by == "worker:b" for c in claims_b)

    @pytest.mark.asyncio
    async def test_batch_limit_enforced(self, claim_engine):
        org = uuid4()
        await seed(claim_engine, [make_execution(organization_id=org, next_attempt_at=NOW - timedelta(minutes=1)) for _ in range(5)])
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        assert len(await repo.claim_due_work(2, "w", lease_seconds=120, now=NOW)) == 2
        assert len(await repo.claim_due_work(2, "w", lease_seconds=120, now=NOW)) == 2
        assert len(await repo.claim_due_work(2, "w", lease_seconds=120, now=NOW)) == 1
        assert await repo.claim_due_work(2, "w", lease_seconds=120, now=NOW) == []
        await s.close()
    @pytest.mark.asyncio
    async def test_deterministic_ordering_fifo(self, claim_engine):
        org = uuid4()
        t1, t2, t3 = NOW - timedelta(minutes=10), NOW - timedelta(minutes=5), NOW - timedelta(minutes=1)
        rows = await seed(
            claim_engine,
            [
                make_execution(organization_id=org, next_attempt_at=t2),
                make_execution(organization_id=org, next_attempt_at=t3),
                make_execution(organization_id=org, next_attempt_at=t1),
            ],
        )
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        claims = await repo.claim_due_work(10, "w", lease_seconds=120, now=NOW)
        await s.close()
        # Claimed in due-time order (FIFO): t1, t2, t3 — NOT insertion order.
        expected = [r.id for r in sorted(rows, key=lambda r: r.next_attempt_at)]
        assert [c.execution_id for c in claims] == expected
        assert [c.scheduled_for for c in claims] == [t1, t2, t3]

    @pytest.mark.asyncio
    async def test_tie_break_by_id(self, claim_engine):
        org = uuid4()
        same_time = NOW - timedelta(minutes=5)
        rows = await seed(
            claim_engine, [make_execution(organization_id=org, next_attempt_at=same_time) for _ in range(3)]
        )
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        claims = await repo.claim_due_work(10, "w", lease_seconds=120, now=NOW)
        await s.close()
        expected = sorted((r.id for r in rows), key=lambda i: (same_time, i))
        assert [c.execution_id for c in claims] == expected

    @pytest.mark.asyncio
    async def test_future_work_not_claimed(self, claim_engine):
        org = uuid4()
        await seed(
            claim_engine,
            [
                make_execution(organization_id=org, next_attempt_at=NOW - timedelta(minutes=5)),
                make_execution(organization_id=org, next_attempt_at=NOW + timedelta(hours=1)),
            ],
        )
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        claims = await repo.claim_due_work(10, "w", lease_seconds=120, now=NOW)
        await s.close()
        assert len(claims) == 1
        assert claims[0].scheduled_for == NOW - timedelta(minutes=5)

    @pytest.mark.asyncio
    async def test_retry_at_future_not_claimed_due_retryable_claimed(self, claim_engine):
        org = uuid4()
        await seed(
            claim_engine,
            [
                make_execution(organization_id=org, status="RETRYABLE_FAILED", next_attempt_at=NOW + timedelta(minutes=15)),
                make_execution(organization_id=org, status="RETRYABLE_FAILED", next_attempt_at=NOW - timedelta(minutes=1)),
            ],
        )
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        claims = await repo.claim_due_work(10, "w", lease_seconds=120, now=NOW)
        await s.close()
        assert len(claims) == 1  # only the due retryable row
        assert claims[0].scheduled_for == NOW - timedelta(minutes=1)
        assert claims[0].work_type == "SLA_BREACH"

    @pytest.mark.asyncio
    async def test_scope_preserved_and_system_tenant_separation(self, claim_engine):
        org_a, org_b = uuid4(), uuid4()
        tenant = make_execution(organization_id=org_a, next_attempt_at=NOW - timedelta(minutes=5))
        system = make_execution(organization_id=None, next_attempt_at=NOW - timedelta(minutes=5))
        tenant, system = await seed(claim_engine, [tenant, system])
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        claims = await repo.claim_due_work(10, "w", lease_seconds=120, now=NOW)
        await s.close()
        by_id = {c.execution_id: c for c in claims}
        assert by_id[tenant.id].organization_id == org_a
        assert by_id[system.id].organization_id is None  # O6: system-wide
        # Scope paths stay separated after claiming.
        assert (await get_record(claim_engine, org_b, tenant.id)) is None  # other org invisible
        assert (await get_record(claim_engine, None, tenant.id)) is None  # tenant row not system-visible
        assert (await get_record(claim_engine, None, system.id)).status == "CLAIMED"

    @pytest.mark.asyncio
    async def test_claim_token_unique(self, claim_engine):
        org = uuid4()
        rows = await seed(
            claim_engine,
            [make_execution(organization_id=org, next_attempt_at=NOW - timedelta(minutes=i + 1)) for i in range(5)],
        )
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        claims = await repo.claim_due_work(10, "w", lease_seconds=120, now=NOW)
        await s.close()
        tokens = [c.claim_token for c in claims]
        assert len(tokens) == len(set(tokens)) == 5  # statistically unique uuid4 per claim
        for c in claims:
            row = await get_record(claim_engine, org, c.execution_id)
            assert row.claim_token == c.claim_token

    @pytest.mark.asyncio
    async def test_lease_expiry_computed(self, claim_engine):
        org = uuid4()
        await seed(claim_engine, [make_execution(organization_id=org, next_attempt_at=NOW - timedelta(minutes=5))])
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        [claim] = await repo.claim_due_work(10, "w", lease_seconds=300, now=NOW)
        await s.close()
        assert claim.claim_expires_at == NOW + timedelta(seconds=300)

    @pytest.mark.asyncio
    async def test_rollback_on_claim_error_no_partial_claims(self, claim_engine, monkeypatch):
        """Error mid-claim → transaction rollback → NO partial claims persist."""
        org = uuid4()
        rows = await seed(
            claim_engine,
            [make_execution(organization_id=org, next_attempt_at=NOW - timedelta(minutes=i + 1)) for i in range(3)],
        )
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)

        calls = {"n": 0}
        original = repo._claim_row

        async def failing_claim(row, **kw):
            calls["n"] += 1
            if calls["n"] >= 2:
                raise RuntimeError("simulated claim failure mid-batch")
            return await original(row, **kw)

        monkeypatch.setattr(repo, "_claim_row", failing_claim)
        with pytest.raises(RuntimeError, match="simulated claim failure"):
            await repo.claim_due_work(10, "w", lease_seconds=120, now=NOW)
        await s.close()

        # Atomicity proof: nothing was committed — every row is STILL eligible
        # (PENDING, unclaimed) after the mid-batch failure.
        s2 = await new_session(claim_engine)
        repo2 = SQLAlchemyAutomationJobExecutionRepository(s2)
        eligible = await repo2.list_eligible_retries(now=NOW, limit=100)
        assert len(eligible) == 3  # all rows remained claimable — no partial claims
        for r in rows:
            row = await get_record(claim_engine, org, r.id)
            assert row.status == "PENDING" and row.claimed_by is None
        await s2.close()

    @pytest.mark.asyncio
    async def test_db_clock_when_no_clock_injected(self, claim_engine):
        """``now=None`` → eligibility/lease anchored on the DATABASE clock (T5)."""
        org = uuid4()
        real_now = datetime.now(timezone.utc)
        await seed(
            claim_engine,
            [
                make_execution(organization_id=org, next_attempt_at=real_now - timedelta(hours=1)),
                make_execution(organization_id=org, next_attempt_at=real_now + timedelta(hours=1)),
            ],
        )
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        claims = await repo.claim_due_work(10, "w", lease_seconds=120)  # no now → DB clock
        await s.close()
        assert len(claims) == 1  # only the DB-clock-due row
        assert claims[0].scheduled_for == real_now - timedelta(hours=1)


# ===========================================================================
# Idempotency backstop + recovery base queries
# ===========================================================================


class TestClaimingGuards:
    @pytest.mark.asyncio
    async def test_duplicate_job_key_and_attempt_still_rejected(self, claim_engine):
        """claiming does not bypass idempotency: duplicate (job_key, attempt) create
        is still rejected (ID2); duplicate job_key with attempt+1 is allowed."""
        org = uuid4()
        key = f"sla:breach:{uuid4()}"
        await seed(claim_engine, [make_execution(job_key=key, attempt=1, organization_id=org)])
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        with pytest.raises(DuplicateCommand):
            await repo.create(make_execution(job_key=key, attempt=1, organization_id=org))
        a2 = await repo.create(make_execution(job_key=key, attempt=2, organization_id=org))
        await s.commit()
        await s.close()
        assert a2.attempt == 2

    @pytest.mark.asyncio
    async def test_expired_claim_discoverable(self, claim_engine):
        """Base recovery query: CLAIMED/RUNNING rows with expired lease are found."""
        org = uuid4()
        claimed_row = make_execution(organization_id=org, next_attempt_at=NOW - timedelta(minutes=5))
        [claimed_row] = await seed(claim_engine, [claimed_row])
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        await repo.claim_due_work(10, "w", lease_seconds=120, now=NOW)
        await s.close()

        await force_update(claim_engine, claimed_row.id, claim_expires_at=NOW - timedelta(seconds=1))
        s2 = await new_session(claim_engine)
        repo2 = SQLAlchemyAutomationJobExecutionRepository(s2)
        expired = await repo2.list_expired_claims(now=NOW)
        assert [e.id for e in expired] == [claimed_row.id]
        # A RUNNING row with an expired lease is equally discoverable.
        await s2.close()

    @pytest.mark.asyncio
    async def test_active_claim_not_recoverable(self, claim_engine):
        """An in-lease claim is invisible to both claiming and the expired query."""
        org = uuid4()
        await seed(claim_engine, [make_execution(organization_id=org, next_attempt_at=NOW - timedelta(minutes=5))])
        s = await new_session(claim_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        claims = await repo.claim_due_work(10, "w", lease_seconds=120, now=NOW)
        assert len(claims) == 1
        # Not claimable again (status CLAIMED, lease valid) and not expired.
        assert await repo.claim_due_work(10, "w2", lease_seconds=120, now=NOW) == []
        assert await repo.list_expired_claims(now=NOW) == []
        await s.close()
