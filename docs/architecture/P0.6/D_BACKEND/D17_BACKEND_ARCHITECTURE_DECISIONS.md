# D17 — Backend Architecture Decisions (ADR Register)

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D17  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE (PENDING OWNER APPROVAL)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Registry Alignment:** `docs/project_memory/ARCHITECTURE_DECISIONS.json`

---

## ADR-P0.6-D-001: Python 3.12+ / FastAPI Modular Monolith Architecture

### Context
Package A (A03/A08), Package B (B02), and Package C define a unified operating platform for the Russian real estate market. The platform requires strong modular boundaries, low operational overhead, high developer productivity, and asynchronous non-blocking I/O.

### Decision
Implement REALTOROS backend as a structured **Modular Monolith** in **Python 3.12+** using **FastAPI**, with strict package boundaries, internal interfaces, and domain event decoupling.

### Consequences
- **Positive:** Single deployment artifact; zero network latency between internal domains; simplified local development and CI/CD; clear upgrade path to microservices if needed.
- **Negative:** Requires strict linting and boundary enforcement to prevent developers from bypassing module APIs.

---

## ADR-P0.6-D-002: Domain-Driven Layering (Domain / Application / Infrastructure / API)

### Context
The 27 aggregates and 20 domains from Package B require rigorous separation of core business invariants from transport (HTTP) and persistence (SQLAlchemy/asyncpg) mechanisms.

### Decision
Structure each backend module into four strict architectural layers:
1. **Domain:** Pure Python entities, value objects, domain invariants, repository protocols, and domain events. Zero external dependencies.
2. **Application:** Use cases, commands, queries, DTOs, and application orchestrators.
3. **Infrastructure:** Persistence adapters, SQLAlchemy 2.0 ORM models, and external clients.
4. **API:** FastAPI routers, schemas, dependencies, and HTTP handlers.

### Consequences
- **Positive:** Core business rules are 100% testable in milliseconds without databases or network; frameworks can be upgraded without touching business logic.
- **Negative:** Slight overhead in maintaining separate DTOs, domain entities, and ORM models with bidirectional mapping.

---

## ADR-P0.6-D-003: Clean Target-State Backend Implementation (Zero Legacy Baggage)

### Context
The Owner explicitly mandated a clean target-state implementation strategy without maintaining obsolete legacy code, outdated schemas, or backwards compatibility layers.

### Decision
Construct backend modules directly against the approved Package B domain model and Package C physical database contracts. Do not preserve deprecated tables, obsolete routes, or temporary migration adapters.

### Consequences
- **Positive:** Eliminates architectural debt, minimizes cognitive load, and aligns codebase 100% with canonical target architecture.
- **Negative:** Requires migrating or recreating test fixtures and client integration points to match the target API contracts.

---

## ADR-P0.6-D-004: Unified Session Binding & RLS Context Propagation Lifecycle

### Context
Package C C04 and C10 mandate single-schema multi-tenancy enforced via PostgreSQL Row-Level Security, requiring `app.bind_session` invocation on every transaction.

### Decision
Implement a mandatory FastAPI dependency and database transaction context manager that extracts validated tenant/user context from authentication tokens and invokes `app.bind_session(p_tenant_id, p_user_id, p_actor_type)` before any SQL statement execution.

### Consequences
- **Positive:** Guarantees zero-trust tenant isolation at the database level; cross-tenant leakage is mathematically impossible even if application developers omit WHERE clauses.
- **Negative:** Every tenant-touching transaction incurs the overhead of a one-line SQL prologue.

---

## ADR-P0.6-D-005: Centralized Transactional Outbox Event Publishing Adapter

### Context
Package B B06/B07 and Package C C08 mandate guaranteed domain event publishing without two-phase commit or distributed transaction overhead.

### Decision
Implement transactional outbox publishing via unit-of-work persistence: domain events emitted by aggregate roots are atomically inserted into `outbox.outbox_events` within the primary business transaction. A background publisher daemon polls and dispatches events.

### Consequences
- **Positive:** Guarantees at-least-once delivery of domain events while maintaining aggregate transactional consistency.
- **Negative:** Consumers must be idempotent and handle duplicate event deliveries.

---

## ADR-P0.6-D-006: Hybrid AI Autonomy Architecture & Human-in-the-Loop Gating

### Context
Package A A07 and Package B B10 establish L0-L5 autonomy levels and G1-G5 human approval gates for all AI-assisted actions.

### Decision
Integrate an AI execution gateway within the backend application layer that intercepts autonomous operations, validates autonomy permissions against tenant policy, and routes sensitive/consequential operations (financial, legal, status mutation) through human approval queues.

### Consequences
- **Positive:** Ensures full compliance with RP-012 (Hybrid AI Autonomy) and RP-013 (Human Control and Accountability). Prevents catastrophic autonomous errors.
- **Negative:** Consequential AI operations become asynchronous, requiring human operator interaction.

---

## ADR-P0.6-D-007: Unified Structured Error Handling & Idempotency Key Architecture

### Context
Robust enterprise API behavior requires deterministic error representations and idempotent state mutation across network retries.

### Decision
Implement standard error envelope formatting with RFC 7807 problem details and an application-level idempotency middleware that validates `X-Idempotency-Key` headers on mutating endpoints.

### Consequences
- **Positive:** Prevents duplicate payments, document status advances, and deal phase progressions; provides standardized client diagnostics.
- **Negative:** Requires storage and cache management for idempotency keys with TTL expiration.

---

## ADR-P0.6-D-008: Strict Decoupled Persistence Contracts (Zero DB Execution During Design)

### Context
The Owner explicitly forbade database connections, migrations, SQL/DDL execution during Phase P0.6-D architecture design.

### Decision
Define all aggregate persistence adapters against abstract repository protocols, verifying backend logic exclusively through unit tests, in-memory repositories, and static schema/contract inspections.

### Consequences
- **Positive:** Maintains strict adherence to Owner boundary constraints while enabling comprehensive architectural and contract validation.
- **Negative:** Runtime database verification is deferred to Phase P1.
