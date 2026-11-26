# REALTOROS — P0.6-D2 Persistence Contract Review

**Task:** `p0-6-d2-ar1`  
**Package:** `pkg-backend-002`  
**Date:** 2026-11-23  
**Role:** Antigravity — Independent Acceptance Authority

---

## 1. EXECUTIVE SUMMARY

The persistence layer is **designed but not implemented for PostgreSQL**. All repository protocols, Unit of Work contracts, and domain models are correctly specified. However, **zero PostgreSQL persistence adapters exist**. All persistence is backed by in-memory implementations. The 59 table contracts, 27 aggregate-to-table mappings, and VC-1 optimistic concurrency scope (26 tables) cannot be verified against actual database code because no such code exists.

This is **not a defect** within the P0.6-D2 scope ("Database execution (SQL/DDL/migrations) is strictly excluded"), but it is a **readiness limitation** requiring Phase P0.6-E.

---

## 2. FOUR PERSISTENCE LAYERS DISTINGUISHED

Per the task requirements, I distinguish four layers:

### A. Domain Models — IMPLEMENTED
`backend/domains/shared/models.py` defines `Entity`, `ValueObject`, `DomainEvent`, `AggregateRoot`. All 27 aggregate models live in `backend/domains/*/models.py`. Each model has fields, value objects, business invariants, version tracking, soft-delete, and event staging.

### B. Repository Protocols — IMPLEMENTED
`backend/domains/shared/repository.py:11-16` defines the `Repository` protocol:
- `get_by_id(entity_id) -> Optional[T_Aggregate]`
- `save(aggregate) -> None`
- `delete(entity_id) -> None`

Each domain defines a typed repository protocol (e.g., `DealRepository`, `ClientRepository`, `LedgerEntryRepository`) with domain-specific query methods.

### C. In-Memory Test Adapters — IMPLEMENTED
`backend/domains/shared/repository.py:27-70` defines `InMemoryRepository`:
- Tenant isolation via `(tenant_id, entity_id)` composite key
- VC-1 optimistic concurrency: rejects `save` if `stored.version >= incoming.version`
- Soft-delete: `delete()` calls `mark_deleted()`; `get_by_id` filters `deleted_at IS NULL` by default
- `list_by_tenant(tenant_id)` for tenant-scoped queries

### D. Actual PostgreSQL Persistence Adapters — DO NOT EXIST
**No SQLAlchemy async models, no table definitions, no PostgreSQL repository implementations.** The `backend/models/` and `backend/repositories/` directories contain legacy code from a previous architecture, not the P0.6-D2 clean target state.

---

## 3. UNIT OF WORK CONTRACT

### Protocol (`backend/platform/database/uow.py:6-27`)
```python
class UnitOfWork(Protocol):
    async def __aenter__() -> "UnitOfWork": ...
    async def __aexit__(exc_type, exc_val, exc_tb) -> None: ...
    async def commit() -> None: ...          # Commit + flush domain events to outbox
    async def rollback() -> None: ...         # Rollback + discard uncommitted events
    def stage_event(event) -> None: ...       # Stage domain event
```

### In-Memory Implementation (`backend/platform/database/uow.py:28-81`)
- `InMemoryUnitOfWork` wraps `OutboxProducer`
- `commit()` flushes staged events to outbox producer
- `rollback()` clears staged events
- Tracks `is_committed` / `is_rolled_back` state

### Gap
No async SQLAlchemy session-based Unit of Work. No `async with session.begin()` transaction integration with real database.

---

## 4. TABLE CONTRACTS — UNVERIFIABLE

### 59 Authoritative Table Mappings
**Status: UNVERIFIABLE.** No PostgreSQL table definitions exist. The C03/C10 architecture documents specify 59 tables (67 logical, 84 physical relations per project memory), but no code implements them.

### 27 Aggregate-to-Table Mappings
**Status: UNVERIFIABLE.** Each domain model docstrings reference a table (e.g., `app.deals`, `app.clients`, `public.users`, `public.tenants`, `audit.audit_records`, `outbox.outbox_events`), but no SQLAlchemy `__tablename__` mappings exist in the P0.6-D2 code.

### VC-1 Optimistic Concurrency Scope (26 Tables)
**Status: UNVERIFIABLE.** The architecture specifies 26 tables with version columns for optimistic concurrency. No database code exists to verify this scope.

### Soft-Delete Behavior
**Status: IMPLEMENTED (in-memory only).** `InMemoryRepository.delete()` calls `mark_deleted()` which sets `deleted_at` and increments version. `get_by_id` filters `deleted_at IS NULL` by default. No PostgreSQL `deleted_at` column or filtered index exists.

---

## 5. TENANT CONTEXT PROPAGATION

### ContextVar (`backend/platform/session/context.py:33-40`)
```python
_current_tenant_ctx: contextvars.ContextVar[Optional[TenantContext]] = contextvars.ContextVar(
    "current_tenant_ctx", default=None
)
```

### Session Lifecycle (`backend/platform/session/lifecycle.py`)
The `TenantSessionManager.session()` context manager:
1. Validates actor attribution
2. Sets ContextVar token
3. Begins transaction (if session_factory)
4. **`app.bind_session` prologue is COMMENTED OUT** (line 46)
5. Yields session
6. Commits/rolls back
7. Resets ContextVar in finally block

### Four-Parameter bind_session Contract (NOT EXECUTED)
```python
# Commented out at lifecycle.py:46:
# await session.execute(text("SELECT app.bind_session(:tenant_id, :user_id, :actor_type, :service_id)"), bind_params)
```
Parameters: tenant_id, user_id (or None), actor_type, service_id (or None).

**Finding:** The bind_session SQL is commented out. Tenant context never reaches PostgreSQL. RLS policies cannot function without this prologue.

---

## 6. TRANSACTION BOUNDARIES

- **Application transactions:** `InMemoryUnitOfWork` provides async context manager with commit/rollback
- **Database transactions:** None — no async session, no `session.begin()`, no real transaction
- **Outbox atomicity:** Simulated — `InMemoryUnitOfWork.commit()` stages events to `OutboxProducer` in-memory; no database transaction wraps both aggregate save and outbox insert

---

## 7. CROSS-REFERENCE TO PACKAGE C (C03, C04, C10)

| Contract | Package C Spec | P0.6-D2 Implementation | Status |
|----------|---------------|------------------------|--------|
| 59 table mappings | C03 | None | UNVERIFIABLE |
| Exact schema/table names | C03 | Docstrings only | UNVERIFIABLE |
| 27 aggregate-to-table mappings | C03 | Docstrings only | UNVERIFIABLE |
| VC-1: 26 versioned tables | C03/C04 | In-memory version field | UNVERIFIABLE |
| Soft-delete (deleted_at) | C04 | InMemoryRepository | IMPLEMENTED (memory only) |
| FK ownership | C05 | None | UNVERIFIABLE |
| Transaction boundaries | C04 | InMemoryUnitOfWork | IMPLEMENTED (memory only) |
| Repository interfaces | C03 | Protocols | IMPLEMENTED |
| Tenant context propagation | C04 | ContextVar + bind_session (commented) | PARTIAL |
| bind_session 4-param contract | C04 | Commented out | NOT EXECUTED |

---

## 8. FINDINGS

| ID | Severity | File:Line | Observed | Expected | Impact | Correction |
|----|----------|-----------|----------|----------|--------|------------|
| P0.6-D2-P01 | HIGH | backend/platform/database/uow.py | InMemoryUnitOfWork only | Async SQLAlchemy UnitOfWork with real session | No atomic DB transactions | Implement PostgreSQL UnitOfWork (Phase E) |
| P0.6-D2-P02 | HIGH | backend/domains/*/models.py (all) | Repository protocols have only InMemory implementations | PostgreSQL repository adapters | No production persistence | Implement SQLAlchemy async repos (Phase E) |
| P0.6-D2-P03 | HIGH | backend/platform/session/lifecycle.py:46 | `app.bind_session` SQL commented out | Four-parameter bind_session executes on every session | Tenant context not propagated to PostgreSQL; RLS non-functional | Uncomment and implement (Phase E) |
| P0.6-D2-P04 | MEDIUM | backend/platform/outbox/producer.py | event_dedup and aggregate_sequences are in-memory | PostgreSQL outbox tables with dedup PK | Outbox dedup not persistent | Implement outbox tables (Phase E) |

**Note:** Lack of PostgreSQL execution is explicitly outside P0.6-D2 scope ("Database execution (SQL/DDL/migrations) is strictly excluded"). Reported as readiness limitation, not defect.

---

## 9. CONCLUSION

Repository protocols, Unit of Work contracts, and domain models are correctly designed. The in-memory implementations correctly enforce tenant isolation, VC-1 concurrency, soft-delete, and event staging. However, **zero PostgreSQL persistence adapters exist**, making the 59 table contracts, 27 aggregate mappings, and VC-1 scope unverifiable against actual code. All persistence concerns are deferred to Phase P0.6-E.
