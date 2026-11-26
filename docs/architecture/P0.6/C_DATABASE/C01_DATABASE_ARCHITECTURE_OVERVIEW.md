# C01 — Database Architecture Overview

**Package:** P0.6-C — Database Architecture  
**Artifact:** C01  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — R1 REMEDIATED, PENDING INDEPENDENT RE-REVIEW (not approved)  
**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x  
**Strategy:** Clean Target-State Strategy (ADR-P0.6-A-004 & ADR-P0.6-B-002)

---

## 1. Executive Summary & Purpose

This document establishes the architectural foundation and physical persistence strategy for REALTOROS, the intelligent operating platform for the Russian real estate market.

The database architecture translates the 20 bounded contexts and 27 aggregate roots established in Package B (`pkg-domain-001`) into a resilient, highly secure, performant PostgreSQL 17 database.

Adhering strictly to the **Clean Target-State Strategy**, this design discards the historical Alembic migration chain (migrations 001–068) and provides a clean, greenfield baseline (Canonical Migration 001) that accurately models the unified platform without technical debt, deprecated schemas, or compatibility shims.

---

## 2. Core Architectural Principles

| Principle | Architectural Implementation |
|-----------|------------------------------|
| **PostgreSQL 17 Native Capabilities** | Leveraging native UUID generation (`gen_random_uuid()`), declarative range/hash partitioning, identity columns, partial unique indexing, JSONB subscripting, and robust Row-Level Security (RLS). |
| **Clean Target-State (ADR-P0.6-A-004)** | Complete departure from legacy migrations (001–068). Single canonical initialization schema reflecting the approved domain model. |
| **Table-per-Aggregate Boundary (B04, B15)** | Persistence strictly mirrors domain aggregates. Aggregate roots define transaction boundaries; child entities persist in tightly coupled dependent tables with cascading lifecycle within the aggregate. |
| **Strict Identity-Only Foreign Keys** | Cross-aggregate references use identity-only (UUID PKs). No navigation joins across bounded contexts; cross-aggregate coordination is event-driven via the Transactional Outbox. |
| **Uniform Row-Level Security (RLS)** | Multi-tenancy is enforced at the database kernel level via RLS policies on session setting `app.current_tenant_id`. No tenant-scoped table allows `tenant_id IS NULL`. |
| **Personal Tenants for Solo Realtors** | Independent realtors are first-class tenants with isolated Personal Workspaces, ensuring 100% uniformity of the RLS model across agency and solo tiers. |
| **Centralized Transactional Outbox (F-MED-B02)** | Dual-write problem is eliminated by writing domain events to a partitioned `outbox_events` table within the same ACID database transaction as the aggregate state change. |
| **Hybrid Persistence for Extracted OCR (F-MED-B01)** | Document intelligence persists canonical queried attributes (cadastral number, price, INN, party names) in typed relational columns, while raw OCR structures and variable key-values reside in validated JSONB. |
| **Partial Unique Indexes for Soft Deletes (F-LOW-B02)** | To prevent unique constraint violations on re-creating soft-deleted entities, all business uniqueness constraints enforce `WHERE deleted_at IS NULL`. |
| **Accounting & Audit Immutability (INV-038, INV-070)** | PostgreSQL triggers prevent `UPDATE` or `DELETE` on financial ledger entries (`ledger_entries`, `posting_legs`) and audit logs (`audit_records`). |
| **Russian Real Estate Regulatory Alignment (RP-009, B12)** | Native schema support for cadastral numbers (16-18 chars), INN (10/12 digits), KPP (9 digits), OGRN (13/15 digits), SNILS, and Russian tax regimes, with explicit legal validation deferrals (L-001–L-007). |

---

## 3. Technology Stack & Database Engine Specification

- **Database Engine:** PostgreSQL 17.x (Minimum required: 17.0).
- **Driver / Client:** Python `asyncpg` (primary asynchronous driver) and SQLAlchemy 2.0+ Core/ORM in asyncio mode.
- **Connection Management:** External connection pooler (PgBouncer in transaction pooling mode) with application-level session context initialization (`SET LOCAL app.current_tenant_id = ...`).
- **Character Encoding & Collation:**
  - `ENCODING = 'UTF8'`
  - `LC_COLLATE = 'ru_RU.UTF-8'` (ensuring correct Russian alphabet collation, ё/е sorting, and case folding)
  - `LC_CTYPE = 'ru_RU.UTF-8'`
- **Mandatory Extensions:**
  - `pgcrypto` (or native PG17 cryptographic functions)
  - `pg_trgm` (trigram matching for fast Russian address, full name, and cadastral fuzzy search)
  - `btree_gist` (supporting exclusion constraints on temporal and range data)
  - `uuid-ossp` (fallback/utility, standard `gen_random_uuid()` is native in PG17)

---

## 4. Logical & Physical Database Topology

```
+----------------------------------------------------------------------------------------------------+
|                                    REALTOROS PostgreSQL 17 Cluster                                |
+----------------------------------------------------------------------------------------------------+
|                                                                                                    |
|  +---------------------------+  +--------------------------------+  +---------------------------+  |
|  |     Schema: "public"      |  |         Schema: "app"          |  |     Schema: "outbox"      |  |
|  |   (Platform / Identity)   |  |   (Tenant-Scoped Core Domains) |  |   (Reliable Messaging)    |  |
|  +---------------------------+  +--------------------------------+  +---------------------------+  |
|  | • users                   |  | • organizations, teams         |  | • outbox_events           |  |
|  | • user_credentials        |  | • memberships, invitations     |  |   (monthly partitioned)   |  |
|  | • user_sessions           |  | • clients, counterparties      |  | • outbox_dead_letter      |  |
|  | • user_recovery_tokens    |  | • relationships, interactions  |  +---------------------------+  |
|  | • tenants                 |  | • properties, listings         |                                 |
|  | • tenant_configurations   |  | • deals, deal_parties          |  +---------------------------+  |
|  | • system_settings         |  | • documents, document_versions |  |      Schema: "audit"      |  |
|  +---------------------------+  | • extracted_data_records       |  |    (Immutable Compliance) |  |
|                                 | • financial_intents            |  +---------------------------+  |
|                                 | • ledger_entries, posting_legs |  | • audit_records           |  |
|                                 | • tax_regimes, compliance      |  |   (quarterly partitioned) |  |
|                                 | • tasks, activities            |  +---------------------------+  |
|                                 | • ai_agents, ai_actions        |                                 |
|                                 | • knowledge_articles           |                                 |
|                                 | • integration_adapters         |                                 |
|                                 +--------------------------------+                                 |
+----------------------------------------------------------------------------------------------------+
```

---

## 5. Concurrency Model & Transaction Semantics

### 5.1 Default Transaction Isolation Level
All standard OLTP operations execute under `READ COMMITTED`. PostgreSQL's Multiversion Concurrency Control (MVCC) ensures non-blocking concurrent reads and writes.

### 5.2 Optimistic Concurrency Control (OCC)
All mutable aggregate root tables include a `version INT NOT NULL DEFAULT 1` column. State transitions and modifications execute with conditional updates:
```sql
UPDATE app.deals
SET deal_stage = :new_stage, version = version + 1, updated_at = clock_timestamp()
WHERE deal_id = :deal_id AND version = :current_version AND tenant_id = :tenant_id;
```
If 0 rows are affected, the application layer intercepts an optimistic lock failure (`ConcurrentModificationError`) and prompts a reload or retry.

### 5.3 Explicit Advisory Locking for Financial Postings
To guarantee strict chronological sequencing and balance verification across concurrent ledger entries within a single tenant (INV-034, INV-038), the posting engine acquires a transaction-scoped PostgreSQL advisory lock:
```sql
SELECT pg_advisory_xact_lock(hashtext('tenant_ledger:' || current_setting('app.current_tenant_id')));
```
This serializes posting operations per tenant without locking unrelated tenants or blocking read operations.

---

## 6. Security & Tenant Isolation Enforcement

Database multi-tenancy is enforced with PostgreSQL Row-Level Security using a **pair** of
policies per table (authoritative specification: **C04**):

1. Every transaction begins with a session prologue that binds context transaction-locally:
   ```sql
   SELECT app.bind_session(
       p_tenant_id => '018f23a1-4567-789a-bcde-f0123456789a',
       p_user_id   => '018f23a1-0000-7000-8000-000000000001',
       p_actor_type=> 'USER'
   );
   ```
   `bind_session` sets `app.current_tenant_id`, `app.current_user_id` and
   `app.current_actor_type` with `set_config(..., true)`, so they vanish at COMMIT.

2. Each table carries one **permissive** policy that grants access to the current tenant
   and one **restrictive** policy that narrows it:
   ```sql
   CREATE POLICY tenant_isolation_allow ON app.deals
       AS PERMISSIVE FOR ALL TO app_runtime, app_readonly_rep
       USING      (tenant_id = app.require_tenant_id())
       WITH CHECK (tenant_id = app.require_tenant_id());

   CREATE POLICY tenant_isolation_hard ON app.deals
       AS RESTRICTIVE FOR ALL TO app_runtime, app_readonly_rep
       USING      (tenant_id IS NOT NULL)
       WITH CHECK (tenant_id IS NOT NULL);
   ```
   Permissive policies are OR-ed to **grant**; restrictive policies are AND-ed to
   **narrow**. Zero permissive policies means default-deny — which is exactly why the
   pre-R1 single `AS RESTRICTIVE` policy returned no rows at all (finding PC-TS-01).

3. `app.require_tenant_id()` raises instead of returning NULL when context is missing, so
   an unbound session fails **loudly** (`42501`) rather than silently returning zero rows.

4. Tables enforce `tenant_id UUID NOT NULL` and `FORCE ROW LEVEL SECURITY`; no application
   role holds `BYPASSRLS`. The only cross-tenant reader is a `SECURITY DEFINER` outbox
   function granted to `outbox_publisher` (C04 §8, C08 §7).

5. `audit.audit_records` and `outbox.outbox_events` are **not** exceptions: both carry RLS
   and role-scoped policies (findings PC-TS-02, PC-TS-03).

## 7. Migration & Evolution Strategy

- **Baseline:** Canonical Migration 001 creates all schemas, types, tables, constraints, indexes, triggers, and RLS policies from scratch.
- **Tooling:** Alembic in greenfield state (`alembic revision --autogenerate -m "canonical_schema_001"`).
- **Immutability of Migrations:** In development, schema iterations refine Migration 001. Once released to production, migrations follow forward-only expand-contract patterns.

---

## 8. Principles Traceability Summary

- **RP-001 (Unified Platform):** Cohesive, single-database architecture supporting all agency and independent workflows.
- **RP-003 (Unified Data Model):** Standardized column naming, data types (UUID, TIMESTAMPTZ, NUMERIC, JSONB), and relational integrity.
- **RP-008 (Financial Accounting):** Double-entry bookkeeping schema with immutable trigger enforcement.
- **RP-009 (Russian Legal Alignment):** First-class columns for Russian fiscal, cadastral, and corporate identifiers.
- **RP-017 (Security and Tenant Isolation):** Kernel-level PostgreSQL RLS and strict role-based access.
- **RP-018 (Traceability):** Standardized audit columns (`created_at`, `created_by`, `updated_at`, `updated_by`, `version`, `deleted_at`) on all domain entities.

---

## R1 Changes

- **PC-TS-01/02/03/04**: §6 rewritten — permissive+restrictive policy pair, `bind_session`
  prologue, loud fail-closed helper, outbox/audit RLS, publisher role. The pre-R1 text
  showed the defective single restrictive policy as if it were correct.
- **PC-TH-11**: schema ownership is now stated in C02 §2.2 (24 of 27 aggregates in `app`;
  A-1/A-3 in `public`, A-27 in `audit`).
- Status line changed to reflect R1 state; **no approval implied**.
