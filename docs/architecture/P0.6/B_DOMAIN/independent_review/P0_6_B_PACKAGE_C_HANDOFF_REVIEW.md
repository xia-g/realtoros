# REALTOROS — P0.6-B PACKAGE C HANDOFF REVIEW
## Database Architecture Acceptance Gate & Implementability Evaluation

**Author:** Antigravity — Independent Principal Architect / Technical Acceptance Authority  
**Repository:** `/home/xiag/real-estate-os`  
**Package:** `pkg-domain-001` (`P0.6-B Domain Architecture Alignment & Consolidation`)  
**Artifact Evaluated:** [B15_PACKAGE_C_HANDOFF.md](file:///home/xiag/real-estate-os/docs/architecture/P0.6/B_DOMAIN/B15_PACKAGE_C_HANDOFF.md)  
**Date:** 2026-11-22  
**Handoff Readiness Verdict:** **PASS (READY FOR PACKAGE C DATABASE ARCHITECTURE)**

---

## 1. Executive Summary

Package B artifact [B15_PACKAGE_C_HANDOFF.md](file:///home/xiag/real-estate-os/docs/architecture/P0.6/B_DOMAIN/B15_PACKAGE_C_HANDOFF.md) serves as the formal architectural contract between the domain model (Package B) and the upcoming database architecture (Package C).

Antigravity evaluated B15 to determine whether Package C can design the canonical PostgreSQL schema, constraints, migrations, and row-level security (RLS) policies without having to invent missing business rules, guess entity ownership, or resolve ambiguous consistency boundaries.

The evaluation confirms that **B15 is complete, technically implementable, and fully sufficient** to serve as the authoritative input for Package C. Specific technical recommendations (F-MED-B01, F-MED-B02, F-LOW-B02) have been established to guide Package C implementation.

---

## 2. Detailed Technical Handoff Assessment

### 2.1 Entity Identity & Primary Keys
- **Domain Specification:** All 27 aggregates use standard UUID primary keys (AS-006, AS-B-001).
- **Package C Mandate:** PostgreSQL `uuid` data type (native `gen_random_uuid()` default) for all primary and foreign key columns. Zero auto-incrementing serial integers for domain identity.
- **Handoff Verdict:** **PASS (UNAMBIGUOUS)**.

### 2.2 Table-per-Aggregate & Persistence Boundaries
- **Domain Specification:** 27 aggregate roots map to primary tables. Owned child entities within an aggregate map to dependent child tables with foreign keys cascading within the aggregate consistency boundary.
- **Cross-Aggregate References:** Strictly identity-based foreign keys. No cross-aggregate object navigation or distributed transactions.
- **Package C Mandate:**
  - `A-1 User` → `users` (schema `public`), `user_credentials`, `user_sessions`, `user_mfa`
  - `A-2 Organization` → `organizations`, `teams`, `memberships`, `delegations`
  - `A-7 Property` → `properties`, `property_attributes`, `property_addresses`
  - `A-8 Deal` → `deals`, `deal_parties`, `deal_milestones`
  - `A-9 Document` → `documents`, `document_versions`
  - `A-10 ExtractedData` → `extracted_documents`, `extracted_fields`
  - `A-12 LedgerEntry` → `ledger_entries`, `posting_legs`
- **Handoff Verdict:** **PASS (UNAMBIGUOUS)**.

### 2.3 Multi-Tenancy Keys & Row-Level Security (RLS)
- **Domain Specification:** Every tenant-scoped entity (26 of 27 aggregates) MUST have a non-null `tenant_id`. Global identities (`User`) reside in `public`. Personal Tenants ensure independent realtors possess valid `tenant_id`s.
- **Package C Mandate:**
  1. Single PostgreSQL database schema with column-level tenant scoping (`tenant_id UUID NOT NULL`).
  2. Enable PostgreSQL Row-Level Security on all tenant-scoped tables:
     ```sql
     ALTER TABLE deals ENABLE ROW LEVEL SECURITY;
     CREATE POLICY tenant_isolation_policy ON deals
         FOR ALL
         USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
     ```
  3. Bypass policy reserved strictly for platform superuser and audited maintenance jobs.
- **Handoff Verdict:** **PASS (UNAMBIGUOUS)**.

### 2.4 Referential & Unique Constraints (Derived from Invariants)
- **Cadastral Uniqueness (INV-017):** Uniqueness of cadastral numbers across Russian real estate assets.
- **Soft Delete Indexing Guidance (Finding F-LOW-B02):**
  - Because 25 aggregates implement soft deletion (`deleted_at`), standard SQL `UNIQUE` constraints would prevent re-registering an asset if an archived record exists.
  - **Mandate for Package C:** All domain uniqueness constraints must be implemented as partial unique indexes:
    ```sql
    CREATE UNIQUE INDEX uq_properties_cadastral 
        ON properties(cadastral_number) 
        WHERE deleted_at IS NULL;
    
    CREATE UNIQUE INDEX uq_organizations_inn 
        ON organizations(inn) 
        WHERE deleted_at IS NULL;
    
    CREATE UNIQUE INDEX uq_users_email 
        ON users(email) 
        WHERE deleted_at IS NULL;
    ```
- **Handoff Verdict:** **PASS WITH GUIDANCE**.

### 2.5 Outbox Table & Event Persistence (ADR-P0.6-B-004)
- **Domain Specification:** Outbox pattern is a mandatory architectural constraint to prevent dual-write inconsistencies between database state and published events.
- **Topology Guidance (Finding F-MED-B02):**
  - Package B leaves open whether outbox tables should be per-domain or shared.
  - **Recommendation for Package C:** Implement a single centralized `outbox_events` table partitioned by `occurred_at` or `tenant_id`:
    ```sql
    CREATE TABLE outbox_events (
        event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        aggregate_type VARCHAR(64) NOT NULL,
        aggregate_id UUID NOT NULL,
        event_type VARCHAR(128) NOT NULL,
        event_payload JSONB NOT NULL,
        event_version INT NOT NULL DEFAULT 1,
        tenant_id UUID NOT NULL,
        occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
        published_at TIMESTAMPTZ,
        retry_count INT NOT NULL DEFAULT 0,
        status VARCHAR(32) NOT NULL DEFAULT 'PENDING'
    );
    CREATE INDEX idx_outbox_pending ON outbox_events(status, occurred_at) WHERE published_at IS NULL;
    ```
- **Handoff Verdict:** **PASS WITH GUIDANCE**.

### 2.6 Extracted Data Storage Strategy (Finding F-MED-B01)
- **Domain Specification:** Aggregate A-10 (`ExtractedData`) captures OCR results from diverse Russian contracts and registry forms (ДКП, ДДУ, выписки ЕГРН).
- **Package C Guidance:** Document intelligence produces variable key-value pairs depending on document classification.
- **Recommendation for Package C:** Adopt a hybrid storage schema:
  - Strongly typed relational columns for canonical identifiers required for querying and joining (e.g. `cadastral_number`, `transaction_price`, `seller_inn`, `buyer_inn`, `notary_registration_number`).
  - Validated `JSONB` column (`raw_extraction_payload`) for exhaustive, variable document fields and OCR word bounding boxes.
- **Handoff Verdict:** **PASS WITH GUIDANCE**.

### 2.7 Ledger Immutability & Double-Entry Accounting (RP-008, INV-038)
- **Domain Specification:** `LedgerEntry` (A-12) is append-only and strictly immutable. Corrections require offsetting debit/credit legs.
- **Package C Mandate:**
  1. Trigger-enforced immutability:
     ```sql
     CREATE OR REPLACE FUNCTION prevent_ledger_modification() 
     RETURNS TRIGGER AS $$
     BEGIN
         RAISE EXCEPTION 'Ledger entries are strictly immutable. Updates and deletes are prohibited.';
     END;
     $$ LANGUAGE plpgsql;
     
     CREATE TRIGGER trg_ledger_immutable
         BEFORE UPDATE OR DELETE ON ledger_entries
         FOR EACH ROW EXECUTE FUNCTION prevent_ledger_modification();
     ```
  2. Transactional balance verification: Trigger or constraint ensuring sum of debit legs equals sum of credit legs within an entry.
- **Handoff Verdict:** **PASS (UNAMBIGUOUS)**.

---

## 3. Decisions Package C Must Resolve vs Must NOT Guess

To maintain strict architectural boundaries between Package B (Domain) and Package C (Database), the following responsibilities are delineated:

### Decisions Package C MUST Resolve:
1. **Physical Indexing Strategy:** Index selection (B-Tree, GIN on JSONB, BRIN on audit/ledger logs).
2. **Postgres Connection Pooling & Session Scoping:** Mechanism for setting `app.current_tenant_id` per request within SQLAlchemy / asyncpg connection pools.
3. **Partitioning Scheme:** Time-based range partitioning for high-volume append-only tables (`audit_records`, `outbox_events`).
4. **Canonical Migration 001:** Construction of the clean target schema from scratch, replacing the historical migration chain (001–068) in accordance with ADR-P0.6-A-004.

### Decisions Package C Must NOT Guess (Already Authoritatively Decided by Package B):
1. **Do NOT Invent New Entities:** Stick strictly to the 27 aggregates in B04.
2. **Do NOT Conflate Core Concepts:** Keep Users, Organizations, Tenants, Workspaces, Teams, and Ownership distinct.
3. **Do NOT Make Tenant Keys Nullable:** Every business table must have `tenant_id NOT NULL`.
4. **Do NOT Allow Multi-Aggregate Distributed DB Transactions:** Cross-aggregate communication must use the outbox table.
5. **Do NOT Enforce Hard Legal Semantics on L-001–L-007:** Store Russian regulatory fields, but do not encode contested legal assumptions as immutable check constraints until legal validation is delivered.

---

## 4. Conclusion

Package B artifact B15 satisfies all criteria for a successful architectural handoff. Package C has clear, comprehensive, and unambiguous specifications to commence database blueprint and canonical schema design.

**Handoff Acceptance Verdict:** **PASS**.