# REALTOROS — P0.6-C-R2 INDEPENDENT ARCHITECTURE REVIEW
## Slice R2-A: Tenancy, Row-Level Security & Audit Architecture Review

**Role:** Antigravity — Independent Principal Architect / Database Architect / Security Architect  
**Package:** `pkg-database-002` (P0.6-C Database Architecture)  
**Task ID:** `p0-6-c-r2`  
**Review Target:** Documents C02, C04, C09, C10, C11, C13 (ADR-001, ADR-002, ADR-005)  
**Baseline Git HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Review Date:** 2026-11-22  
**Review Verdict:** **CONDITIONAL PASS**

---

### 1. Executive Summary & Review Scope

Slice R2-A evaluates the security architecture of the proposed database layer, focusing on:
1. Multi-tenant isolation primitives (Personal vs Organization workspaces, tenant classification, 1:1 constraints).
2. Row-Level Security (RLS) enforcement mechanisms, fail-closed policy design, and bypass prevention.
3. Runtime session context propagation (`app.bind_session`, `app.current_user_id`, `app.current_tenant_id`).
4. Immutability, attribution, and integrity of the audit logging subsystem (`audit.audit_records`).
5. Role-Based Access Control (RBAC) and least-privilege boundary definition.

The evaluation inspected both the normative design specifications (C04, C09, C11) and the canonical bootstrap initialization script (C10).

---

### 2. Detailed Technical Evaluation

#### 2.1 Multi-Tenant Isolation Primitives
- **Tenant Typology:** In C02 §2.1 and C04 §2, tenants are strictly partitioned into three types via `CHECK (tenant_type IN ('ORGANIZATION', 'INDIVIDUAL', 'PLATFORM'))`:
  - `ORGANIZATION`: Real estate agencies and brokerages.
  - `INDIVIDUAL`: Independent realtors operating with personal workspace isolation.
  - `PLATFORM`: Internal system maintenance and shared operational capabilities.
- **1:1 Enforceability:** C10 §5.1 and §5.2 enforce 1:1 user-to-personal-tenant and 1:1 organization-to-org-tenant relationships using unique partial indexes:
  - `idx_uq_tenant_user_personal` on `public.tenants(owner_user_id) WHERE tenant_type = 'INDIVIDUAL'`
  - `idx_uq_tenant_org` on `public.tenants(organization_id) WHERE tenant_type = 'ORGANIZATION'`
  - Single platform tenant enforced via unique partial index `idx_uq_tenant_platform` on `(tenant_type) WHERE tenant_type = 'PLATFORM'`.
- **Verdict on Tenancy Primitives:** **PASS**. The design completely resolves finding `PC-TS-09` and satisfies RP-002 and RP-017.

#### 2.2 Row-Level Security (RLS) Dual-Policy Architecture
- **Fail-Closed Mechanism:** R1 remediation introduced the dual-policy model to eliminate the PostgreSQL bypass bug where an unbound session evaluates `NULL = NULL` to `NULL` (treated as FALSE, but vulnerable if expressions evaluate to TRUE or if single permissive policy with `tenant_id = nullif(...)` is misconfigured).
- **Dual Policy Definition:**
  1. `tenant_isolation_allow` (AS PERMISSIVE): `tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::uuid`
  2. `tenant_isolation_hard` (AS RESTRICTIVE): `current_setting('app.current_tenant_id', true) IS NOT NULL AND current_setting('app.current_tenant_id', true) <> '' AND tenant_id = current_setting('app.current_tenant_id', true)::uuid`
- **Application Scope:** C10 applies this dual-policy pair to all tenant-scoped tables across the `app` schema and the `outbox.outbox_events` table. `FORCE ROW LEVEL SECURITY` is applied to every table to ensure even table owners cannot accidentally bypass RLS during maintenance queries.
- **Verdict on Dual-Policy Architecture:** **PASS**. Resolves `PC-TS-01` and `PC-TS-02`.

#### 2.3 Session Context Binding & Actor Attribution
- **Context Variables:** Session state relies on two session-level GUC variables:
  - `app.current_tenant_id` (mandatory UUID string)
  - `app.current_user_id` (UUID string representing acting user; required for all user-initiated transactions)
  - `app.current_actor_type` (`USER`, `SERVICE`, `SYSTEM`)
- **Design Specification (C04 §7.1, C09 §4.1):** `app.bind_session(p_tenant_id uuid, p_user_id uuid, p_actor_type text)` sets these variables using `set_config(..., false)` (transaction/session scope).
- **Audit Actor Attribution:** C09 defines constraint `ck_audit_actor_attribution` requiring that whenever `actor_type = 'USER'`, `actor_user_id` is NOT NULL; when `actor_type = 'SERVICE'`, `actor_service_id` is NOT NULL.
- **Findings & Divergence (R2-NEW-02 & R2-NEW-03):**
  - While C04 specifies `app.bind_session()`, **C10 completely omits the DDL for `app.bind_session()`**.
  - While C09 specifies columns `actor_type`, `actor_service_id`, and constraints `ck_audit_actor_attribution`, **C10's DDL for `audit.audit_records` only defines legacy columns** (`user_id`, `service_name`) and omits `actor_type`, `actor_service_id`, and the integrity constraints.
  - Furthermore, C09 specifies `action_type IN ('INSERT', 'UPDATE', 'DELETE')`, whereas C10's trigger writes `'RECORD_CREATED'`, `'RECORD_UPDATED'`, `'RECORD_DELETED'`. If C09's CHECK constraint were present, C10's trigger would fail at runtime.
- **Verdict on Session Context & Audit Schema:** **FAIL (Requires Remediation)**. Classified as documentation drift between C09 and C10.

#### 2.4 Least Privilege & BYPASSRLS Role Privilege Contradiction
- **Normative Security Architecture (C04 §8, C11 §3.1, R1 Report §4.1):**
  - Explicitly asserts that **no application or worker role shall hold `BYPASSRLS`**.
  - Specifically addresses cross-tenant outbox publishing by defining a dedicated role `outbox_publisher` with `NOBYPASSRLS` and NO table access, mediating queue reads strictly via a `SECURITY DEFINER` function `outbox.claim_batch()` owned by `outbox_definer` (`NOLOGIN NOINHERIT`).
- **Bootstrap Implementation Divergence (C10 §3 & §8):**
  - In C10, `outbox_definer` is **never created**.
  - In C10, `outbox.claim_batch()` is **never created**.
  - Instead, C10 line 475 explicitly executes:
    ```sql
    CREATE ROLE outbox_publisher WITH LOGIN ... BYPASSRLS CONNECTION LIMIT 20;
    GRANT SELECT, UPDATE ON ALL TABLES IN SCHEMA outbox TO outbox_publisher;
    ```
  - This is a direct architectural contradiction between the security design documents (C04, C11) and the bootstrap script (C10). C10 implements the exact insecure shortcut that R1 claimed was removed!
- **Verdict on Least Privilege Boundaries:** **FAIL (Requires Remediation)**. Classified as `R2-NEW-01`.

---

### 3. Summary of Findings in Slice R2-A

| Finding ID | Severity | Description | Status |
|---|---|---|---|
| **R2-NEW-01** | High | C10 grants `BYPASSRLS` to `outbox_publisher` and omits `outbox_definer` & `outbox.claim_batch()`, directly contradicting C04 §8, C11 §3.1, and R1 report. | OPEN |
| **R2-NEW-02** | High | Schema and vocabulary mismatch between C09 and C10 for `audit.audit_records` (actor columns missing, action types `'INSERT'` vs `'RECORD_CREATED'`). | OPEN |
| **R2-NEW-03a**| Medium | `app.bind_session()` function specified in C04 §7 is missing from canonical bootstrap C10. | OPEN |

---

### 4. Slice Verdict & Recommendations

**Verdict: CONDITIONAL PASS**

The architectural design in C02, C04, and C09 is technically sound, robust, and correctly addresses all previous R1 findings (PC-TS-01 through PC-TS-10). However, the canonical bootstrap initialization script in C10 failed to incorporate these exact design specifications:
1. `outbox_publisher` must have `BYPASSRLS` revoked in C10, and `outbox_definer` + `outbox.claim_batch()` must be implemented.
2. The DDL for `audit.audit_records` and `app.fn_audit_entity_changes()` in C10 must be updated to match the C09 specification.
3. `app.bind_session()` must be added to C10 §6.

These defects do not invalidate the architecture, but must be reconciled in C10 before migration authoring begins in Package D.
