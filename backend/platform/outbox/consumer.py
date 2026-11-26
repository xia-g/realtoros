"""Abstract consumer deduplication interface.

Important Architectural Rule:
app.consumer_dedup_log is not part of the approved C03/C10 database schema.
Do not create it, reference it as an existing table, or introduce DDL for it.
This module keeps consumer deduplication strictly behind an abstract protocol.
"""
from typing import Protocol, Set, Tuple
from uuid import UUID


class AbstractConsumerDedupStore(Protocol):
    """Abstract interface for consumer-side event idempotency."""

    async def is_processed(self, consumer_name: str, event_id: UUID) -> bool:
        """Check whether event has already been processed by consumer."""
        ...

    async def record_processed(self, consumer_name: str, event_id: UUID) -> bool:
        """Record event as processed. Returns False if already processed."""
        ...


class InMemoryConsumerDedupStore:
    """In-memory implementation of consumer deduplication store for application runtime."""

    def __init__(self):
        self._processed: Set[Tuple[str, UUID]] = set()

    async def is_processed(self, consumer_name: str, event_id: UUID) -> bool:
        return (consumer_name, event_id) in self._processed

    async def record_processed(self, consumer_name: str, event_id: UUID) -> bool:
        key = (consumer_name, event_id)
        if key in self._processed:
            return False
        self._processed.add(key)
        return True
