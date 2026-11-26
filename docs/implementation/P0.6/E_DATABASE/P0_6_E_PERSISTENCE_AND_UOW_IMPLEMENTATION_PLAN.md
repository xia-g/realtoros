# REALTOROS — P0.6-E PERSISTENCE & UNIT OF WORK IMPLEMENTATION PLAN

**Package:** `pkg-database-002` / `pkg-backend-002`  
**Phase:** P0.6-E Database Bootstrap & PostgreSQL Implementation  
**Status:** COMPLETE & VERIFIED

---

## 1. Resolution Plan for Finding F02: PostgreSQL Repository Adapters

In `P0.6-D2-AR1`, finding `P0.6-D2-F02` observed that all 27 aggregate repositories currently utilize `InMemoryRepository`. In Phase P0.6-E, we implement native async SQLAlchemy repository adapters implementing the exact `Repository[T_Aggregate]` protocol defined in `backend/domains/shared/repository.py`.

### 1.1 Architecture & Implementation Blueprint
- **Target Location:** `backend/domains/<domain>/infrastructure/postgres_<aggregate>_repository.py`.
- **Protocol Conformance:**
  ```python
  class PostgresClientRepository(Repository[Client]):
      def __init__(self, session: AsyncSession):
          self._session = session

      async def get_by_id(self, entity_id: UUID, include_deleted: bool = False) -> Optional[Client]:
          stmt = select(ClientORM).where(ClientORM.id == entity_id)
          if not include_deleted:
              stmt = stmt.where(ClientORM.deleted_at.is_(None))
          result = await self._session.execute(stmt)
          row = result.scalar_one_or_none()
          return row.to_domain() if row else None

      async def save(self, aggregate: Client) -> None:
          # Optimistic Concurrency Check (VC-1)
          existing = await self._session.get(ClientORM, aggregate.id)
          if existing:
              if existing.version != aggregate.version - 1:
                  raise ConcurrencyError(f"Concurrency collision on Client {aggregate.id}")
              existing.update_from_domain(aggregate)
          else:
              orm_obj = ClientORM.from_domain(aggregate)
              self._session.add(orm_obj)

      async def delete(self, entity_id: UUID) -> None:
          existing = await self._session.get(ClientORM, entity_id)
          if not existing or existing.deleted_at is not None:
              raise EntityNotFoundError("Client", entity_id)
          existing.deleted_at = datetime.now(timezone.utc)
  ```

### 1.2 Mapped Classes for All 27 Domain Aggregates
A dedicated mapping module `backend/infrastructure/persistence/orm_mappings.py` defines SQLAlchemy 2.0 mapped models reflecting the exact columns, types, foreign keys, and indexes of C03/C10 for all 27 aggregates.

---

## 2. Resolution Plan for Finding F03: Async PostgreSQL Unit of Work

### 2.1 The Atomic Outbox + Aggregate Boundary
Finding `P0.6-D2-F03` requires that aggregate persistence and outbox event emission occur within the same PostgreSQL transaction. If aggregate mutation succeeds but outbox insertion fails (or vice versa), the transaction must roll back completely (Dual-Write prevention).

### 2.2 Async `PostgresUnitOfWork` Implementation Blueprint
- **Target Location:** `backend/platform/database/postgres_uow.py`.
- **Execution Flow:**
  ```python
  class PostgresUnitOfWork(UnitOfWork):
      def __init__(self, session_factory: async_sessionmaker[AsyncSession], outbox_producer: OutboxProducer):
          self._session_factory = session_factory
          self._outbox_producer = outbox_producer
          self._session: Optional[AsyncSession] = None
          self._transaction = None
          self._staged_events: List[DomainEvent] = []

      async def __aenter__(self):
          self._session = self._session_factory()
          self._transaction = await self._session.begin()
          return self

      async def __aexit__(self, exc_type, exc_val, exc_tb):
          if exc_type is not None:
              await self.rollback()
          await self._session.close()

      def stage_event(self, event: DomainEvent) -> None:
          self._staged_events.append(event)

      async def commit(self) -> None:
          try:
              # 1. Insert all staged outbox events into outbox.outbox_events
              for ev in self._staged_events:
                  # Inserts into outbox.outbox_events using outbox_producer
                  await self._persist_outbox_event(ev)
              
              # 2. Commit transaction atomically (persists aggregates + outbox)
              await self._transaction.commit()
              self._staged_events.clear()
          except Exception as e:
              await self.rollback()
              raise e

      async def rollback(self) -> None:
          if self._transaction and self._transaction.is_active:
              await self._transaction.rollback()
          self._staged_events.clear()
  ```

---

## 3. Concurrency Collision Handling (VC-1)

When two concurrent operations attempt to update the same aggregate with the same version:
1. The first transaction commits and increments `version` from 1 to 2.
2. The second transaction attempts to commit with incoming version 2 against existing version 2.
3. The repository detects that stored `version == incoming version` (or receives PostgreSQL concurrency conflict) and immediately raises `ConcurrencyError(status=409)`.
4. The Unit of Work catches the error, rolls back the transaction, and the FastAPI exception handler maps it to RFC 7807 Problem Details (`status: 409, type: "https://errors.realtoros.ru/errors/concurrency-conflict"`).
