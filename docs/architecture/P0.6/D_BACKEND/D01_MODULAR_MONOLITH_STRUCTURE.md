# D01 — Modular Monolith Architecture & Layout

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D01  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-001`, `ADR-P0.6-D-002`, `ADR-P0.6-D-003`

---

## 1. Architectural Style: Modular Monolith

REALTOROS backend is engineered as a **Modular Monolith** in Python 3.12+ utilizing FastAPI. 

A modular monolith provides:
1. **Single Deployment Unit:** Simplified operational lifecycle, zero network latency between internal domains, atomic database transactions across aggregates when necessary (governed strictly by Outbox patterns), and straightforward debugging.
2. **High Architectural Decoupling:** Every domain is strictly isolated inside its own module boundary. Direct circular dependencies, uncontrolled imports, and cross-domain ORM object traversing are prohibited.
3. **Future Microservices Readiness:** If a high-volume domain (e.g., OCR extraction or Analytics) requires independent scaling in the future, its strict bounded context allows seamless extraction into an independent service without refactoring business logic.

---

## 2. Target Directory Layout

The clean target-state backend layout is structured under `backend/`:

```
backend/
├── app/
│   ├── main.py                     # FastAPI application factory, lifespan, middleware assembly
│   ├── config.py                   # Pydantic v2 typed settings (environment, secrets, flags)
│   └── router.py                   # Master API router aggregating domain routers
│
├── platform/                       # Cross-cutting platform kernel & infrastructure
│   ├── session/                    # PostgreSQL RLS session binding (app.bind_session)
│   │   ├── context.py              # TenantContext dataclass & ContextVar propagation
│   │   ├── lifecycle.py            # Async transaction context manager with bind_session
│   │   └── dependencies.py         # FastAPI security & context injection dependencies
│   ├── outbox/                     # Centralized Transactional Outbox engine
│   │   ├── models.py               # OutboxEvent table mapping (outbox.outbox_events)
│   │   ├── producer.py             # Atomic outbox write helper for UnitOfWork
│   │   ├── publisher.py            # Outbox publisher daemon (claim_batch, mark_published)
│   │   └── dispatcher.py           # Domain event distribution to local/remote handlers
│   ├── audit/                      # Append-only audit logger (audit.audit_logs)
│   │   ├── models.py               # AuditLogEntry table mapping
│   │   └── recorder.py             # Async structured audit event writer
│   ├── auth/                       # Authentication & Authorization engine
│   │   ├── token.py                # JWT decoding, signature verification, Claims validation
│   │   ├── rbac.py                 # Role & permission evaluator
│   │   └── dependencies.py         # FastAPI get_current_user / get_current_actor
│   ├── ai_gateway/                 # AI Autonomy & Execution Gateway
│   │   ├── autonomy.py             # L0-L5 Autonomy permission verification
│   │   ├── gates.py                # G1-G5 Human-in-the-loop approval routing
│   │   └── registry.py             # Agent tool definitions and execution wrappers
│   ├── errors/                     # Standardized error architecture
│   │   ├── base.py                 # RealtorOSError base hierarchy
│   │   ├── handlers.py             # RFC 7807 Problem Details exception handlers
│   │   └── problem_details.py      # Standard JSON response envelope
│   ├── idempotency/                # Idempotency middleware & deduplication
│   │   ├── middleware.py           # X-Idempotency-Key request interceptor
│   │   └── store.py                # Idempotency cache/store adapter
│   └── database/                   # Low-level connection pool & engine
│       ├── pool.py                 # AsyncEngine / asyncpg connection pool config
│       └── base.py                 # SQLAlchemy declarative base & common mixins
│
├── domains/                        # 20 Authoritative Domain Modules (1:1 with Package B)
│   ├── identity/                   # D01: IAM (User, RoleDefinition)
│   ├── organization/               # D02: Tenancy & Orgs (Organization, TenantWorkspace)
│   ├── crm/                        # D03: Clients (Client)
│   ├── interaction/                # D04: Contacts & Comms (Interaction)
│   ├── property/                   # D05: Property Assets (Property, PropertyRight)
│   ├── listing/                    # D06: Market Listings (Listing)
│   ├── deal/                       # D07: Transactions (Deal, DealParticipant)
│   ├── workflow/                   # D08: Process Progression (WorkflowInstance)
│   ├── document/                   # D09: Document Vault (Document, DocumentRevision)
│   ├── regulatory/                 # D10: Russian Regulatory (L-001..L-007 gated)
│   ├── doc_intelligence/           # D11: OCR & Extraction (ExtractionJob, ExtractedData)
│   ├── settlement/                 # D12: Financial Obligations (Obligation, Payment)
│   ├── accounting/                 # D13: Double-Entry Ledger (ChartOfAccounts, JournalEntry)
│   ├── knowledge/                  # D14: Knowledge Graph (KnowledgeNode, KnowledgeRevision)
│   ├── ai_agents/                  # D15: Agent Runtime (AgentSession, AgentActionApproval)
│   ├── compliance/                 # D16: AML & Risk (ComplianceCheck, L-001..L-007 gated)
│   ├── communication/              # D17: Messages & Notifs (CommunicationThread)
│   ├── scheduling/                 # D18: Tasks & Activities (ScheduledTask)
│   ├── integration/                # D19: External Gateways (Rosreestr, Bank, MLS)
│   └── platform_admin/             # D20: Admin & Ops (SystemSetting, OperationalAudit)
│
└── tests/                          # Automated test suite (Zero-DB unit & mock tests)
    ├── unit/                       # Pure domain & use-case unit tests (in-memory fakes)
    ├── contracts/                  # API schema & DTO validation tests
    └── mocks/                      # Outbox, RLS, and repository test doubles
```

---

## 3. Four-Layer Domain Module Architecture

Every domain module under `domains/<domain_name>/` adheres strictly to the **Onion / Clean Architecture** pattern with four layers:

```
domains/<domain_name>/
├── domain/                         # Layer 1: Core Domain (Zero framework dependencies)
│   ├── entities.py                 # Pure Python dataclasses / domain entities
│   ├── value_objects.py            # Immutable value objects (Pydantic / dataclass frozen)
│   ├── invariants.py               # Domain invariant validators (from C18)
│   ├── events.py                   # Domain events emitted by aggregates
│   └── repository.py               # Abstract repository protocols (typing.Protocol)
│
├── application/                    # Layer 2: Application Services & Use Cases
│   ├── commands.py                 # Command DTOs (e.g., CreateDealCommand)
│   ├── queries.py                  # Query DTOs (e.g., GetDealByIdQuery)
│   ├── handlers.py                 # Command and Query handlers
│   ├── services.py                 # Application service orchestrators
│   └── dtos.py                     # Output Data Transfer Objects
│
├── infrastructure/                 # Layer 3: Persistence Adapters & External Systems
│   ├── models.py                   # SQLAlchemy 2.0 ORM Table mappings (matching C03)
│   ├── repository_impl.py          # Concrete asyncpg/SQLAlchemy repository implementation
│   ├── mappers.py                  # Bi-directional mapping: ORM Model <-> Domain Entity
│   └── adapters.py                 # Domain-specific external client adapters
│
└── api/                            # Layer 4: HTTP Transport Layer (FastAPI)
    ├── router.py                   # FastAPI APIRouter instance
    ├── schemas.py                  # Pydantic v2 Request/Response validation schemas
    ├── dependencies.py             # Route-level dependency injection
    └── endpoints.py                # HTTP route handlers (GET, POST, PUT, DELETE)
```

---

## 4. Layer Dependency Inversion Rules

The dependency flow is strictly **unidirectional and inward**:

```mermaid
flowchart TD
    API["API Layer (FastAPI Endpoints & Schemas)"] --> APP["Application Layer (Commands, Queries, Use Cases)"]
    INFRA["Infrastructure Layer (SQLAlchemy ORM, Outbox)"] --> APP
    INFRA --> DOMAIN["Domain Layer (Entities, Invariants, Repository Protocols)"]
    APP --> DOMAIN
    
    style DOMAIN fill:#e1f5fe,stroke:#0288d1,stroke-width:2px;
    style APP fill:#f3e5f5,stroke:#7b1fa2,stroke-width:2px;
    style INFRA fill:#e8f5e9,stroke:#388e3c,stroke-width:2px;
    style API fill:#fff3e0,stroke:#f57c00,stroke-width:2px;
```

### Governing Dependency Constraints:
1. **The Domain Layer is Pure:** No imports of FastAPI, SQLAlchemy, asyncpg, or platform HTTP clients. It depends only on the Python standard library and immutable type definitions.
2. **Repository Decoupling:** Application services interact with repositories exclusively via `typing.Protocol` interfaces defined in the domain layer. They never instantiate concrete SQLAlchemy models directly.
3. **Infrastructure Implements Protocols:** Concrete persistence classes in `infrastructure/` implement the domain protocols.
4. **API Translates Only:** The API layer is a thin transport adapter. Route handlers parse HTTP requests into typed Application Commands/Queries, invoke Application Handlers, and serialize output DTOs into HTTP responses.

---

## 5. Cross-Module Communication Governance

In accordance with Package B (`B08_INTER_DOMAIN_CONTRACTS.md`):
1. **Zero Cross-Module Direct ORM Navigation:** Module A may NOT query or join Module B's SQLAlchemy tables directly. Cross-module references are stored as opaque identity keys (`UUID`).
2. **Synchronous Cross-Module Calls:** Allowed only via public Application Service interfaces exposed through the module's top-level `__init__.py`. 
3. **Asynchronous Cross-Module Decoupling:** The primary and preferred mechanism for cross-domain orchestration is **Domain Events**. An aggregate in Domain A publishes an event to the Transactional Outbox; consumers in Domain B react asynchronously through the Dispatcher.
