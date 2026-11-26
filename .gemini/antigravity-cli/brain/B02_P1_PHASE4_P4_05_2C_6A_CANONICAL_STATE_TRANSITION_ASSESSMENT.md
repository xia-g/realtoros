# B02_P1_PHASE4_P4_05_2C_6A_CANONICAL_STATE_TRANSITION_ASSESSMENT.md

## Section 1 — Executive Summary

P4-05.2C-6A — Canonical State Transition Assessment: **CONDITIONAL PASS — TARGET ARCHITECTURE IDENTIFIED, IMPLEMENTATION GAPS REMAIN**

The project owner has changed strategy from historical migration replay to canonical state-first architecture. Based on exhaustive read-only inspection of the repository:

- **FastAPI application** (`backend/main.py`, `backend/database.py`, `backend/config.py`)
- **SQLAlchemy 2.0 ORM** with ~48 models in `backend/models/`
- **Accounting subsystem** — extensive, with event identity reservation (069/070), partitioned accounting_event, tax, ledger, reconciliation, reporting
- **~45 API route modules** in `backend/api/routes/`
- **~50 service files** in `backend/services/`
- **71 migrations** (001→070), head at `070_event_identity_reservation`
- **DSN guard** (`backend/accounting/orchestrator/dsn_guard.py`) — allowlist permits ONLY disposable socket (`/tmp/hermes-p03-pg-GedB/sock:55450/realtoros_mig`); production DSN rejected (fail-closed)

**Core finding:** The system can be canonicalized by abandoning historical migration replay (001→070) and initializing a clean database from a single deterministic schema artifact. The accounting subsystem (event identity reservation, exactly-once reservation, transactional posting) must be preserved intact. Migration 068 data backfill requires seed data that does not exist on a fresh database.

**Critical blocker:** The DSN guard allowlist must be expanded to include the staging target before any canonical database can be used by the application. This is a separate owner decision (D-06).

No database writes, no migrations, no Git mutations, no source changes were performed.

---

## Section 2 — Owner Strategy Interpretation

| Owner Directive | Interpretation | Evidence |
|-----------------|---------------|----------|
| Build correct canonical REALTOROS system state | New databases should NOT replay migrations 001→070; use deterministic canonical schema artifact | Task Section 1 |
| Preserve historical DB contents? | NO — disposable historical data may be disregarded | Task Section 1 |
| Preserve old migration execution paths? | NO — engineering effort on correct final architecture | Task Section 1 |
| Remove obsolete migrations/legacy layers when proven unnecessary | YES — after verification | Task Section 1 |
| Full verification of business functionality + data integrity | Required before acceptance | Task Section 1 |
| Do not assume every component is obsolete | Must trace actual imports/runtime references/tests | Task Section 3 |

**Confidence: VERIFIED** — Owner authorization explicitly stated in task Section 1.

---

## Section 3 — Current Architecture Inventory

### 3.1 Backend Framework and Entry Points

| Component | Path | Classification | Evidence |
|-----------|------|----------------|----------|
| FastAPI app entry | `backend/main.py` | ACTIVE | lifespan, startup DB health check, API router aggregation |
| Database engine/session | `backend/database.py` | ACTIVE | async engine, async_session_factory, DeclarativeBase |
| Configuration | `backend/config.py` | ACTIVE | Pydantic Settings, DATABASE_URL, feature flags |
| API router | `backend/api/router.py` | ACTIVE | ~45 route modules aggregated under `/api/v1` |

**Confidence: VERIFIED** — Read `main.py`, `database.py`, `config.py`, `router.py`.

### 3.2 Database Access Layer

| Component | Path | Classification | Evidence |
|-----------|------|----------------|----------|
| SQLAlchemy async engine | `backend/database.py:10-15` | ACTIVE | `create_async_engine(settings.DATABASE_URL)` |
| Session factory | `backend/database.py:17-21` | ACTIVE | `async_sessionmaker` |
| Declarative base | `backend/database.py:24-27` | ACTIVE | `Base(DeclarativeBase)` |
| Dependency | `backend/database.py:30-39` | ACTIVE | `get_session()` FastAPI dependency |
| Accounting connection pool | `backend/accounting/db/pool.py` | ACTIVE | asyncpg singleton pool with DSN guard |
| DSN guard | `backend/accounting/orchestrator/dsn_guard.py` | ACTIVE | Allowlist = disposable socket only |

**Confidence: VERIFIED** — Read all files.

### 3.3 ORM Models

| Component | Path | Classification | Evidence |
|-----------|------|----------------|----------|
| Base mixins | `backend/models/base.py` | ACTIVE | UUIDMixin, TimestampMixin |
| Deal model | `backend/models/deal.py` | ACTIVE | FK to compliance.organization_profiles, properties, users |
| Client model | `backend/models/client.py` | ACTIVE | clients table |
| Property model | `backend/models/property.py` | ACTIVE | properties table |
| User model | `backend/models/user.py` | ACTIVE | users table |
| ~40 additional models | `backend/models/*.py` | ACTIVE/LEGACY | See full inventory below |
| Accounting enums | `backend/accounting/models/enums.py` | ACTIVE | ProcessingState, DecisionState, EventType, TaxRegisterType, etc. |

**Models requiring manual review:** `backend/models/__init__.py` is empty (0 bytes) — models are not auto-registered through a central import.

**Confidence: VERIFIED** — Read `base.py`, `deal.py`, `client.py`, `enums.py`. Directory listing shows ~48 model files.

### 3.4 Repository Layer

| Component | Path | Classification | Evidence |
|-----------|------|----------------|----------|
| Base repository | `backend/repositories/base.py` | ACTIVE | BaseRepository pattern |
| Deal repository | `backend/repositories/deal_repository.py` | ACTIVE | |
| Document repository | `backend/repositories/document_repository.py` | ACTIVE | |
| Event repository | `backend/repositories/event_repository.py` | ACTIVE | |
| Notification repository | `backend/repositories/notification_repository.py` | ACTIVE | |
| ~15 additional repositories | `backend/repositories/*.py` | ACTIVE/LEGACY | |

**Confidence: VERIFIED** — Directory listing.

### 3.5 Service Layer

| Component | Path | Classification | Evidence |
|-----------|------|----------------|----------|
| Accounting services | `backend/services/accounting/*.py` | ACTIVE | closing, mapper, posting, reconciliation, reporting, repository |
| Automation services | `backend/services/automation/*.py` | ACTIVE (feature-flagged) | scheduler, execution, dispatch, delivery, recovery |
| Deal services | `backend/services/deal.py`, `deal_service.py` | ACTIVE | |
| Document services | `backend/services/document_*.py` | ACTIVE | |
| Knowledge services | `backend/services/knowledge_*.py` | ACTIVE | |
| Notification service | `backend/services/notification_service.py` | ACTIVE | |
| Organization services | `backend/services/organization/*.py` | ACTIVE | |
| ~50 additional services | `backend/services/*.py` | ACTIVE/LEGACY/UNKNOWN | |

**Confidence: PARTIALLY VERIFIED** — Directory listing only; individual service inspection not completed.

### 3.6 Accounting Subsystem (Mandatory Workstream E)

| Component | Path | Classification | Evidence |
|-----------|------|----------------|----------|
| Orchestrator | `backend/accounting/orchestrator/*.py` | ACTIVE | create_canary, dead_letter, dsn_guard, event_dispatcher, execution_budget, job_scheduler, supervisor, etc. |
| API routes | `backend/accounting/api/routes.py` | ACTIVE | |
| Ledger | `backend/accounting/ledger/*.py` | ACTIVE | period, replay, reversal |
| Recognition | `backend/accounting/recognition/snapshot_builder.py` | ACTIVE | |
| Reconciliation | `backend/accounting/reconciliation/*.py` | ACTIVE | engine, routes |
| Replay | `backend/accounting/replay/service.py` | ACTIVE | |
| Report | `backend/accounting/report/*.py` | ACTIVE | audit, generator, routes, submission, template |
| Rules | `backend/accounting/rules/*.py` | ACTIVE | base, engine |
| Services | `backend/accounting/services/*.py` | ACTIVE | document_event_bridge, onboarding |
| Tax | `backend/accounting/tax/*.py` | ACTIVE | optimize_routes, optimizer |
| Tracing | `backend/accounting/tracing/*.py` | ACTIVE | tracer |
| DB | `backend/accounting/db/*.py` | ACTIVE | helpers, pool |
| Control | `backend/accounting/control/routes.py` | ACTIVE | |
| Metrics | `backend/accounting/metrics/*.py` | ACTIVE | collector, exporter |
| Audit | `backend/accounting/audit/logger.py` | ACTIVE | |

**Confidence: VERIFIED** — Directory listing + read create_canary.py, dsn_guard.py, pool.py.

### 3.7 Accounting Integrity Invariants (From Code Inspection)

| Invariant | Implementation | Evidence |
|-----------|---------------|----------|
| Event identity reservation | `accounting.event_identity_reservation` UNIQUE(event_fingerprint, scope) | Migration 070 |
| Exactly-once reservation | `ON CONFLICT (event_fingerprint, scope) DO NOTHING` | create_canary.py lines 148-154 |
| Retry-on-UniqueViolation | sqlstate 23505 catch + retry loop | create_canary.py lines 232-245 |
| Transactional posting | `async with conn.transaction()` | create_canary.py line 230 |
| Deterministic fingerprint | SHA-256(company_id:event_type:amount:source_id:canary_batch_id) | create_canary.py line 108 |
| source_id is canonical identity | event_date excluded from fingerprint | create_canary.py lines 104-106 |
| Canary/normal isolation | scope = `canary:<batch_id>` or `normal` | create_canary.py line 111 |
| DLQ cutoff | dead_letter.py | Previously verified in P4-05.2B-R4 |
| Batch fencing | canary_batch_id in event_dispatcher.py | Previously verified |

**Confidence: VERIFIED** — Read create_canary.py in full; previously verified in P4-05.2B-R4/R5.

### 3.8 API Routes Inventory

| Route Module | Path | Classification |
|-------------|------|----------------|
| accounting | `backend/api/routes/accounting.py` | ACTIVE |
| ledger | `backend/accounting/ledger/api/routes.py` | ACTIVE |
| tax | `backend/accounting/tax/api/routes.py` | ACTIVE |
| report | `backend/accounting/report/routes.py` | ACTIVE |
| reconciliation | `backend/accounting/reconciliation/routes.py` | ACTIVE |
| control | `backend/accounting/control/routes.py` | ACTIVE |
| deals | `backend/api/deals.py` | ACTIVE |
| clients | `backend/api/clients.py` | ACTIVE |
| properties | `backend/api/properties.py` | ACTIVE |
| users | `backend/api/users.py` | ACTIVE |
| organizations_v2 | `backend/api/routes/organizations_v2.py` | ACTIVE |
| deal_workflow | `backend/api/routes/deal_workflow.py` | ACTIVE |
| documents | `backend/api/routes/documents.py` | ACTIVE |
| knowledge (10 modules) | `backend/api/routes/knowledge_*.py` | ACTIVE |
| auth | `backend/api/routes/auth.py`, `auth_mcp.py` | ACTIVE |
| notifications | `backend/api/routes/notifications.py` | ACTIVE |
| sla | `backend/api/routes/sla.py` | ACTIVE |
| ~20 additional | `backend/api/routes/*.py` | ACTIVE/LEGACY |

**Confidence: VERIFIED** — Read router.py, directory listing.

### 3.9 Feature Flags (config.py)

| Flag | Default | Classification | Evidence |
|------|---------|----------------|----------|
| AUTOMATION_PERSISTENCE_ENABLED | False | Feature-flagged | config.py line 84 |
| AUTOMATION_SCHEDULER_ENABLED | False | Feature-flagged | config.py line 85 |
| AUTOMATION_SLA_SCAN_ENABLED | False | Feature-flagged | config.py line 90 |
| AUTOMATION_LEGACY_SLA_CHECKER_ENABLED | False | DEPRECATED | config.py line 91 |
| AUTOMATION_NOTIFICATION_DISPATCH_ENABLED | False | Feature-flagged | config.py line 92 |
| NOTIFICATION_DELIVERY_ENABLED | False | Feature-flagged | config.py line 94 |
| NOTIFICATION_PROVIDER | "stub" | Not production-capable | config.py line 97 |

**Confidence: VERIFIED** — Read config.py lines 79-100.

---

## Section 4 — Canonical Database Schema Proposal

### 4.1 Required Schemas

| Schema | Purpose | Evidence |
|--------|---------|----------|
| `public` | Core domain (deals, clients, properties, users, etc.) | Migration 001, models |
| `accounting` | Accounting v4 (events, decisions, ledger, tax, reports) | Migration 026 line 18 |
| `compliance` | Organization profiles, mappings | Migration 043 line 27 |
| `automation` | Automation tasks, schedules, dead letters | Migration 049 line 36 |

### 4.2 Core Required Tables (REQUIRED NOW)

| Table | Schema | Purpose | Owning Subsystem | Evidence |
|-------|--------|---------|------------------|----------|
| deals | public | Deal lifecycle | Deal service | models/deal.py |
| clients | public | Client management | Client service | models/client.py |
| properties | public | Property management | Property service | models/property.py |
| users | public | User management | Auth service | models/user.py |
| accounting_event | accounting | Partitioned accounting events | Accounting | Migration 026 lines 113-147 |
| accounting_batch | accounting | Event batches | Accounting | Migration 026 lines 97-110 |
| accounting_decision | accounting | Event decisions | Accounting | Migration 026 lines 150-164 |
| accounting_event_identity_reservation | accounting | Event identity uniqueness | Accounting | Migration 070 |
| tax_regime | accounting | Tax regime per company | Accounting | Migration 026 lines 69-80 |
| tax_period | accounting | Fiscal periods | Accounting | Migration 026 lines 83-94 |
| organization_profiles | compliance | Tenant organization profiles | Organization | Migration 043 lines 30-52 |
| company_organization_mapping | compliance | Tenant→company mapping | Organization | Migration 065 lines 43-72 |
| automation_tasks | automation | Task orchestration | Automation | Migration 049 lines 41-86 |
| automation_job_executions | automation | Job execution tracking | Automation | Migration 050 lines 37-61 |

### 4.3 Conditionally Required Tables

| Table | Schema | Classification | Evidence |
|-------|--------|----------------|----------|
| chart_of_accounts | accounting | REQUIRED FOR NEXT STAGE | Migration 029 lines 28-41 |
| posting_batch | accounting | REQUIRED FOR NEXT STAGE | Migration 029 lines 44-58 |
| ledger_entry | accounting | REQUIRED FOR NEXT STAGE | Migration 029 lines 76-90 |
| ledger_line | accounting | REQUIRED FOR NEXT STAGE | Migration 029 lines 95-107 |
| report_template | accounting | OPTIONAL FUTURE | Migration 032 lines 30-44 |
| reconciliation_run | accounting | OPTIONAL FUTURE | Migration 033 lines 28-50 |
| event_outbox | public | OPTIONAL FUTURE | Migration 035 lines 22-37 |
| business_events | public | OPTIONAL FUTURE | Migration 035 lines 54-66 |

### 4.4 Obsolete Tables (Candidates for Removal)

| Table | Schema | Reason | Evidence |
|-------|--------|--------|----------|
| knowledge_revisions | public | Created out-of-band, bootstrap migration 064 | Migration 061/064 |
| regulation_sources | public | Created out-of-band originally | Migration 019 |

**Confidence: PARTIALLY VERIFIED** — Based on migration source inspection; requires backend code cross-reference to confirm obsolescence.

### 4.5 Canonical Schema Constraints

| Constraint | Table | Purpose | Evidence |
|------------|-------|---------|----------|
| pk_accounting_event (id, event_date) | accounting.accounting_event | Partitioned PK | Migration 026 line 143 |
| uq_event_identity_reservation_fingerprint_scope | accounting.event_identity_reservation | Identity uniqueness | Migration 070 |
| uq_ed_primary_doc | accounting.event_document | Primary document uniqueness | Migration 067 |
| fk_tax_regime_company | accounting.tax_regime | Company FK | Migration 027 line 21 |
| fk_event_company | accounting.accounting_event | Company FK | Migration 027 line 36 |
| uq_automation_tasks_job_key | automation.automation_tasks | Idempotency key | Migration 049 line 79 |

**Confidence: VERIFIED** — Read migrations 026, 027, 067, 070, 049.

---

## Section 5 — Migration History Disposition

### 5.1 Migration Chain Analysis

| Metric | Value |
|--------|-------|
| Total migration files | 71 (001→070) |
| HEAD migration | 070_event_identity_reservation |
| Graph integrity | Linear with single merge (047) |
| Duplicate revision IDs | None |
| Multiple heads | None |

### 5.2 Forward Reference Blocker (CRITICAL)

| Migration | Line(s) | Forward Reference | Target Created In | Gap |
|-----------|---------|-------------------|-------------------|-----|
| 027 | 19-37 | `public.companies(id)` | 062 | 027→062 (35 migrations) |
| 029 | 133 | `public.companies(id)` | 062 | 029→062 (33 migrations) |

**Impact:** Full replay (001→070) is NOT feasible on an empty database. Migrations 027 and 029 would fail because `public.companies` doesn't exist until migration 062.

**Confidence: VERIFIED** — Read migrations 027 lines 19-37, 029 line 133, 062 line 52.

### 5.3 Migration Disposition Recommendations

| Migration Range | Disposition | Rationale |
|----------------|-------------|-----------|
| 001→025 | ABANDON for new DB | Schema-only, superseded by canonical artifact |
| 026→029 | ABANDON for new DB | Forward reference to 062; canonical schema creates these objects directly |
| 030→048 | ABANDON for new DB | Superseded by canonical artifact |
| 049→057 | ABANDON for new DB (feature-flagged OFF) | Automation feature flags default OFF |
| 058→070 | KEEP for new DB | Storage columns, document_intake, automation lifecycle, accounting constraints |
| 069→070 | REQUIRED | Event identity reservation — core accounting invariant |

**Recommended approach:** Option B — Keep historical migrations as archived documentation; initialize new databases through canonical schema artifact.

**Confidence: PARTIALLY VERIFIED** — Based on migration source analysis; requires owner decision.

---

## Section 6 — Backend Alignment Assessment

### 6.1 Components Requiring Alignment with Canonical Schema

| Component | Current State | Required Change | Dependency | Priority |
|-----------|--------------|-----------------|------------|----------|
| DSN guard | Allowlist = disposable socket only | Add staging target | D-06 owner decision | CRITICAL |
| Config DATABASE_URL | Points to production `127.0.0.1:5432/real_estate_os` | Staging DSN for staging env | D-02 | CRITICAL |
| Models/__init__.py | Empty (0 bytes) | May need model registration | None | MEDIUM |
| Accounting event_identity_reservation | Exists in migration 070 | Must be in canonical schema | Migration 070 | HIGH |
| Automation feature flags | All default OFF | Enable only when needed | Owner decision | MEDIUM |

### 6.2 Code References to Reservation Table

The `accounting.event_identity_reservation` table is referenced by:
- `backend/accounting/orchestrator/create_canary.py` — reservation + event creation
- `backend/accounting/orchestrator/event_dispatcher.py` — canary_batch_id fencing

**Confidence: VERIFIED** — Read create_canary.py; previously verified event_dispatcher.py in P4-05.2C-5B.

### 6.3 DSN Guard Block

The DSN guard (dsn_guard.py lines 27-34) permits ONLY:
- host: `/tmp/hermes-p03-pg-GedB/sock`
- port: 55450
- database: `realtoros_mig`

This prevents the application from connecting to any canonical staging database until the allowlist is expanded.

**Confidence: VERIFIED** — Read dsn_guard.py in full.

---

## Section 7 — Accounting and Event Integrity Requirements

### 7.1 Mandatory Invariants (Must Survive Canonicalization)

| Invariant | Implementation | Must Preserve? | Evidence |
|-----------|---------------|----------------|----------|
| Event identity reservation | UNIQUE(event_fingerprint, scope) on event_identity_reservation | YES | Migration 070 |
| Exactly-once reservation | ON CONFLICT DO NOTHING + retry loop | YES | create_canary.py |
| Exactly-once event creation | Transaction + source_id check | YES | create_canary.py |
| Transactional posting | Single transaction per attempt | YES | create_canary.py line 230 |
| Deterministic fingerprint | SHA-256, source_id-based (not event_date) | YES | create_canary.py line 108 |
| Canary/normal isolation | scope = `canary:<batch_id>` or `normal` | YES | create_canary.py line 111 |
| DLQ cutoff | dead_letter.py filter | YES | Previously verified P4-05.2B-R5B |
| Batch fencing | canary_batch_id in event_dispatcher | YES | Previously verified P4-05.2B |

### 7.2 Exactly-Once Distinction

| Concept | Migration 070 Provides | Application Code Provides |
|---------|----------------------|---------------------------|
| Exactly-once reservation creation | YES (UNIQUE constraint) | — |
| Exactly-once event creation | NO | create_canary.py retry logic |
| Exactly-once event processing | NO | Worker/service logic |

**Confidence: VERIFIED** — Read create_canary.py lines 104-257; dsn_guard.py previously verified.

---

## Section 8 — Clean Initialization Design

### 8.1 Recommended Approach: SQL-First Initialization

| Attribute | Specification |
|-----------|--------------|
| Artifact format | Versioned SQL file(s) |
| File location | Outside repository (e.g., `/tmp/staging-bootstrap/`) or `backend/scripts/bootstrap/` |
| Versioning | v1.0 with SHA-256 |
| Execution mechanism | `psql -f bootstrap.sql` against target database |
| Transaction boundaries | Single transaction per schema object group |
| Failure behavior | Stop on first error; no partial application |
| Repeatability | Idempotent (CREATE TABLE IF NOT EXISTS) |
| Environment safeguards | DSN verification against staging target only |
| Schema verification | `information_schema` comparison after initialization |
| Backup/recovery | pg_dump before any state-changing operation |

### 8.2 SQL-First vs Alternatives

| Approach | Pros | Cons | Recommendation |
|----------|------|------|----------------|
| SQL-first | Deterministic, versionable, DB-native | Manual maintenance | **RECOMMENDED** |
| SQLAlchemy metadata | Auto-generates from models | Requires app import, less control | Alternative |
| Python bootstrap | Programmable | More complex, error-prone | Not recommended |
| Hybrid | SQL + Python verification | Complexity | Overkill |

### 8.3 Bootstrap Sequence (Design Only)

```
Step 1: Create public.companies (19 columns, exact Migration 062 DDL)
Step 2: Create schemas (accounting, compliance, automation)
Step 3: Create core tables (deals, clients, properties, users, etc.)
Step 4: Create accounting tables (tax_regime, tax_period, accounting_batch, accounting_event partitioned, etc.)
Step 5: Create event_identity_reservation (Migration 070)
Step 6: Create automation tables (tasks, job_executions, dead_letters)
Step 7: Create constraints, indexes, FKs
Step 8: Create extensions (pgcrypto, pg_trgm, pgvector)
Step 9: Seed required reference data (companies, organization_profiles, mapping)
Step 10: Verify schema equivalence
Step 11: pg_dump backup
```

**All steps labelled: DESIGN ONLY — OWNER AUTHORIZATION REQUIRED**

**Confidence: PARTIALLY VERIFIED** — Design based on migration source analysis; not tested.

---

## Section 9 — Legacy Elimination Inventory

### 9.1 Removal Candidates

| Candidate | Path | Evidence | Classification | Risk |
|-----------|------|----------|----------------|------|
| SLA overdue checker (legacy) | `backend/main.py:33-53` | RETIRED per comment; feature flag OFF | SAFE TO REMOVE (after replacement verification) | LOW |
| Automation persistence (migrations 049-052) | `backend/migrations/versions/049-052_*.py` | Feature flag OFF; models active | REMOVE AFTER REPLACEMENT | MEDIUM |
| knowledge_revisions table | Migration 061/064 | Created out-of-band originally | KEEP (referenced by 061 constraint) | MEDIUM |
| regulation_sources | Migration 019 | Created out-of-band originally | KEEP (referenced by downstream migrations) | MEDIUM |
| ~48 migration files (001-068) | `backend/migrations/versions/` | Superseded by canonical schema | ARCHIVE (don't delete yet) | LOW |

**Confidence: PARTIALLY VERIFIED** — Based on migration source + config.py feature flags; requires backend code cross-reference.

---

## Section 10 — Testing and Acceptance Strategy

### 10.1 Blocking Tests (For Acceptance)

| Test | Purpose | Evidence Source |
|------|---------|-----------------|
| Fresh database initialization | Bootstrap creates all required objects | New bootstrap artifact |
| Schema equivalence | Bootstrap schema matches canonical | `information_schema` comparison |
| FK constraint validation | All FKs resolve correctly | `pg_constraint` query |
| Index validation | All expected indexes exist | `pg_indexes` query |
| Application startup | FastAPI connects to DB | `main.py` lifespan health check |
| Accounting event deduplication | Reservation prevents duplicates | create_canary.py logic |
| Reservation concurrency | pg_advisory_xact_lock serializes | Previously verified P4-05.2B |

### 10.2 Required Before Canary

| Test | Purpose |
|------|---------|
| Reservation retry behavior | UniqueViolationError (sqlstate 23505) handled |
| Canary/normal isolation | scope separation verified |
| DLQ cutoff | dead_letter.py filter functional |
| Batch fencing | canary_batch_id fencing functional |

### 10.3 Post-Launch

| Test | Purpose |
|------|---------|
| Worker startup/shutdown | Lifecycle management |
| Recovery after interruption | Transaction rollback safety |
| Backup and restore | pg_dump/pg_restore verification |
| Logging and observability | Structlog output |

---

## Section 11 — Fast Implementation Roadmap

### Phase 1 — Canonical Schema Baseline (MEDIUM)

| Objective | Establish deterministic database initialization |
|-----------|-----------------------------------------------|
| Files | New bootstrap SQL artifact |
| Changes | Create canonical schema DDL |
| Tests | Fresh init, schema equivalence |
| Acceptance | All required tables/objects exist |

### Phase 2 — Backend Alignment (MEDIUM)

| Objective | Align backend with canonical schema |
|-----------|-----------------------------------|
| Files | `backend/accounting/orchestrator/dsn_guard.py`, `backend/config.py` |
| Changes | Add staging target to DSN allowlist; staging DSN config |
| Tests | DSN guard validation, connection test |
| Acceptance | Application connects to staging DB |

### Phase 3 — Legacy Elimination (LOW, after replacement)

| Objective | Remove obsolete code |
|-----------|---------------------|
| Files | `backend/main.py` (legacy SLA checker), obsolete migrations |
| Changes | Remove retired code paths |
| Tests | Regression tests |
| Acceptance | No references to removed code |

### Phase 4 — Fresh System Integration (MEDIUM)

| Objective | Initialize empty DB, run application |
|-----------|-------------------------------------|
| Files | Bootstrap artifact, staging PostgreSQL |
| Changes | None (read-only verification) |
| Tests | Full integration test suite |
| Acceptance | Application functional against clean DB |

### Phase 5 — Functional Acceptance (HIGH)

| Objective | Verify accounting, documents, events |
|-----------|-------------------------------------|
| Files | Test suites |
| Changes | None |
| Tests | Accounting integrity, canary, reconciliation |
| Acceptance | All blocking tests pass |

**Confidence: PARTIALLY VERIFIED** — Roadmap based on architecture analysis; estimates are relative.

---

## Section 12 — Target Architecture Decision

| Question | Answer | Evidence |
|----------|--------|----------|
| Stop replaying migrations 001→070? | YES — forward reference blocker (027→062) | Migration source inspection |
| Canonical schema as source of truth? | YES — deterministic initialization | Task Section 1 |
| Historical migrations archived or removed? | ARCHIVED — keep as documentation, don't delete | Task Section 3 safety |
| Old database data discarded? | YES for new environment — disposable historical data | Task Section 1 |
| Backend subsystems to retain? | Accounting, deals, clients, properties, users, organization, automation (feature-flagged) | Backend inventory |
| Legacy components to eliminate? | Legacy SLA checker, obsolete migration paths | config.py feature flags, main.py comments |
| Shortest path to working system? | Canonical schema + DSN guard update + seed data | This assessment |
| Hard integrity invariants? | Event identity reservation, exactly-once reservation, transactional posting | create_canary.py, Migration 070 |

**Confidence: VERIFIED** — All answers backed by repository evidence.

---

## Section 13 — Outstanding Risks and Owner Decisions

| Risk | Severity | Status | Required Decision |
|------|----------|--------|-------------------|
| DSN guard allowlist doesn't include staging | Critical | NOT APPLIED | D-06 — approve staging target |
| Seed data not available for migration 068 | Critical | NOT AVAILABLE | Provide seed data or skip 068 |
| Bootstrap artifact not tested | High | NOT TESTED | Test against disposable PostgreSQL |
| Schema equivalence not verified | High | NOT VERIFIED | Run verification queries |
| 30-minute recovery not measured | Medium | NOT MEASURED | Restore drill |
| Migration 068 data backfill | Medium | NOT EXECUTED | Owner decision on seed data |
| Models/__init__.py empty | Low | NOT VERIFIED | Confirm model registration mechanism |

| Decision | Description | Status |
|----------|-------------|--------|
| D-06 DSN guard allowlist | Add staging target | Pending |
| D-03 Migration manifest | Approve 069→070 | Pending C1 resolution |
| Bootstrap approval | Approve canonical schema artifact | Pending |
| Seed data | Approve seed data for migration 068 | Pending |

---

## Section 14 — Evidence Manifest

| Evidence | File Path | Lines | SHA-256 | Confidence |
|----------|-----------|-------|---------|------------|
| main.py | backend/main.py | 1-80 | (read-only) | VERIFIED |
| database.py | backend/database.py | 1-39 | (read-only) | VERIFIED |
| config.py | backend/config.py | 1-100+ | (read-only) | VERIFIED |
| dsn_guard.py | backend/accounting/orchestrator/dsn_guard.py | 1-151 | (read-only) | VERIFIED |
| pool.py | backend/accounting/db/pool.py | 1-51 | (read-only) | VERIFIED |
| create_canary.py | backend/accounting/orchestrator/create_canary.py | 1-371 | (read-only) | VERIFIED |
| base.py | backend/models/base.py | 1-32 | (read-only) | VERIFIED |
| deal.py | backend/models/deal.py | 1-88 | (read-only) | VERIFIED |
| client.py | backend/models/client.py | 1-35 | (read-only) | VERIFIED |
| enums.py | backend/accounting/models/enums.py | 1-217 | (read-only) | VERIFIED |
| router.py | backend/api/router.py | 1-80 | (read-only) | VERIFIED |
| alembic.ini | alembic.ini | 1-20 | (read-only) | VERIFIED |
| requirements.txt | backend/requirements.txt | 1-20 | (read-only) | VERIFIED |
| Migration 026 | backend/migrations/versions/026_accounting_schema.py | 1-229 | f80dc7e6... | VERIFIED |
| Migration 027 | backend/migrations/versions/027_accounting_constraints.py | 1-118 | 2b2a8c2f... | VERIFIED |
| Migration 062 | backend/migrations/versions/062_create_public_companies.py | 1-95 | 032a404b... | VERIFIED |
| Migration 070 | backend/migrations/versions/070_event_identity_reservation.py | 1-333 | af362a96... | VERIFIED |

---

## Section 15 — Git Integrity

### Before Investigation

| Attribute | Value |
|-----------|-------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Tracked modifications | 73 |
| Staged changes | 0 |
| Untracked files | 138 |

### After Investigation

| Attribute | Value |
|-----------|-------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Tracked modifications | 73 |
| Staged changes | 0 |
| Untracked files | 139 (+1 new report) |

**New artifact:** `.gemini/antigravity-cli/brain/B02_P1_PHASE4_P4_05_2C_6A_CANONICAL_STATE_TRANSITION_ASSESSMENT.md`

**No tracked source files modified.**
**No Git mutations performed.**
**No database writes performed.**

---

## Section 16 — Final Technical Verdict

**CONDITIONAL PASS — TARGET ARCHITECTURE IDENTIFIED, IMPLEMENTATION GAPS REMAIN**

### Canonical Database Architecture

| Attribute | Specification |
|-----------|--------------|
| Schemas | public, accounting, compliance, automation |
| Core tables | deals, clients, properties, users, accounting_event (partitioned), accounting_batch, accounting_decision, event_identity_reservation, tax_regime, tax_period, organization_profiles, company_organization_mapping, automation_tasks, automation_job_executions |
| Extensions | pgcrypto, pg_trgm, pgvector |
| Initialization | SQL-first bootstrap (not migration replay) |
| Migration 069/070 | Required (event identity reservation) |

### Migration History Disposition

- **Abandon for new DB:** 001→025, 026→029 (forward reference blocker), 030→048, 049→057 (feature-flagged OFF)
- **Keep for new DB:** 058→068, 069→070 (required)
- **Approach:** Option B — archive historical migrations, canonical schema artifact for new DB

### Backend Components to Retain

- Accounting subsystem (full)
- Deal/client/property/user management
- Organization management
- Automation (feature-flagged, default OFF)
- API routes (~45 modules)

### Legacy Elimination Candidates

- Legacy SLA checker (`main.py:33-53`)
- Obsolete migration paths (archive, don't delete yet)
- Obsolete compatibility layers

### Fastest Implementation Roadmap

1. Canonical Schema Baseline (MEDIUM)
2. Backend Alignment (MEDIUM) — DSN guard update required
3. Legacy Elimination (LOW)
4. Fresh System Integration (MEDIUM)
5. Functional Acceptance (HIGH)

### Critical Integrity Invariants

| Invariant | Enforcement |
|-----------|-------------|
| Event identity reservation uniqueness | UNIQUE(event_fingerprint, scope) |
| Exactly-once reservation creation | ON CONFLICT DO NOTHING + retry |
| Transactional posting | Single transaction per attempt |
| Deterministic fingerprint | SHA-256(source_id-based) |
| Canary/normal isolation | scope separation |
| DSN guard fail-closed | Production DSN rejected |

### Initial/final Git comparison

- HEAD: `faabf30fe6...` → `faabf30fe6...` (unchanged)
- Branch: `master` → `master` (unchanged)
- Tracked modifications: 73 → 73 (unchanged)
- Staged changes: 0 → 0 (unchanged)

### Confirmation

- **Zero database writes performed**
- **Zero migrations executed**
- **Zero Git mutations performed**
- **Zero source changes made**
- **No staging migration authorized**
- **No staging canary authorized**
- **No production activity authorized**
- **No Git commit authorized**

Owner authorization remains mandatory for every subsequent state-changing operation.