# PRODUCT_SPECIFICATION.md

## Section 1 — Product Overview

**Real Estate OS** is an AI-powered platform for real estate agencies with a knowledge-driven document processing pipeline, deal management, Russian tax accounting, and compliance validation.

## Section 2 — Functional Scope

### F1 — Document Processing Pipeline

| Sub-capability | Description | Status | Evidence |
|----------------|-------------|--------|----------|
| Document upload | File upload with metadata | IMPLEMENTED | `backend/api/routes/documents.py`, `backend/api/routes/uploads.py` |
| OCR | Tesseract 5 (CPU), rus+eng | CONFIGURED | `backend/api/routes/processing.py`, README.md |
| Semantic reclassification | AI-powered document classification | PARTIAL | `backend/services/document_intake/`, `backend/ai/` |
| Deal resolution | Match document to existing deal | PARTIAL | `backend/api/routes/promote_to_deal.py` |
| Domain pipeline bridge | Facts → Agreement → Identity → Evolution → Graph → Provenance → Revision | COMPLETE | `DOMAIN_COMPLETION.md` (all A1-A5.5 milestones) |

### F2 — Deal Management

| Sub-capability | Description | Status | Evidence |
|----------------|-------------|--------|----------|
| Deal lifecycle state machine | lead → document_review → ready_for_accounting → completed | PARTIAL | `backend/models/deal.py`, ADR-042 (Accepted) |
| Checkpoint gating | Stage transitions require condition verification | PARTIAL | `backend/models/deal_checkpoint.py`, `backend/services/deal_lifecycle_service.py` |
| SLA tracking | Stage-level deadlines with breach detection | PARTIAL | `backend/models/deal_sla.py`, `backend/services/sla_service.py` |
| Stakeholder management | Buyer, seller, bank, lawyer, notary, registrar roles | PARTIAL | `backend/models/stakeholder.py` |
| Document packages | Per-stage document requirements | PARTIAL | `backend/models/deal_document_package.py` |

### F3 — Multi-Tenant Organization Isolation

| Sub-capability | Description | Status | Evidence |
|----------------|-------------|--------|----------|
| Organization profiles | Tenant identity with tax regime, INN, region | COMPLETE | `compliance.organization_profiles` (Migration 043) |
| Company→Organization mapping | 1:N explicit mapping with FK restrict | COMPLETE | `compliance.company_organization_mapping` (Migration 065, 066) |
| Tenant scoping | organization_id propagated through accounting | COMPLETE | `backend/accounting/services/onboarding.py`, `backend/services/organization/` |
| Role-based access | accountant, auditor, admin, system_operator, readonly | PARTIAL | ADR-054 (Accepted), `backend/models/organization_member.py` |

### F4 — Russian Tax Accounting

| Sub-capability | Description | Status | Evidence |
|----------------|-------------|--------|----------|
| Tax regimes | USN Доход, USN Доход-Расход, OSNO, Patent | COMPLETE | `accounting.tax_regime_type` enum (Migration 026) |
| Tax periods | Monthly, quarterly, yearly | COMPLETE | `accounting.tax_period_type` enum (Migration 026) |
| Tax rules | Policy → version → rule → register mapping | COMPLETE | Migration 031 (`tax_policy`, `tax_rule`, `tax_register`) |
| Ledger posting | Double-entry with debit/credit invariants | COMPLETE | Migration 029 (`ledger_entry`, `ledger_line`) |
| Reporting | Regulatory form templates with cell-level values | PARTIAL | Migration 032 (`report_template`, `report_draft`, `report_cell`) |
| Reconciliation | Ledger vs bank vs external data comparison | PARTIAL | Migration 033 (`reconciliation_run`, `reconciliation_item`, `reconciliation_match`, `reconciliation_gap`) |

### F5 — Event-Driven Accounting

| Sub-capability | Description | Status | Evidence |
|----------------|-------------|--------|----------|
| Event identity reservation | UNIQUE(event_fingerprint, scope) | COMPLETE | Migration 070 |
| Exactly-once reservation | ON CONFLICT DO NOTHING + retry loop | COMPLETE | `backend/accounting/orchestrator/create_canary.py` |
| Transactional posting | Single transaction per event creation | COMPLETE | create_canary.py |
| Canary/normal isolation | scope separation for testing | COMPLETE | create_canary.py |
| DLQ cutoff | Dead letter queue with retry limits | COMPLETE | `backend/accounting/orchestrator/dead_letter.py` |

### F6 — Automation (Feature-Flagged, All Default OFF)

| Sub-capability | Description | Status | Evidence |
|----------------|-------------|--------|----------|
| Task scheduling | CRON/INTERVAL/ONCE schedules | PARTIAL | Migration 050 (`automation_schedules`) |
| Task execution | Claim → Execute → Complete/Fail | PARTIAL | Migration 050 (`automation_job_executions`) |
| Dead letter queue | Failed task retry and DLQ | PARTIAL | Migration 051 (`automation_dead_letters`) |
| Notification delivery | Claim + send delivery attempts | PARTIAL | Migration 057 (`notification_delivery_attempts`) |

### F7 — Compliance Validation

| Sub-capability | Description | Status | Evidence |
|----------------|-------------|--------|----------|
| Deal completeness score | 0-100 compliance score | IMPLEMENTED | `mcp/server/tools/deal_tools.py` (`check_deal_completeness`) |
| Document package validation | Missing document detection | IMPLEMENTED | `mcp/server/tools/deal_tools.py` (`validate_document_package`) |
| Regulation search | Росреестр, ФНС, Минфин updates | IMPLEMENTED | `mcp/server/tools/deal_tools.py` (`get_regulation`, `get_regulation_updates`) |
| Deal risk assessment | Ownership, minors, mortgage, restrictions | IMPLEMENTED | `mcp/server/tools/deal_tools.py` (`check_deal_risks`) |

### F8 — Knowledge Management

| Sub-capability | Description | Status | Evidence |
|----------------|-------------|--------|----------|
| Knowledge revisions | Immutable revision history | COMPLETE | Migration 064 (`knowledge_revisions`) |
| Knowledge graph | Entity/relationship graph | PARTIAL | `backend/models/graph_node.py`, `graph_edge.py` |
| Explainability | Rule evaluation trace | PARTIAL | `backend/services/knowledge_*` |
| Provenance | Document origin tracking | PARTIAL | Domain v2.0 provenance model |

### F9 — Authentication & Authorization

| Sub-capability | Description | Status | Evidence |
|----------------|-------------|--------|----------|
| JWT authentication | HS256, 60 min expiry | PARTIAL | `backend/api/routes/auth.py` |
| OAuth / MCP auth | MCP-specific auth | PARTIAL | `backend/api/routes/auth_mcp.py` |
| Role-based access | accountant, auditor, admin, etc. | PARTIAL | ADR-054, `backend/models/organization_member.py` |

## Section 3 — Non-Functional Requirements

| Requirement | Specification | Status |
|-------------|---------------|--------|
| Multi-tenancy | organization_id boundary on all accounting data | COMPLETE (ADR-005) |
| Idempotency | Deterministic fingerprinting, ON CONFLICT DO NOTHING | COMPLETE (Migration 070) |
| Transactional integrity | Atomic writes across batch/event/snapshot | COMPLETE (create_canary.py) |
| Concurrency safety | pg_advisory_xact_lock serialization | COMPLETE (verified P4-05.2B) |
| Audit immutability | Operator overrides in JSONB, raw data immutable | COMPLETE (Checkpoint 4) |
| Fail-closed DSN guard | Production DSN rejected by allowlist | COMPLETE (dsn_guard.py) |

## Section 4 — Version

| Field | Value |
|-------|-------|
| Spec version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | `README.md`, `DOMAIN_COMPLETION.md`, `backend/models/*.py`, `backend/migrations/versions/*.py`, `config/adr_registry.yaml` |

---

**Confidence: VERIFIED** — All fields sourced from actual project files and migration analysis.
