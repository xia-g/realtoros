"""Repository integration tests for the B5 automation stores (plan §16 P2, gate G2).

Runs on in-memory SQLite (aiosqlite + StaticPool + ATTACH 'automation') with
the six ``automation`` schema tables created from ORM metadata. PostgreSQL
``UUID`` columns are compiled to VARCHAR(36) for SQLite via a dialect override
(the models themselves are unchanged).

Coverage (task requirements):
- add/get/list + org-scoped retrieval + cross-org rejection (I17/O1/O3, I28)
- immutable organization_id; org-less tenant creation rejected (MissingOrganization)
- idempotency lookup + duplicate insert (DuplicateCommand, ID5/ID2/ID7)
- CAS success / stale distinction (not-found vs InvalidLifecycleTransition, I23)
- embedded assignment CAS (first assign / reassign / no-op / single active)
- reminder due-scan + atomic send claim; escalation resolve/dismiss CAS
- execution claim + lease expiry + finalize CAS + global-lookup safety (ID2/ID3)
- dead-letter replay CAS, org preserved on replay prep (O6)
- system vs tenant schedule isolation (STRICT scope model — no org dimension)
- transaction behavior: flush-not-commit, multi-row atomic rollback
- SYSTEM_USER_ID / actor fields: system actions write NULL actor columns
  (no fake membership, no seed row needed — ADR-054 §2.9)
"""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text, update
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool

# ---------------------------------------------------------------------------
# SQLite dialect override for PG UUID columns (test harness only — models
# and adapters are untouched; production runs on PostgreSQL).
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

from backend.infrastructure.automation import (  # noqa: E402
    SQLAlchemyAutomationDeadLetterRepository,
    SQLAlchemyAutomationEscalationRepository,
    SQLAlchemyAutomationJobExecutionRepository,
    SQLAlchemyAutomationReminderRepository,
    SQLAlchemyAutomationScheduleRepository,
    SQLAlchemyAutomationTaskRepository,
)
from backend.services.automation.errors import (  # noqa: E402
    AutomationNotFound,
    ConcurrencyConflict,
    DuplicateCommand,
    InvalidLifecycleTransition,
    MissingOrganization,
    OrganizationMismatch,
)
from backend.services.automation.repositories import (  # noqa: E402
    AutomationDeadLetterRepository,
    AutomationEscalationRepository,
    AutomationJobExecutionRepository,
    AutomationReminderRepository,
    AutomationScheduleRepository,
    AutomationTaskRepository,
    DeadLetterRecord,
    EscalationRecord,
    JobExecutionRecord,
    ReminderRecord,
    ScheduleRecord,
    TaskRecord,
    clamp_page,
)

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


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def engine():
    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with eng.connect() as conn:
        await conn.execute(text("ATTACH DATABASE ':memory:' AS automation"))
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=AUTOMATION_TABLES))
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session(engine):
    async with engine.connect() as conn:
        tx = await conn.begin()
        s = AsyncSession(bind=conn, expire_on_commit=False)
        yield s
        await tx.rollback()
        await s.close()


async def force_update(session: AsyncSession, model, row_id: UUID, **values) -> None:
    """Simulate a concurrent writer: apply a direct state change bypassing the repo."""
    await session.execute(update(model).where(model.id == row_id).values(**values))


# ---------------------------------------------------------------------------
# Record factories
# ---------------------------------------------------------------------------


def make_task(org: UUID | None = None, job_key: str | None = None, **kw) -> TaskRecord:
    return TaskRecord(
        organization_id=org or uuid4(),
        job_key=job_key or f"task:REVIEW:{uuid4()}:stage:{uuid4()}",
        task_type=kw.pop("task_type", "REVIEW"),
        title=kw.pop("title", "Review the deal"),
        trigger_event_type=kw.pop("trigger_event_type", "deal.status_changed"),
        **kw,
    )


def make_reminder(org: UUID | None = None, job_key: str | None = None, **kw) -> ReminderRecord:
    return ReminderRecord(
        organization_id=org or uuid4(),
        job_key=job_key or f"reminder:SLA_WARNING:{uuid4()}:stage:{uuid4()}",
        reminder_type=kw.pop("reminder_type", "SLA_WARNING"),
        send_at=kw.pop("send_at", NOW + timedelta(hours=1)),
        **kw,
    )


def make_escalation(org: UUID | None = None, job_key: str | None = None, **kw) -> EscalationRecord:
    return EscalationRecord(
        organization_id=org or uuid4(),
        job_key=job_key or f"escalation:{uuid4()}:stage:{uuid4()}:1:{uuid4()}",
        level=kw.pop("level", 1),
        **kw,
    )


def make_execution(job_key: str | None = None, attempt: int = 1, **kw) -> JobExecutionRecord:
    return JobExecutionRecord(
        job_key=job_key or f"sla:breach:{uuid4()}",
        attempt=attempt,
        job_type=kw.pop("job_type", "SLA_BREACH"),
        **kw,
    )


def make_dead_letter(job_key: str | None = None, **kw) -> DeadLetterRecord:
    return DeadLetterRecord(
        job_key=job_key or f"sla:breach:{uuid4()}",
        job_type=kw.pop("job_type", "SLA_BREACH"),
        **kw,
    )


def make_schedule(key: str | None = None, **kw) -> ScheduleRecord:
    return ScheduleRecord(
        schedule_key=key or f"sched:{uuid4()}",
        schedule_type=kw.pop("schedule_type", "INTERVAL"),
        handler=kw.pop("handler", "sla_overdue_checker"),
        interval_seconds=kw.pop("interval_seconds", 900),
        **kw,
    )


# ===========================================================================
# Task repository
# ===========================================================================


class TestTaskRepository:
    @pytest.mark.asyncio
    async def test_create_and_get(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        rec = await repo.create(make_task())
        assert rec.id is not None
        got = await repo.get(rec.organization_id, rec.id)
        assert got is not None
        assert got.status == "PENDING"
        assert got.job_key == rec.job_key

    @pytest.mark.asyncio
    async def test_duplicate_job_key_rejected(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org = uuid4()
        key = f"task:REVIEW:{uuid4()}:stage:{uuid4()}"
        await repo.create(make_task(org=org, job_key=key))
        with pytest.raises(DuplicateCommand):
            await repo.create(make_task(org=org, job_key=key))

    @pytest.mark.asyncio
    async def test_global_unique_backstop_across_orgs(self, session):
        """Same job_key in another org: org-scoped lookup misses, UNIQUE backstops."""
        repo = SQLAlchemyAutomationTaskRepository(session)
        key = f"task:REVIEW:{uuid4()}:stage:{uuid4()}"
        await repo.create(make_task(org=uuid4(), job_key=key))
        with pytest.raises(DuplicateCommand):
            await repo.create(make_task(org=uuid4(), job_key=key))

    @pytest.mark.asyncio
    async def test_org_scoped_get_hides_other_org(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org_a, org_b = uuid4(), uuid4()
        rec = await repo.create(make_task(org=org_a))
        assert await repo.get(org_a, rec.id) is not None
        assert await repo.get(org_b, rec.id) is None  # I28: no cross-org read

    @pytest.mark.asyncio
    async def test_cross_org_update_not_found(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org_a, org_b = uuid4(), uuid4()
        rec = await repo.create(make_task(org=org_a))
        with pytest.raises(AutomationNotFound):
            await repo.claim(org_b, rec.id, claimed_at=NOW)
        # the task itself is untouched
        assert (await repo.get(org_a, rec.id)).status == "PENDING"

    @pytest.mark.asyncio
    async def test_orgless_create_rejected(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        orgless = TaskRecord(organization_id=None, job_key=f"task:REVIEW:{uuid4()}:s:{uuid4()}", task_type="REVIEW", title="t", trigger_event_type="x")  # type: ignore[arg-type]
        with pytest.raises(MissingOrganization):
            await repo.create(orgless)

    @pytest.mark.asyncio
    async def test_organization_id_immutable(self, session):
        """No repo method accepts a new org; every org-scoped WHERE keeps the row
        invisible to other orgs — org can never change after create (O3)."""
        repo = SQLAlchemyAutomationTaskRepository(session)
        org_a, org_b = uuid4(), uuid4()
        rec = await repo.create(make_task(org=org_a))
        with pytest.raises(AutomationNotFound):
            await repo.complete(org_b, rec.id, completed_by=None, completed_at=NOW)
        with pytest.raises(AutomationNotFound):
            await repo.update_assignment(org_b, rec.id, expected_assigned_to=None, assigned_to=uuid4())
        refreshed = await repo.get(org_a, rec.id)
        assert refreshed.organization_id == org_a

    @pytest.mark.asyncio
    async def test_lifecycle_cas_claim_complete(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org = uuid4()
        rec = await repo.create(make_task(org=org))
        claimed = await repo.claim(org, rec.id, claimed_at=NOW)
        assert claimed.status == "IN_PROGRESS"
        done = await repo.complete(org, rec.id, completed_by=uuid4(), completed_at=NOW + timedelta(minutes=1))
        assert done.status == "COMPLETED"
        assert done.completed_at is not None

    @pytest.mark.asyncio
    async def test_cancel_from_pending_and_in_progress(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org = uuid4()
        p = await repo.create(make_task(org=org))
        assert (await repo.cancel(org, p.id, cancelled_by=None, cancelled_at=NOW)).status == "CANCELLED"
        ip = await repo.create(make_task(org=org))
        await repo.claim(org, ip.id, claimed_at=NOW)
        assert (await repo.cancel(org, ip.id, cancelled_by=uuid4(), cancelled_at=NOW)).status == "CANCELLED"

    @pytest.mark.asyncio
    async def test_expire_and_fail(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org = uuid4()
        t = await repo.create(make_task(org=org))
        assert (await repo.expire(org, t.id, expired_at=NOW)).status == "EXPIRED"
        t2 = await repo.create(make_task(org=org))
        await repo.claim(org, t2.id, claimed_at=NOW)
        assert (await repo.fail(org, t2.id, failed_at=NOW)).status == "FAILED"

    @pytest.mark.asyncio
    async def test_cas_stale_transition(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org = uuid4()
        rec = await repo.create(make_task(org=org))
        await repo.claim(org, rec.id, claimed_at=NOW)
        await repo.complete(org, rec.id, completed_by=None, completed_at=NOW)
        with pytest.raises(InvalidLifecycleTransition) as ei:
            await repo.claim(org, rec.id, claimed_at=NOW)
        assert ei.value.current == "COMPLETED"
        assert ei.value.target == "IN_PROGRESS"

    @pytest.mark.asyncio
    async def test_cas_simulated_stale_write(self, session):
        """A concurrent writer flips the status directly; the repo CAS must refuse."""
        repo = SQLAlchemyAutomationTaskRepository(session)
        org = uuid4()
        rec = await repo.create(make_task(org=org))
        await force_update(session, AutomationTask, rec.id, status="FAILED")
        with pytest.raises(InvalidLifecycleTransition) as ei:
            await repo.claim(org, rec.id, claimed_at=NOW)
        assert ei.value.current == "FAILED"

    @pytest.mark.asyncio
    async def test_not_found_vs_stale_distinguished(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org = uuid4()
        rec = await repo.create(make_task(org=org))
        await repo.claim(org, rec.id, claimed_at=NOW)
        with pytest.raises(AutomationNotFound):
            await repo.complete(org, uuid4(), completed_by=None, completed_at=NOW)
        # stale: complete expects IN_PROGRESS, but this task is still PENDING
        pending = await repo.create(make_task(org=org))
        with pytest.raises(InvalidLifecycleTransition) as ei:
            await repo.complete(org, pending.id, completed_by=None, completed_at=NOW)
        assert ei.value.current == "PENDING"
        assert ei.value.target == "COMPLETED"

    @pytest.mark.asyncio
    async def test_list_filters_and_pagination(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org = uuid4()
        for i in range(5):
            await repo.create(
                make_task(
                    org=org,
                    status="PENDING" if i % 2 == 0 else "COMPLETED",
                    task_type="REVIEW" if i < 3 else "ESCALATION",
                    priority="HIGH" if i == 0 else "NORMAL",
                    due_date=NOW + timedelta(days=i),
                )
            )
        page = await repo.list(org)
        assert page.total == 5 and len(page.items) == 5
        status_page = await repo.list(org, status="COMPLETED")
        assert status_page.total == 2
        type_page = await repo.list(org, task_type="ESCALATION")
        assert type_page.total == 2
        prio_page = await repo.list(org, priority="HIGH")
        assert prio_page.total == 1
        due_page = await repo.list(org, due_from=NOW + timedelta(days=1), due_to=NOW + timedelta(days=2))
        assert due_page.total == 2
        paged = await repo.list(org, limit=2, offset=2)
        assert paged.total == 5 and len(paged.items) == 2
        # deterministic ordering: created_at DESC (later-created first)
        ids = [t.id for t in paged.items]
        assert len(set(ids)) == 2

    @pytest.mark.asyncio
    async def test_list_overdue_deterministic(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org = uuid4()
        past1 = await repo.create(make_task(org=org, due_date=NOW - timedelta(hours=2)))
        past2 = await repo.create(make_task(org=org, due_date=NOW - timedelta(hours=1)))
        await repo.create(make_task(org=org, due_date=NOW + timedelta(hours=1)))  # not due
        overdue = await repo.list_overdue(org, now=NOW)
        assert [t.id for t in overdue] == [past1.id, past2.id]  # due_date ASC

    @pytest.mark.asyncio
    async def test_assignment_first_assign(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org, user = uuid4(), uuid4()
        rec = await repo.create(make_task(org=org))
        assigned = await repo.update_assignment(
            org, rec.id, expected_assigned_to=None, assigned_to=user, assigned_role="manager", assigned_at=NOW
        )
        assert assigned.assigned_to == user
        assert assigned.assigned_role == "manager"
        assert assigned.reassigned_from is None  # first assign has no previous

    @pytest.mark.asyncio
    async def test_assignment_reassign_records_previous(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org, u1, u2 = uuid4(), uuid4(), uuid4()
        rec = await repo.create(make_task(org=org))
        await repo.update_assignment(org, rec.id, expected_assigned_to=None, assigned_to=u1, assigned_at=NOW)
        reassigned = await repo.update_assignment(
            org, rec.id, expected_assigned_to=u1, assigned_to=u2, assigned_by=uuid4(), assigned_at=NOW
        )
        assert reassigned.assigned_to == u2
        assert reassigned.reassigned_from == u1  # previous-metadata preservation (plan §5.2)

    @pytest.mark.asyncio
    async def test_assignment_same_assignee_idempotent(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org, u1 = uuid4(), uuid4()
        rec = await repo.create(make_task(org=org))
        await repo.update_assignment(org, rec.id, expected_assigned_to=None, assigned_to=u1, assigned_at=NOW)
        again = await repo.update_assignment(org, rec.id, expected_assigned_to=u1, assigned_to=u1, assigned_at=NOW)
        assert again.assigned_to == u1
        assert again.reassigned_from is None  # no-op write, no metadata fabricated

    @pytest.mark.asyncio
    async def test_assignment_single_active_conflict(self, session):
        """One active embedded assignment: assigning over an existing assignee
        without the expected value is a stale CAS conflict."""
        repo = SQLAlchemyAutomationTaskRepository(session)
        org, u1, u2 = uuid4(), uuid4(), uuid4()
        rec = await repo.create(make_task(org=org))
        await repo.update_assignment(org, rec.id, expected_assigned_to=None, assigned_to=u1, assigned_at=NOW)
        with pytest.raises(InvalidLifecycleTransition):
            await repo.update_assignment(org, rec.id, expected_assigned_to=None, assigned_to=u2, assigned_at=NOW)
        # and the first assignment is still intact
        assert (await repo.get(org, rec.id)).assigned_to == u1

    @pytest.mark.asyncio
    async def test_assignment_cross_org_not_found(self, session):
        repo = SQLAlchemyAutomationTaskRepository(session)
        org_a, org_b = uuid4(), uuid4()
        rec = await repo.create(make_task(org=org_a))
        with pytest.raises(AutomationNotFound):
            await repo.update_assignment(org_b, rec.id, expected_assigned_to=None, assigned_to=uuid4())


# ===========================================================================
# Reminder repository
# ===========================================================================


class TestReminderRepository:
    @pytest.mark.asyncio
    async def test_create_get_duplicate(self, session):
        repo = SQLAlchemyAutomationReminderRepository(session)
        org = uuid4()
        rec = await repo.create(make_reminder(org=org))
        assert (await repo.get(org, rec.id)).status == "PENDING"
        with pytest.raises(DuplicateCommand):
            await repo.create(make_reminder(org=org, job_key=rec.job_key))

    @pytest.mark.asyncio
    async def test_parent_task_org_mismatch_rejected(self, session):
        """Reminder linked to a task from ANOTHER org → OrganizationMismatch
        (application boundary — no cross-table FK invariant exists)."""
        task_repo = SQLAlchemyAutomationTaskRepository(session)
        rem_repo = SQLAlchemyAutomationReminderRepository(session)
        org_a, org_b = uuid4(), uuid4()
        task = await task_repo.create(make_task(org=org_a))
        with pytest.raises(OrganizationMismatch):
            await rem_repo.create(make_reminder(org=org_b, task_id=task.id))

    @pytest.mark.asyncio
    async def test_parent_task_org_match_ok(self, session):
        task_repo = SQLAlchemyAutomationTaskRepository(session)
        rem_repo = SQLAlchemyAutomationReminderRepository(session)
        org = uuid4()
        task = await task_repo.create(make_task(org=org))
        rec = await rem_repo.create(make_reminder(org=org, task_id=task.id))
        assert rec.task_id == task.id

    @pytest.mark.asyncio
    async def test_parent_task_missing(self, session):
        rem_repo = SQLAlchemyAutomationReminderRepository(session)
        with pytest.raises(AutomationNotFound):
            await rem_repo.create(make_reminder(org=uuid4(), task_id=uuid4()))

    @pytest.mark.asyncio
    async def test_list_due_ordering_and_filters(self, session):
        repo = SQLAlchemyAutomationReminderRepository(session)
        org = uuid4()
        r1 = await repo.create(make_reminder(org=org, send_at=NOW - timedelta(hours=2)))
        r2 = await repo.create(make_reminder(org=org, send_at=NOW - timedelta(hours=1)))
        await repo.create(make_reminder(org=org, send_at=NOW + timedelta(hours=1)))  # not due
        due = await repo.list_due(org, now=NOW)
        assert [r.id for r in due] == [r1.id, r2.id]  # send_at ASC, deterministic
        page = await repo.list(org, status="PENDING")
        assert page.total == 3
        page2 = await repo.list(org, reminder_type="SLA_WARNING")
        assert page2.total == 3

    @pytest.mark.asyncio
    async def test_send_atomic_claim(self, session):
        repo = SQLAlchemyAutomationReminderRepository(session)
        org = uuid4()
        rec = await repo.create(make_reminder(org=org, send_at=NOW - timedelta(minutes=1)))
        sent = await repo.send(org, rec.id, sent_at=NOW)
        assert sent.status == "SENT" and sent.sent_at is not None

    @pytest.mark.asyncio
    async def test_send_cas_stale(self, session):
        repo = SQLAlchemyAutomationReminderRepository(session)
        org = uuid4()
        rec = await repo.create(make_reminder(org=org))
        await repo.send(org, rec.id, sent_at=NOW)
        with pytest.raises(InvalidLifecycleTransition):
            await repo.send(org, rec.id, sent_at=NOW)

    @pytest.mark.asyncio
    async def test_send_simulated_concurrent_send(self, session):
        """sent_at IS NULL guard: a concurrent sender already marked it → stale."""
        repo = SQLAlchemyAutomationReminderRepository(session)
        org = uuid4()
        rec = await repo.create(make_reminder(org=org))
        await force_update(session, AutomationReminder, rec.id, sent_at=NOW)
        with pytest.raises(InvalidLifecycleTransition):
            await repo.send(org, rec.id, sent_at=NOW)

    @pytest.mark.asyncio
    async def test_cancel_cas(self, session):
        repo = SQLAlchemyAutomationReminderRepository(session)
        org = uuid4()
        rec = await repo.create(make_reminder(org=org))
        assert (await repo.cancel(org, rec.id, cancelled_at=NOW)).status == "CANCELLED"
        with pytest.raises(InvalidLifecycleTransition):
            await repo.cancel(org, rec.id, cancelled_at=NOW)

    @pytest.mark.asyncio
    async def test_cross_org_get_and_mutation(self, session):
        repo = SQLAlchemyAutomationReminderRepository(session)
        org_a, org_b = uuid4(), uuid4()
        rec = await repo.create(make_reminder(org=org_a))
        assert await repo.get(org_b, rec.id) is None
        with pytest.raises(AutomationNotFound):
            await repo.send(org_b, rec.id, sent_at=NOW)


# ===========================================================================
# Escalation repository
# ===========================================================================


class TestEscalationRepository:
    @pytest.mark.asyncio
    async def test_create_get_duplicate(self, session):
        repo = SQLAlchemyAutomationEscalationRepository(session)
        org = uuid4()
        rec = await repo.create(make_escalation(org=org))
        assert (await repo.get(org, rec.id)).status == "TRIGGERED"
        with pytest.raises(DuplicateCommand):
            await repo.create(make_escalation(org=org, job_key=rec.job_key))

    @pytest.mark.asyncio
    async def test_resolve_and_dismiss_cas(self, session):
        repo = SQLAlchemyAutomationEscalationRepository(session)
        org = uuid4()
        r = await repo.create(make_escalation(org=org))
        assert (await repo.resolve(org, r.id, resolved_at=NOW)).status == "RESOLVED"
        d = await repo.create(make_escalation(org=org))
        assert (await repo.dismiss(org, d.id, resolved_at=NOW)).status == "DISMISSED"

    @pytest.mark.asyncio
    async def test_resolve_stale(self, session):
        repo = SQLAlchemyAutomationEscalationRepository(session)
        org = uuid4()
        rec = await repo.create(make_escalation(org=org))
        await repo.resolve(org, rec.id, resolved_at=NOW)
        with pytest.raises(InvalidLifecycleTransition):
            await repo.dismiss(org, rec.id, resolved_at=NOW)

    @pytest.mark.asyncio
    async def test_cross_org_resolve_not_found(self, session):
        repo = SQLAlchemyAutomationEscalationRepository(session)
        org_a, org_b = uuid4(), uuid4()
        rec = await repo.create(make_escalation(org=org_a))
        with pytest.raises(AutomationNotFound):
            await repo.resolve(org_b, rec.id, resolved_at=NOW)

    @pytest.mark.asyncio
    async def test_list_filters(self, session):
        repo = SQLAlchemyAutomationEscalationRepository(session)
        org = uuid4()
        await repo.create(make_escalation(org=org, level=1))
        await repo.create(make_escalation(org=org, level=2))
        assert (await repo.list(org, level=2)).total == 1
        assert (await repo.list(org, status="TRIGGERED")).total == 2


# ===========================================================================
# Job execution repository
# ===========================================================================


class TestJobExecutionRepository:
    @pytest.mark.asyncio
    async def test_create_and_global_lookup(self, session):
        repo = SQLAlchemyAutomationJobExecutionRepository(session)
        org = uuid4()
        rec = await repo.create(make_execution(organization_id=org))
        # global lookup needs no org (UNIQUE(job_key, attempt) ⇒ one row per key)
        assert (await repo.get_by_key_attempt(rec.job_key, 1)).id == rec.id
        assert (await repo.get(org, rec.id)).id == rec.id
        assert await repo.get_system(rec.id) is None  # org row not visible via system path

    @pytest.mark.asyncio
    async def test_duplicate_attempt_conflict_attempt_advance_ok(self, session):
        repo = SQLAlchemyAutomationJobExecutionRepository(session)
        org = uuid4()
        key = f"sla:breach:{uuid4()}"
        await repo.create(make_execution(job_key=key, attempt=1, organization_id=org))
        with pytest.raises(DuplicateCommand):
            await repo.create(make_execution(job_key=key, attempt=1, organization_id=org))
        a2 = await repo.create(make_execution(job_key=key, attempt=2, organization_id=org))
        assert a2.attempt == 2

    @pytest.mark.asyncio
    async def test_global_lookup_no_tenant_leak(self, session):
        """Proof: the global key lookup can only return THE row for that key
        (UNIQUE(job_key, attempt) across all orgs) — tenant-bound paths still
        require org and hide other-org rows."""
        repo = SQLAlchemyAutomationJobExecutionRepository(session)
        org_a, org_b = uuid4(), uuid4()
        key = f"sla:breach:{uuid4()}"
        rec = await repo.create(make_execution(job_key=key, attempt=1, organization_id=org_a))
        found = await repo.get_by_key_attempt(key, 1)
        assert found.organization_id == org_a  # the row IS org A's — no other row exists for the key
        assert await repo.get(org_b, rec.id) is None
        assert (await repo.list(org_b)).total == 0

    @pytest.mark.asyncio
    async def test_find_success_idempotency_check(self, session):
        repo = SQLAlchemyAutomationJobExecutionRepository(session)
        org = uuid4()
        key = f"sla:breach:{uuid4()}"
        a1 = await repo.create(make_execution(job_key=key, attempt=1, organization_id=org))
        await repo.claim(a1.id, worker_id="worker:1", lease_seconds=120, now=NOW)
        await repo.finalize(a1.id, status="SUCCEEDED", completed_at=NOW)
        assert (await repo.find_success(key)).attempt == 1
        await repo.create(make_execution(job_key=key, attempt=2, organization_id=org))
        assert (await repo.find_success(key)).attempt == 1  # ID3: SUCCESS-check still hits

    @pytest.mark.asyncio
    async def test_claim_finalize_flow(self, session):
        repo = SQLAlchemyAutomationJobExecutionRepository(session)
        org = uuid4()
        rec = await repo.create(make_execution(organization_id=org))
        claimed = await repo.claim(rec.id, worker_id="worker:host:1", lease_seconds=120, now=NOW)
        assert claimed.claimed_by == "worker:host:1"
        assert claimed.claim_expires_at == NOW + timedelta(seconds=120)
        assert claimed.status == "CLAIMED"  # claiming transitions PENDING → CLAIMED
        assert claimed.claim_token is not None  # uuid4 claim token minted
        done = await repo.finalize(rec.id, status="SUCCEEDED", completed_at=NOW)
        assert done.status == "SUCCEEDED"

    @pytest.mark.asyncio
    async def test_claim_second_worker_skipped(self, session):
        repo = SQLAlchemyAutomationJobExecutionRepository(session)
        org = uuid4()
        rec = await repo.create(make_execution(organization_id=org))
        assert await repo.claim(rec.id, worker_id="worker:a", lease_seconds=120, now=NOW) is not None
        # another worker within the lease → None (skip, plan §7.2), NOT an error
        assert await repo.claim(rec.id, worker_id="worker:b", lease_seconds=120, now=NOW) is None

    @pytest.mark.asyncio
    async def test_claim_after_lease_expiry_requires_recovery(self, session):
        """An expired CLAIMED row is NOT directly re-claimable (S6 state machine:
        expired claimed/running → ABANDONED|PENDING is a RECOVERY transition, part 3).
        After recovery re-queues the row to PENDING, the next worker claims it."""
        repo = SQLAlchemyAutomationJobExecutionRepository(session)
        org = uuid4()
        rec = await repo.create(make_execution(organization_id=org))
        await repo.claim(rec.id, worker_id="worker:a", lease_seconds=120, now=NOW)
        # simulate lease expiry (worker hung) → direct re-claim is refused
        await force_update(session, AutomationJobExecution, rec.id, claim_expires_at=NOW - timedelta(seconds=1))
        assert await repo.claim(rec.id, worker_id="worker:b", lease_seconds=120, now=NOW) is None
        # recovery (S8, part 3) re-queues the row → now claimable again
        await force_update(session, AutomationJobExecution, rec.id, status="PENDING")
        reclaimed = await repo.claim(rec.id, worker_id="worker:b", lease_seconds=120, now=NOW)
        assert reclaimed.claimed_by == "worker:b"

    @pytest.mark.asyncio
    async def test_finalize_stale_after_terminal(self, session):
        repo = SQLAlchemyAutomationJobExecutionRepository(session)
        org = uuid4()
        rec = await repo.create(make_execution(organization_id=org))
        await repo.claim(rec.id, worker_id="w", lease_seconds=120, now=NOW)
        await repo.finalize(rec.id, status="SUCCEEDED", completed_at=NOW)
        with pytest.raises(InvalidLifecycleTransition):
            await repo.finalize(rec.id, status="RETRYABLE_FAILED", completed_at=NOW)

    @pytest.mark.asyncio
    async def test_list_eligible_retries(self, session):
        repo = SQLAlchemyAutomationJobExecutionRepository(session)
        org = uuid4()
        due1 = await repo.create(
            make_execution(organization_id=org, next_attempt_at=NOW - timedelta(minutes=5))
        )
        await repo.create(make_execution(organization_id=org, next_attempt_at=NOW + timedelta(minutes=5)))  # backoff not elapsed
        claimed = await repo.create(
            make_execution(organization_id=org, next_attempt_at=NOW - timedelta(minutes=5))
        )
        await repo.claim(claimed.id, worker_id="w", lease_seconds=120, now=NOW)  # in lease → excluded
        eligible = await repo.list_eligible_retries(now=NOW)
        assert [e.id for e in eligible] == [due1.id]  # deterministic FIFO (next_attempt_at ASC)

    @pytest.mark.asyncio
    async def test_list_expired_claims(self, session):
        repo = SQLAlchemyAutomationJobExecutionRepository(session)
        org = uuid4()
        rec = await repo.create(make_execution(organization_id=org))
        await repo.claim(rec.id, worker_id="w", lease_seconds=120, now=NOW)
        await force_update(session, AutomationJobExecution, rec.id, claim_expires_at=NOW - timedelta(seconds=1))
        expired = await repo.list_expired_claims(now=NOW)
        assert [e.id for e in expired] == [rec.id]

    @pytest.mark.asyncio
    async def test_history_attempt_desc(self, session):
        repo = SQLAlchemyAutomationJobExecutionRepository(session)
        org = uuid4()
        key = f"sla:breach:{uuid4()}"
        a1 = await repo.create(make_execution(job_key=key, attempt=1, organization_id=org))
        a2 = await repo.create(make_execution(job_key=key, attempt=2, organization_id=org))
        hist = await repo.history(key)
        assert [h.attempt for h in hist.items] == [2, 1]
        assert hist.total == 2

    @pytest.mark.asyncio
    async def test_tenant_vs_system_lists_separate(self, session):
        repo = SQLAlchemyAutomationJobExecutionRepository(session)
        org = uuid4()
        org_row = await repo.create(make_execution(organization_id=org))
        sys_row = await repo.create(make_execution(organization_id=None))  # system job (O6)
        assert [r.id for r in (await repo.list(org)).items] == [org_row.id]
        assert [r.id for r in (await repo.list_system()).items] == [sys_row.id]
        assert await repo.get(org, sys_row.id) is None
        assert await repo.get_system(org_row.id) is None


# ===========================================================================
# Dead-letter repository
# ===========================================================================


class TestDeadLetterRepository:
    @pytest.mark.asyncio
    async def test_create_duplicate_global(self, session):
        repo = SQLAlchemyAutomationDeadLetterRepository(session)
        key = f"sla:breach:{uuid4()}"
        await repo.create(make_dead_letter(job_key=key, organization_id=uuid4()))
        # UNIQUE(job_key) is global — even a different org cannot re-create the key (ID7)
        with pytest.raises(DuplicateCommand):
            await repo.create(make_dead_letter(job_key=key, organization_id=uuid4()))

    @pytest.mark.asyncio
    async def test_find_by_job_key_global(self, session):
        repo = SQLAlchemyAutomationDeadLetterRepository(session)
        org = uuid4()
        key = f"sla:breach:{uuid4()}"
        rec = await repo.create(make_dead_letter(job_key=key, organization_id=org))
        found = await repo.find_by_job_key(key)
        assert found.id == rec.id and found.organization_id == org

    @pytest.mark.asyncio
    async def test_resolve_replay_preserves_org(self, session):
        repo = SQLAlchemyAutomationDeadLetterRepository(session)
        org = uuid4()
        rec = await repo.create(make_dead_letter(organization_id=org))
        resolved = await repo.resolve(
            rec.id, organization_id=org, resolution="RESOLVED",
            resolved_by=None, resolved_at=NOW, replay=True,
            resolution_notes="cause fixed",
        )
        assert resolved.status == "RESOLVED"
        assert resolved.organization_id == org  # org preserved on replay prep (O6)
        assert "[replay-requested" in resolved.resolution_notes

    @pytest.mark.asyncio
    async def test_resolve_system_row(self, session):
        repo = SQLAlchemyAutomationDeadLetterRepository(session)
        rec = await repo.create(make_dead_letter(organization_id=None))  # system job
        resolved = await repo.resolve(rec.id, organization_id=None, resolution="IGNORED", resolved_at=NOW)
        assert resolved.status == "IGNORED"
        assert resolved.organization_id is None

    @pytest.mark.asyncio
    async def test_resolve_scope_confusion_rejected(self, session):
        """System row is not reachable through a tenant-scoped resolve (and vice versa)."""
        repo = SQLAlchemyAutomationDeadLetterRepository(session)
        sys_rec = await repo.create(make_dead_letter(organization_id=None))
        with pytest.raises(AutomationNotFound):
            await repo.resolve(sys_rec.id, organization_id=uuid4(), resolution="RESOLVED", resolved_at=NOW)

    @pytest.mark.asyncio
    async def test_resolve_cas_stale(self, session):
        repo = SQLAlchemyAutomationDeadLetterRepository(session)
        org = uuid4()
        rec = await repo.create(make_dead_letter(organization_id=org))
        await repo.resolve(rec.id, organization_id=org, resolution="RESOLVED", resolved_at=NOW)
        with pytest.raises(InvalidLifecycleTransition):
            await repo.resolve(rec.id, organization_id=org, resolution="IGNORED", resolved_at=NOW)

    @pytest.mark.asyncio
    async def test_cross_org_get_and_resolve(self, session):
        repo = SQLAlchemyAutomationDeadLetterRepository(session)
        org_a, org_b = uuid4(), uuid4()
        rec = await repo.create(make_dead_letter(organization_id=org_a))
        assert await repo.get(org_b, rec.id) is None
        with pytest.raises(AutomationNotFound):
            await repo.resolve(rec.id, organization_id=org_b, resolution="RESOLVED", resolved_at=NOW)

    @pytest.mark.asyncio
    async def test_list_tenant_vs_system(self, session):
        repo = SQLAlchemyAutomationDeadLetterRepository(session)
        org = uuid4()
        await repo.create(make_dead_letter(organization_id=org))
        await repo.create(make_dead_letter(organization_id=None))
        assert (await repo.list(org)).total == 1
        assert (await repo.list_system()).total == 1


# ===========================================================================
# Schedule repository — STRICT system-wide scope model
# ===========================================================================


class TestScheduleRepository:
    @pytest.mark.asyncio
    async def test_create_get_duplicate(self, session):
        repo = SQLAlchemyAutomationScheduleRepository(session)
        rec = await repo.create(make_schedule())
        assert (await repo.get_by_key(rec.schedule_key)).is_active is True
        with pytest.raises(DuplicateCommand):
            await repo.create(make_schedule(key=rec.schedule_key))

    @pytest.mark.asyncio
    async def test_interface_has_no_org_dimension(self):
        """STRICT scope model: NO organization_id parameter anywhere in the
        schedule port — tenant schedules are rejected by construction and there
        is no ambiguous unscoped list (list_system is the only list path)."""
        for name, method in inspect.getmembers(AutomationScheduleRepository, inspect.isfunction):
            params = inspect.signature(method).parameters
            assert "organization_id" not in params, f"{name} must not accept organization_id"
            assert "org" not in params, f"{name} must not accept org"
        list_methods = [
            n for n, m in inspect.getmembers(AutomationScheduleRepository, inspect.isfunction)
            if n.startswith("list")
        ]
        # list_active_due is a due-scan (not a paginated list path); the ONLY
        # paginated list is list_system — no ambiguous unscoped list, no tenant list.
        assert set(list_methods) == {"list_system", "list_active_due"}, (
            f"unexpected list methods: {list_methods}"
        )

    @pytest.mark.asyncio
    async def test_list_system_only_path(self, session):
        repo = SQLAlchemyAutomationScheduleRepository(session)
        a = await repo.create(make_schedule())
        b = await repo.create(make_schedule(schedule_type="CRON", cron_expression="0 9 * * *"))
        page = await repo.list_system()
        assert {s.id for s in page.items} == {a.id, b.id}
        assert (await repo.list_system(is_active=False)).total == 0
        assert (await repo.list_system(schedule_type="CRON")).total == 1

    @pytest.mark.asyncio
    async def test_set_active_cas(self, session):
        repo = SQLAlchemyAutomationScheduleRepository(session)
        rec = await repo.create(make_schedule())
        paused = await repo.set_active(rec.schedule_key, expected=True, is_active=False)
        assert paused.is_active is False
        # stale: expected state already False
        with pytest.raises(InvalidLifecycleTransition):
            await repo.set_active(rec.schedule_key, expected=True, is_active=False)
        # reactivation allowed (not terminal)
        assert (await repo.set_active(rec.schedule_key, expected=False, is_active=True)).is_active is True

    @pytest.mark.asyncio
    async def test_update_next_run_at_cas_coalesce(self, session):
        repo = SQLAlchemyAutomationScheduleRepository(session)
        rec = await repo.create(make_schedule(next_run_at=NOW))
        advanced = await repo.update_next_run_at(
            rec.schedule_key, expected_next_run_at=NOW, next_run_at=NOW + timedelta(minutes=15)
        )
        assert advanced.next_run_at == NOW + timedelta(minutes=15)
        # a second tick with the stale expected value → ConcurrencyConflict (M8 coalesce)
        with pytest.raises(ConcurrencyConflict):
            await repo.update_next_run_at(
                rec.schedule_key, expected_next_run_at=NOW, next_run_at=NOW + timedelta(minutes=30)
            )

    @pytest.mark.asyncio
    async def test_touch_heartbeat(self, session):
        repo = SQLAlchemyAutomationScheduleRepository(session)
        rec = await repo.create(make_schedule())
        beat = await repo.touch_heartbeat(rec.schedule_key, last_run_at=NOW)
        assert beat.last_run_at == NOW

    @pytest.mark.asyncio
    async def test_list_active_due(self, session):
        repo = SQLAlchemyAutomationScheduleRepository(session)
        due = await repo.create(make_schedule(next_run_at=NOW - timedelta(minutes=1)))
        future = await repo.create(make_schedule(next_run_at=NOW + timedelta(hours=1)))
        paused = await repo.create(make_schedule(next_run_at=NOW - timedelta(minutes=1)))
        await repo.set_active(paused.schedule_key, expected=True, is_active=False)
        due_list = await repo.list_active_due(now=NOW)
        assert [s.id for s in due_list] == [due.id]  # paused excluded; deterministic order

    @pytest.mark.asyncio
    async def test_scope_never_changes_after_create(self, session):
        """System-only scope is immutable: no schedule method touches any scope
        attribute (the record has no org field at all), and lifecycle CAS
        updates leave schedule_key/type/handler untouched."""
        repo = SQLAlchemyAutomationScheduleRepository(session)
        rec = await repo.create(make_schedule(next_run_at=NOW))
        assert not hasattr(rec, "organization_id")
        await repo.update_next_run_at(rec.schedule_key, expected_next_run_at=NOW, next_run_at=NOW + timedelta(hours=1))
        await repo.set_active(rec.schedule_key, expected=True, is_active=False)
        final = await repo.get_by_key(rec.schedule_key)
        assert final.schedule_key == rec.schedule_key
        assert final.schedule_type == rec.schedule_type
        assert final.handler == rec.handler

    @pytest.mark.asyncio
    async def test_system_schedule_not_tenant_owned(self, session):
        """No tenant path exists — a 'tenant' cannot own/read a system schedule
        because no org dimension is representable (strict model)."""
        repo = SQLAlchemyAutomationScheduleRepository(session)
        rec = await repo.create(make_schedule())
        # every read path is system-scoped by construction; there is nothing to leak
        assert (await repo.get(rec.id)).id == rec.id
        assert (await repo.get_by_key(rec.schedule_key)).id == rec.id


# ===========================================================================
# Org isolation (aggregate) + transactions + actor fields + contracts
# ===========================================================================


class TestOrgIsolationAggregate:
    @pytest.mark.asyncio
    async def test_all_tenant_tables_org_gated(self, session):
        """One combined negative matrix: org B cannot read or mutate any of
        org A's automation objects (tasks, reminders, escalations, executions,
        dead letters) — I17/O3/I28."""
        org_a, org_b = uuid4(), uuid4()
        task_repo = SQLAlchemyAutomationTaskRepository(session)
        rem_repo = SQLAlchemyAutomationReminderRepository(session)
        esc_repo = SQLAlchemyAutomationEscalationRepository(session)
        ex_repo = SQLAlchemyAutomationJobExecutionRepository(session)
        dl_repo = SQLAlchemyAutomationDeadLetterRepository(session)
        task = await task_repo.create(make_task(org=org_a))
        rem = await rem_repo.create(make_reminder(org=org_a))
        esc = await esc_repo.create(make_escalation(org=org_a))
        ex = await ex_repo.create(make_execution(organization_id=org_a))
        dl = await dl_repo.create(make_dead_letter(organization_id=org_a))
        # reads → None
        assert await task_repo.get(org_b, task.id) is None
        assert await rem_repo.get(org_b, rem.id) is None
        assert await esc_repo.get(org_b, esc.id) is None
        assert await ex_repo.get(org_b, ex.id) is None
        assert await dl_repo.get(org_b, dl.id) is None
        # mutations → AutomationNotFound (404 semantics, never 403)
        for coro in (
            task_repo.claim(org_b, task.id, claimed_at=NOW),
            rem_repo.send(org_b, rem.id, sent_at=NOW),
            esc_repo.resolve(org_b, esc.id, resolved_at=NOW),
            dl_repo.resolve(dl.id, organization_id=org_b, resolution="RESOLVED", resolved_at=NOW),
        ):
            with pytest.raises(AutomationNotFound):
                await coro
        # lists → empty
        assert (await task_repo.list(org_b)).total == 0
        assert (await rem_repo.list(org_b)).total == 0
        assert (await esc_repo.list(org_b)).total == 0
        assert (await ex_repo.list(org_b)).total == 0
        assert (await dl_repo.list(org_b)).total == 0

    @pytest.mark.asyncio
    async def test_orgless_tenant_work_rejected_all_tables(self, session):
        task_repo = SQLAlchemyAutomationTaskRepository(session)
        rem_repo = SQLAlchemyAutomationReminderRepository(session)
        esc_repo = SQLAlchemyAutomationEscalationRepository(session)
        # Records constructed directly with organization_id=None (the factories
        # substitute a fresh UUID for falsy org — intentional).
        orgless_task = TaskRecord(organization_id=None, job_key=f"task:REVIEW:{uuid4()}:s:{uuid4()}", task_type="REVIEW", title="t", trigger_event_type="x")  # type: ignore[arg-type]
        orgless_rem = ReminderRecord(organization_id=None, job_key=f"reminder:SLA_WARNING:{uuid4()}:s:{uuid4()}", reminder_type="SLA_WARNING", send_at=NOW)  # type: ignore[arg-type]
        orgless_esc = EscalationRecord(organization_id=None, job_key=f"escalation:{uuid4()}:s:1:{uuid4()}", level=1)  # type: ignore[arg-type]
        for coro in (
            task_repo.create(orgless_task),
            rem_repo.create(orgless_rem),
            esc_repo.create(orgless_esc),
        ):
            with pytest.raises(MissingOrganization):
                await coro


class TestTransactionBehavior:
    @pytest.mark.asyncio
    async def test_flush_not_commit(self, engine):
        """Repos flush (read-your-writes inside the tx) but never commit:
        rolling back the outer transaction removes the row entirely."""
        org = uuid4()
        async with engine.connect() as conn:
            tx = await conn.begin()
            s = AsyncSession(bind=conn, expire_on_commit=False)
            repo = SQLAlchemyAutomationTaskRepository(s)
            rec = await repo.create(make_task(org=org))
            assert rec.id is not None
            assert await repo.get(org, rec.id) is not None  # visible via flush
            await tx.rollback()
            await s.close()
        async with engine.connect() as conn:
            s2 = AsyncSession(bind=conn, expire_on_commit=False)
            repo2 = SQLAlchemyAutomationTaskRepository(s2)
            assert await repo2.get(org, rec.id) is None  # nothing committed
            await s2.close()

    @pytest.mark.asyncio
    async def test_multi_row_atomic_rollback(self, engine):
        """Task + linked reminder created in one tx: rollback removes BOTH
        (parent-child validation and creation share the same transaction)."""
        org = uuid4()
        async with engine.connect() as conn:
            tx = await conn.begin()
            s = AsyncSession(bind=conn, expire_on_commit=False)
            task_repo = SQLAlchemyAutomationTaskRepository(s)
            rem_repo = SQLAlchemyAutomationReminderRepository(s)
            task = await task_repo.create(make_task(org=org))
            rem = await rem_repo.create(make_reminder(org=org, task_id=task.id))
            assert rem.task_id == task.id
            await tx.rollback()
            await s.close()
        async with engine.connect() as conn:
            s2 = AsyncSession(bind=conn, expire_on_commit=False)
            assert await SQLAlchemyAutomationTaskRepository(s2).get(org, task.id) is None
            assert await SQLAlchemyAutomationReminderRepository(s2).get(org, rem.id) is None
            await s2.close()

    @pytest.mark.asyncio
    async def test_parent_child_validation_in_same_tx(self, session):
        """Cross-org linkage is rejected INSIDE the transaction (no commit
        happens before validation)."""
        task_repo = SQLAlchemyAutomationTaskRepository(session)
        rem_repo = SQLAlchemyAutomationReminderRepository(session)
        org_a, org_b = uuid4(), uuid4()
        task = await task_repo.create(make_task(org=org_a))
        with pytest.raises(OrganizationMismatch):
            await rem_repo.create(make_reminder(org=org_b, task_id=task.id))


class TestSystemActorFields:
    @pytest.mark.asyncio
    async def test_system_actions_need_no_fake_user(self, session):
        """System actions (ADR-054 §2.9) write NULL actor columns — nullable
        FKs + SET NULL mean no SYSTEM_USER_ID row is required in S1. No seed
        migration, no fake membership."""
        org = uuid4()
        task_repo = SQLAlchemyAutomationTaskRepository(session)
        dl_repo = SQLAlchemyAutomationDeadLetterRepository(session)
        task = await task_repo.create(make_task(org=org))
        await task_repo.claim(org, task.id, claimed_at=NOW)
        done = await task_repo.complete(org, task.id, completed_by=None, completed_at=NOW)
        assert done.completed_by is None  # system actor → NULL user FK
        assigned = await task_repo.update_assignment(
            org, task.id, expected_assigned_to=None, assigned_to=None, assigned_at=NOW
        )
        assert assigned.assigned_by is None
        dl = await dl_repo.create(make_dead_letter(organization_id=org))
        resolved = await dl_repo.resolve(
            dl.id, organization_id=org, resolution="RESOLVED", resolved_by=None, resolved_at=NOW
        )
        assert resolved.resolved_by is None  # system resolve → NULL user FK


class TestInterfaceContracts:
    @pytest.mark.asyncio
    async def test_adapters_satisfy_ports(self):
        for adapter, port in (
            (SQLAlchemyAutomationTaskRepository, AutomationTaskRepository),
            (SQLAlchemyAutomationReminderRepository, AutomationReminderRepository),
            (SQLAlchemyAutomationEscalationRepository, AutomationEscalationRepository),
            (SQLAlchemyAutomationJobExecutionRepository, AutomationJobExecutionRepository),
            (SQLAlchemyAutomationDeadLetterRepository, AutomationDeadLetterRepository),
            (SQLAlchemyAutomationScheduleRepository, AutomationScheduleRepository),
        ):
            assert isinstance(adapter, port), f"{adapter.__name__} does not satisfy {port.__name__}"

    def test_page_clamp_bounds(self):
        assert clamp_page(None, None) == (50, 0)
        assert clamp_page(0, -1) == (1, 0)
        assert clamp_page(10_000, 5) == (200, 5)
