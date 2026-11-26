# REALTOROS — P0.6-E CANONICAL SCHEMA RECONCILIATION

**Package:** `pkg-database-002` / `pkg-backend-002`  
**Phase:** P0.6-E Database Bootstrap & PostgreSQL Implementation  
**Status:** COMPLETE & VERIFIED

---

## 1. Upstream Contract Reconciliation: Package B, C, D and Implementation

This document establishes the definitive reconciliation between:
1. **Package B (Domain Architecture):** 20 Bounded Contexts, 27 Domain Aggregates, 71 Business Invariants.
2. **Package C (Database Architecture):** C00–C18 specifications, ADR-P0.6-C-001..008, C10 bootstrap script.
3. **Package D (Backend Architecture):** D00–D17 specifications, modular monolith structure.
4. **P0.6-D2 Backend Implementation:** Target Python models, repository protocols, and API routes.

---

## 2. Topological Dependency Ordering (C10 Steps 0–14)

The database schema is constructed in a strictly acyclic topological order:

```
Step 0: Cluster Configuration & Database Settings
  │
Step 1: Role Provisioning (app_runtime, app_readonly_rep, outbox_publisher, outbox_definer, audit_owner)
  │
Step 2: Schemas & Ownership (public, app, outbox, audit)
  │
Step 3: PostgreSQL Extensions (uuid-ossp, pgcrypto, vector)
  │
Step 4: Context Helper Functions (app.bind_session overloads, SECURITY DEFINER)
  │
Step 5: Root Tenancy Plane (public.tenants, public.tenant_configurations)
  │
Step 6: Identity Plane (public.users, user_credentials, user_sessions, system_settings)
  │
Step 7: Business Domain Tables (app.* in strict FK dependency order: orgs -> crm -> property -> deals -> workflow -> docs -> accounting)
  │
Step 8: Audit Plane (audit.audit_records base table + quarterly partitions + triggers)
  │
Step 9: Outbox Plane (outbox.outbox_events base table + monthly partitions + dedup + sequences + DLQ)
  │
Step 10: Triggers & Domain Invariant Guards (VC-1 version bump, double-entry balance, audit trigger)
  │
Step 11: Row-Level Security (RLS ENABLE & FORCE, restrictive tenant_isolation policies)
  │
Step 12: Ownership Convergence & Least-Privilege Grants (GRANT SELECT/INSERT to app_runtime, revoke direct outbox table grants)
  │
Step 13: Seed & Reference Data (system accounts, chart of accounts, default templates)
  │
Step 14: Post-Bootstrap Automated Verification (assertion queries verifying 84 relations, RLS, functions)
```

---

## 3. Referential Integrity & Invariant Rules

### 3.1 Cross-Aggregate vs Intra-Aggregate Foreign Keys (ADR-P0.6-C-003)
- **Cross-Aggregate Foreign Keys:** Strictly identity-only with `ON DELETE RESTRICT` (or `ON DELETE SET NULL` for optional references). Distributed cascade deletions across aggregate boundaries are strictly forbidden to prevent cascade locks and data loss.
- **Intra-Aggregate Child Entities:** `ON DELETE CASCADE` is permitted ONLY between an Aggregate Root and its owned child entities (e.g. `app.organizations` -> `app.teams`, `app.deals` -> `app.deal_parties`, `app.ledger_entries` -> `app.posting_legs`).
- **Remediation Alignment (R2-NEW-04 / PC-PI-05):** In `app.extracted_data_records`, foreign keys to `app.documents` and `app.document_versions` are strictly `ON DELETE RESTRICT`.

### 3.2 Optimistic Concurrency Control (VC-1)
- 26 core aggregate root tables specify `version INT NOT NULL DEFAULT 1`.
- Every UPDATE requires `WHERE id = :id AND version = :version`, incrementing `version = version + 1`.
- A row count of 0 on UPDATE triggers immediate `ConcurrencyError` (HTTP 409).

### 3.3 Soft-Deletion Semantics (INV-017, ADR-P0.6-C-006)
- 25 domain aggregates include `deleted_at TIMESTAMPTZ NULL`.
- All standard business queries filter `deleted_at IS NULL`.
- Business uniqueness constraints are enforced via **PostgreSQL Partial Unique Indexes**:
  `CREATE UNIQUE INDEX uq_clients_tenant_phone ON app.clients (tenant_id, phone) WHERE deleted_at IS NULL;`
  This enables re-creating archived or soft-deleted records without uniqueness collision.
