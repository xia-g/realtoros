"""B5 ND2 — NotificationDeliveryService: claiming / ack / recovery core.

Delivery runtime (Notification domain, nd1-delivery-audit.md §2/§3/§8):
this module owns the delivery lifecycle state machine — claim due
notifications (durable lease), acknowledge outcomes (CAS), recover expired
claims. It deliberately does NOT:

- call any provider (``NotificationProvider`` Protocol + adapters are ND3);
- schedule anything (scheduler wiring is ND4);
- emit events / audit / metrics (observability is ND4/ND5).

Architecture decision **B** (ND1 §3): the per-attempt ledger lives in
``notification_delivery_attempts`` (child table); the parent
``notifications`` row stays the durable request with minimal delivery
status. Claiming creates an attempt row (CLAIMED + lease); acks finalize
the attempt row AND the parent in one transaction; recovery re-queues
expired leases (never runs a provider inline).

Transactions (mirror of S6, plan §7.2):
- ``claim_due`` — Transaction A: eligible scan (``FOR UPDATE SKIP LOCKED``
  on PostgreSQL; the per-row CAS + UNIQUE(notification_id, attempt_number)
  backstop is the portable protection on every dialect) + attempt INSERT +
  COMMIT. The COMMIT is deliberate: no long-running transaction during the
  provider call — the lease, not the tx, protects the work.
- acknowledges — the attempt CAS and the parent CAS commit together (no
  lost-ack window).
- ``recover_expired`` — per-row CAS + parent requeue, per-row COMMIT.

Retry policy (ND1 §8.4, Notification-owned): max 3 attempts, backoff
60 → 300 → 900 (×5, capped), deterministic jitter seeded by the
notification id. Reuses the S6 ``RetryPolicy`` value object (pure math,
no S6 dependency); the retry DECISIONS live here, not in S6.

Failure vocabulary (ND1 §8.3): reuses the S6 ``FailureClassification``
values verbatim + delivery-specific permanent classes (invalid_destination,
missing_contact, unsupported_channel, template_missing, policy_specific).
The retryable allowlist is the S6 5-class set; delivery-specific classes
are permanent by construction.

Feature flags (ND1 §10): ``claiming_enabled`` gates ``claim_due``,
``recovery_enabled`` gates ``recover_expired`` (OFF → explicit empty
result, nothing mutated). Acknowledges are NOT gated — they complete
in-flight attempts (gating them would strand claims).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from uuid import UUID

from backend.services.automation.domain.retry_policy import RetryPolicy
from backend.services.automation.domain.failure import sanitize_error_summary

logger = logging.getLogger("automation.notification_delivery")

# --------------------------------------------------------------------------- #
# Status vocabulary (ND1 §8.1 — physical values; NO CHECK on either table)     #
# --------------------------------------------------------------------------- #

#: Parent claimable delivery statuses (pending = legacy 'requested').
PARENT_CLAIMABLE_STATUSES: tuple[str, ...] = ("pending", "retryable_failed")
#: Parent terminal/active delivery statuses written by acknowledges.
PARENT_STATUS_SENT = "sent"
PARENT_STATUS_DELIVERED = "delivered"
PARENT_STATUS_RETRYABLE_FAILED = "retryable_failed"
PARENT_STATUS_PERMANENTLY_FAILED = "permanently_failed"

#: Attempt statuses (child table, UPPERCASE — ND1 §4.1).
ATTEMPT_STATUS_CLAIMED = "CLAIMED"
ATTEMPT_STATUS_SENDING = "SENDING"
ATTEMPT_STATUS_SENT = "SENT"
ATTEMPT_STATUS_DELIVERED = "DELIVERED"
ATTEMPT_STATUS_RETRYABLE_FAILED = "RETRYABLE_FAILED"
ATTEMPT_STATUS_PERMANENTLY_FAILED = "PERMANENTLY_FAILED"

#: Statuses that hold an ACTIVE claim (ack CAS + recovery scan targets).
ACTIVE_CLAIM_STATUSES: tuple[str, ...] = (ATTEMPT_STATUS_CLAIMED, ATTEMPT_STATUS_SENDING)

#: Provenance routing (ND1 §11): the worker claims automation-originated
#: requests only — legacy rows (dedup_key NULL AND source_aggregate_type
#: NULL) keep being handled by the external E11 read-back agent (no dual
#: send). Evaluated as (dedup_key IS NOT NULL OR source_aggregate_type
#: IS NOT NULL).
PROVENANCE_ROUTING_COLUMNS: tuple[str, ...] = ("dedup_key", "source_aggregate_type")


# --------------------------------------------------------------------------- #
# Failure vocabulary (ND1 §8.3)                                                #
# --------------------------------------------------------------------------- #


class DeliveryFailureClassification(StrEnum):
    """Failure classes for delivery attempts (ND1 §8.3).

    Reuses the S6 ``FailureClassification`` values verbatim (persisted
    strings are frozen) + 5 delivery-specific PERMANENT classes. The
    retryable allowlist is the S6 5-class set (ND1 §8.3 table).
    """

    # ── retryable (S6 vocabulary, verbatim) ──
    TRANSIENT_DATABASE = "transient_database"
    TRANSIENT_DEPENDENCY = "transient_dependency"
    TIMEOUT = "timeout"
    RATE_LIMITED = "rate_limited"
    CONCURRENCY_CONFLICT = "concurrency_conflict"
    # ── permanent (S6 vocabulary, verbatim) ──
    INVALID_PAYLOAD = "invalid_payload"
    INVARIANT_VIOLATION = "invariant_violation"
    MISSING_SOURCE = "missing_source"
    ORGANIZATION_MISMATCH = "organization_mismatch"
    UNAUTHORIZED_OR_INELIGIBLE = "unauthorized_or_ineligible"
    PERMANENT_DEPENDENCY_REJECTION = "permanent_dependency_rejection"
    UNKNOWN = "unknown"
    # ── delivery-specific (ND1 §8.3 — all permanent/policy) ──
    INVALID_DESTINATION = "invalid_destination"
    MISSING_CONTACT = "missing_contact"
    UNSUPPORTED_CHANNEL = "unsupported_channel"
    TEMPLATE_MISSING = "template_missing"
    POLICY_SPECIFIC = "policy_specific"


#: The retryable allowlist (ND1 §8.3 — the S6 5-class set; delivery-
#: specific classes are permanent by construction).
DELIVERY_RETRYABLE_CLASSIFICATIONS: frozenset[str] = frozenset(
    {
        DeliveryFailureClassification.TRANSIENT_DATABASE.value,
        DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value,
        DeliveryFailureClassification.TIMEOUT.value,
        DeliveryFailureClassification.RATE_LIMITED.value,
        DeliveryFailureClassification.CONCURRENCY_CONFLICT.value,
    }
)


def is_delivery_retryable_classification(
    classification: DeliveryFailureClassification | str | None,
) -> bool:
    """True when the classification is on the delivery retryable allowlist.

    ``None`` and any delivery-specific/permanent class → False (escalated
    to the permanent path by the service — R1 poison rule, ND1 §8.3).
    """
    if classification is None:
        return False
    value = (
        classification.value
        if isinstance(classification, DeliveryFailureClassification)
        else str(classification)
    )
    return value in DELIVERY_RETRYABLE_CLASSIFICATIONS


#: Notification delivery retry policy (ND1 §8.4): max 3 attempts, backoff
#: 60 → 300 → 900 (×5, capped at 900), deterministic jitter seeded by the
#: notification id (repeatable computations, testability). This is the
#: Notification-owned policy — separate from S6's execution-retry usage,
#: though both share the pure ``RetryPolicy`` value object.
NOTIFICATION_DELIVERY_RETRY_POLICY = RetryPolicy(
    max_attempts=3,
    base_delay_seconds=60.0,
    backoff_multiplier=5.0,
    max_delay_seconds=900.0,
    jitter_seconds=1.0,
    key="notification-delivery",
)


# --------------------------------------------------------------------------- #
# Records                                                                      #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class NotificationDeliveryAttemptRecord:
    """Read-model of one ``notification_delivery_attempts`` row."""

    id: UUID
    notification_id: UUID
    organization_id: UUID | None
    attempt_number: int
    status: str
    claim_token: str | None = None
    claimed_by: str | None = None
    claimed_at: datetime | None = None
    claim_expires_at: datetime | None = None
    provider_type: str | None = None
    provider_message_id: str | None = None
    failure_classification: str | None = None
    last_error: str | None = None
    attempted_at: datetime | None = None
    completed_at: datetime | None = None
    causation_id: str | None = None
    correlation_id: str | None = None
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class DeliveryClaim:
    """Immutable claim receipt (mirror of S6 ``ClaimDescriptor``).

    Carries everything a worker needs to execute the delivery WITHOUT
    re-reading the row: the request identity, the attempt number, the org
    scope, the lease (``claim_token`` / ``claimed_by`` / ``claimed_at`` /
    ``claim_expires_at``) and I4 traceability. The provider call (ND3)
    happens AFTER ``claim_due`` returns — the claim transaction committed.
    """

    notification_id: UUID
    attempt_number: int
    organization_id: UUID | None
    claim_token: str
    claimed_by: str
    claimed_at: datetime
    claim_expires_at: datetime
    causation_id: str | None = None
    correlation_id: str | None = None
    # Delivery hints for the provider worker (no content resolution here).
    notification_type: str | None = None
    template_key: str | None = None


@dataclass(frozen=True, slots=True)
class DeliveryAckResult:
    """Outcome of one acknowledge call.

    ``attempt`` is ``None`` when the CAS was lost (foreign/stale claim
    token, already-finalized attempt, or the attempt moved past
    CLAIMED/SENDING). ``parent_updated`` is False when the parent CAS was
    lost (e.g. the request was cancelled while the provider call was in
    flight — the attempt history still records the outcome).
    """

    attempt: NotificationDeliveryAttemptRecord | None
    parent_updated: bool = False


@dataclass(frozen=True, slots=True)
class DeliveryRecoveryResult:
    """Immutable result of one ``recover_expired`` call."""

    scanned: int = 0
    recovered: int = 0  # requeued (attempt+1 scheduled)
    permanently_failed: int = 0  # exhausted → terminal on parent
    skipped: int = 0  # lost CAS races (already acked / recovered / lease fresh)

    @property
    def total(self) -> int:
        return self.recovered + self.permanently_failed + self.skipped


@dataclass(frozen=True, slots=True)
class NotificationDeliveryFeatureFlags:
    """ND1 §10 feature flags (config.py ``NOTIFICATION_DELIVERY_*``).

    - ``delivery_enabled`` (automation.notification-delivery) — umbrella
      flag for the delivery worker/scan (claim+send); consumed by the ND4
      scheduler wiring, not by these primitives.
    - ``claiming_enabled`` (automation.notification-claiming) — gates
      ``claim_due``: OFF → explicit empty result, no attempt rows.
    - ``recovery_enabled`` (automation.notification-recovery) — gates
      ``recover_expired``: OFF → explicit empty result, nothing mutated.

    All default False (rollback = disable; removal after G6/G7).
    """

    delivery_enabled: bool = False
    claiming_enabled: bool = False
    recovery_enabled: bool = False


# --------------------------------------------------------------------------- #
# Service                                                                      #
# --------------------------------------------------------------------------- #


class NotificationDeliveryService:
    """Delivery runtime core — claiming / acknowledges / recovery (ND2).

    Stateless aside from injected dependencies; one instance serves any
    number of workers. All primitives are bounded batches or single-row
    CAS operations — the ND4 scheduler tick decides when to call them.

    The repository is duck-typed (same convention as S6's
    ``TransactionBoundary``): the service never imports the SQLAlchemy
    adapter, so tests can inject a fake.
    """

    def __init__(
        self,
        *,
        repository,
        worker_id: str = "worker:notification-delivery",
        retry_policy: RetryPolicy | None = None,
        feature_flags: NotificationDeliveryFeatureFlags | None = None,
    ) -> None:
        self._repository = repository
        self._worker_id = worker_id
        self._policy = retry_policy or NOTIFICATION_DELIVERY_RETRY_POLICY
        self._flags = feature_flags or NotificationDeliveryFeatureFlags()

    @property
    def delivery_enabled(self) -> bool:
        return self._flags.delivery_enabled

    @property
    def claiming_enabled(self) -> bool:
        return self._flags.claiming_enabled

    @property
    def recovery_enabled(self) -> bool:
        return self._flags.recovery_enabled

    @property
    def retry_policy(self) -> RetryPolicy:
        """The active retry policy (tests compute expected retry times)."""
        return self._policy

    # ------------------------------------------------------------------ #
    # Claiming                                                            #
    # ------------------------------------------------------------------ #

    async def claim_due(
        self,
        batch_size: int,
        worker_id: str | None = None,
        *,
        lease_seconds: int,
        now: datetime | None = None,
    ) -> list[DeliveryClaim]:
        """Claim one bounded batch of due notifications (Transaction A).

        Gated by ``claiming_enabled``: OFF → explicit empty result, no
        attempt rows. The repository performs the eligible scan
        (``FOR UPDATE SKIP LOCKED`` + deterministic ordering), the atomic
        attempt INSERT (UNIQUE(notification_id, attempt_number) backstop),
        and COMMITS — the lease, not a transaction, protects the provider
        call (never hold a lock during the provider call, ND1 §2/I23).
        """
        if not self._flags.claiming_enabled:
            logger.info("notification_claiming_disabled worker_id=%s", self._worker_id)
            return []
        owner = worker_id or self._worker_id
        claims = await self._repository.claim_due_notifications(
            batch_size,
            owner,
            lease_seconds=lease_seconds,
            now=now,
        )
        for claim in claims:
            logger.info(
                "notification_claimed notification_id=%s attempt=%s org=%s "
                "claim_token=%s worker_id=%s",
                claim.notification_id,
                claim.attempt_number,
                claim.organization_id,
                claim.claim_token,
                owner,
            )
        return claims

    # ------------------------------------------------------------------ #
    # Acknowledges (CAS — same tx as the attempt finalize)                #
    # ------------------------------------------------------------------ #

    async def acknowledge_success(
        self,
        notification_id: UUID,
        *,
        organization_id: UUID | None,
        claim_token: str,
        attempt_number: int,
        provider_type: str | None = None,
        provider_message_id: str | None = None,
        delivered: bool = False,
        now: datetime | None = None,
    ) -> DeliveryAckResult:
        """CLAIMED/SENDING → SENT (or DELIVERED on sync confirmation).

        Receipts stop at sent (ND1 §12.2): ``delivered`` is ONLY set on a
        sync provider confirmation — never faked. The attempt CAS and the
        parent CAS commit together (no lost-ack window). The parent stays
        untouched when its CAS is lost (e.g. cancelled while sending) —
        the attempt history still records the outcome.
        """
        now = self._now(now)
        status = PARENT_STATUS_DELIVERED if delivered else PARENT_STATUS_SENT
        attempt_status = ATTEMPT_STATUS_DELIVERED if delivered else ATTEMPT_STATUS_SENT
        attempt = await self._repository.acknowledge_attempt(
            notification_id,
            attempt_number,
            organization_id=organization_id,
            claim_token=claim_token,
            status=attempt_status,
            attempted_at=now,
            completed_at=now,
            provider_type=provider_type,
            provider_message_id=provider_message_id,
        )
        if attempt is None:
            return DeliveryAckResult(attempt=None, parent_updated=False)
        parent_updated = await self._finalize_parent_success(
            notification_id,
            organization_id=organization_id,
            status=status,
            delivered=delivered,
            now=now,
        )
        await self._repository.commit()
        return DeliveryAckResult(attempt=attempt, parent_updated=parent_updated)

    async def acknowledge_retryable(
        self,
        notification_id: UUID,
        *,
        organization_id: UUID | None,
        claim_token: str,
        attempt_number: int,
        failure_classification: DeliveryFailureClassification | str,
        error_summary: str | None = None,
        now: datetime | None = None,
    ) -> DeliveryAckResult:
        """CLAIMED/SENDING → RETRYABLE_FAILED + next_attempt_at scheduled.

        Safety net (R1 poison rule, ND1 §8.3): a classification NOT on the
        retryable allowlist is escalated to the permanent path instead of
        being retried. Exhaustion (``attempt_number >= max_attempts``)
        also lands on the permanent path — the 3rd failed attempt is
        terminal (never a 4th).
        """
        if not is_delivery_retryable_classification(failure_classification):
            return await self.acknowledge_permanent(
                notification_id,
                organization_id=organization_id,
                claim_token=claim_token,
                attempt_number=attempt_number,
                failure_classification=failure_classification,
                error_summary=error_summary,
                now=now,
            )
        if not self._policy.has_attempts_left(attempt_number):
            return await self.acknowledge_permanent(
                notification_id,
                organization_id=organization_id,
                claim_token=claim_token,
                attempt_number=attempt_number,
                failure_classification=DeliveryFailureClassification.UNKNOWN,
                error_summary=(
                    error_summary
                    or f"exhausted after {attempt_number} attempts (max {self._policy.max_attempts})"
                ),
                now=now,
            )
        return await self._finalize_retryable(
            notification_id,
            organization_id=organization_id,
            claim_token=claim_token,
            attempt_number=attempt_number,
            failure_classification=failure_classification,
            error_summary=error_summary,
            now=self._now(now),
        )

    async def acknowledge_permanent(
        self,
        notification_id: UUID,
        *,
        organization_id: UUID | None,
        claim_token: str,
        attempt_number: int,
        failure_classification: DeliveryFailureClassification | str,
        error_summary: str | None = None,
        now: datetime | None = None,
    ) -> DeliveryAckResult:
        """CLAIMED/SENDING → PERMANENTLY_FAILED (terminal, no retry).

        Terminal on both the attempt and the parent — the request is never
        deliverable without a new request (ND1 §12.1 semantics).
        """
        now = self._now(now)
        attempt = await self._repository.acknowledge_attempt(
            notification_id,
            attempt_number,
            organization_id=organization_id,
            claim_token=claim_token,
            status=ATTEMPT_STATUS_PERMANENTLY_FAILED,
            completed_at=now,
            failure_classification=_as_value(failure_classification),
            last_error=sanitize_error_summary(error_summary),
        )
        if attempt is None:
            return DeliveryAckResult(attempt=None, parent_updated=False)
        parent_updated = await self._repository.update_parent_delivery(
            notification_id,
            organization_id=organization_id,
            values={
                "status": PARENT_STATUS_PERMANENTLY_FAILED,
                "next_attempt_at": None,
                "failure_classification": _as_value(failure_classification),
                "last_error": sanitize_error_summary(error_summary),
            },
        )
        await self._repository.commit()
        return DeliveryAckResult(attempt=attempt, parent_updated=parent_updated)

    # ------------------------------------------------------------------ #
    # Recovery                                                            #
    # ------------------------------------------------------------------ #

    async def recover_expired(
        self,
        batch_size: int,
        recovery_worker_id: str | None = None,
        *,
        now: datetime | None = None,
    ) -> DeliveryRecoveryResult:
        """Recover one bounded batch of expired claims (NOT a polling loop).

        Gated by ``recovery_enabled``: OFF → explicit empty result, nothing
        mutated. Per expired CLAIMED/SENDING attempt:

        - CAS re-check (status IN (CLAIMED, SENDING) AND lease expired):
          a success ack, another recovery worker, or a lease refresh that
          landed between the scan and the UPDATE fails the CAS → skipped
          (idempotent, never an error).
        - attempts left → the stale attempt is finalized RETRYABLE_FAILED
          (history — never re-claimable) and the parent is requeued
          (retryable_failed + next_attempt_at by the retry policy).
        - exhausted (attempt >= max) → the stale attempt is finalized
          PERMANENTLY_FAILED and the parent becomes permanently_failed
          (terminal).
        - NEVER runs a provider inline — recovery only returns work to the
          queue; the claiming loop executes it later.
        """
        if not self._flags.recovery_enabled:
            logger.info("notification_recovery_disabled worker_id=%s", self._worker_id)
            return DeliveryRecoveryResult()
        owner = recovery_worker_id or self._worker_id
        anchor = now or self._now(None)
        stale = await self._repository.list_expired_claims_locked(now=anchor, limit=batch_size)
        result = DeliveryRecoveryResult(scanned=len(stale))
        for attempt in stale:
            result = _merge(result, await self._recover_one(attempt, owner=owner, now=anchor))
        return result

    async def _recover_one(
        self,
        attempt: NotificationDeliveryAttemptRecord,
        *,
        owner: str,
        now: datetime,
    ) -> DeliveryRecoveryResult:
        """Recover ONE expired claim (single CAS → retry queue or terminal)."""
        if self._policy.has_attempts_left(attempt.attempt_number):
            retry_at = self._policy.next_retry_at(
                now, attempt.attempt_number, jitter_seed=str(attempt.notification_id)
            )
            last_error = f"expired claim recovered by {owner}"
            recovered = await self._repository.recover_claim(
                attempt.id,
                now=now,
                last_error=last_error,
            )
            if recovered is None:
                return DeliveryRecoveryResult(skipped=1)
            await self._repository.update_parent_delivery(
                attempt.notification_id,
                organization_id=attempt.organization_id,
                values={
                    "status": PARENT_STATUS_RETRYABLE_FAILED,
                    "next_attempt_at": retry_at,
                    "last_error": last_error,
                },
            )
            await self._repository.commit()
            logger.info(
                "notification_recovered_to_retry notification_id=%s attempt=%s "
                "retry_at=%s worker_id=%s",
                attempt.notification_id,
                attempt.attempt_number,
                retry_at.isoformat(),
                owner,
            )
            return DeliveryRecoveryResult(recovered=1)

        # Exhausted: the stale attempt is terminal + the parent is terminal.
        last_error = (
            f"recovery exhausted (max {self._policy.max_attempts} attempts) by {owner}"
        )
        recovered = await self._repository.recover_claim(
            attempt.id,
            now=now,
            last_error=last_error,
            status=ATTEMPT_STATUS_PERMANENTLY_FAILED,
        )
        if recovered is None:
            return DeliveryRecoveryResult(skipped=1)
        await self._repository.update_parent_delivery(
            attempt.notification_id,
            organization_id=attempt.organization_id,
            values={
                "status": PARENT_STATUS_PERMANENTLY_FAILED,
                "next_attempt_at": None,
                "last_error": last_error,
            },
        )
        await self._repository.commit()
        logger.info(
            "notification_recovered_exhausted notification_id=%s attempt=%s worker_id=%s",
            attempt.notification_id,
            attempt.attempt_number,
            owner,
        )
        return DeliveryRecoveryResult(permanently_failed=1)

    # ------------------------------------------------------------------ #
    # internals                                                           #
    # ------------------------------------------------------------------ #

    async def _finalize_retryable(
        self,
        notification_id: UUID,
        *,
        organization_id: UUID | None,
        claim_token: str,
        attempt_number: int,
        failure_classification: DeliveryFailureClassification | str,
        error_summary: str | None,
        now: datetime,
    ) -> DeliveryAckResult:
        """Retryable ack: attempt CAS + parent requeue in one transaction."""
        retry_at = self._policy.next_retry_at(
            now, attempt_number, jitter_seed=str(notification_id)
        )
        attempt = await self._repository.acknowledge_attempt(
            notification_id,
            attempt_number,
            organization_id=organization_id,
            claim_token=claim_token,
            status=ATTEMPT_STATUS_RETRYABLE_FAILED,
            completed_at=now,
            failure_classification=_as_value(failure_classification),
            last_error=sanitize_error_summary(error_summary),
        )
        if attempt is None:
            return DeliveryAckResult(attempt=None, parent_updated=False)
        parent_updated = await self._repository.update_parent_delivery(
            notification_id,
            organization_id=organization_id,
            values={
                "status": PARENT_STATUS_RETRYABLE_FAILED,
                "next_attempt_at": retry_at,
                "failure_classification": _as_value(failure_classification),
                "last_error": sanitize_error_summary(error_summary),
            },
        )
        await self._repository.commit()
        logger.info(
            "notification_retry_scheduled notification_id=%s attempt=%s retry_at=%s "
            "classification=%s worker_id=%s",
            notification_id,
            attempt_number,
            retry_at.isoformat(),
            _as_value(failure_classification),
            self._worker_id,
        )
        return DeliveryAckResult(attempt=attempt, parent_updated=parent_updated)

    async def _finalize_parent_success(
        self,
        notification_id: UUID,
        *,
        organization_id: UUID | None,
        status: str,
        delivered: bool,
        now: datetime,
    ) -> bool:
        """Parent CAS: claimable → sent/delivered (best-effort)."""
        values: dict = {
            "status": status,
            "sent_at": now,
            "next_attempt_at": None,
            "failure_classification": None,
            "last_error": None,
        }
        if delivered:
            values["delivered_at"] = now
        return (
            await self._repository.update_parent_delivery(
                notification_id,
                organization_id=organization_id,
                values=values,
            )
            == 1
        )

    def _now(self, now: datetime | None) -> datetime:
        if now is not None:
            return now
        return datetime.now(timezone.utc)


def _as_value(classification: DeliveryFailureClassification | str) -> str:
    return (
        classification.value
        if isinstance(classification, DeliveryFailureClassification)
        else str(classification)
    )


def _merge(base: DeliveryRecoveryResult, part: DeliveryRecoveryResult) -> DeliveryRecoveryResult:
    return DeliveryRecoveryResult(
        scanned=base.scanned,
        recovered=base.recovered + part.recovered,
        permanently_failed=base.permanently_failed + part.permanently_failed,
        skipped=base.skipped + part.skipped,
    )
