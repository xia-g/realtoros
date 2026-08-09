"""Automation repository ports — frozen records + Protocols (stdlib-only, plan §16 P2).

Application services (S1–S8) depend on THESE interfaces, never on the SQLAlchemy
adapters (`backend/infrastructure/automation/repositories/`). Records are the
persistence read-model — plain frozen dataclasses, no ORM leakage into contracts.

Enforced design rules (freeze I16–I31 / plan §4, §7, §11):

- **Org isolation (I17/O1/O3, ADR-005).** Every tenant-table method REQUIRES
  ``organization_id``; get-by-id is ALWAYS org-scoped; updates put org in the
  WHERE clause; org is immutable after create (no method accepts a new org
  value); org-less tenant creation is rejected (``MissingOrganization``).
  Job executions / dead letters are org-preserving (O6): org-scoped rows carry
  their org snapshot, system rows carry NULL — and the two are queried through
  separate paths (``list`` vs ``list_system`` / ``get`` vs ``get_system``).

- **CAS lifecycle updates (I23).** Every transition is
  ``UPDATE … WHERE id AND org AND status = :prev``; adapters distinguish
  not-found (``AutomationNotFound``) from stale (``InvalidLifecycleTransition``
  or ``ConcurrencyConflict``); nothing is silently overwritten. Claim lease
  conflicts on job executions return ``None`` (plan §7.2 step 2: another
  worker took the row → skip).

- **Idempotency (I22/ID5/ID2/ID7).** Deterministic job_key lookups plus
  UNIQUE-backed inserts; duplicate creates raise ``DuplicateCommand``.

- **Schedule strictness (O6).** ``automation_schedules`` is SYSTEM-WIDE ONLY —
  the interface exposes NO ``organization_id`` parameter anywhere; tenant
  schedules are not representable until a migration adds the column. There is
  NO ambiguous unscoped list: ``list_system`` is the only list path, and all
  schedule methods are system-scoped by construction.

- **Transactions.** Adapters flush, never commit; the application service owns
  commit/rollback. Duplicate inserts use ``INSERT … ON CONFLICT DO NOTHING``
  (no session poisoning on the benign duplicate race).

- **Global lookups proven safe.** ``JobExecutionRepository.get_by_key_attempt``
  and ``DeadLetterRepository.find_by_job_key`` are global by design:
  ``UNIQUE(job_key, attempt)`` / ``UNIQUE(job_key)`` guarantee at most one row
  for a key, so a key lookup cannot leak a different tenant's row. Tenant-bound
  list/get paths still require org.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Generic, Protocol, TypeVar, runtime_checkable
from uuid import UUID

from backend.services.automation.domain.primitives import require_utc_aware

# ===========================================================================
# Pagination (B4 contract shape: {items, total, limit, offset})
# ===========================================================================

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class Page(Generic[T]):
    """Stable pagination result (B4: items/total/limit/offset)."""

    items: list[T]
    total: int
    limit: int
    offset: int


#: Maximum page size for any list query (no full-table scan APIs, plan §11.2).
MAX_PAGE_SIZE: int = 200


def clamp_page(limit: int | None, offset: int | None) -> tuple[int, int]:
    """Clamp pagination args to stable bounds."""
    return max(1, min(limit if limit is not None else 50, MAX_PAGE_SIZE)), max(
        0, offset if offset is not None else 0
    )


def _utc(value: datetime | None, *, what: str = "datetime") -> datetime | None:
    """I18: reject naive datetimes in record construction."""
    if value is None:
        return None
    return require_utc_aware(value, what=what)


# ===========================================================================
# Records (persistence read-model for each aggregate)
# ===========================================================================


@dataclass(frozen=True, slots=True)
class TaskRecord:
    """``automation.automation_tasks`` read-model (freeze §4.1, plan §4.1)."""

    organization_id: UUID
    job_key: str
    task_type: str
    title: str
    trigger_event_type: str
    id: UUID | None = None
    deal_id: UUID | None = None
    description: str | None = None
    priority: str = "NORMAL"
    status: str = "PENDING"
    due_date: datetime | None = None
    assigned_to: UUID | None = None
    assigned_role: str | None = None
    assigned_by: UUID | None = None
    assigned_at: datetime | None = None
    reassigned_from: UUID | None = None
    completed_by: UUID | None = None
    completed_at: datetime | None = None
    cancelled_by: UUID | None = None
    cancelled_at: datetime | None = None
    expired_at: datetime | None = None
    trigger_event_id: UUID | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "due_date", _utc(self.due_date, what="due_date"))
        object.__setattr__(self, "assigned_at", _utc(self.assigned_at, what="assigned_at"))
        object.__setattr__(self, "completed_at", _utc(self.completed_at, what="completed_at"))
        object.__setattr__(self, "cancelled_at", _utc(self.cancelled_at, what="cancelled_at"))
        object.__setattr__(self, "expired_at", _utc(self.expired_at, what="expired_at"))
        object.__setattr__(self, "created_at", _utc(self.created_at, what="created_at"))
        object.__setattr__(self, "updated_at", _utc(self.updated_at, what="updated_at"))


@dataclass(frozen=True, slots=True)
class ReminderRecord:
    """``automation.automation_reminders`` read-model (freeze §4.2)."""

    organization_id: UUID
    job_key: str
    reminder_type: str
    send_at: datetime
    id: UUID | None = None
    deal_id: UUID | None = None
    task_id: UUID | None = None
    recipient_user_id: UUID | None = None
    status: str = "PENDING"
    sent_at: datetime | None = None
    cancelled_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "send_at", require_utc_aware(self.send_at, what="send_at"))
        object.__setattr__(self, "sent_at", _utc(self.sent_at, what="sent_at"))
        object.__setattr__(self, "cancelled_at", _utc(self.cancelled_at, what="cancelled_at"))
        object.__setattr__(self, "created_at", _utc(self.created_at, what="created_at"))
        object.__setattr__(self, "updated_at", _utc(self.updated_at, what="updated_at"))


@dataclass(frozen=True, slots=True)
class EscalationRecord:
    """``automation.automation_escalations`` read-model (freeze §4.3)."""

    organization_id: UUID
    job_key: str
    level: int
    id: UUID | None = None
    deal_id: UUID | None = None
    sla_id: UUID | None = None
    escalated_to_user_id: UUID | None = None
    status: str = "TRIGGERED"
    triggered_at: datetime | None = None
    resolved_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "triggered_at", _utc(self.triggered_at, what="triggered_at"))
        object.__setattr__(self, "resolved_at", _utc(self.resolved_at, what="resolved_at"))
        object.__setattr__(self, "created_at", _utc(self.created_at, what="created_at"))
        object.__setattr__(self, "updated_at", _utc(self.updated_at, what="updated_at"))


@dataclass(frozen=True, slots=True)
class JobExecutionRecord:
    """``automation.automation_job_executions`` read-model (freeze §4.4, plan §7).

    Lifecycle (S6 part 1, migration 055): PENDING → CLAIMED → RUNNING →
    SUCCEEDED / RETRYABLE_FAILED / PERMANENTLY_FAILED / ABANDONED /
    DEAD_LETTERED. ``next_attempt_at`` plays both roles of the work model:
    ``scheduled_for`` (initial due) and ``retry_at`` (after a retryable
    failure, R1 backoff).
    """

    job_key: str
    attempt: int
    job_type: str
    id: UUID | None = None
    # O6: org-scoped when the job is org-scoped; NULL for system jobs.
    organization_id: UUID | None = None
    # Work identity (S6 descriptor) — the aggregate the work refers to.
    work_id: str | None = None
    status: str = "PENDING"
    started_at: datetime | None = None
    completed_at: datetime | None = None
    next_attempt_at: datetime | None = None
    claimed_by: str | None = None
    claimed_at: datetime | None = None
    claim_expires_at: datetime | None = None
    # Statistically-unique claim token (uuid4), minted by the claiming protocol.
    claim_token: str | None = None
    error_message: str | None = None
    error_type: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        for what in (
            "started_at",
            "completed_at",
            "next_attempt_at",
            "claimed_at",
            "claim_expires_at",
            "created_at",
            "updated_at",
        ):
            object.__setattr__(self, what, _utc(getattr(self, what), what=what))


@dataclass(frozen=True, slots=True)
class ClaimDescriptor:
    """Immutable claim receipt returned by ``claim_due_work`` (S6 part 1, plan §7.2).

    Carries everything a worker needs to execute the claimed work WITHOUT
    re-reading the row: the execution identity (``execution_id`` /
    ``execution_key``), the work to run (``work_type`` / ``work_id``), the org
    scope (O6: None = system-wide), the due time (``scheduled_for``), the
    attempt, and the lease (``claim_token`` / ``claimed_by`` /
    ``claim_expires_at``). Frozen and immutable by construction.
    """

    execution_id: UUID
    execution_key: str
    work_type: str
    work_id: str | None
    attempt: int
    scheduled_for: datetime | None
    organization_id: UUID | None
    claim_token: str
    claimed_by: str
    claim_expires_at: datetime
    #: When the lease was granted (claim transaction timestamp) — the anchor
    #: for the claim→finalize latency metric (plan §17.2 claim_latency).
    claimed_at: datetime | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "scheduled_for", _utc(self.scheduled_for, what="scheduled_for"))
        object.__setattr__(
            self, "claim_expires_at", require_utc_aware(self.claim_expires_at, what="claim_expires_at")
        )
        object.__setattr__(self, "claimed_at", _utc(self.claimed_at, what="claimed_at"))


@dataclass(frozen=True, slots=True)
class DeadLetterRecord:
    """``automation.automation_dead_letters`` read-model (freeze §4.5)."""

    job_key: str
    job_type: str
    id: UUID | None = None
    # O6: org-preserving — NULL for system (org-less) jobs.
    organization_id: UUID | None = None
    status: str = "PENDING_REVIEW"
    max_attempts: int = 3
    last_error: str | None = None
    last_error_type: str | None = None
    last_attempt_at: datetime | None = None
    resolved_by: UUID | None = None
    resolution_notes: str | None = None
    resolved_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        for what in ("last_attempt_at", "resolved_at", "created_at", "updated_at"):
            object.__setattr__(self, what, _utc(getattr(self, what), what=what))


@dataclass(frozen=True, slots=True)
class ScheduleRecord:
    """``automation.automation_schedules`` read-model (freeze §4.6, plan §5.5).

    System-wide by design (O6): NO organization_id — tenant schedules are NOT
    representable until a migration adds the column (strict-scope model).
    """

    schedule_key: str
    schedule_type: str
    handler: str
    id: UUID | None = None
    cron_expression: str | None = None
    interval_seconds: int | None = None
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None
    is_active: bool = True
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.schedule_type not in ("CRON", "INTERVAL", "ONCE"):
            raise ValueError(f"Invalid schedule_type {self.schedule_type!r} (CHECK: CRON/INTERVAL/ONCE)")
        if self.schedule_type == "CRON" and not self.cron_expression:
            raise ValueError("CRON schedule requires cron_expression")
        if self.schedule_type == "INTERVAL" and not self.interval_seconds:
            raise ValueError("INTERVAL schedule requires interval_seconds")
        for what in ("next_run_at", "last_run_at", "created_at", "updated_at"):
            object.__setattr__(self, what, _utc(getattr(self, what), what=what))


# ===========================================================================
# Repository ports
# ===========================================================================


@runtime_checkable
class AutomationTaskRepository(Protocol):
    """Org-scoped store for ``automation_tasks`` (freeze §4.1, plan §5.1/§5.2).

    No unscoped get-by-id, no cross-org mutation, organization_id immutable.
    Assignment fields (S2 ownership) are written only through
    ``update_assignment`` with an explicit ``expected_assigned_to`` CAS guard.
    """

    async def create(self, record: TaskRecord) -> TaskRecord:
        """INSERT a PENDING task; duplicate job_key → ``DuplicateCommand``."""
        ...

    async def get(self, organization_id: UUID, task_id: UUID) -> TaskRecord | None:
        """Org-scoped get-by-id; None = not found under this org (I28)."""
        ...

    async def list(
        self,
        organization_id: UUID,
        *,
        status: str | None = None,
        task_type: str | None = None,
        assigned_to: UUID | None = None,
        priority: str | None = None,
        due_from: datetime | None = None,
        due_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[TaskRecord]:
        """Org-scoped list; deterministic order (created_at DESC, id ASC)."""
        ...

    async def find_by_job_key(self, organization_id: UUID, job_key: str) -> TaskRecord | None:
        """Idempotency lookup (ID5) — org-scoped; global UNIQUE backstops races."""
        ...

    async def list_overdue(
        self, organization_id: UUID, *, now: datetime, limit: int = 200
    ) -> list[TaskRecord]:
        """Due-expiry scan (S5 tick): status=PENDING AND due_date < now.

        Deterministic order (due_date ASC, id ASC) for stable tick processing.
        """
        ...

    async def claim(
        self, organization_id: UUID, task_id: UUID, *, claimed_at: datetime
    ) -> TaskRecord:
        """PENDING → IN_PROGRESS (CAS I23). Stale → ``InvalidLifecycleTransition``."""
        ...

    async def complete(
        self,
        organization_id: UUID,
        task_id: UUID,
        *,
        completed_by: UUID | None,
        completed_at: datetime,
    ) -> TaskRecord:
        """IN_PROGRESS → COMPLETED (CAS). completed_by=None = system actor (ADR-054 §2.9)."""
        ...

    async def cancel(
        self,
        organization_id: UUID,
        task_id: UUID,
        *,
        cancelled_by: UUID | None,
        cancelled_at: datetime,
    ) -> TaskRecord:
        """PENDING/IN_PROGRESS → CANCELLED (CAS, plan §5.1)."""
        ...

    async def expire(self, organization_id: UUID, task_id: UUID, *, expired_at: datetime) -> TaskRecord:
        """PENDING → EXPIRED (CAS, tick)."""
        ...

    async def fail(self, organization_id: UUID, task_id: UUID, *, failed_at: datetime) -> TaskRecord:
        """IN_PROGRESS → FAILED (CAS, S6 max-retries path, plan §5.1)."""
        ...

    async def update_assignment(
        self,
        organization_id: UUID,
        task_id: UUID,
        *,
        expected_assigned_to: UUID | None,
        assigned_to: UUID | None,
        assigned_role: str | None = None,
        assigned_by: UUID | None = None,
        assigned_at: datetime | None = None,
    ) -> TaskRecord:
        """Embedded assignment CAS (plan §5.2).

        - First assign: ``expected_assigned_to=None`` → CAS ``WHERE assigned_to IS NULL``.
        - Reassign: ``expected_assigned_to=prev`` → CAS on prev; ``reassigned_from``
          is fixed to prev (previous-metadata preservation).
        - Same-assignee no-op → idempotent success (current state returned, no write).
        - Cross-org / unknown task → ``AutomationNotFound``; assignee mismatch → stale.
        """
        ...


@runtime_checkable
class AutomationReminderRepository(Protocol):
    """Org-scoped store for ``automation_reminders`` (freeze §4.2, plan §5.3)."""

    async def create(self, record: ReminderRecord) -> ReminderRecord:
        """INSERT a PENDING reminder; duplicate job_key → ``DuplicateCommand``.

        Parent-child org rule: if ``task_id`` is set, the parent task's org MUST
        equal the reminder org (cross-org linkage rejected → ``OrganizationMismatch``).
        """
        ...

    async def get(self, organization_id: UUID, reminder_id: UUID) -> ReminderRecord | None:
        """Org-scoped get-by-id."""
        ...

    async def list(
        self,
        organization_id: UUID,
        *,
        status: str | None = None,
        reminder_type: str | None = None,
        deal_id: UUID | None = None,
        due_from: datetime | None = None,
        due_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[ReminderRecord]:
        """Org-scoped list; deterministic order (created_at DESC, id ASC)."""
        ...

    async def find_by_job_key(self, organization_id: UUID, job_key: str) -> ReminderRecord | None:
        """Idempotency lookup (ID5)."""
        ...

    async def list_due(
        self, organization_id: UUID, *, now: datetime, limit: int = 200
    ) -> list[ReminderRecord]:
        """Due-send scan (S3 tick): send_at <= now AND status=PENDING AND sent_at IS NULL.

        Deterministic order (send_at ASC, id ASC).
        """
        ...

    async def send(
        self, organization_id: UUID, reminder_id: UUID, *, sent_at: datetime
    ) -> ReminderRecord:
        """PENDING → SENT atomic claim (CAS: status=PENDING AND sent_at IS NULL, plan §5.3)."""
        ...

    async def cancel(
        self, organization_id: UUID, reminder_id: UUID, *, cancelled_at: datetime
    ) -> ReminderRecord:
        """PENDING → CANCELLED (CAS)."""
        ...


@runtime_checkable
class AutomationEscalationRepository(Protocol):
    """Org-scoped store for ``automation_escalations`` (freeze §4.3, plan §5.4)."""

    async def create(self, record: EscalationRecord) -> EscalationRecord:
        """INSERT a TRIGGERED escalation; duplicate job_key → ``DuplicateCommand``."""
        ...

    async def get(self, organization_id: UUID, escalation_id: UUID) -> EscalationRecord | None:
        """Org-scoped get-by-id."""
        ...

    async def list(
        self,
        organization_id: UUID,
        *,
        status: str | None = None,
        deal_id: UUID | None = None,
        level: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[EscalationRecord]:
        """Org-scoped list; deterministic order (created_at DESC, id ASC)."""
        ...

    async def find_by_job_key(self, organization_id: UUID, job_key: str) -> EscalationRecord | None:
        """Idempotency lookup (ID5)."""
        ...

    async def resolve(
        self, organization_id: UUID, escalation_id: UUID, *, resolved_at: datetime
    ) -> EscalationRecord:
        """TRIGGERED → RESOLVED (CAS)."""
        ...

    async def dismiss(
        self, organization_id: UUID, escalation_id: UUID, *, resolved_at: datetime
    ) -> EscalationRecord:
        """TRIGGERED → DISMISSED (CAS)."""
        ...


@runtime_checkable
class AutomationJobExecutionRepository(Protocol):
    """Idempotent execution-attempt store (freeze §4.4, plan §7).

    Global lookups (``get_by_key_attempt`` / ``find_success`` / ``history``) are
    safe by construction: ``UNIQUE(job_key, attempt)`` (ID2) means at most one
    row per key — a key lookup cannot return another tenant's row. Tenant-bound
    paths (``get``/``list``) require org. System-wide vs tenant executions are
    explicitly distinguished: system rows carry ``organization_id IS NULL`` and
    are queried only through ``get_system``/``list_system``.
    """

    async def create(self, record: JobExecutionRecord) -> JobExecutionRecord:
        """INSERT attempt N; duplicate (job_key, attempt) → ``DuplicateCommand`` (ID2)."""
        ...

    async def get_by_key_attempt(self, job_key: str, attempt: int) -> JobExecutionRecord | None:
        """GLOBAL lookup by (job_key, attempt) — safe (UNIQUE, ID2)."""
        ...

    async def find_success(self, job_key: str) -> JobExecutionRecord | None:
        """SUCCESS-check (ID3): any SUCCEEDED attempt for the job_key, else None."""
        ...

    async def get(self, organization_id: UUID, execution_id: UUID) -> JobExecutionRecord | None:
        """Tenant-bound get-by-id (org-scoped row only)."""
        ...

    async def get_system(self, execution_id: UUID) -> JobExecutionRecord | None:
        """System-scope get-by-id (organization_id IS NULL row only)."""
        ...

    async def list(
        self,
        organization_id: UUID,
        *,
        status: str | None = None,
        job_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[JobExecutionRecord]:
        """Tenant-bound list (org-scoped rows); deterministic order."""
        ...

    async def list_system(
        self,
        *,
        status: str | None = None,
        job_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[JobExecutionRecord]:
        """System-scope list (organization_id IS NULL rows); separate path, no mixing."""
        ...

    async def history(
        self, job_key: str, *, limit: int = 50, offset: int = 0
    ) -> Page[JobExecutionRecord]:
        """All attempts for a job_key, deterministic order (attempt DESC)."""
        ...

    async def list_eligible_retries(
        self, *, now: datetime, limit: int = 50
    ) -> list[JobExecutionRecord]:
        """Eligible batch scan (plan §7.2 step 1, READ-ONLY — no row locks):

        status IN (PENDING, RETRYABLE_FAILED) AND next_attempt_at <= now AND
        (unclaimed OR lease expired). Deterministic order (next_attempt_at ASC,
        id ASC). The claiming primitive is ``claim_due_work``; this method is
        the lock-free inspection view.
        """
        ...

    async def claim_due_work(
        self,
        batch_size: int,
        worker_id: str,
        *,
        lease_seconds: int,
        now: datetime | None = None,
    ) -> list[ClaimDescriptor]:
        """Durable batch claim (S6 part 1, plan §7.2): SELECT … FOR UPDATE
        SKIP LOCKED + atomic claim UPDATE + COMMIT, in one transaction.

        - Eligible: claimable status (PENDING/RETRYABLE_FAILED), due
          (next_attempt_at <= now), claim absent or lease expired.
        - Deterministic ordering: next_attempt_at ASC, id ASC (FIFO tie-break).
        - Atomic claim per row: status → CLAIMED, claimed_by, claim_token
          (uuid4, UNIQUE), claimed_at, claim_expires_at = now + lease.
        - Multi-worker safe: SKIP LOCKED skips rows locked by other workers
          (PG); the CAS guard re-checks on every dialect (SQLite).
        - COMMITS before returning: no long-running tx during the handler —
          the lease, not the tx, protects the work while it executes.
        - ``now`` is the eligibility/lease anchor; when None, the DATABASE
          clock is used (less clock skew, T5). Pass a clock in tests.
        - Returns immutable ClaimDescriptors; a row whose CAS claim lost the
          race (rowcount 0) is silently skipped, not an error.
        """
        ...

    async def claim(
        self, execution_id: UUID, *, worker_id: str, lease_seconds: int, now: datetime
    ) -> JobExecutionRecord | None:
        """Atomic single-row claim (plan §7.2 step 2): CAS on claimable status
        (PENDING/RETRYABLE_FAILED) AND unclaimed-or-expired lease; mints a
        claim_token. Returns None when another worker holds the lease (skip,
        not an error)."""
        ...

    async def mark_running(
        self,
        execution_id: UUID,
        *,
        claim_token: str,
        worker_id: str,
        started_at: datetime,
    ) -> JobExecutionRecord | None:
        """CLAIMED → RUNNING (S6 part 2, plan §7.2 step 3 start).

        CAS on ``status='CLAIMED' AND claim_token = :token`` — the token
        proves THIS worker holds the lease. Returns None when the CAS fails
        (stale/foreign claim token, or the row already left CLAIMED); the
        caller distinguishes idempotent re-acks from conflicts by reading the
        row back. ``started_at`` anchors ``execution.started`` (I18 UTC).
        """
        ...

    async def finalize(
        self,
        execution_id: UUID,
        *,
        status: str,
        completed_at: datetime,
        next_attempt_at: datetime | None = None,
        error_message: str | None = None,
        error_type: str | None = None,
    ) -> JobExecutionRecord:
        """CLAIMED/RUNNING → SUCCEEDED | RETRYABLE_FAILED | PERMANENTLY_FAILED
        (CAS; same tx as the action, plan §7.2 step 3)."""
        ...

    async def list_expired_claims(
        self, *, now: datetime, limit: int = 50
    ) -> list[JobExecutionRecord]:
        """Stale-lease lookup: status IN (CLAIMED, RUNNING) AND claimed_by IS
        NOT NULL AND lease expired (observability/recovery; plan §7.3
        abandoned-claim recovery)."""
        ...

    async def list_expired_claims_locked(
        self, *, now: datetime, limit: int = 50
    ) -> list[JobExecutionRecord]:
        """Recovery scan: expired CLAIMED/RUNNING leases, ``SELECT … FOR UPDATE
        SKIP LOCKED`` (S6 part 3). PostgreSQL: rows locked by another recovery
        worker are skipped at scan time; every dialect is still protected by
        the per-row CAS in ``recover_claim`` (SQLite has no FOR UPDATE).
        Deterministic order (claim_expires_at ASC, id ASC), bounded batch."""
        ...

    async def recover_claim(
        self,
        execution_id: UUID,
        *,
        status: str,
        now: datetime,
        next_attempt_at: datetime | None = None,
        error_message: str | None = None,
        error_type: str | None = None,
    ) -> JobExecutionRecord | None:
        """Recover ONE expired claim (S6 part 3): single CAS on
        ``status IN (CLAIMED, RUNNING) AND claim_expires_at <= now`` (the lease
        must STILL be expired) that atomically clears the stale claim token
        (claimed_by/claim_token/claimed_at/claim_expires_at → NULL) and writes
        the recovery outcome (RETRYABLE_FAILED history / ABANDONED terminal).
        Returns None on a lost race (already acked / already recovered /
        lease refreshed) — the caller skips, never errors."""
        ...

    async def db_now(self) -> datetime:
        """Database clock (T5): ``SELECT now()`` — lease/eligibility anchor."""
        ...

    async def count_claimable_due(self, *, now: datetime) -> int:
        """Observability: claimable due executions (PENDING/RETRYABLE_FAILED,
        due, unclaimed-or-expired) — the ``execution_due_count`` gauge (plan
        §17.2). Org-less aggregate count, never rows (I28)."""
        ...

    async def count_expired_claims(self, *, now: datetime) -> int:
        """Observability: expired CLAIMED/RUNNING leases (``stale_claim_count``,
        plan §17.2). Org-less aggregate count."""
        ...

    async def oldest_claimable_due_at(self, *, now: datetime) -> datetime | None:
        """Observability: min(next_attempt_at) over the claimable due set —
        backlog-age anchor (``backlog_age``, plan §17.2). None = queue empty."""
        ...


@runtime_checkable
class AutomationDeadLetterRepository(Protocol):
    """Dead-letter store (freeze §4.5, plan §5.7). Org-preserving (O6)."""

    async def create(self, record: DeadLetterRecord) -> DeadLetterRecord:
        """INSERT a PENDING_REVIEW row; duplicate job_key → ``DuplicateCommand`` (ID7)."""
        ...

    async def get(
        self, organization_id: UUID | None, dead_letter_id: UUID
    ) -> DeadLetterRecord | None:
        """Get-by-id. org-scoped when organization_id given; system-scope (IS NULL) when None.
        Caller must pass the row's scope explicitly — no ambiguous lookup."""
        ...

    async def get_system(self, dead_letter_id: UUID) -> DeadLetterRecord | None:
        """System-scope get-by-id (organization_id IS NULL row only)."""
        ...

    async def find_by_job_key(self, job_key: str) -> DeadLetterRecord | None:
        """GLOBAL lookup by job_key — safe (UNIQUE(job_key), ID7)."""
        ...

    async def list(
        self,
        organization_id: UUID,
        *,
        status: str | None = None,
        job_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[DeadLetterRecord]:
        """Tenant-bound list (org-scoped rows)."""
        ...

    async def list_system(
        self,
        *,
        status: str | None = None,
        job_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[DeadLetterRecord]:
        """System-scope list (organization_id IS NULL rows); separate path."""
        ...

    async def count_pending_review(self) -> int:
        """Observability: PENDING_REVIEW DLQ rows (``dead_letter_backlog`` gauge,
        freeze R6 alert source). Org-less aggregate count."""
        ...

    async def resolve(
        self,
        dead_letter_id: UUID,
        *,
        organization_id: UUID | None,
        resolution: str,
        resolved_by: UUID | None = None,
        resolution_notes: str | None = None,
        resolved_at: datetime,
        replay: bool = False,
    ) -> DeadLetterRecord:
        """PENDING_REVIEW → RESOLVED/IGNORED (CAS, R4). Org-preserving: the row's
        organization_id is never touched by resolve/replay prep. ``replay=True``
        marks replay-requested intent in resolution_notes (S8 RETRY path)."""
        ...


@runtime_checkable
class AutomationScheduleRepository(Protocol):
    """System-wide schedule store (freeze §4.6, plan §5.5) — STRICT scope model.

    ``automation_schedules`` has NO organization_id column (O6): ONLY strictly
    system-wide schedules are representable. The interface exposes NO org
    parameter — tenant schedules are rejected by construction, and there is NO
    ambiguous unscoped list (``list_system`` is the only list path). When a
    future migration adds organization_id, tenant support MUST arrive as
    separate methods (``list_tenant``/``get_tenant``) — never a shared unscoped
    list. Scope (system-only) never changes after creation: no method touches
    any scope attribute.
    """

    async def create(self, record: ScheduleRecord) -> ScheduleRecord:
        """INSERT a system schedule; duplicate schedule_key → ``DuplicateCommand``."""
        ...

    async def get(self, schedule_id: UUID) -> ScheduleRecord | None:
        """Get-by-id (system scope by construction)."""
        ...

    async def get_by_key(self, schedule_key: str) -> ScheduleRecord | None:
        """Get-by-key (idempotency lookup; schedule_key UNIQUE)."""
        ...

    async def list_system(
        self,
        *,
        is_active: bool | None = None,
        schedule_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[ScheduleRecord]:
        """THE only list path — system-scoped by construction (no org dimension)."""
        ...

    async def set_active(
        self, schedule_key: str, *, expected: bool, is_active: bool
    ) -> ScheduleRecord:
        """CAS on is_active (ACTIVE ↔ PAUSED/INACTIVE; not terminal — reactivation)."""
        ...

    async def update_next_run_at(
        self,
        schedule_key: str,
        *,
        expected_next_run_at: datetime,
        next_run_at: datetime,
    ) -> ScheduleRecord:
        """Tick advance (M8 coalesce): CAS on is_active=true AND next_run_at=expected.
        Another tick already advanced → ``ConcurrencyConflict`` (no double-advance)."""
        ...

    async def touch_heartbeat(
        self, schedule_key: str, *, last_run_at: datetime
    ) -> ScheduleRecord:
        """Heartbeat (I21b): last_run_at = now; staleness > 120 s → alert (S9)."""
        ...

    async def list_active_due(
        self, *, now: datetime, limit: int = 100
    ) -> list[ScheduleRecord]:
        """Reconciliation lookup (I21a restore / tick): is_active AND next_run_at <= now.
        Deterministic order (next_run_at ASC, id ASC)."""
        ...
