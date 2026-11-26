# P0.6-D FINDINGS REGISTER — Package D (pkg-backend-002)

## 1. Review Header

| Attribute | Value |
|-----------|-------|
| **Review** | Independent Architecture Acceptance Review — P0.6-D1 |
| **Package** | `pkg-backend-002` — Backend Architecture |
| **Baseline Git Commit** | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| **Review date** | 2026-11-22 |
| **Method** | Read-only static document-against-document comparison; no database/runtime verification |
| **Total findings** | 19 (4 Critical, 6 High, 5 Medium, 4 Low) |

## 2. Severity Definitions

| Severity | Meaning |
|----------|---------|
| **Critical** | Architectural defect that prevents D2 implementation. Cross-package contract divergence or governance-state blocker. Must be resolved before any implementation in the affected layer. |
| **High** | Design defect that risks runtime correctness, security, or consistency. Must be resolved before D2 implementation in the affected layer. |
| **Medium** | Design gap or inconsistency that weakens verifiability or maintainability. Should be resolved before D2; may be deferred with documented risk acceptance. |
| **Low** | Cosmetic or minor clarification. Resolve during D2 implementation. |

## 3. Complete Findings Register

### Critical (4) — D2 must not proceed until resolved

| Finding ID | Severity | Artifact:Section | Evidence | Architectural Impact | Required Correction | Acceptance Criteria |
|------------|----------|------------------|----------|----------------------|---------------------|---------------------|
| D1-CRIT-01 | Critical | D07 §1.1, §2 vs C04 §3.3, C10 | D07 documents 3-param `bind_session(tenant, user, actor_type)`; Python passes `ctx.user_id` unconditionally. C04/C10 specify 4-param `bind_session(tenant, user, actor_type, service_id)`; `user_id=NULL` for SERVICE/WORKER; `ck_audit_actor_attribution` violated if user_id set for non-USER. | D07 Python code cannot call the real `bind_session`; SERVICE/WORKER actors violate audit attribution; session contract broken. | Update D07 to 4-param overload; update Python `TenantSessionManager` to map actor_type→(user_id,service_id); document all four R2-RR2 calling conventions. | D07 signature matches C04/C10; Python caller respects actor_type mapping; all four calling conventions documented. |
| D1-CRIT-02 | Critical | D09 §1–4 vs C09 §1–4 | D09: `audit.audit_logs`, monthly partitions, `log_id` PK, business-action vocabulary, trigger-only immutability, single `actor_id`. C09: `audit.audit_records`, quarterly partitions, `(recorded_at, audit_record_id)` composite PK, `actor_user_id`/`actor_service_id`, `ck_audit_actor_attribution`, `ck_audit_action_type` (INSERT/UPDATE/DELETE), four-layer immutability. | D09 cannot be implemented against C09; audit table, PK, partitions, attribution, vocabulary, and immutability all diverge. Real contract divergence, not terminology. | Reconcile D09 to C09: table `audit.audit_records`, composite PK, quarterly partitions, attribution constraint, action vocabulary mapping to INSERT/UPDATE/DELETE, four-layer immutability. | D09 table/PK/partitions/actor/vocabulary/immutability match C09 exactly; line-by-line reconciliation documented. |
| D1-CRIT-03 | Critical | D02 §1, D03 §3 vs C03 §2.2–2.3 | D02/D03 name tables: `app.users` (C03: `public.users`), `app.user_credentials` (C03: `public.user_credentials`), `app.tenants` (C03: `public.tenants`), `app.deal_milestones` (C03: `app.deal_workflow_instances`), `app.client_profiles` (C03: `app.client_preferences`), `app.deal_participants` (C03: `app.deal_parties`), `app.roles`/`app.user_role_assignments` (not in C03). | Repository contracts reference non-existent tables; schema placement wrong; cannot map to C03's 59 aggregate-owned tables. | Regenerate D02 §1 and D03 §3 from C03 §2.3 (59-table ownership index); match schema qualification and table names exactly. | Every table in D02/D03 appears exactly once in C03 §2.3 with identical schema.table name; all 59 tables accounted for. |
| D1-CRIT-04 | Critical | D16 vs ARCHITECTURE_DECISIONS.json | D16 plans D2 implementation. ARCHITECTURE_DECISIONS.json: ADR-P0.6-C-001..008 are `status: PROPOSED`, `owner_approval: pending`. Package C independent review (R2_RR2) returned CONDITIONAL PASS with unresolved conditional findings (R2-NEW-01). | D2 cannot begin on a Package C baseline that is not owner-approved. | Defer D2 until Package C ADRs are owner-approved and conditional findings resolved. | Package C ADRs owner-approved; conditional Package C findings resolved; D1-CRIT-04 cleared by owner. |

### High (6)

| Finding ID | Severity | Artifact:Section | Evidence | Architectural Impact | Required Correction | Acceptance Criteria |
|------------|----------|------------------|----------|----------------------|---------------------|---------------------|
| D1-HIGH-01 | High | D07 §3.1 vs C04 §11.3, C15 §5.2 | D07 maps all `42501` to 500 (missing context) or 403 (tenant breach) without distinguishing the `42501` origin. C04: missing-context `42501` from `require_tenant_id()` = server defect (500 + incident log, never retry); `WITH CHECK` violation on bound session = client denial (403). | Cannot distinguish a critical server defect (missing bind_session prologue) from a normal tenant-isolation denial; incident response degraded. | Update D07 §3.1 middleware mapping: missing-context 42501 → 500 + correlation ID + incident log, never retry; bound-session WITH CHECK 42501 → 403. | Middleware distinguishes the two 42501 origins; missing context logged as server defect; bound-session breach returns 403. |
| D1-HIGH-02 | High | D09 §1 vs C09 §2 | D09: trigger-only immutability ("row-level triggers abort UPDATE/DELETE"). C09: trigger-only explicitly rejected as defeatable; four layers L1 (privilege revoke) + L2 (RLS FORCE) + L3 (trigger) + L4 (ownership). | Audit immutability is weaker than specified; trigger can be disabled/bypassed; C09 INV-070 not realized. | Update D09 to specify four-layer immutability matching C09 §2; document each layer and its failure mode. | D09 immutability = four layers L1–L4 matching C09; each layer's failure mode documented. |
| D1-HIGH-03 | High | D08 §2, D03 vs C08 §1.3, §2.2–2.3 | D08/D03 imply `event_id` globally unique in `outbox.outbox_events`. C08 §1.3: `event_id` NOT globally unique on partitioned table; PK is `(occurred_at, event_id)`; global identity via `outbox.event_dedup` side table; `aggregate_sequences` for ordering. | Producer cannot enforce global event identity; duplicate events possible; per-aggregate ordering authority missing. | Add `outbox.event_dedup` and `outbox.aggregate_sequences` to D08; document dedup gate and sequence allocation per C08 §5. | D08 documents event_dedup (global event_id uniqueness) and aggregate_sequences (per-aggregate ordering); producer atomicity includes dedup + sequence. |
| D1-HIGH-04 | High | D03 §3 vs C03 §4.4 | D03 marks 25 roots as versioned; omits `app.chart_of_accounts`. C03 §4.4 VC-1: version on 25 roots PLUS `app.chart_of_accounts` (26 tables); absent on `app.ledger_entries`, `app.posting_legs`, `audit.audit_records`. | Repository implementations miss optimistic locking on chart_of_accounts; concurrency contract mismatch with C03. | Reconcile D03 §3 optimistic-lock column to C03 §4.4: 26 versioned tables (25 roots + chart_of_accounts); 3 unversioned immutable. | D03 version table matches C03 §4.4 exactly; chart_of_accounts included; ledger/posting/audit excluded. |
| D1-HIGH-05 | High | D02 §2.10/§2.16, D10 §2–4 vs C14, ADR-P0.6-C-008 | D02 marks D10/D16 "SUBJECT TO LEGAL GATES L-001..L-007. Autonomous execution strictly prohibited." D10 AI Gateway has no legal-signoff gate blocking L3/L4 execution of regulatory/compliance tools. C14: L-001..L-007 closed, no autonomous D10/D16 action until legal sign-off. | AI agents could autonomously execute regulatory/compliance-gated operations without legal sign-off; violates ADR-P0.6-C-008. | Add legal-signoff precondition to AI Gateway for D10/D16 tools; L-001..L-007 gate blocks autonomous execution until legal sign-off recorded. | AI Gateway checks legal sign-off before regulatory/compliance tool execution; sign-off recorded in audit. |
| D1-HIGH-06 | High | D15 §1 vs REGISTRY.md, RP-018 | D15 maps principles to document sections/ADRs only, not concrete modules/contracts/tests/evidence. Claims 100% bidirectional coverage but REGISTRY.md shows principles PARTIAL/PARTIALLY VERIFIED. | RP-018 traceability not demonstrated; auditor cannot follow principle→module→test→evidence. | Rework D15 mappings to reference concrete module paths, contracts, test files, and evidence IDs; align coverage claims with REGISTRY.md. | Every RP principle maps to concrete modules, contracts, tests, evidence; traceability bidirectional and verifiable. |

### Medium (5)

| Finding ID | Severity | Artifact:Section | Evidence | Architectural Impact | Required Correction | Acceptance Criteria |
|------------|----------|------------------|----------|----------------------|---------------------|---------------------|
| D1-MED-01 | Medium | D05 §2.1 vs C04 §15 assumption 2 | `tenant_id = UUID(x_tenant_id or claims.get("default_tenant_id"))` — client header overrides JWT `tid`. C04: RLS cannot validate entitlement to claimed tenant; authorization is middleware work. | Client can bind any tenant; no membership authorization check before bind_session; tenant-isolation bypass at application boundary. | Derive tenant_id solely from JWT claims; remove X-Tenant-ID override; add membership authorization check before bind_session. | tenant_id from JWT only; no client header override; membership check precedes bind_session; cross-tenant attempt → 403. |
| D1-MED-02 | Medium | D04 §4 vs C08 §7, §11, C15 §7 | D04 describes compensating transactions but no consumer dedup store, ordering on aggregate_seq, dead-letter handling, or operator-driven DLQ triage. C08: consumer dedup on event_id in same transaction as state change; order on aggregate_seq; DLQ triage is operator action. | Cross-aggregate sagas lack idempotency/ordering guarantees; at-least-once delivery not closed at consumer. | Specify consumer dedup store, aggregate_seq ordering, DLQ triage contract per C08 §7/C15 §7. | Consumer dedup on event_id; ordering on aggregate_seq; DLQ triage operator-driven; replay contract defined. |
| D1-MED-03 | Medium | D07 §2 vs C04 §3.1, C15 §5.1 | D07 `TenantSessionManager` resets context in `finally` and rolls back on exception, but no reset-vs-rollback ordering, no explicit transaction-local GUC guarantee, no pool-checkout clean-context statement. | Context cleanup ordering may emit wrong tenant_id in error logs; potential context leakage across pooled connections if reset skipped. | Document context-reset ordering (after rollback, before session close); state GUCs transaction-local, cleared at COMMIT/ROLLBACK; pool checkout starts with no tenant context. | Reset ordering documented; transaction-locality stated; clean-checkout guarantee stated. |
| D1-MED-04 | Medium | D14 §2.4 vs ADR-P0.6-D-003, D16 §3 | Level 4 ORM schema tests reflect SQLAlchemy Table declarations, but no models exist yet (clean target-state; models created in D2 under `domains/*/infrastructure/models.py`). | Level 4 tests cannot run; no ORM-to-C03 conformance verification before D2 models written. | Reframe Level 4 as D2 gating activity, or specify static C03 DDL parser test not requiring SQLAlchemy models. | Level 4 test target defined; can run without PostgreSQL; runs after D2 models exist or against C03 DDL text. |
| D1-MED-05 | Medium | D14 (all levels) vs C12 §3–§8, C15 §10 criterion 17 | No test for RLS session binding, 42501 mapping, outbox claim/mark_published, audit immutability, idempotency middleware. C12 T1–T5 are Package D's inherited acceptance tests but not referenced. | Security-critical behaviors (tenancy, outbox, audit, idempotency) have no test coverage specified. | Add test levels for RLS binding, 42501 mapping, outbox publisher permissions, audit immutability, idempotency; reference C12 T1–T5. | Test strategy covers tenancy, authorization, outbox, audit, idempotency; C12 T1–T5 referenced/mirrored. |

### Low (4)

| Finding ID | Severity | Artifact:Section | Evidence | Architectural Impact | Required Correction | Acceptance Criteria |
|------------|----------|------------------|----------|----------------------|---------------------|---------------------|
| D1-LOW-01 | Low | D00 §1 vs project context | D00 states Python 3.12+; project context specifies Python 3.13.7; `pyproject.toml`/`requirements.txt` alignment unchecked. | Minor version mismatch between architecture doc and environment. | Align D00 Python version with project (3.13.7); verify `pyproject.toml`/`requirements.txt`. | D00 Python version matches project environment; manifest aligned. |
| D1-LOW-02 | Low | D08 §3 vs C08 §6.5 | D08: "attempts >= 5 → dead letter" but no backoff formula or `next_attempt_at` calculation. C08: exponential backoff, attempts counts failed attempts only. | Backoff behavior undefined; retry timing unspecified. | Define exponential backoff formula and `next_attempt_at` calculation per C08 §6.5. | Backoff formula documented; attempts semantics (failure counter) clarified. |
| D1-LOW-03 | Low | D10 §5 vs C09 §4.1 ck_audit_actor_attribution | D10 `AIGateway.execute_tool` logs gating but doesn't show AI vs human identity separation in audit attribution (actor_user_id vs actor_service_id). | AI actions could be misattributed to human users or fail attribution CHECK. | Specify AI binds with actor_type='SERVICE', user_id=NULL, service_id=<agent_session_id>; human with actor_type='USER'. | AI vs human identity separation documented; ck_audit_actor_attribution respected for both. |
| D1-LOW-04 | Low | D15 RP-002 row vs C03 §2.5 | D15 maps RP-002 to identity/organization only; omits Workspace/Team/Business Ownership modules. C03 §2.5: six distinct core concepts with physical representations (app.workspaces, app.teams, app.business_ownership). | Workspace/Team/Business Ownership not traced to modules; RP-018 gap. | Add module mappings for Workspace, Team, Business Ownership (all in domains/organization) to RP-002 row. | All six core concepts mapped to modules in D15. |

## 4. Cross-Reference to Section Reviews

| Finding ID | Section Review | Location |
|------------|----------------|----------|
| D1-CRIT-01 | Persistence & RLS | `P0_6_D_PERSISTENCE_AND_RLS_CONTRACT_REVIEW.md` — D1-PER-02 / D1-RLS-01 |
| D1-CRIT-02 | Audit & Outbox | `P0_6_D_AUDIT_AND_OUTBOX_REVIEW.md` — D1-AUD-01 |
| D1-CRIT-03 | Persistence & RLS | `P0_6_D_PERSISTENCE_AND_RLS_CONTRACT_REVIEW.md` — D1-PER-01; Module Boundary — D1-BND-03 |
| D1-CRIT-04 | Main review §10 | `P0_6_D_BACKEND_INDEPENDENT_REVIEW.md` |
| D1-HIGH-01 | Persistence & RLS | `P0_6_D_PERSISTENCE_AND_RLS_CONTRACT_REVIEW.md` — D1-PER-03 / D1-RLS-03 |
| D1-HIGH-02 | Audit & Outbox | `P0_6_D_AUDIT_AND_OUTBOX_REVIEW.md` — D1-AUD-02 |
| D1-HIGH-03 | Audit & Outbox | `P0_6_D_AUDIT_AND_OUTBOX_REVIEW.md` — D1-OUT-01 |
| D1-HIGH-04 | Persistence & RLS | `P0_6_D_PERSISTENCE_AND_RLS_CONTRACT_REVIEW.md` — D1-PER-04 |
| D1-HIGH-05 | Security & AI | `P0_6_D_SECURITY_AND_AI_REVIEW.md` — D1-AI-01 |
| D1-HIGH-06 | Testing & Traceability | `P0_6_D_TESTING_AND_TRACEABILITY_REVIEW.md` — D1-TRACE-01 |
| D1-MED-01 | Persistence & RLS | `P0_6_D_PERSISTENCE_AND_RLS_CONTRACT_REVIEW.md` — D1-RLS-02 |
| D1-MED-02 | Audit & Outbox | `P0_6_D_AUDIT_AND_OUTBOX_REVIEW.md` — D1-OUT-06 (partially); main review D1-MED-02 |
| D1-MED-03 | Persistence & RLS | `P0_6_D_PERSISTENCE_AND_RLS_CONTRACT_REVIEW.md` — D1-PER-07 |
| D1-MED-04 | Testing & Traceability | `P0_6_D_TESTING_AND_TRACEABILITY_REVIEW.md` — D1-TEST-01 |
| D1-MED-05 | Testing & Traceability | `P0_6_D_TESTING_AND_TRACEABILITY_REVIEW.md` — D1-TEST-02 |
| D1-LOW-01 | Main review §8 | `P0_6_D_BACKEND_INDEPENDENT_REVIEW.md` |
| D1-LOW-02 | Audit & Outbox | `P0_6_D_AUDIT_AND_OUTBOX_REVIEW.md` — D1-OUT-04 (partially) |
| D1-LOW-03 | Security & AI | `P0_6_D_SECURITY_AND_AI_REVIEW.md` — D1-AI-02 |
| D1-LOW-04 | Testing & Traceability | `P0_6_D_TESTING_AND_TRACEABILITY_REVIEW.md` — D1-TRACE-03 |

Additional Medium findings covered in section reviews but summarized in main register:
- Module boundary: D1-BND-02 (legal gates convention-only), D1-BND-04 (no dependency enforcement), D1-BND-06 (saga consumer contract not specified)
- Persistence: D1-PER-05 (soft-delete set), D1-PER-06 (FK ON DELETE not specified), D1-PER-07 (rollback context ordering)
- Audit: D1-AUD-03 (attribution model), D1-AUD-04 (action vocabulary), D1-AUD-05 (AuditRecorder vs trigger model), D1-AUD-06 (audit failure behavior)
- Outbox: D1-OUT-02 (publisher SECURITY DEFINER), D1-OUT-03 (claim/mark_published signatures), D1-OUT-04 (lease lifecycle), D1-OUT-05 (dead-letter archive), D1-OUT-07 (publisher shutdown)
- Security: D1-SEC-02 (actor taxonomy mapping), D1-SEC-03 (RBAC vs RLS division), D1-SEC-04 (secret key management), D1-SEC-05 (JWT algorithm), D1-AI-03 (L5 enforcement point), D1-AI-04 (approval audit trail)
- Testing: D1-TEST-03 (protocol conformance), D1-TEST-04 (idempotency payload mismatch), D1-TEST-05 (integration test separation)
- Traceability: D1-TRACE-02 (coverage vs REGISTRY.md), D1-TRACE-03 (Workspace/Team/Business Ownership)

## 5. Findings by Source Review Area

| Review Area | Critical | High | Medium | Low | Total |
|-------------|----------|------|--------|-----|-------|
| Module Boundaries | 0 | 0 | 3 | 1 | 4 |
| Persistence & RLS | 3 | 3 | 3 | 0 | 9 |
| Audit & Outbox | 1 | 2 | 5 | 1 | 9 |
| Security & AI | 0 | 2 | 3 | 2 | 7 |
| Testing & Traceability | 0 | 1 | 3 | 2 | 6 |
| *(unique findings; cross-references consolidated)* | **4** | **6** | **5** | **4** | **19** |

## 6. Blockers to D2 Implementation

The following findings **block** D2 implementation in the affected layers until resolved:

1. **D1-CRIT-01** — `bind_session` signature (blocks D2.1 Platform Kernel session/RLS layer).
2. **D1-CRIT-02** — audit table contract (blocks D09 audit implementation; affects all domains that write audit).
3. **D1-CRIT-03** — aggregate/table naming vs C03 (blocks all repository protocol implementations).
4. **D1-CRIT-04** — Package C not owner-approved (blocks all of D2; governance precondition).
5. **D1-HIGH-01** — missing-context 42501 classification (blocks D2.1 error middleware).
6. **D1-HIGH-02** — audit immutability four-layer model (blocks D09 audit).
7. **D1-HIGH-03** — outbox event_id uniqueness / dedup (blocks D2.1 outbox engine).
8. **D1-HIGH-04** — optimistic concurrency scope (blocks D2 repository implementations).
9. **D1-HIGH-05** — L-001..L-007 AI legal gates (blocks D2.6 AI Agent Runtime).
10. **D1-RLS-02 / D1-MED-01** — client X-Tenant-ID override (blocks D2.1 tenant context).

## 7. Safe Areas for D2 (CONDITIONAL, after D1-CRIT-04 cleared)

If Package C is owner-approved (clearing D1-CRIT-04), the following D2 areas may proceed conditionally as they do not depend on the divergent contracts:
- Pure domain entities, value objects, invariants (no DB dependency) — but repository table names must be finalized first (D1-CRIT-03).
- FastAPI router/scaffold structure (no tenant binding).
- Pydantic v2 schemas and RFC 7807 error envelopes.
- Pure domain unit tests (Level 1) with no DB.

All repository, session/RLS, outbox, audit, and AI Gateway implementation is **blocked** until the Critical and High findings above are resolved.

## 8. Acceptance Summary

| Criterion | Status |
|-----------|--------|
| All 4 Critical findings resolved | NOT RESOLVED |
| All 6 High findings resolved | NOT RESOLVED |
| Package C owner-approved | NOT APPROVED (ADRs PROPOSED/pending) |
| D2 can safely begin | NO |

---
*End of Findings Register — Package D (P0.6-D1)*
