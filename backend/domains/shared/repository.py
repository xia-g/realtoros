"""Base repository protocols and generic in-memory fake."""
import copy
from typing import Protocol, TypeVar, Optional, List, Dict, Generic
from uuid import UUID
from backend.domains.shared.models import AggregateRoot
from backend.platform.errors.base import ConcurrencyError, EntityNotFoundError

T_Aggregate = TypeVar("T_Aggregate", bound=AggregateRoot)


class Repository(Protocol[T_Aggregate]):
    """Generic repository protocol for aggregate root persistence."""

    async def get_by_id(self, entity_id: UUID) -> Optional[T_Aggregate]:
        """Retrieve aggregate by ID within the active tenant scope (deleted_at IS NULL)."""
        ...

    async def save(self, aggregate: T_Aggregate) -> None:
        """Insert or update aggregate root with optimistic concurrency check."""
        ...

    async def delete(self, entity_id: UUID) -> None:
        """Soft-delete aggregate by ID."""
        ...


class InMemoryRepository(Generic[T_Aggregate]):
    """In-memory test double enforcing tenant isolation, VC-1 concurrency & soft deletion."""

    def __init__(self):
        # Key: (tenant_id, entity_id) -> aggregate_copy
        self._store: Dict[tuple, T_Aggregate] = {}

    async def get_by_id(self, entity_id: UUID, include_deleted: bool = False) -> Optional[T_Aggregate]:
        for (tid, eid), agg in self._store.items():
            if eid == entity_id:
                if agg.is_deleted and not include_deleted:
                    return None
                return copy.deepcopy(agg)
        return None

    async def list_by_tenant(self, tenant_id: UUID, include_deleted: bool = False) -> List[T_Aggregate]:
        results = []
        for (tid, eid), agg in self._store.items():
            if tid == tenant_id:
                if agg.is_deleted and not include_deleted:
                    continue
                results.append(copy.deepcopy(agg))
        return results

    async def save(self, aggregate: T_Aggregate) -> None:
        key = (aggregate.tenant_id, aggregate.id)
        if key in self._store:
            existing = self._store[key]
            # Optimistic concurrency check (VC-1)
            # If incoming aggregate version does not exceed existing version:
            if existing.version >= aggregate.version:
                raise ConcurrencyError(
                    f"Concurrency conflict on {type(aggregate).__name__} id={aggregate.id}: "
                    f"stored version {existing.version} >= incoming version {aggregate.version}"
                )
        self._store[key] = copy.deepcopy(aggregate)

    async def delete(self, entity_id: UUID) -> None:
        agg = await self.get_by_id(entity_id)
        if not agg:
            raise EntityNotFoundError("Aggregate", entity_id)
        agg.mark_deleted()
        key = (agg.tenant_id, agg.id)
        self._store[key] = copy.deepcopy(agg)
