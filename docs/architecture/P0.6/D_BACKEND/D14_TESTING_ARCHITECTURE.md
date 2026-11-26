# D14 — Testing Architecture & Verification Strategy

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D14  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE (R1 RECONCILED)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-008`  
**Reconciliation Target:** `C12 §3–§8` (T1–T5 inherited acceptance tests), `C15 §10 criterion 17`

---

## 1. Testing Philosophy: Strict Zero-Database Architecture Validation

In strict adherence to the Owner's mandate, **Phase P0.6-D is a zero-database execution phase**. No PostgreSQL connections, migrations, or DDL operations are executed.

To achieve 100% test coverage and airtight architectural verification under this constraint, the backend testing architecture decouples business logic, API routing, and security validation from physical database runtime using **Test Doubles, Protocol Fakes, and Static AST/DDL Reflection**:

```mermaid
flowchart TD
    subgraph SUITE["Automated Test Pyramid (Zero-DB Execution)"]
        UNIT["Level 1: Pure Domain Unit Tests (Zero I/O, Pure Math/Logic)"]
        USECASE["Level 2: Application Use Case Tests (In-Memory Repository Protocols)"]
        API_TEST["Level 3: FastAPI Contract Tests (AsyncClient + Dependency Overrides)"]
        SECURITY_TEST["Level 4: Security & Contract Tests (RLS, Audit, Outbox, Idempotency)"]
        SCHEMA_TEST["Level 5: Static DDL & Model Conformance Tests (AST Parser)"]
    end
    
    UNIT -->|"Milliseconds"| FAST["Fast Feedback (< 5s total)"]
    USECASE --> FAST
    API_TEST --> FAST
    SECURITY_TEST --> FAST
    SCHEMA_TEST --> FAST
```

---

## 2. Testing Levels & Test Double Patterns

### 2.1 Level 1: Pure Domain Unit Tests (`tests/unit/domain/`)
- Tests entity state machines, value object validation, and business invariants in isolation.
- Zero dependencies on frameworks or libraries beyond standard Python and `pytest`.

### 2.2 Level 2: Application Use Case Tests (`tests/unit/application/`)
- Tests Command Handlers and Query Handlers using in-memory fake repositories implementing the domain protocols (`typing.Protocol`):
```python
class FakeDealRepository:
    def __init__(self):
        self._deals: dict[UUID, Deal] = {}
        
    async def get_by_id(self, entity_id: UUID) -> Optional[Deal]:
        return self._deals.get(entity_id)
        
    async def save(self, aggregate: Deal) -> None:
        self._deals[aggregate.id] = aggregate
```

### 2.3 Level 3: FastAPI Contract Tests (`tests/contracts/api/`)
- Uses `httpx.AsyncClient` with `ASGITransport(app=app)`.
- Injects mocked `TenantContext` and fake application handlers via FastAPI's `app.dependency_overrides`.
- Verifies HTTP status codes, request parsing, Pydantic v2 validation errors, and RFC 7807 problem details.

### 2.4 Level 4: Security & Platform Contract Tests (D1-MED-05, Mirroring C12 T1–T5)
Explicitly tests core security and reliability contracts using mocked database sessions and test harnesses:

| Test ID | Inherited C12 Test | Target Component | Verification Scope |
|---|---|---|---|
| **ST-01** | **C12 T1** | `platform/session/lifecycle.py` | Verifies `app.bind_session` 4-arg and 3-arg overload calls, correct actor mapping (USER vs SERVICE/WORKER), and rejection of unbound queries. |
| **ST-02** | **C12 T2** | `platform/session/middleware.py` | Verifies deterministic error mapping for SQLSTATE 42501: missing context -> HTTP 500; cross-tenant write -> HTTP 403. |
| **ST-03** | **C12 T3** | `platform/outbox/producer.py` | Verifies atomic staging of aggregate update + `outbox.event_dedup` + `outbox.aggregate_sequences` + `outbox.outbox_events` within UnitOfWork. |
| **ST-04** | **C12 T4** | `platform/audit/recorder.py` | Verifies `audit.audit_records` composite PK, quarterly partitioning, `ck_audit_actor_attribution`, and 4-layer immutability rejection. |
| **ST-05** | **C12 T5** | `platform/idempotency/middleware.py` | Verifies `X-Idempotency-Key` replay cache hit, concurrent request 409 conflict, and payload mismatch 422 error. |

### 2.5 Level 5: Static DDL & Model Conformance Tests (D1-MED-04)
Clarified to support two operational phases:
1. **Design Phase (Current):** A static AST/DDL contract parser compares repository definitions in `D03` against the authoritative text in `C03 §2.3` and `C10`, asserting 100% table name, column type, and constraint consistency without requiring SQLAlchemy models or PostgreSQL connections.
2. **Implementation Phase (D2 Gate):** Once SQLAlchemy models are authored in `domains/*/infrastructure/models.py`, reflection tests verify that ORM model metadata exactly matches the 59 aggregate tables from C03.
