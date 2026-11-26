# B15 — Package C Handoff

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B15  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Provide an unambiguous handoff specification to Package C (Database Architecture). Package C will translate the domain model into database tables, constraints, and RLS policies.

This document specifies what Package C must produce, not how.

---

## 2. Inputs from Package B

| Source Artifact | What Package C Consumes |
|----------------|------------------------|
| B03 Core Domain Model | Conceptual entities, attributes, relationships |
| B04 Aggregate Catalog | Aggregate roots, owned entities/value objects, identity, consistency boundaries |
| B05 Business Invariants | Invariants to enforce via constraints/triggers |
| B06 Lifecycle State Machines | State transitions to enforce via constraints |
| B07 Domain Event Catalog | Outbox events, event payload schemas |
| B08 Inter-Domain Contracts | Cross-domain references (identity-only) |
| B09 Tenancy and Ownership Model | Tenant ownership rules per record |
| B11 Domain Security Model | Security boundaries, data classification |
| B12 Russian Real Estate Domain Rules | Russian-specific fields (cadastral number, INN, KPP, OGRN) |
| B13 Domain Dependency Map | Dependency order, acyclicity |
| B14 RP Traceability Matrix | RP mapping per table |

---

## 3. Database Design Requirements

### 3.1 Table-per-Aggregate

Each aggregate root (B04) maps to a table (or schema-per-domain pattern per RP-016). Owned entities within an aggregate map to child tables with foreign keys to the aggregate root.

Example mapping:
- A-1 User → `users` table + `user_credentials`, `user_sessions`, `user_recovery_tokens` child tables
- A-8 Deal → `deals` table + `deal_parties`, `deal_workflow_instances` child tables
- A-9 Document → `documents` table + `document_versions` child table

### 3.2 Tenant Isolation

**Mandatory:** Every tenant-scoped table (B09 table) MUST have a `tenant_id` column.

**RLS Policies (Package C to implement):**
- Row-level security enabled on all tenant-scoped tables
- Policy: `tenant_id = current_tenant_id()` (session-level tenant context)
- Cross-tenant queries blocked at DB level
- Platform admin records may be cross-tenant but audited

**Non-tenant-scoped tables:** `users` (D1, platform-level identity) — no tenant_id; tenant scope applied via membership join.

### 3.3 Identity

- UUID primary keys on all domain entities (AS-006)
- `tenant_id` on all tenant-scoped tables
- Soft delete (`deleted_at`) on all domain entities (per B04 deletion policy)
- Audit fields: `created_at`, `updated_at`, `created_by`, `updated_by`

### 3.4 Constraints

Each invariant (B05) maps to a database constraint:

| Invariant | DB Constraint Type |
|-----------|-------------------|
| INV-005 (org→tenant 1:1) | Unique constraint on organization_id → tenant_id |
| INV-017 (cadastral unique) | Unique constraint on cadastral_number |
| INV-022 (deal one stage) | CHECK constraint on deal_stage validity |
| INV-027 (document one state) | CHECK constraint on lifecycle_state |
| INV-034 (ledger tenant-scoped) | NOT NULL tenant_id + RLS |
| INV-036 (intent approved before post) | CHECK constraint or trigger |
| INV-038 (ledger immutable) | Trigger preventing UPDATE on posted entries |
| INV-049 (L5 prohibited) | Application-level enforcement (DB cannot know action semantics) |

### 3.5 Outbox Tables (Mandatory)

Per B07 (outbox requirement):
- One outbox table per service/tenant, or a single shared outbox table
- Columns: `outbox_id`, `aggregate_id`, `aggregate_type`, `event_type`, `event_payload`, `event_version`, `occurred_at`, `tenant_id`, `processed`, `published_at`, `retry_count`
- Domain events and aggregate state changes written in the same transaction
- Publisher reads outbox and publishes to event bus (S8)
- Idempotency via `event_id` deduplication

### 3.6 Cross-Aggregate References

All cross-aggregate references are identity-only (foreign key to aggregate root's PK). No object navigation across aggregates. Foreign key constraints where referential integrity is required; application-level validation where eventual consistency is acceptable.

### 3.7 Russian-Specific Fields

| Field | Table | Domain | Notes |
|-------|-------|--------|-------|
| cadastral_number | properties | D5 | L-003 pending validation |
| inn | organizations | D2 | Taxpayer ID (Russia) |
| kpp | organizations | D2 | Tax registration reason code (Russia) |
| ogrn | organizations | D2 | State Registration Number (Russia) |
| tax_regime_type | tax_regimes | D10 | USN, OSNO, etc. |

**Rule:** L-001–L-007 (B12) are pending legal validation. Package C may include these fields as configurable but must not enforce legal semantics until validated.

---

## 4. Schema Organization

| Schema | Contents | Tenant-Scoped |
|--------|----------|---------------|
| `public` | Users (platform-level identity), platform config | No |
| `tenant_{id}` | Per-tenant domain tables OR single schema with tenant_id column | Yes |
| `audit` | Audit records (S5) | Yes (tenant-scoped) |
| `outbox` | Event outbox | Yes |

**Recommendation:** Single schema with `tenant_id` column + RLS (simpler than per-tenant schemas, consistent with current implementation evidence).

---

## 5. Handoff Checklist

| Item | Package B Artifact | Status |
|------|-------------------|--------|
| Aggregate roots and owned entities | B04 | Complete |
| Tenant ownership rules per record | B09 | Complete |
| Business invariants (constraints) | B05 | Complete |
| Lifecycle state transitions | B06 | Complete |
| Domain events and outbox requirement | B07 | Complete |
| Cross-domain references (identity-only) | B08 | Complete |
| Russian-specific fields | B12 | Complete (L-001–L-007 pending legal) |
| Dependency order | B13 | Complete |
| RP mapping per table | B14 | Complete |

---

## 6. What Package C Must NOT Do

- Do not create tables that violate aggregate boundaries (no oversized tables spanning aggregates)
- Do not implement cross-aggregate distributed transactions (use outbox/events instead)
- Do not enforce L-001–L-007 legal semantics until specialist validation
- Do not preserve legacy migration schemas (ADR-P0.6-A-004 clean target-state)
- Do not claim tenant isolation without RLS + application enforcement

---

## 7. Principles Addressed

RP-003 (Unified Data Model), RP-005 (Property Management), RP-008 (Financial Accounting), RP-017 (Security and Tenant Isolation), RP-018 (End-to-End Implementation Traceability).
