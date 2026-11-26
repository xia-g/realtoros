"""Base domain primitives: Entity, ValueObject, DomainEvent, AggregateRoot."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
from uuid import UUID, uuid4
from backend.platform.errors.base import ConcurrencyError


@dataclass
class Entity:
    """Base domain entity with unique identity."""
    id: UUID = field(default_factory=uuid4)


@dataclass(frozen=True)
class ValueObject:
    """Base immutable value object."""
    pass


@dataclass
class DomainEvent:
    """Base domain event emitted upon state mutations."""
    event_id: UUID = field(default_factory=uuid4)
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    aggregate_type: str = ""
    aggregate_id: UUID = field(default=None)
    tenant_id: UUID = field(default=None)
    event_type: str = ""
    payload: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AggregateRoot(Entity):
    """Base Aggregate Root implementing optimistic concurrency and domain events.
    
    Invariants:
    1. Optimistic Concurrency (VC-1): version is incremented on every business mutation.
       Persistence repositories assert version matches during updates.
    2. Soft Delete: deleted_at records logical deletion timestamp; repositories filter by default.
    3. Event Sourcing Lite / Outbox Staging: uncommitted events are polled on UoW commit.
    """
    tenant_id: UUID = field(default=None)
    version: int = 1
    deleted_at: Optional[datetime] = None
    _uncommitted_events: List[DomainEvent] = field(default_factory=list, init=False, repr=False)

    def record_event(self, event: DomainEvent) -> None:
        """Stage a domain event to be dispatched on unit-of-work commit."""
        self._uncommitted_events.append(event)

    def poll_uncommitted_events(self) -> List[DomainEvent]:
        """Retrieve and clear staged uncommitted domain events."""
        events = list(self._uncommitted_events)
        self._uncommitted_events.clear()
        return events

    def increment_version(self) -> None:
        """Increment version counter on state mutation."""
        self.version += 1

    def mark_deleted(self) -> None:
        """Soft-delete aggregate by recording timestamp."""
        self.deleted_at = datetime.now(timezone.utc)
        self.increment_version()

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None
