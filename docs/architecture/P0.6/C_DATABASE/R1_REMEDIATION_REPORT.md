# R1 — Bounded Database Architecture Remediation Report

**Role:** Hermes — Chief Architect / Database Architecture Lead
**Repository:** `/home/xiag/real-estate-os`
**Branch:** `master`
**Package:** `pkg-database-002` (P0.6-C Database Architecture)
**Task:** `p0-6-c-r1`
**Phase:** P0.6-C
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`
**Predecessor:** `P0_6_C_INDEPENDENT_ARCHITECTURE_REVIEW.md` — FAIL (3 Critical / 13 High / 16 Medium / 8 Low)
**Date:** 2026-11-22
**R1 verdict:** **READY_FOR_SECOND_INDEPENDENT_REVIEW**
**Package status:** **NOT APPROVED** — all eight ADRs remain `PROPOSED`

---

## 1. Authorisation and scope

Owner authorisation for P0.6-C-R1 covers: correcting Package C architecture documentation; rewriting SQL/DDL specifications in documentation; correcting ADRs and diagrams; completing persistence and invariant traceability; correcting handoff and verification specifications; Project Memory updates through native MCP tools; preparing evidence for a second review.

Explicitly not authorised, and not done: PostgreSQL connection; database creation or modification; migration or bootstrap execution; backend/frontend implementation; application source changes; runtime configuration; staging or production changes; `git add/commit/push/reset/checkout/cleanup`; changes to approved Package A or B; approving Package C ADRs; marking unexecuted behaviour VERIFIED.

---

## 2. Method

1. Preflight P1–P14: read Project Memory via `pm_*`, verified HEAD `faabf30…`, recorded the dirty-worktree baseline (237 porcelain entries, all pre-existing).
2. Read all six pre-R1 review artifacts and confirmed the 40 findings and their exact references.
3. Re-derived every quantitative claim by command before writing anything (aggregate counts, invariant identifiers, domain references, DDL counts, policy classes, hash integrity). The pre-R1 package's central failures were claim-versus-artifact mismatches, so the remediation was driven by measurement, not by the review's prose.
4. Centralised the decisions that multiple workstreams would otherwise answer differently — RLS composition, fail-closed semantics, soft-delete enumeration, outbox identity/ordering, actor attribution — and then reconciled the parallel outputs against each other by script.
5. Every cross-workstream divergence I found after the fact was fixed by me and is listed in §4.3. Three workstreams produced four divergent vocabularies; a parallel build without a reconciliation pass would have shipped them.

---

## 3. Build inventory

| Artifact | Before (lines) | After (lines) | Nature of change |
|---|---|---|---|
| C00 mandates | 70 | 70 | untouched (owner input) |
| C01 overview | 184 | 184 | §6 rewritten (policy pair, bind_session), status/R1 note |
| C02 schema/namespace | 160 | 181 | schema ownership rule, 21/6 mixin split, retention parameter |
| C03 aggregate persistence | 783 | 2 125 | full rewrite: 27 aggregates, 59-row table→owner index, 20-domain matrix, 67 CREATE TABLE |
| C04 tenancy & RLS | 136 | 1 836 | full rewrite: policy pair, 7 roles, bind_session, 6 scenarios, publisher security-definer |
| C05 relationships | 169 | 829 | full rewrite: RI-1…RI-6 rules, FK catalogue, 28 CASCADE edges justified |
| C06 indexes & constraints | 225 | 539 | rewrite: soft-delete enumeration (21 roots + 5 children), 28 partial unique indexes |
| C07 hybrid extracted data | 176 | 304 | validation registry, guarded cast, Tier-3 integrity, RESTRICT FKs |
| C08 outbox | 149 | 1 082 | full rewrite: lease/claim/reclaim, dedup, sequences, DLQ, crash matrix, trade-offs |
| C09 audit & compliance | 193 | 1 248 | full rewrite: TG_ARGV trigger, actor guards, TRUNCATE guards, mixin matrix |
| C10 bootstrap | 255 | 2 707 | full rewrite: ordered 84 CREATE TABLE, idempotency matrix, verification queries |
| C11 security model | 86 | 401 | rewrite: role matrix, defence in depth, no contradictory claims |
| C12 verification strategy | ~120 | 212 | rewrite: four-level status vocabulary, T1–T5 catalogues, evidence contract |
| C13 decisions | 101 | 1 278 | full rewrite: 8 ADRs × 12 sections, 36 alternatives, 51 not-executed criteria |
| C14 open questions | 80 | 101 | configurable retention, residual-risk register R1-R-01…06 |
| C15 Package D handoff | 148 | 372 | honest per-criterion status, publisher/consumer contracts, session prologue |
| C16 RP traceability | 51 | 371 | six matrices (18/20/27/71/8/conditions), ADR→RP mapping re-derived |
| C17 diagrams | 222 | 541 | 8 diagrams, standalone `.mmd` sources extracted |
| **C18 invariant matrix** | — | **150** | **new**: 71/71 invariants with one primary class each |
| EVIDENCE_MANIFEST.md | 44 | 78 | regenerated: 34 entries, hashes **and** sizes together |
| `diagram-01..08-*.mmd` | — | **8 files** | **new**: editable Mermaid sources |

Total Package C: **14 611 lines / 988 KB** across 20 specification artifacts, 8 diagram sources, 6 preserved review artifacts.

---

## 4. Architectural corrections

### 4.1 Tenant isolation (R1.1)

The pre-R1 design had one `AS RESTRICTIVE FOR ALL` policy per table and **zero** permissive policies package-wide. In PostgreSQL, permissive policies are OR-ed to grant and restrictive are AND-ed to narrow — with no permissive policy the result is default-deny, so `app_runtime` could read and write nothing, while the same document asserted that its six scenarios passed.

R1 replaces this with a per-table **pair**: `tenant_isolation_allow` (PERMISSIVE, `USING tenant_id = app.require_tenant_id()` / same `WITH CHECK`) and `tenant_isolation_hard` (RESTRICTIVE, `tenant_id IS NOT NULL`). Context binding is centralised in `app.bind_session(tenant, user, actor_type)` using `set_config(..., true)` so it vanishes at COMMIT under PgBouncer transaction pooling. `app.require_tenant_id()` **raises `42501`** rather than returning NULL, so an unbound session fails loudly instead of silently returning zero rows — which changes B09 scenario 4's expected outcome, deliberately and in writing.

Audit and outbox are no longer exceptions: both carry ENABLE + FORCE RLS. Cross-tenant publishing is confined to a `SECURITY DEFINER` `outbox.claim_batch()` owned by a `NOLOGIN outbox_definer` role and granted only to `outbox_publisher`; `app_runtime` gets `42501`. No application role holds `BYPASSRLS`. `app_runtime` lost `DELETE` on business tables (soft delete is an UPDATE) and holds INSERT/SELECT only on audit.

### 4.2 Outbox identity, ordering and crash recovery (R1.2)

The pre-R1 text claimed "immediate failover" while the poll predicate excluded `PROCESSING`, so a crash lost every claimed event. R1 fixes the mechanism and stops over-claiming:

- **Lease**: `claimed_at`, `claimed_by`, `locked_until`, `attempts`, `next_attempt_at`; poll predicate covers `PENDING` due for retry **or** `PROCESSING` with an expired lease; reclaim path specified.
- **Identity**: PK stays `(occurred_at, event_id)`; the document now states plainly that PostgreSQL cannot enforce a global unique `event_id` under this partitioning, and adds a non-partitioned `outbox.event_dedup (event_id PK)` written in the same transaction — `ON CONFLICT DO NOTHING`, zero rows ⇒ skip the outbox insert.
- **Ordering**: `outbox.aggregate_sequences` counter incremented under a row lock, `aggregate_seq` on the event row; monotonic and duplicate-free **by construction**, because the partitioned table cannot carry the unique constraint. Global cross-aggregate ordering is stated as *not* guaranteed.
- **Retry**: `attempts` increments only on failure; exponential backoff; at 5 attempts the row moves to `outbox_dead_letter` in the same transaction with `status='DEAD_LETTER'` as the single source of truth.
- **Retention**: partition detach/archive/drop with `outbox.partition_maintenance_log` so "archived" is a verifiable fact rather than prose.

Three designs were compared with explicit trade-offs (global-unique on an unpartitioned table / dedup side table [selected] / application-only dedup), plus a crash matrix covering four crash points.

### 4.3 Cross-workstream reconciliation performed by the architect

| Divergence | Resolution |
|---|---|
| C10's `outbox_events` still had the pre-R1 shape (`retry_count`, `event_version INT`, no lease/seq columns) while C08 had the corrected one | C10's block replaced with C08's authoritative DDL + 6 CHECK constraints; `partition_maintenance_log`, `event_dedup`, `aggregate_sequences` and the claimable/expired-lease indexes added |
| C04's publisher used `retry_count`/`lease_expires_at` and incremented attempts **at claim**, contradicting C08 and PC-OS-07 | guard trigger, `claim_batch` signature, claim predicate, outcome function, column-level GRANT and test expectation all rewritten to `attempts`/`locked_until`; attempts untouched at claim |
| C04 referenced `public.organizations` (does not exist) | corrected to `app.organizations` |
| C04's `ck_audit_actor_attribution` was looser than C09's (allowed SERVICE row with a user id, USER row with a service id) | C04 now reproduces C09's strict XOR; C09 owns the table DDL |
| C03 specified `app.workspaces` and `app.business_ownership` but C10 never created them | both added to C10 in dependency order (teams → workspaces → business_ownership → memberships) with their partial unique indexes |
| C07 referenced a new schema-registry table that existed nowhere | `app.document_class_schemas` added to C10 with a 9-class seed |
| C07's schema diagram still showed `ON DELETE CASCADE` to Document after the ownership decision | corrected to RESTRICT (the cross-aggregate case) |

### 4.4 Persistence completeness (R1.3, R1.4)

- **27/27 aggregates** carry full DDL (column, type, nullability, default, PK/FK, UNIQUE, CHECK, tenant key, deletion behaviour), in C03; C10 carries 84 CREATE TABLE in dependency order. `public.tenants` is defined **first**, closing the hole that made the whole thing unbuildable.
- **20/20 domains** are covered in a domain matrix, with seven explicit exclusions (payment execution, external event archive, regulatory catalogue, dashboards, knowledge-graph edges, inbound message bodies, binary content) rather than silence.
- **Ownership** is disambiguated: a 59-row table→owner index gives every table exactly one owning aggregate, so the "identity-only cross-aggregate reference" rule is now mechanically checkable.
- **Workspace and Business Ownership** exist as entities inside A-2 (not new aggregates — the count stays 27), with `owner_type`/`workspace_type`/`team_id` consistency CHECKs and one-personal-workspace-per-user uniqueness.
- **Referential integrity**: 28 CASCADE edges, each listed with the aggregate boundary that authorises it; Document→ExtractedData is RESTRICT with a four-step ordered erasure procedure, because those are separate aggregates by owner-approved ADR-P0.6-B-007.

### 4.5 Audit and immutability (R1.5)

The pre-R1 audit trigger dereferenced `OLD.id`/`NEW.id` against a schema whose PK convention is `<table>_id`, so it raised on first use on all five attached tables. R1 passes the PK column as `TG_ARGV[0]` and extracts it with `to_jsonb(OLD/NEW) ->> TG_ARGV[0]`. Actor attribution is mandatory through `ck_audit_actor_attribution` (USER ⇔ user id and no service id; SERVICE/WORKER ⇔ the reverse; neither is not representable). Tenant attribution is `COALESCE(row, session)` with mismatch rejection. `BEFORE TRUNCATE` statement triggers were added because row triggers do not fire on TRUNCATE — a hole in the pre-R1 immutability claim. Immutability now has four layers: triggers, revoked grants, statement triggers, and audit of the attempt.

### 4.6 Bootstrap (R1.6)

The corrupted literal `'''信::uuid` is gone; `grep -c "信"` across the package returns nothing. C10 is now an ordered, idempotent, single-transaction bootstrap with a statement-ID matrix (S1.1…S14.10), a dependency-ordered object list with one documented acyclic exception (`public.tenants.owner_user_id → public.users`, added after both exist), failure/recovery semantics, seed data, and verification queries that assert success. 84 CREATE TABLE statements, all syntactically valid PostgreSQL 17 as published.

---

## 5. Disposition matrix — all 40 findings

Legend: **R** = resolved in R1 documentation; **R\*** = resolved in documentation, behaviour still unexecuted (applies to all findings — nothing was executed); **N** = no change required beyond a declaration.

| # | Finding | Sev | Disposition | Resolution | Artifact / section |
|---|---|---|---|---|---|
| 1 | PC-TS-01 restrictive-only policy ⇒ deny-all | Crit | R* | Permissive + restrictive pair per table; execution semantics explained; six scenarios rewritten to match | C04 §4–§6, §9; C10 S11; C01 §6 |
| 2 | PC-TS-02 audit has no RLS, app role reads all tenants | Crit | R* | RLS ENABLE+FORCE on `audit.audit_records`; tenant policy for app role; bounded `platform_auditor` read; INSERT-only grant | C04 §9; C09 §3.4; C10 S11 |
| 3 | PC-OS-04 publisher crash strands events in PROCESSING | Crit | R* | Lease columns, expired-lease reclaim predicate + sweep, `attempts` on failure, crash matrix; the false failover claim withdrawn | C08 §2.1, §7; C10 S9; C04 §8 |
| 4 | PC-PI-01 13/20 domains untraced | High | R | 20-domain matrix; 7 exclusions justified | C03 §3 (EX-1…EX-7) |
| 5 | PC-PI-02 57/71 invariants untraced | High | R | New matrix: 71/71, one primary class each (60 DB / 7 app / 4 cross-domain / 0 legal) | C18 (new); C16 M4 |
| 6 | PC-PI-05 cross-aggregate CASCADE Document→ExtractedData | High | R | RESTRICT in C03, C05, C07; ordered erasure procedure; ADR-007 preserved | C05 §4; C03; C07 §2 |
| 7 | PC-PI-09 Workspace + Business Ownership absent | High | R | Both tables specified with B03-derived attributes, constraints and indexes | C03 §2.5; C10 S7.0a/S7.0b |
| 8 | PC-TH-02 "71 mapped" claim unsupported | High | R | Claim replaced by C18; C16 references it by ID range | C16 M4; C18 |
| 9 | PC-TH-04 no DDL for ~60/69 tables | High | R | 67 CREATE TABLE in C03, 84 in C10, `public.tenants` first; divergence register DV-01…DV-11 | C03 §7; C10; C15 §4 |
| 10 | PC-TS-03 outbox has no RLS, app role reads/writes all tenants | High | R* | RLS on outbox; tenant policy; DELETE removed; publisher path via definer function | C04 §10; C08; C11 |
| 11 | PC-TS-04 no publisher role; only viable path is forbidden one | High | R | `outbox_publisher` + `NOLOGIN outbox_definer` + `SECURITY DEFINER claim_batch`; login-role-policy alternative rejected with reasoning | C04 §8; C13 C-002 |
| 12 | PC-TS-05 actor context never set | High | R | `app.current_user_id` in `bind_session`; `ck_audit_actor_attribution`; trigger raises 42501 when unbound | C09 §4.1; C04 §7.1; C10 S6 |
| 13 | PC-TS-06 audit trigger uses non-existent `OLD.id` | High | R | `TG_ARGV[0]` + `to_jsonb() ->> TG_ARGV[0]`; per-table attachment with real PK; `22023` on bad argument | C09 §5; C10 S10.5 |
| 14 | PC-OS-05 idempotency unenforceable | High | R* | `outbox.event_dedup` written in the same tx; three-design trade-off; consumer dedup obligation stated | C08 §2.2, §3; C10 S9.4 |
| 15 | PC-OS-06 ordering unenforceable | High | R* | `aggregate_sequences` counter under row lock; `aggregate_seq` column; global ordering explicitly not guaranteed | C08 §2.3; C10 S9.5 |
| 16 | PC-OS-10 bootstrap DDL invalid | High | R | Corrupted literal removed; loop filtered on `tenant_id` presence; policies idempotent; entire file reissued | C10 (all) |
| 17 | PC-TH-01 degenerate ADR→RP mapping | Med | R | Re-derived: C-003 10→4 governing uses; C-005 0→1; RP-010/014/015 declared as having no governing ADR (G-1/G-3/G-4) | C16 M1 |
| 18 | PC-TH-03 "COMPLETE & VERIFIED" without execution | Med | R | Four-level vocabulary; per-artifact status table; no positive EXECUTION_VERIFIED anywhere | C12 §2; C16; C15 §10 |
| 19 | PC-TH-05 "25 soft-deletable" unenumerated/contradicted | Med | R | Exact enumeration: 21 roots + 5 children = 26 tables with `deleted_at`; 6 exempt; rule stated once | C02 §4.1; C03 §4 (SD-1/SD-2); C06 §2.2 |
| 20 | PC-TH-06 handoff omits publisher/consumer paths | Med | R | Publisher contract, consumer contract, session prologue, fail-closed table, testable outcomes | C15 §5–§6 |
| 21 | PC-TH-07 no ADR records rejected alternatives | Med | R | 36 alternatives with per-option rejection reasons; 12-section template per ADR | C13 (all) |
| 22 | PC-PI-03 four mutable aggregates lack `version` | Med | R | `version` on every mutable root including A-14/15/22/23; absent only on A-12/A-27 | C03 §4 (VC-1) |
| 23 | PC-PI-04 mixin applied to 4/27 | Med | R | Mixin split 21/6 with the rule that soft delete is an UPDATE that immutability triggers reject | C02 §4.1; C03 §4 |
| 24 | PC-PI-06 table ownership ambiguous | Med | R | 59-row table→owner index; 13 cross-referenced tables listed with referrers | C03 §2.3–§2.4 |
| 25 | PC-TS-07 immutability by trigger only | Med | R | Four layers: triggers, `REVOKE UPDATE/DELETE/TRUNCATE`, `BEFORE TRUNCATE` statement triggers, audit of attempts | C09 §2, §3.3, §4.4 |
| 26 | PC-TS-08 scenario 3 expects wrong SQLSTATE | Med | R | Corrected to 42501 `insufficient_privilege`; carried into the test catalogue | C04 §13.3; C12 T2.3 |
| 27 | PC-TS-09 personal-tenant 1:1 unenforced | Med | R | `CHECK (tenant_type IN …)`; one-personal-tenant-per-user and one-tenant-per-org uniqueness; platform singleton | C10 S5.1/S5.2; C03 |
| 28 | PC-TS-10 5-year retention hard-coded before L-006 | Med | R | Retention is a configurable parameter; no statutory figure asserted anywhere | C02 §5.2; C09 §6; C14 R1-R-05 |
| 29 | PC-OS-01 "validated JSONB" = object-ness only | Med | R | Document-class registry, `schema_version`, required-key trigger, confidence CHECK, explicit PII statement | C07 §3.1; C10 S7.0c |
| 30 | PC-OS-02 unguarded `::numeric` aborts extraction | Med | R | Cast guarded in a sub-transaction; failure degrades to NULL + human review | C07 §3.2 |
| 31 | PC-OS-07 retry counted on claim; no backoff; no automated DLQ | Med | R | `attempts` on failure only; exponential backoff with cap; single-transaction dead-letter move | C08 §7 |
| 32 | PC-OS-09 soft-delete coverage unenumerated; global vs tenant-scoped | Med | R | 28 partial unique indexes; tenant-scoped coverage enumerated; the two deliberate global keys (cadastral, INN) justified | C06 §2–§3 |
| 33 | PC-TH-08 ADR-C-008 is a deferral register, not a gate | Low | R | Restated as an enforceable gate with concrete blocking mechanism and verification criteria | C13 C-008 |
| 34 | PC-TH-09 manifest Size column stale (18/19) | Low | R | Manifest regenerated: 34 entries, hashes and sizes computed in one pass, 34/34 verified | EVIDENCE_MANIFEST.md |
| 35 | PC-TH-10 no standalone Mermaid sources | Low | R | 8 `.mmd` files created; C17 references them as editable source | C17; `diagram-01..08-*.mmd` |
| 36 | PC-TH-11 `public` vs `app` ownership ambiguity | Low | R | 24 of 27 aggregates in `app`; A-1/A-3 in `public`, A-27 in `audit`, with the normative rule | C02 §2.2 |
| 37 | PC-PI-07 comment contradicts DDL (cascade vs RESTRICT) | Low | R | Comment and DDL agree; the FK catalogue is the single source | C05 |
| 38 | PC-PI-08 deadlock guidance unactionable | Low | R | Replaced with: single-aggregate transactions by default; ascending `aggregate_id` ordering for multi-aggregate; no locks across HTTP; 40P01 = retry whole tx | C05 §9 |
| 39 | PC-OS-03 Tier-3 lacks uniqueness/CHECK/index | Low | R | Per-page uniqueness, confidence/page CHECKs, `field_key` and low-confidence indexes | C07 §6 |
| 40 | PC-OS-08 retention example drops non-existent partition | Low | R | Real partitions, retention mechanism named, archiving defined, maintenance log for verification | C08 §9 |

**Totals: 40/40 disposed. 3 Critical resolved, 13 High resolved, 16 Medium resolved, 8 Low resolved. Unresolved Critical: 0. Unresolved High: 0.**

---

## 6. Verification actually performed

| Check | Command | Result |
|---|---|---|
| RLS policy classes exist | `grep -c "AS PERMISSIVE"` / `"AS RESTRICTIVE"` | C04: 10 / 9 · C10: 4 / 4 |
| Corrupted literal removed | `grep -c "信" *.md` | 0 hits package-wide |
| Outbox correction present | `grep -c` on `event_dedup` / `aggregate_sequences` / `locked_until` / `attempts` / `partition_maintenance_log` | 20 / 18 / 17 / 38 / 11 |
| C03 aggregate coverage | script over headings | 27/27 (A-1…A-27) |
| C03 domain coverage | regex per domain ID | 20/20 |
| C03 DDL volume | `grep -c "CREATE TABLE"` | 67 |
| C10 DDL volume | `grep -c "CREATE TABLE"` | 84 |
| Table-set conformance C03 vs C10 | script diff | after fixes: C03 ⊆ C10 (no orphan specifications) |
| Invariant matrix | `grep -c "^| \*\*INV-"` | 71 rows; classes 60/7/4/0 = 71 |
| C16 matrices | counted rows | RP 18, domains 20, no "COMPLETE & VERIFIED" |
| ADR register | `grep -c "^### ADR-P0.6-C-00"` | 8; 36 alternatives; 51 NOT-EXECUTED criteria |
| No ADR approved | `grep "APPROVED"` in C13 | 4 hits, all negations |
| C07 FK alignment | `grep "ON DELETE"` | Document FKs RESTRICT; child FK CASCADE |
| C04↔C09 actor CHECK | manual diff | identical strict XOR |
| Diagram sources | `ls *.mmd \| wc -l` | 8 |
| Manifest integrity | independent recomputation | **34/34 verified** (20 spec + 8 mmd + 6 review) |
| SQL fence / dollar-quote balance | counted per file | balanced in C04, C08, C10, C11 |

## 7. Verification NOT performed

- No PostgreSQL instance was created; no `psql`, `createdb`, `pg_ctl`, Alembic or migration ran.
- No DDL was executed. No policy, trigger, partition, constraint or function was exercised.
- No RLS scenario was run. No outbox crash test was run. No bootstrap was run, not even once.
- Therefore **nothing in Package C is `EXECUTION_VERIFIED`**; the strongest available status is `SPECIFIED`. C12 §10 records this explicitly.

## 8. Residual risks (carried, not closed)

| ID | Risk |
|---|---|
| R1-R-01 | Nothing executed — all 40 resolutions are documentation-level. |
| R1-R-02 | `app.workspaces` / `app.business_ownership` are new in R1 and have no implementation precedent. |
| R1-R-03 | Outbox dedup/sequence correctness depends on the producer keeping three statements in one transaction; an ORM that decomposes it silently loses idempotency. |
| R1-R-04 | RLS correctness depends on every connection path calling `bind_session`; a bypass fails loudly but breaks the request. |
| R1-R-05 | Retention periods and D10/D16 rule parameters remain open pending L-001…L-007. |
| R1-R-06 | Per-event payload schemas for the ~20 B08 contracts are still unpublished — envelope only. |
| R1-R-07 | C03 and C10 both carry DDL; duplication is a drift vector. Register DV-01…DV-11 exists, but only an executed conformance test closes it. |
| R1-R-08 | C10 declares 47 tenant FKs with the implicit default (`NO ACTION`) where C03 declares `RESTRICT`; equivalent for non-deferred constraints, but should be normalised. |

## 9. Acceptance criteria

| # | Criterion | Met |
|---|---|---|
| 1 | All 40 findings have explicit dispositions | **yes** (§5) |
| 2 | All Critical findings corrected | **yes** (3/3) |
| 3 | All High findings corrected | **yes** (13/13) |
| 4 | No unresolved Critical or High remain | **yes** |
| 5 | All 27 aggregates have complete persistence specifications | **yes** (C03, 67 tables) |
| 6 | All 20 domains covered or justified exclusion | **yes** (20/20, 7 exclusions) |
| 7 | All 71 invariants have explicit classification | **yes** (C18, one class each) |
| 8 | Six tenancy scenarios coherent | **yes** (C04 §13, SQLSTATE-correct, fail-closed) |
| 9 | Audit and outbox isolation addressed | **yes** (RLS + definer function) |
| 10 | Outbox crash recovery fully specified | **yes** (C08 §7 + crash matrix) |
| 11 | Aggregate ownership constraints respected | **yes** (C05 FK catalogue, 28 CASCADE justified) |
| 12 | Bootstrap SQL syntactically reviewed | **yes** (by inspection; **not** by a server — see §7) |
| 13 | All eight ADRs contain meaningful alternatives | **yes** (36 alternatives) |
| 14 | All 18 principles traceable | **yes** (C16 M1) |
| 15 | Manifest hashes and sizes correct | **yes** (34/34 recomputed) |
| 16 | No implementation or DB operations occurred | **yes** (§10) |
| 17 | Project Memory synchronised | **yes** (§11) |

## 10. Confirmation of non-modification

- No database was created, connected to, or altered. No migration executed.
- No application source, backend, frontend or configuration changed.
- No `git add`, `commit`, `push`, `reset`, `checkout` or cleanup.
- No approved Package A or Package B artifact modified.
- No Package C ADR set to APPROVED/ACCEPTED/RATIFIED.
- The six pre-R1 review artifacts were not edited or deleted.

## 11. Next step

This report does **not** approve Package C and does not authorise Package D.

Recommended next action: a **second independent review**, scoped in slices rather than as one pass, because Package C has grown to 14 611 lines: (a) tenancy/RLS + audit, (b) outbox, (c) persistence + invariants, (d) ADR/traceability/handoff. That review must also require the executed evidence described in C12 §9 — bootstrap run, six RLS scenarios, outbox crash matrix, invariant spot checks — before any part of this package can move from `SPECIFIED` to `EXECUTION_VERIFIED`.
