# D00 — Backend Architecture Overview

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D00  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D Backend Architecture Alignment & Design  
**Baseline Git Commit:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Author:** Hermes — Chief Architect & Backend Architecture Lead  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE (R1 REMEDIATED, READ-ONLY / NO DB EXECUTION)  
**Dependencies:** `pkg-product-001` (Package A), `pkg-domain-001` (Package B), `pkg-database-002` (Package C)  
**Remediation Baseline:** P0.6-D1-R1 (remediating all 19 findings from independent review)

---

## 1. Executive Summary & Purpose

Package D establishes the authoritative, clean target-state Backend Architecture for REALTOROS, the unified intelligent operating platform for the Russian real estate market.

Following the explicit Owner approval of Package C (`pkg-database-002`) and its eight architecture decisions (`ADR-P0.6-C-001` through `ADR-P0.6-C-008`, recorded as `ev-024`), this package translates:
1. The **20 business domains** and **16 end-to-end journeys** defined in Package A (`pkg-product-001`),
2. The **27 domain aggregates**, **71 business invariants**, and **domain event contracts** established in Package B (`pkg-domain-001`), and
3. The **PostgreSQL 17 physical schema** (59 aggregate tables, 8 infrastructure tables, 84 physical relations), single-schema RLS multi-tenancy, partitioned transactional outbox, and immutable double-entry ledger defined in Package C (`pkg-database-002`),

into an executable, highly testable, and robust **FastAPI / Python 3.12+ (runtime target: Python 3.13.7) Modular Monolith**.

### 1.1 Strict Boundary Notice: Design vs. Database Execution

Per Owner authorization:
- **AUTHORIZED:** Backend modular architecture design, layer interfaces, repository protocols, application use cases, API contracts, session and RLS lifecycle integration, outbox dispatching logic, unit and mock test architectures, and clean target-state implementation planning.
- **STRICTLY FORBIDDEN:** Executing SQL or DDL against any real database, running Alembic migrations, creating or altering database objects, initializing or bootstrapping live database instances, running tests that require live database connections, or performing Git commits, pushes, or releases.

---

## 2. Core Architectural Principles (RP-001..RP-018 Alignment)

The backend architecture directly realizes the permanent architectural principles:
- **RP-001 (Unified Platform):** A single coherent backend engine serving independent realtors, agency teams, brokerages, and clients without architectural fragmentation.
- **RP-003 (Unified Data Model):** 27 strongly-typed aggregates matching domain concepts 1:1, avoiding entity-relationship impedance mismatch.
- **RP-006 (Transaction Lifecycle Management):** Atomic transactional state progression across all deal milestones, escrow gates, and notary handoffs.
- **RP-008 (Financial Accounting):** Double-entry ledger integration with balanced line-item verification and append-only immutability.
- **RP-012 & RP-013 (Hybrid AI Autonomy & Human Accountability):** Intercepted AI execution paths where L0-L5 autonomy levels and G1-G5 human approval gates are enforced at the application boundary.
- **RP-017 (Security and Tenant Isolation):** Mandatory PostgreSQL Row-Level Security (RLS) session prologue (`app.bind_session`) on every transaction, preventing any cross-tenant data leakage.
- **RP-018 (End-to-End Implementation Traceability):** Complete bidirectional traceability from principles to domain models, database tables, backend modules, repository protocols, and API endpoints.

---

## 3. Package D Deliverable Index

| Doc ID | Title | Core Focus |
|---|---|---|
| **D00** | Backend Architecture Overview | Executive summary, principles, boundary rules, deliverable index |
| **D01** | Modular Monolith Structure | Directory layout, bounded module boundaries, layer dependency rules |
| **D02** | Domain Module Mapping | 1:1 mapping of 20 domains to backend packages, 59-table persistence mapping |
| **D03** | Aggregate & Repository Contracts | Protocols, Unit of Work, concurrency tokens (26 versioned tables), 27 aggregate mappings |
| **D04** | Application Services & Use Cases | CQRS command/query handlers, transaction orchestration, consumer dedup & saga DLQ |
| **D05** | API Architecture & Contracts | FastAPI routing, JWT-only tenant resolution, OpenAPI schemas, versioning |
| **D06** | Auth & Security Integration | JWT authentication, RBAC, actor taxonomy (USER/SERVICE/WORKER), secrets |
| **D07** | Tenant Context & RLS Lifecycle | 4-arg & 3-arg `app.bind_session` overloads, connection pooling, 42501 error distinction |
| **D08** | Transactional Outbox Integration | Outbox event producer, `event_dedup`, `aggregate_sequences`, publisher daemon |
| **D09** | Audit Logging Integration | `audit.audit_records`, quarterly partitions, composite PK, 4-layer immutability |
| **D10** | AI Orchestration & Autonomy Gates | L0-L5 autonomy engine, G1-G5 human approval queues, L-001..L-007 legal gates |
| **D11** | Error Handling & Idempotency | RFC 7807 problem details, idempotency key middleware, failure modes |
| **D12** | Background Jobs & Dispatching | Asynchronous task execution, scheduled cron jobs, queue workers |
| **D13** | Observability & Diagnostics | Structured logging, Prometheus metrics, OpenTelemetry tracing, health |
| **D14** | Testing Architecture | Zero-DB unit testing, repository fakes, contract tests, C12 T1–T5 alignment |
| **D15** | RP Traceability Matrix | Evidence-oriented RP-001..RP-018 backend realization matrix |
| **D16** | Implementation Plan & Criteria | Phased implementation sequence, acceptance gates, retirement register |
| **D17** | Backend Architecture Decisions | Authoritative records ADR-P0.6-D-001 through ADR-P0.6-D-008 |
| **EVIDENCE**| Evidence Manifest | SHA-256 hashes and byte counts for all Package D deliverables |

---

## 4. Architectural Baseline & Decisions

Package D is anchored by eight Architectural Decision Records (ADRs):
1. **ADR-P0.6-D-001:** Python 3.12+ / FastAPI Modular Monolith Architecture
2. **ADR-P0.6-D-002:** Domain-Driven Layering (Domain / Application / Infrastructure / API)
3. **ADR-P0.6-D-003:** Clean Target-State Backend Implementation (Zero Legacy Baggage)
4. **ADR-P0.6-D-004:** Unified Session Binding & RLS Context Propagation Lifecycle
5. **ADR-P0.6-D-005:** Centralized Transactional Outbox Event Publishing Adapter
6. **ADR-P0.6-D-006:** Hybrid AI Autonomy Architecture & Human-in-the-Loop Gating
7. **ADR-P0.6-D-007:** Unified Structured Error Handling & Idempotency Key Architecture
8. **ADR-P0.6-D-008:** Strict Decoupled Persistence Contracts (Zero DB Execution During Design)
