# DATABASE_BLUEPRINT.md

## Section 1 — Required Schemas

| Schema | Purpose | Evidence |
|--------|---------|----------|
| `public` | Core domain (deals, clients, properties, users, etc.) | Migration 001, models |
| `accounting` | Accounting v4 (events, decisions, ledger, tax, reports) | Migration 026 line 18 |
| `compliance` | Organization profiles, mappings | Migration 043 line 27 |
| `automation` | Automation tasks, schedules, dead letters | Migration 049 line 36 |

## Section 2 — Core Required Tables (REQUIRED NOW)

| Table | Schema | Purpose | Required Columns | PostgreSQL Types | Nullability | Defaults | Primary Key | Foreign Keys | Unique Constraints | Check Constraints | Indexes | Partitioning | Owning Subsystem | Evidence |
|-------|--------|---------|-----------------|-----------------|-------------|----------|-------------|--------------|-------------------|------------------|---------|--------------|------------------|----------|
| deals | public | Deal lifecycle | id, deal_type, status, lifecycle_stage, property_id, title, price, currency, start_date, end_date, closing_date, source, notes, created_by, organization_id, deleted_at | UUID, String(20), String(20), String(20), UUID, String(255), Numeric(15,2), String(3), Date, Date, Date, String(50), Text, UUID, UUID, DateTime | NOT NULL for most | 'initiated', 'deal_candidate', 'other', now() | PK(id) | FK(property_id)→properties.id, FK(created_by)→users.id, FK(organization_id)→compliance.organization_profiles.organization_id | None | CHECK(status IN (...)), CHECK(lifecycle_stage IN (...)) | None | None | Deal service | `backend/models/deal.py`, Migrations 001, 024, 042b |
| clients | public | Client management | id, type, status, inn, full_name, phone, email, telegram_id, telegram_username, source, notes, created_by, deleted_at | UUID, String(20), String(20), String(12), String(255), String(20), String(255), String(100), String(100), String(50), Text, UUID, DateTime | NOT NULL for most | 'buyer', 'lead', 'other', now() | PK(id) | FK(created_by)→users.id | UNIQUE(inn) WHERE inn IS NOT NULL | None | None | None | Client service | `backend/models/client.py`, Migration 036 |
| properties | public | Property management | id, cadastral_number, ... | UUID, String(50), ... | NOT NULL for most | now() | PK(id) | None | UNIQUE(cadastral_number) WHERE cadastral_number IS NOT NULL | None | None | None | Property service | `backend/models/property.py`, Migration 037 |
| users | public | User management | id, ... | UUID, ... | NOT NULL | now() | PK(id) | None | None | None | None | None | Auth service | `backend/models/user.py` |
| accounting_event | accounting | Partitioned accounting events | id, company_id, batch_id, event_type, event_date, amount, currency, source_system, source_type, source_id, event_fingerprint, counterparty_id, recognition_status, is_tax_relevant, requires_review, description, version, superseded_by, superseded_reason, is_current, current_decision_id, decision_state, processing_state, next_retry_at, attempt_count, last_error, created_at, updated_at, is_synthetic, canary_batch_id | UUID, UUID, UUID, enum, TIMESTAMPTZ, Numeric(16,2), CHAR(3), String(20), String(30), String(64), VARCHAR(64), UUID, enum, BOOLEAN, BOOLEAN, Text, Integer, UUID, enum, BOOLEAN, UUID, enum, enum, TIMESTAMPTZ, Integer, Text, TIMESTAMPTZ, TIMESTAMPTZ, BOOLEAN, UUID | NOT NULL for most | now(), 'pending', 'new', true, 1, false | PK(id, event_date) | FK(company_id)→companies.id, FK(batch_id)→accounting_batch.id | None | CHECK(amount>0), CHECK(version>=1) | idx_event_company, idx_event_date, idx_event_source, idx_event_status, idx_event_current, idx_event_company_date, idx_event_decision_state, idx_event_processing | RANGE(event_date) | Accounting | Migration 026 lines 113-147 |
| accounting_batch | accounting | Event batches | id, company_id, source, external_batch_key, checksum, started_at, completed_at, status, created_at | UUID, UUID, String(50), String(128), VARCHAR(64), TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ, enum, TIMESTAMPTZ | NOT NULL for most | 'pending', now() | PK(id) | FK(company_id)→companies.id | None | None | idx_batch_company, idx_batch_status, idx_batch_external_key | None | Accounting | Migration 026 lines 97-110 |
| accounting_decision | accounting | Event decisions | id, event_id, decision_version, ruleset_version, policy_version, included, reason, manual_override, override_by, superseded_at, created_at | UUID, UUID, Integer, String(20), String(20), BOOLEAN, Text, BOOLEAN, UUID, TIMESTAMPTZ, TIMESTAMPTZ | NOT NULL for most | 1, false, now() | PK(id) | FK(event_id)→accounting_event.id | None | None | idx_decision_event, idx_decision_included | None | Accounting | Migration 026 lines 150-164 |
| decision_explanation | accounting | Decision rule detail | id, decision_id, rule_code, weight, message, payload_json, created_at | UUID, UUID, String(50), Numeric(5,4), Text, JSONB, TIMESTAMPTZ | NOT NULL for most | 0, now() | PK(id) | FK(decision_id)→accounting_decision.id | None | None | idx_explanation_decision, idx_explanation_rule | None | Accounting | Migration 026 lines 168-179 |
| recognition_snapshot | accounting | Immutable input snapshot | id, event_id, snapshot_version, inputs_json, created_at | UUID, UUID, Integer, JSONB, TIMESTAMPTZ | NOT NULL for most | 1, now() | PK(id) | FK(event_id)→accounting_event.id | None | None | idx_snapshot_event | None | Accounting | Migration 026 lines 182-191 |
| event_transaction | accounting | Event-transaction matching | event_id, transaction_id, match_type, confidence, matched_at | UUID, UUID, enum, Numeric(5,4), TIMESTAMPTZ | NOT NULL | 'auto', 1.0000, now() | PK(event_id, transaction_id) | FK(event_id)→accounting_event.id | None | CHECK(confidence>=0 AND <=1) | idx_et_transaction | None | Accounting | Migration 026 lines 194-203 |
| event_document | accounting | Event-document linking | event_id, document_id, role, added_at | UUID, UUID, enum, TIMESTAMPTZ | NOT NULL | 'confirming', now() | PK(event_id, document_id, role) | FK(event_id)→accounting_event.id | UNIQUE(document_id) WHERE role='primary' | None | idx_ed_document | None | Accounting | Migration 026 lines 206-213, Migration 067 |
| tax_regime | accounting | Tax regime per company | id, company_id, regime_type, valid_from, valid_to, settings_json, is_active, created_at | UUID, UUID, enum, Date, Date, JSONB, BOOLEAN, TIMESTAMPTZ | NOT NULL for most | '{}', true, now() | PK(id) | FK(company_id)→companies.id | UNIQUE(company_id, valid_from) | CHECK(valid_to IS NULL OR valid_to > valid_from) | idx_tax_regime_company, idx_tax_regime_valid_from, idx_tax_regime_active | None | Accounting | Migration 026 lines 69-80, Migration 027 lines 88-91 |
| tax_period | accounting | Fiscal periods | id, company_id, period_type, date_from, date_to, status, created_at | UUID, UUID, enum, Date, Date, enum, TIMESTAMPTZ | NOT NULL for most | 'open', now() | PK(id) | FK(company_id)→companies.id | UNIQUE(company_id, period_type, date_from) | CHECK(date_to > date_from) | idx_tax_period_company, idx_tax_period_open | None | Accounting | Migration 026 lines 83-94, Migration 027 lines 93-96 |
| organization_profiles | compliance | Tenant organization profiles | organization_id, name, entity_type, inn, tax_regime, has_employees, has_vat, region_code, region_system, reporting_period, settings, version, status, created_at, updated_at, created_by, updated_by, source, archived_at | UUID, String(500), String(20), String(12), String(30), BOOLEAN, BOOLEAN, String(20), String(20), String(20), JSONB, Integer, String(20), TIMESTAMPTZ, TIMESTAMPTZ, String(100), String(100), String(50), DateTime | NOT NULL for most | false, false, '', 'okato', 'yearly', '{}', 1, 'active', now() | PK(organization_id) | None | UNIQUE(inn) | CHECK(status IN ('active','revoked')) | None | None | Organization | Migration 043 lines 30-52 |
| company_organization_mapping | compliance | Tenant→company mapping | id, organization_id, company_id, is_default, status, revocation_reason, created_at, updated_at, created_by, revoked_by, revoked_at | UUID, UUID, UUID, BOOLEAN, String(20), VARCHAR(500), TIMESTAMPTZ, TIMESTAMPTZ, String(100), String(100), DateTime | NOT NULL for most | false, 'active', now() | PK(id) | FK(organization_id)→organization_profiles.organization_id, FK(company_id)→companies.id | UNIQUE(company_id) WHERE status='active', UNIQUE(organization_id) WHERE status='active' AND is_default=true, UNIQUE(organization_id, company_id) WHERE status='active' | CHECK(status IN ('active','revoked')), CHECK(revocation consistency) | idx_mapping_org_active, idx_mapping_company_active | None | Organization | Migration 065 lines 43-72 |
| automation_tasks | automation | Task orchestration | id, organization_id, deal_id, task_type, job_key, title, description, priority, status, due_date, assigned_to, assigned_role, assigned_by, assigned_at, completed_by, completed_at, cancelled_by, cancelled_at, expired_at, trigger_event_id, trigger_event_type, created_at, updated_at | UUID, UUID, UUID, String(50), String(512), String(255), Text, String(20), String(20), DateTime, UUID, String(50), UUID, DateTime, UUID, DateTime, UUID, DateTime, DateTime, UUID, String(100), TIMESTAMPTZ, TIMESTAMPTZ | NOT NULL for most | 'NORMAL', 'PENDING', now() | PK(id) | FK(deal_id)→deals.id, FK(assigned_to)→users.id, FK(assigned_by)→users.id, FK(completed_by)→users.id, FK(cancelled_by)→users.id | UNIQUE(job_key) | CHECK(status IN (...)), CHECK(task_type IN (...)), CHECK(priority IN (...)) | ix_automation_tasks_organization_id_status, ix_automation_tasks_assigned_to_status, ix_automation_tasks_deal_id, ix_automation_tasks_due_date_pending, ix_automation_tasks_status_pending | None | Automation | Migration 049 lines 41-86 |

## Section 3 — Conditionally Required Tables (REQUIRED FOR NEXT STAGE)

| Table | Schema | Purpose | Evidence |
|-------|--------|---------|----------|
| chart_of_accounts | accounting | Chart of accounts | Migration 029 lines 28-41 |
| posting_batch | accounting | Posting batches | Migration 029 lines 44-58 |
| posting_decision_link | accounting | Decision-to-batch linking | Migration 029 lines 61-72 |
| ledger_entry | accounting | Ledger entries | Migration 029 lines 76-90 |
| ledger_line | accounting | Ledger lines (debit/credit) | Migration 029 lines 94-106 |

## Section 4 — Optional Future Tables

| Table | Schema | Purpose | Evidence |
|-------|--------|---------|----------|
| report_template | accounting | Regulatory form templates | Migration 032 lines 30-44 |
| report_template_version | accounting | Versioned templates | Migration 032 lines 47-73 |
| report_draft | accounting | Generated report drafts | Migration 032 lines 76-102 |
| report_cell | accounting | Individual cell values | Migration 032 lines 106-121 |
| report_audit_result | accounting | AI audit findings | Migration 032 lines 125-140 |
| report_audit_finding | accounting | Individual findings | Migration 032 lines 144-167 |
| submission_package | accounting | Submission transport | Migration 032 lines 171-186 |
| reconciliation_run | accounting | Reconciliation runs | Migration 033 lines 28-50 |
| reconciliation_item | accounting | Items being compared | Migration 033 lines 53-81 |
| reconciliation_match | accounting | Matched pairs | Migration 033 lines 85-111 |
| reconciliation_gap | accounting | Detected discrepancies | Migration 033 lines 115-140 |
| reconciliation_explanation | accounting | Explainability for gaps | Migration 033 lines 144-162 |
| event_outbox | public | Event outbox for publisher | Migration 035 lines 22-37 |
| business_events | public | Append-only event log | Migration 035 lines 54-66 |
| consumer_processed_events | public | Consumer idempotency tracking | Migration 035 lines 86-93 |

## Section 4 — Extensions Required

| Extension | Purpose | Evidence |
|-----------|---------|----------|
| pgcrypto | gen_random_uuid() for UUID defaults | Migration 001, 026 |
| pg_trgm | Trigram search on leads | Migration 002 |
| pgvector | Vector embeddings for knowledge graph | Migration 005 |

## Section 5 — Forward Reference Blocker (CRITICAL)

| Migration | Line(s) | Forward Reference | Target Created In | Gap |
|-----------|---------|-------------------|-------------------|-----|
| 027 | 19-37 | `public.companies(id)` | 062 | 027→062 (35 migrations) |
| 029 | 133 | `public.companies(id)` | 062 | 029→062 (33 migrations) |

**Impact:** Full replay (001→070) is NOT feasible on an empty database.

**Confidence: VERIFIED** — Read migrations 027 lines 19-37, 029 line 133, 062 line 52.

## Section 6 — Integrity Invariants

| Invariant | Table | Enforcement | Evidence |
|-----------|-------|-------------|----------|
| Event identity reservation uniqueness | event_identity_reservation | UNIQUE(event_fingerprint, scope) | Migration 070 |
| Exactly-once reservation | event_identity_reservation | ON CONFLICT DO NOTHING | create_canary.py lines 148-154 |
| Deterministic fingerprint | N/A | SHA-256(source_id-based) | create_canary.py line 108 |
| Canary/normal isolation | event_identity_reservation | scope separation | create_canary.py line 111 |
| Multi-tenancy | All accounting tables | organization_id boundary | ADR-005, Migration 044/065 |
| DSN guard fail-closed | N/A | Allowlist rejects production | dsn_guard.py lines 27-34 |
| Amount positivity | accounting_event, ledger_line | CHECK(amount > 0) | Migration 026 line 144, 029 line 105 |
| Version positivity | accounting_event | CHECK(version >= 1) | Migration 026 line 145 |
| Confidence range | event_transaction | CHECK(confidence >= 0 AND <= 1) | Migration 026 line 201 |

## Section 7 — Version

| Field | Value |
|-------|-------|
| Blueprint version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | Migration source files (001→070), `backend/models/*.py`, `backend/accounting/orchestrator/create_canary.py` |

---

**Confidence: VERIFIED** — All schema objects reconstructed from migration source analysis.
