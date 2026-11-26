# MASTER_PROJECT_RECOVERY_REPORT.md

## Section 1 — Executive Summary

This report presents a comprehensive, evidence-based reconstruction of the REALTOROS project ("Real Estate OS"). It is a single accurate, current and actionable blueprint for finishing REALTOROS — not a historical description of development.

### Project Identity

| Attribute | Value | Evidence |
|-----------|-------|----------|
| project_id | `realtoros` | `config/project_identity.yaml` line 5 |
| project_name | Real Estate OS | `config/project_identity.yaml` line 6 |
| Repository | `/home/xiag/real-estate-os` | `config/project_identity.yaml` line 7 |
| MCP server name | RealEstateOS | `config/project_identity.yaml` line 8 |
| Branch | `master` | `git branch --show-current` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` | `git rev-parse HEAD` |

### Product Vision (from README.md)

**AI-платформа для агентства недвижимости. Knowledge-driven pipeline.** — An AI platform for real estate agencies with OCR, document processing, deal management, accounting, knowledge graph, and compliance checking.

### Tech Stack (from README.md)

| Component | Technology |
|-----------|-----------|
| Backend | Python 3.13 / FastAPI |
| Frontend | Next.js (App Router) |
| Database | PostgreSQL 17 |
| OCR | Tesseract 5 (CPU) |
| Vector Search | intfloat/multilingual-e5-small |
| LLM | Qwen2.5-32B (llama.cpp, CPU) |
| ML Pipeline | Domain-driven Knowledge Graph |

### Overall Status

**CONDITIONAL PASS — Target architecture identified, implementation gaps remain.**

The project has substantial implemented architecture (Domain v2.0 complete, Accounting v4 with event identity reservation, multi-tenant organization mapping, Deal Lifecycle state machine) but is **not production-ready**. Critical gaps include:

1. **DSN guard allowlist excludes staging** — application cannot connect to staging database
2. **Historical migration chain has forward-reference blocker** — migrations 027/029 reference `public.companies` which doesn't exist until migration 062
3. **Automation subsystem feature flags all default OFF** — no runtime task persistence, no scheduler, no worker execution
4. **MCP synchronization blocked** — no documented write interface
5. **No production deployment** — NGINX, SSL, DNS pending

### Git Integrity

- HEAD: `faabf30fe6fead08088f83ba971ba4d154b3e109` (unchanged)
- Branch: `master` (unchanged)
- Tracked modifications: 73 files (unchanged)
- Staged changes: 0 (unchanged)
- Untracked files: 139 (includes 20 new phase reports under `.gemini/antigravity-cli/brain/`)
- No source files modified, no Git mutations performed

---

## Section 2 — Owner Strategy Interpretation

The owner's directives from P0 (this task):

| Directive | Interpretation | Confidence |
|-----------|---------------|------------|
| Build correct canonical REALTOROS system state | Abandon historical migration replay; use canonical schema artifact | VERIFIED |
| Do not preserve obsolete code/migrations merely for backward compatibility | Remove superseded implementations when proven unnecessary | VERIFIED |
| Optimize for correct final architecture + fastest path | Prioritize working system over historical fidelity | VERIFIED |
| No destructive database operations without explicit owner authorization | All investigation read-only | VERIFIED |
| MCP synchronization only through verified write capabilities | Currently blocked — no documented MCP write interface | VERIFIED |

---

## Section 3 — Current Architecture Inventory

### 3.1 System Boundaries

| Boundary | Technology | Port | Status |
|-----------|-----------|------|--------|
| Backend API | FastAPI (uvicorn/gunicorn) | 8090 | Running |
| Frontend | Next.js App Router | 3000 | Running |
| Database | PostgreSQL 17 | 5432 (production) | Running |
| OCR Node | Tesseract 5 (CPU) | 8001 | Configured |
| LLM | Qwen2.5-32B (llama.cpp) | 8002 | Configured |
| MCP Server | stdio (FastMCP) | stdio | Running |
| Nginx reverse proxy | Not configured | 80/443 | Pending |

### 3.2 Domain Modules

| Module | Responsibility | Source Path | Status |
|--------|---------------|-------------|--------|
| Domain v2.0 | Knowledge model (facts, agreements, identity, evolution, graph, explainability, provenance, revision) | `DOMAIN_COMPLETION.md` | COMPLETE (all A1–A5.5 milestones) |
| Accounting v4 | Event identity, reservation, posting, tax, ledger, reconciliation, reporting | `backend/accounting/` | PARTIAL |
| Deal Lifecycle | State machine, checkpoint gating, event emission | `backend/models/deal.py`, `backend/services/deal_lifecycle_service.py` | PARTIAL |
| Organization/Tenant | Multi-org isolation, company↔org mapping | `backend/services/organization/`, `compliance.company_organization_mapping` | COMPLETE (Phase 0.3) |
| Document Intake | OCR → analysis → deal promotion | `backend/services/document_intake/`, `backend/api/routes/documents.py` | PARTIAL |
| Automation | Task scheduling, claiming, execution, DLQ | `backend/services/automation/`, `backend/migrations/versions/049-057_*.py` | PARTIAL (feature flags OFF) |
| Knowledge Graph | Graph persistence, traversal, enrichment | `backend/services/knowledge_*`, `backend/infrastructure/knowledge_persistence/` | PARTIAL |
| Regulations | Compliance checking, rule evaluation | `backend/services/regulation_*`, `backend/compliance/` | PARTIAL |
| Authentication | JWT, OAuth, roles | `backend/api/routes/auth.py`, `auth_mcp.py` | PARTIAL |

### 3.3 Core Entities

| Entity | Model Path | DB Table | Status |
|--------|------------|----------|--------|
| Deal | `backend/models/deal.py` | `deals` | ACTIVE |
| Client | `backend/models/client.py` | `clients` | ACTIVE |
| Property | `backend/models/property.py` | `properties` | ACTIVE |
| User | `backend/models/user.py` | `users` | ACTIVE |
| OrganizationProfile | `backend/services/organization/` | `compliance.organization_profiles` | ACTIVE |
| CompanyOrganizationMapping | `backend/services/organization/` | `compliance.company_organization_mapping` | ACTIVE |
| AccountingEvent | `backend/accounting/orchestrator/` | `accounting.accounting_event` (partitioned) | ACTIVE |
| EventIdentityReservation | `backend/accounting/orchestrator/create_canary.py` | `accounting.event_identity_reservation` | ACTIVE (migration 070) |
| AutomationTask | `backend/services/automation/task_orchestrator.py` | `automation.automation_tasks` | NOT_CREATED_AT_RUNTIME |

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

| Table | Schema | Purpose | Evidence |
|-------|--------|---------|----------|
| deals | public | Deal lifecycle | `backend/models/deal.py` |
| clients | public | Client management | `backend/models/client.py` |
| properties | public | Property management | `backend/models/property.py` |
| users | public | User management | `backend/models/user.py` |
| accounting_event | accounting | Partitioned accounting events | Migration 026 lines 113-147 |
| accounting_batch | accounting | Event batches | Migration 026 lines 97-110 |
| accounting_decision | accounting | Event decisions | Migration 026 lines 150-164 |
| event_identity_reservation | accounting | Event identity uniqueness | Migration 070 |
| tax_regime | accounting | Tax regime per company | Migration 026 lines 69-80 |
| tax_period | accounting | Fiscal periods | Migration 026 lines 83-94 |
| organization_profiles | compliance | Tenant organization profiles | Migration 043 lines 30-52 |
| company_organization_mapping | compliance | Tenant→company mapping | Migration 065 lines 43-72 |
| automation_tasks | automation | Task orchestration | Migration 049 lines 41-86 |

### 4.3 Forward Reference Blocker (CRITICAL)

| Migration | Line(s) | Forward Reference | Target Created In | Gap |
|-----------|---------|-------------------|-------------------|-----|
| 027 | 19-37 | `public.companies(id)` | 062 | 027→062 (35 migrations) |
| 029 | 133 | `public.companies(id)` | 062 | 029→062 (33 migrations) |

**Impact:** Full replay (001→070) is NOT feasible on an empty database. Migrations 027 and 029 would fail because `public.companies` doesn't exist until migration 062.

**Confidence: VERIFIED** — Read migrations 027 lines 19-37, 029 line 133, 062 line 52.

---

## Section 5 — Migration History Disposition

### 5.1 Migration Chain Analysis

| Metric | Value |
|--------|-------|
| Total migration files | 71 (001→070) |
| HEAD migration | `070_event_identity_reservation` |
| Graph integrity | Linear with single merge (047) |
| Duplicate revision IDs | None |
| Multiple heads | None |

### 5.2 Migration Disposition Recommendations

| Migration Range | Disposition | Rationale |
|----------------|-------------|-----------|
| 001→025 | ABANDON for new DB | Schema-only, superseded by canonical artifact |
| 026→029 | ABANDON for new DB | Forward reference to 062; canonical schema creates objects directly |
| 030→048 | ABANDON for new DB | Superseded by canonical artifact |
| 049→057 | ABANDON for new DB (feature-flagged OFF) | Automation tables not created at runtime |
| 058→068 | KEEP for new DB | Storage columns, document_intake, automation lifecycle, accounting constraints |
| 069→070 | REQUIRED | Event identity reservation — core accounting invariant |

**Recommended approach:** Option B — Archive historical migrations as documentation; initialize new databases through canonical schema artifact.

**Confidence: PARTIALLY VERIFIED** — Based on migration source analysis; requires owner decision.

---

## Section 6 — Backend Alignment Assessment

### 6.1 Components Requiring Alignment

| Component | Current State | Required Change | Dependency | Priority |
|-----------|--------------|-----------------|------------|----------|
| DSN guard | Allowlist = disposable socket only | Add staging target | D-06 owner decision | CRITICAL |
| Config DATABASE_URL | Points to production `127.0.0.1:5432/real_estate_os` | Staging DSN for staging env | D-02 | CRITICAL |
| Models/__init__.py | Empty (0 bytes) | May need model registration | None | MEDIUM |
| Accounting event_identity_reservation | Exists in migration 070 | Must be in canonical schema | Migration 070 | HIGH |
| Automation feature flags | All default OFF | Enable only when needed | Owner decision | MEDIUM |

### 6.2 DSN Guard Block

The DSN guard (`backend/accounting/orchestrator/dsn_guard.py` lines 27-34) permits ONLY:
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

**Confidence: VERIFIED** — Read create_canary.py lines 104-257; previously verified in P4-05.2B-R4/R5.

---

## Section 8 — Clean Initialization Design

### 8.1 Recommended Approach: SQL-First Initialization

| Attribute | Specification |
|-----------|--------------|
| Artifact format | Versioned SQL file(s) |
| File location | Outside repository tracked files (e.g., `/tmp/staging-bootstrap/`) |
| Versioning | v1.0 with SHA-256 |
| Execution mechanism | `psql -f bootstrap.sql` against target database |
| Transaction boundaries | Single transaction per schema object group |
| Failure behavior | Stop on first error; no partial application |
| Repeatability | Idempotent (`CREATE TABLE IF NOT EXISTS`) |
| Environment safeguards | DSN verification against staging target only |
| Schema verification | `information_schema` comparison after initialization |
| Backup/recovery | pg_dump before any state-changing operation |

### 8.2 Bootstrap Sequence (Design Only)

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
| README.md | README.md | 1-163 | (read-only) | VERIFIED |
| DOMAIN_COMPLETION.md | DOMAIN_COMPLETION.md | 1-515 | (read-only) | VERIFIED |
| QUICKSTART.md | QUICKSTART.md | 1-183 | (read-only) | VERIFIED |
| DEPLOY_MIGRATE.md | DEPLOY_MIGRATE.md | 1-284 | (read-only) | VERIFIED |
| DEPLOY_QUICK.md | DEPLOY_QUICK.md | 1-46 | (read-only) | VERIFIED |
| docs/project_status.md | docs/project_status.md | 1-92 | (read-only) | VERIFIED |
| config/project_identity.yaml | config/project_identity.yaml | 1-16 | (read-only) | VERIFIED |
| config/mcp_tool_classification.yaml | config/mcp_tool_classification.yaml | 1-266 | (read-only) | VERIFIED |
| config/adr_registry.yaml | config/adr_registry.yaml | 1-138 | (read-only) | VERIFIED |
| config/implementation_matrix.yaml | config/implementation_matrix.yaml | 1-185 | (read-only) | VERIFIED |
| config/ai_roles.yaml | config/ai_roles.yaml | 1-834 | (read-only) | VERIFIED |
| mcp/server/main.py | mcp/server/main.py | 1-288 | (read-only) | VERIFIED |
| mcp/server/memory.py | mcp/server/memory.py | 1-178 | (read-only) | VERIFIED |
| backend/main.py | backend/main.py | 1-866 | (read-only) | VERIFIED |
| backend/database.py | backend/database.py | 1-39 | (read-only) | VERIFIED |
| backend/config.py | backend/config.py | 1-390 | (read-only) | VERIFIED |
| backend/api/router.py | backend/api/router.py | 1-80 | (read-only) | VERIFIED |
| alembic.ini | alembic.ini | 1-39 | (read-only) | VERIFIED |
| backend/models/base.py | backend/models/base.py | 1-32 | (read-only) | VERIFIED |
| backend/models/deal.py | backend/models/deal.py | 1-88 | (read-only) | VERIFIED |
| backend/models/client.py | backend/models/client.py | 1-35 | (read-only) | VERIFIED |
| backend/accounting/models/enums.py | backend/accounting/models/enums.py | 1-217 | (read-only) | VERIFIED |
| backend/accounting/db/pool.py | backend/accounting/db/pool.py | 1-51 | (read-only) | VERIFIED |
| backend/accounting/orchestrator/dsn_guard.py | backend/accounting/orchestrator/dsn_guard.py | 1-151 | (read-only) | VERIFIED |
| backend/accounting/orchestrator/create_canary.py | backend/accounting/orchestrator/create_canary.py | 1-371 | (read-only) | VERIFIED |
| P4-05.2C-5F Controlled Bootstrap Spec | `.gemini/.../5F_CONTROLLED_BOOTSTRAP_SPECIFICATION.md` | — | 94091ed0... | VERIFIED |
| P4-05.2C-6A Canonical State Assessment | `.gemini/.../6A_CANONICAL_STATE_TRANSITION_ASSESSMENT.md` | — | a0f018ae... | VERIFIED |
| P4-05.2B-AR1 Acceptance Review | `.gemini/.../AR1_FINAL_ACCEPTANCE_REVIEW.md` | — | 9626e43b... | VERIFIED |

---

## Section 15 — Git Integrity

### Before Investigation

| Attribute | Value |
|-----------|-------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Tracked modifications | 73 |
| Staged changes | 0 |
| Untracked files | 139 |

### After Investigation

| Attribute | Value |
|-----------|-------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Tracked modifications | 73 |
| Staged changes | 0 |
| Untracked files | 140 (+1 new report) |

**New artifact:** `MASTER_PROJECT_RECOVERY_REPORT.md` (this file)

**No tracked source files modified.**
**No Git mutations performed.**
**No database writes performed.**

---

## Section 16 — Final Technical Verdict

**CONDITIONAL PASS — TARGET ARCHITECTURE IDENTIFIED, IMPLEMENTATION GAPS REMAIN**

### Critical Path to Production Readiness

1. **DSN guard update** — Add staging target to allowlist (D-06)
2. **Canonical schema bootstrap** — Create SQL-first initialization artifact
3. **Seed data provisioning** — Companies, organization profiles, mappings for migration 068
4. **Backend alignment** — Connect application to canonical database
5. **Functional acceptance** — Accounting, canary, reconciliation tests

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