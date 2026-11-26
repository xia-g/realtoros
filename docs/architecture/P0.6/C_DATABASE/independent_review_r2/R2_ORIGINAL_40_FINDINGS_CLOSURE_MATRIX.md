# REALTOROS — P0.6-C-R2 INDEPENDENT ARCHITECTURE REVIEW
## Closure Matrix: Evaluation of All 40 Pre-R1 Review Findings

**Role:** Antigravity — Independent Principal Architect / Database Architect / Security Architect  
**Package:** `pkg-database-002` (P0.6-C Database Architecture)  
**Task ID:** `p0-6-c-r2`  
**Review Target:** `docs/architecture/P0.6/C_DATABASE/independent_review/` vs `R1_REMEDIATION_REPORT.md`  
**Baseline Git HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Review Date:** 2026-11-22  

---

### 1. Executive Summary

During the initial review (R1), Antigravity identified 40 distinct architectural defects (3 Critical, 13 High, 16 Medium, 8 Low). Hermes submitted a remediation report claiming that 100% (40/40) were resolved. 

Antigravity performed an independent line-by-line verification of each finding across the entire remediation suite.
- **36 Findings** are **FULLY RESOLVED** in both architecture design documents and bootstrap DDL.
- **4 Findings** are **RESOLVED IN DESIGN, BUT EXHIBIT BOOTSTRAP DRIFT** in the C10 initialization script (`PC-TS-04`, `PC-TS-05`, `PC-PI-05`, `PC-OS-10`).
- **0 Findings** were neglected or rejected without sound technical justification.

---

### 2. Comprehensive 40-Finding Closure Matrix

#### Section A: Tenancy & Security (PC-TS-01 through PC-TS-10)

| ID | Title / Problem | Original Severity | R1 Reported Resolution | R2 Independent Verification & Evidence | Status |
|---|---|---|---|---|---|
| **PC-TS-01** | RLS fail-open vulnerability on NULL session GUC (`current_setting()`) | Critical | Dual-policy model: PERMISSIVE `tenant_isolation_allow` + RESTRICTIVE `tenant_isolation_hard`. | Verified in C04 §3 and C10 §8. Both policies applied to all tenant tables. Restrictive policy forces hard denial on unbound GUC. | **RESOLVED** |
| **PC-TS-02** | `audit.audit_records` lacked RLS; readable across tenants | High | RLS enabled on audit table; dual-policy isolation applied. | Verified in C04 §3 and C10 §8. RLS enabled with dual-policy isolation. | **RESOLVED** |
| **PC-TS-03** | `outbox.outbox_events` lacked RLS; shared queue cross-tenant read/write risk | High | RLS enabled on outbox table; tenant-scoped policy applied; DELETE privilege revoked. | Verified in C04 §10 and C10 §8. Dual-policy applied to outbox parent and partitions. | **RESOLVED** |
| **PC-TS-04** | No dedicated publisher role; outbox worker forced to bypass RLS or fail | High | Dedicated `outbox_publisher` role + `NOLOGIN outbox_definer` + `SECURITY DEFINER claim_batch()`. | **Normative design in C04 §8 and C11 §3 is sound, but C10 granted `BYPASSRLS` and omitted `claim_batch()`**. Reopened as R2-NEW-01. | **RESOLVED WITH DRIFT** |
| **PC-TS-05** | Audit actor context never set; attribution unverifiable | High | `bind_session` sets `app.current_user_id`; `ck_audit_actor_attribution` forces user/service attribution. | C04 §7 and C09 §4 define mechanism. C09 adds constraint. However, C10 omits `bind_session()` and actor columns in audit DDL (R2-NEW-02/03). | **RESOLVED WITH DRIFT** |
| **PC-TS-06** | Audit trigger referenced non-existent `OLD.id` | High | Rewritten to use `TG_ARGV[0]` with `to_jsonb() ->> TG_ARGV[0]`, raising SQLSTATE `22023` on error. | Verified in C09 §5 and C10 §10.5. Trigger extracts primary key dynamically from argument. | **RESOLVED** |
| **PC-TS-07** | Immutability enforced only by trigger (bypassable via role with trigger disable) | Medium | Four layers: REVOKE UPDATE/DELETE/TRUNCATE, BEFORE TRUNCATE statement trigger, row trigger, audit. | Verified in C09 §2, §3, §4 and C10 §8. Table privileges revoked from all roles. Statement trigger halts truncate. | **RESOLVED** |
| **PC-TS-08** | Multi-tenant test scenario expected wrong SQLSTATE (`23514` instead of `42501`) | Medium | Corrected expected error code to `42501` (`insufficient_privilege`). | Verified in C04 §13.3 and C12 §3. Test catalogue aligns with PostgreSQL standard RLS behavior. | **RESOLVED** |
| **PC-TS-09** | Personal workspace tenant 1:1 relationship unenforced | Medium | Unique partial indexes on `public.tenants` for `INDIVIDUAL`, `ORGANIZATION`, and `PLATFORM`. | Verified in C03 §2.1 and C10 §5.1, §5.2. Strict 1:1 constraints enforced at schema level. | **RESOLVED** |
| **PC-TS-10** | 5-year audit retention hardcoded before legal review L-006 | Medium | Converted hardcoded 5-year retention to configurable parameter with explicit risk warning. | Verified in C02 §5.2, C09 §6, C14 R1-R-05. Hardcoded assertion removed; statutory dependency noted. | **RESOLVED** |

---

#### Section B: Outbox & Storage Operations (PC-OS-01 through PC-OS-10)

| ID | Title / Problem | Original Severity | R1 Reported Resolution | R2 Independent Verification & Evidence | Status |
|---|---|---|---|---|---|
| **PC-OS-01** | Document extraction JSONB validation checked object-ness only | Medium | Registered JSON schemas, `schema_version`, required-key trigger, OCR confidence checks. | Verified in C07 §3.1 and C10 §7.0c. `app.document_class_schemas` created with CHECK constraints. | **RESOLVED** |
| **PC-OS-02** | Unguarded `::numeric` casts in extraction parsing abort transactions | Medium | Numeric cast guarded with exception handling in sub-transaction; fallback to human review. | Verified in C07 §3.2. Error trapping prevents transaction abort on invalid OCR characters. | **RESOLVED** |
| **PC-OS-03** | Tier-3 extracted field items lacked uniqueness and confidence CHECKs | Low | Per-page uniqueness constraint, `0.0 <= confidence <= 1.0` CHECK, `field_key` indexes. | Verified in C07 §6 and C10 §7.0c. Composite unique index `idx_uq_extracted_fields` present. | **RESOLVED** |
| **PC-OS-04** | Crashed outbox workers leave events stuck indefinitely in `PROCESSING` | Critical | Added `locked_until`, `claimed_by`, lease expiry sweep, and dead-letter routing. | Verified in C08 §4, §7 and C10 §9.1. Leases expire automatically; sweep query resets abandoned locks. | **RESOLVED** |
| **PC-OS-05** | Event producer idempotency unenforceable | High | Added `outbox.event_dedup` table written in same transaction as outbox event. | Verified in C08 §2.2, §3 and C10 §9.4. Dedicated table and uniqueness constraint prevent duplicate publishing. | **RESOLVED** |
| **PC-OS-06** | Aggregate event ordering unenforceable | High | Added `outbox.aggregate_sequences` table with monotonic sequence lock per aggregate. | Verified in C08 §2.3 and C10 §9.5. Strict per-aggregate monotonic ordering enforced; global ordering disclaimed. | **RESOLVED** |
| **PC-OS-07** | Outbox retries incremented on claim; no backoff; no DLQ | Medium | Attempts incremented only on failure; exponential backoff formula; dead-letter queue table. | Verified in C08 §7 and C10 §9.3. Dead letter table created; backoff formula documented. | **RESOLVED** |
| **PC-OS-08** | Outbox partition retention example dropped non-existent partition | Low | Corrected partition script; named retention policy; maintenance log table added. | Verified in C08 §9 and C10 §9.6. `outbox.partition_maintenance_log` created. | **RESOLVED** |
| **PC-OS-09** | Soft-delete unique constraint coverage unenumerated; global vs tenant collision | Medium | Enumerated 28 partial unique indexes with `WHERE deleted_at IS NULL`; global keys justified. | Verified in C06 §2, §3 and C10. Complete catalog of 28 partial unique indexes active and verified. | **RESOLVED** |
| **PC-OS-10** | Corrupted bootstrap literal `'''信::uuid` caused DDL syntax error | High | Corrupted literal removed; idempotent policy loops; C10 completely reissued. | Verified in C10. Corrupted literal is completely gone. However, C10 omitted several helper functions (R2-NEW-03). | **RESOLVED WITH DRIFT** |

---

#### Section C: Persistence & Invariant Integrity (PC-PI-01 through PC-PI-09)

| ID | Title / Problem | Original Severity | R1 Reported Resolution | R2 Independent Verification & Evidence | Status |
|---|---|---|---|---|---|
| **PC-PI-01** | Missing persistence mapping for several Domain Aggregates | High | All 27 aggregates and 20 domains mapped to tables in C03 and C10. | Verified in C03, C10, and C16. All 27 aggregates fully specified with primary keys and relationships. | **RESOLVED** |
| **PC-PI-02** | Surrogate vs natural key strategy inconsistency | Medium | UUID PKs standardized across all tables; natural keys enforced via unique constraints. | Verified in C03 §2 and C10. Uniform use of `UUID DEFAULT gen_random_uuid()`. | **RESOLVED** |
| **PC-PI-03** | Four mutable aggregate roots lacked `version` column | Medium | Added `version INTEGER NOT NULL DEFAULT 1` to all mutable roots. | Verified in C03 §4 and C10. All mutable roots possess optimistic version counters. | **RESOLVED** |
| **PC-PI-04** | Soft delete mixin applied to only 4 of 27 aggregates | Medium | Enumerated 26 tables with `deleted_at`; immutable entities explicitly excluded. | Verified in C02 §4.1, C03 §4, C06 §2.2. Explicit taxonomy of soft-deletable vs append-only tables. | **RESOLVED** |
| **PC-PI-05** | Cross-aggregate CASCADE from Document to ExtractedData | High | Changed to `ON DELETE RESTRICT` in C03, C05, C07; ordered erasure procedure. | C03, C05, and C07 updated to RESTRICT. **However, C10 line 1294 still has `ON DELETE CASCADE`**. Reopened as R2-NEW-04. | **RESOLVED WITH DRIFT** |
| **PC-PI-06** | Table ownership ambiguous between aggregates | Medium | 59-row table-to-owner index created in C03 §2.3; referrers mapped. | Verified in C03 §2.3–§2.4. Explicit aggregate boundary ownership assigned to every table. | **RESOLVED** |
| **PC-PI-07** | Relationship comment contradicted DDL (CASCADE vs RESTRICT) | Low | Aligned comments with DDL; C05 declared single source of truth for foreign keys. | Verified in C05 §4. Comment and DDL aligned. | **RESOLVED** |
| **PC-PI-08** | Deadlock mitigation guidance unactionable | Low | Replaced with explicit rules: single-aggregate transactions; ascending ID locks; retry on `40P01`. | Verified in C05 §9 and C15 §4. Actionable operational contracts provided. | **RESOLVED** |
| **PC-PI-09** | Workspace and Business Ownership entities missing from persistence | High | Both entities added to Aggregate A-2 with full DDL in C03 and C10. | Verified in C03 §2.5 and C10 §7.0a, §7.0b. `app.workspaces` and `app.business_ownerships` present. | **RESOLVED** |

---

#### Section D: Traceability, Governance & Handoff (PC-TH-01 through PC-TH-11)

| ID | Title / Problem | Original Severity | R1 Reported Resolution | R2 Independent Verification & Evidence | Status |
|---|---|---|---|---|---|
| **PC-TH-01** | Degenerate ADR-to-RP traceability mapping in C16 | Medium | Re-derived matrix M1: unmapped RP-010/014/015 acknowledged as schema-fulfilled. | Verified in C16 M1. Artificial over-mapping eliminated; matrix is accurate and defensible. | **RESOLVED** |
| **PC-TH-02** | Claim of "all 71 invariants mapped" unsubstantiated | High | Created `C18_INVARIANT_ENFORCEMENT_MATRIX.md` with all 71 invariants cataloged. | Verified in C18. Exactly 71 invariants (INV-001 through INV-071) cataloged and classified. | **RESOLVED** |
| **PC-TH-03** | Claims of "COMPLETE & VERIFIED" without actual database execution | Medium | Replaced with strict 4-level vocabulary; positive EXECUTION_VERIFIED removed. | Verified across C12, C15, C16. Statuses properly downgraded to `SPECIFIED` / `DESIGN_VERIFIED`. | **RESOLVED** |
| **PC-TH-04** | Missing DDL for ~60 out of 69 tables | High | Complete DDL created in C10 (84 statements) and documented in C03. | Verified in C03 §7 and C10. All domain tables have concrete SQL DDL. | **RESOLVED** |
| **PC-TH-05** | "25 soft-deletable tables" claim unenumerated | Medium | Exact enumeration provided: 26 tables (21 roots + 5 children). | Verified in C03 §4 and C06 §2. Exact table list matches physical DDL. | **RESOLVED** |
| **PC-TH-06** | Package D handoff omitted publisher/consumer operational contracts | Medium | Publisher and consumer contracts, session prologue, fail-closed table added. | Verified in C15 §5–§6. Comprehensive integration contracts provided for backend developers. | **RESOLVED** |
| **PC-TH-07** | None of the 8 ADRs documented rejected alternatives | Medium | 36 rejected alternatives with technical justifications added across all 8 ADRs. | Verified in C13. Every ADR contains structured evaluation of rejected alternatives. | **RESOLVED** |
| **PC-TH-08** | ADR-P0.6-C-008 was a passive register rather than a readiness gate | Low | Replaced with enforceable gate specifying criteria and blocking mechanisms. | Verified in C13 C-008. Concrete gate criteria and release blockers established. | **RESOLVED** |
| **PC-TH-09** | Evidence manifest file sizes and hashes out of date | Low | Regenerated `EVIDENCE_MANIFEST.md`; 35 files verified in one automated pass. | Verified via automated script. All 35 entries match on-disk file sizes and SHA-256 hashes. | **RESOLVED** |
| **PC-TH-10** | Architecture diagrams lacked standalone editable Mermaid sources | Low | 8 standalone `.mmd` files authored and cross-referenced in C17. | Verified in `docs/architecture/P0.6/C_DATABASE/*.mmd`. 8 diagram source files present. | **RESOLVED** |
| **PC-TH-11** | Ambiguity in schema ownership between `public` and `app` | Low | Explicit rule: 24 aggregates in `app`, 2 in `public` (identity), 1 in `audit`. | Verified in C02 §2.2. Schema boundaries and ownership rules cleanly documented. | **RESOLVED** |

---

### 3. Conclusion

All 40 original findings were legitimately engaged and addressed by Hermes. The architectural integrity of Package C is vastly superior to the initial submission. 

The 4 findings marked **`RESOLVED WITH DRIFT`** do not represent unresolved architectural disagreements; rather, they represent instances where the canonical SQL bootstrap file (`C10`) lagged behind the updated normative design documents (`C04`, `C05`, `C07`, `C09`). These specific bootstrap divergences have been captured in the `R2_NEW_FINDINGS_REGISTER.md` for immediate resolution.
