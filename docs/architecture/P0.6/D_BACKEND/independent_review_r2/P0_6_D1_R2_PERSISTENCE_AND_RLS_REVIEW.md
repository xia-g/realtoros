# P0.6-D1-R2 PERSISTENCE AND RLS REVIEW
## Second Independent Acceptance Review of Persistence Contracts, Tenancy Isolation & Concurrency

**Role:** Antigravity — Independent Principal Architect / Technical Acceptance Authority  
**Repository:** `/home/xiag/real-estate-os` | **Branch:** `master`  
**Baseline Git HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Package:** `pkg-backend-002` (Backend Architecture P0.6-D)  
**Task ID:** `p0-6-d1-r2`  
**Date:** 2026-11-22

---

## 1. Scope of Review

This review independently verifies the persistence layer contracts, PostgreSQL Row-Level Security (RLS) integration, session context propagation, and concurrency controls across:
- [D02_DOMAIN_MODULE_MAPPING.md](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D02_DOMAIN_MODULE_MAPPING.md)
- [D03_AGGREGATE_AND_REPOSITORY_CONTRACTS.md](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D03_AGGREGATE_AND_REPOSITORY_CONTRACTS.md)
- [D07_TENANT_CONTEXT_AND_RLS_LIFECYCLE.md](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D07_TENANT_CONTEXT_AND_RLS_LIFECYCLE.md)
- [P0_6_D1_R1_DATABASE_CONTRACT_RECONCILIATION.md](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/remediation_r1/P0_6_D1_R1_DATABASE_CONTRACT_RECONCILIATION.md)
- [P0_6_D1_R1_TENANT_AND_AUDIT_CONTRACT_RECONCILIATION.md](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/remediation_r1/P0_6_D1_R1_TENANT_AND_AUDIT_CONTRACT_RECONCILIATION.md)

Relevant findings evaluated: `D1-CRIT-01`, `D1-CRIT-03`, `D1-HIGH-01`, `D1-HIGH-04`, `D1-MED-03`.

---

## 2. Row-Level Security & Session Lifecycle (`D1-CRIT-01`, `D1-HIGH-01`, `D1-MED-03`)

### 2.1 The PostgreSQL Session Prologue
Package C establishes single-schema multi-tenancy enforced by PostgreSQL RLS. Every database transaction initiated by an application request must invoke `app.bind_session` as its very first statement.

In [D07 §1.1](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D07_TENANT_CONTEXT_AND_RLS_LIFECYCLE.md#L18-L36), Package D correctly documents both overloads:
1. **Primary 4-arg:** `app.bind_session(p_tenant_id, p_user_id, p_actor_type, p_service_id)`
2. **Convenience 3-arg:** `app.bind_session(p_tenant_id, p_user_id, p_actor_type DEFAULT 'USER')`

The calling conventions match the four sanctioned patterns:
- Human web session: passes `(tenant_id, user_id, 'USER', NULL)`
- Automated AI / worker session: passes `(tenant_id, NULL, 'SERVICE', service_id)`
- OCR background worker: passes `(tenant_id, NULL, 'WORKER', service_id)`
- Human convenience: passes `(tenant_id, user_id, 'USER')`

### 2.2 PgBouncer Clean Checkout & ContextVar Lifecycle
Under transaction pooling, PostgreSQL connection settings must not leak across pooled sessions.
- In `app.bind_session`, `set_config(..., is_local => true)` ensures all GUCs (`app.current_tenant_id`, `app.current_user_id`, `app.current_actor_type`, `app.current_service_id`) are **transaction-local**.
- In [D07 §1.3](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D07_TENANT_CONTEXT_AND_RLS_LIFECYCLE.md#L49-L55), the **Clean Checkout Guarantee** is formally documented: upon `COMMIT` or `ROLLBACK`, the GUCs are automatically discarded, guaranteeing that newly checked-out connections have completely empty tenant state.
- In [D07 §2](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D07_TENANT_CONTEXT_AND_RLS_LIFECYCLE.md#L102-L140), `TenantSessionManager` enforces the strict cleanup sequence:
  1. `token = _current_tenant_ctx.set(ctx)`
  2. `async with session.begin():`
  3. `await session.execute(SELECT app.bind_session(...))`
  4. `yield session`
  5. `except Exception: await session.rollback(); raise`
  6. `finally: _current_tenant_ctx.reset(token)`
  This guarantees that ContextVar reset occurs strictly after connection release/rollback, preventing stale context from polluting subsequent async tasks.

### 2.3 Deterministic SQLSTATE 42501 Error Classification (`D1-HIGH-01`)
In [D07 §3](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D07_TENANT_CONTEXT_AND_RLS_LIFECYCLE.md#L145-L213), the middleware inspects SQLSTATE `42501` errors and classifies them into two non-overlapping categories:
1. **Missing Session Context (`app.require_tenant_id()` raised 42501):**
   - Class: Critical server-side defect (query executed without prologue).
   - Action: Logged as `CRITICAL` with correlation ID; never retried; mapped to **HTTP 500 Internal Server Error**.
2. **Cross-Tenant Mutation / Privilege Revocation (`WITH CHECK` or table privilege failure):**
   - Class: Client authorization denial.
   - Action: Logged as `WARNING`; mapped to **HTTP 403 Forbidden**.
   - Security Invariant: The response body uses RFC 7807 problem details and strictly omits internal table names, column names, or tenant IDs.

**Status:** `D1-HIGH-01` and `D1-MED-03` are **VERIFIED RESOLVED**.

---

## 3. Database Persistence Mapping & Table Architecture (`D1-CRIT-03`, `D1-HIGH-04`)

### 3.1 59 Aggregate-Owned Tables Set Conformance
In [D03 §3](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D03_AGGREGATE_AND_REPOSITORY_CONTRACTS.md#L76-L105), all 27 domain aggregates are cataloged with their owned tables.
Every table matches the exact schema-qualified name from [C03 §2.3](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C03_AGGREGATE_PERSISTENCE_MAPPING.md).

Key corrections confirmed:
1. `public.users`, `public.user_credentials`, `public.user_sessions`, `public.user_mfa_devices`, `public.user_recovery_tokens` reside in `public` (Global Identity plane).
2. `public.tenants`, `public.tenant_configurations` reside in `public` (Tenancy catalog).
3. `app.deal_workflow_instances` (1:1 state holder for Deal workflow progression).
4. `app.client_preferences` (CRM preferences).
5. `app.deal_parties` (Deal participants).
6. `app.workspaces`, `app.business_ownership`, `app.teams` (Organization sub-entities).
7. `audit.audit_records` (Partitioned compliance log).

### 3.2 Optimistic Concurrency Control (VC-1)
Per [C03 §4.4 (VC-1)](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C03_AGGREGATE_PERSISTENCE_MAPPING.md), optimistic concurrency is implemented via an integer `version` column incremented on every update.
We independently audited [D03 §1.1 line 22 and §3 table](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D03_AGGREGATE_AND_REPOSITORY_CONTRACTS.md#L76-L105):
- Present on **25 aggregate roots**.
- Present on **`app.chart_of_accounts`** (reference table).
- Total versioned tables: **exactly 26**.
- Explicitly absent on immutable append-only tables: `app.ledger_entries`, `app.posting_legs`, `audit.audit_records`, `app.compliance_check_results`, `app.risk_scores`.

**Status:** `D1-CRIT-03` and `D1-HIGH-04` are **VERIFIED RESOLVED**.

---

## 4. Observations & Non-Blocking Notes

### 4.1 Observation R2-NEW-02: Auxiliary Deliverable Row Count
In the auxiliary document [P0_6_D1_R1_DATABASE_CONTRACT_RECONCILIATION.md §2](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/remediation_r1/P0_6_D1_R1_DATABASE_CONTRACT_RECONCILIATION.md#L43-L103), the markdown table lists 54 numbered rows instead of 59.
Forensic diff revealed that 5 child tables were accidentally omitted from this summary markdown table:
- `public.tenant_configurations`
- `app.client_qualification_history`
- `app.deal_workflow_instances`
- `app.automation_execution_logs`
- `app.compliance_check_results`

**Independent Finding:**
This is an omission in an *auxiliary narrative document*. In the primary specification artifact ([D03 §3](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D03_AGGREGATE_AND_REPOSITORY_CONTRACTS.md#L76-L105)), **all 59 tables are 100% present and accurately mapped**. Therefore, this does not represent an architectural defect in the system design.

---

## 5. Verdict

| Area | Status | Notes |
|---|---|---|
| `app.bind_session` Signatures & Overloads | **PASS** | 4-arg and 3-arg contracts aligned with C04/C10 |
| Actor Attribution & `ck_audit_actor_attribution` | **PASS** | Strict USER vs SERVICE/WORKER mapping |
| Clean Connection Checkout Guarantee | **PASS** | Transaction-local GUCs discarded on commit/rollback |
| SQLSTATE 42501 Error Classification | **PASS** | 500 for missing context vs 403 for tenant breach |
| 59-Table Persistence Mapping | **PASS** | 100% set equality between D03 and C03 §2.3 |
| Concurrency Control (VC-1) | **PASS** | Exactly 26 tables versioned; immutable tables excluded |

**Overall Persistence & RLS Verdict:** **PASS**.
