# C02 — Schema and Namespace Strategy

**Package:** P0.6-C — Database Architecture  
**Artifact:** C02  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — READY FOR INDEPENDENT REVIEW  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x

---

## 1. Purpose & Namespace Architecture

This document defines the physical organization of namespaces (schemas), extensions, collation rules, table naming standards, and data partitioning conventions across the REALTOROS PostgreSQL 17 database cluster.

The goal is to maintain clean separation of concerns:
1. **Global Identity & Platform Boundaries** (`public` schema)
2. **Tenant-Scoped Core Business Domains** (`app` schema)
3. **Reliable Asynchronous Event Infrastructure** (`outbox` schema)
4. **Immutable Security & Audit Trails** (`audit` schema)

---

## 2. Namespace (Schema) Catalog

```
+----------------------------------------------------------------------------------------------------+
|                                    Database: realtoros                                             |
+-------------------+--------------------+------------------------+----------------------------------+
| Schema Name       | Tenancy Scope      | Primary Purpose        | RLS Enabled?                     |
+-------------------+--------------------+------------------------+----------------------------------+
| public            | Global (Platform)  | Identity, Tenants,     | NO (Membership/Context scoped)   |
|                   |                    | System Configuration   |                                  |
| app               | Tenant-Scoped      | Core Real Estate       | YES (MANDATORY on ALL tables)    |
|                   |                    | Business Domains       |                                  |
| outbox            | Tenant-Isolated    | Transactional Outbox   | YES (Scoped per tenant)          |
|                   | Partitioned        | Event Publishing       |                                  |
| audit             | Tenant-Isolated    | Immutable Compliance   | YES (Auditor/Platform bypass)    |
|                   | Partitioned        | & Activity Logs        |                                  |
+-------------------+--------------------+------------------------+----------------------------------+
```

### 2.1 The `public` Schema: Global Platform & Identity
The `public` schema contains entities that exist independently of individual tenant boundaries or define tenant lifecycles:
- `users`: Global platform-level identity (RP-001, B04 A-1). A single user may belong to multiple organizations or operate as an independent professional.
- `user_credentials`: Secure password hashes (Argon2id), salt, and credential rotation state.
- `user_sessions`: Active user sessions and token identifiers.
- `user_mfa_devices`: Registered multi-factor authentication tokens (TOTP, WebAuthn).
- `user_recovery_tokens`: Time-limited account recovery tokens.
- `tenants`: Primary tenant registry (A-3). Maps 1:1 to agencies or independent realtor workspaces.
- `tenant_configurations`: Platform-level tenant flags, subscription tiers, and feature switches.
- `system_settings`: Global platform operational parameters and maintenance flags.

### 2.2 The `app` Schema: Core Business Domains
The `app` schema hosts **24 of the 27** domain aggregates — the tenant-isolated ones. The
three exceptions are deliberate and authoritative:

| Aggregate | Schema | Reason |
|---|---|---|
| A-1 User | `public` | Identity is platform-global; a user exists independently of any tenant (INV-001) and may belong to many (INV-008). |
| A-3 Tenant | `public` | It is the isolation root itself; a tenant cannot be scoped by a tenant. |
| A-27 AuditRecord | `audit` | Append-only evidence plane, partitioned and separately privileged. |

Rule (normative): a table is in `app` **iff** it is tenant-scoped business state owned by
an aggregate A-2…A-26. Anything platform-global goes to `public`, anything evidentiary
goes to `audit`, anything messaging goes to `outbox`. Every table in this schema:
- Includes `tenant_id UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT`.
- Has Row-Level Security enabled (`ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`).
- Follows aggregate root and child entity persistence boundaries defined in C03.

### 2.3 The `outbox` Schema: Asynchronous Messaging & Event Reliability
Dedicated namespace for the transactional outbox pattern (F-MED-B02, ADR-P0.6-B-004):
- `outbox.outbox_events`: Partitioned parent table for all emitted domain events. Written in the same transaction as domain entity state changes.
- `outbox.outbox_dead_letter`: Storage for events that failed publication beyond max retries for administrator triage.

### 2.4 The `audit` Schema: Immutable Compliance Trail
Dedicated namespace for immutable historical auditing (INV-070, RP-018):
- `audit.audit_records`: Partitioned parent table capturing user actions, administrative interventions, security posture changes, and AI actions.
- Enforces strict trigger-based immutability (prohibiting updates and deletes).

---

## 3. PostgreSQL Extensions and Database Settings

### 3.1 Extension Catalog
```sql
-- Core cryptographic primitives (PG17 includes native gen_random_uuid)
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- Trigram matching for fuzzy searching Russian addresses, names, and cadastral numbers
CREATE EXTENSION IF NOT EXISTS "pg_trgm";

-- B-tree GIST extension for exclusion constraints (e.g., non-overlapping intervals)
CREATE EXTENSION IF NOT EXISTS "btree_gist";

-- UUID generation functions (compatible with standard UUIDv4 / UUIDv7)
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
```

### 3.2 Locale, Character Set & Search Path
```sql
ALTER DATABASE realtoros SET client_encoding = 'UTF8';
ALTER DATABASE realtoros SET default_transaction_isolation = 'read committed';
ALTER DATABASE realtoros SET timezone = 'UTC';
ALTER DATABASE realtoros SET search_path = app, public, outbox, audit;
```
*Note on Collation:* The database cluster is initialized with `ru_RU.UTF-8` for `LC_COLLATE` and `LC_CTYPE`. This guarantees correct lexical sorting for Cyrillic strings, including proper handling of Russian letters `Ё/ё` and `Е/е`.

---

## 4. Naming Conventions & Column Standardization

To maintain architectural uniformity across all bounded contexts (RP-003, RP-018), the following rules apply:

| Element | Convention | Example |
|---------|------------|---------|
| **Schema Name** | Lowercase singular | `public`, `app`, `outbox`, `audit` |
| **Table Name** | Lowercase plural snake_case | `deals`, `deal_parties`, `documents` |
| **Primary Key** | Singular table name + `_id` | `deal_id`, `property_id`, `user_id` |
| **Tenant Key** | Strictly `tenant_id` | `tenant_id UUID NOT NULL` |
| **Foreign Key** | Referenced table singular + `_id` | `organization_id`, `property_id` |
| **Timestamps** | Snake_case with past participle | `created_at`, `updated_at`, `deleted_at`, `published_at` |
| **User Attribution** | Snake_case with past participle | `created_by`, `updated_by` |
| **Concurrency Version**| Integer version counter | `version INT NOT NULL DEFAULT 1` |
| **Boolean Flags** | Prefix `is_` or `has_` | `is_active`, `is_verified`, `has_encumbrance` |
| **Enums / Types** | Snake_case custom type or check constraint | `deal_stage_enum`, `document_lifecycle_state` |
| **Monetary Columns** | Explicit currency and numeric scale | `amount NUMERIC(15, 2)`, `currency VARCHAR(3)` |

### 4.1 Standard Audit & Lifecycle Mixin

The mixin is **not** universal. It is applied to the 21 soft-deletable aggregates and
withheld from the 6 immutable or append-only ones, because soft delete is an `UPDATE`
and would be rejected by those tables' immutability triggers (finding PC-TH-05).

| Group | Aggregates | `deleted_at` | `version` |
|---|---|---|---|
| Full mixin (21) | A-1, A-2, A-3, A-4, A-5, A-6, A-7, A-8, A-9, A-10, A-11, A-13, A-16, A-17, A-18, A-19, A-20, A-21, A-24, A-25, A-26 | yes | yes |
| Immutable / append-only (6) | A-12 ledger, A-14 compliance results, A-15 risk scores, A-22 metrics, A-23 notifications, A-27 audit | **no** | yes except A-12 and A-27 (immutable rows cannot be version-bumped) |

For the 21, every tenant-scoped entity in schema `app` incorporates these columns:
```sql
id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
tenant_id UUID NOT NULL REFERENCES public.tenants(tenant_id),
version INT NOT NULL DEFAULT 1,
created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
created_by UUID REFERENCES public.users(user_id),
updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
updated_by UUID REFERENCES public.users(user_id),
deleted_at TIMESTAMPTZ NULL
```

---

## 5. Partitioning Strategy

High-volume tables are declaratively partitioned using PostgreSQL 17 native range partitioning:

### 5.1 `outbox.outbox_events` (Range Partitioned by Month)
- **Partition Key:** `occurred_at TIMESTAMPTZ`
- **Cadence:** Monthly partitions (e.g., `outbox_events_y2026m11`, `outbox_events_y2026m12`).
- **Retention:** Events processed and published older than 30 days are pruned via partition dropping (`DROP TABLE outbox.outbox_events_...`) or archived to cold storage without locking the live table.

### 5.2 `audit.audit_records` (Range Partitioned by Quarter)
- **Partition Key:** `recorded_at TIMESTAMPTZ`
- **Cadence:** Quarterly partitions (e.g., `audit_records_y2026q4`).
- **Retention:** **configurable policy parameter, not a statutory claim.** The statutory period is unresolved (L-006: 3 vs 5 vs 75 years), so no figure is asserted here. Partitions are detached and compressed into immutable archive tablespaces when the operator-configured retention window elapses; the window is a deployment setting and must not be hard-coded in DDL.

---

## 6. Connection Pooling & Session Initialization

PgBouncer is configured in **transaction pooling mode** (`pool_mode = transaction`).
Because transaction pooling does not maintain session state across transactions, the application layer (via SQLAlchemy / asyncpg event hooks) executes a session setup query at the start of every transaction:
```sql
BEGIN;
SELECT set_config('app.current_tenant_id', :tenant_id, true);
-- All business operations execute here under active RLS
COMMIT;
```
The third parameter `true` scopes the configuration setting strictly to the current transaction (`SET LOCAL`), guaranteeing that no tenant identity leaks into subsequent transactions re-using the pooled physical connection.
