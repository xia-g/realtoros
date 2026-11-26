"""Outbox producer managing atomic dedup, sequencing, and outbox staging."""
from typing import Dict, Any, List, Set, Tuple
from uuid import UUID, uuid4
from datetime import datetime, timezone
from backend.platform.outbox.models import OutboxEvent


class OutboxProducer:
    """Manages transactional staging of domain events in the outbox.
    
    Guarantees:
    1. Global identity check via simulated event_dedup side-table.
    2. Monotonic, gapless consecutive sequence allocation per aggregate.
    3. Partitioned outbox row staging with composite PK (occurred_at, event_id).
    """

    def __init__(self):
        self._event_dedup: Set[UUID] = set()
        self._aggregate_sequences: Dict[Tuple[str, UUID], int] = {}
        self._staged_events: List[OutboxEvent] = []

    def stage_event(
        self,
        tenant_id: UUID,
        aggregate_type: str,
        aggregate_id: UUID,
        event_type: str,
        payload: Dict[str, Any],
        event_id: UUID = None,
        occurred_at: datetime = None,
    ) -> OutboxEvent:
        """Stage an event atomically with dedup check and sequence increment."""
        eid = event_id or uuid4()
        now = occurred_at or datetime.now(timezone.utc)

        # 1. Global identity check (simulates outbox.event_dedup PK)
        if eid in self._event_dedup:
            raise ValueError(f"Duplicate event identity detected: {eid}")
        self._event_dedup.add(eid)

        # 2. Allocate consecutive per-aggregate sequence (simulates outbox.aggregate_sequences)
        seq_key = (aggregate_type, aggregate_id)
        current_seq = self._aggregate_sequences.get(seq_key, 0) + 1
        self._aggregate_sequences[seq_key] = current_seq

        # 3. Create OutboxEvent
        event = OutboxEvent(
            event_id=eid,
            occurred_at=now,
            tenant_id=tenant_id,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            aggregate_seq=current_seq,
            event_type=event_type,
            payload=payload,
            status="PENDING",
        )
        self._staged_events.append(event)
        return event

    def poll_staged(self) -> List[OutboxEvent]:
        """Retrieve and clear staged events upon successful commit."""
        events = list(self._staged_events)
        self._staged_events.clear()
        return events
