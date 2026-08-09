"""AutomationRecoveryService (S8, S6 part 3) — DLQ writer + expired-claim recovery.

Implements the frozen ``AutomationRecoveryService`` Protocol (contracts.py S8,
freeze §12 R1–R5 / I27, plan §7.2/§7.3/§8) and the ``DeadLetterWriter`` seam
(execution_service.py): the REAL writer that replaces the test mock — poison
acks and recovery-exhaustion both land in ``automation_dead_letters``.

Two responsibilities, one class (S8 table ownership):

1. **``move_to_dead_letter`` — the real DeadLetterWriter (R2/ID7).**
   Creates the PENDING_REVIEW DLQ row in the CALLER's transaction (flush-only,
   never commits — the execution service owns the boundary and commits the
   ``PERMANENTLY_FAILED`` finalize + DLQ row atomically). Idempotent:
   lookup-first + ``UNIQUE(job_key)`` (insert_ignore backstop) ⇒ at most one
   DLQ row per job_key — a repeated permanent ack returns the existing row's
   id (no duplicate, no event, no write). Org-preserving (O6): the row carries
   the job's org snapshot (NULL for system jobs). Emits ``dead_letter.created``
   + audit in the same tx.

2. **``recover_expired_claims`` — the batch recovery primitive (plan §7.3).**
   NOT a polling loop — a callable batch primitive the scheduler tick (S5/P5)
   will invoke. Multi-worker safe without a leader: the scan is bounded
   (``FOR UPDATE SKIP LOCKED`` on PostgreSQL; the per-row CAS is the portable
   protection on every dialect), and each row is recovered under a CAS that
   re-checks ``status IN (CLAIMED, RUNNING) AND claim_expires_at <= now`` —
   an executor ack, another recovery worker, or a lease refresh that landed
   between scan and UPDATE fails the CAS ⇒ the row is skipped (idempotent).
   Recovery NEVER runs the handler inline: it returns the work to the retry
   queue (attempt+1, R1 backoff) and the claiming loop executes it later.

   Per recovered row (attempt N):
   - ``policy.has_attempts_left(N)`` → return to RETRYABLE: the stale row is
     finalized ``RETRYABLE_FAILED`` (history — never re-claimable, R5 audit
     trail) with its claim fields cleared, and an attempt N+1 PENDING row is
     created with ``next_attempt_at = now + backoff`` (R1) in the SAME tx.
     Emits ``execution.recovered`` + audit.
   - exhausted (N >= max_attempts) → permanently unrecoverable: the stale row
     is finalized ``ABANDONED`` (terminal) + ``move_to_dead_letter`` in the
     SAME tx. Emits ``execution.recovered`` + ``dead_letter.created`` + audit.
   - a lost CAS → skipped silently (counted) — never an error.

   Recovery metadata: the execution schema has no dedicated recovery-count
   column (freeze §4.4); the ``execution.recovered`` event + audit entry carry
   the recovery_owner / recovered_from, and the recovered history row records
   the reason in error_message — the R5 audit trail is the recovery ledger.

   ``recover_expired_claims`` is gated by ``automation.recovery``
   (``RecoveryFeatureFlags.recovery_enabled``): OFF → explicit empty result,
   nothing mutated. ``move_to_dead_letter`` is NOT gated here — it is the
   execution path's R2 sink (gated upstream by ``automation.execution``);
   gating it here would silently swallow poison acks.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from backend.services.automation.contracts import (
    EVENT_DEAD_LETTER_CREATED,
    EVENT_EXECUTION_RECOVERED,
    DeadLetterCreatedEvent,
    ExecutionRecoveredEvent,
)
from backend.services.automation.domain.enums import ExecutionAttemptStatus
from backend.services.automation.domain.primitives import IdempotencyKey
from backend.services.automation.domain.retry_policy import (
    RetryPolicy,
    resolve_retry_policy,
)
from backend.services.automation.errors import DuplicateCommand
from backend.services.automation.execution_service import (
    HANDLER_VERSION,
    ExecutionEventEmitter,
)
from backend.services.automation.observability import AutomationMetrics
from backend.services.automation.ports import AuditEntry, AuditWriter, Clock, UTCClock
from backend.services.automation.repositories import (
    AutomationDeadLetterRepository,
    AutomationJobExecutionRepository,
    DeadLetterRecord,
    JobExecutionRecord,
)
from backend.services.automation.task_orchestrator import TransactionBoundary

logger = logging.getLogger("automation.recovery")

#: Stale-state → recovered_from value in ``execution.recovered`` (contracts.py).
RECOVERED_FROM_CLAIMED = ExecutionAttemptStatus.CLAIMED.value
RECOVERED_FROM_RUNNING = ExecutionAttemptStatus.RUNNING.value
#: error_type stamped on recovered history rows (recovery is not a handler failure).
ERROR_TYPE_CLAIM_EXPIRED = "CLAIM_EXPIRED"
#: error_type when the claim expired repeatedly (lease never completed).
ERROR_TYPE_RECOVERY_EXHAUSTED = "RECOVERY_EXHAUSTED"


@dataclass(frozen=True, slots=True)
class RecoveryFeatureFlags:
    """S8 feature flags (plan §15; env ``AUTOMATION_RECOVERY_ENABLED`` in config.py).

    ``recovery_enabled`` (automation.recovery): gates ``recover_expired_claims``
    — OFF → explicit empty result, no row mutation. Removal condition: G7
    passed (DLQ/recovery gate).
    """

    recovery_enabled: bool = False


@dataclass(frozen=True, slots=True)
class RecoveryResult:
    """Immutable result of one ``recover_expired_claims`` call.

    - ``scanned`` — rows inspected (expired-claim scan hit).
    - ``recovered`` — returned to the retry queue (attempt+1 scheduled).
    - ``abandoned`` — exhausted → ABANDONED terminal (+ DLQ row).
    - ``dead_lettered`` — DLQ rows created (abandoned path; idempotent).
    - ``skipped`` — lost CAS races (already acked / recovered / lease fresh).
    """

    scanned: int = 0
    recovered: int = 0
    abandoned: int = 0
    dead_lettered: int = 0
    skipped: int = 0

    @property
    def total(self) -> int:
        return self.recovered + self.abandoned + self.skipped


class AutomationRecoveryService:
    """S8 — DLQ writer + expired-claim recovery (sole writer of automation_dead_letters).

    Stateless aside from injected dependencies; one instance serves any number
    of workers. ``recover_expired_claims`` is a batch primitive — the caller
    (scheduler tick / operator script) decides when and how often to call it.
    """

    def __init__(
        self,
        *,
        dead_letter_repository: AutomationDeadLetterRepository,
        execution_repository: AutomationJobExecutionRepository,
        transaction: TransactionBoundary,
        event_emitter: ExecutionEventEmitter,
        audit_writer: AuditWriter,
        clock: Clock | None = None,
        worker_id: str = "worker:automation-recovery",
        retry_policy: RetryPolicy | None = None,
        metrics: AutomationMetrics | None = None,
        feature_flags: RecoveryFeatureFlags | None = None,
    ) -> None:
        self._dead_letters = dead_letter_repository
        self._executions = execution_repository
        self._tx = transaction
        self._emitter = event_emitter
        self._audit = audit_writer
        self._clock = clock or UTCClock()
        self._worker_id = worker_id
        self._policy = retry_policy or resolve_retry_policy(None)
        self._metrics = metrics
        self._flags = feature_flags or RecoveryFeatureFlags()

    @property
    def recovery_enabled(self) -> bool:
        """automation.recovery — OFF ⇒ recover_expired_claims is an empty no-op."""
        return self._flags.recovery_enabled

    # ------------------------------------------------------------------ #
    # 1. Real DeadLetterWriter (R2/ID7) — runs in the CALLER's transaction #
    # ------------------------------------------------------------------ #

    async def move_to_dead_letter(
        self,
        *,
        job_key: IdempotencyKey,
        job_type: str,
        last_error: str | None = None,
        last_error_type: str | None = None,
        max_attempts: int = 3,
        organization_id: UUID | None = None,
        execution_id: UUID | None = None,
        execution_key: str | None = None,
        work_id: str | None = None,
        attempt: int | None = None,
    ) -> UUID:
        """Create the PENDING_REVIEW DLQ row in the CALLER's transaction (R2).

        Idempotent (ID7): an existing row for the job_key is returned unchanged
        — no duplicate row, no event, no write. The benign duplicate race
        (lookup passed, another tx inserted) is absorbed: ``DuplicateCommand``
        from the UNIQUE backstop triggers a re-lookup, never a tx abort.
        Emits ``dead_letter.created`` + audit + metric in the same tx.
        """
        key = job_key.value if isinstance(job_key, IdempotencyKey) else str(job_key)
        existing = await self._dead_letters.find_by_job_key(key)
        if existing is not None:
            logger.info(
                "dead_letter_already_exists job_key=%s dead_letter_id=%s worker_id=%s",
                key,
                existing.id,
                self._worker_id,
            )
            return existing.id

        record = DeadLetterRecord(
            job_key=key,
            job_type=job_type,
            organization_id=organization_id,
            status="PENDING_REVIEW",
            max_attempts=max(1, int(max_attempts)),
            last_error=last_error,
            last_error_type=last_error_type,
            last_attempt_at=self._clock.now(),
        )
        try:
            created = await self._dead_letters.create(record)
        except DuplicateCommand:
            # Benign duplicate race (UNIQUE(job_key) backstop won elsewhere).
            existing = await self._dead_letters.find_by_job_key(key)
            if existing is None:  # pragma: no cover — unreachable race
                raise
            return existing.id

        if self._metrics is not None:
            self._metrics.increment("dead_lettered_total")

        await self._emitter.emit_dead_letter_created(
            DeadLetterCreatedEvent(
                event_type=EVENT_DEAD_LETTER_CREATED,
                organization_id=organization_id,
                correlation_id=key,
                occurred_at=self._clock.now(),
                execution_id=execution_id or UUID(int=0),
                execution_key=execution_key or f"{key}#{attempt or 1}",
                work_type=job_type,
                work_id=work_id,
                attempt=attempt or 1,
                dead_letter_id=created.id,
                failure_classification=last_error_type or "UNKNOWN",
                error_summary=last_error,
            ),
            causation_id=key,
        )
        await self._audit.write(
            AuditEntry(
                event_name=EVENT_DEAD_LETTER_CREATED,
                occurred_at=self._clock.now(),
                organization_id=organization_id,
                details={
                    "dead_letter_id": str(created.id),
                    "job_key": key,
                    "job_type": job_type,
                    "max_attempts": max(1, int(max_attempts)),
                    "last_error_type": last_error_type,
                    "error_summary": last_error,
                    "worker_id": self._worker_id,
                },
            )
        )
        logger.info(
            "dead_letter_created job_key=%s dead_letter_id=%s job_type=%s "
            "organization_id=%s max_attempts=%s worker_id=%s",
            key,
            created.id,
            job_type,
            str(organization_id) if organization_id else None,
            record.max_attempts,
            self._worker_id,
        )
        return created.id

    # ------------------------------------------------------------------ #
    # 2. Expired-claim recovery batch primitive (plan §7.3, gated by flag) #
    # ------------------------------------------------------------------ #

    async def recover_expired_claims(
        self,
        batch_size: int,
        worker_id: str | None = None,
        *,
        now: datetime | None = None,
    ) -> RecoveryResult:
        """Recover one bounded batch of expired claims (NOT a polling loop).

        - scan: expired CLAIMED/RUNNING leases (``FOR UPDATE SKIP LOCKED``
          bounded batch — the per-row CAS is the portable multi-worker guard);
        - per row: single CAS ``status IN (CLAIMED, RUNNING) AND lease expired``
          → RETRYABLE_FAILED (attempt+1 scheduled) or ABANDONED (+ DLQ);
          lost race → skip;
        - never runs the handler inline; never mutates when disabled.

        ``now`` is the lease-expiry anchor (``None`` → the injected clock).
        """
        if not self._flags.recovery_enabled:
            logger.info("recovery_disabled worker_id=%s", self._worker_id)
            return RecoveryResult()

        owner = worker_id or self._worker_id
        anchor = now or self._clock.now()
        stale = await self._executions.list_expired_claims_locked(
            now=anchor, limit=batch_size
        )
        result = RecoveryResult(scanned=len(stale))
        for row in stale:
            result = _merge(result, await self._recover_row(row, owner=owner, now=anchor))
        return result

    async def _recover_row(
        self, row: JobExecutionRecord, *, owner: str, now: datetime
    ) -> RecoveryResult:
        """Recover ONE expired claim: single CAS → retry queue or ABANDONED + DLQ.

        One transaction per row: a failure in one row (e.g. event emitter
        down) rolls back only that row and propagates to the caller — the
        batch primitive is per-row atomic by construction.
        """
        # Decision BEFORE the CAS: attempts left → retryable; else abandon.
        abandon = not self._policy.has_attempts_left(row.attempt)
        target_status = (
            ExecutionAttemptStatus.ABANDONED.value
            if abandon
            else ExecutionAttemptStatus.RETRYABLE_FAILED.value
        )
        error_message = (
            f"recovery exhausted (max {self._policy.max_attempts} attempts) by {owner}"
            if abandon
            else f"expired claim recovered by {owner}"
        )
        error_type = (
            ERROR_TYPE_RECOVERY_EXHAUSTED if abandon else ERROR_TYPE_CLAIM_EXPIRED
        )

        # Single CAS: lease must STILL be expired and the row STILL active —
        # an ack/recovery/refresh that landed between the scan and here fails.
        # Claim fields are cleared atomically (safe stale-token release).
        recovered = await self._executions.recover_claim(
            row.id,
            status=target_status,
            now=now,
            next_attempt_at=None,
            error_message=error_message,
            error_type=error_type,
        )
        if recovered is None:
            # Lost race: already acked, already recovered, or lease refreshed.
            return RecoveryResult(skipped=1)
        recovered_from = (
            RECOVERED_FROM_RUNNING
            if row.status == ExecutionAttemptStatus.RUNNING.value
            else RECOVERED_FROM_CLAIMED
        )

        try:
            if abandon:
                return await self._recover_to_abandon(
                    recovered, recovered_from=recovered_from, owner=owner, now=now
                )
            return await self._recover_to_retry(
                recovered, recovered_from=recovered_from, owner=owner, now=now
            )
        except Exception:
            await self._tx.rollback()
            logger.exception(
                "recovery_row_failed execution_id=%s execution_key=%s worker_id=%s",
                row.id,
                f"{row.job_key}#{row.attempt}",
                owner,
            )
            raise

    async def _recover_to_retry(
        self,
        recovered: JobExecutionRecord,
        *,
        recovered_from: str,
        owner: str,
        now: datetime,
    ) -> RecoveryResult:
        """Return to RETRYABLE: attempt+1 row (R1 backoff), same tx.

        Mirrors the execution service's retry ack: the stale history row stays
        RETRYABLE_FAILED (never re-claimed, R5 trail) and the next attempt is
        created PENDING with ``next_attempt_at = now + backoff``.
        """
        execution_key = f"{recovered.job_key}#{recovered.attempt}"
        retry_at = self._policy.next_retry_at(
            now, recovered.attempt, jitter_seed=execution_key
        )
        next_attempt = recovered.attempt + 1
        existing = await self._executions.get_by_key_attempt(
            recovered.job_key, next_attempt
        )
        if existing is None:
            await self._executions.create(
                JobExecutionRecord(
                    job_key=recovered.job_key,
                    attempt=next_attempt,
                    job_type=recovered.job_type,
                    organization_id=recovered.organization_id,
                    work_id=recovered.work_id,
                    status=ExecutionAttemptStatus.PENDING.value,
                    next_attempt_at=retry_at,
                )
            )
        await self._emit_recovered(
            recovered,
            recovered_from=recovered_from,
            owner=owner,
            scheduled_for=retry_at,
            details={"retry_attempt": next_attempt, "retry_at": retry_at.isoformat()},
        )
        await self._tx.commit()
        if self._metrics is not None:
            self._metrics.increment("recovered_total")
            self._metrics.record_duration(
                "retry_delay", (retry_at - now).total_seconds()
            )
        logger.info(
            "claim_recovered_to_retry execution_id=%s execution_key=%s "
            "retry_attempt=%s retry_at=%s recovered_from=%s worker_id=%s",
            recovered.id,
            execution_key,
            next_attempt,
            retry_at.isoformat(),
            recovered_from,
            owner,
        )
        return RecoveryResult(recovered=1)

    async def _recover_to_abandon(
        self,
        recovered: JobExecutionRecord,
        *,
        recovered_from: str,
        owner: str,
        now: datetime,
    ) -> RecoveryResult:
        """Exhausted (attempt >= max): ABANDONED (terminal) + DLQ, same tx.

        The CAS already finalized the stale row ABANDONED; the DLQ row is
        created in the SAME transaction — atomic (a rollback removes both).
        """
        await self._emit_recovered(
            recovered,
            recovered_from=recovered_from,
            owner=owner,
            scheduled_for=None,
            details={
                "abandoned": True,
                "max_attempts": self._policy.max_attempts,
                "reason": "recovery_exhausted",
            },
        )
        dlq_id = await self.move_to_dead_letter(
            job_key=IdempotencyKey(recovered.job_key),
            job_type=recovered.job_type,
            last_error=recovered.error_message or "recovered claim exhausted all attempts",
            last_error_type=recovered.error_type,
            max_attempts=self._policy.max_attempts,
            organization_id=recovered.organization_id,
            execution_id=recovered.id,
            execution_key=f"{recovered.job_key}#{recovered.attempt}",
            work_id=recovered.work_id,
            attempt=recovered.attempt,
        )
        await self._tx.commit()
        if self._metrics is not None:
            self._metrics.increment("recovered_total")
        logger.info(
            "claim_recovered_abandoned execution_id=%s execution_key=%s "
            "dead_letter_id=%s recovered_from=%s worker_id=%s",
            recovered.id,
            f"{recovered.job_key}#{recovered.attempt}",
            dlq_id,
            recovered_from,
            owner,
        )
        return RecoveryResult(abandoned=1, dead_lettered=1)

    async def _emit_recovered(
        self,
        recovered: JobExecutionRecord,
        *,
        recovered_from: str,
        owner: str,
        scheduled_for: datetime | None,
        details: dict,
    ) -> None:
        """Emit ``execution.recovered`` + audit in the CALLER's transaction."""
        now = self._clock.now()
        await self._emitter.emit_recovered(
            ExecutionRecoveredEvent(
                event_type=EVENT_EXECUTION_RECOVERED,
                organization_id=recovered.organization_id,
                correlation_id=recovered.job_key,
                occurred_at=now,
                execution_id=recovered.id,
                execution_key=f"{recovered.job_key}#{recovered.attempt}",
                work_type=recovered.job_type,
                work_id=recovered.work_id,
                attempt=recovered.attempt,
                recovery_owner=owner,
                recovered_from=recovered_from,
                scheduled_for=scheduled_for,
                handler_version=HANDLER_VERSION,
            ),
            causation_id=recovered.job_key,
        )
        await self._audit.write(
            AuditEntry(
                event_name=EVENT_EXECUTION_RECOVERED,
                occurred_at=now,
                organization_id=recovered.organization_id,
                details={
                    "execution_id": str(recovered.id),
                    "execution_key": f"{recovered.job_key}#{recovered.attempt}",
                    "work_type": recovered.job_type,
                    "work_id": recovered.work_id,
                    "attempt": recovered.attempt,
                    "recovery_owner": owner,
                    "recovered_from": recovered_from,
                    **details,
                },
            )
        )


def _merge(a: RecoveryResult, b: RecoveryResult) -> RecoveryResult:
    """Combine per-row outcomes into the batch result (immutable dataclass)."""
    return RecoveryResult(
        scanned=a.scanned + b.scanned,
        recovered=a.recovered + b.recovered,
        abandoned=a.abandoned + b.abandoned,
        dead_lettered=a.dead_lettered + b.dead_lettered,
        skipped=a.skipped + b.skipped,
    )
