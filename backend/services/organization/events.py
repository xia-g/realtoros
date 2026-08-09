"""org.member.* integration events — Transactional Outbox emitter (OM.P2, I26).

Freeze §7 / proposal §10: every lifecycle mutation writes its integration event
into ``event_outbox`` in the SAME transaction as the membership write
(Transactional Outbox, I10). The service NEVER calls the broker directly — the
only emission path is ``OrganizationMembershipEventEmitter.emit``.

v1 emitted events (freeze §7):
    org.member.created · org.member.suspended · org.member.revoked ·
    org.member.archived · org.member.role_assigned

v2 frozen contracts (NOT emitted in v1 — reactivate and role_revoked are
deferred, freeze §4/§7): org.member.activated · org.member.role_revoked.
The constants exist so consumers can pin the future contract, but there is no
code path that emits them.

Envelope (freeze §7): event_id, event_type, event_version=1, occurred_at,
organization_id, membership_id, user_id, causation_id, correlation_id, actor,
source, state. Payloads follow proposal §10 (versioned, additive-only).
Serialization is deterministic (``sort_keys=True``); re-emission with the same
event_id is idempotent (``ON CONFLICT (id) DO UPDATE``) — replay-safe.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.domain_events import DomainEvent
from backend.core.integration_event import EventAdapter, IntegrationEvent
from backend.services.organization.repositories import OrganizationMembershipRecord

# ---------------------------------------------------------------------------
# Event type constants (freeze §7)
# ---------------------------------------------------------------------------

ORG_MEMBER_CREATED = "org.member.created"
ORG_MEMBER_SUSPENDED = "org.member.suspended"
ORG_MEMBER_REVOKED = "org.member.revoked"
ORG_MEMBER_ARCHIVED = "org.member.archived"
ORG_MEMBER_ROLE_ASSIGNED = "org.member.role_assigned"

#: v2 frozen contracts — declared for consumer pinning, NEVER emitted in v1.
ORG_MEMBER_ACTIVATED = "org.member.activated"
ORG_MEMBER_ROLE_REVOKED = "org.member.role_revoked"

#: The complete v1 emission set (freeze §7). Anything outside this set has no
#: emitter path by construction.
V1_EMITTED_EVENTS: frozenset[str] = frozenset(
    {
        ORG_MEMBER_CREATED,
        ORG_MEMBER_SUSPENDED,
        ORG_MEMBER_REVOKED,
        ORG_MEMBER_ARCHIVED,
        ORG_MEMBER_ROLE_ASSIGNED,
    }
)

#: event_version for every v1 event (freeze §7: event_version=1; new fields are
#: additive, version bump only on breaking change — ADR-006 heritage).
EVENT_VERSION = 1

AGGREGATE_TYPE = "OrganizationMembership"
PRODUCER = "organization-membership-service"

#: actor identity for system actions (freeze §10.2: provenance actor=system).
SYSTEM_ACTOR = "system"


class OrganizationMembershipEventEmitter:
    """Writes org.member.* events into ``event_outbox`` (I26).

    One tx with the membership write: this class only INSERTs into the outbox;
    it never commits (the caller owns the transaction — mutation + event are
    atomic). The INSERT is idempotent per event_id (``ON CONFLICT (id) DO
    UPDATE``) so a retried emission cannot duplicate a row (replay-safe).
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def emit(
        self,
        *,
        event_type: str,
        record: OrganizationMembershipRecord,
        prev_role_code: str | None = None,
        actor: UUID | None = None,
        source: str,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        event_id: UUID | None = None,
        now: datetime | None = None,
    ) -> IntegrationEvent:
        """Build the frozen envelope and INSERT it into the outbox.

        Args:
            event_type: one of ``V1_EMITTED_EVENTS`` (asserted).
            record: the membership state AFTER the transition (current status
                becomes the envelope ``state``).
            prev_role_code: for ``org.member.role_assigned`` — the previous
                role (proposal §10); ignored otherwise.
            actor: acting user UUID; None = system actor (I28).
            source: provenance source value (api|import|system).
            correlation_id: caller-provided or a fresh UUID (I4); propagated
                to metadata verbatim.
            causation_id: parent event id when this event is caused by another
                (I4); None for command-originated events.
            event_id: stable event id for idempotent re-emission; defaults to
                a fresh UUID.

        Raises:
            AssertionError: event_type is not in the v1 emission set.
        """
        assert event_type in V1_EMITTED_EVENTS, (
            f"{event_type!r} has no v1 emission path (freeze §7: v2 events "
            f"{ORG_MEMBER_ACTIVATED}/{ORG_MEMBER_ROLE_REVOKED} are NOT emitted)"
        )
        occurred_at = now or datetime.now(timezone.utc)
        eid = event_id or uuid4()
        actor_str = str(actor) if actor is not None else SYSTEM_ACTOR
        corr_id = correlation_id or str(uuid4())

        envelope = self._build_envelope(
            event_type=event_type,
            event_id=eid,
            occurred_at=occurred_at,
            record=record,
            prev_role_code=prev_role_code,
            actor=actor_str,
            source=source,
            correlation_id=corr_id,
            causation_id=causation_id,
        )

        domain_event = DomainEvent(
            event_type=event_type,
            entity_type=AGGREGATE_TYPE,
            entity_id=record.id,
            actor_id=actor_str,
            correlation_id=corr_id,
            payload=envelope,
            occurred_at=occurred_at,
        )

        integration_event = EventAdapter.to_integration(
            domain_event,
            aggregate_type=AGGREGATE_TYPE,
            metadata={
                "producer": PRODUCER,
                "actor": actor_str,
                "source": source,
                "event_version": EVENT_VERSION,
                "state": record.status,
            },
            parent_event_id=causation_id,
        )
        # EventAdapter mints its own event_id; pin it to the caller's event_id
        # so the outbox row id == envelope event_id (freeze §7: idempotent
        # re-emission via ON CONFLICT (id) DO UPDATE — replay-safe).
        integration_event = replace(integration_event, event_id=eid)

        await self._insert_outbox(integration_event, envelope)
        return integration_event

    # ------------------------------------------------------------------ #
    # internals                                                          #
    # ------------------------------------------------------------------ #

    def _build_envelope(
        self,
        *,
        event_type: str,
        event_id: UUID,
        occurred_at: datetime,
        record: OrganizationMembershipRecord,
        prev_role_code: str | None,
        actor: str,
        source: str,
        correlation_id: str,
        causation_id: str | None,
    ) -> dict:
        """Frozen envelope (freeze §7) + proposal §10 payload fields.

        Deterministic: keys are fixed per event type; timestamps are UTC
        ISO-8601; serialization happens with ``sort_keys=True``.
        """
        envelope: dict = {
            "event_id": str(event_id),
            "event_type": event_type,
            "event_version": EVENT_VERSION,
            "occurred_at": occurred_at.isoformat(),
            "organization_id": str(record.organization_id),
            "membership_id": str(record.id),
            "user_id": str(record.user_id),
            "causation_id": causation_id,
            "correlation_id": correlation_id,
            "actor": actor,
            "source": source,
            "state": record.status,
        }
        if event_type == ORG_MEMBER_CREATED:
            envelope.update(
                {
                    "role_code": record.role_code,
                    "status": record.status,
                    "joined_at": record.joined_at.isoformat() if record.joined_at else None,
                }
            )
        elif event_type == ORG_MEMBER_SUSPENDED:
            envelope["suspended_at"] = (
                record.suspended_at.isoformat() if record.suspended_at else None
            )
        elif event_type == ORG_MEMBER_REVOKED:
            envelope["revoked_at"] = (
                record.revoked_at.isoformat() if record.revoked_at else None
            )
        elif event_type == ORG_MEMBER_ARCHIVED:
            envelope["archived_at"] = (
                record.archived_at.isoformat() if record.archived_at else None
            )
        elif event_type == ORG_MEMBER_ROLE_ASSIGNED:
            envelope.update(
                {
                    "role_code": record.role_code,
                    "prev_role_code": prev_role_code,
                }
            )
        return envelope

    async def _insert_outbox(
        self, integration_event: IntegrationEvent, envelope: dict
    ) -> None:
        """INSERT into event_outbox in the caller's tx; idempotent per event_id.

        Pattern: deal_lifecycle_service._emit_status_changed_event (raw SQL,
        ON CONFLICT (id) DO UPDATE). Deterministic serialization: sort_keys.
        """
        event_dict = integration_event.to_dict()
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
                "id": str(integration_event.event_id),
                "event_type": integration_event.event_type,
                "aggregate_type": integration_event.aggregate_type,
                "aggregate_id": integration_event.aggregate_id,
                "payload": json.dumps(envelope, sort_keys=True, default=str),
                "metadata": json.dumps(event_dict.get("metadata") or {}, sort_keys=True, default=str),
            },
        )
