# P0.6-C — Persistence & Invariant Review

**Role:** Antigravity — Independent Principal Architect / Database Architecture Reviewer
**Package:** `pkg-database-002` (P0.6-C Database Architecture)
**Repository:** `/home/xiag/real-estate-os`
**Branch / Baseline:** `master` @ `faabf30fe6fead08088f83ba971ba4d154b3e109`
**Status:** INDEPENDENT REVIEW — FINDINGS (not approved)
**Date:** 2026-11-22
**Review mode:** Strict independent read-only; Hermes' report and verdict were not relied upon.

---

## 1. Scope and Method

Read: `C03_AGGREGATE_PERSISTENCE_MAPPING.md` (39,649 bytes), `C05_RELATIONSHIPS_AND_INTEGRITY.md`, `C02_SCHEMA_AND_NAMESPACE_STRATEGY.md` §4–§5, `C06_INDEX_AND_CONSTRAINT_STRATEGY.md` §2.
Cross-checked against approved baselines: `B03_CORE_DOMAIN_MODEL.md`, `B04_AGGREGATE_CATALOG.md`, `B05_BUSINESS_INVARIANTS.md`, `B13_DOMAIN_DEPENDENCY_MAP.md`, plus ADR-P0.6-B-001 (six distinct concepts) and ADR-P0.6-B-007 (Document ≠ ExtractedData).

Executed checks:

```
python3 aggregate-block split of C03        -> 27 blocks found (A-1..A-27)
python3 per-block column scan               -> deleted_at in 4/27; version INT in 23/27; tenant_id in 26/27
grep -c "CREATE TABLE" C03                  -> 0
grep -c "CREATE TABLE" *.md                 -> C08:4 C09:4 C11:1 (9 total across package)
grep -ohE "(app|public|audit|outbox)\.[a-z_]+" C0*.md | sort -u | wc -l -> 69 distinct table names
grep -ohE "INV[- ]?0[0-9]{2}" *.md | sort -u | wc -l                      -> 14 distinct invariants
grep -ohE "\bD([1-9]|1[0-9]|20)\b" *.md | sort | uniq -c                  -> D7,D8,D9,D10,D13,D16,D18 only
grep -rn "workspaces\|business_ownership" *.md                            -> no workspaces table, no ownership entity
grep -rn "ON DELETE CASCADE" C05                                    -> 13 occurrences
```

---

## 2. Aggregate Coverage (A-1 … A-27)

| ID | Aggregate | Tables named in C03 | Root/children stated | deleted_at | version | Verdict |
|---|---|---|---|---|---|---|
| A-1 | User | public.users, user_credentials, user_mfa_devices, user_recovery_tokens | yes | Y | Y | OK |
| A-2 | Organization | app.organizations, memberships, invitations, delegations, teams | yes | Y | Y | OK |
| A-3 | Tenant | public.tenants, tenant_configurations | yes | – | Y | OK, but `public.tenants` has no DDL (see PC-TH-04) |
| A-4 | Client | app.clients, client_preferences, client_qualification_history | yes | – | Y | PARTIAL — mixin not applied |
| A-5 | Counterparty | app.counterparties | yes | – | Y | PARTIAL |
| A-6 | Relationship | app.relationships, interactions | yes | – | Y | PARTIAL — reuses `app.clients` (see PC-PI-06) |
| A-7 | Property | app.properties, listings, cadastral_references, property_rights | yes | Y | Y | OK |
| A-8 | Deal | app.deals, deal_parties, deal_workflow_instances, milestones | yes | Y | Y | OK |
| A-9 | Document | app.documents, document_versions, document_access_grants | yes | – | Y | PARTIAL |
| A-10 | ExtractedData | app.extracted_data_records, extracted_field_items | yes | – | Y | PARTIAL — CASCADE to Document (PC-PI-05) |
| A-11 | FinancialIntent | app.financial_intents | yes | – | Y | PARTIAL |
| A-12 | LedgerEntry | app.ledger_entries, posting_legs | yes | – | – | OK (immutable, version correctly absent) |
| A-13 | TaxRegime | app.tax_regimes | yes | – | Y | PARTIAL — index requires deleted_at |
| A-14 | ComplianceCheck | app.compliance_check_results | yes | – | – | PARTIAL — mutable but no version |
| A-15 | RiskScore | app.risk_scores | yes | – | – | PARTIAL — mutable but no version |
| A-16 | ProcessDefinition | app.process_definitions, sla_definitions, stage_definitions | yes | – | Y | PARTIAL |
| A-17 | WorkflowTemplate | app.workflow_templates | yes | – | Y | PARTIAL |
| A-18 | AutomationRule | app.automation_rules, automation_execution_logs | yes | – | Y | PARTIAL |
| A-19 | AIAgent | app.ai_agents, ai_actions, ai_approval_gates | yes | – | Y | OK |
| A-20 | AIPolicy | app.ai_policies | yes | – | Y | PARTIAL |
| A-21 | KnowledgeArticle | app.knowledge_articles, knowledge_revisions | yes | – | Y | PARTIAL |
| A-22 | Metric | app.metrics | yes | – | – | PARTIAL — mutable but no version |
| A-23 | Notification | app.notifications | yes | – | – | PARTIAL — mutable but no version |
| A-24 | Task | app.tasks | yes | – | Y | PARTIAL |
| A-25 | IntegrationAdapter | app.integration_adapters | yes | – | Y | PARTIAL |
| A-26 | FeatureFlag | app.feature_flags | yes | – | Y | PARTIAL |
| A-27 | AuditRecord | audit.audit_records | yes | – | – | OK (append-only, version correctly absent) |

**Count: 27/27 aggregates present.** No aggregate is missing. The "PARTIAL" verdicts attach to column-set consistency, not to presence — see §5.

---

## 3. Domain Coverage (D1 … D20)

Referenced domain identifiers across the entire package: **D7, D8, D9, D10, D13, D16, D18** only.

| Domain | Explicit persistence traceback | Verdict |
|---|---|---|
| D1–D6 | none | ABSENT |
| D7 Document Mgmt, D8 Doc Intelligence | C07, C05 §3.4, C03 A-9/A-10 | OK |
| D9 Financial Accounting | C09, C03 A-11/A-12 | OK |
| D10 Tax & Regulatory | C14 §2, C13 ADR-008 (gates only) | PARTIAL — no schema trace |
| D11, D12 | none | ABSENT |
| D13 | single mention | PARTIAL |
| D14, D15 | none | ABSENT |
| D16 Risk & Compliance | C14, C03 A-14/A-15 | OK |
| D17 | none | ABSENT |
| D18 | single mention | PARTIAL |
| D19, D20 | none | ABSENT |

**Verified finding PC-PI-01 (High):** 13 of 20 approved domains have no persistence traceback. The package maps aggregates (27/27) but never establishes domain→table ownership. Evidence: identifier scan above plus `C03`'s 24 "domain" mentions, none of which name D1–D6, D11, D12, D14, D15, D17, D19, D20. Impact: the owner-required verification "persistence mapping for all 27 aggregates and all 20 domains" is met for aggregates only; an implementer cannot prove that every approved domain has storage, and domains with no table (e.g. D19 payment execution, D20 external integrations) are silently unaddressed rather than deliberately excluded. Remediation: add a domain→aggregate→table matrix explicitly marking "no persistence in Package C" where applicable. Owner decision required: no.

---

## 4. Invariant Enforcement Trace (71 invariants)

`C16 §3` claims "71 domain invariants mapped". Independently counted distinct invariants referenced **anywhere** in Package C: **14** (INV-008, 017, 021, 022, 027, 032, 033, 034, 038, 040, 041, 048, 049, 070).

| Enforcement tier | Invariants actually traced | Source |
|---|---|---|
| Partial unique index | INV-017 (cadastral), INV-021 (single active listing), INV-040 (single active tax regime), INV-022 (?) | C06 §2 |
| Trigger | INV-032 / INV-033 (OCR review gate), INV-038 (ledger immutability), INV-070 (audit immutability), INV-049 (L5 prohibition), INV-048 (?) | C07 §4, C09 §2–§3 |
| CHECK constraint | INV-008 (?), INV-027 (?), INV-034 (?) | C06 |
| Referenced but no mechanism shown | INV-002/003… | — |

**Verified finding PC-PI-02 (High): 57 of 71 invariants are untraced.** No per-invariant table exists; there is no artifact that lists INV-001…INV-071 with an enforcement mechanism. Evidence: repo-wide identifier scan = 14 distinct IDs; `B05` defines 71. Impact: the single most important acceptance criterion of this review ("trace all 71 business invariants to an explicit enforcement strategy") fails; and the claim in C16 §3 is false as written. This duplicates PC-TH-02 from the traceability review — recorded independently here because the invariant gap is a persistence-design defect, not merely a documentation defect. Remediation: produce the 71-row enforcement matrix before Package D; classify each as DB-enforced / service-enforced / not-enforceable-at-DB with justification. Owner decision required: yes only if the owner accepts partial DB enforcement as sufficient.

---

## 5. Column-Set Consistency (mixin application)

`C02 §4.1` specifies a universal "Standard Audit & Lifecycle Mixin" (`tenant_id`, `version`, `created_at/by`, `updated_at/by`, `deleted_at`) for "every tenant-scoped entity in schema `app`". C03 applies it inconsistently:

- `deleted_at`: present in 4/27 aggregate blocks (A-1, A-2, A-7, A-8); absent in 23.
- `version INT`: present in 23/27; absent on A-12 (ledger, correct), A-14, A-15, A-22, A-23 (all mutable — incorrect).
- `tenant_id`: present in 26/27; correctly absent from A-1 (platform-level `public.users`).

**Verified finding PC-PI-03 (Medium):** C03 §23 asserts "All mutable aggregate roots include `version INT NOT NULL DEFAULT 1`", but A-14 (`compliance_check_results`), A-15 (`risk_scores`), A-22 (`metrics`) and A-23 (`notifications`) carry no `version` column while being mutable by design. Impact: optimistic concurrency — which the Package D handoff (§3.3) makes mandatory for every aggregate root update — is unspecified for four aggregates, so the handoff contract cannot be implemented as written for them.

**Verified finding PC-PI-04 (Medium):** `deleted_at` is specified by C02 for every tenant-scoped entity but applied in only 4 of 27 C03 blocks; see PC-TH-05 for the downstream F-LOW-B02 consequence and the conflict with ledger/audit immutability. Recorded here as a column-set defect.

---

## 6. Referential Integrity vs ADR-P0.6-C-003

ADR-P0.6-C-003 states: cross-aggregate references are identity-only, `ON DELETE RESTRICT`; only intra-aggregate children cascade. C05 §1 restates this correctly. The DDL then violates it:

**Verified finding PC-PI-05 (High): cross-aggregate `ON DELETE CASCADE` between Document (A-9) and ExtractedData (A-10).**
`C05 §3.4`:
```
ALTER TABLE app.extracted_data_records
    ADD CONSTRAINT fk_extracted_data_document
    FOREIGN KEY (document_id) REFERENCES app.documents(document_id) ON DELETE CASCADE;

ALTER TABLE app.extracted_data_records
    ADD CONSTRAINT fk_extracted_data_version
    FOREIGN KEY (document_version_id) REFERENCES app.document_versions(version_id) ON DELETE CASCADE;
```
`C07 §2` repeats the same CASCADE for `document_id`/`document_version_id`.
Document and ExtractedData are **separate aggregates by owner-approved decision** (ADR-P0.6-B-007: "Document (storage/lifecycle) and ExtractedData (OCR/intelligence output) are separate aggregates; ExtractedData references Document" and ADR-P0.6-B-007's rationale is precisely to prevent one from silently destroying the other).
Impact: deleting (or hard-deleting) a document, or dropping a document version, silently destroys another aggregate's records — the exact coupling the owner-approved ADR forbids. It also makes the audit/review trail of an extraction disappear with the document, which is a regulatory-retention hazard (L-006). Additionally `document_versions` is itself a child of the Document aggregate, so the second FK cascades from a child table into a foreign aggregate root.
Remediation: `ON DELETE RESTRICT` on both FKs, with explicit application-level retention/erasure workflow; if cascade is genuinely wanted, ADR-P0.6-B-007 must be superseded by an owner decision.
Owner decision required: **yes** — this is a conflict with an approved ADR, and only the owner can supersede it.

**Verified finding PC-PI-06 (Medium): table ownership is ambiguous for tables cited by several aggregates.**
`app.clients` appears in the blocks of A-4 (Client), A-6 (Relationship), A-8 (Deal), A-9 (Document) and A-24 (Task). `app.deals` appears in A-8, A-9, A-11, A-12. `public.tenants` appears in A-3 and in the FK list of 20+ other blocks. No artifact states the single owning aggregate per table, which is required for the "identity-only cross-aggregate reference" rule (ADR-C-003) to be checkable. Impact: an implementer cannot tell whether `app.clients.deal_id`-style columns would be legal, and Package D cannot enforce aggregate boundaries in repositories.

**Verified finding PC-PI-07 (Low): comment contradicts DDL in C05 §3.5.**
Comment: `-- Posting legs cascade from LedgerEntry (immutable upon insert)`; DDL: `FOREIGN KEY (ledger_entry_id) REFERENCES app.ledger_entries(ledger_entry_id) ON DELETE RESTRICT`. Two contradictory statements in the same block.

**Verified finding PC-PI-08 (Low): deadlock-prevention guidance is not actionable.**
C05 §4 instructs transactions to "acquire row locks in strict lexicographical order of entity type and UUID". UUID ordering does not establish a global lock order across independent transactions, and "entity type ordering" is undefined. This reads as a lock-ordering heuristic that a backend team could implement in mutually incompatible ways.

---

## 7. Six Core Concepts (ADR-P0.6-B-001) — physical check

| Concept | Physical representation | Verdict |
|---|---|---|
| User | `public.users` (A-1) | OK |
| Organization | `app.organizations` (A-2) | OK |
| Tenant | `public.tenants` with `tenant_type` (A-3) | OK — but no DDL exists |
| Team | `app.teams` (child of A-2) | OK |
| Workspace | **absent** — no `app.workspaces`, no attribute-level modelling, no deferral note | ABSENT |
| Business Ownership | **absent** — no ownership entity; only free-text mentions of "ownership" in prose | ABSENT |

**Verified finding PC-PI-09 (High): two of the six owner-mandated core concepts have no physical representation.**
Owner Decision P0.6-B requirement #2: "The six core concepts remain distinct: User, Organization, Tenant, Workspace, Team and Business Ownership", re-affirming ADR-P0.6-B-001. Package C models four of six. `grep -rn "workspaces"` returns a single rhetorical mention in C02 §2.1 ("independent realtor workspaces"); no table, no column, no deferral record exists for Workspace or Business Ownership.
Impact: an owner-approved requirement is not satisfied by the database architecture, and the gap is not declared anywhere in C14 or the report — it is an undeclared omission rather than a documented deferral.
Remediation: either add the two concept models, or register an explicit, owner-visible deferral with rationale.
Owner decision required: **yes**.

---

## 8. Findings Summary

| ID | Severity | Subject |
|---|---|---|
| PC-PI-01 | **High** | 13/20 domains have no persistence traceback |
| PC-PI-02 | **High** | 57/71 invariants untraced; "71 mapped" claim false |
| PC-PI-03 | Medium | 4 mutable aggregates lack `version` despite C03 §23 |
| PC-PI-04 | Medium | Universal mixin applied to 4/27 aggregates |
| PC-PI-05 | **High** | Cross-aggregate CASCADE Document→ExtractedData violates ADR-C-003 and B-ADR-007 |
| PC-PI-06 | Medium | Table ownership ambiguous across aggregates |
| PC-PI-07 | Low | C05 §3.5 comment contradicts DDL |
| PC-PI-08 | Low | Deadlock-prevention guidance unactionable |
| PC-PI-09 | **High** | Workspace and Business Ownership absent from schema |

Critical: 0. High: 4. Medium: 3. Low: 2.

## 9. Verdict for this scope

**CONDITIONAL PASS** — aggregate coverage is genuinely complete (27/27) and the intra/cross-aggregate rule set is well articulated. It is undermined by four High findings: domain coverage, invariant traceability, an ADR-violating cascade, and two missing owner-mandated core concepts.
