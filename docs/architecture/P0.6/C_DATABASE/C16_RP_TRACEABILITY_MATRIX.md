# C16 — RP Traceability Matrix (Six Matrices)

**Package:** P0.6-C — Database Architecture  
**Artifact:** C16  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — SPECIFIED, NOT EXECUTED (not reviewed after R1, no owner decision recorded)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x  
**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. Purpose, Method and the One Status Claim

### 1.1 What this artifact is

C16 is the **traceability authority** for Package C. It does not design anything and it does not restate
any other artifact's content. It publishes **six explicit matrices** that answer six different questions,
each row of which points at the artifact and section that owns the answer:

| # | Matrix | Question it answers | Rows | Cross-reference authority |
|---|---|---|---|---|
| M1 | §2 RP → database | Is each of the 18 permanent principles realised in the physical design, by which object, decided by which ADR, and provable by which test? | 18 | `docs/principles/REGISTRY.md`; C01–C11; C13; C12 |
| M2 | §3 Domains | Is each of the 20 domains (D1–D20) persisted, and where is its domain→aggregate→table row? | 20 | C03 §3.1 |
| M3 | §4 Aggregates | Is each of the 27 aggregates mapped, who owns its tables, and which invariants attach to it? | 27 | C03 §2.2 / §2.3; C18 §2 |
| M4 | §5 Invariants | Are all 71 invariants classified, and where is each class's ID range? | 4 + total | **C18 §2** (authority — not restated here) |
| M5 | §6 ADRs | Does each of the 8 decisions exist, and which principles does it actually decide? | 8 | C13 |
| M6 | §7 Package B conditions | Is every condition carried into Package C addressed somewhere identifiable? | 4 + 7 (+ `block-007` register) | C00; C03/C04/C06/C07/C08/C09/C11/C14; C13 |

Two rules govern the whole document:

1. **Point, do not copy.** Where another artifact owns the content — C18 for invariants, C03 for domain and
   aggregate rows, C12 for tests — C16 gives the reference, not a second version of it. A second version
   is how the pre-R1 matrix came to assert 71 mapped invariants while the package named 14 (PC-TH-02).
2. **No row may claim a status it cannot evidence.** See §1.2.

### 1.2 Status vocabulary (C12 §2, normative here)

Every matrix carries a status column using only the four C12 §2 values:

| Status | Meaning | Why any C16 row would carry it |
|---|---|---|
| `DOCUMENTED` | Described in prose only; nothing precisely specified. | Not used in C16 — every row points at a specification. |
| `SPECIFIED` | Precise, checkable specification exists and has never been run. | **The status of every traceability row in this artifact.** |
| `REVIEWED` | An independent reviewer examined the specification against its baselines and recorded findings. | Not awardable here: the only independent review (`ev-018`) examined the **pre-R1** package and returned FAIL. |
| `EXECUTION_VERIFIED` | Behaviour observed on a real PostgreSQL instance with captured output. | Not awardable here: no instance has been created, no DDL parsed by a server, no policy exercised (C12 §10). |

**SPECIFIED, NOT EXECUTED.** No database has been created for Package C. No `CREATE TABLE`, `CREATE
POLICY`, `CREATE INDEX`, trigger or partition in this package has ever been executed. Every traceability
statement below is therefore a **claim about a specification**, and the honest maximum for the whole
document is `SPECIFIED`. The pre-R1 completion claim recorded as PC-TH-03 is withdrawn; there is no
completion claim in this revision in any wording.

### 1.3 What C16 does not claim

- It does not claim a principle is *satisfied at runtime*. It claims a principle has a specified
  realisation, a specified governing decision and a specified test.
- It does not claim RP implementation status. `REGISTRY.md` owns implementation status (RP-016/RP-018 are
  `PLANNED` there; that is a implementation-layer statement, not a database-design statement).
- It does not claim the 71 invariant verification methods have been executed. They have not; C18 §4 says
  so and §8 G-5 below records the residual test-catalogue gap.
- It does not claim any ADR has been decided by the owner. All eight Package C ADRs remain `PROPOSED` (C13 §1.1).

---

## 2. Matrix M1 — 18 Principles → Database Realisation

### 2.1 The matrix

`Governing ADR` = the decision whose **Decision** section contains the rule that makes this principle's
persistence shape what it is. `Structural ADRs` = decisions that constrain the same objects without
deciding this principle's substance. This split is the fix for **PC-TH-01**: the pre-R1 matrix cited
`ADR-P0.6-C-003` (table-per-aggregate) as the governing rationale for 10 of 18 principles, including five
whose substance that ADR does not address.

| RP | Principle (REGISTRY.md) | Concrete database realisation | Specified by | Governing ADR | Structural ADRs | Verification test (C12) | Status |
|---|---|---|---|---|---|---|---|
| **RP-001** | Unified Platform | One PostgreSQL 17 cluster; schemas `public`, `app`, `outbox`, `audit`; one baseline `001_canonical_schema_baseline` creating 59 aggregate-owned tables + outbox/audit objects + roles/policies; no legacy chain | C01 §2; C02 §2; C10 §5; C13 C-001 | **C-001** (engine + single baseline = one data store) | — | T1.1, T1.2 | `SPECIFIED` |
| **RP-002** | Multi-level Market Audience | `public.tenants.tenant_type` CHECK `('AGENCY','INDEPENDENT_REALTOR','PLATFORM')`; `ck_tenants_owner_shape`; partial uniques `ux_tenants_one_per_organization`, `ux_tenants_one_personal_per_user`, `ux_tenants_single_platform`; no schema branching per tenant type | C04 §1, §2; C03 A-3 | **C-002** (personal tenants first-class, `F-MED-01`) | C-001, C-003 | T2.5 | `SPECIFIED` |
| **RP-003** | Unified Data Model | `<singular_table>_id` UUID PK convention; `timestamptz`; `created_by`/`updated_by`; `version INT NOT NULL DEFAULT 1` on 25 roots + `app.chart_of_accounts`; `deleted_at` on 26/59 tables per SD-1/SD-2/VC-1 | C02 §4; C03 §4.1–§4.4, §7 | **C-003** (one table per aggregate, standard key/version token) | C-001, C-006 | T4.1, T4.2 | `SPECIFIED` |
| **RP-004** | Relationship Management | `app.relationships` (`agent_user_id`, `client_id` both `NOT NULL FK RESTRICT`); `app.interactions.relationship_id FK RESTRICT`; partial unique `uq_relationship_active_owner`; `app.clients.qualification_status` + `app.client_qualification_history` | C03 A-4/A-6; C06 §3 | **C-003** (A-4/A-6 own roots, identity-only refs) | C-001 | T4.2, T4.10 | `SPECIFIED` |
| **RP-005** | Property Management | `app.properties` (`cadastral_number`, `status` CHECK); `app.listings`; `app.cadastral_references`; `app.property_rights`; `uq_properties_cadastral` (`WHERE cadastral_number IS NOT NULL AND deleted_at IS NULL`); `pg_trgm` address indexes | C03 A-7, §5.4; C06 §2, §4 | **C-003** (property/listing roots, intra-CASCADE / cross-RESTRICT) | C-006, **C-001** | T4.3, T4.4 | `SPECIFIED` |
| **RP-006** | Transaction Lifecycle Management | `app.deals.deal_stage`/`deal_state` CHECK enums; `app.deal_stage_transitions` reference table + `app.fn_deal_stage_transition` trigger; `app.deal_parties`; `app.deal_workflow_instances` (process ref identity-only); every transition emits an outbox event with `aggregate_seq` | C03 A-8, §7; C08 §2.3, §5; C06 §6 | **C-005** (durable, ordered event per state change) | C-003 (aggregate shape), C-006 | T3.8, T4.10 | `SPECIFIED` |
| **RP-007** | Document Management & Intelligence | `app.documents.lifecycle_state` + `fn_document_lifecycle_transition`; `app.document_versions` immutable (`fn_document_versions_immutable` + `REVOKE UPDATE,DELETE`); `app.document_access_grants`; extraction in A-10 under the three-tier model | C03 A-9; C07 §2; C09 §2; C05 §4.2 (corrected A-9→A-10 edge) | **C-004** (extraction topology: typed cols + validated JSONB + field items) | C-003 (document aggregate; B-007 separation) | T4.10 | `SPECIFIED` |
| **RP-008** | Financial Accounting | `app.ledger_entries` (append-only, no `version`/`deleted_at`) + `app.posting_legs` + `app.chart_of_accounts`; `fn_prevent_ledger_mutation`; deferred debit=credit constraint trigger; `uq_ledger_intent_posting`; `reverses_entry_id` self-FK; `REVOKE UPDATE,DELETE` | C03 A-11/A-12; C09 §3; C06 §6 | **C-007** (privilege + trigger immutability, reversal-only) | C-003 | T4.5, T4.7 | `SPECIFIED` |
| **RP-009** | Russian Legal & Regulatory Alignment | Typed tier-1 columns `cadastral_number`, `inn`, `kpp`, `ogrn`, `snils`, `contract_date`, `notary_registration_number`; `ru_RU.UTF-8` collation; `pg_trgm`; `app.tax_regimes` + `uq_active_org_tax_regime`; L-001…L-007 gates as deferrals, not tables | C07 §2–§3; C02; C03 A-13; C14 §2 | **C-008** (alignment claimed only where validated) | C-004 (typed columns), C-003 | T4.10 | `SPECIFIED` |
| **RP-010** | Unified Knowledge Base | `app.knowledge_articles` (`tenant_id NOT NULL` + RLS); `app.knowledge_revisions` immutable via `fn_knowledge_revisions_immutable`; nullable `embedding_vector JSONB`; no graph-edge table (EX-5) | C03 A-21; C06 §3 | **NONE — no Package C ADR decides this** (gap G-1) | C-003 (structural), C-006, C-007 (immutability pattern only) | T4.10 | `SPECIFIED` |
| **RP-011** | Intelligent Analysis & Risk Detection | `app.compliance_check_results.is_advisory` `NOT NULL DEFAULT true` + `CHECK (is_advisory = true)`; `app.risk_scores.is_advisory` CHECK; `factors`/`model_version` columns; append-only, no `deleted_at` | C03 A-14/A-15; C14 §2; C06 §6 | **C-008** (advisory-only is a constraint, not a convention) | C-003 | T4.10 | `SPECIFIED` |
| **RP-012** | Hybrid AI Autonomy | `app.ai_actions.autonomy_level` CHECK `IN ('L0'…'L5') NOT NULL`; `app.ai_agents.policy_id` FK → `app.ai_policies`; `app.ai_approval_gates` | C03 A-19/A-20; C18 INV-048/049 | **ADR-P0.6-B-005** (upstream Package B decision, owner-decided 2026-11-22: L0–L5 enforced at domain level) — **no Package C ADR** (gap G-2) | C-003 (structural) | T4.10 | `SPECIFIED` |
| **RP-013** | Human Control & Accountability | `app.ai_approval_gates.decided_by` FK + decision; CHECK rejecting `L5` for consequential `action_type` (INV-049); `ck_audit_actor_attribution`; `actor_user_id`/`actor_type` mandatory; audit attribution guard rejects a write with no bound user | C03 A-19; C09 §4.1, §5; C18 INV-049/050/051 | **C-007** (attribution + immutability of the evidence of who acted) | C-008 (human-only reporting), C-003 | T4.8, T4.10 | `SPECIFIED` |
| **RP-014** | Business Process Automation | `app.process_definitions` + `stage_definitions` (≥1 stage, deferred trigger `fn_require_process_stage`); `app.sla_definitions.stage_id NOT NULL`; `app.automation_rules.rule_type` CHECK excluding AI model invocation; `app.feature_flags` + dispatcher short-circuit | C03 A-16/A-18; C18 INV-043/045/046 | **NONE — no Package C ADR decides this** (gap G-3) | C-003 (structural) | T4.10 | `SPECIFIED` |
| **RP-015** | Management Transparency | `app.metrics` (`tenant_id NOT NULL` + RLS; unique tenant/code/period; `calculated_at`; snapshot id recorded; no `deleted_at`); B-tree/BRIN index coverage; no report-definition table (EX-4) | C03 A-22; C06 §3, §5 | **NONE — no Package C ADR decides this** (gap G-4) | C-006 (uniqueness under supersede) | T4.10 | `SPECIFIED` |
| **RP-016** | Business-Domain Extensibility | Table-per-aggregate: 59 tables / 27 owners, exactly one owner each; identity-only cross-aggregate FKs `ON DELETE RESTRICT`; tenant-composite FK pairs; adding an aggregate adds tables without altering another aggregate's columns | C03 §2.1–§2.4, §5.4; C05 §1.3, §2.1, §6.2 | **C-003** (identity-only refs make extraction a wiring change) | C-001 (baseline generated from the catalog) | T1.1, T4.2 | `SPECIFIED` |
| **RP-017** | Security and Tenant Isolation | Per tenant-scoped table: `tenant_isolation_allow` (PERMISSIVE) + `tenant_isolation_hard` (RESTRICTIVE), `ENABLE`+`FORCE ROW LEVEL SECURITY`; `app.bind_session(...)` transaction-local `set_config(..., true)`; `require_tenant_id()` raising `42501`; closed `NOINHERIT` role set; one bounded `platform_auditor` read | C04 §2–§8, §10; C11 §2–§4 | **C-002** (isolation mechanism, fail-closed context, role set) | C-003 (tenant-composite keys close the RI bypass), C-001 | T1.4, T1.5, T2.2, T2.3, T2.4, T2.9 | `SPECIFIED` |
| **RP-018** | End-to-End Traceability | `created_by`/`updated_by`/`version` on mutation paths; `audit.audit_records` partitioned, `tenant_id NOT NULL`, immutable (`fn_prevent_audit_tampering`), `entity_id` PK-indirection contract; one event per state change with monotonic `aggregate_seq` and retention log | C02 §4; C09 §4–§5; C08 §1.2, §2.3 | **C-007** (attributed, tamper-proof evidence) | C-005 (event trail), C-006 (archival preservation) | T2.9, T4.6, T4.8, T4.9 | `SPECIFIED` |

### 2.2 ADR distribution — the PC-TH-01 arithmetic, before and after

| ADR | Pre-R1 rows citing it as governing | Post-R1 governing | Post-R1 structural-only | Change and reason |
|---|---|---|---|---|
| C-001 | 1 (RP-001) | RP-001 | RP-003, RP-005, RP-016, RP-018 | unchanged as governing; now also declared where it is only a precondition |
| C-002 | 2 (RP-002, RP-017) | RP-017, RP-002 | RP-018 | unchanged; RP-018's isolation dependency declared as structural |
| C-003 | **10** | RP-003, RP-004, RP-005, RP-016 (4) | RP-006, RP-007, RP-010, RP-012, RP-014, RP-017 | 6 citations removed: the ADR decides persistence *shape*, not knowledge versioning, autonomy levels, approval gates, automation rules or analytics |
| C-004 | 1 (RP-007) | RP-007 | RP-009 | unchanged |
| C-005 | **0** | RP-006 | RP-018 | previously unreferenced; now governs the transaction-lifecycle event trail and supports traceability |
| C-006 | 0 | **none (mechanism ADR)** | RP-003, RP-005, RP-010, RP-018 | stated plainly: C-006 decides a uniqueness technique, never a principle's substance (see §2.3) |
| C-007 | 2 (RP-008, RP-018) | RP-008, RP-013, RP-018 | — | RP-013 added on substance (`ck_audit_actor_attribution` is what makes human action attributable) |
| C-008 | 2 (RP-009, RP-011) | RP-009, RP-011 | RP-013 | unchanged; human-review gate declared as structural for RP-013 |
| ADR-P0.6-B-005 | 0 | RP-012 | — | upstream owner-decided record; Package C has no autonomy ADR |
| none | 5 (RP-010/012/013/014/015) | RP-010, RP-014, RP-015 | — | **3 declared gaps instead of a false citation** |

### 2.3 Three principles with no governing Package C ADR — declared, not disguised

PC-TH-01's root cause was not a missing row; it was a citation manufactured to fill a row. This revision
keeps the rows and states the absence:

- **RP-010 (Unified Knowledge Base)** — no ADR in C13 discusses knowledge storage. C-003 fixes *how* the
  table is shaped; nothing decides *that* knowledge is article+revision with immutable revisions. The
  rule is specified in C03 A-21 and enforced in C18 INV-054/056, with no decision record behind it.
- **RP-014 (Business Process Automation)** — no ADR discusses process definitions, SLA rules or
  feature-flagged automation. C-003 again only fixes the table shape.
- **RP-015 (Management Transparency)** — no ADR discusses metrics. Determinism (INV-058) is
  `APPLICATION_ENFORCED` and has no decision record either.
- **RP-012 (Hybrid AI Autonomy)** sits one level up: `ADR-P0.6-B-005` (owner-decided, Package B) decides that L0–L5
  is enforced at domain level, and Package C realises it as a CHECK constraint. That is a genuine
  governing decision — but it is not a Package C ADR, and C16 says so rather than borrowing C-003.
- **C-006 governs no principle outright.** It decides partial-unique-index strategy and which aggregates
  may soft-delete. It is cited as structural in four rows and governs `F-LOW-B02` in M6. Manufacturing a
  principle row for it would repeat the PC-TH-01 defect in the opposite direction.

---

## 3. Matrix M2 — 20 Domains → C03 Domain Row

Every domain below points at its row in **C03 §3.1** (the 20-row domain → aggregate → table matrix). C16
adds no table list of its own; the `C03 row` column is the reference, and the realisation column names only
the aggregate(s) and table count so the pointer is checkable.

| D | Domain | Type | Aggregate(s) | Tables | **C03 §3.1 row** | Declared exclusion (C03 §3.2) | Status |
|---|---|---|---|---|---|---|---|
| D1 | Identity, Accounts & Access | Core | A-1 | 5 | `D1` | — (auth events → A-27 via S5) | `SPECIFIED` |
| D2 | Organizations, Agencies & Teams | Core | A-2 (+A-3) | 6 | `D2` | branding assets in object storage | `SPECIFIED` |
| D3 | CRM & Relationship Management | Core | A-6 | 2 | `D3` | *Contact* not a table; modelled in A-5/A-6 | `SPECIFIED` |
| D4 | Clients & Counterparties | Core | A-4, A-5 | 4 | `D4` | consent/DSAR artefacts in A-24 + A-27 | `SPECIFIED` |
| D5 | Property & Listing Management | Core | A-7 | 4 | `D5` | photos/plans are S3 objects referenced by A-9 | `SPECIFIED` |
| D6 | Deal & Transaction Management | Core | A-8 | 3 | `D6` | no `deal_events` table (outbox + A-27) | `SPECIFIED` |
| D7 | Document Management | Core | A-9 | 3 | `D7` | **EX-7** binary content (S3/MinIO) | `SPECIFIED` |
| D8 | Document Intelligence & OCR | Core | A-10 | 2 | `D8` | **EX-7**; provider transcripts not persisted | `SPECIFIED` |
| D9 | Financial Accounting | Core | A-11, A-12 | 4 | `D9` | **EX-1** payment execution (no table) | `SPECIFIED` |
| D10 | Russian Tax & Regulatory Support | Core | A-13 (+A-14) | 1 | `D10` | **EX-3** regulatory catalog (L-001…L-007 gates) | `SPECIFIED` |
| D11 | Business Process Management | Core | A-16, A-17 | 4 | `D11` | live workflow state owned by A-8 (identity-only) | `SPECIFIED` |
| D12 | Workflow Automation | Core | A-18 | 2 | `D12` | rule simulation runs not persisted | `SPECIFIED` |
| D13 | AI Agents & AI Operations | Core | A-19, A-20 | 4 | `D13` | no vector/embedding table (A-21 column) | `SPECIFIED` |
| D14 | Knowledge Management | Core | A-21 | 2 | `D14` | **EX-5** knowledge-graph edges | `SPECIFIED` |
| D15 | Analytics & Reporting | Core | A-22 | 1 | `D15` | **EX-4** dashboards/report definitions | `SPECIFIED` |
| D16 | Risk Detection & Compliance | Core | A-14, A-15 | 2 | `D16` | model binaries/weights not persisted | `SPECIFIED` |
| D17 | Communications & Notifications | Shared Platform | A-23 | 1 | `D17` | **EX-6** inbound bodies/message threads | `SPECIFIED` |
| D18 | Tasks, Activities & Calendar | Shared Platform | A-24 | 3 | `D18` | no calendar-event table (`task_reminders` + `due_date`) | `SPECIFIED` |
| D19 | External Integrations | Core | A-25 | 1 | `D19` | **EX-2** external event archive; **EX-1** payment | `SPECIFIED` |
| D20 | Platform Administration & Governance | Core | A-3, A-26, A-27 (+ `public.system_settings`, infrastructure) | 4 | `D20` | governance policy is code + ADRs, not rows | `SPECIFIED` |

**Count: 20/20 rows, 20/20 pointing at an existing C03 §3.1 row, 0 domains wholly unpersisted.** The seven
exclusions above are C03's declared exclusions with reasons, not omissions. The pre-R1 defect (PC-PI-01:
13/20 domains had no traceback) is closed by C03 §3.1; C16 verifies the pointer exists, it does not
duplicate the table lists.

---

## 4. Matrix M3 — 27 Aggregates → C03 Ownership Row

`C03 §2.2` row = the aggregate's ownership row; `C03 §2.3` = the 1..59 table index rows owned by it (the
mechanically checkable "exactly one owner per table" set). `C18 INV` is the **ID range** of invariants whose
`Aggregate` column names this aggregate — statements, classes and mechanisms are **not** restated here; see
C18 §2. `del/ver` are C03 §2.2's soft-delete and optimistic-concurrency decisions.

| A | Aggregate | Root table | # owned | **C03 §2.2 / §2.3 rows** | del/ver | **C18 INV (IDs)** | Status |
|---|---|---|---|---|---|---|---|
| A-1 | User | `public.users` | 5 | `A-1` / 1–5 | yes/yes | 001–004 | `SPECIFIED` |
| A-2 | Organization | `app.organizations` | 7 | `A-2` / 6–12 | yes/yes | 005–009 | `SPECIFIED` |
| A-3 | Tenant | `public.tenants` | 2 | `A-3` / 13–14 | yes/yes | **none** (no invariant names A-3) | `SPECIFIED` |
| A-4 | Client | `app.clients` | 3 | `A-4` / 15–17 | yes/yes | 013, 015, 016 | `SPECIFIED` |
| A-5 | Counterparty | `app.counterparties` | 1 | `A-5` / 18 | yes/yes | 014 | `SPECIFIED` |
| A-6 | Relationship | `app.relationships` | 2 | `A-6` / 19–20 | yes/yes | 010–012 | `SPECIFIED` |
| A-7 | Property | `app.properties` | 4 | `A-7` / 21–24 | yes/yes | 017–021 | `SPECIFIED` |
| A-8 | Deal | `app.deals` | 3 | `A-8` / 25–27 | yes/yes | 022–026 | `SPECIFIED` |
| A-9 | Document | `app.documents` | 3 | `A-9` / 28–30 | yes/yes | 027–030 | `SPECIFIED` |
| A-10 | ExtractedData | `app.extracted_data_records` | 2 | `A-10` / 31–32 | yes/yes | 031–033 | `SPECIFIED` |
| A-11 | FinancialIntent | `app.financial_intents` | 1 | `A-11` / 33 | yes/yes | 036, 037 | `SPECIFIED` |
| A-12 | LedgerEntry | `app.ledger_entries` | 3 | `A-12` / 34–36 | **no/no** | 034, 035, 038 | `SPECIFIED` |
| A-13 | TaxRegime | `app.tax_regimes` | 1 | `A-13` / 37 | yes/yes | 039, 040 | `SPECIFIED` |
| A-14 | ComplianceCheck | `app.compliance_check_results` | 1 | `A-14` / 38 | **no**/yes | 041, 042, 060 | `SPECIFIED` |
| A-15 | RiskScore | `app.risk_scores` | 1 | `A-15` / 39 | **no**/yes | 059, 061 | `SPECIFIED` |
| A-16 | ProcessDefinition | `app.process_definitions` | 3 | `A-16` / 40–42 | yes/yes | 043, 044 | `SPECIFIED` |
| A-17 | WorkflowTemplate | `app.workflow_templates` | 1 | `A-17` / 43 | yes/yes | **none** | `SPECIFIED` |
| A-18 | AutomationRule | `app.automation_rules` | 2 | `A-18` / 44–45 | yes/yes | 045–047 | `SPECIFIED` |
| A-19 | AIAgent | `app.ai_agents` | 3 | `A-19` / 46–48 | yes/yes | 048–053 | `SPECIFIED` |
| A-20 | AIPolicy | `app.ai_policies` | 1 | `A-20` / 49 | yes/yes | **none** | `SPECIFIED` |
| A-21 | KnowledgeArticle | `app.knowledge_articles` | 2 | `A-21` / 50–51 | yes/yes | 054–056 | `SPECIFIED` |
| A-22 | Metric | `app.metrics` | 1 | `A-22` / 52 | **no**/yes | 057, 058 | `SPECIFIED` |
| A-23 | Notification | `app.notifications` | 1 | `A-23` / 53 | **no**/yes | 062, 063 | `SPECIFIED` |
| A-24 | Task | `app.tasks` | 3 | `A-24` / 54–56 | yes/yes | 064–066 | `SPECIFIED` |
| A-25 | IntegrationAdapter | `app.integration_adapters` | 1 | `A-25` / 57 | yes/yes | 067, 068 | `SPECIFIED` |
| A-26 | FeatureFlag | `app.feature_flags` | 1 | `A-26` / 58 | yes/yes | 069 | `SPECIFIED` |
| A-27 | AuditRecord | `audit.audit_records` | 1 | `A-27` / 59 | **no/no** | 070, 071 | `SPECIFIED` |
| | **Total** | | **59** | 59 index rows | 21 yes / 6 no | **71** | `SPECIFIED` |

**Count: 27/27 aggregates, 59/59 tables with exactly one owning aggregate, 71/71 invariants attached to
exactly one aggregate.** Three aggregates (A-3, A-17, A-20) carry no invariant in C18 — a fact of B05, not
a C16 omission; their enforcement is structural (tenancy root, template root, policy root) and they are
named here so the count 27 − 3 = 24 invariant-bearing aggregates reconciles with C18 §3.

Infrastructure objects that are deliberately **not** aggregate-owned (`outbox.*`, `public.system_settings`)
are enumerated in C03 §2.6 and are out of scope for this matrix.

---

## 5. Matrix M4 — 71 Invariants Summarised by Class

This matrix is a **classification summary with ID ranges only**. It is not a second invariant matrix: the
statement, aggregate, mechanism, verification method and legal dependency of every one of the 71 rows live
in **C18 §2**, which is authoritative. Reading C16 §5 alone does not tell you how any invariant is enforced
— it tells you where to look.

| Class (C18 §1) | Count | INV ID ranges (C18 §2 rows) | Enforcement surface | Verification route | Status |
|---|---|---|---|---|---|
| `DATABASE_ENFORCED` | **60** | 001–024 · 026–034 · 036–041 · 043–045 · 047–049 · 051–052 · 054 · 056–057 · 059 · 062–067 · 069–071 | PK/FK/NOT NULL, UNIQUE (incl. partial), CHECK, PL/pgSQL triggers, RLS policies | C18 §2 mechanism column; executed via C12 T4.1–T4.9 and the sampling test T4.10 | `SPECIFIED` |
| `APPLICATION_ENFORCED` | **7** | 035 · 042 · 046 · 053 · 058 · 061 · 068 | Service-layer logic the schema cannot express (determinism, gates, authorization, flag evaluation); the database stores the state that makes the rule checkable | C18 §2 verification column (replay / negative / process tests); no C12 body yet — see G-5 | `SPECIFIED` |
| `CROSS_DOMAIN_OR_PROCESS_ENFORCED` | **4** | 025 · 050 · 055 · 060 | Outbox + consumer projection; never a distributed transaction | C18 §2 process tests; T4.10 requires all four; no named C12 test body yet — see G-5 | `SPECIFIED` |
| `LEGAL_SPECIALIST_VALIDATION_REQUIRED` | **0** | — (none) | Rationale in C18 §1.1: L-001…L-007 constrain D10/D16 *parameters*, not invariant expressibility; legal dependency is annotated per row instead | n/a | `SPECIFIED` |
| **Total** | **71** | 001–071 complete, no gaps, no duplicates | — | — | `SPECIFIED` |

Arithmetic check against C18: 60 + 7 + 4 + 0 = 71; the ranges above contain 60 + 7 + 4 = 71 distinct IDs;
the excluded IDs (025, 035, 042, 046, 050, 053, 055, 058, 060, 061, 068) are exactly the 11 non-
`DATABASE_ENFORCED` rows. C18 §1's own script-verified counts (60/7/4/0) are the authority; this table only
asserts that they reconcile with the ID ranges as published in R1.

Per-aggregate distribution is C18 §3 and is mirrored as ID ranges in M3 (§4), not repeated here.

---

## 6. Matrix M5 — 8 ADRs → Principles Served

Every ADR is `PROPOSED` (C13 §1.1: 8 PROPOSED, 0 closed by the owner). "Criteria" counts the ADR's own verification
criteria, all of which are `NOT EXECUTED` in R1.

| ADR | Decision area (C13 §2) | Status | Principles it **decides** | Principles it only constrains | Condition served | Criteria (executed) | C16 rows citing it |
|---|---|---|---|---|---|---|---|
| **C-001** | PG17 engine, baseline topology, creation order | PROPOSED | RP-001 | RP-003, RP-005, RP-016, RP-018 (precondition: no baseline ⇒ nothing exists) | `block-003` closure (legacy chain discarded) | 6 (0) | M1 RP-001 (gov), RP-003/005/016/018 (struct) |
| **C-002** | Isolation mechanism, role separation, audit/outbox RLS, publisher | PROPOSED | RP-002, RP-017 | RP-018 (attributed audit read) | **`F-MED-01`** | 8 (0) | M1 RP-002, RP-017 (gov), RP-018 (struct) |
| **C-003** | Aggregate persistence shape, cascade taxonomy, cross-aggregate FK rules | PROPOSED | RP-003, RP-004, RP-005, RP-016 | RP-006, RP-007, RP-010, RP-012, RP-014, RP-017 | — (structural basis for all D-rows) | 5 (0) | M1 ×4 gov, ×6 struct |
| **C-004** | Extraction storage topology and validation depth | PROPOSED | RP-007 | RP-009 (typed tier-1 columns) | **`F-MED-B01`** | 6 (0) | M1 RP-007 (gov), RP-009 (struct) |
| **C-005** | Outbox topology, event identity, per-aggregate ordering, lease/reclaim | PROPOSED | RP-006 | RP-018 (event trail half of traceability) | **`F-MED-B02`** | 8 (0) | M1 RP-006 (gov), RP-018 (struct) |
| **C-006** | Partial unique index strategy under soft delete | PROPOSED | **none** (mechanism, see §2.3) | RP-003, RP-005, RP-010, RP-018 | **`F-LOW-B02`** | 5 (0) | M1 ×4 struct; M6 `F-LOW-B02` |
| **C-007** | Ledger/audit immutability, balance proof, attribution | PROPOSED | RP-008, RP-013, RP-018 | — | `block-007` (retention coupling only) | 7 (0) | M1 RP-008, RP-013, RP-018 (gov) |
| **C-008** | Legal validation gates for D10/D16 (L-001…L-007) | PROPOSED | RP-009, RP-011 | RP-013 (human-only reporting) | **`block-007` / L-001…L-007** | 6 (0) | M1 RP-009, RP-011 (gov), RP-013 (struct); M6 block-007 |
| | **Totals** | **8 PROPOSED, 0 owner-decided** | | | | **51 (0 executed)** | |

Upstream decisions referenced but outside this 8-row matrix: `ADR-P0.6-B-004` (outbox mandatory, owner-decided
Package B record) constrains RP-006/RP-018; `ADR-P0.6-B-005` (AI autonomy L0–L5 at domain level, owner-decided
Package B record) **governs RP-012**, since no Package C ADR does. `ADR-P0.6-B-007` (Document ≠ ExtractedData) is
the owner-decided reason the A-9→A-10 FK is `RESTRICT` (C03 §5.2).

---

## 7. Matrix M6 — Package B Conditions Carried into Package C

Package B review conditions were carried into Package C as owner mandates (C00) and as blocker `block-007`.
This matrix states where each is now addressed. "Addressed" means an artifact specifies the mechanism and
a test exists that would prove it — **not** that either has run.

### 7.1 The three owner mandates plus `F-MED-01`

| Condition | Requirement (C00) | Realisation in Package C | ADR | Specified by | Test that would prove it | Status |
|---|---|---|---|---|---|---|
| **F-MED-B01** | Hybrid persistence for extracted data: typed relational columns for canonical identifiers, validated JSONB for variable OCR structures | Three-tier model: tier-1 typed/constrained columns (`cadastral_number`, `transaction_price`, `seller_inn`, `buyer_inn`, `contract_date`), tier-2 validated JSONB dictionary, tier-3 `app.extracted_field_items` for word-level boxes; review gate for low confidence | C-004 | C07 §2–§3, §6; C03 A-10, §7.22; C18 INV-031/032/033 | T4.10; ADR C-004 criteria V1–V6 (not executed) | `SPECIFIED` |
| **F-MED-B02** | Centralized outbox, partitioning by workload/tenant/retention, **reliable** publication | `outbox.outbox_events` partitioned monthly on `occurred_at` with PK `(occurred_at, event_id)`; `event_dedup` for global event identity; `aggregate_sequences` for per-aggregate order; lease columns + `claim_batch` + expired-lease reclaim + `outbox_dead_letter`; definer publisher with no login-role table privileges | C-005 | C08 §1.2, §2.1–§2.6, §6; C04 §8; C12 T3.1–T3.10 | T3.2, T3.4, T3.6, T3.7, T3.8, T3.10 | `SPECIFIED` |
| **F-LOW-B02** | Partial unique indexes `WHERE deleted_at IS NULL` where applicable | Universal rule + enumerated coverage: 21 soft-deletable aggregates named (C03 §4.2), 26/59 tables carrying `deleted_at` (C03 §4.3), partial unique index per business key (C06 §2), ledger/audit exempt by immutability | C-006 | C06 §2; C03 §4.1–§4.3; C18 INV-002/011/017/021/040 | T4.3, T4.4 | `SPECIFIED` |
| **F-MED-01** | Personal tenants for solo realtors, uniform isolation, no nullable `tenant_id` | `tenant_type = 'INDEPENDENT_REALTOR'` first-class with schema-enforced 1:1 (`ck_tenants_owner_shape`, `ux_tenants_one_personal_per_user`); identical policy pair on every tenant-scoped table | C-002 | C04 §1–§2, §6; C03 A-3; C10 §11.2 (tenant-shape rules, V6); C12 T2.5 | T2.5, T4.10 (INV-005) | `SPECIFIED` |

### 7.2 `block-007` — legal validation gates L-001 … L-007

`block-007` is the Project Memory blocker for specialist legal validation of D10 (tax/regulatory) and D16
(risk/compliance). It is not a defect to close by design; it is a gate that must remain open, and the
database must be unable to encode a statutory answer before it returns. Mechanism: neutral storage +
advisory-only constraints + configurable parameters (C13 C-008; C14 §2).

| Gate | Statute / subject | Where addressed now | Mechanism that keeps it neutral | Residual (open by design) |
|---|---|---|---|---|
| **L-001** | 152-FZ — consent scope/expiry for OCR extraction and multi-agent sharing | C14 §2 (L-001); C09 §3–§4 (neutral audit); C03 A-4 | No automated destruction trigger; audit stores neutral snapshots | Consent scope/expiry not encoded (C14 R1-R-05) |
| **L-002** | 115-FZ — AML reporting thresholds | C14 §2 (L-002); C03 A-14; **C18 INV-041/042** | `is_advisory = true` CHECK; no autonomous reporting action type (ADR-P0.6-A-008) | Threshold values not stored |
| **L-003** | 218-FZ — evidentiary status of cadastral extracts | C14 §2 (L-003); C03 A-7 (`app.cadastral_references`) | Raw JSONB + verification timestamp; no title guarantee asserted | Evidentiary weight unresolved |
| **L-004** | ГК РФ — required DKP/DDU clauses | C14 §2 (L-004); C03 A-10; C07 §2 | Extraction captures fields as data; validity determination left to humans | Not enforceable in schema |
| **L-005** | 63-FZ — ПЭП vs КЭП admissibility | C14 §2 (L-005); C03 A-9 (`app.document_versions`) | Signature hash + certificate stored neutrally; no legal equivalence asserted | Equivalence unresolved |
| **L-006** | Archival & Tax Code — retention period | C14 §2 (L-006); **C11 §6, C09 §7.1** (`audit.retention_policy`) | `retention_months = 60` seeded as *provisional technical default*, `is_provisional = true`; no statutory figure asserted; answer arrives as a data change, not a migration | Retention horizon provisional (PC-TS-10 corrected) |
| **L-007** | 152-FZ — data localisation / external inference | C14 §2 (L-007); **C11 §5.1** | Cluster specified for on-premise / domestic cloud; tokenised IDs in prompts | Hosting certification not asserted |

**Count: 11 condition rows (4 mandates + 7 gates), all `SPECIFIED`, 0 executed, 0 closed — plus the
`block-007` register itself, which stays open by design.**
`block-007` remains an open blocker by design and C16 does not claim otherwise.

---

## 8. Coverage Arithmetic, and the Gaps This Revision Refuses to Hide

### 8.1 Arithmetic (all counts re-derivable from the cited artifacts)

| Subject | Expected | Traced in C16 | Where |
|---|---|---|---|
| RP principles | 18 | 18 | §2 — 18 rows, 0 unaddressed |
| Domains | 20 | 20 | §3 — 20 rows, each at a C03 §3.1 row |
| Aggregates | 27 | 27 | §4 — 27 rows, 59 owned tables |
| Invariants | 71 | 71 | §5 — 60/7/4/0 by class, by ID range |
| Package C ADRs | 8 | 8 | §6 — 8 PROPOSED, 0 owner-decided |
| Package B conditions | 4 mandates + 7 gates (+ `block-007` register) | 11 rows + 1 register | §7 |
| Executed verifications | — | **0** | C12 §10; C13 (51 criteria, none run) |

### 8.2 Residual gaps — named, with owner

| ID | Gap | Why it is real | Consequence |
|---|---|---|---|
| **G-1** | RP-010 has no governing ADR | Nothing in C13 discusses knowledge storage; C-003 fixes only table shape | A future change to knowledge persistence has no decision record to test it against |
| **G-2** | RP-012 governed only upstream (`ADR-P0.6-B-005`) | Package C's eight ADRs contain no autonomy decision | The L0–L5 CHECK has no Package C rationale; the owner-decided Package B record is the authority |
| **G-3** | RP-014 has no ADR anywhere | No decision on process/SLA/automation persistence or flag gating | Automation determinism (INV-045/046) rests on C18 rows and C03, not on a decision |
| **G-4** | RP-015 has no ADR anywhere | No decision on metrics storage or determinism | INV-058 (`APPLICATION_ENFORCED`) has no decision record |
| **G-5** | C12 T4.10 samples 20 invariants, not 71 | T4.10 specifies "20 representative invariant spot checks"; C18 §2 publishes 71 verification methods | 71/71 *traceability* is specified; 71/71 *execution proof* is not yet a C12 test catalogue. Extending T4.10 to 71 bodies is a Package D/pre-execution task |
| **G-6** | `C07 §2` Tier-1 diagram still shows `ON DELETE CASCADE` on both A-10 → A-9 edges | C03 §5.2/§7.12 and C05 §4.2 specify `RESTRICT`; C05 §4.5 registers C07 §2 as the outstanding non-conformant copy | C16 cites C03 §5.2/§7.12 and C05 §4.2 as authoritative for RP-007/RP-016 and never cites C07's diagram. C07 §2 must be corrected before Package D reads it as normative |
| **G-7** | `EVIDENCE_MANIFEST.md` row for C16 (hash + size) is now stale | This rewrite changes the file; manifest regeneration was outside the permitted edit scope | Integrity gate must be re-run for C16 before the next review |

### 8.3 What would move C16 off `SPECIFIED`

1. Execute C12 T1 (bootstrap), T2 (tenancy), T3 (outbox), T4 (constraints) against a disposable PG17
   instance with captured output (C12 §3 evidence contract) → per-behaviour `EXECUTION_VERIFIED`.
2. Extend T4.10 to one executed body per C18 row (71) → closes G-5.
3. Independent re-review of the R1 package → `REVIEWED` (only the independent reviewer may award it).
4. Owner decision on any ADR → changes C13, not C16; C16 would then cite the status as recorded by the owner,
   and never on its own authority.

Until (1) and (2) exist, no row in this document may be read as verified behaviour, and no reader should
find a sentence here that says otherwise.

---

## 9. Status Statement

Package C's traceability is **SPECIFIED and unexecuted**. C16 is a map of specifications to principles,
domains, aggregates, invariants, decisions and owner conditions; it is not evidence that any of them
behaves as described. The status of every row in all six matrices is `SPECIFIED`, the package-level
execution status is "not executed", and the strongest available claim is that the specification is
internally reconciled and pointer-complete as of R1 — a claim about documents, not about a database.

## R1 Changes

- **Rebuilt as six explicit matrices** (M1 RP / M2 domains / M3 aggregates / M4 invariants by class /
  M5 ADRs / M6 Package B conditions) with a `Status` column on each, instead of prose coverage claims.
- **PC-TH-01 fixed.** The degenerate `ADR-P0.6-C-003` citation (10 of 18 principles) is replaced by a
  re-derived mapping: C-003 now governs 4 (RP-003/004/005/016), and RP-010/012/013/014/015 no longer cite
  it. RP-013 is re-assigned to C-007 on substance (`ck_audit_actor_attribution`); RP-012 to the upstream
  owner-decided `ADR-P0.6-B-005`; RP-010/014/015 are declared as having **no** governing ADR (G-1/G-3/G-4)
  rather than borrowing one. `ADR-P0.6-C-005` is now referenced and governs RP-006 (previously zero rows).
  `ADR-P0.6-C-006` is stated as governing no principle outright, with the reason.
- **PC-TH-02 fixed by delegation, not duplication.** §5 summarises 71/71 by class (60/7/4/0) with ID ranges
  and points at C18 §2 as the authority; individual invariants are not restated. §4 attaches each
  aggregate's C18 ID range so the 71 reconcile without a second matrix.
- **PC-TH-03 fixed.** The pre-R1 completion claim is withdrawn; the status vocabulary of C12 §2 is adopted,
  and §1.2/§9 state plainly that the traceability is specified and unexecuted.
- Added **G-1…G-7** (§8.2) including three principles with no governing ADR, the T4.10 sampling gap, the
  outstanding `C07 §2` cascade diagram (C05 §4.5 registers it; C03/C05 agree on `RESTRICT`), and the stale
  C16 manifest row.
- Added §7.2 mapping all seven legal gates L-001…L-007 to their neutral-storage mechanism and residual, so
  `block-007` is visible as an open gate rather than an implicit claim of resolution.
