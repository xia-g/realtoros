# REALTOROS — P0.6-D2 Findings Register

**Task:** `p0-6-d2-ar1`  
**Package:** `pkg-backend-002`  
**Date:** 2026-11-23  
**Role:** Antigravity — Independent Acceptance Authority

---

## 1. FINDINGS CLASSIFICATION SCALE

| Severity | Definition |
|----------|------------|
| CRITICAL | Defect that invalidates a significant architectural or security guarantee; production readiness blocked |
| HIGH | Defect that significantly impairs a functional or security requirement; must be corrected before production |
| MEDIUM | Defect that partially impairs functionality or represents a production risk; should be corrected |
| LOW | Minor issue, cosmetic, or best-practice deviation |

**Note:** Lack of live database execution is explicitly outside P0.6-D2 scope ("Database execution (SQL/DDL/migrations) is strictly excluded"). These are reported as unverified capabilities and readiness limitations, NOT defects.

---

## 2. FINDINGS REGISTER

| ID | Severity | File:Line | Observed Behavior | Expected Architectural Contract | Technical Impact | Verification Evidence | Required Correction | Acceptance Criteria |
|----|----------|-----------|-------------------|-------------------------------|-------------------|----------------------|---------------------|---------------------|
| P0.6-D2-F01 | HIGH | backend/platform/session/lifecycle.py:46 | `app.bind_session` SQL commented out; tenant context never sent to PostgreSQL | Four-parameter `bind_session` (tenant_id, user_id, actor_type, service_id) must execute on every session | Tenant context not propagated to PostgreSQL; RLS policies cannot function; cross-tenant isolation not enforced at DB | lifecycle.py:46 shows `# await session.execute(...)` commented out | Uncomment and implement `bind_session` execution | `bind_session` called on every session; tenant context reaches PostgreSQL |
| P0.6-D2-F02 | HIGH | backend/domains/*/models.py (all 27) | Repository protocols have only InMemory implementations; no PostgreSQL adapters | PostgreSQL repository adapters required for production persistence | Zero production data persistence; all data lost on restart | backend/domains/shared/repository.py:27-70 (InMemory only); no SQLAlchemy models | Implement SQLAlchemy async repository adapters | Each aggregate has a PostgreSQL-backed repository implementing the protocol |
| P0.6-D2-F03 | HIGH | backend/platform/database/uow.py:28-81 | InMemoryUnitOfWork only; no async session/transaction | Real UnitOfWork with PostgreSQL async session and transaction | No atomic database transactions; outbox atomicity not guaranteed | uow.py:28-81 (InMemory only) | Implement async SQLAlchemy UnitOfWork | UoW wraps aggregate save + outbox insert in one DB transaction |
| P0.6-D2-F04 | HIGH | docs/project_memory/PROJECT_STATE.json | Package C ADRs all PROPOSED; package_approved: false; package_d_ready: false | Package C must be owner-approved before Package D implementation | Governance violation: D implemented without C authorization | PROJECT_STATE.json pkg-database-002 section | Owner decision on Package C ADRs (ADR-P0.6-C-001 through ADR-P0.6-C-008) | All 8 ADRs approved; package_d_ready: true |
| P0.6-D2-F05 | MEDIUM | backend/platform/auth/token.py:11 | Hardcoded dev JWT secret `realtoros-dev-insecure-secret-key-change-in-production` | Production key management via environment variable or KMS | Secret exposure risk; token forgery possible if secret leaked | token.py:11 | Replace with env-provided key | JWT secret loaded from environment, not hardcoded |
| P0.6-D2-F06 | MEDIUM | backend/platform/auth/secrets.py:14 | Hardcoded mock KEK `realtoros-master-kek-32-bytes-long!` | Real envelope encryption with KMS-managed KEK | Integration credentials weakly protected | secrets.py:14 | Implement real KEK integration | KEK sourced from KMS/env, not hardcoded |
| P0.6-D2-F07 | MEDIUM | backend/platform/auth/rbac.py | RBACEvaluator defined but not called from any route | Scope-based authorization enforced on mutating routes | Routes authenticate but do not check scopes; over-privileged access possible | rbac.py:7-23 defined; router.py:69-164 no RBAC calls | Wire RBACEvaluator into route dependencies | Each route checks required scopes via RBACEvaluator |
| P0.6-D2-F08 | MEDIUM | backend/platform/audit/recorder.py:13-16 | Four-layer immutability documented but not enforced at DB | Layers 1-4: privilege revocation, RLS FORCE, BEFORE trigger 42501, schema ownership | Audit records mutable at direct database level | recorder.py:13-16 (documentation only); no DB objects | Implement C09 Layers 1-4 in PostgreSQL | Direct DB UPDATE/DELETE on audit.audit_records rejected |
| P0.6-D2-F09 | MEDIUM | backend/platform/outbox/producer.py:18-44 | event_dedup and aggregate_sequences are in-memory set/dict | PostgreSQL outbox tables with dedup PK and sequence | Outbox dedup not persistent across restarts; sequence gaps possible | producer.py:18-44 | Implement outbox tables (outbox_events, event_dedup, aggregate_sequences) | Dedup and sequences persist in PostgreSQL |
| P0.6-D2-F10 | MEDIUM | backend/platform/database/uow.py | No real DB transaction wraps aggregate save + outbox insert | Atomic UoW with PostgreSQL transaction | Outbox atomicity not guaranteed; events can be lost or duplicated | uow.py:49-68 (in-memory only) | Implement async SQLAlchemy UoW with transaction | Commit atomically persists aggregate + outbox events |
| P0.6-D2-F11 | LOW | backend/app/main.py:37 | `allow_origins=["*"]`, `allow_credentials=True` | Restrict CORS origins in production | Overly permissive CORS | main.py:37-41 | Restrict CORS origins for production | Specific origins, not wildcard |
| P0.6-D2-F12 | LOW | backend/platform/session/lifecycle.py:61-72 | SQLSTATE 42501 classification is client-side only | PostgreSQL RLS must actually raise 42501 | Classification logic unverified without actual DB errors | lifecycle.py:61-72 | Implement RLS + bind_session (Phase E) | PostgreSQL raises 42501 on missing tenant context / cross-tenant access |

---

## 3. INFRASTRUCTURE CAPABILITIES INTENTIONALLY DEFERRED (NOT DEFECTS)

The following are **not defects** — they are explicitly outside P0.6-D2 scope:

| Capability | Scope Exclusion | Status |
|------------|----------------|--------|
| PostgreSQL connection | "Database execution (SQL/DDL/migrations) is strictly excluded" | NOT EXECUTED (by design) |
| DDL / migrations | Same | NOT EXECUTED (by design) |
| Database bootstrap | Same | NOT EXECUTED (by design) |
| RLS enforcement at DB level | Same | UNVERIFIED |
| Audit triggers at DB level | Same | UNVERIFIED |
| Outbox tables at DB level | Same | UNVERIFIED |

These are reported as **unverified capabilities and readiness limitations**, not defects, per the task instructions.

---

## 4. FINDINGS SUMMARY

| Severity | Count |
|----------|-------|
| CRITICAL | 0 |
| HIGH | 4 (F01-F04) |
| MEDIUM | 7 (F05-F11) |
| LOW | 1 (F12) |

**No CRITICAL findings.** 4 HIGH findings, all bounded and correctable in Phase P0.6-E.

---

## 5. ACCEPTANCE CRITERIA FOR FINDINGS RESOLUTION

- F01: `bind_session` executes on every session; tenant context reaches PostgreSQL
- F02: Each of 27 aggregates has a PostgreSQL-backed repository
- F03: UoW wraps aggregate save + outbox in one DB transaction
- F04: All 8 Package C ADRs owner-approved; package_d_ready: true
- F05-F12: Corrected per Required Correction column
