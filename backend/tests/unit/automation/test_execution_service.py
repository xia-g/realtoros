"""AutomationExecutionService tests (S6 part 2) — unit (fake deps) + integration
(REAL SQLAlchemy repos + outbox + notification boundary on the SQLite harness).

Unit coverage (fake repository/tx/emitter/audit/DLQ-seam/handler):
- claim → run → success (full path); repeated success idempotent (same token);
  stale claim token → CONFLICT; foreign worker (claimed_by mismatch) → CONFLICT.
- retryable failure schedules attempt+1 (retry_at per R1 policy, history row
  finalized RETRYABLE_FAILED); retry exhaustion → PERMANENTLY_FAILED + DLQ seam;
  permanent failure → PERMANENTLY_FAILED + DLQ seam (same tx).
- unknown handler / unbuildable work / invalid payload → poison (R2).
- transaction rollback on ack failure; outbox-atomicity (emitter failure →
  rollback, no partial writes).
- feature flags: all default OFF; disabled execution never calls the handler;
  disabled claiming returns an explicit empty batch; enabled claiming delegates;
  recovery flag off ⇒ nothing mutates.
- idempotent create_attempt (lookup-first, ID2).

Integration coverage (real rows, real commits):
- claimed reminder execution → notification request EXACTLY once;
  repeated execution of the same claim → NO_OP_IDEMPOTENT_SUCCESS, no duplicate.
- obsolete (CANCELLED) reminder → no notification, terminal success.
- failure window documented: ack lost after the reminder committed → recovery
  re-claim → re-execution is a harmless no-op (still ONE request).
- outbox atomicity: ack-tx rollback removes the execution.* outbox row.
- event_id preservation: emitter re-emission with the same event_id is
  idempotent (ON CONFLICT (id)).
- escalation execution → escalation row + notification request once.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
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

from backend.infrastructure.automation import (  # noqa: E402
    SQLAlchemyAutomationEscalationRepository,
    SQLAlchemyAutomationExecutionEventEmitter,
    SQLAlchemyAutomationJobExecutionRepository,
    SQLAlchemyAutomationReminderRepository,
    SQLAlchemyTransaction,
)
from backend.services.automation.contracts import (  # noqa: E402
    EVENT_ESCALATION_TRIGGERED,
    EVENT_EXECUTION_PERMANENTLY_FAILED,
    EVENT_EXECUTION_RETRY_SCHEDULED,
    EVENT_EXECUTION_STARTED,
    EVENT_EXECUTION_SUCCEEDED,
    EVENT_REMINDER_SENT,
    EscalationTriggeredEvent,
    ExecutionSucceededEvent,
    ReminderSentEvent,
)
from backend.services.automation.domain.enums import (  # noqa: E402
    ExecutionAttemptStatus,
    ReminderStatus,
)
from backend.services.automation.domain.execution import (  # noqa: E402
    ExecutionContext,
    ExecutionHandler,
    ExecutionOutcome,
    ExecutionOutcomeStatus,
    ExecutionWork,
    WorkType,
)
from backend.services.automation.domain.failure import (  # noqa: E402
    FailureClassification,
    HandlerFailure,
    RETRYABLE_FAILURE_CLASSIFICATIONS,
    sanitize_error_summary,
)
from backend.services.automation.domain.primitives import (  # noqa: E402
    CausationId,
    CorrelationId,
    IdempotencyKey,
)
from backend.services.automation.errors import (  # noqa: E402
    AutomationNotFound,
    ConcurrencyConflict,
    DuplicateCommand,
    InvalidLifecycleTransition,
    MissingOrganization,
    OrganizationMismatch,
)
from backend.services.automation.escalation_service import EscalationService  # noqa: E402
from backend.services.automation.execution_service import (  # noqa: E402
    AutomationExecutionService,
    ExecutionFeatureFlags,
    ExecutionRunStatus,
    classify_failure,
)
from backend.services.automation.ports import AuditEntry, NotificationRequest  # noqa: E402
from backend.services.automation.reminder_service import ReminderService  # noqa: E402
from backend.services.automation.repositories import (  # noqa: E402
    ClaimDescriptor,
    EscalationRecord,
    JobExecutionRecord,
    ReminderRecord,
)
from backend.services.organization.domain.models import SYSTEM_USER_ID  # noqa: E402

SYSTEM_UUID = UUID(SYSTEM_USER_ID)

NOW = datetime(2026, 8, 6, 12, 0, 0, tzinfo=timezone.utc)
WORKER = "worker:automation-execution"

#: Sentinel for helpers that must distinguish "not provided" from explicit None.
_MISSING = object()


def utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


class FrozenClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


# ===========================================================================
# Fakes (unit layer)
# ===========================================================================


class _FakeTx:
    """Transaction boundary fake with REAL rollback semantics: commit() snapshots
    the repository state; rollback() restores the last committed snapshot — so a
    failed Tx B visibly undoes its finalize/insert (outbox atomicity)."""

    def __init__(self, repo: _FakeExecutionRepository | None = None) -> None:
        self.commits = 0
        self.rollbacks = 0
        self._repo = repo
        self._checkpoint: dict | None = None

    def _snapshot(self) -> None:
        if self._repo is not None:
            self._checkpoint = {k: v for k, v in self._repo.rows.items()}

    async def commit(self) -> None:
        self.commits += 1
        self._snapshot()

    async def rollback(self) -> None:
        self.rollbacks += 1
        if self._repo is not None and self._checkpoint is not None:
            self._repo.rows = dict(self._checkpoint)


class _RecordingEmitter:
    """ExecutionEventEmitter fake — records successful emissions."""

    def __init__(self) -> None:
        self.events: list[tuple[str, object, str | None, UUID | None]] = []
        self.raise_on: str | None = None

    async def _record(self, kind: str, event: object, causation_id: str | None, event_id: UUID | None) -> None:
        if self.raise_on == kind:
            raise RuntimeError(f"simulated emit failure: {kind}")
        self.events.append((kind, event, causation_id, event_id))

    async def emit_started(self, event, *, causation_id=None, event_id=None):
        await self._record("started", event, causation_id, event_id)

    async def emit_succeeded(self, event, *, causation_id=None, event_id=None):
        await self._record("succeeded", event, causation_id, event_id)

    async def emit_retry_scheduled(self, event, *, causation_id=None, event_id=None):
        await self._record("retry_scheduled", event, causation_id, event_id)

    async def emit_permanently_failed(self, event, *, causation_id=None, event_id=None):
        await self._record("permanently_failed", event, causation_id, event_id)


class _RecordingAudit:
    def __init__(self, *, fail_on_event: str | None = None, fail_once: bool = False) -> None:
        self.entries: list[AuditEntry] = []
        self.fail_on_event = fail_on_event
        self.fail_once = fail_once
        self._armed = True

    async def write(self, entry: AuditEntry) -> None:
        if self.fail_on_event == entry.event_name and self._armed:
            if self.fail_once:
                self._armed = False
            raise RuntimeError(f"simulated audit failure: {entry.event_name}")
        self.entries.append(entry)


class _RecordingDeadLetterWriter:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def move_to_dead_letter(
        self,
        *,
        job_key,
        job_type,
        last_error,
        last_error_type,
        max_attempts=3,
        organization_id=None,
        execution_id=None,
        execution_key=None,
        work_id=None,
        attempt=None,
    ):
        self.calls.append(
            dict(
                job_key=job_key,
                job_type=job_type,
                last_error=last_error,
                last_error_type=last_error_type,
                max_attempts=max_attempts,
                organization_id=organization_id,
                execution_id=execution_id,
                execution_key=execution_key,
                work_id=work_id,
                attempt=attempt,
            )
        )
        return uuid4()


class _StubHandler:
    """ExecutionHandler fake — returns a preset outcome or raises."""

    def __init__(self, outcome: ExecutionOutcome | None = None, exc: Exception | None = None) -> None:
        self.outcome = outcome or ExecutionOutcome.succeeded()
        self.exc = exc
        self.calls: list[tuple[ExecutionWork, ExecutionContext]] = []

    async def execute(self, work: ExecutionWork, context: ExecutionContext) -> ExecutionOutcome:
        self.calls.append((work, context))
        if self.exc is not None:
            raise self.exc
        return self.outcome


class _FakeExecutionRepository:
    """In-memory AutomationJobExecutionRepository with real CAS semantics."""

    def __init__(self, rows: list[JobExecutionRecord] | None = None) -> None:
        self.rows: dict[UUID, JobExecutionRecord] = {r.id: r for r in rows} if rows else {}
        self.mark_running_calls = 0
        self.claim_calls: list[tuple] = []

    def _put(self, record: JobExecutionRecord) -> JobExecutionRecord:
        self.rows[record.id] = record
        return record

    async def create(self, record: JobExecutionRecord) -> JobExecutionRecord:
        for r in self.rows.values():
            if r.job_key == record.job_key and r.attempt == record.attempt:
                raise DuplicateCommand(f"{record.job_key}#{record.attempt}")
        rec = replace(record, id=record.id or uuid4())
        return self._put(rec)

    async def get_by_key_attempt(self, job_key: str, attempt: int) -> JobExecutionRecord | None:
        for r in self.rows.values():
            if r.job_key == job_key and r.attempt == attempt:
                return r
        return None

    async def find_success(self, job_key: str) -> JobExecutionRecord | None:
        for r in sorted(self.rows.values(), key=lambda x: x.attempt):
            if r.job_key == job_key and r.status == ExecutionAttemptStatus.SUCCEEDED.value:
                return r
        return None

    async def get(self, organization_id: UUID, execution_id: UUID) -> JobExecutionRecord | None:
        r = self.rows.get(execution_id)
        if r is not None and r.organization_id == organization_id:
            return r
        return None

    async def get_system(self, execution_id: UUID) -> JobExecutionRecord | None:
        r = self.rows.get(execution_id)
        if r is not None and r.organization_id is None:
            return r
        return None

    async def mark_running(self, execution_id, *, claim_token, worker_id, started_at):
        self.mark_running_calls += 1
        r = self.rows.get(execution_id)
        if r is None:
            return None
        if (
            r.status == ExecutionAttemptStatus.CLAIMED.value
            and r.claim_token == claim_token
            and r.claimed_by == worker_id
        ):
            return self._put(replace(r, status=ExecutionAttemptStatus.RUNNING.value, started_at=started_at))
        return None

    async def finalize(self, execution_id, *, status, completed_at, next_attempt_at=None, error_message=None, error_type=None):
        r = self.rows.get(execution_id)
        if r is None:
            raise AutomationNotFound("automation_job_execution", execution_id)
        if r.status not in (ExecutionAttemptStatus.CLAIMED.value, ExecutionAttemptStatus.RUNNING.value):
            raise InvalidLifecycleTransition("automation_job_execution", r.status, status)
        return self._put(
            replace(
                r,
                status=status,
                completed_at=completed_at,
                next_attempt_at=next_attempt_at,
                error_message=error_message,
                error_type=error_type,
            )
        )

    async def claim_due_work(self, batch_size, worker_id, *, lease_seconds, now=None):
        self.claim_calls.append((batch_size, worker_id, lease_seconds, now))
        return []


def make_claim(
    *,
    execution_id: UUID | None = None,
    job_key: str | None = None,
    attempt: int = 1,
    work_type: str = "reminder_trigger",
    work_id: str | None | object = _MISSING,
    org: UUID | None = None,
    token: str = "tok-1",
    claimed_by: str = WORKER,
) -> ClaimDescriptor:
    jk = job_key or f"reminder:SLA_WARNING:{uuid4()}:stage:x"
    if work_id is _MISSING:
        work_id = str(uuid4())
    return ClaimDescriptor(
        execution_id=execution_id or uuid4(),
        execution_key=f"{jk}#{attempt}",
        work_type=work_type,
        work_id=work_id,
        attempt=attempt,
        scheduled_for=NOW - timedelta(minutes=5),
        organization_id=org,
        claim_token=token,
        claimed_by=claimed_by,
        claim_expires_at=NOW + timedelta(minutes=5),
    )


def make_claimed_row(
    *,
    job_key: str | None = None,
    attempt: int = 1,
    work_id: str | None = None,
    org: UUID | None = None,
    token: str = "tok-1",
    claimed_by: str = WORKER,
    status: str = ExecutionAttemptStatus.CLAIMED.value,
    job_type: str = "reminder_trigger",
    completed_at: datetime | None = None,
) -> JobExecutionRecord:
    return JobExecutionRecord(
        id=uuid4(),
        job_key=job_key or f"reminder:SLA_WARNING:{uuid4()}:stage:x",
        attempt=attempt,
        job_type=job_type,
        organization_id=org,
        work_id=work_id or str(uuid4()),
        status=status,
        completed_at=completed_at,
        next_attempt_at=NOW - timedelta(minutes=5),
        claimed_by=claimed_by,
        claim_token=token,
        claimed_at=NOW,
        claim_expires_at=NOW + timedelta(minutes=5),
    )


def make_service(
    *,
    repo: _FakeExecutionRepository | None = None,
    flags: ExecutionFeatureFlags | None = None,
    handler: ExecutionHandler | None = None,
    work_registry=None,
    dead_letter_writer=None,
    reminder_service=None,
    audit: _RecordingAudit | None = None,
    worker_id: str = WORKER,
) -> tuple[AutomationExecutionService, _FakeTx, _RecordingEmitter, _RecordingAudit]:
    repo = repo or _FakeExecutionRepository()
    tx = _FakeTx(repo=repo)
    emitter = _RecordingEmitter()
    audit = audit or _RecordingAudit()
    # Unit tests exercise the ENABLED path by default; feature-flag tests pass
    # their own flags explicitly.
    flags = flags if flags is not None else ExecutionFeatureFlags(execution_enabled=True)
    handler_instances = {WorkType.REMINDER_TRIGGER: handler} if handler is not None else None
    svc = AutomationExecutionService(
        execution_repository=repo,
        transaction=tx,
        event_emitter=emitter,
        audit_writer=audit,
        clock=FrozenClock(NOW),
        worker_id=worker_id,
        work_registry=work_registry,
        reminder_service=reminder_service,
        escalation_service=None,
        handler_instances=handler_instances,
        dead_letter_writer=dead_letter_writer,
        feature_flags=flags,
    )
    return svc, tx, emitter, audit


# ===========================================================================
# Failure classification + sanitization
# ===========================================================================


class TestClassifyFailure:
    def test_handler_failure_classification_passthrough(self) -> None:
        exc = HandlerFailure(classification=FailureClassification.TIMEOUT, error_code="T", summary="s")
        assert classify_failure(exc) is FailureClassification.TIMEOUT

    def test_concurrency_conflict_maps_to_retryable(self) -> None:
        exc = ConcurrencyConflict("automation_job_execution", uuid4())
        assert classify_failure(exc) is FailureClassification.CONCURRENCY_CONFLICT

    def test_timeout_and_connection_errors_are_transient(self) -> None:
        assert classify_failure(TimeoutError("slow")) is FailureClassification.TIMEOUT
        assert classify_failure(ConnectionError("down")) is FailureClassification.TRANSIENT_DEPENDENCY

    def test_org_and_not_found_are_permanent(self) -> None:
        assert classify_failure(OrganizationMismatch(uuid4(), uuid4())) is FailureClassification.ORGANIZATION_MISMATCH
        assert classify_failure(MissingOrganization()) is FailureClassification.ORGANIZATION_MISMATCH
        assert classify_failure(AutomationNotFound("x", uuid4())) is FailureClassification.MISSING_SOURCE

    def test_sqlalchemy_operational_error_is_transient_database(self) -> None:
        class _FakeOperationalError(Exception):
            pass

        _FakeOperationalError.__module__ = "sqlalchemy.exc"
        assert classify_failure(_FakeOperationalError("lock timeout")) is FailureClassification.TRANSIENT_DATABASE

    def test_unexpected_exception_is_unknown_poison(self) -> None:
        assert classify_failure(ValueError("boom")) is FailureClassification.UNKNOWN

    def test_retryable_allowlist_is_not_everything(self) -> None:
        assert FailureClassification.TRANSIENT_DATABASE in RETRYABLE_FAILURE_CLASSIFICATIONS
        assert FailureClassification.INVALID_PAYLOAD not in RETRYABLE_FAILURE_CLASSIFICATIONS
        assert FailureClassification.UNKNOWN not in RETRYABLE_FAILURE_CLASSIFICATIONS
        assert FailureClassification.ORGANIZATION_MISMATCH not in RETRYABLE_FAILURE_CLASSIFICATIONS


class TestSanitizeErrorSummary:
    def test_none_and_blank_collapse_to_none(self) -> None:
        assert sanitize_error_summary(None) is None
        assert sanitize_error_summary("   ") is None
        assert sanitize_error_summary("") is None

    def test_long_summary_truncated_with_ellipsis(self) -> None:
        long = "x" * 10_000
        out = sanitize_error_summary(long)
        assert out is not None
        assert len(out) <= 500
        assert out.endswith("…")

    def test_short_summary_untouched(self) -> None:
        assert sanitize_error_summary("  boom  ") == "boom"


# ===========================================================================
# execute_claimed_work — unit (fake deps)
# ===========================================================================


class TestExecuteClaimedWork:
    @pytest.mark.asyncio
    async def test_full_path_claim_run_success(self) -> None:
        org = uuid4()
        row = make_claimed_row(org=org)
        repo = _FakeExecutionRepository([row])
        handler = _StubHandler()
        svc, tx, emitter, audit = make_service(repo=repo, handler=handler)
        claim = make_claim(execution_id=row.id, job_key=row.job_key, work_id=row.work_id, org=org)

        result = await svc.execute_claimed_work(claim)

        assert result.status is ExecutionRunStatus.SUCCEEDED
        assert result.execution_id == row.id
        assert repo.rows[row.id].status == ExecutionAttemptStatus.SUCCEEDED.value
        assert len(handler.calls) == 1  # handler ran exactly once, outside the execution tx
        kinds = [k for k, *_ in emitter.events]
        assert kinds == ["started", "succeeded"]
        names = [e.event_name for e in audit.entries]
        assert EVENT_EXECUTION_STARTED in names and EVENT_EXECUTION_SUCCEEDED in names
        assert tx.commits == 2  # Tx A (mark running) + Tx B (ack)
        assert tx.rollbacks == 0

    @pytest.mark.asyncio
    async def test_repeated_success_same_token_is_idempotent_noop(self) -> None:
        """Re-acking an already-SUCCEEDED attempt with the same claim token is an
        idempotent success — no handler, no event, no write (ID3)."""
        org = uuid4()
        row = make_claimed_row(org=org, status=ExecutionAttemptStatus.SUCCEEDED.value, completed_at=NOW)
        repo = _FakeExecutionRepository([row])
        handler = _StubHandler()
        svc, tx, emitter, audit = make_service(repo=repo, handler=handler)
        claim = make_claim(execution_id=row.id, job_key=row.job_key, work_id=row.work_id, org=org)

        result = await svc.execute_claimed_work(claim)

        assert result.status is ExecutionRunStatus.NO_OP_IDEMPOTENT_SUCCESS
        assert len(handler.calls) == 0
        assert emitter.events == []  # no new events on the idempotent re-ack
        assert audit.entries == []
        assert tx.commits == 0 and tx.rollbacks == 0

    @pytest.mark.asyncio
    async def test_stale_claim_token_rejected_conflict(self) -> None:
        org = uuid4()
        row = make_claimed_row(org=org, token="other-token")  # row holds a DIFFERENT token
        repo = _FakeExecutionRepository([row])
        handler = _StubHandler()
        svc, tx, emitter, audit = make_service(repo=repo, handler=handler)
        claim = make_claim(execution_id=row.id, job_key=row.job_key, work_id=row.work_id, org=org, token="tok-1")

        result = await svc.execute_claimed_work(claim)

        assert result.status is ExecutionRunStatus.CONFLICT
        assert len(handler.calls) == 0
        assert repo.rows[row.id].status == ExecutionAttemptStatus.CLAIMED.value  # untouched
        assert emitter.events == [] and tx.commits == 0

    @pytest.mark.asyncio
    async def test_claim_from_another_worker_rejected(self) -> None:
        """A claim receipt held by worker B cannot be executed by worker A
        (mark_running CASes on claimed_by — I22 lease proof)."""
        org = uuid4()
        row = make_claimed_row(org=org, token="tok-1", claimed_by="worker:other")
        repo = _FakeExecutionRepository([row])
        handler = _StubHandler()
        svc, tx, emitter, audit = make_service(repo=repo, handler=handler, worker_id=WORKER)
        claim = make_claim(
            execution_id=row.id, job_key=row.job_key, work_id=row.work_id, org=org, token="tok-1",
            claimed_by="worker:other",
        )

        result = await svc.execute_claimed_work(claim)

        assert result.status is ExecutionRunStatus.CONFLICT
        assert len(handler.calls) == 0
        assert repo.rows[row.id].status == ExecutionAttemptStatus.CLAIMED.value

    @pytest.mark.asyncio
    async def test_retryable_failure_schedules_attempt_plus_one(self) -> None:
        org = uuid4()
        row = make_claimed_row(org=org)
        repo = _FakeExecutionRepository([row])
        outcome = ExecutionOutcome.failure(
            FailureClassification.TRANSIENT_DATABASE, error_code="DB_DOWN", error_summary="connection lost"
        )
        svc, tx, emitter, audit = make_service(repo=repo, handler=_StubHandler(outcome=outcome))
        claim = make_claim(execution_id=row.id, job_key=row.job_key, work_id=row.work_id, org=org)

        result = await svc.execute_claimed_work(claim)

        assert result.status is ExecutionRunStatus.RETRYABLE_FAILED
        assert result.retry_at == NOW + timedelta(seconds=60)  # R1: first retry +1 min
        history = repo.rows[row.id]
        assert history.status == ExecutionAttemptStatus.RETRYABLE_FAILED.value
        assert history.next_attempt_at is None  # history row never re-claimable (R5)
        assert history.error_message == "connection lost"
        assert history.error_type == FailureClassification.TRANSIENT_DATABASE.value
        # attempt 2 row created in the SAME tx with retry_at.
        a2 = await repo.get_by_key_attempt(row.job_key, 2)
        assert a2 is not None and a2.status == ExecutionAttemptStatus.PENDING.value
        assert a2.next_attempt_at == result.retry_at
        kinds = [k for k, *_ in emitter.events]
        assert kinds == ["started", "retry_scheduled"]
        assert tx.commits == 2 and tx.rollbacks == 0

    @pytest.mark.asyncio
    async def test_retry_exhaustion_goes_permanent_with_dlq(self) -> None:
        """R1: max 3 attempts → the 3rd failure is exhausted → R2 poison + DLQ."""
        org = uuid4()
        row = make_claimed_row(org=org, attempt=3)
        repo = _FakeExecutionRepository([row])
        outcome = ExecutionOutcome.failure(
            FailureClassification.TRANSIENT_DATABASE, error_code="DB_DOWN", error_summary="still down"
        )
        dlq = _RecordingDeadLetterWriter()
        svc, tx, emitter, audit = make_service(repo=repo, handler=_StubHandler(outcome=outcome), dead_letter_writer=dlq)
        claim = make_claim(execution_id=row.id, job_key=row.job_key, work_id=row.work_id, org=org, attempt=3)

        result = await svc.execute_claimed_work(claim)

        assert result.status is ExecutionRunStatus.PERMANENTLY_FAILED
        assert result.failure_classification == FailureClassification.TRANSIENT_DATABASE.value
        assert repo.rows[row.id].status == ExecutionAttemptStatus.PERMANENTLY_FAILED.value
        assert len(dlq.calls) == 1
        assert dlq.calls[0]["job_key"].value == row.job_key
        assert dlq.calls[0]["job_type"] == "reminder_trigger"
        assert dlq.calls[0]["last_error"] == "still down"
        assert dlq.calls[0]["last_error_type"] == FailureClassification.TRANSIENT_DATABASE.value
        assert dlq.calls[0]["max_attempts"] == 3
        assert dlq.calls[0]["organization_id"] == org
        kinds = [k for k, *_ in emitter.events]
        assert kinds == ["started", "permanently_failed"]

    @pytest.mark.asyncio
    async def test_permanent_failure_poison_with_dlq_seam(self) -> None:
        org = uuid4()
        row = make_claimed_row(org=org)
        repo = _FakeExecutionRepository([row])
        outcome = ExecutionOutcome.failure(
            FailureClassification.INVALID_PAYLOAD, error_code="BAD_PAYLOAD", error_summary="garbage"
        )
        dlq = _RecordingDeadLetterWriter()
        svc, tx, emitter, audit = make_service(repo=repo, handler=_StubHandler(outcome=outcome), dead_letter_writer=dlq)
        claim = make_claim(execution_id=row.id, job_key=row.job_key, work_id=row.work_id, org=org)

        result = await svc.execute_claimed_work(claim)

        assert result.status is ExecutionRunStatus.PERMANENTLY_FAILED
        assert result.failure_classification == FailureClassification.INVALID_PAYLOAD.value
        assert repo.rows[row.id].status == ExecutionAttemptStatus.PERMANENTLY_FAILED.value
        assert repo.rows[row.id].error_type == FailureClassification.INVALID_PAYLOAD.value
        assert len(dlq.calls) == 1

    @pytest.mark.asyncio
    async def test_no_dlq_writer_wired_skips_seam(self) -> None:
        """Part 3 wires the DeadLetterWriter; without it the poison ack still commits."""
        org = uuid4()
        row = make_claimed_row(org=org)
        repo = _FakeExecutionRepository([row])
        outcome = ExecutionOutcome.failure(FailureClassification.UNKNOWN, error_code="X", error_summary="x")
        svc, tx, emitter, audit = make_service(repo=repo, handler=_StubHandler(outcome=outcome))
        claim = make_claim(execution_id=row.id, job_key=row.job_key, work_id=row.work_id, org=org)

        result = await svc.execute_claimed_work(claim)

        assert result.status is ExecutionRunStatus.PERMANENTLY_FAILED
        assert repo.rows[row.id].status == ExecutionAttemptStatus.PERMANENTLY_FAILED.value
        assert tx.commits == 2  # ack committed without the DLQ writer

    @pytest.mark.asyncio
    async def test_unknown_handler_is_poison(self) -> None:
        """No handler wired for the work type → UNKNOWN classification → R2 poison."""
        org = uuid4()
        row = make_claimed_row(org=org)
        repo = _FakeExecutionRepository([row])
        dlq = _RecordingDeadLetterWriter()
        svc, tx, emitter, audit = make_service(
            repo=repo,
            work_registry={WorkType.REMINDER_TRIGGER: None},  # registry entry unwired
            dead_letter_writer=dlq,
        )
        claim = make_claim(execution_id=row.id, job_key=row.job_key, work_id=row.work_id, org=org)

        result = await svc.execute_claimed_work(claim)

        assert result.status is ExecutionRunStatus.PERMANENTLY_FAILED
        assert result.failure_classification == FailureClassification.UNKNOWN.value
        assert repo.rows[row.id].status == ExecutionAttemptStatus.PERMANENTLY_FAILED.value
        assert len(dlq.calls) == 1

    @pytest.mark.asyncio
    async def test_unbuildable_claim_unknown_work_type_poisoned(self) -> None:
        org = uuid4()
        row = make_claimed_row(org=org, job_type="arbitrary_type")
        repo = _FakeExecutionRepository([row])
        svc, tx, emitter, audit = make_service(repo=repo)
        claim = make_claim(execution_id=row.id, job_key=row.job_key, work_id=row.work_id, org=org, work_type="arbitrary_type")

        result = await svc.execute_claimed_work(claim)

        # The descriptor cannot even be built → poisoned via the normal ack path.
        assert result.status is ExecutionRunStatus.PERMANENTLY_FAILED
        assert result.failure_classification == FailureClassification.UNKNOWN.value
        assert repo.rows[row.id].status == ExecutionAttemptStatus.PERMANENTLY_FAILED.value

    @pytest.mark.asyncio
    async def test_invalid_payload_no_work_id_poisoned(self) -> None:
        org = uuid4()
        row = make_claimed_row(org=org)
        repo = _FakeExecutionRepository([row])
        svc, tx, emitter, audit = make_service(repo=repo)
        claim = make_claim(execution_id=row.id, job_key=row.job_key, org=org, work_id=None)

        result = await svc.execute_claimed_work(claim)

        assert result.status is ExecutionRunStatus.PERMANENTLY_FAILED
        assert result.failure_classification == FailureClassification.INVALID_PAYLOAD.value
        assert repo.rows[row.id].status == ExecutionAttemptStatus.PERMANENTLY_FAILED.value

    @pytest.mark.asyncio
    async def test_ack_failure_rolls_back(self) -> None:
        """A failure in Tx B (the ack) → rollback + propagate; Tx A stays committed."""
        org = uuid4()
        row = make_claimed_row(org=org)
        repo = _FakeExecutionRepository([row])
        svc, tx, emitter, audit = make_service(repo=repo, handler=_StubHandler())
        emitter.raise_on = "succeeded"  # outbox write fails during the ack
        claim = make_claim(execution_id=row.id, job_key=row.job_key, work_id=row.work_id, org=org)

        with pytest.raises(RuntimeError, match="emit failure"):
            await svc.execute_claimed_work(claim)

        assert tx.commits == 1  # Tx A committed
        assert tx.rollbacks == 1  # Tx B rolled back — no partial ack
        assert repo.rows[row.id].status == ExecutionAttemptStatus.RUNNING.value  # ack not persisted
        assert [k for k, *_ in emitter.events] == ["started"]

    @pytest.mark.asyncio
    async def test_outbox_atomicity_emitter_failure_rolls_back_ack(self) -> None:
        """The execution.* outbox row is written in the SAME tx as the finalize —
        a failed emit rolls the whole ack back (no finalize without event)."""
        org = uuid4()
        row = make_claimed_row(org=org)
        repo = _FakeExecutionRepository([row])
        svc, tx, emitter, audit = make_service(repo=repo, handler=_StubHandler())
        emitter.raise_on = "permanently_failed"
        claim = make_claim(execution_id=row.id, job_key=row.job_key, work_id=row.work_id, org=org)
        handler = _StubHandler(outcome=ExecutionOutcome.failure(FailureClassification.UNKNOWN))
        svc, tx, emitter, audit = make_service(repo=repo, handler=handler)
        emitter.raise_on = "permanently_failed"

        with pytest.raises(RuntimeError, match="emit failure"):
            await svc.execute_claimed_work(claim)

        assert tx.rollbacks == 1
        assert repo.rows[row.id].status == ExecutionAttemptStatus.RUNNING.value  # finalize rolled back


class TestFeatureFlags:
    @pytest.mark.asyncio
    async def test_all_flags_default_off(self) -> None:
        flags = ExecutionFeatureFlags()
        assert flags.execution_enabled is False
        assert flags.claiming_enabled is False
        assert flags.recovery_enabled is False

    @pytest.mark.asyncio
    async def test_disabled_execution_touches_nothing(self) -> None:
        """automation.execution OFF → DISABLED result; no handler, no row mutation."""
        org = uuid4()
        row = make_claimed_row(org=org)
        repo = _FakeExecutionRepository([row])
        handler = _StubHandler()
        svc, tx, emitter, audit = make_service(repo=repo, handler=handler, flags=ExecutionFeatureFlags())
        claim = make_claim(execution_id=row.id, job_key=row.job_key, work_id=row.work_id, org=org)

        result = await svc.execute_claimed_work(claim)

        assert result.status is ExecutionRunStatus.DISABLED
        assert result.execution_id == row.id
        assert handler.calls == []
        assert repo.rows[row.id].status == ExecutionAttemptStatus.CLAIMED.value  # untouched
        assert repo.mark_running_calls == 0
        assert emitter.events == [] and tx.commits == 0 and tx.rollbacks == 0

    @pytest.mark.asyncio
    async def test_disabled_claiming_returns_explicit_empty_batch(self) -> None:
        repo = _FakeExecutionRepository()
        svc, tx, emitter, audit = make_service(repo=repo, flags=ExecutionFeatureFlags(claiming_enabled=False))
        assert await svc.claim_due(10, lease_seconds=120, now=NOW) == []
        assert repo.claim_calls == []  # no delegation, no row mutation

    @pytest.mark.asyncio
    async def test_enabled_claiming_delegates_to_repository(self) -> None:
        repo = _FakeExecutionRepository()
        svc, tx, emitter, audit = make_service(repo=repo, flags=ExecutionFeatureFlags(claiming_enabled=True))
        await svc.claim_due(10, lease_seconds=120, now=NOW)
        assert repo.claim_calls == [(10, WORKER, 120, NOW)]

    @pytest.mark.asyncio
    async def test_recovery_flag_off_never_mutates_rows(self) -> None:
        """automation.recovery is a part-3 gate; with it OFF nothing mutates rows."""
        org = uuid4()
        row = make_claimed_row(org=org)
        repo = _FakeExecutionRepository([row])
        flags = ExecutionFeatureFlags(claiming_enabled=True)  # recovery still off
        svc, tx, emitter, audit = make_service(repo=repo, flags=flags)
        assert svc.recovery_enabled is False
        await svc.claim_due(10, lease_seconds=120, now=NOW)  # claim path only
        assert repo.rows[row.id].status == ExecutionAttemptStatus.CLAIMED.value  # nothing else touched


class TestCreateAttempt:
    @pytest.mark.asyncio
    async def test_create_attempt_creates_pending_row(self) -> None:
        repo = _FakeExecutionRepository()
        svc, tx, emitter, audit = make_service(repo=repo)
        work = ExecutionWork(
            work_type=WorkType.REMINDER_TRIGGER,
            work_id=str(uuid4()),
            organization_id=uuid4(),
            scheduled_for=NOW,
            idempotency_key=IdempotencyKey(f"reminder:SLA_WARNING:{uuid4()}:stage:x"),
        )
        record = await svc.create_attempt(work)
        assert record.job_key == work.idempotency_key.value
        assert record.attempt == 1
        assert record.status == ExecutionAttemptStatus.PENDING.value
        assert record.next_attempt_at == NOW

    @pytest.mark.asyncio
    async def test_create_attempt_idempotent_returns_existing(self) -> None:
        repo = _FakeExecutionRepository()
        svc, tx, emitter, audit = make_service(repo=repo)
        work = ExecutionWork(
            work_type=WorkType.REMINDER_TRIGGER,
            work_id=str(uuid4()),
            organization_id=uuid4(),
            scheduled_for=NOW,
            idempotency_key=IdempotencyKey(f"reminder:SLA_WARNING:{uuid4()}:stage:x"),
        )
        first = await svc.create_attempt(work)
        second = await svc.create_attempt(work)
        assert second.id == first.id  # stable duplicate result (ID2/ID5)
        assert len(repo.rows) == 1  # no second insert


# ===========================================================================
# Integration harness (REAL SQLAlchemy repos + outbox + notification boundary)
# ===========================================================================

AUTOMATION_TABLES = [
    AutomationTask.__table__,
    AutomationReminder.__table__,
    AutomationEscalation.__table__,
    AutomationJobExecution.__table__,
    AutomationDeadLetter.__table__,
    AutomationSchedule.__table__,
]

OUTBOX_DDL = """
CREATE TABLE event_outbox (
    id              VARCHAR(36) NOT NULL UNIQUE,
    event_type      VARCHAR(100) NOT NULL,
    aggregate_type  VARCHAR(50) NOT NULL,
    aggregate_id    VARCHAR(255) NOT NULL,
    payload         TEXT NOT NULL,
    metadata        TEXT NOT NULL,
    created_at      DATETIME,
    published_at    DATETIME,
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
)
"""

NOTIFICATION_REQUESTS_DDL = """
CREATE TABLE notification_requests (
    id                    VARCHAR(36) NOT NULL UNIQUE,
    notification_type     VARCHAR(50) NOT NULL,
    organization_id       VARCHAR(36),
    user_id               VARCHAR(36),
    source_aggregate_type VARCHAR(50),
    source_aggregate_id   VARCHAR(36),
    deal_id               VARCHAR(36),
    task_id               VARCHAR(36),
    workflow_id           VARCHAR(36),
    template_key          VARCHAR(100),
    dedup_key             VARCHAR(255),
    causation_id          VARCHAR(255),
    correlation_id        VARCHAR(255),
    requested_at          DATETIME,
    created_at            DATETIME
)
"""


class _SqlAlchemyOutboxEmitter:
    producer = "automation-test"

    def __init__(self, session: AsyncSession, *, aggregate_type: str) -> None:
        self._session = session
        self._aggregate_type = aggregate_type

    async def _emit(self, event_type: str, event: object, *, causation_id: str | None, aggregate_id: UUID) -> None:
        eid = uuid4()
        metadata = {
            "event_version": 1,
            "producer": self.producer,
            "aggregate_type": self._aggregate_type,
            "correlation_id": getattr(event, "correlation_id", None),
            "causation_id": causation_id,
        }
        await self._session.execute(
            text(
                """
                INSERT INTO event_outbox (
                    id, event_type, aggregate_type, aggregate_id,
                    payload, metadata, status
                ) VALUES (
                    :id, :event_type, :aggregate_type, :aggregate_id,
                    :payload, :metadata, 'pending'
                )
                ON CONFLICT (id) DO UPDATE
                SET status = 'pending',
                    payload = EXCLUDED.payload,
                    metadata = EXCLUDED.metadata
                """
            ),
            {
                "id": str(eid),
                "event_type": event_type,
                "aggregate_type": self._aggregate_type,
                "aggregate_id": str(aggregate_id),
                "payload": json.dumps(asdict(event), sort_keys=True, default=str),
                "metadata": json.dumps(metadata, sort_keys=True, default=str),
            },
        )


class ReminderOutboxEmitter(_SqlAlchemyOutboxEmitter):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, aggregate_type="AutomationReminder")

    async def emit_sent(self, event: ReminderSentEvent, *, causation_id: str | None = None) -> None:
        await self._emit(EVENT_REMINDER_SENT, event, causation_id=causation_id, aggregate_id=event.reminder_id)


class EscalationOutboxEmitter(_SqlAlchemyOutboxEmitter):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, aggregate_type="AutomationEscalation")

    async def emit_triggered(self, event: EscalationTriggeredEvent, *, causation_id: str | None = None) -> None:
        await self._emit(EVENT_ESCALATION_TRIGGERED, event, causation_id=causation_id, aggregate_id=event.escalation_id)


class SqlAlchemyNotificationGateway:
    """NotificationGateway over a real transactional ``notification_requests`` row."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_request(self, request: NotificationRequest) -> UUID:
        rid = uuid4()
        await self._session.execute(
            text(
                """
                INSERT INTO notification_requests (
                    id, notification_type, organization_id, user_id,
                    source_aggregate_type, source_aggregate_id, deal_id, task_id,
                    workflow_id, template_key, dedup_key, causation_id,
                    correlation_id, requested_at, created_at
                ) VALUES (
                    :id, :notification_type, :organization_id, :user_id,
                    :source_aggregate_type, :source_aggregate_id, :deal_id, :task_id,
                    :workflow_id, :template_key, :dedup_key, :causation_id,
                    :correlation_id, :requested_at, :created_at
                )
                """
            ),
            {
                "id": str(rid),
                "notification_type": request.notification_type,
                "organization_id": str(request.organization_id) if request.organization_id else None,
                "user_id": str(request.user_id) if request.user_id else None,
                "source_aggregate_type": request.source_aggregate_type,
                "source_aggregate_id": str(request.source_aggregate_id) if request.source_aggregate_id else None,
                "deal_id": str(request.deal_id) if request.deal_id else None,
                "task_id": str(request.task_id) if request.task_id else None,
                "workflow_id": str(request.workflow_id) if request.workflow_id else None,
                "template_key": request.template_key,
                "dedup_key": request.dedup_key,
                "causation_id": request.causation_id,
                "correlation_id": request.correlation_id,
                "requested_at": request.requested_at.isoformat() if request.requested_at else None,
                "created_at": NOW.isoformat(),
            },
        )
        return rid


@dataclass
class ExecStack:
    engine: object
    session: AsyncSession
    service: AutomationExecutionService
    reminders: ReminderService
    escalations: EscalationService
    gateway: SqlAlchemyNotificationGateway
    execution_emitter: SQLAlchemyAutomationExecutionEventEmitter
    audit: _RecordingAudit
    clock: FrozenClock


@pytest_asyncio.fixture
async def exec_engine(tmp_path):
    automation_db = tmp_path / "automation_exec.db"
    eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/exec_main.db", poolclass=NullPool)

    @event.listens_for(eng.sync_engine, "connect")
    def _attach_automation(dbapi_conn, _record):  # noqa: ARG001
        dbapi_conn.execute(f"ATTACH DATABASE '{automation_db}' AS automation")

    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=AUTOMATION_TABLES))
        await conn.execute(text(OUTBOX_DDL))
        await conn.execute(text(NOTIFICATION_REQUESTS_DDL))
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def stack(exec_engine) -> ExecStack:
    session = AsyncSession(bind=exec_engine, expire_on_commit=False)
    tx = SQLAlchemyTransaction(session)
    clock = FrozenClock(NOW)
    audit = _RecordingAudit()

    exec_repo = SQLAlchemyAutomationJobExecutionRepository(session)
    execution_emitter = SQLAlchemyAutomationExecutionEventEmitter(session)
    reminder_repo = SQLAlchemyAutomationReminderRepository(session)
    escalation_repo = SQLAlchemyAutomationEscalationRepository(session)
    reminder_emitter = ReminderOutboxEmitter(session)
    escalation_emitter = EscalationOutboxEmitter(session)
    gateway = SqlAlchemyNotificationGateway(session)

    reminders = ReminderService(
        reminder_repository=reminder_repo,
        notification_gateway=gateway,
        event_emitter=reminder_emitter,
        audit_writer=audit,
        transaction=tx,
        clock=clock,
        system_user_id=SYSTEM_UUID,
    )
    escalations = EscalationService(
        escalation_repository=escalation_repo,
        notification_gateway=gateway,
        event_emitter=escalation_emitter,
        audit_writer=audit,
        transaction=tx,
        clock=clock,
        system_user_id=SYSTEM_UUID,
    )
    service = AutomationExecutionService(
        execution_repository=exec_repo,
        transaction=tx,
        event_emitter=execution_emitter,
        audit_writer=audit,
        clock=clock,
        worker_id=WORKER,
        reminder_service=reminders,
        escalation_service=escalations,
        feature_flags=ExecutionFeatureFlags(execution_enabled=True, claiming_enabled=True),
    )
    yield ExecStack(
        engine=exec_engine,
        session=session,
        service=service,
        reminders=reminders,
        escalations=escalations,
        gateway=gateway,
        execution_emitter=execution_emitter,
        audit=audit,
        clock=clock,
    )
    await session.close()


async def _outbox_events(session) -> list[dict]:
    result = await session.execute(
        text(
            "SELECT id, event_type, aggregate_type, aggregate_id, payload, status "
            "FROM event_outbox ORDER BY event_type"
        )
    )
    return [dict(r._mapping) for r in result.all()]


async def _notification_rows(session) -> list[dict]:
    result = await session.execute(
        text(
            "SELECT notification_type, organization_id, user_id, source_aggregate_type, "
            "source_aggregate_id, deal_id, task_id, workflow_id, template_key, dedup_key, "
            "causation_id, correlation_id, requested_at FROM notification_requests ORDER BY dedup_key"
        )
    )
    return [dict(r._mapping) for r in result.all()]


async def _reminder_status(session, reminder_id: UUID) -> str | None:
    result = await session.execute(
        text("SELECT status FROM automation.automation_reminders WHERE id = :id"),
        {"id": reminder_id.hex},
    )
    row = result.first()
    return row[0] if row is not None else None


async def _escalation_status(session, escalation_id: UUID) -> str | None:
    result = await session.execute(
        text("SELECT status FROM automation.automation_escalations WHERE id = :id"),
        {"id": escalation_id.hex},
    )
    row = result.first()
    return row[0] if row is not None else None


async def _execution_status(session, execution_id: UUID) -> str | None:
    result = await session.execute(
        text("SELECT status FROM automation.automation_job_executions WHERE id = :id"),
        {"id": execution_id.hex},
    )
    row = result.first()
    return row[0] if row is not None else None


async def _seed_reminder_execution(
    session, *, org: UUID, deal_id: UUID, user_id: UUID, reminder_status: str = ReminderStatus.PENDING.value,
) -> tuple[UUID, UUID, str]:
    """Create a PENDING reminder + its attempt-1 execution row; returns (reminder_id, execution_id, job_key)."""
    jk = f"reminder:SLA_WARNING:{deal_id}:stage:x"
    reminder_repo = SQLAlchemyAutomationReminderRepository(session)
    reminder = await reminder_repo.create(
        ReminderRecord(
            organization_id=org,
            job_key=jk,
            reminder_type="SLA_WARNING",
            send_at=NOW,
            deal_id=deal_id,
            recipient_user_id=user_id,
            status=reminder_status,
        )
    )
    exec_repo = SQLAlchemyAutomationJobExecutionRepository(session)
    execution = await exec_repo.create(
        JobExecutionRecord(
            job_key=jk,
            attempt=1,
            job_type="reminder_trigger",
            organization_id=org,
            work_id=str(reminder.id),
            status=ExecutionAttemptStatus.PENDING.value,
            next_attempt_at=NOW - timedelta(minutes=5),
        )
    )
    await session.commit()
    return reminder.id, execution.id, jk


# ===========================================================================
# Integration tests
# ===========================================================================


class TestExecutionIntegration:
    @pytest.mark.asyncio
    async def test_claimed_reminder_execution_notification_once(self, stack: ExecStack):
        """claim → run → success: reminder SENT + notification request EXACTLY once
        + execution SUCCEEDED, atomically."""
        org, deal_id, user_id = uuid4(), uuid4(), uuid4()
        reminder_id, execution_id, _ = await _seed_reminder_execution(
            stack.session, org=org, deal_id=deal_id, user_id=user_id
        )

        claims = await stack.service.claim_due(10, lease_seconds=120, now=NOW)
        assert len(claims) == 1
        result = await stack.service.execute_claimed_work(claims[0])

        assert result.status is ExecutionRunStatus.SUCCEEDED
        assert result.execution_id == execution_id
        assert await _reminder_status(stack.session, reminder_id) == ReminderStatus.SENT.value
        assert await _execution_status(stack.session, execution_id) == ExecutionAttemptStatus.SUCCEEDED.value
        notifications = await _notification_rows(stack.session)
        assert len(notifications) == 1
        assert notifications[0]["notification_type"] == "reminder"
        assert notifications[0]["dedup_key"] == claims[0].execution_key.rsplit("#", 1)[0]  # N4: job_key
        outbox = await _outbox_events(stack.session)
        types = {r["event_type"] for r in outbox}
        assert EVENT_EXECUTION_STARTED in types and EVENT_EXECUTION_SUCCEEDED in types
        assert EVENT_REMINDER_SENT in types
        # execution.succeeded event preserves the execution identity.
        succeeded = [r for r in outbox if r["event_type"] == EVENT_EXECUTION_SUCCEEDED]
        assert json.loads(succeeded[0]["payload"])["execution_id"] == str(execution_id)

    @pytest.mark.asyncio
    async def test_repeated_execution_does_not_duplicate_request(self, stack: ExecStack):
        """Re-acking the same claim after success → NO_OP_IDEMPOTENT_SUCCESS; the
        handler does NOT re-run, so the notification request is NOT duplicated."""
        org, deal_id, user_id = uuid4(), uuid4(), uuid4()
        reminder_id, execution_id, _ = await _seed_reminder_execution(
            stack.session, org=org, deal_id=deal_id, user_id=user_id
        )
        [claim] = await stack.service.claim_due(10, lease_seconds=120, now=NOW)

        first = await stack.service.execute_claimed_work(claim)
        second = await stack.service.execute_claimed_work(claim)  # duplicate delivery

        assert first.status is ExecutionRunStatus.SUCCEEDED
        assert second.status is ExecutionRunStatus.NO_OP_IDEMPOTENT_SUCCESS
        assert await _reminder_status(stack.session, reminder_id) == ReminderStatus.SENT.value
        assert len(await _notification_rows(stack.session)) == 1  # NO duplicate request
        outbox = await _outbox_events(stack.session)
        assert len([r for r in outbox if r["event_type"] == EVENT_REMINDER_SENT]) == 1
        assert len([r for r in outbox if r["event_type"] == EVENT_EXECUTION_SUCCEEDED]) == 1

    @pytest.mark.asyncio
    async def test_obsolete_reminder_no_notification(self, stack: ExecStack):
        """Freeze §4.2: CANCELLED == suppressed — obsolete terminal success, and the
        suppressed reminder is NEVER sent (no notification request)."""
        org, deal_id, user_id = uuid4(), uuid4(), uuid4()
        reminder_id, execution_id, _ = await _seed_reminder_execution(
            stack.session, org=org, deal_id=deal_id, user_id=user_id,
            reminder_status=ReminderStatus.CANCELLED.value,
        )
        [claim] = await stack.service.claim_due(10, lease_seconds=120, now=NOW)

        result = await stack.service.execute_claimed_work(claim)

        assert result.status is ExecutionRunStatus.OBSOLETE_OR_SKIPPED
        assert await _reminder_status(stack.session, reminder_id) == ReminderStatus.CANCELLED.value
        assert await _execution_status(stack.session, execution_id) == ExecutionAttemptStatus.SUCCEEDED.value
        assert await _notification_rows(stack.session) == []  # suppressed — never sent
        outbox = await _outbox_events(stack.session)
        assert [r for r in outbox if r["event_type"] == EVENT_REMINDER_SENT] == []

    @pytest.mark.asyncio
    async def test_failure_window_lost_ack_recovery_no_duplicate(self, stack: ExecStack):
        """Documented failure window (plan §7.2): the reminder tx commits, the ack
        tx is lost → the reminder IS sent but the execution stays RUNNING. After a
        recovery re-claim (part 3) the re-execution is a HARMLESS no-op — still ONE
        notification request (at-least-once + idempotency covers the window)."""
        stack.audit.fail_on_event = EVENT_EXECUTION_SUCCEEDED  # Tx B ack fails
        stack.audit.fail_once = True
        org, deal_id, user_id = uuid4(), uuid4(), uuid4()
        reminder_id, execution_id, jk = await _seed_reminder_execution(
            stack.session, org=org, deal_id=deal_id, user_id=user_id
        )
        [claim] = await stack.service.claim_due(10, lease_seconds=120, now=NOW)

        with pytest.raises(RuntimeError, match="audit failure"):
            await stack.service.execute_claimed_work(claim)

        # Aggregate committed (reminder sent) — the ack was lost.
        assert await _reminder_status(stack.session, reminder_id) == ReminderStatus.SENT.value
        assert await _execution_status(stack.session, execution_id) == ExecutionAttemptStatus.RUNNING.value
        assert len(await _notification_rows(stack.session)) == 1

        # Part-3 recovery: lease expired → re-claim with a FRESH token.
        s2 = AsyncSession(bind=stack.engine, expire_on_commit=False)
        await s2.execute(
            update(AutomationJobExecution)
            .where(AutomationJobExecution.id == execution_id)
            .values(
                status=ExecutionAttemptStatus.CLAIMED.value,
                claim_token="recovery-token",
                claimed_by=WORKER,
                claim_expires_at=NOW + timedelta(seconds=120),
                started_at=None,
            )
        )
        await s2.commit()
        await s2.close()

        recovery_claim = ClaimDescriptor(
            execution_id=execution_id,
            execution_key=f"{jk}#1",
            work_type="reminder_trigger",
            work_id=str(reminder_id),
            attempt=1,
            scheduled_for=NOW - timedelta(minutes=5),
            organization_id=org,
            claim_token="recovery-token",
            claimed_by=WORKER,
            claim_expires_at=NOW + timedelta(seconds=120),
        )
        result = await stack.service.execute_claimed_work(recovery_claim)

        assert result.status is ExecutionRunStatus.SUCCEEDED
        assert await _execution_status(stack.session, execution_id) == ExecutionAttemptStatus.SUCCEEDED.value
        # Still ONE request — the repeat was cut before the side effect (N4 dedup).
        assert len(await _notification_rows(stack.session)) == 1
        outbox = await _outbox_events(stack.session)
        assert len([r for r in outbox if r["event_type"] == EVENT_REMINDER_SENT]) == 1

    @pytest.mark.asyncio
    async def test_outbox_atomicity_rollback_removes_event(self, stack: ExecStack):
        """The execution.* outbox row lives in the SAME tx as the finalize: a lost
        ack rolls BOTH back — no execution.succeeded row without a finalize."""
        org, deal_id, user_id = uuid4(), uuid4(), uuid4()
        reminder_id, execution_id, _ = await _seed_reminder_execution(
            stack.session, org=org, deal_id=deal_id, user_id=user_id
        )
        [claim] = await stack.service.claim_due(10, lease_seconds=120, now=NOW)

        original = stack.execution_emitter.emit_succeeded

        async def _failing_emit(event, *, causation_id=None, event_id=None):
            raise RuntimeError("simulated outbox write failure")

        stack.execution_emitter.emit_succeeded = _failing_emit  # type: ignore[method-assign]
        try:
            with pytest.raises(RuntimeError, match="outbox write failure"):
                await stack.service.execute_claimed_work(claim)
        finally:
            stack.execution_emitter.emit_succeeded = original  # type: ignore[method-assign]

        assert await _execution_status(stack.session, execution_id) == ExecutionAttemptStatus.RUNNING.value
        outbox = await _outbox_events(stack.session)
        assert [r for r in outbox if r["event_type"] == EVENT_EXECUTION_SUCCEEDED] == []  # rolled back with finalize
        assert len([r for r in outbox if r["event_type"] == EVENT_EXECUTION_STARTED]) == 1  # Tx A survived

    @pytest.mark.asyncio
    async def test_event_id_preserved_reemission_idempotent(self, stack: ExecStack):
        """The emitter honors a caller-supplied event_id (replay); re-emitting the
        same event_id does NOT duplicate the outbox row (ON CONFLICT (id))."""
        eid = uuid4()
        event = ExecutionSucceededEvent(
            event_type=EVENT_EXECUTION_SUCCEEDED,
            organization_id=uuid4(),
            correlation_id="job:1",
            occurred_at=NOW,
            execution_id=uuid4(),
            execution_key="job:1#1",
            work_type="reminder_trigger",
            work_id="w",
            attempt=1,
            completed_at=NOW,
            handler_version="v1",
        )
        await stack.execution_emitter.emit_succeeded(event, causation_id="job:1", event_id=eid)
        await stack.execution_emitter.emit_succeeded(event, causation_id="job:1", event_id=eid)  # replay
        await stack.session.commit()

        outbox = await _outbox_events(stack.session)
        matching = [r for r in outbox if r["event_type"] == EVENT_EXECUTION_SUCCEEDED]
        assert len(matching) == 1
        assert matching[0]["id"] == str(eid)

    @pytest.mark.asyncio
    async def test_escalation_execution_triggers_once(self, stack: ExecStack):
        """Escalation handler integration: claim → trigger_escalation → escalation
        row TRIGGERED + notification request once; repeat claim → no duplicate."""
        org, deal_id, evt = uuid4(), uuid4(), uuid4()
        jk = f"escalation:{deal_id}:stage-1:1:{evt}"
        exec_repo = SQLAlchemyAutomationJobExecutionRepository(stack.session)
        execution = await exec_repo.create(
            JobExecutionRecord(
                job_key=jk,
                attempt=1,
                job_type="escalation_trigger",
                organization_id=org,
                work_id=str(deal_id),
                status=ExecutionAttemptStatus.PENDING.value,
                next_attempt_at=NOW - timedelta(minutes=5),
            )
        )
        await stack.session.commit()

        [claim] = await stack.service.claim_due(10, lease_seconds=120, now=NOW)
        assert claim.execution_id == execution.id
        first = await stack.service.execute_claimed_work(claim)
        second = await stack.service.execute_claimed_work(claim)

        assert first.status is ExecutionRunStatus.SUCCEEDED
        assert second.status is ExecutionRunStatus.NO_OP_IDEMPOTENT_SUCCESS
        result = await stack.session.execute(
            text("SELECT count(*) FROM automation.automation_escalations WHERE job_key = :jk"),
            {"jk": jk},
        )
        assert result.scalar_one() == 1  # at most one escalation row (ID5)
        notifications = await _notification_rows(stack.session)
        assert len(notifications) == 1  # NO duplicate request
        assert notifications[0]["notification_type"] == "escalation"
        outbox = await _outbox_events(stack.session)
        assert len([r for r in outbox if r["event_type"] == EVENT_ESCALATION_TRIGGERED]) == 1
