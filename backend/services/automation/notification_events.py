"""B5 ND4 — Notification delivery v1 events: DTOs, type constants, emitter seam.

Notification domain (nd1-delivery-audit.md §9.1 — events v1, ONLY supported
transitions, through the Transactional Outbox, I10):

- ``notification.claimed``             — a worker claimed a due request (attempt row)
- ``notification.sent``                — provider ACCEPTED (receipts stop at sent,
                                         ND1 §12.2; ``delivered`` flag ONLY on a
                                         sync provider confirmation — never faked)
- ``notification.retry_scheduled``     — retryable failure + next_attempt_at
- ``notification.permanently_failed``  — terminal rejection / exhaustion
- ``notification.cancelled``           — request cancelled (CAS)

Every event carries: ``event_id``, ``notification_id``, ``organization_id``
(org where tenant), recipient identity (``user_id`` — safe), ``channel``,
``provider_type``, ``provider_message_id`` (safe), ``attempt``, ``occurred_at``
(I18 UTC), failure class (failure statuses), ``causation_id`` / ``correlation_id``
(I4). NEVER raw destinations, NEVER message bodies (privacy, plan §11.2).

The event_type strings follow the frozen codebase convention (``reminder.sent``
— no version suffix; the version lives in outbox metadata ``event_version``).
The ``.v1`` suffix in the ND1 document is the DOCUMENTED vocabulary name; the
physical event_type is the same convention as every other outbox event.

The emitter Protocol is flush-only: it INSERTs into ``event_outbox`` in the
CALLER's transaction and never commits. For ack events the delivery service
emits BEFORE its own ``commit()`` — the event commits atomically with the
attempt + parent CAS (Transaction B, "outbox в той же tx что ack"). For the
claimed event the service emits right after the claim transaction committed
(a documented separate short tx — see notification_delivery_service.py).

Stdlib-only module (dataclasses + uuid + datetime) — infra adapters implement
the Protocol (``SQLAlchemyNotificationDeliveryEventEmitter``, adapters.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID, uuid4

# --------------------------------------------------------------------------- #
# Event type constants (freeze §5.2 convention — no version suffix;            #
# event_version=1 lives in outbox metadata)                                    #
# --------------------------------------------------------------------------- #

EVENT_NOTIFICATION_CLAIMED = "notification.claimed"
EVENT_NOTIFICATION_SENT = "notification.sent"
EVENT_NOTIFICATION_RETRY_SCHEDULED = "notification.retry_scheduled"
EVENT_NOTIFICATION_PERMANENTLY_FAILED = "notification.permanently_failed"
EVENT_NOTIFICATION_CANCELLED = "notification.cancelled"

#: event_version stamped into outbox metadata (freeze §5.2 — additive fields
#: only, version bump on breaking change).
NOTIFICATION_EVENT_VERSION = 1


# --------------------------------------------------------------------------- #
# DTOs                                                                         #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class NotificationEvent:
    """Base notification delivery event — shared envelope fields (ND1 §9.1).

    ``event_id`` defaults to a fresh uuid4 at construction (the outbox insert
    is idempotent per event_id — a re-emitted event keeps its id). Recipient
    identity is ``user_id`` ONLY — never a raw destination/address.
    """

    event_type: str
    notification_id: UUID
    organization_id: UUID | None
    occurred_at: datetime
    attempt: int = 0
    event_id: UUID = field(default_factory=uuid4)
    user_id: UUID | None = None
    channel: str | None = None
    provider_type: str | None = None
    provider_message_id: str | None = None
    failure_classification: str | None = None
    causation_id: str | None = None
    correlation_id: str | None = None


@dataclass(frozen=True, slots=True)
class NotificationClaimedEvent(NotificationEvent):
    """notification.claimed — a worker took a due request (attempt row created).

    Channel/provider are NOT yet known at claim time (recipient resolution and
    the provider call happen after the claim transaction) — they stay None and
    the follow-up sent/retry/permanent events carry them.
    """


@dataclass(frozen=True, slots=True)
class NotificationSentEvent(NotificationEvent):
    """notification.sent — provider accepted the message (ND1 §12.2).

    ``delivered`` is True ONLY on a sync provider confirmation — never faked.
    ``provider_message_id`` is the SAFE provider-side id (never a destination).
    """

    delivered: bool = False


@dataclass(frozen=True, slots=True)
class NotificationRetryScheduledEvent(NotificationEvent):
    """notification.retry_scheduled — retryable failure + next_attempt_at."""

    retry_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class NotificationPermanentlyFailedEvent(NotificationEvent):
    """notification.permanently_failed — terminal rejection / exhaustion."""

    last_error: str | None = None


@dataclass(frozen=True, slots=True)
class NotificationCancelledEvent(NotificationEvent):
    """notification.cancelled — request cancelled (CAS, terminal)."""


# --------------------------------------------------------------------------- #
# Emitter seam (flush-only — the delivery service owns the transaction)        #
# --------------------------------------------------------------------------- #


@runtime_checkable
class NotificationDeliveryEventEmitter(Protocol):
    """Writes ``notification.*`` events into the Transactional Outbox (I10).

    The emitter INSERTs in the CALLER's transaction — it NEVER commits; the
    delivery service owns the transaction boundary (ack events are emitted
    BEFORE the ack commit — same tx as the attempt + parent CAS).
    """

    async def emit_claimed(
        self, event: NotificationClaimedEvent, *, causation_id: str | None = None
    ) -> None: ...

    async def emit_sent(
        self, event: NotificationSentEvent, *, causation_id: str | None = None
    ) -> None: ...

    async def emit_retry_scheduled(
        self,
        event: NotificationRetryScheduledEvent,
        *,
        causation_id: str | None = None,
    ) -> None: ...

    async def emit_permanently_failed(
        self,
        event: NotificationPermanentlyFailedEvent,
        *,
        causation_id: str | None = None,
    ) -> None: ...

    async def emit_cancelled(
        self, event: NotificationCancelledEvent, *, causation_id: str | None = None
    ) -> None: ...
