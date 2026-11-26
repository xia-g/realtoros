"""Unit of Work protocol and transactional boundaries."""
from typing import Protocol, List, Any
from backend.platform.outbox.producer import OutboxProducer


class UnitOfWork(Protocol):
    """Transactional boundary managing repository changes and domain events."""

    async def __aenter__(self) -> "UnitOfWork":
        ...

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        ...

    async def commit(self) -> None:
        """Commit current transaction and flush domain events to outbox."""
        ...

    async def rollback(self) -> None:
        """Rollback current transaction and discard uncommitted events."""
        ...

    def stage_event(self, event: Any) -> None:
        """Stage a domain event to be flushed upon commit."""
        ...


class InMemoryUnitOfWork:
    """In-memory Unit of Work implementation for clean target-state testing without PostgreSQL."""

    def __init__(self, outbox_producer: OutboxProducer = None):
        self._producer = outbox_producer or OutboxProducer()
        self._staged_events: List[Any] = []
        self._committed = False
        self._rolled_back = False

    async def __aenter__(self) -> "InMemoryUnitOfWork":
        self._committed = False
        self._rolled_back = False
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if exc_type is not None:
            await self.rollback()

    def stage_event(self, event: Any) -> None:
        self._staged_events.append(event)

    async def commit(self) -> None:
        if self._rolled_back:
            raise RuntimeError("Cannot commit rolled-back transaction.")
        self._committed = True
        for ev in self._staged_events:
            tenant_id = getattr(ev, "tenant_id", None)
            agg_type = getattr(ev, "aggregate_type", "Unknown")
            agg_id = getattr(ev, "aggregate_id", None)
            event_type = getattr(ev, "event_type", type(ev).__name__)
            payload = getattr(ev, "payload", {})
            self._producer.stage_event(
                tenant_id=tenant_id,
                aggregate_type=agg_type,
                aggregate_id=agg_id,
                event_type=event_type,
                payload=payload,
                event_id=getattr(ev, "event_id", None),
                occurred_at=getattr(ev, "occurred_at", None),
            )
        self._staged_events.clear()

    async def rollback(self) -> None:
        self._rolled_back = True
        self._staged_events.clear()

    @property
    def is_committed(self) -> bool:
        return self._committed

    @property
    def is_rolled_back(self) -> bool:
        return self._rolled_back
