# P0.6-C — Traceability & Package D Handoff Review

**Role:** Antigravity — Independent Principal Architect / Database Architecture Reviewer
**Package:** `pkg-database-002` (P0.6-C Database Architecture)
**Repository:** `/home/xiag/real-estate-os`
**Branch / Baseline:** `master` @ `faabf30fe6fead08088f83ba971ba4d154b3e109`
**Status:** INDEPENDENT REVIEW — FINDINGS (not approved)
**Date:** 2026-11-22
**Review mode:** Strict independent read-only. Hermes' verdict was not relied upon; every claim below was re-derived from the artifacts.

---

## 1. Scope and Method

Artifacts read in full or in the cited sections:

- `C13_DATABASE_DECISIONS.md` (ADR register, 8 ADRs)
- `C14_OPEN_QUESTIONS_AND_RISKS.md` (full)
- `C15_PACKAGE_D_HANDOFF.md` (full)
- `C16_RP_TRACEABILITY_MATRIX.md` (full)
- `C17_DATABASE_ARCHITECTURE_DIAGRAMS.md` (Mermaid block inventory)
- `EVIDENCE_MANIFEST.md` (checksums re-computed, sizes re-measured)
- `P0_6_C_DATABASE_ARCHITECTURE_REPORT.md` (full)
- Cross-checks against `docs/architecture/P0.6/B_DOMAIN/` B03, B04, B05, B07, B08 and `docs/principles/REGISTRY.md`

Commands actually executed (relevant extracts):

```
grep -rc "CREATE TABLE" *.md                  -> C08:4  C09:4  C11:1  (9 total, 0 in C03)
grep -ohE "\b(app|public|audit|outbox)\.[a-z_]+" C0*.md | sort -u | wc -l   -> 69 tables named
grep -ohE "INV[- ]?0[0-9]{2}" *.md | sed 's/ //' | sort -u | wc -l          -> 14 distinct invariants
grep -ohE "\bD([1-9]|1[0-9]|20)\b" *.md | sort | uniq -c                    -> D7,D8,D9,D10,D13,D16,D18 only
python3 sha256 re-computation over EVIDENCE_MANIFEST rows                    -> 19/19 hashes match
python3 size comparison vs manifest Size column                              -> 18/19 stale
grep -n "71" C16 -> "71 domain invariants mapped" claim
grep -E '^\| `(C[0-9]|P0_6)' EVIDENCE_MANIFEST.md | ... | sha256sum -c        -> all OK
```

No files were modified. No database connection was made. No git operation was performed.

---

## 2. Principle (RP) Traceability Assessment

### 2.1 Coverage count

`C16 §2` table contains one row per principle, RP-001 through RP-018, with a "Database Architectural Realization", primary artifact references, and an ADR reference. **Count verified: 18/18 rows present.**

### 2.2 Quality of the mapping — degenerate ADR referencing

Counting the ADR column across C16 §2:

| ADR referenced | Times used as governing decision |
|---|---|
| ADR-P0.6-C-003 (table-per-aggregate) | 10 of 18 principles |
| ADR-P0.6-C-002 (tenancy/RLS) | 2 |
| ADR-P0.6-C-007 (ledger/audit immutability) | 2 |
| ADR-P0.6-C-004 / -006 / -008 | 1 each |
| ADR-P0.6-C-001 / -005 | 0 (unreferenced from any principle row) |

A table-per-aggregate persistence decision is cited as the governing rationale for RP-010 (Knowledge Base), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control), RP-014 (Process Automation) and RP-015 (Management Transparency) — five principles whose substance (versioning, autonomy levels, approval gates, automation rules, analytics) is not addressed by that ADR at all. RP-003, RP-004, RP-005, RP-006 and RP-016 are legitimate structural citations; the other five are boilerplate.

**Verified finding PC-TH-01 (Medium):** RP coverage is present by row count but not by substance for five principles; ADR-P0.6-C-005 (outbox), the ADR that most directly serves RP-006/RP-018 event traceability, is referenced by no principle row.

### 2.3 The "71 invariants" claim

`C16 §3` line 50 states: "**Direct Database Invariants Enforced:** 71 domain invariants mapped to schema tables, check constraints, unique partial indexes, or PL/pgSQL triggers."
`C16 §3` line 51 then states: "**Traceability Status: COMPLETE & VERIFIED**."

Independently counted distinct invariant identifiers anywhere in Package C: **14**
(INV-008, 017, 021, 022, 027, 032, 033, 034, 038, 040, 041, 048, 049, 070).

Per-file distinct invariant counts: C01:3, C02:1, C03:2, C04:1, C06:7, C07:2, C09:2, C11:1, C12:6, C13:2, C15:1, C16:2, C17:1.

B05 defines INV-001 through INV-071. **57 of 71 invariants are never referenced by identifier anywhere in the database architecture**, therefore no per-invariant enforcement mechanism can be traced for them.

**Verified finding PC-TH-02 (High):** The claim "71 domain invariants mapped" is unsupported by the artifacts. Evidence: `C16_RP_TRACEABILITY_MATRIX.md` §3 (lines 50–51) versus a repo-wide identifier scan yielding 14 distinct INV IDs. Impact: the single most important acceptance criterion ("trace all 71 business invariants to an explicit enforcement strategy") is materially unmet, and the matrix asserts completion falsely. Remediation: either produce a per-invariant table (INV-001…INV-071 → table.column / CHECK / partial unique index / trigger / RLS / application gate) or restate the claim as the true count. Owner decision required: no (defect correction), yes if the owner chooses to accept partial traceability as sufficient.

### 2.4 "COMPLETE & VERIFIED" without verification

`C12 §1` correctly states: "Database correctness cannot be verified by documentation alone." No disposable instance was created, no DDL executed, no test run in this package. `C16 §3` nonetheless labels traceability "COMPLETE & VERIFIED".

**Verified finding PC-TH-03 (Medium):** A verification status is asserted without any executed verification, contradicting C12 and RP-018. Impact: downstream readers (Package D, owner) will treat unexecuted design as verified. Remediation: change to "SPECIFIED — NOT EXECUTED (verification deferred to Package D/E test execution)".

---

## 3. Package D Handoff Assessment (`C15`)

### 3.1 Strengths (genuine)

- §3.1 uses `set_config('app.current_tenant_id', :tenant_id, true)` — the `true` third argument is transaction-local, which is the correct pattern under PgBouncer transaction pooling (cross-checked with C02 §RLS and C04 §2.1 — the setting name is consistent across C01, C02, C04, C09: `app.current_tenant_id`).
- §3.2 mandates outbox insertion inside the same transaction as the aggregate write — consistent with ADR-P0.6-C-005 and B-ADR-004.
- §3.3 optimistic concurrency uses a `version` column, and `C03` §23 does declare `version INT NOT NULL DEFAULT 1` on mutable roots — the contract is backed by the design (spot-checked in 11 aggregate blocks).
- §4 prohibitions (no BYPASSRLS in app code, no 2PC, no ledger/audit mutation, no L5 autonomy, no re-introduction of migrations 001–068) faithfully restate the owner-approved constraints.

### 3.2 Defects

**Verified finding PC-TH-04 (High): handoff checklist asserts physical completeness that does not exist.**
`C15 §5` marks "All 27 aggregates mapped with column types — COMPLETE | C03". C03 does contain 27 aggregate sections, but it contains **zero `CREATE TABLE` statements** (repo-wide count: 9 CREATE TABLE, all in C08/C09/C11). Approximately 60 of the 69 table names referenced across Package C have no DDL. `public.tenants` — the FK target of every tenant-scoped table and the root of the whole tenancy model (`C03` §21) — has no `CREATE TABLE` anywhere in the package.
Impact: Package D cannot generate the canonical baseline migration without inventing table definitions, default expressions, constraint names and ownership. The handoff is therefore a logical contract, not an implementable physical specification.
Remediation: publish the full DDL set (or explicitly down-scope Package C to "logical + column contract" and move DDL authoring into a named, authorized Package C2/D deliverable).
Owner decision required: **yes** — this is a scope question about what Package C is contractually obligated to deliver.

**Verified finding PC-TH-05 (Medium): "25 soft-deletable aggregates" is never enumerated and contradicts C03.**
`C15 §3.4` requires soft-delete filters "across the 25 soft-deletable aggregates"; `C06 §2` and the report §2 repeat the number. Measured in C03: `deleted_at` appears in only **4 of 27** aggregate column definitions (A-1, A-2, A-7, A-8). `C02 §4.1` separately declares a universal "Standard Audit & Lifecycle Mixin" containing `deleted_at` for "every tenant-scoped entity in schema `app`" — but C03, the artifact the handoff cites as the column-level authority, never applies that mixin and omits `deleted_at` on 23 aggregates. Neither document states which 25 tables are soft-deletable, and the two excluded aggregates are never named.
Impact: Package D cannot know which tables must filter `deleted_at`; the count has no traceable derivation; and the read path contract in C15 §3.4 is unverifiable against the schema.
Secondary conflict surfaced by the same mixin: if `deleted_at` is universally applied as C02 §4.1 states, it lands on `app.ledger_entries` (A-12) and `audit.audit_records` (A-27), where soft delete is an `UPDATE` and would collide with the append-only/immutability triggers specified in C09 and C10 (`trg_ledger_entries_immutable BEFORE UPDATE OR DELETE`).
Remediation: publish the enumerated soft-deletable aggregate list, apply the mixin consistently in C03, and explicitly exempt the immutable ledger and audit aggregates from the mixin.

**Verified finding PC-TH-06 (Medium): handoff omits the two runtime paths most likely to break isolation.**
C15 specifies the HTTP request path (§3.1) but says nothing about (a) the outbox publisher worker, which must read and update `outbox.outbox_events` across all tenants, and (b) the Celery/asyncio consumer path referenced in its own §2 matrix ("Background Celery/asyncio worker polling SKIP LOCKED"). C04's role matrix defines no publisher role and no policy for cross-tenant worker access.
Impact: the first backend implementation of the publisher will be forced to choose between using a BYPASSRLS role (which C15 §4.1 forbids) or reading nothing (because the RLS policy denies all). Handoff gap, not a documentation nicety.
Remediation: define the publisher role, its grants, its explicit RLS exemption, and the compensating controls (dedicated worker schema, no PII projection, tenant-pinned fan-out).

### 3.3 Handoff readiness verdict

`C15` is a good runtime-contract document. It is **not** a ready implementation handoff for a schema that does not yet exist in DDL form, and its checklist overstates completeness.

---

## 4. ADR Quality Review (`C13`)

All 8 ADRs are `PROPOSED`; the header states "Neither Hermes nor Antigravity can approve these decisions on behalf of the owner" — governance is correct and this review does not change any ADR status.

| ADR | Context | Decision | Consequences | Alternatives | Trade-off disclosed | Verdict |
|---|---|---|---|---|---|---|
| C-001 PG17 / clean baseline | yes, cites block-003 | yes | yes | **absent** | partial | ADEQUATE — but see PC-TH-04: "greenfield baseline constructs the complete schema" is aspirational, no DDL exists |
| C-002 single schema + RLS + personal tenants | yes | yes | yes | **absent** | partial | ADEQUATE with defect — see tenancy review (restrictive-only policy) |
| C-003 table-per-aggregate, identity-only FKs | yes | yes | yes | **absent** | partial | ADEQUATE |
| C-004 hybrid extracted data | yes | yes | yes | **absent** | partial | ADEQUATE — see storage review for JSONB validation depth |
| C-005 partitioned outbox | yes | yes | yes | **absent** | partial | INCOMPLETE — no alternatives, and idempotency/ordering claims unenforced (see storage review) |
| C-006 partial unique indexes | yes | yes | yes | **absent** | partial | DEFECTIVE as applied — see PC-TH-05 / PC-OS soft-delete contradiction |
| C-007 immutable ledger + append-only audit | yes | yes | yes | **absent** | partial | ADEQUATE (trigger + grant model present) |
| C-008 legal gates L-001..L-007 | yes | yes | yes | **absent** | partial | ADEQUATE as a deferral mechanism |

**Verified finding PC-TH-07 (Medium):** Not one of the 8 ADRs records rejected alternatives. The Package A/B ADR convention (used in A11 and B16) requires "Options considered / Alternatives rejected". Every Package C ADR has Context, Decision, Consequences, Status only. Impact: the owner is asked to approve eight decisions with no documented alternative or explicit trade-off, which weakens the approval basis and makes later reversal reasoning impossible. Remediation: add "Alternatives considered / rejected / why" to each ADR before owner decision.

**Verified finding PC-TH-08 (Low):** ADR-P0.6-C-008 is labelled a decision but is a deferral register (L-001..L-007 with no design change beyond "store neutrally"). It should either be reclassified as a constraint/register or specify the concrete enforcement that makes D10/D16 implementation impossible until legal sign-off. As written, C14 §2 mitigations (e.g. `is_advisory = true`) are ordinary columns that no constraint prevents an implementer from ignoring.

---

## 5. Internal Reference, Diagram and Manifest Integrity

**PC-TH-09 (Low) — Manifest Size column is stale, hashes are sound.**
Re-computed all 19 SHA-256 values: **19/19 match**. But the Size (Bytes) column disagrees with the actual file size for **18 of 19** artifacts, e.g. C03 declared 19,842 bytes / actual 39,649; C01 declared 6,554 / actual 10,865; C16 declared 5,890 / actual 5,460. The manifest's own verification command does work (`sha256sum -c` returned OK for every row), so integrity is intact — the defect is that the size column was captured before the documents were finalised, which is itself evidence the manifest was not regenerated after the last edits. Remediation: regenerate size+hash together.

**PC-TH-10 (Low) — No standalone Mermaid sources.**
Report §3 and C17 claim "6 editable Mermaid diagrams". C17 embeds 6 valid blocks (first lines: `flowchart TD`, `sequenceDiagram`, `erDiagram`, `sequenceDiagram`, `flowchart LR`, `flowchart TD` — all directives valid). But `ls *.mmd` returns nothing: Packages A and B shipped `diagram-NN-*.mmd` files, Package C does not. "Editable source" is only true inside a 9.9 KB markdown file; the package breaks the established convention and the manifest therefore has no diagram entities.

**PC-TH-11 (Low) — Namespace ambiguity between `public` and `app`.**
C02 §2.2 states the `app` schema "hosts all 27 domain aggregates", but C03 §21 places A-1 (User) in `public.users`, A-3 (Tenant) in `public.tenants`, A-27 (AuditRecord) in `audit.audit_records`, and C06 creates `public.users` indexes. Only 24 aggregates are actually in `app`. The schema strategy text and the aggregate mapping disagree and no document states the authoritative rule for "which schema owns which aggregate".

---

## 6. Findings Summary (this artifact's scope)

| ID | Severity | Subject | Owner decision required |
|---|---|---|---|
| PC-TH-01 | Medium | RP coverage present by row, degenerate for ≥3 principles; ADR-C-005 unreferenced | no |
| PC-TH-02 | **High** | "71 invariants mapped" unsupported — 14 of 71 referenced | no (yes if partial trace accepted) |
| PC-TH-03 | Medium | "COMPLETE & VERIFIED" asserted with zero executed verification | no |
| PC-TH-04 | **High** | No DDL for ~60/69 tables incl. `public.tenants`; handoff checklist claims COMPLETE | **yes** (scope of Package C) |
| PC-TH-05 | Medium | "25 soft-deletable aggregates" contradicts C03 (4) and is unexplained | no |
| PC-TH-06 | Medium | Publisher/consumer role and RLS exemption undefined in handoff | no |
| PC-TH-07 | Medium | No ADR records rejected alternatives (all 8) | no |
| PC-TH-08 | Low | C-008 is a deferral register, not an enforceable gate | no |
| PC-TH-09 | Low | Manifest Size column stale (18/19); hashes 19/19 correct | no |
| PC-TH-10 | Low | No `.mmd` sources; diagrams embedded only | no |
| PC-TH-11 | Low | `public` vs `app` schema ownership ambiguity for A-1/A-3/A-27 | no |

Critical: 0. High: 2. Medium: 5. Low: 4.

## 7. Verdict for this scope

**CONDITIONAL PASS** — traceability and handoff are structurally present and the runtime contracts are sound, but the invariant trace is false as stated (PC-TH-02) and the handoff is not implementable as a physical specification (PC-TH-04). Package D cannot start from C15 alone.
