# P0.6-C — Independent Database Architecture Review

**Role:** Antigravity — Independent Principal Architect / Database Architecture Reviewer
**Repository:** `/home/xiag/real-estate-os`
**Branch / Baseline:** `master` @ `faabf30fe6fead08088f83ba971ba4d154b3e109`
**Phase:** P0.6-C
**Package:** `pkg-database-002` — Database Architecture
**Review mode:** Strict independent, read-only, evidence-based. Hermes' report, `EVIDENCE_MANIFEST.md` claims and its "READY FOR INDEPENDENT REVIEW" verdict were treated as **claims to be tested**, not as inputs.
**Date:** 2026-11-22

---

## 1. Executive Summary & Verdict

### Overall Review Verdict: **FAIL**

Three (3) Critical findings, thirteen (13) High findings, sixteen (16) Medium, eight (8) Low.

Package C is a genuine, ambitious and in places technically sophisticated attempt at a full physical database architecture: the 27-aggregate mapping is complete, the aggregate/cascade rule set is explicitly articulated, the outbox gets the partitioned primary key right (a detail most designs fail), and the transaction-local RLS context pattern is correct. The three owner mandates are all addressed at the level of intent.

It nevertheless cannot be accepted, for three independent reasons:

1. **The central tenancy control does not work as written.** The package defines a single `AS RESTRICTIVE FOR ALL` policy per table and no permissive policy anywhere in the package. In PostgreSQL that yields deny-all: `app_runtime` reads zero rows from every table. The document's own test scenarios (1, 2, 5) assert the opposite outcome, proving they were never executed. **PC-TS-01**
2. **The audit layer is both cross-tenant readable and non-functional.** `audit.audit_records` has no RLS while `app_runtime` holds `SELECT` on it, exposing every tenant's full-row JSON snapshots of clients, documents and users; and the generic audit trigger dereferences `OLD.id`/`NEW.id`, columns that do not exist under the package's own `<table>_id` primary-key convention, so it raises on first use. **PC-TS-02, PC-TS-06**
3. **The transactional outbox can silently lose events.** A publisher that crashes between claim (`status='PROCESSING'`) and publish leaves rows that no subsequent poll will ever select, while the artifact explicitly claims automatic failover. **PC-OS-04**

Two further structural facts block Package D regardless of the above: the package contains **no DDL for ~60 of the 69 tables it names** (only 9 `CREATE TABLE` statements exist, none in C03, and `public.tenants` — the FK target of every tenant-scoped table — is undefined), and the published bootstrap block is **syntactically invalid**, so none of the RLS policies can be created by the artifact that is supposed to create them. **PC-TH-04, PC-OS-10**

Verdict rationale against the acceptance rule "zero Critical and zero High findings are mandatory for PASS": 3 Critical and 13 High are present. The only permissible verdict is **FAIL**.

### Recommendation

- **Package C is NOT ready for owner approval.**
- **Package C is NOT ready for Package D architecture or implementation planning**, because the persistence contract cannot be implemented without inventing DDL, inventing the audit actor contract, and inventing the outbox claim-recovery semantics.
- The `PROPOSED` status of all eight Package C ADRs is **unchanged by this review**. No ADR is approved here, and no approval is expressed or implied on the owner's behalf.

---

## 2. Answers to the Fifteen Mandated Review Questions

| # | Question | Answer | Verdict |
|---|---|---|---|
| 1 | PostgreSQL architecture completeness & consistency | Breadth is complete (C01–C17, coherent narrative) but physically incomplete (9 `CREATE TABLE` for 69 tables) and internally inconsistent (schema ownership, soft-delete set, mixin application, cascade rules) | **FAIL** |
| 2 | Persistence mapping for 27 aggregates and 20 domains | 27/27 aggregates present; 13/20 domains have no persistence traceback | **CONDITIONAL** |
| 3 | All 71 invariants traced to enforcement | 14 of 71 referenced; no per-invariant table exists; the "71 mapped" claim is unsupported | **FAIL** |
| 4 | Six tenancy scenarios | Scenarios 4 and 6 are correctly designed; 1, 2, 5 cannot pass as written; 3 asserts the wrong SQLSTATE | **FAIL** |
| 5 | RLS policies, tenant context, cross-tenant protection | Context handling is correct (`set_config(..., true)`, `FORCE RLS`, `WITH CHECK`, `NULLIF`); policy composition is wrong (restrictive-only); audit and outbox schemas have no RLS at all | **FAIL** |
| 6 | Hybrid OCR storage & canonical typed columns | Three-tier model real, 9 typed columns enumerated, review gate implemented; JSONB "validation" is object-ness only; sync trigger can abort extractions | **CONDITIONAL** |
| 7 | Outbox design, partitioning, uniqueness, delivery guarantees | Partition PK correct, SKIP LOCKED correct, partitioning/retention sound; delivery reliability broken (stuck `PROCESSING`), idempotency and ordering claims unenforceable | **FAIL** |
| 8 | Soft-delete partial uniqueness & tenant-scoped constraints | Technique correct (partial unique indexes genuinely specified); coverage unenumerated and inconsistent; several business keys uncovered; conflicts with ledger/audit immutability | **CONDITIONAL** |
| 9 | Audit, financial integrity, retention | Ledger immutability + deferred balance trigger are good designs; audit attribution undefined, audit trigger broken, audit cross-tenant readable, retention hard-coded ahead of L-006 | **FAIL** |
| 10 | Clean bootstrap reproducibility by design | Extensions and engine pinned, legacy chain correctly discarded; bootstrap DDL invalid as published, policy loop non-idempotent and unsafe, never executed | **FAIL** |
| 11 | All 18 RP principles traced | 18/18 rows present; 5 are boilerplate citations of an unrelated ADR; ADR-C-005 unreferenced; "COMPLETE & VERIFIED" asserted without execution | **CONDITIONAL** |
| 12 | Package D handoff implementation readiness | Runtime contracts sound (session pattern, outbox-in-tx, OCC, prohibitions); checklist overstates completeness; publisher/worker path undefined | **FAIL** |
| 13 | ADR quality, consistency, unresolved trade-offs | 8 ADRs, all correctly `PROPOSED`, governance statements correct; none records rejected alternatives; ADR-C-006/007 built on defective mechanisms | **CONDITIONAL** |
| 14 | Diagrams, manifest hashes, internal references, Project Memory | 6 valid Mermaid blocks (no `.mmd` sources); 19/19 SHA-256 verified by independent recomputation; Size column stale for 18/19; Project Memory records `verified` for work that was never executed | **CONDITIONAL** |
| 15 | Omissions, contradictions, hidden assumptions, hazards | Material omissions found: Workspace + Business Ownership concepts absent, DDL absent, invariant trace absent, publisher role absent, audit actor contract absent. Contradictions listed in §5 | **FAIL** |

Score: 9 of 15 questions FAIL, 6 CONDITIONAL, 0 PASS.

---

## 3. What Package C Gets Right (recorded deliberately)

A fair review must state the strengths, because they are substantial and should survive remediation:

1. **Partitioned-outbox primary key.** `PRIMARY KEY (occurred_at, event_id)` on `PARTITION BY RANGE (occurred_at)` is the legally-correct construction. Most designs publish `PRIMARY KEY (id)` and cannot be created at all.
2. **Transaction-local tenant context.** `set_config('app.current_tenant_id', :id, true)` with the `is_local = true` third argument, chosen precisely because PgBouncer runs in transaction pooling mode, and consistently documented across C01/C02/C04/C11/C15. This is the correct answer to a subtle problem.
3. **`FORCE ROW LEVEL SECURITY` + `WITH CHECK` + `NULLIF(current_setting(..., true), '')`.** Each element is individually correct and shows real PostgreSQL understanding; only the permissive/restrictive composition is wrong.
4. **Cascade taxonomy.** The intra-aggregate CASCADE vs cross-aggregate RESTRICT rule is stated explicitly and mostly honoured (one violation: PC-PI-05).
5. **Ledger design.** Append-only ledger with a deferred constraint trigger asserting debit = credit per entry, plus reversal-only correction semantics, plus self-FK `reverses_entry_id` — a sound double-entry model.
6. **Idempotency of provisioning decisions.** Extensions pinned, engine pinned, legacy 001–068 chain explicitly discarded rather than patched — consistent with the owner-approved clean target-state.
7. **Node/partition retention.** Partition-drop retention avoids vacuum churn; `FOR UPDATE SKIP LOCKED` claim pattern is correct.
8. **Honesty in C12.** C12 §1 states plainly that "database correctness cannot be verified by documentation alone" — the correct position, which makes C16's contrary "COMPLETE & VERIFIED" claim the more conspicuous.

---

## 4. Findings Register (consolidated)

Full detail, evidence quotes and remediations live in the four scope reviews:
`P0_6_C_PERSISTENCE_AND_INVARIANT_REVIEW.md`, `P0_6_C_TENANCY_AND_SECURITY_REVIEW.md`, `P0_6_C_OUTBOX_AND_STORAGE_REVIEW.md`, `P0_6_C_TRACEABILITY_AND_HANDOFF_REVIEW.md`.

### 4.1 Critical

| ID | Document / Section | Finding | Owner decision |
|---|---|---|---|
| **PC-TS-01** | C04 §2.2, §2.3; C10 bootstrap loop | Canonical policy is `AS RESTRICTIVE FOR ALL` and `grep PERMISSIVE` returns zero hits package-wide. PostgreSQL default-denies without a permissive policy ⇒ `app_runtime` sees and writes nothing. Scenarios 1/2/5 of the same document assert success, proving no execution. Contradicts RP-017 and the package's central claim. | No (executed RLS test required) |
| **PC-TS-02** | C09 §3.1; C11 §3.2 | `audit.audit_records` has no RLS (loop covers `schemaname='app'` only) and `app_runtime` holds `SELECT` on `audit`. Audit rows contain `old_values`/`new_values` full-row JSON of `app.clients`, `app.documents`, `public.users`. Cross-tenant PII exposure; contradicts C11 §4.2 and the 152-FZ K1 claim. | No |
| **PC-OS-04** | C08 §5 | Publisher claims rows into `PROCESSING`; poll predicate is `status = 'PENDING'`; no `claimed_at`/`locked_until`, no reaper. Crash after claim ⇒ events never published, while §5 claims "Immediate Failover … another worker to pick it up on the next cycle". Violates F-MED-B02 "reliable transactional event publication". | No (executed failover test required) |

### 4.2 High

| ID | Document / Section | Finding |
|---|---|---|
| PC-PI-01 | C03 (whole), C16 | 13/20 domains have no persistence traceback (only D7, D8, D9, D10, D13, D16, D18 appear) |
| PC-PI-02 | C16 §3 vs C03/C06/C07/C09 | 57 of 71 invariants never referenced; "71 mapped" unsupported |
| PC-PI-05 | C05 §3.4, C07 §2 | Cross-aggregate `ON DELETE CASCADE` Document→ExtractedData violates ADR-P0.6-C-003 (RESTRICT) and owner-approved ADR-P0.6-B-007 |
| PC-PI-09 | whole package | Workspace and Business Ownership — 2 of the 6 owner-mandated distinct concepts — have no physical representation and no deferral record |
| PC-TH-02 | C16 §3 | "71 domain invariants mapped" (same root cause as PC-PI-02, recorded for traceability scope) |
| PC-TH-04 | C03, C15 §5 | No DDL for ~60/69 tables; `public.tenants` undefined; handoff checklist asserts "All 27 aggregates mapped with column types — COMPLETE" |
| PC-TS-03 | C08 §2, C11 §3.2 | Outbox has no RLS; app role can read/update/delete other tenants' events and payloads |
| PC-TS-04 | C04 §3, C15 §4.1 | No publisher/worker role exists; only role with cross-tenant access is `app_migrator` (BYPASSRLS + DDL), which the handoff forbids |
| PC-TS-05 | C09 §4; C11 §4.2 | `app.current_user_id` is read but set nowhere; `actor_user_id` nullable ⇒ audit has no actor, contradicting per-query attribution claim |
| PC-TS-06 | C09 §4 vs C02 §4 | Audit trigger uses `OLD.id`/`NEW.id`; PK convention is `<table>_id` ⇒ trigger raises on first row change on all 5 attached tables |
| PC-OS-05 | C08 §1, §2 | "Consumers deduplicate via unique `event_id`" unenforceable: no unique constraint possible under `PK (occurred_at, event_id)` |
| PC-OS-06 | C08 §1, §3 | Per-aggregate ordering guaranteed in prose; `event_version` defaults to constant 1, no unique `(aggregate_id,event_version)`, ordering by non-monotonic `clock_timestamp()` |
| PC-OS-10 | C10 (RLS block) | Bootstrap DDL invalid: corrupted literal `'''信::uuid`; loop applies policy to every table in `app` regardless of `tenant_id` presence |

### 4.3 Medium

PC-TH-01 (RP mapping degenerate for 5 principles; ADR-C-005 unreferenced) · PC-TH-03 ("COMPLETE & VERIFIED" without execution) · PC-TH-05 ("25 soft-deletable aggregates" unenumerated, contradicts C03's 4, conflicts with ledger/audit immutability) · PC-TH-06 (publisher/consumer paths absent from handoff) · PC-TH-07 (all 8 ADRs lack rejected alternatives) · PC-PI-03 (A-14/A-15/A-22/A-23 mutable without `version`) · PC-PI-04 (mixin applied to 4/27) · PC-PI-06 (table ownership ambiguous across aggregates) · PC-TS-07 (immutability by trigger only; UPDATE/DELETE not revoked) · PC-TS-08 (Scenario 3 expects `check_violation`, actual is 42501) · PC-TS-09 (personal-tenant 1:1 unenforced; `tenant_type` has no CHECK) · PC-TS-10 (5-year retention hard-coded ahead of L-006) · PC-OS-01 (JSONB validation = object-ness) · PC-OS-02 (unguarded `::numeric` cast aborts extraction) · PC-OS-07 (retry counted on claim; no backoff; no automated dead-letter) · PC-OS-09 (soft-delete coverage unenumerated; global vs tenant-scoped inconsistency)

### 4.4 Low

PC-TH-08 (ADR-C-008 is a deferral register, not an enforceable gate) · PC-TH-09 (manifest Size column stale 18/19; hashes 19/19 OK) · PC-TH-10 (no `.mmd` sources; diagrams embedded only) · PC-TH-11 (`public` vs `app` schema ownership ambiguity) · PC-PI-07 (C05 §3.5 comment contradicts its own DDL) · PC-PI-08 (UUID lock-ordering guidance unactionable) · PC-OS-03 (Tier-3 lacks uniqueness/CHECK/index) · PC-OS-08 (retention example drops a non-existent partition)

**Totals: 3 Critical · 13 High · 16 Medium · 8 Low = 40 findings.**

---

## 5. Contradictions Map (document vs document)

| Contradiction | Documents | Resolution required |
|---|---|---|
| RLS policy grants access vs denies all | C04 §2.2 (design) vs C04 §5 scenarios 1/2/5 (expectations) | add permissive policy, re-derive scenarios |
| Audit is tenant-isolated vs audit has no RLS | C04 §2.2 ("for every table in schema app"), C11 §4.2 vs C09 §3.1, C10 loop scope | RLS on audit + outbox |
| Soft-deletable set = 25 vs 4 vs "all" | C06 §2, C15 §3.4, report vs C03 vs C02 §4.1 | enumerate once, apply consistently |
| `deleted_at` everywhere vs immutable ledger/audit | C02 §4.1 vs C09 §2.2/§3.2 immutability triggers | exempt immutable aggregates explicitly |
| "app schema hosts all 27 aggregates" vs 24 | C02 §2.2 vs C03 §21 (A-1, A-3 in `public`; A-27 in `audit`) | state ownership rule |
| Cross-aggregate = RESTRICT vs CASCADE | C05 §1.2, ADR-C-003 vs C05 §3.4, C07 §2 | RESTRICT, or supersede B-ADR-007 |
| Outbox failover automatic vs rows stranded in PROCESSING | C08 §5 prose vs C08 §5 SQL | implement visibility timeout |
| Events dedupe on "unique event_id" vs no unique constraint | C08 §1 vs C08 §2 DDL | dedup table or consumer contract |
| Audit attribution mandatory vs actor never set | C11 §4.2 vs C09 §4 + C02 §6 | define `app.current_user_id` |
| Immutability defense-in-depth vs trigger-only | C11 §1 vs C11 §3.2 grants | revoke UPDATE/DELETE on ledger |
| Bootstrap reproducible vs invalid DDL | C10 §1 vs C10 line 127 | fix and execute once |
| "COMPLETE & VERIFIED" vs "cannot be verified by documentation" | C16 §3 vs C12 §1 | restate as SPECIFIED, unexecuted |
| Package C mandates "fully satisfied" vs 57 untraced invariants | `ev-017` evidence record vs §4.2 above | correct the evidence record |

---

## 6. Hidden Assumptions Identified

1. That a restrictive policy grants access — the single most consequential assumption in the package (PC-TS-01).
2. That `event_id` is unique — asserted in prose, impossible under the chosen PK (PC-OS-05).
3. That `OLD.id` exists on business tables — assumed by the audit trigger (PC-TS-06).
4. That someone sets `app.current_user_id` — assumed by the audit trigger (PC-TS-05).
5. That Package D will write the ~60 missing `CREATE TABLE` statements from bullet lists (PC-TH-04).
6. That a 25-aggregate soft-delete set exists without being written down (PC-TH-05/OS-09).
7. That `public.tenants` DDL is understood and uncontested although never specified.
8. That 71 invariants are enforced although 57 are never mentioned.
9. That Workspace and Business Ownership are optional even though the owner listed them among six mandatory distinct concepts (PC-PI-09).
10. That retention is 5 years, resolving L-006 without legal validation (PC-TS-10).

---

## 7. Required Remediation Before Re-Review (ordered)

**Blocking (Critical):**
1. Add permissive RLS policy; make policy creation idempotent and `tenant_id`-aware; then prove Scenarios 1–6 by executing them in a disposable PostgreSQL 17 instance and attaching the raw output. (PC-TS-01, PC-OS-10)
2. Enable RLS on `audit.audit_records` and `outbox.outbox_events`; reduce `app_runtime` to `INSERT` on audit and remove `DELETE` from outbox/business tables. (PC-TS-02, PC-TS-03)
3. Add `claimed_at`/`locked_until` + reaper predicate to the outbox poller; prove recovery with a kill-mid-publish test. (PC-OS-04)

**Blocking (High):**
4. Publish the actual DDL set, including `public.tenants`, `app.tenants` configuration tables and all 27 aggregate roots — or obtain an explicit owner decision that Package C is a logical contract and DDL moves to a named successor deliverable. (PC-TH-04)
5. Produce the 71-invariant enforcement matrix; correct C16 §3 and the report. (PC-PI-02, PC-TH-02)
6. Fix the audit trigger (`TG_ARGV` PK indirection) and define `app.current_user_id` in the session contract; make `actor_user_id` non-nullable for mutation actions. (PC-TS-05, PC-TS-06)
7. Convert Document→ExtractedData FKs to `ON DELETE RESTRICT`, or obtain an owner decision superseding ADR-P0.6-B-007. (PC-PI-05)
8. Model Workspace and Business Ownership, or register an explicit owner-visible deferral. (PC-PI-09)
9. Add a domain→aggregate→table matrix covering D1–D20. (PC-PI-01)
10. Enforce outbox idempotency and ordering (dedup table / unique key / monotonic per-aggregate counter). (PC-OS-05, PC-OS-06)
11. Define the `outbox_publisher` role and its bounded privileges. (PC-TS-04)

**Before approval (Medium/Low):** enumerate the soft-deletable set, fix the mixin application, correct Scenario 3's SQLSTATE, add `CHECK` on `tenant_type` and one-personal-tenant-per-user, make retention configurable pending L-006, add rejected alternatives to all 8 ADRs, regenerate the manifest with corrected size column, add `.mmd` sources, resolve the `public`/`app` ownership wording, restate C16 verification status.

---

## 8. Governance Statements

- All eight Package C ADRs (`ADR-P0.6-C-001` … `-008`) remain **PROPOSED**. This review neither approves nor modifies them.
- No code was changed. No database was created, connected to, or altered. No migration was executed. No git operation was performed.
- No approved Package A or Package B artifact was modified.
- Package C is **not** approved, and this review does not express approval on the owner's behalf.
- `docs/project_memory/` was synchronized **only** with review task, review evidence and review status, with read-after-write verification (see `P0_6_C_REVIEW_EVIDENCE.md`).
- The `verified` verification status previously recorded for task `p0-6-c` is contradicted by the absence of any executed verification; it is reported here as a defect and corrected in Project Memory with the change recorded, not silently overwritten.

---

## 9. Final Recommendation

**Package C is NOT ready for owner approval and NOT ready to gate Package D architecture/implementation planning.**

The correct next step is a bounded Package C remediation pass addressing findings 1–11 above, followed by a **second** independent review with executed evidence (RLS scenario output, bootstrap execution log, outbox crash-recovery test). Until a disposable PostgreSQL 17 instance has actually run the bootstrap and the six tenancy scenarios, no statement about this architecture's behaviour — including "zero cross-tenant leakage" — can be treated as verified.
