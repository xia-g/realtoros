"""B5 ND2 — NotificationDeliveryService: claiming / ack / recovery core.

Delivery runtime (Notification domain, nd1-delivery-audit.md §2/§3/§8):
this module owns the delivery lifecycle state machine — claim due
notifications (durable lease), acknowledge outcomes (CAS), recover expired
claims. It deliberately does NOT:

- call any provider (``NotificationProvider`` Protocol + adapters are ND3);
- schedule anything (scheduler wiring is ND4).

Observability is a SIDE CHANNEL, never a decision input: when wired, the
service emits the ``notification.*`` outbox events (ND4, Transaction B —
same tx as the ack) and records org-less counters/durations (ND5, ND1 §9.3 —
metrics never influence lifecycle decisions).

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
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from uuid import UUID

from backend.services.automation.domain.retry_policy import RetryPolicy
from backend.services.automation.domain.failure import sanitize_error_summary
from backend.services.automation.notification_events import (
    EVENT_NOTIFICATION_CANCELLED,
    EVENT_NOTIFICATION_CLAIMED,
    EVENT_NOTIFICATION_PERMANENTLY_FAILED,
    EVENT_NOTIFICATION_RETRY_SCHEDULED,
    EVENT_NOTIFICATION_SENT,
    NotificationCancelledEvent,
    NotificationClaimedEvent,
    NotificationDeliveryEventEmitter,
    NotificationPermanentlyFailedEvent,
    NotificationRetryScheduledEvent,
    NotificationSentEvent,
)
from backend.services.automation.notification_provider import (
    DeliveryContext,
    NotificationProvider,
    NotificationProviderRegistry,
    ProviderMessage,
    ProviderResult,
    provider_idempotency_key,
)
from backend.services.automation.observability import (
    NOTIFICATION_DELIVERY_ATTEMPTED_TOTAL,
    NOTIFICATION_DELIVERY_CLAIMED_TOTAL,
    NOTIFICATION_DELIVERY_PERMANENT_FAILURE_TOTAL,
    NOTIFICATION_DELIVERY_PROVIDER_REQUEST_DURATION,
    NOTIFICATION_DELIVERY_RECOVERED_TOTAL,
    NOTIFICATION_DELIVERY_RETRY_TOTAL,
    NOTIFICATION_DELIVERY_SENT_TOTAL,
    AutomationMetrics,
)
from backend.services.automation.recipient_resolution import (
    RecipientResolution,
    resolve_recipient_destination,
)
from backend.services.automation.template_registry import (
    NotificationTemplateRegistry,
)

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
#: Cancellation terminal (ND1 §12.1): CAS from requested/retryable_failed only;
#: a cancelled request is NEVER deliverable without a new request.
PARENT_STATUS_CANCELLED = "cancelled"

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
    # Content snapshot for the ND3 executor (recipient resolution + message
    # building happen AFTER the claim transaction committed — the claim
    # carries everything the worker needs WITHOUT re-reading the row).
    user_id: UUID | None = None
    title: str | None = None
    body: str | None = None
    payload: dict | None = None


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
class DeliveryExecutionResult:
    """Aggregate outcome of one ``execute_due_notifications`` pass.

    One unit per claim:
    - ``sent`` — provider accepted (ack success; parent sent/delivered);
    - ``retryable_failed`` — retryable outcome (parent retryable_failed +
      next_attempt_at by the retry policy);
    - ``permanently_failed`` — permanent/policy terminal (parent terminal);
    - ``skipped`` — no recipient at all (``user_id`` None → request stays
      pending, ND1 §7.2);
    - ``cas_lost`` — the ack CAS was lost (stale/foreign claim token or the
      attempt moved past CLAIMED/SENDING): the attempt stays claimed and the
      recovery worker re-queues it (never an error);
    - ``not_wired`` — the executor is not wired (provider registry / contact
      reader missing) or the ``delivery_enabled`` flag is OFF: nothing was
      claimed or executed.
    """

    claimed: int = 0
    sent: int = 0
    retryable_failed: int = 0
    permanently_failed: int = 0
    skipped: int = 0
    cas_lost: int = 0
    not_wired: bool = False

    @property
    def executed(self) -> int:
        """Claims that reached a terminal decision (sent/failed/skipped)."""
        return self.sent + self.retryable_failed + self.permanently_failed + self.skipped


@dataclass(frozen=True, slots=True)
class CancellationResult:
    """Outcome of one ``cancel_notification`` call (ND1 §12.1).

    - ``cancelled`` — the CAS won: requested/retryable_failed → cancelled
      (terminal; the request is never deliverable without a new request).
    - ``not_found`` — no row under the org scope.
    - ``not_cancellable`` — the request is past the cancellable statuses
      (sent/delivered/permanently_failed/cancelled — ``sent`` cannot be
      unsent) OR the CAS was lost to a concurrent transition (claim/ack/
      another cancel). ``status`` is the observed status at read time.
    """

    cancelled: bool = False
    not_found: bool = False
    not_cancellable: bool = False
    status: str | None = None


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
        provider_registry: NotificationProviderRegistry | None = None,
        contact_reader=None,
        membership_reader=None,
        template_registry: NotificationTemplateRegistry | None = None,
        system_user_id=None,
        event_emitter: NotificationDeliveryEventEmitter | None = None,
        metrics: AutomationMetrics | None = None,
    ) -> None:
        self._repository = repository
        self._worker_id = worker_id
        self._policy = retry_policy or NOTIFICATION_DELIVERY_RETRY_POLICY
        self._flags = feature_flags or NotificationDeliveryFeatureFlags()
        # ND3 executor dependencies (all optional — a service without them
        # can still claim/ack/recover; ``execute_due_notifications`` reports
        # ``not_wired`` instead of executing).
        self._provider_registry = provider_registry
        self._contact_reader = contact_reader
        self._membership_reader = membership_reader
        self._template_registry = template_registry
        self._system_user_id = system_user_id
        # ND4 events (optional — a service without an emitter records the
        # lifecycle in the attempt ledger but emits no outbox events).
        self._event_emitter = event_emitter
        # ND5 observability (optional, org-less counters/durations — ND1 §9.3).
        self._metrics = metrics

    # ------------------------------------------------------------------ #
    # observability helper (ND5 — org-less metric names only, ND1 §9.3)   #
    # ------------------------------------------------------------------ #

    def _count(self, name: str, value: int = 1) -> None:
        if self._metrics is not None:
            self._metrics.increment(name, value)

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
        if claims:
            self._count(NOTIFICATION_DELIVERY_CLAIMED_TOTAL, len(claims))
        # ND4 events: notification.claimed for every claim taken. The claim
        # transaction already committed inside ``claim_due_notifications``; the
        # outbox inserts commit here in a SHORT second transaction (documented
        # window: a crash between the two loses only the informational claimed
        # event — the attempt row is durable and the ack events follow). Ack
        # events (sent/retry/permanent) DO commit in the same tx as the ack.
        if self._event_emitter is not None and claims:
            for claim in claims:
                await self._event_emitter.emit_claimed(
                    NotificationClaimedEvent(
                        event_type=EVENT_NOTIFICATION_CLAIMED,
                        notification_id=claim.notification_id,
                        organization_id=claim.organization_id,
                        occurred_at=claim.claimed_at,
                        attempt=claim.attempt_number,
                        user_id=claim.user_id,
                        causation_id=claim.causation_id,
                        correlation_id=claim.correlation_id,
                    ),
                    causation_id=claim.causation_id,
                )
            await self._repository.commit()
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
        channel: str | None = None,
        user_id: UUID | None = None,
        delivered: bool = False,
        now: datetime | None = None,
    ) -> DeliveryAckResult:
        """CLAIMED/SENDING → SENT (or DELIVERED on sync confirmation).

        Receipts stop at sent (ND1 §12.2): ``delivered`` is ONLY set on a
        sync provider confirmation — never faked. The attempt CAS and the
        parent CAS commit together (no lost-ack window). The parent stays
        untouched when its CAS is lost (e.g. request cancelled while sending) —
        the attempt history still records the outcome. ``notification.sent``
        is emitted in the SAME transaction as the ack (Transaction B).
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
        self._count(NOTIFICATION_DELIVERY_SENT_TOTAL)
        parent_updated = await self._finalize_parent_success(
            notification_id,
            organization_id=organization_id,
            status=status,
            delivered=delivered,
            now=now,
        )
        if self._event_emitter is not None:
            await self._event_emitter.emit_sent(
                NotificationSentEvent(
                    event_type=EVENT_NOTIFICATION_SENT,
                    notification_id=notification_id,
                    organization_id=organization_id,
                    occurred_at=now,
                    attempt=attempt_number,
                    user_id=user_id,
                    channel=channel,
                    provider_type=provider_type,
                    provider_message_id=provider_message_id,
                    delivered=delivered,
                ),
                causation_id=attempt.causation_id,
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
        channel: str | None = None,
        user_id: UUID | None = None,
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
                channel=channel,
                user_id=user_id,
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
                channel=channel,
                user_id=user_id,
                now=now,
            )
        return await self._finalize_retryable(
            notification_id,
            organization_id=organization_id,
            claim_token=claim_token,
            attempt_number=attempt_number,
            failure_classification=failure_classification,
            error_summary=error_summary,
            channel=channel,
            user_id=user_id,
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
        channel: str | None = None,
        user_id: UUID | None = None,
        now: datetime | None = None,
    ) -> DeliveryAckResult:
        """CLAIMED/SENDING → PERMANENTLY_FAILED (terminal, no retry).

        Terminal on both the attempt and the parent — the request is never
        deliverable without a new request (ND1 §12.1 semantics).
        ``notification.permanently_failed`` is emitted in the SAME
        transaction as the ack (Transaction B).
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
        self._count(NOTIFICATION_DELIVERY_PERMANENT_FAILURE_TOTAL)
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
        if self._event_emitter is not None:
            await self._event_emitter.emit_permanently_failed(
                NotificationPermanentlyFailedEvent(
                    event_type=EVENT_NOTIFICATION_PERMANENTLY_FAILED,
                    notification_id=notification_id,
                    organization_id=organization_id,
                    occurred_at=now,
                    attempt=attempt_number,
                    user_id=user_id,
                    channel=channel,
                    provider_type=attempt.provider_type,
                    failure_classification=_as_value(failure_classification),
                    last_error=sanitize_error_summary(error_summary),
                    causation_id=attempt.causation_id,
                    correlation_id=attempt.correlation_id,
                ),
                causation_id=attempt.causation_id,
            )
        await self._repository.commit()
        return DeliveryAckResult(attempt=attempt, parent_updated=parent_updated)

    # ------------------------------------------------------------------ #
    # Cancellation (ND1 §12.1 — CAS; ``notification.cancelled`` in the     #
    # same tx as the parent CAS)                                           #
    # ------------------------------------------------------------------ #

    async def cancel_notification(
        self,
        notification_id: UUID,
        *,
        organization_id: UUID | None,
        actor: str | None = None,
        now: datetime | None = None,
    ) -> CancellationResult:
        """Cancel a pending/retryable request (ND1 §12.1 CAS).

        CAS: ``status IN (pending, retryable_failed) → cancelled``
        (terminal — a cancelled request is NEVER deliverable without a new
        request). ``sent``/``delivered``/``permanently_failed`` are NOT
        cancellable (sent cannot be unsent); a repeated cancel of an
        already-cancelled request is ``not_cancellable`` (stable, no error).

        Cancellation race with a claimed/acknowledging worker: the parent
        CAS is the single decision point. If the request is claimed
        (attempt CLAIMED/SENDING in flight) the parent is still
        pending/retryable_failed → the cancel CAS wins and the parent
        becomes cancelled; the in-flight ack's parent CAS then loses
        (``parent_updated=False`` — the attempt history still records the
        outcome, ND1 §12.1). If a concurrent ack won the parent first
        (sent/permanently_failed), the cancel CAS loses → ``not_cancellable``
        with the observed status.

        ``notification.cancelled`` is emitted in the SAME transaction as the
        parent CAS (Transaction B semantics — the event commits atomically
        with the transition).
        """
        now = self._now(now)
        # Read the parent under the org scope (I28: cross-org reads as
        # absent — never an existence hint).
        existing = await self._repository.get_notification(notification_id)
        if existing is None or existing.organization_id != organization_id:
            return CancellationResult(not_found=True)
        if existing.status not in PARENT_CLAIMABLE_STATUSES:
            # sent/delivered/permanently_failed/cancelled — not cancellable
            # (sent cannot be unsent); a repeated cancel is a stable no-op.
            logger.info(
                "notification_cancel_rejected notification_id=%s status=%s actor=%s",
                notification_id,
                existing.status,
                actor or self._worker_id,
            )
            return CancellationResult(not_cancellable=True, status=existing.status)
        cancelled = await self._repository.cancel_notification(
            notification_id,
            organization_id=organization_id,
            now=now,
        )
        if not cancelled:
            # The CAS was lost to a concurrent transition (an ack/claim/another
            # cancel landed between the read and the UPDATE) — read the parent
            # once more for the observed status (best-effort; the ack history
            # still records the outcome).
            observed = await self._repository.get_notification(notification_id)
            observed_status = (
                observed.status
                if observed is not None and observed.organization_id == organization_id
                else existing.status
            )
            logger.info(
                "notification_cancel_cas_lost notification_id=%s status=%s actor=%s",
                notification_id,
                observed_status,
                actor or self._worker_id,
            )
            return CancellationResult(not_cancellable=True, status=observed_status)
        if self._event_emitter is not None:
            await self._event_emitter.emit_cancelled(
                NotificationCancelledEvent(
                    event_type=EVENT_NOTIFICATION_CANCELLED,
                    notification_id=notification_id,
                    organization_id=organization_id,
                    occurred_at=now,
                    user_id=existing.user_id,
                    causation_id=existing.causation_id,
                    correlation_id=existing.correlation_id,
                ),
                causation_id=existing.causation_id,
            )
        await self._repository.commit()
        logger.info(
            "notification_cancelled notification_id=%s org=%s actor=%s",
            notification_id,
            organization_id,
            actor or self._worker_id,
        )
        return CancellationResult(cancelled=True, status=PARENT_STATUS_CANCELLED)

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
            self._count(NOTIFICATION_DELIVERY_RECOVERED_TOTAL)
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
        self._count(NOTIFICATION_DELIVERY_PERMANENT_FAILURE_TOTAL)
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
    # Delivery execution (ND3) — claim → resolve → send → ack            #
    # ------------------------------------------------------------------ #

    async def execute_due_notifications(
        self,
        batch_size: int,
        worker_id: str | None = None,
        *,
        lease_seconds: int = 300,
        now: datetime | None = None,
    ) -> DeliveryExecutionResult:
        """Execute one bounded batch of due notifications (ND3 loop).

        ``claim → resolve destination/template (outside any tx) → provider
        send (outside any tx) → ack`` (Transaction B, CAS claim_token).
        Resolution and the provider call happen AFTER the claim transaction
        committed — never hold a lock during the provider call (ND1 §2/I23).

        Gated by ``delivery_enabled`` (umbrella flag, ND1 §10) AND
        ``claiming_enabled`` (claim_due's own gate). Not wired (no provider
        registry / contact reader) → explicit ``not_wired`` result: nothing
        claimed, nothing sent.

        Provider-send idempotency: every attempt of the same notification
        sends the SAME ``provider_idempotency_key``
        (``notification:{notification_id}``) — retries reuse the key, so a
        key-supporting provider dedupes the accepted-then-crash retry (no
        duplicate send). Local duplicate suppression: the deterministic key
        is the ONLY runtime-side mechanism; if the provider does NOT support
        keys, a crash after provider accept and before ack can deliver twice
        — documented uncertainty window (the runtime cannot observe the
        first accept).

        The ack CAS requires the claim token (stale/foreign token → CAS
        lost); a lost CAS is counted ``cas_lost`` and left to the recovery
        worker — never an error.
        """
        if not self._flags.delivery_enabled:
            logger.info(
                "notification_delivery_disabled worker_id=%s", self._worker_id
            )
            return DeliveryExecutionResult(not_wired=True)
        if self._provider_registry is None or self._contact_reader is None:
            logger.warning(
                "notification_executor_not_wired worker_id=%s "
                "(provider_registry=%s contact_reader=%s)",
                self._worker_id,
                self._provider_registry is not None,
                self._contact_reader is not None,
            )
            return DeliveryExecutionResult(not_wired=True)

        anchor = now or self._now(None)
        claims = await self.claim_due(
            batch_size,
            worker_id,
            lease_seconds=lease_seconds,
            now=anchor,
        )
        result = DeliveryExecutionResult(claimed=len(claims))
        for claim in claims:
            result = _merge_execution(
                result, await self._execute_one(claim, now=anchor)
            )
        return result

    async def _execute_one(
        self, claim: DeliveryClaim, *, now: datetime
    ) -> DeliveryExecutionResult:
        """Execute ONE claimed notification (recipient → content → send → ack)."""
        nid = claim.notification_id

        # 1. Recipient destination — contact boundary ONLY (ND1 §7.1):
        #    no hardcoded addresses, no direct Automation access to
        #    users.email/phone, SYSTEM_USER_ID never a tenant recipient.
        resolution: RecipientResolution = await resolve_recipient_destination(
            organization_id=claim.organization_id,
            user_id=claim.user_id,
            contact_reader=self._contact_reader,
            membership_reader=self._membership_reader,
            system_user_id=self._system_user_id,
        )
        if resolution.skipped:
            # No recipient at all (user_id None) — the request STAYS pending
            # until cancellation/policy (ND1 §7.2); audit invalid_recipient.
            logger.info(
                "notification_invalid_recipient notification_id=%s attempt=%s "
                "worker_id=%s (no recipient — stays pending)",
                nid,
                claim.attempt_number,
                self._worker_id,
            )
            return DeliveryExecutionResult(skipped=1)
        if not resolution.resolved:
            # Permanent/policy terminal (missing_contact / policy_specific /
            # invalid_destination) — decided BEFORE any provider call.
            return await self._ack_permanent_from_claim(
                claim,
                classification=resolution.failure_classification,
                error_summary=resolution.reason,
                now=now,
            )

        # 2. Content — template ownership is the Notification runtime
        #    (ND1 §7.3): v1 has NO template system → rendering DEFERRED,
        #    the plain request body passes through; a configured registry
        #    enforces the allowlist (unknown key → permanent config failure).
        content = await self._resolve_content(claim)
        if content is None:
            return await self._ack_permanent_from_claim(
                claim,
                classification=DeliveryFailureClassification.TEMPLATE_MISSING,
                error_summary="template_key not in registry allowlist",
                now=now,
            )

        # 3. Provider for the channel — registry check BEFORE the provider
        #    call: a channel without a configured provider is a permanent
        #    failure (never a silent drop, ND1 §8.3).
        provider = self._provider_registry.provider_for(resolution.channel)
        if provider is None:
            return await self._ack_permanent_from_claim(
                claim,
                classification=DeliveryFailureClassification.UNSUPPORTED_CHANNEL,
                error_summary=f"no provider configured for channel {resolution.channel}",
                now=now,
            )

        # 4. Provider send — outside any transaction. The message carries
        #    the resolved destination + content ONLY inside the message
        #    (never in logs/metrics/events — privacy, plan §11.2).
        message = ProviderMessage(
            notification_id=nid,
            channel=resolution.channel,
            destination=resolution.destination,
            subject=content[0],
            body=content[1],
            provider_idempotency_key=provider_idempotency_key(nid),
            metadata={
                "template_key": claim.template_key,
                "notification_type": claim.notification_type,
                "organization_id": (
                    str(claim.organization_id) if claim.organization_id else None
                ),
                "attempt": claim.attempt_number,
            },
        )
        context = DeliveryContext(
            notification_id=nid,
            organization_id=claim.organization_id,
            attempt_number=claim.attempt_number,
            correlation_id=claim.correlation_id,
            causation_id=claim.causation_id,
            template_key=claim.template_key,
        )
        try:
            # ND5: attempted_total counts every provider invocation (a raise
            # is still an attempt); the duration histogram wraps the send.
            self._count(NOTIFICATION_DELIVERY_ATTEMPTED_TOTAL)
            started = time.monotonic()
            try:
                result = await provider.send(message, context)
            finally:
                if self._metrics is not None:
                    self._metrics.record_duration(
                        NOTIFICATION_DELIVERY_PROVIDER_REQUEST_DURATION,
                        time.monotonic() - started,
                    )
        except Exception as exc:  # noqa: BLE001
            # The contract says adapters translate errors into
            # ProviderResult; ANY exception escaping is an unknown-outcome
            # event (the stub's accepted-then-crash simulation included) →
            # retryable, with the deterministic idempotency key protecting
            # against duplicate sends on the retry.
            logger.warning(
                "notification_provider_exception notification_id=%s attempt=%s "
                "provider=%s error_type=%s",
                nid,
                claim.attempt_number,
                provider.provider_type,
                type(exc).__name__,
            )
            result = ProviderResult(
                retryable_failure=True,
                failure_classification=DeliveryFailureClassification.TRANSIENT_DEPENDENCY,
                error_summary=sanitize_error_summary(
                    f"provider send raised {type(exc).__name__}"
                ),
            )

        # 5. Acknowledge — Transaction B (attempt CAS + parent CAS commit
        #    together; the claim token is the lease proof).
        return await self._ack_provider_result(
            claim, provider=provider, result=result, now=now
        )

    async def _resolve_content(
        self, claim: DeliveryClaim,
    ) -> tuple[str | None, str] | None:
        """Subject/body for the message (template ownership, ND1 §7.3).

        v1: NO template system in the repository → rendering DEFERRED: the
        plain request title/body pass through verbatim and ``template_key``
        stays a hint. When a CONFIGURED registry is wired
        (``configured=True``), the allowlist is enforced — an unknown key
        returns None and the caller acks permanent ``template_missing``
        BEFORE any provider call (permanent config failure, no retry loop).
        """
        if claim.template_key is None or self._template_registry is None:
            return (claim.title, claim.body or "")
        if not self._template_registry.configured:
            # Empty v1 registry (EmptyTemplateRegistry) — hint mode.
            return (claim.title, claim.body or "")
        outcome = await self._template_registry.render(
            claim.template_key, claim.payload
        )
        if not outcome.known or outcome.rendered is None:
            return None
        return (outcome.rendered.subject, outcome.rendered.body)

    async def _ack_provider_result(
        self,
        claim: DeliveryClaim,
        *,
        provider: NotificationProvider,
        result: ProviderResult,
        now: datetime,
    ) -> DeliveryExecutionResult:
        """Map a ProviderResult to the matching ack (Transaction B)."""
        nid, org, token, attempt = (
            claim.notification_id,
            claim.organization_id,
            claim.claim_token,
            claim.attempt_number,
        )
        if result.accepted:
            # Stop at accepted (ND1 §12.2): sent, or delivered ONLY on a
            # sync provider confirmation — never faked.
            ack = await self.acknowledge_success(
                nid,
                organization_id=org,
                claim_token=token,
                attempt_number=attempt,
                provider_type=provider.provider_type,
                provider_message_id=result.provider_message_id,
                delivered=result.delivered,
                now=now,
            )
        elif result.retryable_failure:
            ack = await self.acknowledge_retryable(
                nid,
                organization_id=org,
                claim_token=token,
                attempt_number=attempt,
                failure_classification=(
                    result.failure_classification
                    or DeliveryFailureClassification.TRANSIENT_DEPENDENCY
                ),
                error_summary=result.error_summary,
                now=now,
            )
        elif result.permanent_failure:
            ack = await self.acknowledge_permanent(
                nid,
                organization_id=org,
                claim_token=token,
                attempt_number=attempt,
                failure_classification=(
                    result.failure_classification
                    or DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION
                ),
                error_summary=result.error_summary,
                now=now,
            )
        else:
            # Empty ProviderResult — contract violation, terminal (R1 poison
            # rule: never retry-loop on an unclassified outcome).
            ack = await self.acknowledge_permanent(
                nid,
                organization_id=org,
                claim_token=token,
                attempt_number=attempt,
                failure_classification=DeliveryFailureClassification.UNKNOWN,
                error_summary="provider returned an empty ProviderResult",
                now=now,
            )
        return _execution_from_ack(ack)

    async def _ack_permanent_from_claim(
        self,
        claim: DeliveryClaim,
        *,
        classification: DeliveryFailureClassification | str | None,
        error_summary: str | None,
        now: datetime,
    ) -> DeliveryExecutionResult:
        """Permanent ack for a claim that never reached the provider."""
        ack = await self.acknowledge_permanent(
            notification_id=claim.notification_id,
            organization_id=claim.organization_id,
            claim_token=claim.claim_token,
            attempt_number=claim.attempt_number,
            failure_classification=(
                classification or DeliveryFailureClassification.UNKNOWN
            ),
            error_summary=error_summary,
            now=now,
        )
        return _execution_from_ack(ack)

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
        channel: str | None = None,
        user_id: UUID | None = None,
        now: datetime,
    ) -> DeliveryAckResult:
        """Retryable ack: attempt CAS + parent requeue in one transaction.

        ``notification.retry_scheduled`` is emitted in the SAME transaction
        as the ack (Transaction B) with the scheduled ``retry_at``.
        """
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
        self._count(NOTIFICATION_DELIVERY_RETRY_TOTAL)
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
        if self._event_emitter is not None:
            await self._event_emitter.emit_retry_scheduled(
                NotificationRetryScheduledEvent(
                    event_type=EVENT_NOTIFICATION_RETRY_SCHEDULED,
                    notification_id=notification_id,
                    organization_id=organization_id,
                    occurred_at=now,
                    attempt=attempt_number,
                    user_id=user_id,
                    channel=channel,
                    provider_type=attempt.provider_type,
                    failure_classification=_as_value(failure_classification),
                    retry_at=retry_at,
                    causation_id=attempt.causation_id,
                    correlation_id=attempt.correlation_id,
                ),
                causation_id=attempt.causation_id,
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


def _execution_from_ack(ack: DeliveryAckResult) -> DeliveryExecutionResult:
    """Map one ack outcome to an execution unit.

    ``attempt is None`` → the CAS was lost (stale/foreign claim token,
    already-finalized attempt) → ``cas_lost`` (the recovery worker re-queues
    it; never an error). Otherwise the ATTEMPT status decides the bucket —
    this keeps the count honest when a retryable ack escalates to the
    permanent path (R1 poison rule) or an exhaustion ack lands permanently.
    """
    if ack.attempt is None:
        return DeliveryExecutionResult(cas_lost=1)
    status = ack.attempt.status
    if status in (ATTEMPT_STATUS_SENT, ATTEMPT_STATUS_DELIVERED):
        return DeliveryExecutionResult(sent=1)
    if status == ATTEMPT_STATUS_RETRYABLE_FAILED:
        return DeliveryExecutionResult(retryable_failed=1)
    if status == ATTEMPT_STATUS_PERMANENTLY_FAILED:
        return DeliveryExecutionResult(permanently_failed=1)
    # Unexpected status (defensive): treat as lost — nothing to count.
    return DeliveryExecutionResult(cas_lost=1)


def _merge_execution(
    base: DeliveryExecutionResult, part: DeliveryExecutionResult
) -> DeliveryExecutionResult:
    return DeliveryExecutionResult(
        claimed=base.claimed,
        sent=base.sent + part.sent,
        retryable_failed=base.retryable_failed + part.retryable_failed,
        permanently_failed=base.permanently_failed + part.permanently_failed,
        skipped=base.skipped + part.skipped,
        cas_lost=base.cas_lost + part.cas_lost,
        not_wired=base.not_wired or part.not_wired,
    )
