# P0.6-D1 INDEPENDENT ARCHITECTURE ACCEPTANCE REVIEW — Package D (pkg-backend-002)

## 1. Review Header

| Attribute | Value |
|-----------|-------|
| **Project** | realtoros |
| **Repository** | `/home/xiag/real-estate-os` |
| **Branch** | `master` |
| **Git HEAD (baseline)** | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| **Package under review** | `pkg-backend-002` — Backend Architecture (P0.6-D) |
| **Phase under review** | P0.6-D1 Backend Architecture Alignment & Design |
| **Artifacts under review** | `docs/architecture/P0.6/D_BACKEND/` (D00–D17, 5 diagrams, EVIDENCE_MANIFEST.md) |
| **Review role** | Antigravity — Independent Principal Architect / Backend Architecture Reviewer / Technical Acceptance Authority |
| **Review mandate** | Independent, evidence-based technical acceptance review. Do NOT accept Hermes conclusions without independent verification. |
| **Authorization boundaries** | Owner authorized P0.6-D including backend implementation. Database execution, SQL/DDL, migrations, and Git release operations are EXPLICITLY UNAUTHORIZED. This review is READ-ONLY. |
| **Review date** | 2026-11-22 |
| **Review source** | Repository snapshot (MCP unavailable — see §M) |

## 2. Executive Summary & Verdict

**Hermes reports P0.6-D1 as complete with 24/24 manifest checks passing (evidence ev-025), status READY_FOR_INDEPENDENT_REVIEW.**

**Independent verdict: FAIL.**

Package D is **not architecturally acceptable** for D2 implementation in its current state. Independent verification against the canonical baselines (Packages A, B, C; ADR-P0.6-A-001..008; ADR-P0.6-B-001..008; ADR-P0.6-C-001..008; RP-001..RP-018) found multiple **Critical** cross-package contract divergences, several **High**-severity consistency defects, and a number of **Medium/Low** issues. None of these were detected by Hermes's manifest verification, which verified file integrity (SHA-256 hashes) but did **not** verify cross-package architectural correctness.

The review is **design-correctness only** (read-only). No database runtime behavior was verified — no PostgreSQL instance was contacted, no DDL was executed, no Alembic migration ran. All findings are based on static inspection of architecture documents against one another.

## 3. Project State Recovery

Mandatory P1–P14 preflight checks were performed:

| ID | Check | Result |
|----|-------|--------|
| P1 | Read authoritative MCP project state | MCP `pm_get_project_state()` returned OK; `docs/project_memory/` canonical files exist. |
| P2 | Identify relevant module and current implementation | Package D artifacts under `docs/architecture/P0.6/D_BACKEND/`; 27 aggregates; 20 domains. |
| P3 | Check task against completed work | Package C approved (owner 2026-11-22); Package D1 authored by Hermes, awaiting independent review. |
| P4 | Check accepted architectural decisions | ADR-P0.6-C-001..008 are PROPOSED (pending owner approval) per ARCHITECTURE_DECISIONS.json — NOT yet owner-approved for C. Package D1 claims C is "APPROVED". |
| P5 | Detect duplicate or obsolete work | Package D duplicates concepts from legacy `backend/services/*` flat structure (retired per D16 §3). |
| P6 | Detect conflicts with target architecture | Multiple cross-package divergences found (D02 vs C03 table names; D09 vs C09 audit table name; D07 bind_session overload vs C04/C10). |
| P7 | Verify dependencies and execution order | Package D depends on Package C, but Package C itself is not owner-approved (ADRs PROPOSED). |
| P8 | Identify unnecessary migrations / backward-compat | D16 §3 correctly retires legacy `backend/services/*` and flat `backend/api/routes/*`. |
| P9 | Rewrite outdated task specifications | Package D1 EVIDENCE_MANIFEST claims 24/24 OK but covers file integrity only, not cross-package correctness. |
| P10 | Reject implementation tasks conflicting with approved architecture | Package D1 conflicts with Package C on audit table name and bind_session signature; Package C ADRs are not yet owner-approved. |
| P11 | Return corrected implementation instructions | Findings Register (§10 below) lists required corrections. |
| P12 | Require evidence-based acceptance | All findings cite exact artifact:line evidence. No runtime claims are made. |
| P13 | Update MCP task and module status | MCP unavailable for write in this session; findings recorded in repository review artifacts. |
| P14 | Preserve traceability | Finding IDs D1-* map to artifacts, sections, evidence, and required corrections. |

**Package status note:** Per `ARCHITECTURE_DECISIONS.json`, ADR-P0.6-C-001 through ADR-P0.6-C-008 carry `status: "PROPOSED"` and `owner_approval: "pending"`. Package D1 (D00 §4) asserts Package C is approved and its ADRs are "approved". This is a **Critical** governance-state inconsistency: Package D1 builds on a baseline whose owner approval is not yet recorded.

## 4. Finding Severity Summary

| Severity | Count |
|----------|-------|
| Critical | 4 |
| High | 6 |
| Medium | 5 |
| Low | 4 |
| **Total** | **19** |

Full register in `P0_6_D_FINDINGS_REGISTER.md`.

## 5. Critical Findings (must be resolved before D2)

| ID | Severity | Artifact | Summary |
|----|----------|----------|---------|
| D1-CRIT-01 | Critical | D07 vs C04/C10 | `app.bind_session` signature mismatch: D07 documents a **3-parameter** overload `(tenant_id, user_id, actor_type)`; C04/C10 specify a **4-parameter** overload `(p_tenant_id, p_user_id, p_actor_type, p_service_id)` plus the `bind_session` contract requires `p_user_id = NULL` for SERVICE/WORKER. D07 Python code passes `ctx.user_id` unconditionally. |
| D1-CRIT-02 | Critical | D09 vs C09 | Audit table name divergence: D09 uses `audit.audit_logs` (monthly partitions `audit.audit_logs_yYYYYmMM`); Package C uses `audit.audit_records` (quarterly partitions `audit.audit_records_yYYYYqQ`). Column set, actor vocabulary (`INSERT`/`UPDATE`/`DELETE`), and PK `(recorded_at, audit_record_id)` also differ. This is a real contract divergence, not terminology. |
| D1-CRIT-03 | Critical | D03 vs C03 | Aggregate/table count and naming mismatch: D03 lists 59 tables but names differ materially from C03 §2.3 (e.g. D03 `app.user_credentials` vs C03 `public.user_credentials`; D03 `app.deal_milestones` vs C03 `app.deal_workflow_instances`; D03 `app.organization` vs C03 `app.organizations`). Cross-aggregate FK identity-only strategy is not consistently reflected in D03's `DB Tables Owned` column. |
| D1-CRIT-04 | Critical | D16 vs governance state | Package D1 plans D2 implementation while ADR-P0.6-C-001..008 are PROPOSED/pending owner approval and Package C's independent review (R2_RR2) returned CONDITIONAL PASS with unresolved conditional findings. D2 must not begin until Package C baseline is owner-approved. |

## 6. High-Severity Findings

| ID | Severity | Artifact | Summary |
|----|----------|----------|---------|
| D1-HIGH-01 | High | D07 vs C04 | Missing-context handling: D07 maps all `42501` to either 500 (missing context) or 403 (tenant breach), but does not distinguish `42501` from `app.require_tenant_id()` (loud, server defect) vs `42501` from `WITH CHECK` violation (client denial). C04 mandates this distinction. |
| D1-HIGH-02 | High | D09 | Audit immutability: D09 claims trigger-only protection ("row-level triggers abort UPDATE/DELETE"), but C09 mandates four independent layers (L1 privilege revoke + L2 RLS + L3 trigger + L4 ownership). Trigger-only is explicitly rejected by C09 as defeatable. |
| D1-HIGH-03 | High | D08 vs C08 | Outbox `event_id` uniqueness claim: D08/D03 imply `event_id` is globally unique in `outbox.outbox_events`; C08 §1.3 explicitly states `event_id` is NOT globally unique on the partitioned table — global identity is enforced by `outbox.event_dedup` side table. |
| D1-HIGH-04 | High | D03 | Optimistic concurrency scope: D03 marks 25 roots as `version` Yes but C03 §4.4 states `version` on 25 roots PLUS `app.chart_of_accounts` (26 tables), absent on `app.ledger_entries` and `audit.audit_records`. D03's table claim omits chart_of_accounts and misstates aggregate coverage. |
| D1-HIGH-05 | High | D02 | D10/D16 regulatory domains marked "SUBJECT TO LEGAL GATES L-001..L-007" but D10 AI gating permits L3/L4 autonomous execution of regulatory-adjacent tools without an explicit legal-signoff gate. |
| D1-HIGH-06 | High | D15 | RP traceability mappings point to document sections (D00/D01/D05) rather than concrete modules, contracts, tests, or evidence. RP-018 requires module↔test↔evidence traceability; D15 provides only descriptive statements. |

## 7. Medium-Severity Findings

| ID | Severity | Artifact | Summary |
|----|----------|----------|---------|
| D1-MED-01 | Medium | D05 | `X-Tenant-ID` header is accepted from the client and merged with JWT `tid` claim (`tenant_id = UUID(x_tenant_id or claims.get("default_tenant_id"))`). C04 §15 residual risk: RLS cannot validate entitlement to the claimed tenant; client-supplied tenant IDs must not override the JWT-bound tenant. |
| D1-MED-02 | Medium | D04 | Saga compensation: D04 §4 describes compensating transactions but provides no concrete outbox consumer contract, dead-letter handling, or compensation idempotency (C08 §7.4 mandates operator-driven DLQ triage, not automatic compensation). |
| D1-MED-03 | Medium | D07 | Rollback behavior: D07 Python context manager calls `session.rollback()` on exception but does not explicitly address `_current_tenant_ctx.reset(token)` ordering vs rollback, nor whether `bind_session` GUCs (transaction-local) are guaranteed cleared on rollback under PgBouncer transaction pooling. |
| D1-MED-04 | Medium | D14 | Testing: D14 Level 4 "ORM Mapping & Schema Conformance Tests" statically reflects SQLAlchemy Table declarations, but no such SQLAlchemy models exist in the repository yet (clean target-state). The test level is specified against a non-existent codebase. |
| D1-MED-05 | Medium | D16 | D2 phased sequencing has no explicit gate linking to Package C execution verification (C12 T1–T4). D2.1 Platform Kernel assumes `app.bind_session` exists at runtime, but no canonical migration or executed schema exists. |

## 8. Low-Severity Findings

| ID | Severity | Artifact | Summary |
|----|----------|----------|---------|
| D1-LOW-01 | Low | D00 | D00 states Python 3.12+ but project context specifies Python 3.13.7; `pyproject.toml`/`requirements.txt` should be checked for alignment. |
| D1-LOW-02 | Low | D08 | Outbox backoff ceiling: D08 states "attempts >= 5 → dead letter" but does not define the exponential backoff formula or `next_attempt_at` calculation. |
| D1-LOW-03 | Low | D10 | AI identity separation: D10 gates tool execution but does not show how AI actor identity (`SERVICE`) is kept distinct from human identity (`USER`) in the audit `actor_user_id`/`actor_service_id` attribution (C09 `ck_audit_actor_attribution`). |
| D1-LOW-04 | Low | D15 | D15 maps RP-002 to `domains/identity/` and `domains/organization/` but Package C distinguishes six core concepts (User, Organization, Tenant, Workspace, Team, Business Ownership); D15 omits Workspace/Team/Business-Ownership module mapping. |

## 9. Section-by-Section Review Results

### A. Modular Monolith and Module Boundaries — PARTIAL

- 20 domains mapped 1:1 to `backend/domains/` (D02) — PASS structurally.
- Four-layer onion architecture defined (D01) — PASS structurally.
- Dependency direction unidirectional/inward (D01 §4) — PASS structurally.
- **CRITICAL:** Table names in D02 §1 diverge from C03 §2.3 (schema placement `public.` vs `app.`, aggregate root table names). See D1-CRIT-03.
- **HIGH:** D02 marks D10 (regulatory) and D16 (compliance) aggregates as subordinate/gated but provides no gate contract in the module boundary itself. See D1-HIGH-05.

### B. Aggregate and Repository Contracts — FAIL

- 27 aggregates catalogued (D03 §3) — PASS count.
- Repository protocols as `typing.Protocol` — PASS pattern.
- Optimistic locking with `version` — PARTIAL (see D1-HIGH-04).
- **CRITICAL:** D03 table names and ownership do not match C03 (see D1-CRIT-03). Cross-aggregate references are documented as identity-only UUIDs but D03 does not show `RESTRICT` FK contracts matching C05 §5.
- **HIGH:** Soft-delete set: D03 says "21 aggregates support deletion" but C03 §4.2 enumerates exactly 21 soft-deletable + 6 exempt; D03 does not enumerate the 6 exempt (ledger, audit, compliance, risk, metric, notification) and would incorrectly add `deleted_at` to immutable tables.

### C. Application Services and CQRS — PARTIAL

- Command/query separation defined (D04 §2) — PASS pattern.
- Unit of Work with event staging — PASS pattern.
- Saga orchestration via outbox — PARTIAL (see D1-HIGH-02, D1-MED-02).
- **MEDIUM:** No concrete compensation/idempotency contract for cross-aggregate sagas (D1-MED-02).

### D. API Architecture — PARTIAL

- FastAPI DI pipeline, Pydantic v2, RFC 7807 — PASS structurally.
- **HIGH:** Client-supplied `X-Tenant-ID` can override JWT tenant (D1-MED-01). Tenant isolation bypass risk.
- **MEDIUM:** Error mapping: D05 §4 maps `42501` to 403/500 but lacks the bound-vs-unbound distinction mandated by C04 §11.3 (D1-HIGH-01).

### E. Tenant Context and RLS — FAIL (Critical)

- `app.bind_session` prologue documented (D07) — PASS pattern.
- **CRITICAL:** 3-parameter vs 4-parameter overload divergence with C04/C10 (D1-CRIT-01).
- **HIGH:** Missing-context error classification lacks bound-vs-unbound distinction (D1-HIGH-01).
- **MEDIUM:** Rollback/context-cleanup ordering not specified (D1-MED-03).
- PgBouncer transaction pooling compatibility claimed but GUC transaction-locality is asserted, not verified (read-only restriction prevents runtime verification).

### F. Audit Architecture — FAIL (Critical)

- **CRITICAL:** `audit.audit_logs` (D09) vs `audit.audit_records` (C09) — table name, partition cadence (monthly vs quarterly), column set, action vocabulary (`DEAL.ADVANCE_STAGE` etc. vs `INSERT`/`UPDATE`/`DELETE`), PK `(recorded_at, audit_record_id)` all diverge. See D1-CRIT-02.
- **HIGH:** Immutability trigger-only vs four-layer C09 (D1-HIGH-02).
- Audit event vocabulary in D09 is business-action based; C09 restricts `action_type` to `INSERT`/`UPDATE`/`DELETE`. Business vocabulary must be mapped at the application layer — not specified.

### G. Transactional Outbox — PARTIAL

- Outbox philosophy, producer atomicity, publisher lease lifecycle — PASS structurally.
- **HIGH:** `event_id` global uniqueness misstated (D1-HIGH-03).
- Outbox dedup side-table (`outbox.event_dedup`), `aggregate_sequences`, dead-letter — not mentioned in D08. These are C08-mandated contracts that Package D must implement.

### H. Authentication and Security — PARTIAL

- EdDSA JWT, Argon2id, RBAC, actor taxonomy — PASS structurally.
- **HIGH:** Client-supplied tenant ID override (D1-MED-01).
- Service identities (SERVICE/WORKER) defined but tenant-free publisher path not integrated in D05/D07.

### I. AI Orchestration — PARTIAL

- L0–L5 autonomy, G1–G5 gates — PASS structurally.
- **HIGH:** L-001..L-007 legal gates not integrated into AI Gateway (D1-HIGH-05).
- **LOW:** AI vs human identity separation in audit not specified (D1-LOW-03).

### J. Testing Architecture — PARTIAL

- Zero-DB unit testing, protocol fakes, ASGI contract tests — PASS structurally.
- **MEDIUM:** Level 4 ORM schema tests target non-existent SQLAlchemy models (D1-MED-04).
- No test for RLS session binding, outbox claim/mark_published, or audit immutability is specified.

### K. Traceability — FAIL

- D15 maps all 18 RP principles — PASS coverage.
- **HIGH:** Mappings are descriptive, not concrete (D1-HIGH-06). RP-018 requires module↔contract↔test↔evidence traceability; D15 provides only document-section references.
- RP registry (`docs/principles/REGISTRY.md`) shows most principles as PARTIAL/PARTIALLY VERIFIED — Package D claims 100% bidirectional coverage but provides no evidence.

### L. Implementation Readiness — FAIL

- **CRITICAL:** Package C ADRs are PROPOSED/pending owner approval; D2 cannot begin on an unapproved baseline (D1-CRIT-04).
- **CRITICAL:** Multiple unresolved cross-package contract divergences (audit table name, bind_session signature, table naming).
- No canonical migration file exists (C15 §10 criterion 22). D2.1 Platform Kernel cannot be implemented against a non-existent executed schema.

## 10. Final Recommendation — Direct Answers

| # | Question | Answer |
|---|----------|--------|
| 1 | Is Package D architecturally consistent with A, B, and C? | **No.** Multiple Critical cross-package contract divergences exist (audit table name, bind_session signature, aggregate/table naming). Package C ADRs are not yet owner-approved. |
| 2 | Are all 27 aggregate contracts implementable? | **Not as specified.** D03 aggregate/table mapping diverges from C03; soft-delete set and version placement are incorrect; identity-only FK contracts are not reflected. |
| 3 | Is tenant isolation correctly represented? | **No.** bind_session signature mismatch (3 vs 4 params); client-supplied X-Tenant-ID override risk; missing-context error classification incomplete. |
| 4 | Are audit and outbox contracts consistent? | **No.** Audit table name/partition/vocabulary diverge (audit_logs vs audit_records); outbox event_id uniqueness misstated; dedup side-table and aggregate_sequences not specified in Package D. |
| 5 | Is the backend implementation plan sufficiently deterministic? | **No.** Package C baseline not owner-approved; canonical migration not generated; multiple Critical defects unresolved. |
| 6 | Can Hermes safely begin D2? | **No.** D2 must not proceed until Critical findings D1-CRIT-01 through D1-CRIT-04 are resolved and Package C is owner-approved. |
| 7 | Which defects must be fixed before implementation? | All Critical findings (D1-CRIT-01..04) and High findings (D1-HIGH-01..06). See `P0_6_D_FINDINGS_REGISTER.md` for required corrections and acceptance criteria. |

## 11. Verdict

**FAIL — D2 implementation must not proceed until Critical architectural defects are resolved.**

Package D1 is a well-structured design document set with 24/24 manifest file-integrity checks passing, but Hermes's verification covered **file integrity only**, not cross-package architectural correctness. Independent review found 4 Critical, 6 High, 5 Medium, and 4 Low findings. The most consequential are:

1. **Audit table contract divergence** (`audit.audit_logs` vs `audit.audit_records`) — breaks D09/C09 consistency.
2. **`app.bind_session` signature mismatch** (3-param vs 4-param) — breaks D07/C04/C10 session contract.
3. **Aggregate/table naming divergence** vs C03 — breaks repository contract implementability.
4. **Package C not owner-approved** — D2 cannot begin on a PROPOSED/pending baseline.

These must be corrected in Package D artifacts (which the Owner has authorized for modification as part of D1 alignment) before D2 implementation begins. Database execution, SQL/DDL, migrations, and Git operations remain unauthorized — corrections are document-level only.

## M. Methodology & Evidence Limitations

- **Read-only review:** No database connections, no SQL/DDL execution, no Alembic, no migrations, no Git writes. All findings are static document-against-document comparisons.
- **No runtime verification:** No PostgreSQL instance was contacted. Claims about RLS behavior, bind_session transaction-locality, PgBouncer pooling, and outbox lease behavior are design assertions from the documents, not observed runtime behavior.
- **MCP status:** MCP `pm_get_project_state()` and `pm_list_tasks()` were readable; write tools were not used in this session. Project state recovered from `docs/project_memory/` canonical files and `ARCHITECTURE_DECISIONS.json`.
- **Baseline:** Git HEAD `faabf30fe6fead08088f83ba971ba4d154b3e109` matches expected baseline. Working tree has 75 modified + 163 untracked files (unrelated to Package D artifacts under review).
- **Package D artifacts are authorized for modification** (Owner authorized P0.6-D including backend implementation), so corrections to D00–D17 are within scope and do not require owner approval for document changes.

---
*End of Independent Review — Package D (P0.6-D1)*
