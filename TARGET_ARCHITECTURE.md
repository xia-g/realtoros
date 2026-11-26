# TARGET_ARCHITECTURE.md

## Section 1 — Architectural Decision

**Canonical State-First Architecture**

New databases should NOT replay historical migrations 001→070. Instead, a deterministic canonical schema artifact initializes the database. Historical migrations are archived as documentation.

**Rationale:**
- Migration 027/029 reference `public.companies` which doesn't exist until migration 062 — full replay is impossible on an empty database
- Historical migrations contain superseded patterns (out-of-band table creation, conditional DDL, data backfills requiring seed data)
- Canonical schema enables reproducible, auditable initialization
- Simplest path to production-ready system

## Section 2 — System Boundaries

| Boundary | Technology | Port/Interface | Status |
|-----------|-----------|----------------|--------|
| Backend API | FastAPI | 8090 | To be aligned with canonical schema |
| Frontend | Next.js | 3000 | Unchanged |
| Database (staging) | PostgreSQL 17 | To be provisioned | To be created via bootstrap |
| Database (production) | PostgreSQL 17 | 127.0.0.1:5432/realtoros | Unchanged |
| OCR Node | Tesseract 5 | 8001 | Unchanged |
| LLM | Qwen2.5-32B | 8002 | Unchanged |
| MCP Server | FastMCP | stdio | Read-only (write blocked) |
| Nginx reverse proxy | nginx | 80/443 | Pending deployment |

## Section 3 — Domain Modules (Target)

| Module | Responsibility | Status | Change Required |
|--------|---------------|--------|-----------------|
| Domain v2.0 | Knowledge model | COMPLETE | None |
| Accounting v4 | Event identity, reservation, posting, tax, ledger | COMPLETE | Align with canonical schema |
| Deal Lifecycle | State machine, checkpoint gating | PARTIAL | Align with canonical schema |
| Organization/Tenant | Multi-org isolation | COMPLETE | None |
| Document Intake | OCR → analysis → promotion | PARTIAL | Align with canonical schema |
| Automation | Task scheduling, execution | PARTIAL (flags OFF) | Enable after canonical schema |
| Knowledge Graph | Graph persistence | PARTIAL | Align with canonical schema |
| Regulations | Compliance checking | PARTIAL | Align with canonical schema |
| Authentication | JWT, OAuth | PARTIAL | Align with canonical schema |

## Section 4 — Core Entities (Target Schema)

| Entity | Schema | Table | Required Columns | Constraints | Evidence |
|--------|--------|-------|-----------------|-------------|----------|
| Deal | public | deals | id, deal_type, status, lifecycle_stage, property_id, title, price, currency, start_date, created_by, organization_id, deleted_at | PK(id), FK(property_id), FK(created_by), FK(organization_id), CHECK(status), CHECK(lifecycle_stage) | `backend/models/deal.py`, Migrations 001, 024, 042b |
| Client | public | clients | id, type, status, inn, full_name, phone, email, source, created_by, deleted_at | PK(id), FK(created_by), UNIQUE(inn) WHERE inn IS NOT NULL | `backend/models/client.py`, Migration 036 |
| Property | public | properties | id, cadastral_number, ... | PK(id), UNIQUE(cadastral_number) WHERE cadastral_number IS NOT NULL | `backend/models/property.py`, Migration 037 |
| User | public | users | id, ... | PK(id) | `backend/models/user.py` |
| AccountingEvent | accounting | accounting_event (partitioned by RANGE event_date) | id, company_id, batch_id, event_type, event_date, amount, currency, source_system, source_type, source_id, event_fingerprint, ... | PK(id, event_date), FK(company_id), FK(batch_id), CHECK(amount>0), CHECK(version>=1) | Migration 026 lines 113-147 |
| AccountingBatch | accounting | accounting_batch | id, company_id, source, external_batch_key, checksum, started_at, completed_at, status, created_at | PK(id), FK(company_id), CHECK(status) | Migration 026 lines 97-110 |
| AccountingDecision | accounting | accounting_decision | id, event_id, decision_version, ruleset_version, policy_version, included, reason, manual_override, override_by, superseded_at, created_at | PK(id), FK(event_id) | Migration 026 lines 150-164 |
| EventIdentityReservation | accounting | event_identity_reservation | reservation_id, event_fingerprint, scope, event_id | PK(reservation_id), UNIQUE(event_fingerprint, scope) | Migration 070 |
| TaxRegime | accounting | tax_regime | id, company_id, regime_type, valid_from, valid_to, settings_json, is_active, created_at | PK(id), FK(company_id), UNIQUE(company_id, valid_from), CHECK(dates) | Migration 026 lines 69-80, Migration 027 lines 88-91 |
| TaxPeriod | accounting | tax_period | id, company_id, period_type, date_from, date_to, status, created_at | PK(id), FK(company_id), UNIQUE(company_id, period_type, date_from), CHECK(dates) | Migration 026 lines 83-94, Migration 027 lines 93-96 |
| OrganizationProfile | compliance | organization_profiles | organization_id, name, entity_type, inn, tax_regime, has_employees, has_vat, region_code, region_system, reporting_period, settings, version, status, created_at, updated_at, created_by, updated_by, source, archived_at | PK(organization_id), UNIQUE(inn), CHECK(status) | Migration 043 lines 30-52 |
| CompanyOrganizationMapping | compliance | company_organization_mapping | id, organization_id, company_id, is_default, status, revocation_reason, created_at, updated_at, created_by, revoked_by, revoked_at | PK(id), FK(organization_id), FK(company_id), UNIQUE(company_id) WHERE status='active', UNIQUE(organization_id) WHERE status='active' AND is_default=true, UNIQUE(organization_id, company_id) WHERE status='active' | Migration 065 lines 43-72 |
| AutomationTask | automation | automation_tasks | id, organization_id, deal_id, task_type, job_key, title, description, priority, status, due_date, assigned_to, assigned_role, assigned_by, assigned_at, completed_by, completed_at, cancelled_by, cancelled_at, expired_at, trigger_event_id, trigger_event_type, created_at, updated_at | PK(id), FK(deal_id), FK(assigned_to), FK(assigned_by), FK(completed_by), FK(cancelled_by), UNIQUE(job_key), CHECK(status), CHECK(task_type), CHECK(priority) | Migration 049 lines 41-86 |

## Section 5 — Integrity Invariants (Mandatory)

| Invariant | Enforcement | Evidence |
|-----------|-------------|----------|
| Event identity reservation uniqueness | UNIQUE(event_fingerprint, scope) on event_identity_reservation | Migration 070 |
| Exactly-once reservation creation | ON CONFLICT DO NOTHING + retry loop | create_canary.py |
| Exactly-once event creation | Transaction + source_id check | create_canary.py |
| Transactional posting | Single transaction per event creation | create_canary.py line 230 |
| Deterministic fingerprint | SHA-256, source_id-based (not event_date) | create_canary.py line 108 |
| Canary/normal isolation | scope = `canary:<batch_id>` or `normal` | create_canary.py line 111 |
| DLQ cutoff | dead_letter.py filter | P4-05.2B-R5B |
| Batch fencing | canary_batch_id in event_dispatcher | P4-05.2B |
| Multi-tenancy | organization_id boundary on all accounting data | ADR-005, Migration 044/065 |
| DSN guard fail-closed | Production DSN rejected by allowlist | dsn_guard.py |

## Section 6 — Migration History Disposition

| Migration Range | Disposition | Rationale |
|----------------|-------------|-----------|
| 001→025 | ABANDON for new DB | Schema-only, superseded by canonical artifact |
| 026→029 | ABANDON for new DB | Forward reference to 062; canonical schema creates objects directly |
| 030→048 | ABANDON for new DB | Superseded by canonical artifact |
| 049→057 | ABANDON for new DB (feature-flagged OFF) | Automation tables not created at runtime |
| 058→068 | KEEP for new DB | Storage columns, document_intake, automation lifecycle, accounting constraints |
| 069→070 | REQUIRED | Event identity reservation — core accounting invariant |

**Approach:** Option B — Archive historical migrations as documentation; initialize new databases through canonical schema artifact.

## Section 7 — Backend Alignment Required

| Component | Current State | Required Change | Priority |
|-----------|--------------|-----------------|----------|
| DSN guard | Allowlist = disposable socket only | Add staging target | CRITICAL |
| Config DATABASE_URL | Points to production | Staging DSN for staging env | CRITICAL |
| Models/__init__.py | Empty (0 bytes) | Confirm model registration | MEDIUM |
| Automation feature flags | All default OFF | Enable after canonical schema | MEDIUM |

## Section 8 — Version

| Field | Value |
|-------|-------|
| Architecture version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | Migration source files, `backend/config.py`, `backend/accounting/orchestrator/dsn_guard.py`, `backend/accounting/orchestrator/create_canary.py` |

---

**Confidence: VERIFIED** — All fields sourced from migration source analysis and prior phase reports (P4-05.2C-5D, 5E, 5F, 6A).
