# C03 — Aggregate Persistence Mapping

**Package:** P0.6-C — Database Architecture  
**Artifact:** C03  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — R1.3 PERSISTENCE COMPLETENESS REWRITE, PENDING INDEPENDENT RE-REVIEW  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x

**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. Purpose, Scope and Normative Status

### 1.1 What this artifact is

C03 is the **aggregate → table** authority for Package C. For each of the 27 aggregates enumerated in
`B04_AGGREGATE_CATALOG.md` it states, unambiguously:

1. which single aggregate **owns** each physical table (fixes **PC-PI-06**);
2. which of the 20 approved domains (`B00`/`B01` D1–D20) each table serves (**PC-PI-01**);
3. the full `CREATE TABLE` column set, including keys, nullability, defaults and constraints (**PC-TH-04**);
4. the exact `ON DELETE` behaviour and its justification for every foreign key (**PC-PI-05**, **PC-PI-07**);
5. whether the table is RLS-applicable, with C04 as the policy authority (§6);
6. how it conforms to C10, which is authoritative for **execution order** (§8).

### 1.2 What this artifact is not

- It is **not** the execution schedule. C10 §5 (steps 0–14) is authoritative for order; §7 below is
  ordered to match it so that the two artifacts can be compared line by line.
- It is **not** the RLS policy authority. C04 §6 (schema `app`), §7 (`audit`) and §8 (`outbox`) own the
  policy DDL. C03 states only *which tables are RLS-applicable and why* (§6).
- It is **not** the index authority (C06) or the invariant matrix (C16/B05). §7 publishes the
  constraints that are part of a table definition (PK, UNIQUE, CHECK, FK); secondary index coverage
  remains C06's.
- **No statement in this artifact claims executed verification.** The DDL below is published text.
  It has not been executed against a PostgreSQL instance in this revision; C12 owns the verification
  protocol and C10 §20 owns the post-bootstrap gate.

### 1.3 Revision history of the mapping

| Rev | Change |
|---|---|
| pre-R1 | Bullet-list prose per aggregate; no `CREATE TABLE`; 4/27 blocks carried `deleted_at`; no domain traceback; `app.workspaces`/`app.business_ownership` absent |
| R1.3 (this) | Physical mapping complete: 27 aggregates, 59 aggregate-owned tables, 20/20 domains traced, per-FK `ON DELETE` justification, explicit RLS applicability, C10 conformance register |

---

## 2. Ownership Model — One Owning Aggregate per Table

### 2.1 The four ownership rules

**OW-1 — Single owner.** Every table has exactly one owning aggregate. A table appears once, and only
once, as *owned* in §2.2. Ownership is not shared, not joint, and not "co-owned because two aggregates
write to it".

**OW-2 — Cross-aggregate references are identity-only.** When aggregate X needs to point at a table
owned by aggregate Y, X stores the UUID and declares an FK to Y's root (or to Y's referenced entity)
with `ON DELETE RESTRICT`. X never gains write authority over Y's columns. This is
ADR-P0.6-C-003 and ADR-P0.6-B-007 applied to the physical layer.

**OW-3 — Intra-aggregate children are compositions.** A child table whose rows have no life outside the
aggregate root is removed with the root: `ON DELETE CASCADE`. Only tables **inside** the same owning
aggregate may cascade.

**OW-4 — Sibling links inside one aggregate are not compositions.** When a child points at a *sibling*
child of the same aggregate (e.g. `app.memberships.team_id` → `app.teams`), the reference is
intra-aggregate by schema ownership but not compositional by lifecycle: `ON DELETE RESTRICT`, because
deleting the sibling must not delete or silently blank the referring row.

This corrects the pre-R1 situation where `app.clients` appeared in the blocks of A-4, A-6, A-8, A-9 and
A-24, `app.deals` in A-8, A-9, A-11 and A-12, and `public.tenants` in A-3 plus 20+ FK lists, with no
artifact stating a single owner (**PC-PI-06**).

### 2.2 The 27 aggregates and the tables they own

Counts are the number of tables owned, root included. `deleted_at` / `version` columns record the
aggregate-level decision mandated in §4; the root column always reflects the physical root table.

| A | Aggregate | Root table | Owned tables (this aggregate owns all of them) | # | Referenced by (other aggregates) | `deleted_at` | `version` |
|---|---|---|---|---|---|---|---|
| A-1 | User | `public.users` | `public.users`, `public.user_credentials`, `public.user_sessions`, `public.user_mfa_devices`, `public.user_recovery_tokens` | 5 | A-2, A-3, A-4, A-6, A-8, A-9, A-10, A-11, A-12, A-14, A-19, A-21, A-23, A-24, A-27 (+ `created_by`/`updated_by` on every `app` root) | yes | yes |
| A-2 | Organization | `app.organizations` | `app.organizations`, `app.teams`, `app.memberships`, `app.invitations`, `app.delegations`, `app.workspaces`, `app.business_ownership` | 7 | A-13 (`tax_regimes.organization_id`); A-19 via the polymorphic `business_ownership.owner_id` (no FK) | yes | yes |
| A-3 | Tenant | `public.tenants` | `public.tenants`, `public.tenant_configurations` | 2 | every tenant-scoped table of A-2…A-26 | yes | yes |
| A-4 | Client | `app.clients` | `app.clients`, `app.client_preferences`, `app.client_qualification_history` | 3 | A-6, A-8, A-9, A-24 | yes | yes |
| A-5 | Counterparty | `app.counterparties` | `app.counterparties` | 1 | A-8 | yes | yes |
| A-6 | Relationship | `app.relationships` | `app.relationships`, `app.interactions` | 2 | — | yes | yes |
| A-7 | Property | `app.properties` | `app.properties`, `app.listings`, `app.cadastral_references`, `app.property_rights` | 4 | A-8, A-9, A-24 | yes | yes |
| A-8 | Deal | `app.deals` | `app.deals`, `app.deal_parties`, `app.deal_workflow_instances` | 3 | A-9, A-11, A-12, A-14, A-15, A-24 | yes | yes |
| A-9 | Document | `app.documents` | `app.documents`, `app.document_versions`, `app.document_access_grants` | 3 | A-10 (RESTRICT, §5.3) | yes | yes |
| A-10 | ExtractedData | `app.extracted_data_records` | `app.extracted_data_records`, `app.extracted_field_items` | 2 | — | yes | yes |
| A-11 | FinancialIntent | `app.financial_intents` | `app.financial_intents` | 1 | A-12 | yes | yes |
| A-12 | LedgerEntry | `app.ledger_entries` | `app.ledger_entries`, `app.posting_legs`, `app.chart_of_accounts` | 3 | — | **no** | **no** (see §4.4) |
| A-13 | TaxRegime | `app.tax_regimes` | `app.tax_regimes` | 1 | — | yes | yes |
| A-14 | ComplianceCheck | `app.compliance_check_results` | `app.compliance_check_results` | 1 | — | **no** | yes |
| A-15 | RiskScore | `app.risk_scores` | `app.risk_scores` | 1 | — | **no** | yes |
| A-16 | ProcessDefinition | `app.process_definitions` | `app.process_definitions`, `app.stage_definitions`, `app.sla_definitions` | 3 | A-17, A-8 (identity-only) | yes | yes |
| A-17 | WorkflowTemplate | `app.workflow_templates` | `app.workflow_templates` | 1 | — | yes | yes |
| A-18 | AutomationRule | `app.automation_rules` | `app.automation_rules`, `app.automation_execution_logs` | 2 | — | yes | yes |
| A-19 | AIAgent | `app.ai_agents` | `app.ai_agents`, `app.ai_actions`, `app.ai_approval_gates` | 3 | — | yes | yes |
| A-20 | AIPolicy | `app.ai_policies` | `app.ai_policies` | 1 | A-19 | yes | yes |
| A-21 | KnowledgeArticle | `app.knowledge_articles` | `app.knowledge_articles`, `app.knowledge_revisions` | 2 | — | yes | yes |
| A-22 | Metric | `app.metrics` | `app.metrics` | 1 | — | **no** | yes |
| A-23 | Notification | `app.notifications` | `app.notifications` | 1 | — | **no** | yes |
| A-24 | Task | `app.tasks` | `app.tasks`, `app.task_activities`, `app.task_reminders` | 3 | — | yes | yes |
| A-25 | IntegrationAdapter | `app.integration_adapters` | `app.integration_adapters` | 1 | — | yes | yes |
| A-26 | FeatureFlag | `app.feature_flags` | `app.feature_flags` | 1 | — | yes | yes |
| A-27 | AuditRecord | `audit.audit_records` | `audit.audit_records` | 1 | — | **no** | **no** |
| | **Total** | | **59 aggregate-owned tables** | **59** | | 21 aggregates | 21 aggregates + 1 reference table |

`app.business_ownership` (§7.6, step `[S7.52]`) is counted inside A-2 and `app.chart_of_accounts`
(§7.13, step `[S7.49]`) inside A-12 — see §2.5, §2.6 and §7.24. The total of 59 includes both.

### 2.3 Table → owning aggregate index (59 rows, exactly one owner per table)

This index exists so that "exactly once as owned" is mechanically checkable: every table in the
package appears here exactly one time, and the count of rows equals the total in §2.2.

| # | Table | Owning aggregate | Role |
|---|---|---|---|
| 1 | `public.users` | A-1 User | root |
| 2 | `public.user_credentials` | A-1 User | child (composition) |
| 3 | `public.user_sessions` | A-1 User | child (composition) |
| 4 | `public.user_mfa_devices` | A-1 User | child (composition) |
| 5 | `public.user_recovery_tokens` | A-1 User | child (composition) |
| 6 | `app.organizations` | A-2 Organization | root |
| 7 | `app.teams` | A-2 Organization | child (lifecycle-bearing) |
| 8 | `app.memberships` | A-2 Organization | child (lifecycle-bearing) |
| 9 | `app.invitations` | A-2 Organization | child (lifecycle-bearing) |
| 10 | `app.delegations` | A-2 Organization | child |
| 11 | `app.workspaces` | A-2 Organization | entity covering B03 §3.4 |
| 12 | `app.business_ownership` | A-2 Organization | entity covering B03 §3.6 (identity-only relation) |
| 13 | `public.tenants` | A-3 Tenant | root |
| 14 | `public.tenant_configurations` | A-3 Tenant | child (composition, 1:1) |
| 15 | `app.clients` | A-4 Client | root |
| 16 | `app.client_preferences` | A-4 Client | child (composition, 1:1) |
| 17 | `app.client_qualification_history` | A-4 Client | child (append-on-change) |
| 18 | `app.counterparties` | A-5 Counterparty | root |
| 19 | `app.relationships` | A-6 Relationship | root |
| 20 | `app.interactions` | A-6 Relationship | child (append-only log) |
| 21 | `app.properties` | A-7 Property | root |
| 22 | `app.listings` | A-7 Property | child (lifecycle-bearing) |
| 23 | `app.cadastral_references` | A-7 Property | child (append-only log) |
| 24 | `app.property_rights` | A-7 Property | child (composition) |
| 25 | `app.deals` | A-8 Deal | root |
| 26 | `app.deal_parties` | A-8 Deal | child (composition) |
| 27 | `app.deal_workflow_instances` | A-8 Deal | child (1:1 state holder) |
| 28 | `app.documents` | A-9 Document | root |
| 29 | `app.document_versions` | A-9 Document | child (composition, immutable rows) |
| 30 | `app.document_access_grants` | A-9 Document | child (composition) |
| 31 | `app.extracted_data_records` | A-10 ExtractedData | root |
| 32 | `app.extracted_field_items` | A-10 ExtractedData | child (composition) |
| 33 | `app.financial_intents` | A-11 FinancialIntent | root |
| 34 | `app.ledger_entries` | A-12 LedgerEntry | root (immutable) |
| 35 | `app.posting_legs` | A-12 LedgerEntry | child (immutable) |
| 36 | `app.chart_of_accounts` | A-12 LedgerEntry | reference data |
| 37 | `app.tax_regimes` | A-13 TaxRegime | root |
| 38 | `app.compliance_check_results` | A-14 ComplianceCheck | root (append-only result) |
| 39 | `app.risk_scores` | A-15 RiskScore | root (append-only result) |
| 40 | `app.process_definitions` | A-16 ProcessDefinition | root |
| 41 | `app.stage_definitions` | A-16 ProcessDefinition | child (composition) |
| 42 | `app.sla_definitions` | A-16 ProcessDefinition | child (composition, 1:1 with stage) |
| 43 | `app.workflow_templates` | A-17 WorkflowTemplate | root |
| 44 | `app.automation_rules` | A-18 AutomationRule | root |
| 45 | `app.automation_execution_logs` | A-18 AutomationRule | child (append-only log) |
| 46 | `app.ai_agents` | A-19 AIAgent | root |
| 47 | `app.ai_actions` | A-19 AIAgent | child (append-only proposal log) |
| 48 | `app.ai_approval_gates` | A-19 AIAgent | child (composition) |
| 49 | `app.ai_policies` | A-20 AIPolicy | root |
| 50 | `app.knowledge_articles` | A-21 KnowledgeArticle | root |
| 51 | `app.knowledge_revisions` | A-21 KnowledgeArticle | child (append-only, immutable rows) |
| 52 | `app.metrics` | A-22 Metric | root |
| 53 | `app.notifications` | A-23 Notification | root |
| 54 | `app.tasks` | A-24 Task | root |
| 55 | `app.task_activities` | A-24 Task | child (append-only log) |
| 56 | `app.task_reminders` | A-24 Task | child (composition) |
| 57 | `app.integration_adapters` | A-25 IntegrationAdapter | root |
| 58 | `app.feature_flags` | A-26 FeatureFlag | root |
| 59 | `audit.audit_records` | A-27 AuditRecord | root (append-only, partitioned) |

### 2.4 Tables that are referenced across aggregate boundaries (13)

For each of these tables, some *other* aggregate stores its identity. The referencing column, the
classification and the `ON DELETE` are given; §5 justifies each one and §5.5 lists the identity-only
references that deliberately carry **no** FK.

| Referenced table | Owner | Referencing aggregate(s) and column(s) | Class | `ON DELETE` |
|---|---|---|---|---|
| `public.users` | A-1 | A-2 `memberships.user_id`, `teams.leader_user_id`, `delegations.delegator_user_id`, `delegations.delegate_user_id`; A-3 `tenants.owner_user_id`; A-4 `clients.assigned_agent_id`, `client_qualification_history.changed_by`; A-6 `relationships.agent_user_id`; A-8 `deals.lead_agent_id`, `deal_parties.user_id`; A-9 `document_versions.uploaded_by`, `document_access_grants.granted_to_user_id`; A-10 `extracted_data_records.reviewer_user_id`; A-11 `financial_intents.approved_by`; A-12 `ledger_entries.posted_by`; A-14 `compliance_check_results.performed_by`, `reviewed_by`; A-19 `ai_approval_gates.decided_by`; A-21 `knowledge_revisions.created_by`; A-23 `notifications.recipient_user_id`; A-24 `tasks.assignee_user_id`, `task_activities.created_by`; A-27 `audit_records.actor_user_id`; plus `created_by`/`updated_by` on every `app` root | Cross | RESTRICT |
| `public.tenants` | A-3 | all 51 tenant-scoped `app` tables (`tenant_id`) | Cross | RESTRICT |
| `app.organizations` | A-2 | A-13 `tax_regimes.organization_id` | Cross | RESTRICT |
| `app.teams` | A-2 | A-2 `memberships.team_id`, `workspaces.team_id` (same aggregate, sibling link) | Intra, non-composition | RESTRICT |
| `app.clients` | A-4 | A-6 `relationships.client_id`; A-8 `deal_parties.client_id`; A-9 `documents.client_id`; A-24 `tasks.client_id` | Cross | RESTRICT |
| `app.counterparties` | A-5 | A-8 `deal_parties.counterparty_id` | Cross | RESTRICT |
| `app.properties` | A-7 | A-8 `deals.property_id`; A-9 `documents.property_id`; A-24 `tasks.property_id` | Cross | RESTRICT |
| `app.deals` | A-8 | A-9 `documents.deal_id`; A-11 `financial_intents.deal_id`; A-12 `ledger_entries.deal_id`; A-14 `compliance_check_results.deal_id`; A-15 `risk_scores.deal_id`; A-24 `tasks.deal_id` | Cross | RESTRICT |
| `app.documents` | A-9 | A-10 `extracted_data_records.document_id` | Cross | RESTRICT |
| `app.document_versions` | A-9 | A-10 `extracted_data_records.document_version_id` | Cross | RESTRICT |
| `app.financial_intents` | A-11 | A-12 `ledger_entries.financial_intent_id` | Cross | RESTRICT |
| `app.process_definitions` | A-16 | A-17 `workflow_templates.process_definition_id`; A-8 `deal_workflow_instances.process_definition_id` (identity-only, no FK) | Cross | RESTRICT |
| `app.ai_policies` | A-20 | A-19 `ai_agents.policy_id` | Cross | RESTRICT |

### 2.5 The six core concepts stay distinct (ADR-P0.6-B-001)

Two concepts had no physical representation before this revision (**PC-PI-09**). They are added as
**entities inside existing aggregates** — the aggregate count stays exactly 27 (B04 is not amended).

| Concept | Physical representation | Owning aggregate | Cardinality |
|---|---|---|---|
| User | `public.users` | A-1 | platform-level identity, no `tenant_id` |
| Organization | `app.organizations` | A-2 | 1:1 with its tenant (`uq_organizations_tenant`) |
| Tenant | `public.tenants` | A-3 | data-isolation boundary; also the row that carries `tenant_type` |
| Workspace | `app.workspaces` | A-2 | User 1→1 personal; Organization 1→N organizational; Team 1→1 team |
| Team | `app.teams` | A-2 | child of Organization |
| Business Ownership | `app.business_ownership` | A-2 | cross-aggregate identity-only relation over client/property/deal/document/knowledge |

**No concept is collapsed into another.** Tenant is not Workspace: `public.tenants` is the isolation
boundary and its lifecycle is onboarding→active→suspended→archived, while `app.workspaces` is a
container for work whose lifecycle is active→archived, and a single tenant holds N workspaces.
Workspace is not Team: `app.workspaces` with `workspace_type = 'team'` is a 1:1 companion of exactly
one `app.teams` row, and a team is a membership grouping, not a container of data. Business Ownership
is not User identity: `app.business_ownership.owner_type` may be `organization` while every audit
column still attributes the act to a `user_id` (B03 §3.6: "a user may create a record but the
organization owns it"). Organization is not Tenant (§2.6 of B03: legal entity vs isolation boundary,
1:1 but separate). User is not Organization: `public.users` carries no `tenant_id`.

`app.workspaces` covers B03 §3.4 exactly (`workspace_id`, `owner_type` user|organization, `owner_id`,
`workspace_type` personal|organizational|team, `name`, `status` active|archived, `created_at`) and adds
one column, `team_id`, which is the physical carrier of B03's "Team 1→1 TeamWorkspace" relationship —
`owner_type` cannot express a team, so the link is carried explicitly rather than overloaded into
`owner_id`.

`app.business_ownership` covers B03 §3.6 exactly (`owned_record_id`, `owned_record_type`,
`owner_type` organization|user, `owner_id`, `tenant_id`). Both of its "reference" column pairs are
polymorphic across aggregates by definition; the consequences for referential integrity are stated in
§5.5 and are the reason this table is classified as an identity-only relation rather than an FK
participant.

### 2.6 Tables that are **not** aggregate-owned (infrastructure)

Three groups of physical objects exist in the package but are deliberately **not** owned by any
aggregate. They are listed here so that "every table has an owner" is a statement about the whole
package, not just the parts C03 finds convenient.

| Object(s) | Owner | Why not an aggregate |
|---|---|---|
| `outbox.outbox_events`, `outbox.outbox_dead_letter`, `outbox.event_dedup`, `outbox.aggregate_sequences`, `outbox.partition_maintenance_log` | C08 (Transactional Outbox) | Messaging infrastructure, not domain state. Events are *about* aggregates; they are not part of any aggregate's consistency boundary (ADR-P0.6-C-005). |
| `public.system_settings` | C10 (bootstrap/operations) | Global operational parameters (`setting_key` PK, no `tenant_id`), not a domain concept. |
| `app.chart_of_accounts` | **A-12** (aggregate-owned) | Listed as infrastructure in C10 §21 for backfill purposes only. C03 assigns it to A-12 because `app.posting_legs.account_code` is meaningless without it; see §4.4 for the `version` consequence. |

---

## 3. Domain Coverage — D1 … D20 (PC-PI-01)

### 3.1 The 20-row domain → aggregate → table matrix

Every approved domain is traced. Where a domain's *entire* state is persisted, the table list is the
answer. Where part of a domain deliberately has no table, the "not persisted" column says so and gives
the reason; these are declared exclusions, not omissions.

| D | Domain | Type | Aggregate(s) | Tables | Not persisted in Package C, and why |
|---|---|---|---|---|---|
| D1 | Identity, Accounts & Access | Core | A-1 | `public.users`, `public.user_credentials`, `public.user_sessions`, `public.user_mfa_devices`, `public.user_recovery_tokens` | No separate login/access-log table: successful and failed authentications are written to `audit.audit_records` (A-27) through S5, not to a domain table. |
| D2 | Organizations, Agencies & Teams | Core | A-2 (+A-3 for the 1:1 tenant link) | `app.organizations`, `app.teams`, `app.memberships`, `app.invitations`, `app.delegations`, `app.workspaces` | Organization branding assets are objects in S3/MinIO referenced by path, not rows. |
| D3 | CRM & Relationship Management | Core | A-6 | `app.relationships`, `app.interactions` | **Contact** (a person inside a client organization) has no table: B03 §4.1 fixes Client ≠ Contact and models the contact as `app.counterparties.contact_person` plus relationship-scoped interactions. A separate contacts entity would create a fourth party concept with no approved invariant. |
| D4 | Clients & Counterparties | Core | A-4, A-5 | `app.clients`, `app.client_preferences`, `app.client_qualification_history`, `app.counterparties` | Consent/DSAR artefacts are workflow state (A-24 tasks + A-27 audit), not a D4 table; 152-FZ retention is a C09 concern. |
| D5 | Property & Listing Management | Core | A-7 | `app.properties`, `app.listings`, `app.cadastral_references`, `app.property_rights` | Property photos and floor plans are S3 objects; only the object key lives in `app.document_versions` (A-9). Portal-side listing copies are not mirrored — `app.listings.external_portal_ids` stores the portal identifier only. |
| D6 | Deal & Transaction Management | Core | A-8 | `app.deals`, `app.deal_parties`, `app.deal_workflow_instances` | No `deal_events` table: deal state transitions are published to `outbox.outbox_events` (C08) and mirrored to `audit.audit_records`; a second in-domain event log would duplicate both. |
| D7 | Document Management | Core | A-9 | `app.documents`, `app.document_versions`, `app.document_access_grants` | **No binary column.** File bytes live in S3/MinIO; the table stores `storage_path`, `sha256_hash`, `file_size_bytes` (C07). This is deliberate: PostgreSQL is not the object store. |
| D8 | Document Intelligence & OCR | Core | A-10 | `app.extracted_data_records`, `app.extracted_field_items` | OCR provider request/response transcripts are not persisted: the normalised result is the record, and every extraction run is traceable through `outbox.outbox_events` + A-27. Storing raw provider payloads would create an unbounded PII store. |
| D9 | Financial Accounting | Core | A-11, A-12 | `app.financial_intents`, `app.ledger_entries`, `app.posting_legs`, `app.chart_of_accounts` | **Payment execution has no table** — see §3.2 EX-1. The platform persists the obligation (intent) and the double-entry posting, never the bank movement. Reconciliation files are S3 objects. |
| D10 | Russian Tax and Regulatory Support | Core | A-13 (+ A-14 for regulatory checks) | `app.tax_regimes` | **No regulatory-requirement catalog table**: ADR-P0.6-C-008 keeps legal validation as gates (L-001…L-007), not as data, because the statutory text is not owned by this system. Tax *rate tables* are configuration (`public.tenant_configurations.settings`), not domain state. |
| D11 | Business Process Management | Core | A-16, A-17 | `app.process_definitions`, `app.stage_definitions`, `app.sla_definitions`, `app.workflow_templates` | Live workflow *state* is `app.deal_workflow_instances`, owned by A-8, which references A-16 by identity only (§5.5). BPM definitions and their instances therefore never share an owning aggregate. |
| D12 | Workflow Automation | Core | A-18 | `app.automation_rules`, `app.automation_execution_logs` | Rule *simulation* runs are not persisted; only real executions are logged. Automation is deterministic and non-AI (B03 §4.19), so no model artefacts exist. |
| D13 | AI Agents and AI Operations | Core | A-19, A-20 | `app.ai_policies`, `app.ai_agents`, `app.ai_actions`, `app.ai_approval_gates` | **No vector/embedding table**: `app.knowledge_revisions.embedding_vector` is a nullable `JSONB` column (A-21). If ANN search is required it is a Package D migration (pgvector), not a Package C claim. Prompt/response transcripts are not persisted beyond `app.ai_actions.proposed_payload`. |
| D14 | Knowledge Management | Core | A-21 | `app.knowledge_articles`, `app.knowledge_revisions` | **No knowledge-graph edge table**: B03 §4.25 lists `Knowledge Graph Edge`, but no approved invariant or RP depends on graph traversal, and revisions already carry the article's content history. Declared as EX-5. |
| D15 | Analytics and Reporting | Core | A-22 | `app.metrics` | **No report-definition or dashboard table**: reports are computed at query time from `app.metrics` plus operational tables; a persisted report definition would be configuration, and configuration is `public.tenant_configurations.settings`. |
| D16 | Risk Detection and Compliance | Core | A-14, A-15 | `app.compliance_check_results`, `app.risk_scores` | Model binaries and factor weights are not persisted (they live with the model service); only `risk_scores.model_version` and `factors` are stored, which is what makes a past score auditable. |
| D17 | Communications and Notifications | Shared Platform | A-23 | `app.notifications` | **No message-thread/inbox table**: B01 D17 names "Notification / Message", but outbound delivery is delegated to the channel provider (SMTP/Telegram/SMS) and `app.notifications` records delivery state only. Inbound message bodies are not stored in Package C — declared as EX-6. |
| D18 | Tasks, Activities and Calendar | Shared Platform | A-24 | `app.tasks`, `app.task_activities`, `app.task_reminders` | **No calendar-event table**: a calendar entry is a `app.task_reminders` row (`remind_at`) plus the task's `due_date`; external calendar synchronisation is A-25's adapter. |
| D19 | External Integrations | Core | A-25 | `app.integration_adapters` | **No external-event store and no payment table.** Inbound/outbound payloads are carried by `outbox.outbox_events` (infrastructure, C08) and are not domain rows; payment execution is L5 human-only at the bank (EX-1, EX-2). |
| D20 | Platform Administration and Governance | Core | A-3, A-26, A-27 | `public.tenants`, `public.tenant_configurations`, `app.feature_flags`, `audit.audit_records` (+ `public.system_settings`, infrastructure) | **No governance-policy document table**: platform policy is code and ADRs, not rows. Audit *query* artefacts are views over `audit.audit_records`, not tables. |

### 3.2 Declared exclusions (capabilities deliberately without a table)

| ID | Capability | Domain | Why no persistence in Package C |
|---|---|---|---|
| EX-1 | Payment execution / bank transfer instruction | D9, D19 | B03 §6 fixes "Financial obligation vs Payment execution" as distinct: execution is an external bank movement, human-only at L5 (INV-049). Persisting an instruction would imply the platform can execute it. The obligation is `app.financial_intents`, the posting is `app.ledger_entries`; the movement itself is out of system. |
| EX-2 | External event archive | D19 | Events are delivered and de-duplicated in `outbox.*` (C08) with a retention window; a domain-side copy would create a second, divergent event history. |
| EX-3 | Regulatory requirement catalog (L-001…L-007) | D10 | ADR-P0.6-C-008 keeps legal validation as gates; the statutory text is not owned by this system and would go stale silently if copied into a table. |
| EX-4 | Dashboards, report definitions, saved queries | D15 | Derived presentation artefacts; computed at query time from `app.metrics` and operational tables. |
| EX-5 | Knowledge-graph edges | D14 | No approved invariant or RP requires traversal; `app.knowledge_revisions` carries content history. Adding an edge table without an invariant would be untraceable state. |
| EX-6 | Inbound message bodies / message threads | D17 | Delivery is delegated to the channel provider; storing bodies would create an unbounded PII store with no retention decision (L-006 unresolved). |
| EX-7 | Binary document content | D7, D8 | Object storage (S3/MinIO) by design; C07 defines the hybrid model (typed columns + validated JSONB + object key). |

### 3.3 Coverage count

- 20 of 20 domains have at least one persistence traceback (§3.1). Zero domains are wholly unpersisted.
- 7 sub-capabilities are explicitly excluded with reasons (§3.2).
- 27 of 27 aggregates are mapped (§2.2), 59 tables carry exactly one owner (§2.3).

---

## 4. Soft-Delete and `version` Enumeration (PC-PI-04, PC-TH-05, PC-OS-09, PC-PI-03)

### 4.1 The rule, stated once

> **SD-1.** `deleted_at TIMESTAMPTZ NULL` is present on the root table of exactly 21 aggregates and is
> **absent** from the root table of exactly 6. Soft delete is an `UPDATE`; it is therefore forbidden
> wherever an immutability trigger would reject `UPDATE`, and absent wherever a row is a computed or
> delivery artefact whose lifecycle is expressed by a status column instead.

> **SD-2.** Within a soft-deletable aggregate, a child table carries `deleted_at` only if the child has
> its own archival lifecycle (`status`/`is_active` that governs visibility). All other children are
> removed physically through the composition cascade. This keeps `deleted_at` from becoming a
> decorative column on every table (**the PC-PI-04 defect**: it was present on 4 of 27 blocks and
> justified nowhere).

> **VC-1.** `version INT NOT NULL DEFAULT 1` is present on every mutable aggregate **root** — including
> A-14, A-15, A-22 and A-23, which are mutable even though append-mostly — and absent by design on
> A-12 (`app.ledger_entries`, `app.posting_legs`) and A-27, whose rows are immutable and whose
> "version" would be an update counter on rows that can never be updated.

### 4.2 The 21 + 6 enumeration (27 rows)

| A | Aggregate | `deleted_at` | `version` | Child tables carrying `deleted_at` | Reason |
|---|---|---|---|---|---|
| A-1 | User | yes | yes | — | Identity rows are deactivated and tombstoned (`deleted_at`) for 152-FZ erasure with referential continuity. |
| A-2 | Organization | yes | yes | `teams`, `memberships`, `invitations` | Org, team, membership and invitation each have their own archival lifecycle (B03 §3.5 `status`; membership revocation; invitation expiry). |
| A-3 | Tenant | yes | yes | — | `ARCHIVED` is the business state; `deleted_at` is the platform tombstone that keeps the tenant row as an FK target while removing it from operational views. |
| A-4 | Client | yes | yes | — | Client archival is a business lifecycle (`ARCHIVED` qualification status) plus tombstone. |
| A-5 | Counterparty | yes | yes | — | Same as A-4. |
| A-6 | Relationship | yes | yes | — | Relationship has `ENDED` as a business state; deletion is a separate tombstone. |
| A-7 | Property | yes | yes | `listings` | Listings have their own `ARCHIVED` state and are withdrawn independently of the property. |
| A-8 | Deal | yes | yes | — | Deals are cancelled, not deleted; `deleted_at` supports erroneous-record correction without breaking ledger references. |
| A-9 | Document | yes | yes | — | Document retirement is a retention decision (C07/C09). `app.document_versions` rows are immutable and carry no `deleted_at`. |
| A-10 | ExtractedData | yes | yes | — | A rejected extraction is tombstoned, never physically removed while its document is under legal hold. |
| A-11 | FinancialIntent | yes | yes | — | Intents are withdrawn (soft) rather than deleted; posted intents are referenced by the ledger. |
| A-12 | LedgerEntry | **no** | **no** | — | Immutable ledger (INV-038, ADR-P0.6-C-007). `app.posting_legs` equally immutable; `app.chart_of_accounts` is mutable reference data and is the one table of A-12 carrying `version` (§4.4). |
| A-13 | TaxRegime | yes | yes | — | Regimes are closed by `valid_to`; tombstone covers erroneous rows. |
| A-14 | ComplianceCheck | **no** | yes | — | Append-only result (PC-TH-05). A result is superseded by a new row, never edited or deleted; therefore no `deleted_at`. It is still mutable *metadata-wise* in the sense that review columns are written after insert, so `version` is required (PC-PI-03). |
| A-15 | RiskScore | **no** | yes | — | Same as A-14: recomputation inserts a new score; the old one is retained for model audit. |
| A-16 | ProcessDefinition | yes | yes | — | Definitions are archived; `stage_definitions`/`sla_definitions` cascade with the definition. |
| A-17 | WorkflowTemplate | yes | yes | — | Templates are unpublished/archived, then tombstoned. |
| A-18 | AutomationRule | yes | yes | — | Rules are deactivated (`is_active`) and tombstoned; execution logs are append-only and carry no `deleted_at`. |
| A-19 | AIAgent | yes | yes | — | Agents are disabled (`is_enabled`) and tombstoned; actions and gates are append-only evidence. |
| A-20 | AIPolicy | yes | yes | — | Policies are superseded by a new version, with the old one tombstoned when retired. |
| A-21 | KnowledgeArticle | yes | yes | — | Articles are archived; revisions are immutable and carry no `deleted_at`. |
| A-22 | Metric | **no** | yes | — | A metric row is a computed observation of a closed period. Recomputing inserts a new row (unique on tenant/code/period); deleting an observation would falsify history. `version` is required because the row is written then completed (`calculated_at`). |
| A-23 | Notification | **no** | yes | — | A delivered notification is a delivery record. Withdrawal is expressed by `delivery_status`, not by deletion; retention is a partition/pruning decision (C09). `version` covers multi-step delivery state (`PENDING`→`SENT`→`DELIVERED`→`READ`). |
| A-24 | Task | yes | yes | — | Tasks are cancelled (`CANCELLED`) and tombstoned; activities/reminders cascade. |
| A-25 | IntegrationAdapter | yes | yes | — | Adapters are disabled (`is_enabled`) and tombstoned so credentials can be rotated before removal. |
| A-26 | FeatureFlag | yes | yes | — | Flags are retired, then tombstoned; a deleted flag must still be readable for audit. |
| A-27 | AuditRecord | **no** | **no** | — | Append-only, tamper-proof (INV-070). Any `UPDATE` — including `deleted_at` — is rejected by `trg_audit_tamper_proof`. |

### 4.3 Physical consequence — 26 of 59 tables carry `deleted_at`

The 21 roots above, plus the five lifecycle-bearing children named in §4.2 (`app.teams`,
`app.memberships`, `app.invitations`, `app.listings`, `app.chart_of_accounts`), give **26 tables**.
The remaining 33 tables carry no `deleted_at`, for one of exactly four reasons:

| Reason | Tables |
|---|---|
| Composition child / assignable entity, removed with the root or the tenant | `user_credentials`, `user_sessions`, `user_mfa_devices`, `user_recovery_tokens`, `tenant_configurations`, `client_preferences`, `property_rights`, `deal_parties`, `deal_workflow_instances`, `document_versions`, `document_access_grants`, `extracted_field_items`, `stage_definitions`, `sla_definitions`, `ai_approval_gates`, `task_reminders`, `workspaces`, `delegations`, `business_ownership` |
| Append-only log inside a mutable aggregate | `client_qualification_history`, `interactions`, `cadastral_references`, `automation_execution_logs`, `ai_actions`, `knowledge_revisions`, `task_activities` |
| Immutable posting / ledger | `ledger_entries`, `posting_legs` |
| Append-only root or platform row with no delete path | `compliance_check_results`, `risk_scores`, `metrics`, `notifications`, `audit_records` |

The 26 + 33 count equals 59. `app.workspaces` and `app.business_ownership` are in the first group:
neither is soft-deletable, and workspace archival is `status = 'archived'` (B03 §3.4).

### 4.4 `version` placement — 26 of 59 tables

`version` is present on the 21 soft-deletable roots plus A-14, A-15, A-22, A-23 (mutable append-mostly
roots) — i.e. 25 roots — **plus** `app.chart_of_accounts`. It is absent on A-12's two posting tables
and on A-27.

| Placement | Count | Tables |
|---|---|---|
| Roots with `version` | 25 | all roots except `app.ledger_entries` and `audit.audit_records` |
| Mutable reference table with `version` | 1 | `app.chart_of_accounts` |
| Deliberately without `version` | 33 | the two immutable roots (`ledger_entries`, `audit_records`) and the 31 non-root tables that are not the chart of accounts |

**The A-12 exception, stated explicitly.** The mandate is "no `version` on A-12". A-12's *posting* rows
are immutable (`app.ledger_entries`, `app.posting_legs`): no `version`, no `deleted_at`. A-12 also owns
the chart of accounts, which is mutable configuration referenced by `app.posting_legs.account_code`.
Removing `version` from it would leave a mutable table with no concurrency token, contradicting VC-1 in
the opposite direction. It therefore carries `version`, and this is the only table inside A-12 that
does. Optimistic concurrency for the ledger aggregate is not lost: the posting rows cannot be updated at
all.

### 4.5 What this resolves

| Finding | Was | Now |
|---|---|---|
| PC-PI-04 | mixin applied to 4/27 blocks, no rule | 21/6 enumerated per aggregate and per table, with SD-1/SD-2 as the rule (§4.1–§4.3) |
| PC-TH-05 / PC-OS-09 | "25 soft-deletable aggregates" asserted in three artifacts, enumerated in none | exactly 21, named; C02 §4.1 already matches (§4.2) |
| PC-PI-03 | 4 mutable roots without `version` | A-14, A-15, A-22, A-23 carry `version` in the DDL (§7); A-12/A-27 remain without by design |

---

## 5. Referential Integrity — Every FK, Its Class and Its `ON DELETE`

### 5.1 The two rules and the one exception

1. **Cross-aggregate → `ON DELETE RESTRICT`.** A row in aggregate X that points at aggregate Y must not
   be removed or blanked by deleting Y's row. The refusal is the feature: it surfaces the dependency to
   the erasure/retention workflow instead of destroying audit evidence (ADR-P0.6-C-003,
   ADR-P0.6-B-007).
2. **Intra-aggregate composition → `ON DELETE CASCADE`.** A child row has no life outside its root.
3. **Intra-aggregate sibling link → `ON DELETE RESTRICT`** (OW-4). Two cases exist:
   `app.memberships.team_id` and `app.workspaces.team_id`. CASCADE would delete a membership or a
   workspace because a team was deleted — a composition claim that is simply false.

There are **no other `ON DELETE` behaviours** in this schema. `SET NULL` is not used anywhere: it
silently falsifies a reference, which is the failure mode the review objected to in the pre-R1 CASCADE.

### 5.2 The corrected Document → ExtractedData edge (PC-PI-05)

`app.documents` (A-9) and `app.extracted_data_records` (A-10) are **separate aggregates** by
owner-approved decision ADR-P0.6-B-007 ("Document ≠ ExtractedData"), whose stated purpose is to prevent
one from silently destroying the other. The pre-R1 DDL (C05 §3.4, C07 §2) declared both FKs
`ON DELETE CASCADE`, which:

- let a document deletion destroy another aggregate's records — the exact coupling the ADR forbids;
- let `app.document_versions` (itself a *child* of A-9) cascade into a foreign aggregate root;
- destroyed the review trail of an extraction along with the document, a retention hazard under L-006.

**Corrected:**

```sql
ALTER TABLE app.extracted_data_records
    ADD CONSTRAINT fk_extracted_data_document
    FOREIGN KEY (document_id) REFERENCES app.documents(document_id) ON DELETE RESTRICT;

ALTER TABLE app.extracted_data_records
    ADD CONSTRAINT fk_extracted_data_version
    FOREIGN KEY (document_version_id) REFERENCES app.document_versions(version_id) ON DELETE RESTRICT;
```

Both are also stated inline in the `CREATE TABLE` of §7.12 (step `[S7.22]`), which is the form C10
will execute.

Consequence, stated so nobody re-discovers it as a bug: because `app.document_versions` cascades from
`app.documents` (intra-A-9 composition) while `app.extracted_data_records` restricts
`app.document_versions`, a hard `DELETE` of a document that has been extracted **fails** with
`23503 foreign_key_violation`. That is the intended behaviour. Document retirement is a lifecycle
transition (`lifecycle_state`, `retention_legal_hold`, C07/C09), not a `DELETE`.

### 5.3 `app.posting_legs` — the withdrawn "cascade" comment (PC-PI-07)

C05 §3.5 carried a comment saying posting legs cascade from `LedgerEntry`, above DDL that said
`ON DELETE RESTRICT`. The DDL was right and the comment was wrong. Legs are part of the entry's
posting, but the entry is immutable: a posting whose header could vanish would destroy double-entry
balance. `ON DELETE RESTRICT` is retained, the comment is withdrawn, and C05's comment must be
corrected (§8.4).

### 5.4 The FK catalog

Generated from the DDL in §7 (every `REFERENCES` clause in this artifact appears below; grouped rows
name every member table). `Class` uses **Cross** (different owning aggregate, OW-2), **Intra-C**
(intra-aggregate composition, OW-3) and **Intra-S** (intra-aggregate sibling link, OW-4).

| # | Child table (owning aggregate) | Column | Parent table (owning aggregate) | Class | `ON DELETE` | Justification |
|---|---|---|---|---|---|---|
| 1 | *(group)* all 51 tenant-scoped `app` tables | `tenant_id` | `public.tenants` (A-3) | Cross | **RESTRICT** | Tenancy root and the only tenant key (§5.6). `NOT NULL` on every row of schema `app`; RESTRICT means a tenant cannot be deleted while any aggregate row exists in it — tenant removal is an archival + purge workflow. Tables: `app.ai_actions`, `app.ai_agents`, `app.ai_approval_gates`, `app.ai_policies`, `app.automation_execution_logs`, `app.automation_rules`, `app.business_ownership`, `app.cadastral_references`, `app.chart_of_accounts`, `app.client_preferences`, `app.client_qualification_history`, `app.clients`, `app.compliance_check_results`, `app.counterparties`, `app.deal_parties`, `app.deal_workflow_instances`, `app.deals`, `app.delegations`, `app.document_access_grants`, `app.document_versions`, `app.documents`, `app.extracted_data_records`, `app.extracted_field_items`, `app.feature_flags`, `app.financial_intents`, `app.integration_adapters`, `app.interactions`, `app.invitations`, `app.knowledge_articles`, `app.knowledge_revisions`, `app.ledger_entries`, `app.listings`, `app.memberships`, `app.metrics`, `app.notifications`, `app.organizations`, `app.posting_legs`, `app.process_definitions`, `app.properties`, `app.property_rights`, `app.relationships`, `app.risk_scores`, `app.sla_definitions`, `app.stage_definitions`, `app.task_activities`, `app.task_reminders`, `app.tasks`, `app.tax_regimes`, `app.teams`, `app.workflow_templates`, `app.workspaces` |
| 2 | *(group)* 25 tables carrying `created_by` | `created_by` | `public.users` (A-1) | Cross | **RESTRICT** | Audit attribution to an A-1 identity (the `public.users` entry is A-1's own self-reference). RESTRICT so that user erasure can never silently blank or rewrite authorship. Tables: `app.ai_agents`, `app.ai_policies`, `app.automation_rules`, `app.business_ownership`, `app.chart_of_accounts`, `app.clients`, `app.counterparties`, `app.deals`, `app.documents`, `app.extracted_data_records`, `app.feature_flags`, `app.financial_intents`, `app.integration_adapters`, `app.knowledge_articles`, `app.knowledge_revisions`, `app.organizations`, `app.process_definitions`, `app.properties`, `app.relationships`, `app.task_activities`, `app.tasks`, `app.tax_regimes`, `app.workflow_templates`, `app.workspaces`, `public.users` |
| 3 | *(group)* 22 tables carrying `updated_by` | `updated_by` | `public.users` (A-1) | Cross | **RESTRICT** | Same as `created_by`, for the last writer. Tables: `app.ai_agents`, `app.ai_policies`, `app.automation_rules`, `app.chart_of_accounts`, `app.clients`, `app.counterparties`, `app.deals`, `app.documents`, `app.extracted_data_records`, `app.feature_flags`, `app.financial_intents`, `app.integration_adapters`, `app.knowledge_articles`, `app.organizations`, `app.process_definitions`, `app.properties`, `app.relationships`, `app.tasks`, `app.tax_regimes`, `app.workflow_templates`, `app.workspaces`, `public.users` |
| 4 | `public.user_credentials` (A-1) | `user_id` | `public.users` (A-1) | Intra-C | **CASCADE** | Credential is a composition of A-1: it has no identity apart from the user (1:1, `uq_user_credentials_user`). |
| 5 | `public.user_mfa_devices` (A-1) | `user_id` | `public.users` (A-1) | Intra-C | **CASCADE** | MFA device is a possession of one user; without the user it is meaningless and would be an orphaned secret. |
| 6 | `public.user_recovery_tokens` (A-1) | `user_id` | `public.users` (A-1) | Intra-C | **CASCADE** | Recovery token is a short-lived possession of one user. |
| 7 | `public.user_sessions` (A-1) | `user_id` | `public.users` (A-1) | Intra-C | **CASCADE** | Session is a composition of A-1 and is time-bounded; it must never outlive the identity. |
| 8 | `app.delegations` (A-2) | `delegate_user_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-2 -> A-1, same rationale as the delegator side. |
| 9 | `app.delegations` (A-2) | `delegator_user_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-2 -> A-1. A delegation is a record of authorization; deleting either identity must not erase the authorization trail (RP-013 attribution). |
| 10 | `app.delegations` (A-2) | `organization_id` | `app.organizations` (A-2) | Intra-C | **CASCADE** | Intra-A-2 composition: delegation scope is bounded by the organization. |
| 11 | `app.invitations` (A-2) | `organization_id` | `app.organizations` (A-2) | Intra-C | **CASCADE** | Intra-A-2 composition: the invitation is issued by one organization. |
| 12 | `app.memberships` (A-2) | `organization_id` | `app.organizations` (A-2) | Intra-C | **CASCADE** | Intra-A-2 composition: the membership is the organization's grant of a role. |
| 13 | `app.memberships` (A-2) | `team_id` | `app.teams` (A-2) | Intra-S | **RESTRICT** | Intra-aggregate sibling link (OW-4, DV-08b). A membership exists independently of its team assignment, so team deletion must be refused, not propagated as SET NULL or CASCADE. |
| 14 | `app.memberships` (A-2) | `user_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-2 -> A-1 (DV-08a). CASCADE was wrong: a user deletion would erase the organization's membership and role history. RESTRICT forces an explicit offboarding decision. |
| 15 | `app.teams` (A-2) | `leader_user_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-2 -> A-1. A user hard-delete must not blank or delete the team; leadership transfer is an explicit org action. |
| 16 | `app.teams` (A-2) | `organization_id` | `app.organizations` (A-2) | Intra-C | **CASCADE** | Intra-A-2 composition: a team has no existence outside its organization. |
| 17 | `app.workspaces` (A-2) | `team_id` | `app.teams` (A-2) | Intra-S | **RESTRICT** | Intra-aggregate sibling link (OW-4): the 1:1 team workspace is retained for archival even if a team row is hard-deleted; removal path is `status = 'archived'`. |
| 18 | `public.tenant_configurations` (A-3) | `tenant_id` | `public.tenants` (A-3) | Intra-C | **CASCADE** | 1:1 configuration of one tenant (intra-A-3 composition, `uq_tenant_configurations_tenant`). |
| 19 | `public.tenants` (A-3) | `owner_user_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-3 -> A-1 (DV-09). RESTRICT rather than SET NULL: nulling would be rejected by `ck_tenants_owner_required_for_independent` anyway (23514), so the dependency is stated instead of surfacing as a CHECK failure. |
| 20 | `app.client_preferences` (A-4) | `client_id` | `app.clients` (A-4) | Intra-C | **CASCADE** | 1:1 composition of A-4 (`uq_client_preferences_client`). |
| 21 | `app.client_qualification_history` (A-4) | `changed_by` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-4 -> A-1 attribution; RESTRICT preserves the authorship of a qualification change. |
| 22 | `app.client_qualification_history` (A-4) | `client_id` | `app.clients` (A-4) | Intra-C | **CASCADE** | Composition of A-4: the change log has meaning only relative to its client (rows remain append-only). |
| 23 | `app.clients` (A-4) | `assigned_agent_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-4 -> A-1. Assignment is revocable; a user hard-delete must not orphan or delete client records. |
| 24 | `app.interactions` (A-6) | `relationship_id` | `app.relationships` (A-6) | Intra-C | **CASCADE** | Composition of A-6: an interaction is logged against exactly one relationship. |
| 25 | `app.relationships` (A-6) | `agent_user_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-6 -> A-1. The agent is one endpoint of the relationship; its identity may not be deleted underneath a live relationship. |
| 26 | `app.relationships` (A-6) | `client_id` | `app.clients` (A-4) | Cross | **RESTRICT** | Cross-aggregate A-6 -> A-4. CRM history must block a client's hard deletion rather than disappear with it. |
| 27 | `app.cadastral_references` (A-7) | `property_id` | `app.properties` (A-7) | Intra-C | **CASCADE** | Composition of A-7: the Rosreestr verification log belongs to the property it verified. |
| 28 | `app.listings` (A-7) | `property_id` | `app.properties` (A-7) | Intra-C | **CASCADE** | Composition of A-7: the listing is the market representation of one property. |
| 29 | `app.property_rights` (A-7) | `property_id` | `app.properties` (A-7) | Intra-C | **CASCADE** | Composition of A-7: a registered share has no meaning detached from its property. |
| 30 | `app.deal_parties` (A-8) | `client_id` | `app.clients` (A-4) | Cross | **RESTRICT** | Cross-aggregate A-8 -> A-4: the deal's party list must survive client deletion (it is transaction evidence). |
| 31 | `app.deal_parties` (A-8) | `counterparty_id` | `app.counterparties` (A-5) | Cross | **RESTRICT** | Cross-aggregate A-8 -> A-5: same as the client side. |
| 32 | `app.deal_parties` (A-8) | `deal_id` | `app.deals` (A-8) | Intra-C | **CASCADE** | Composition of A-8: a party row exists only as a participant in one deal. |
| 33 | `app.deal_parties` (A-8) | `user_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-8 -> A-1: an internal agent recorded as a party. |
| 34 | `app.deal_workflow_instances` (A-8) | `deal_id` | `app.deals` (A-8) | Intra-C | **CASCADE** | Composition of A-8, 1:1 (`uq_deal_workflow_deal`): the running instance is the deal's state. |
| 35 | `app.deals` (A-8) | `lead_agent_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-8 -> A-1. The accountable agent of a deal cannot be deleted from under the deal. |
| 36 | `app.deals` (A-8) | `property_id` | `app.properties` (A-7) | Cross | **RESTRICT** | Cross-aggregate A-8 -> A-7. A completed transaction must not lose its object because the property row was removed; the deal is the retained record. |
| 37 | `app.document_access_grants` (A-9) | `document_id` | `app.documents` (A-9) | Intra-C | **CASCADE** | Composition of A-9: a grant is scoped to one document and dies with it. |
| 38 | `app.document_access_grants` (A-9) | `granted_to_user_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-9 -> A-1: an access grant must remain attributable after the user's erasure decision, which is why the reference refuses rather than nulls. |
| 39 | `app.document_versions` (A-9) | `document_id` | `app.documents` (A-9) | Intra-C | **CASCADE** | Composition of A-9: a version has no existence apart from its document (rows themselves are immutable). |
| 40 | `app.document_versions` (A-9) | `uploaded_by` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-9 -> A-1 attribution; RESTRICT preserves who supplied the bytes. |
| 41 | `app.documents` (A-9) | `client_id` | `app.clients` (A-4) | Cross | **RESTRICT** | Cross-aggregate A-9 -> A-4, same retention rationale. |
| 42 | `app.documents` (A-9) | `deal_id` | `app.deals` (A-8) | Cross | **RESTRICT** | Cross-aggregate A-9 -> A-8. Documents are retained for the regulatory period (C07/C09) and must not vanish with the deal; deletion is a retention decision, not a cascade. |
| 43 | `app.documents` (A-9) | `property_id` | `app.properties` (A-7) | Cross | **RESTRICT** | Cross-aggregate A-9 -> A-7, same retention rationale. |
| 44 | `app.extracted_data_records` (A-10) | `document_id` | `app.documents` (A-9) | Cross | **RESTRICT** | Cross-aggregate A-10 -> A-9. THE corrected edge (DV-06, PC-PI-05): ADR-P0.6-B-007 keeps Document and ExtractedData separate so that neither silently destroys the other. A document with extractions cannot be hard-deleted (`23503`); retirement is a lifecycle transition. |
| 45 | `app.extracted_data_records` (A-10) | `document_version_id` | `app.document_versions` (A-9) | Cross | **RESTRICT** | Cross-aggregate A-10 -> A-9. Second half of the PC-PI-05 correction: the version is itself a child of A-9, so a cascade here would let a child table destroy a foreign aggregate root. |
| 46 | `app.extracted_data_records` (A-10) | `reviewer_user_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-10 -> A-1: the human review decision must remain attributable (INV-032/033). |
| 47 | `app.extracted_field_items` (A-10) | `extracted_data_id` | `app.extracted_data_records` (A-10) | Intra-C | **CASCADE** | Composition of A-10: a field item is part of the extraction payload and has no standalone meaning. |
| 48 | `app.financial_intents` (A-11) | `approved_by` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-11 -> A-1: approval must remain attributable for the whole retention period. |
| 49 | `app.financial_intents` (A-11) | `deal_id` | `app.deals` (A-8) | Cross | **RESTRICT** | Cross-aggregate A-11 -> A-8: an obligation must not disappear with the deal it was raised for. |
| 50 | `app.ledger_entries` (A-12) | `deal_id` | `app.deals` (A-8) | Cross | **RESTRICT** | Cross-aggregate A-12 -> A-8: ledger rows are the permanent financial record of the deal. |
| 51 | `app.ledger_entries` (A-12) | `financial_intent_id` | `app.financial_intents` (A-11) | Cross | **RESTRICT** | Cross-aggregate A-12 -> A-11: the posting is the executed form of the intent and outlives it. |
| 52 | `app.ledger_entries` (A-12) | `posted_by` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-12 -> A-1: the posting actor is part of the audit chain (INV-038). |
| 53 | `app.ledger_entries` (A-12) | `reverses_entry_id` | `app.ledger_entries` (A-12) | Intra-C | **RESTRICT** | Intra-A-12 self-reference (OW-2/Ow-1 boundary): a correction chain must stay traversable, and the rows are immutable, so deletion is impossible either way. |
| 54 | `app.posting_legs` (A-12) | `ledger_entry_id` | `app.ledger_entries` (A-12) | Intra-C | **RESTRICT** | Intra-A-12, deliberately RESTRICT rather than CASCADE (§5.3, PC-PI-07): a posting whose header could be deleted destroys double-entry balance. The pre-R1 'legs cascade' comment is withdrawn. |
| 55 | `app.tax_regimes` (A-13) | `organization_id` | `app.organizations` (A-2) | Cross | **RESTRICT** | Cross-aggregate A-13 -> A-2: deleting the legal entity must not silently change the tenant's tax posture. |
| 56 | `app.compliance_check_results` (A-14) | `deal_id` | `app.deals` (A-8) | Cross | **RESTRICT** | Cross-aggregate A-14 -> A-8: a check result is evidence about a deal and is retained with it. |
| 57 | `app.compliance_check_results` (A-14) | `performed_by` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-14 -> A-1: the performer of a regulatory check must remain identifiable. |
| 58 | `app.compliance_check_results` (A-14) | `reviewed_by` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-14 -> A-1: same as performer, for the reviewing officer. |
| 59 | `app.risk_scores` (A-15) | `deal_id` | `app.deals` (A-8) | Cross | **RESTRICT** | Cross-aggregate A-15 -> A-8: past scores are retained for model audit even after the deal closes. |
| 60 | `app.sla_definitions` (A-16) | `stage_id` | `app.stage_definitions` (A-16) | Intra-C | **CASCADE** | Composition of A-16, 1:1 (`uq_sla_definitions_stage`): an SLA is owned by exactly one stage. |
| 61 | `app.stage_definitions` (A-16) | `process_definition_id` | `app.process_definitions` (A-16) | Intra-C | **CASCADE** | Composition of A-16: a stage exists only within its definition (`uq_stage_definitions_order`). |
| 62 | `app.workflow_templates` (A-17) | `process_definition_id` | `app.process_definitions` (A-16) | Cross | **RESTRICT** | Cross-aggregate A-17 -> A-16: a template must not survive as an orphan of a deleted definition; the deletion is refused while templates exist. |
| 63 | `app.automation_execution_logs` (A-18) | `automation_rule_id` | `app.automation_rules` (A-18) | Intra-C | **CASCADE** | Composition of A-18: execution rows describe executions of one rule. The durable audit trail of the deletion itself is in A-27, not here. |
| 64 | `app.ai_actions` (A-19) | `ai_agent_id` | `app.ai_agents` (A-19) | Intra-C | **CASCADE** | Composition of A-19: a proposal is produced by one agent and cannot be attributed or replayed without it. |
| 65 | `app.ai_agents` (A-19) | `policy_id` | `app.ai_policies` (A-20) | Cross | **RESTRICT** | Cross-aggregate A-19 -> A-20: an agent without a resolvable policy would be unbounded; the reference must be repointed deliberately, never nulled. |
| 66 | `app.ai_approval_gates` (A-19) | `action_id` | `app.ai_actions` (A-19) | Intra-C | **CASCADE** | Composition of A-19: a gate exists for exactly one action (`uq_ai_approval_gate_action`). |
| 67 | `app.ai_approval_gates` (A-19) | `decided_by` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-19 -> A-1: human approval is the control point of the AI boundary (B10) and must remain attributable. |
| 68 | `app.knowledge_revisions` (A-21) | `knowledge_article_id` | `app.knowledge_articles` (A-21) | Intra-C | **CASCADE** | Composition of A-21: revision history belongs to the article; individual revision rows are immutable. |
| 69 | `app.notifications` (A-23) | `recipient_user_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-23 -> A-1: a delivery record must not be orphaned by user erasure; it is anonymised by retention policy, not by nulling the FK. |
| 70 | `app.task_activities` (A-24) | `task_id` | `app.tasks` (A-24) | Intra-C | **CASCADE** | Composition of A-24: an activity row is part of the task's history. |
| 71 | `app.task_reminders` (A-24) | `task_id` | `app.tasks` (A-24) | Intra-C | **CASCADE** | Composition of A-24: a reminder has meaning only for its task. |
| 72 | `app.tasks` (A-24) | `assignee_user_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-24 -> A-1: an assigned task cannot lose its assignee silently; reassignment is explicit. |
| 73 | `app.tasks` (A-24) | `client_id` | `app.clients` (A-4) | Cross | **RESTRICT** | Cross-aggregate A-24 -> A-4: the task references the client it serves. |
| 74 | `app.tasks` (A-24) | `deal_id` | `app.deals` (A-8) | Cross | **RESTRICT** | Cross-aggregate A-24 -> A-8: the task references the deal it serves. |
| 75 | `app.tasks` (A-24) | `property_id` | `app.properties` (A-7) | Cross | **RESTRICT** | Cross-aggregate A-24 -> A-7: the task references the property it serves. |
| 76 | `audit.audit_records` (A-27) | `actor_user_id` | `public.users` (A-1) | Cross | **RESTRICT** | Cross-aggregate A-27 -> A-1. RESTRICT rather than nulling: the actor of an audit event is the event's evidentiary value (INV-070); erasure is handled by anonymisation under retention policy. |

### 5.5 Identity-only references that deliberately carry **no** foreign key

Cross-aggregate references are *identity-only* (ADR-P0.6-C-003). An FK is added only where a dangling
identity would corrupt the schema's own invariants. The following columns store a UUID and are
intentionally unconstrained, so that no implementer adds an FK "for consistency":

| Column | Refers to | Why no FK |
|---|---|---|
| `app.deal_workflow_instances.process_definition_id` | `app.process_definitions` (A-16) | A running instance must survive archiving/replacement of the definition it was instantiated from. Its `state_data` snapshot is the authority for the run. |
| `app.deal_workflow_instances.current_stage_id` | `app.stage_definitions` (A-16) | Same reason, and the stage may be reordered by a later definition version. |
| `app.ai_actions.context_entity_id` | any aggregate | Polymorphic by design (`action_type` determines the target). Enforced by the AI gateway, not by an FK that could only point at one table. |
| `app.business_ownership.owned_record_id` + `owned_record_type` | client / property / deal / document / knowledge | Polymorphic; B03 §3.6 gives no single target table. `UNIQUE (tenant_id, owned_record_type, owned_record_id)` guarantees one owner per record. |
| `app.business_ownership.owner_id` + `owner_type` | `app.organizations` (A-2) or `public.users` (A-1) | Polymorphic by mandate (`owner_type` = organization or user). The RESTRICT semantics are enforced as an application invariant: the ownership row must be removed or transferred **before** the owner or the owned record is hard-deleted. |
| `audit.audit_records.entity_id` | any aggregate | Audit is an append-only cross-domain log; an FK would make audit rows block deletion of the entities they describe. |
| `audit.audit_records.tenant_id` | `public.tenants` | Deliberate (C10 §14): audit rows must survive tenant archival/deletion for the retention period. Audit is still RLS-scoped (§6). |
| `app.posting_legs.account_code` | `app.chart_of_accounts.account_code` | Value reference, not identity: historical postings must remain readable if a chart entry is retired. Uniqueness of `(tenant_id, account_code)` is enforced on the chart itself. |
| `outbox.outbox_events.aggregate_id` | any aggregate | Infrastructure; the outbox must be writable inside the producing transaction without an FK to every aggregate table (C08). |
| `app.business_ownership` (entire row) | n/a | Not a composition of any aggregate: it is the assignment relation. It is never cascaded and never removed implicitly. |

### 5.6 Tenant key

Every tenant-scoped table has exactly one tenant key, with this identical column definition in every
`CREATE TABLE` of §7 (a column definition, not a statement, so it is written inline):

`tenant_id UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT`

- `NOT NULL` — there is no such thing as an unscoped row in schema `app`.
- `REFERENCES … RESTRICT` — a tenant cannot be deleted while any row of any aggregate exists in it;
  tenant removal is an archival + purge workflow, never a `DELETE` that cascades 51 tables.
- Column type and nullability are uniform, which is what makes the RLS loop in C04 §6.2 sound.

The three deliberate absences are `public.tenants` (it *is* the tenant), `public.users` and its four
children (A-1 is platform-level identity, per B03/B09 §4.1), and `public.system_settings`
(global parameters). `audit.audit_records.tenant_id` is `NOT NULL` but carries no FK (§5.5).

---

## 6. RLS Applicability

C03 asserts **which tables are RLS-applicable**; C04 owns the policy DDL and the enable/force
statements. Policy text is not repeated here — a divergent copy of a policy is a defect generator.

### 6.1 Applies — 51 tables in schema `app`

Every table in schema `app` carries `tenant_id UUID NOT NULL`, and is therefore covered by the
column-driven loop in **C04 §6.2** (policies `tenant_isolation_allow` PERMISSIVE and
`tenant_isolation_hard` RESTRICTIVE, `ENABLE` + `FORCE ROW LEVEL SECURITY`).

| Aggregate | RLS-applicable tables |
|---|---|
| A-2 | `organizations`, `teams`, `memberships`, `invitations`, `delegations`, `workspaces`, `business_ownership` |
| A-4 | `clients`, `client_preferences`, `client_qualification_history` |
| A-5 | `counterparties` |
| A-6 | `relationships`, `interactions` |
| A-7 | `properties`, `listings`, `cadastral_references`, `property_rights` |
| A-8 | `deals`, `deal_parties`, `deal_workflow_instances` |
| A-9 | `documents`, `document_versions`, `document_access_grants` |
| A-10 | `extracted_data_records`, `extracted_field_items` |
| A-11 | `financial_intents` |
| A-12 | `ledger_entries`, `posting_legs`, `chart_of_accounts` |
| A-13 | `tax_regimes` |
| A-14 | `compliance_check_results` |
| A-15 | `risk_scores` |
| A-16 | `process_definitions`, `stage_definitions`, `sla_definitions` |
| A-17 | `workflow_templates` |
| A-18 | `automation_rules`, `automation_execution_logs` |
| A-19 | `ai_agents`, `ai_actions`, `ai_approval_gates` |
| A-20 | `ai_policies` |
| A-21 | `knowledge_articles`, `knowledge_revisions` |
| A-22 | `metrics` |
| A-23 | `notifications` |
| A-24 | `tasks`, `task_activities`, `task_reminders` |
| A-25 | `integration_adapters` |
| A-26 | `feature_flags` |

Count: 7 + 3 + 1 + 2 + 4 + 3 + 3 + 2 + 1 + 3 + 1 + 1 + 1 + 3 + 1 + 2 + 3 + 1 + 2 + 1 + 1 + 3 + 1 + 1 = **51**.

`app.workspaces` and `app.business_ownership` are covered without any C04 change, because both carry
`tenant_id` and C04 §6.2 selects on column presence rather than on a hard-coded table list. The
package's `app` table count therefore moves from 49 (C10 §13) to **51**.

### 6.2 Applies — `audit.audit_records` (1 table, different policy family)

`audit.audit_records` has `tenant_id UUID NOT NULL` but **no FK** to `public.tenants` (§5.5). It is
RLS-applicable and uses C04 §7's three-policy family (`audit_append_allow`, `audit_read_allow`,
`tenant_isolation_hard`) because an append-only table cannot use a single `FOR ALL` pair.

### 6.3 Does not apply — 7 tables

| Table(s) | Why not RLS | Control instead |
|---|---|---|
| `public.tenants` | Platform registry; no `tenant_id` column (it *is* the tenant). Structurally excluded by the column-driven loop. | Grants: `app_runtime` gets `SELECT` only (C10 §12.2 / C04 §10). |
| `public.users`, `public.user_credentials`, `public.user_sessions`, `public.user_mfa_devices`, `public.user_recovery_tokens` | A-1 is platform-level identity; a user is legitimately visible across tenants through memberships (B09 §4.1). A `tenant_id` would be wrong. | Grants + service-layer authorization on membership. |
| `public.system_settings` | Global operational parameters; no tenant dimension. | Grants (migrator-owned, read-only to runtime). |

### 6.4 Note on C04/C10 policy-expression divergence

C04 §6.1 and C10 §17.3 both define the restrictive policy, with different expressions: C04 uses
`tenant_id IS NOT NULL`, C10 uses `tenant_id = app.require_tenant_id()`. The C10 form is strictly
stronger and is the one this artifact's `tenant_id NOT NULL` design assumes. **C04 is authoritative for
policy DDL**; the divergence is recorded here only so that it is not mistaken for a C03 defect, and it
is carried into the C04 remediation queue (§8.4).

---

## 7. Physical DDL — All 27 Aggregates

### 7.0 How to read this section

- Order is **C10 §5 execution order**, not domain order: Step 5 (`public.tenants`) → Step 6 (identity
  plane) → Step 7 (`app`, in FK dependency order) → Step 8 (`audit`). Step tags `[S5.1]`, `[S7.22]` …
  are C10's object identifiers, so each block can be diffed against C10 directly.
- The two tables C10 does not yet define (`app.workspaces`, `app.business_ownership`) are published as
  `[S7.51]` and `[S7.52]` — after `[S7.50]` and after every object they depend on (`[S6.1]` users,
  `[S7.01]` organizations, `[S7.02]` teams). No existing step number is renumbered.
- Where a block differs from C10, the deviation is tagged in-line as `-- [C03-R1 DV-0n]` and registered
  in §8.2. Everything not tagged is C10 verbatim.
- Every table states: column name, PG type, nullability, default, PK, FK, UNIQUE, CHECK, tenant key,
  and its `deleted_at` / `version` decision (§4).
- `TIMESTAMPTZ` defaults use `clock_timestamp()` (not `now()`) for insert-time truth; this matches C10
  and C02 §4.1.

### 7.1 `public.tenants` — A-3 Tenant (Step 5)

```sql
-- [S5.1] THE ROOT TABLE. Every tenant-scoped table references this one.
-- owner_user_id carries no inline FK: public.users does not exist yet (C10 §2 row 6.0).
-- [C03-R1 DV-01] deleted_at added: A-3 is one of the 21 soft-deletable aggregates (§4.2).
-- STATUS is the business lifecycle; deleted_at is the platform tombstone that keeps the row
-- available as an FK target while hiding it from operational views.
CREATE TABLE IF NOT EXISTS public.tenants (
    tenant_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name          VARCHAR(255) NOT NULL,
    tenant_type   VARCHAR(32)  NOT NULL,
    status        VARCHAR(32)  NOT NULL DEFAULT 'ACTIVE',
    owner_user_id UUID NULL,
    version       INT NOT NULL DEFAULT 1,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at    TIMESTAMPTZ NULL,
    CONSTRAINT ck_tenants_tenant_type
        CHECK (tenant_type IN ('AGENCY', 'INDEPENDENT_REALTOR', 'PLATFORM')),
    CONSTRAINT ck_tenants_status
        CHECK (status IN ('ONBOARDING', 'ACTIVE', 'SUSPENDED', 'ARCHIVED')),
    CONSTRAINT ck_tenants_owner_only_for_independent
        CHECK (tenant_type = 'INDEPENDENT_REALTOR' OR owner_user_id IS NULL),
    CONSTRAINT ck_tenants_owner_required_for_independent
        CHECK (tenant_type <> 'INDEPENDENT_REALTOR' OR owner_user_id IS NOT NULL),
    CONSTRAINT ck_tenants_deleted_implies_archived
        CHECK (deleted_at IS NULL OR status = 'ARCHIVED')
);

-- [S5.2] Partial unique indexes: the tenant-shape rules.
-- No deleted_at predicate is needed: ck_tenants_deleted_implies_archived makes every tombstoned
-- tenant ARCHIVED, and ARCHIVED rows are already excluded by the predicate below.
CREATE UNIQUE INDEX IF NOT EXISTS uq_tenants_owner_independent
    ON public.tenants (owner_user_id)
    WHERE tenant_type = 'INDEPENDENT_REALTOR' AND owner_user_id IS NOT NULL AND status <> 'ARCHIVED';

CREATE UNIQUE INDEX IF NOT EXISTS uq_tenants_platform_singleton
    ON public.tenants (tenant_type)
    WHERE tenant_type = 'PLATFORM';
```

| Property | Value |
|---|---|
| PK | `tenant_id` |
| Tenant key | none — this *is* the tenant; `tenant_id` is the referenced key, never a scoping column |
| UNIQUE | `uq_tenants_owner_independent` (partial), `uq_tenants_platform_singleton` (partial) |
| CHECK | tenant_type ∈ 3, status ∈ 4, owner only/required for INDEPENDENT_REALTOR, deleted ⇒ ARCHIVED |
| `deleted_at` | **yes** (A-3, §4.2) |
| `version` | **yes** (mutable root) |
| RLS | no (§6.3) — grants-controlled |

`ck_tenants_deleted_implies_archived` is new in R1.3: it prevents a tombstone from coexisting with an
operational status, which would otherwise let a "deleted" tenant keep accepting writes through the
`ARCHIVED`-only filters used by C04's scenarios.

### 7.2 Identity plane — A-1 User (Step 6)

```sql
-- [S6.1] Global identity. No tenant_id by design (A-1 is platform-level).
CREATE TABLE IF NOT EXISTS public.users (
    user_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email       VARCHAR(255) NOT NULL,
    phone       VARCHAR(32) NULL,
    first_name  VARCHAR(128) NOT NULL,
    last_name   VARCHAR(128) NOT NULL,
    middle_name VARCHAR(128) NULL,
    is_active   BOOLEAN NOT NULL DEFAULT true,
    is_verified BOOLEAN NOT NULL DEFAULT false,
    version     INT NOT NULL DEFAULT 1,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by  UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by  UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at  TIMESTAMPTZ NULL
);

-- [S6.2] Owned children of the User aggregate — all intra-aggregate compositions.
CREATE TABLE IF NOT EXISTS public.user_credentials (
    credential_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id             UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    password_hash       VARCHAR(255) NOT NULL,
    password_salt       VARCHAR(64) NOT NULL,
    password_updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_user_credentials_user UNIQUE (user_id)
);

CREATE TABLE IF NOT EXISTS public.user_sessions (
    session_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id            UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    refresh_token_hash VARCHAR(255) NOT NULL,
    ip_address         INET NULL,
    user_agent         TEXT NULL,
    expires_at         TIMESTAMPTZ NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_user_sessions_token UNIQUE (refresh_token_hash),
    CONSTRAINT ck_user_sessions_expiry CHECK (expires_at > created_at)
);

CREATE TABLE IF NOT EXISTS public.user_mfa_devices (
    device_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id          UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    device_type      VARCHAR(32) NOT NULL CHECK (device_type IN ('TOTP', 'WEBAUTHN')),
    secret_encrypted BYTEA NOT NULL,
    is_confirmed     BOOLEAN NOT NULL DEFAULT false,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS public.user_recovery_tokens (
    token_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    token_hash VARCHAR(255) NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    used_at    TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_user_recovery_tokens_hash UNIQUE (token_hash)
);

-- [S6.3] The single deferred FK edge from C10 §2 row 6.0. Guarded: ADD CONSTRAINT has no IF NOT EXISTS.
-- [C03-R1 DV-09] SET NULL -> RESTRICT: a cross-aggregate reference may not be silently nulled.
-- For INDEPENDENT_REALTOR tenants the CHECK constraint would reject the null anyway (23514);
-- RESTRICT makes the dependency explicit instead of surfacing as a CHECK failure.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint
         WHERE conname = 'fk_tenants_owner_user'
           AND conrelid = 'public.tenants'::regclass
    ) THEN
        ALTER TABLE public.tenants
            ADD CONSTRAINT fk_tenants_owner_user
            FOREIGN KEY (owner_user_id) REFERENCES public.users(user_id) ON DELETE RESTRICT;
    END IF;
END
$$;

-- [S6.4] Platform tenancy configuration, 1:1 with a tenant (intra-aggregate composition of A-3).
CREATE TABLE IF NOT EXISTS public.tenant_configurations (
    config_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE CASCADE,
    subscription_tier VARCHAR(64) NOT NULL DEFAULT 'STANDARD',
    settings          JSONB NOT NULL DEFAULT '{}'::jsonb,
    quota_limits      JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_tenant_configurations_tenant UNIQUE (tenant_id)
);

-- [S6.6] Business-key index ratified by C06.
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email
    ON public.users (email) WHERE deleted_at IS NULL;
```

`public.system_settings` is created at C10 `[S6.5]`; it is infrastructure, not aggregate-owned (§2.6),
and is therefore not restated here.

### 7.3 `app.organizations` — A-2 Organization, root (Step 7, `[S7.01]`)

```sql
-- [S7.01]
CREATE TABLE IF NOT EXISTS app.organizations (
    organization_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    name            VARCHAR(255) NOT NULL,
    legal_name      VARCHAR(255) NOT NULL,
    inn             VARCHAR(12) NOT NULL,
    kpp             VARCHAR(9) NULL,
    ogrn            VARCHAR(15) NULL,
    legal_form      VARCHAR(32) NOT NULL,
    tax_regime_type VARCHAR(32) NOT NULL DEFAULT 'USN_INCOME',
    legal_address   JSONB NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT true,
    version         INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by      UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by      UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT uq_organizations_tenant UNIQUE (tenant_id)
);
```

| Property | Value |
|---|---|
| PK | `organization_id` |
| Tenant key | `tenant_id NOT NULL` → `public.tenants` RESTRICT; also `UNIQUE` ⇒ agency tenant ⇔ organization 1:1 |
| CHECK | none beyond type/width; `tax_regime_type` values are validated by A-13 (`app.tax_regimes.regime_type`) |
| `deleted_at` / `version` | yes / yes |

### 7.4 `app` — A-2 children (Step 7, `[S7.02]`–`[S7.05]`)

```sql
-- [S7.02]
CREATE TABLE IF NOT EXISTS app.teams (
    team_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    name            VARCHAR(128) NOT NULL,
    leader_user_id  UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    status          VARCHAR(16) NOT NULL DEFAULT 'active',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT ck_teams_status CHECK (status IN ('active', 'archived')),
    CONSTRAINT uq_teams_org_name UNIQUE (organization_id, name)
);

-- [S7.03]
CREATE TABLE IF NOT EXISTS app.memberships (
    membership_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE CASCADE,
    -- [C03-R1 DV-08a] CASCADE -> RESTRICT: cross-aggregate (A-2 -> A-1). A user hard-delete
    -- must not erase the organization's membership and role history.
    user_id         UUID NOT NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    role            VARCHAR(64) NOT NULL,
    -- [C03-R1 DV-08b] SET NULL -> RESTRICT: intra-aggregate sibling link (OW-4), not a composition.
    team_id         UUID NULL REFERENCES app.teams(team_id) ON DELETE RESTRICT,
    is_active       BOOLEAN NOT NULL DEFAULT true,
    joined_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT ck_memberships_role
        CHECK (role IN ('OWNER', 'ADMIN', 'BROKER', 'AGENT', 'COMPLIANCE')),
    CONSTRAINT uq_memberships_org_user UNIQUE (organization_id, user_id)
);

-- [S7.04]
CREATE TABLE IF NOT EXISTS app.invitations (
    invitation_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    email           VARCHAR(255) NOT NULL,
    role            VARCHAR(64) NOT NULL,
    token_hash      VARCHAR(255) NOT NULL,
    expires_at      TIMESTAMPTZ NOT NULL,
    accepted_at     TIMESTAMPTZ NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT uq_invitations_token UNIQUE (token_hash),
    CONSTRAINT ck_invitations_role
        CHECK (role IN ('OWNER', 'ADMIN', 'BROKER', 'AGENT', 'COMPLIANCE'))
);

-- [S7.05]
CREATE TABLE IF NOT EXISTS app.delegations (
    delegation_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE CASCADE,
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    delegator_user_id UUID NOT NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    delegate_user_id  UUID NOT NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    scope             VARCHAR(64) NOT NULL,
    valid_from        TIMESTAMPTZ NOT NULL,
    valid_to          TIMESTAMPTZ NOT NULL,
    revoked_at        TIMESTAMPTZ NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_delegations_window CHECK (valid_to > valid_from),
    CONSTRAINT ck_delegations_distinct CHECK (delegator_user_id <> delegate_user_id)
);
```

### 7.5 `app.workspaces` — A-2 Organization, entity for B03 §3.4 (Step 7, `[S7.51]` NEW)

This is **not** a new aggregate. It is an entity inside A-2, covering B03 §3.4. It is created after
`[S7.50]` because its dependencies (`[S6.1]` users, `[S7.01]` organizations, `[S7.02]` teams) all
predate it; no cycle is introduced.

```sql
-- [S7.51] NEW IN R1.3 (resolves PC-PI-09). Workspace is an entity of A-2, not a 28th aggregate.
-- B03 §3.4 attribute set is preserved exactly; team_id is the physical carrier of
-- "Team 1->1 TeamWorkspace" (§2.5), because owner_type cannot express a team.
CREATE TABLE IF NOT EXISTS app.workspaces (
    workspace_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    owner_type     VARCHAR(16) NOT NULL,
    owner_id       UUID NOT NULL,                 -- identity-only: public.users or app.organizations
    workspace_type VARCHAR(16) NOT NULL,
    team_id        UUID NULL REFERENCES app.teams(team_id) ON DELETE RESTRICT,
    name           VARCHAR(128) NOT NULL,
    status         VARCHAR(16) NOT NULL DEFAULT 'active',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by     UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by     UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    CONSTRAINT ck_workspaces_owner_type
        CHECK (owner_type IN ('user', 'organization')),
    CONSTRAINT ck_workspaces_type
        CHECK (workspace_type IN ('personal', 'organizational', 'team')),
    CONSTRAINT ck_workspaces_status
        CHECK (status IN ('active', 'archived')),
    -- A personal workspace belongs to a user; organizational and team workspaces to an organization.
    CONSTRAINT ck_workspaces_owner_matches_type
        CHECK ((workspace_type = 'personal'       AND owner_type = 'user')
            OR (workspace_type = 'organizational' AND owner_type = 'organization')
            OR (workspace_type = 'team'           AND owner_type = 'organization')),
    -- team_id is present exactly when the workspace is a team workspace.
    CONSTRAINT ck_workspaces_team_link
        CHECK ((workspace_type = 'team' AND team_id IS NOT NULL)
            OR (workspace_type <> 'team' AND team_id IS NULL))
);

-- B03 §3.4 cardinalities: User 1->1 personal, Organization 1->N organizational, Team 1->1 team.
CREATE UNIQUE INDEX IF NOT EXISTS uq_workspaces_personal_per_user
    ON app.workspaces (owner_id)
    WHERE workspace_type = 'personal' AND status <> 'archived';

CREATE UNIQUE INDEX IF NOT EXISTS uq_workspaces_team
    ON app.workspaces (team_id)
    WHERE team_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_workspaces_org_name
    ON app.workspaces (tenant_id, owner_id, name)
    WHERE workspace_type = 'organizational' AND status <> 'archived';
```

| Property | Value |
|---|---|
| PK | `workspace_id` |
| Tenant key | `tenant_id NOT NULL` → tenants RESTRICT |
| FK | `team_id` → `app.teams` RESTRICT (intra-aggregate sibling, OW-4) |
| Identity-only | `owner_id` + `owner_type` — polymorphic user/organization (§5.5) |
| UNIQUE | personal-per-user (partial), team (partial), org+name (partial) |
| CHECK | owner_type ∈ {user, organization}; workspace_type ∈ {personal, organizational, team}; status ∈ {active, archived}; owner/type consistency; team_id presence iff team workspace |
| `deleted_at` | **no** — archival is `status = 'archived'` (§4.3); soft delete is not modelled twice |
| `version` | **no** — not an aggregate root; concurrency token lives on `app.organizations` |
| RLS | yes (§6.1) — carries `tenant_id` |

The three partial unique indexes are the only physical enforcement of the B03 cardinalities; the
`ck_workspaces_*` checks prevent a row that would make them meaningless (e.g. a "personal" workspace
owned by an organization).

### 7.6 `app.business_ownership` — A-2, entity for B03 §3.6 (Step 7, `[S7.52]` NEW)

```sql
-- [S7.52] NEW IN R1.3 (resolves PC-PI-09). Business Ownership is a cross-aggregate identity-only
-- relation owned by A-2: the organization (or the independent user) is the owner of record.
-- It is NEVER cascaded and never removed implicitly (§5.5).
CREATE TABLE IF NOT EXISTS app.business_ownership (
    business_ownership_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    owned_record_id       UUID NOT NULL,   -- identity-only, polymorphic (§5.5)
    owned_record_type     VARCHAR(32) NOT NULL,
    owner_type            VARCHAR(16) NOT NULL,
    owner_id              UUID NOT NULL,   -- identity-only: app.organizations or public.users
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    CONSTRAINT ck_business_ownership_owner_type
        CHECK (owner_type IN ('organization', 'user')),
    CONSTRAINT ck_business_ownership_record_type
        CHECK (owned_record_type IN ('client', 'counterparty', 'property', 'deal',
                                     'document', 'knowledge_article')),
    -- One record has exactly one owner of record: transfer is an UPDATE, never a second row.
    CONSTRAINT uq_business_ownership_record
        UNIQUE (tenant_id, owned_record_type, owned_record_id)
);
```

| Property | Value |
|---|---|
| PK | `business_ownership_id` |
| Tenant key | `tenant_id NOT NULL` → tenants RESTRICT |
| UNIQUE | `(tenant_id, owned_record_type, owned_record_id)` — one owner per record |
| CHECK | owner_type ∈ {organization, user}; owned_record_type ∈ 6 approved record kinds |
| Identity-only | `owned_record_id`/`owned_record_type` and `owner_id`/`owner_type` (§5.5) |
| `deleted_at` | **no** — ownership transfer is an `UPDATE`; there is no tombstone state (§4.3) |
| `version` | **no** — not a root; the owned aggregate root carries the token |
| RLS | yes (§6.1) |

Ownership transfer is an `UPDATE` of `owner_type`/`owner_id` (B09 §6: "data can be transferred between
personal and organizational ownership with authorization"), which is why the uniqueness is on the
*record*, not on the record + owner.

### 7.7 `app` — A-4 Client and A-5 Counterparty (Step 7, `[S7.06]`–`[S7.09]`)

```sql
-- [S7.06]
CREATE TABLE IF NOT EXISTS app.clients (
    client_id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    first_name            VARCHAR(128) NOT NULL,
    last_name             VARCHAR(128) NOT NULL,
    middle_name           VARCHAR(128) NULL,
    phone                 VARCHAR(32) NOT NULL,
    email                 VARCHAR(255) NULL,
    snils                 VARCHAR(14) NULL,
    inn                   VARCHAR(12) NULL,
    client_type           VARCHAR(32) NOT NULL DEFAULT 'INDIVIDUAL',
    qualification_status  VARCHAR(32) NOT NULL DEFAULT 'LEAD',
    assigned_agent_id     UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    version               INT NOT NULL DEFAULT 1,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by            UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at            TIMESTAMPTZ NULL,
    CONSTRAINT ck_clients_type
        CHECK (client_type IN ('INDIVIDUAL', 'LEGAL_ENTITY', 'SELF_EMPLOYED')),
    CONSTRAINT ck_clients_qualification
        CHECK (qualification_status IN ('LEAD', 'QUALIFIED', 'ACTIVE', 'DISQUALIFIED', 'ARCHIVED'))
);

-- [S7.07]
CREATE TABLE IF NOT EXISTS app.client_preferences (
    preference_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id             UUID NOT NULL REFERENCES app.clients(client_id) ON DELETE CASCADE,
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    target_property_type  VARCHAR(64) NULL,
    budget_min            NUMERIC(15, 2) NULL,
    budget_max            NUMERIC(15, 2) NULL,
    preferred_districts   JSONB NOT NULL DEFAULT '[]'::jsonb,
    mortgage_required     BOOLEAN NOT NULL DEFAULT false,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_client_preferences_client UNIQUE (client_id),
    CONSTRAINT ck_client_preferences_budget
        CHECK (budget_min IS NULL OR budget_max IS NULL OR budget_max >= budget_min)
);

-- [S7.08]
CREATE TABLE IF NOT EXISTS app.client_qualification_history (
    history_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id       UUID NOT NULL REFERENCES app.clients(client_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    previous_status VARCHAR(32) NOT NULL,
    new_status      VARCHAR(32) NOT NULL,
    reason          TEXT NULL,
    changed_by      UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    changed_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_client_qual_history_distinct CHECK (previous_status <> new_status)
);

-- [S7.09]
CREATE TABLE IF NOT EXISTS app.counterparties (
    counterparty_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    name              VARCHAR(255) NOT NULL,
    counterparty_type VARCHAR(32) NOT NULL,
    inn               VARCHAR(12) NULL,
    kpp               VARCHAR(9) NULL,
    contact_person    VARCHAR(128) NULL,
    phone             VARCHAR(32) NULL,
    email             VARCHAR(255) NULL,
    is_active         BOOLEAN NOT NULL DEFAULT true,
    version           INT NOT NULL DEFAULT 1,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by        UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by        UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at        TIMESTAMPTZ NULL,
    CONSTRAINT ck_counterparties_type
        CHECK (counterparty_type IN ('BANK', 'DEVELOPER', 'NOTARY', 'AGENT_CO_BROKER', 'APPRAISER'))
);
```

### 7.8 `app` — A-6 Relationship (Step 7, `[S7.10]`–`[S7.11]`)

```sql
-- [S7.10]
CREATE TABLE IF NOT EXISTS app.relationships (
    relationship_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    agent_user_id   UUID NOT NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    client_id       UUID NOT NULL REFERENCES app.clients(client_id) ON DELETE RESTRICT,
    stage           VARCHAR(32) NOT NULL DEFAULT 'ESTABLISHED',
    version         INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by      UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by      UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT ck_relationships_stage
        CHECK (stage IN ('ESTABLISHED', 'ACTIVE', 'DORMANT', 'ENDED')),
    CONSTRAINT uq_relationships_agent_client UNIQUE (tenant_id, agent_user_id, client_id)
);

-- [S7.11]
CREATE TABLE IF NOT EXISTS app.interactions (
    interaction_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    relationship_id  UUID NOT NULL REFERENCES app.relationships(relationship_id) ON DELETE CASCADE,
    tenant_id        UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    interaction_type VARCHAR(32) NOT NULL,
    summary          TEXT NOT NULL,
    details          JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at      TIMESTAMPTZ NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_interactions_type
        CHECK (interaction_type IN ('CALL', 'MEETING', 'EMAIL', 'MESSENGER', 'SITE_VISIT'))
);
```

`app.relationships.client_id` is a cross-aggregate reference (A-6 → A-4) and is therefore RESTRICT: the
CRM history of a client must block the client's hard deletion rather than disappear with it.

### 7.9 `app` — A-7 Property (Step 7, `[S7.12]`–`[S7.15]`)

```sql
-- [S7.12]
CREATE TABLE IF NOT EXISTS app.properties (
    property_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    cadastral_number VARCHAR(64) NULL,
    property_type    VARCHAR(32) NOT NULL,
    status           VARCHAR(32) NOT NULL DEFAULT 'DRAFT',
    address_raw      TEXT NOT NULL,
    address_fias_id  UUID NULL,
    address_parsed   JSONB NOT NULL,
    total_area       NUMERIC(8, 2) NOT NULL,
    living_area      NUMERIC(8, 2) NULL,
    kitchen_area     NUMERIC(8, 2) NULL,
    floor            INT NULL,
    floors_total     INT NULL,
    build_year       INT NULL,
    version          INT NOT NULL DEFAULT 1,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by       UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by       UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at       TIMESTAMPTZ NULL,
    CONSTRAINT ck_properties_type
        CHECK (property_type IN ('APARTMENT', 'ROOM', 'HOUSE', 'LAND', 'COMMERCIAL', 'PARKING')),
    CONSTRAINT ck_properties_status
        CHECK (status IN ('DRAFT', 'ACTIVE', 'UNDER_OFFER', 'SOLD', 'WITHDRAWN', 'ARCHIVED')),
    CONSTRAINT ck_properties_area CHECK (total_area > 0)
);

-- [S7.13]
CREATE TABLE IF NOT EXISTS app.listings (
    listing_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    property_id         UUID NOT NULL REFERENCES app.properties(property_id) ON DELETE CASCADE,
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    listing_type        VARCHAR(32) NOT NULL,
    status              VARCHAR(32) NOT NULL DEFAULT 'DRAFT',
    price               NUMERIC(15, 2) NOT NULL,
    currency            VARCHAR(3) NOT NULL DEFAULT 'RUB',
    description         TEXT NULL,
    published_at        TIMESTAMPTZ NULL,
    external_portal_ids JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at          TIMESTAMPTZ NULL,
    CONSTRAINT ck_listings_type CHECK (listing_type IN ('SALE', 'RENT_LONG', 'RENT_SHORT')),
    CONSTRAINT ck_listings_status CHECK (status IN ('DRAFT', 'PUBLISHED', 'UNPUBLISHED', 'ARCHIVED')),
    CONSTRAINT ck_listings_price CHECK (price > 0)
);

-- [S7.14]
CREATE TABLE IF NOT EXISTS app.cadastral_references (
    reference_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    property_id        UUID NOT NULL REFERENCES app.properties(property_id) ON DELETE CASCADE,
    tenant_id          UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    cadastral_number   VARCHAR(64) NOT NULL,
    rosreestr_data     JSONB NOT NULL DEFAULT '{}'::jsonb,
    encumbrances_found BOOLEAN NOT NULL DEFAULT false,
    verified_at        TIMESTAMPTZ NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- [S7.15]
CREATE TABLE IF NOT EXISTS app.property_rights (
    right_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    property_id         UUID NOT NULL REFERENCES app.properties(property_id) ON DELETE CASCADE,
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    owner_name          VARCHAR(255) NOT NULL,
    share_numerator     INT NOT NULL DEFAULT 1,
    share_denominator   INT NOT NULL DEFAULT 1,
    registration_number VARCHAR(64) NULL,
    registration_date   DATE NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_property_rights_share
        CHECK (share_denominator > 0 AND share_numerator > 0)
);
```

`app.listings.deleted_at` is intentional (§4.3): a listing is withdrawn (`ARCHIVED`) independently of
its property. `app.cadastral_references` is an append-only verification log; it carries no
`deleted_at` and is removed with the property.

### 7.10 `app` — A-8 Deal (Step 7, `[S7.16]`–`[S7.18]`)

```sql
-- [S7.16]
CREATE TABLE IF NOT EXISTS app.deals (
    deal_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    deal_number          VARCHAR(64) NOT NULL,
    deal_stage           VARCHAR(32) NOT NULL DEFAULT 'INITIATION',
    property_id          UUID NOT NULL REFERENCES app.properties(property_id) ON DELETE RESTRICT,
    lead_agent_id        UUID NOT NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    transaction_price    NUMERIC(15, 2) NOT NULL,
    deposit_amount       NUMERIC(15, 2) NULL,
    commission_expected  NUMERIC(15, 2) NULL,
    commission_agreed    NUMERIC(15, 2) NULL,
    target_closing_date  DATE NULL,
    actual_closing_date  DATE NULL,
    cancellation_reason  TEXT NULL,
    version              INT NOT NULL DEFAULT 1,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by           UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by           UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at           TIMESTAMPTZ NULL,
    CONSTRAINT ck_deals_stage
        CHECK (deal_stage IN ('INITIATION', 'VERIFICATION', 'MORTGAGE', 'REGISTRATION',
                              'CLOSING', 'COMPLETED', 'CANCELLED', 'ARCHIVED')),
    CONSTRAINT ck_deals_price CHECK (transaction_price > 0),
    CONSTRAINT ck_deals_closing
        CHECK (actual_closing_date IS NULL OR actual_closing_date >= target_closing_date
               OR target_closing_date IS NULL)
);

-- [S7.17]
CREATE TABLE IF NOT EXISTS app.deal_parties (
    deal_party_id    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deal_id          UUID NOT NULL REFERENCES app.deals(deal_id) ON DELETE CASCADE,
    tenant_id        UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    role             VARCHAR(32) NOT NULL,
    client_id        UUID NULL REFERENCES app.clients(client_id) ON DELETE RESTRICT,
    counterparty_id  UUID NULL REFERENCES app.counterparties(counterparty_id) ON DELETE RESTRICT,
    user_id          UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    share_percentage NUMERIC(5, 2) NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_deal_parties_role
        CHECK (role IN ('BUYER', 'SELLER', 'BUYER_AGENT', 'SELLER_AGENT', 'LENDER', 'NOTARY')),
    CONSTRAINT ck_deal_parties_share
        CHECK (share_percentage IS NULL OR (share_percentage > 0 AND share_percentage <= 100)),
    -- Exactly one party identity per row.
    CONSTRAINT ck_deal_parties_one_identity
        CHECK (num_nonnulls(client_id, counterparty_id, user_id) = 1)
);

-- [S7.18]
CREATE TABLE IF NOT EXISTS app.deal_workflow_instances (
    instance_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deal_id               UUID NOT NULL REFERENCES app.deals(deal_id) ON DELETE CASCADE,
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    -- Identity-only references into A-16 (§5.5): a running instance must survive replacement
    -- of the definition it was instantiated from. Deliberately NOT foreign keys.
    process_definition_id UUID NOT NULL,
    current_stage_id      UUID NOT NULL,
    state_data            JSONB NOT NULL DEFAULT '{}'::jsonb,
    started_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    completed_at          TIMESTAMPTZ NULL,
    CONSTRAINT uq_deal_workflow_deal UNIQUE (deal_id),
    CONSTRAINT ck_deal_workflow_completion
        CHECK (completed_at IS NULL OR completed_at >= started_at)
);
```

`app.deals.property_id` is cross-aggregate (A-8 → A-7) and RESTRICT: a completed transaction must not
lose its object because the property row was removed.

### 7.11 `app` — A-9 Document (Step 7, `[S7.19]`–`[S7.21]`)

```sql
-- [S7.19]
CREATE TABLE IF NOT EXISTS app.documents (
    document_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    deal_id              UUID NULL REFERENCES app.deals(deal_id) ON DELETE RESTRICT,
    property_id          UUID NULL REFERENCES app.properties(property_id) ON DELETE RESTRICT,
    client_id            UUID NULL REFERENCES app.clients(client_id) ON DELETE RESTRICT,
    document_type        VARCHAR(64) NOT NULL,
    title                VARCHAR(255) NOT NULL,
    lifecycle_state      VARCHAR(32) NOT NULL DEFAULT 'UPLOADED',
    is_confidential      BOOLEAN NOT NULL DEFAULT true,
    retention_legal_hold BOOLEAN NOT NULL DEFAULT false,
    version              INT NOT NULL DEFAULT 1,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by           UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by           UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at           TIMESTAMPTZ NULL,
    CONSTRAINT ck_documents_lifecycle
        CHECK (lifecycle_state IN ('UPLOADED', 'VALIDATED', 'ACCEPTED', 'PROCESSING',
                                   'ANALYZED', 'READY', 'ROUTED', 'ARCHIVED')),
    CONSTRAINT ck_documents_any_anchor
        CHECK (num_nonnulls(deal_id, property_id, client_id) >= 1)
);

-- [S7.20]
CREATE TABLE IF NOT EXISTS app.document_versions (
    version_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id    UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE CASCADE,
    tenant_id      UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    version_number INT NOT NULL,
    storage_path   VARCHAR(512) NOT NULL,
    file_name      VARCHAR(255) NOT NULL,
    file_size_bytes BIGINT NOT NULL,
    mime_type      VARCHAR(128) NOT NULL,
    sha256_hash    CHAR(64) NOT NULL,
    uploaded_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    uploaded_by    UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    CONSTRAINT uq_document_versions_number UNIQUE (document_id, version_number),
    CONSTRAINT ck_document_versions_size CHECK (file_size_bytes >= 0),
    CONSTRAINT ck_document_versions_number_positive CHECK (version_number > 0)
);

-- [S7.21]
CREATE TABLE IF NOT EXISTS app.document_access_grants (
    grant_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id        UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE CASCADE,
    tenant_id          UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    granted_to_user_id UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    granted_to_role    VARCHAR(64) NULL,
    permission_level   VARCHAR(32) NOT NULL,
    valid_until        TIMESTAMPTZ NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_doc_grants_permission CHECK (permission_level IN ('READ', 'WRITE', 'APPROVE')),
    CONSTRAINT ck_doc_grants_subject
        CHECK (num_nonnulls(granted_to_user_id, granted_to_role) = 1)
);
```

`ck_documents_any_anchor` states the invariant that a document is always attached to at least one
business object; a document with no anchor could never be found by any aggregate's query path.
`ck_doc_grants_subject` prevents a grant that names neither a user nor a role (an unenforceable grant).

### 7.12 `app` — A-10 ExtractedData (Step 7, `[S7.22]`–`[S7.23]`)

```sql
-- [S7.22] F-MED-B01 hybrid storage: typed relational columns + validated JSONB (C07).
-- [C03-R1 DV-06] BOTH FKs are CROSS-aggregate (A-10 -> A-9) and are RESTRICT, not CASCADE.
-- ADR-P0.6-B-007: Document (storage/lifecycle) and ExtractedData (OCR output) are separate
-- aggregates precisely so that one cannot silently destroy the other.
CREATE TABLE IF NOT EXISTS app.extracted_data_records (
    extracted_data_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id                UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    document_id              UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE RESTRICT,
    document_version_id      UUID NOT NULL REFERENCES app.document_versions(version_id) ON DELETE RESTRICT,
    document_classification  VARCHAR(64) NOT NULL,
    verification_status      VARCHAR(32) NOT NULL DEFAULT 'PENDING',
    confidence_score         NUMERIC(5, 4) NOT NULL,
    reviewer_user_id         UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    reviewed_at              TIMESTAMPTZ NULL,
    rejection_reason         TEXT NULL,
    cadastral_number         VARCHAR(64) NULL,
    transaction_price        NUMERIC(15, 2) NULL,
    currency                 VARCHAR(3) NULL DEFAULT 'RUB',
    contract_date            DATE NULL,
    seller_inn               VARCHAR(12) NULL,
    buyer_inn                VARCHAR(12) NULL,
    seller_name              VARCHAR(255) NULL,
    buyer_name               VARCHAR(255) NULL,
    notary_registration_number VARCHAR(64) NULL,
    extracted_fields_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    ocr_metadata             JSONB NOT NULL DEFAULT '{}'::jsonb,
    version                  INT NOT NULL DEFAULT 1,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by               UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by               UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at               TIMESTAMPTZ NULL,
    CONSTRAINT ck_extracted_verification
        CHECK (verification_status IN ('PENDING', 'APPROVED', 'REJECTED')),
    CONSTRAINT ck_extracted_confidence
        CHECK (confidence_score >= 0 AND confidence_score <= 1),
    -- INV-032/033: a rejection must carry a reason, an approval must carry a reviewer.
    CONSTRAINT ck_extracted_review_complete
        CHECK ((verification_status = 'PENDING')
            OR (verification_status = 'APPROVED' AND reviewer_user_id IS NOT NULL
                AND reviewed_at IS NOT NULL)
            OR (verification_status = 'REJECTED' AND rejection_reason IS NOT NULL
                AND reviewed_at IS NOT NULL))
);

-- [S7.23]
CREATE TABLE IF NOT EXISTS app.extracted_field_items (
    field_item_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    extracted_data_id UUID NOT NULL REFERENCES app.extracted_data_records(extracted_data_id) ON DELETE CASCADE,
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    field_key         VARCHAR(128) NOT NULL,
    field_value_text  TEXT NULL,
    confidence        NUMERIC(5, 4) NOT NULL,
    page_number       INT NOT NULL DEFAULT 1,
    bounding_box      JSONB NULL,
    CONSTRAINT ck_extracted_field_confidence CHECK (confidence >= 0 AND confidence <= 1),
    CONSTRAINT ck_extracted_field_page CHECK (page_number > 0)
);
```

Consequence of DV-06, restated because it will be observed at runtime: a hard `DELETE` of a document
that has been extracted fails with `23503`. That is the design (§5.2), not a defect.

### 7.13 `app` — A-11 FinancialIntent and A-12 LedgerEntry (Step 7, `[S7.24]`–`[S7.26]`, `[S7.49]`)

```sql
-- [S7.24]
CREATE TABLE IF NOT EXISTS app.financial_intents (
    financial_intent_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    deal_id             UUID NOT NULL REFERENCES app.deals(deal_id) ON DELETE RESTRICT,
    intent_type         VARCHAR(32) NOT NULL,
    amount              NUMERIC(15, 2) NOT NULL,
    currency            VARCHAR(3) NOT NULL DEFAULT 'RUB',
    status              VARCHAR(32) NOT NULL DEFAULT 'SUBMITTED',
    approved_by         UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    approved_at         TIMESTAMPTZ NULL,
    rejection_reason    TEXT NULL,
    version             INT NOT NULL DEFAULT 1,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by          UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by          UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at          TIMESTAMPTZ NULL,
    CONSTRAINT ck_financial_intents_type
        CHECK (intent_type IN ('COMMISSION_RECEIVABLE', 'COMMISSION_SPLIT', 'DEPOSIT',
                               'EXPENSE', 'TAX_WITHHOLDING')),
    CONSTRAINT ck_financial_intents_status
        CHECK (status IN ('SUBMITTED', 'APPROVED', 'REJECTED', 'POSTED')),
    CONSTRAINT ck_financial_intents_amount CHECK (amount > 0),
    -- INV: an intent may only reach POSTED through APPROVED, and approval needs an approver.
    CONSTRAINT ck_financial_intents_approval
        CHECK ((status IN ('SUBMITTED', 'REJECTED') AND approved_at IS NULL)
            OR (status IN ('APPROVED', 'POSTED') AND approved_by IS NOT NULL AND approved_at IS NOT NULL))
);

-- [S7.25] IMMUTABLE via trigger (ADR-P0.6-C-007). No deleted_at, no version (§4.4).
CREATE TABLE IF NOT EXISTS app.ledger_entries (
    ledger_entry_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    financial_intent_id UUID NULL REFERENCES app.financial_intents(financial_intent_id) ON DELETE RESTRICT,
    deal_id             UUID NULL REFERENCES app.deals(deal_id) ON DELETE RESTRICT,
    entry_number        VARCHAR(64) NOT NULL,
    entry_date          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    description         TEXT NOT NULL,
    is_reversal         BOOLEAN NOT NULL DEFAULT false,
    reverses_entry_id   UUID NULL REFERENCES app.ledger_entries(ledger_entry_id) ON DELETE RESTRICT,
    posted_by           UUID NOT NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_ledger_entries_number UNIQUE (tenant_id, entry_number),
    CONSTRAINT ck_ledger_reversal_consistency
        CHECK ((is_reversal = false AND reverses_entry_id IS NULL)
            OR (is_reversal = true  AND reverses_entry_id IS NOT NULL)),
    CONSTRAINT ck_ledger_no_self_reversal CHECK (reverses_entry_id IS NULL OR reverses_entry_id <> ledger_entry_id)
);

-- [S7.26] IMMUTABLE via trigger. RESTRICT, not CASCADE (PC-PI-07, §5.3).
CREATE TABLE IF NOT EXISTS app.posting_legs (
    leg_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_entry_id UUID NOT NULL REFERENCES app.ledger_entries(ledger_entry_id) ON DELETE RESTRICT,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    account_code    VARCHAR(32) NOT NULL,
    direction       VARCHAR(6) NOT NULL CHECK (direction IN ('DEBIT', 'CREDIT')),
    amount          NUMERIC(15, 2) NOT NULL CHECK (amount > 0),
    currency        VARCHAR(3) NOT NULL DEFAULT 'RUB',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- [S7.49] Chart of accounts: reference data inside A-12, mutable, hence version (§4.4).
CREATE TABLE IF NOT EXISTS app.chart_of_accounts (
    account_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    account_code VARCHAR(32) NOT NULL,
    name_ru      VARCHAR(255) NOT NULL,
    account_type VARCHAR(32) NOT NULL,
    is_active    BOOLEAN NOT NULL DEFAULT true,
    version      INT NOT NULL DEFAULT 1,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by   UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by   UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at   TIMESTAMPTZ NULL,
    CONSTRAINT ck_chart_of_accounts_type
        CHECK (account_type IN ('ASSET', 'LIABILITY', 'EQUITY', 'REVENUE', 'EXPENSE')),
    CONSTRAINT uq_chart_of_accounts_code UNIQUE (tenant_id, account_code)
);
```

`app.ledger_entries.reverses_entry_id` is a self-reference inside A-12: RESTRICT, because a correction
chain must remain traversable and the rows are immutable anyway.
`app.posting_legs.ledger_entry_id` is intra-aggregate but deliberately **RESTRICT**: a posting whose
header could be deleted would destroy double-entry balance. This is the corrected statement of
PC-PI-07 — the pre-R1 comment claiming cascade is withdrawn.

### 7.14 `app` — A-13, A-14, A-15 (Step 7, `[S7.27]`–`[S7.29]`)

```sql
-- [S7.27]
CREATE TABLE IF NOT EXISTS app.tax_regimes (
    tax_regime_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE RESTRICT,
    regime_type     VARCHAR(32) NOT NULL,
    valid_from      DATE NOT NULL,
    valid_to        DATE NULL,
    is_active       BOOLEAN NOT NULL DEFAULT true,
    rate_override   NUMERIC(5, 2) NULL,
    version         INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by      UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by      UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT ck_tax_regimes_type
        CHECK (regime_type IN ('USN_INCOME', 'USN_INCOME_EXPENSE', 'OSNO', 'NPD_SELF_EMPLOYED', 'PATENT')),
    CONSTRAINT ck_tax_regimes_window CHECK (valid_to IS NULL OR valid_to > valid_from),
    CONSTRAINT ck_tax_regimes_rate
        CHECK (rate_override IS NULL OR (rate_override >= 0 AND rate_override <= 100))
);

-- [S7.28] Append-only result. [C03-R1 DV-02] deleted_at REMOVED, version ADDED (§4.2, §4.4).
CREATE TABLE IF NOT EXISTS app.compliance_check_results (
    compliance_check_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    deal_id             UUID NOT NULL REFERENCES app.deals(deal_id) ON DELETE RESTRICT,
    check_type          VARCHAR(64) NOT NULL,
    status              VARCHAR(32) NOT NULL,
    is_advisory         BOOLEAN NOT NULL DEFAULT true,
    details             JSONB NOT NULL DEFAULT '{}'::jsonb,
    performed_by        UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    reviewed_by         UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    performed_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    version             INT NOT NULL DEFAULT 1,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_compliance_status
        CHECK (status IN ('PASSED', 'WARNING', 'BLOCKED', 'MANUAL_REVIEW_REQUIRED')),
    CONSTRAINT ck_compliance_check_type
        CHECK (check_type IN ('AML_115_FZ', 'CADASTRAL_ENCUMBRANCE', 'BANKRUPTCY_CHECK',
                              'POWER_OF_ATTORNEY_VALIDATION', 'OWNERSHIP_CHECK', 'MORTGAGE_CHECK',
                              'MINOR_OWNER_CHECK', 'COMPLETENESS_CHECK'))
);

-- [S7.29] Append-only result. [C03-R1 DV-03] deleted_at REMOVED, version ADDED.
CREATE TABLE IF NOT EXISTS app.risk_scores (
    risk_score_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    deal_id       UUID NOT NULL REFERENCES app.deals(deal_id) ON DELETE RESTRICT,
    score_value   NUMERIC(5, 2) NOT NULL,
    risk_level    VARCHAR(32) NOT NULL,
    factors       JSONB NOT NULL DEFAULT '[]'::jsonb,
    model_version VARCHAR(32) NOT NULL,
    is_advisory   BOOLEAN NOT NULL DEFAULT true,
    calculated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    version       INT NOT NULL DEFAULT 1,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_risk_scores_range CHECK (score_value >= 0 AND score_value <= 100),
    CONSTRAINT ck_risk_scores_level CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL'))
);
```

**Why A-14/A-15 keep `version` while losing `deleted_at`.** The rows are appended (a new check run or a
recomputation inserts a new row) but they are not write-once: review columns
(`reviewed_by`, `version`, `updated_at`) are written after insert. Optimistic concurrency is therefore
required (VC-1, PC-PI-03), while a soft delete would be a lifecycle claim the aggregate does not make.
Removing the two columns C10 had attached (`deleted_at`) and adding the one it lacked (`version`) is
DV-02/DV-03.

### 7.15 `app` — A-16 ProcessDefinition and A-17 WorkflowTemplate (Step 7, `[S7.30]`–`[S7.33]`)

```sql
-- [S7.30]
CREATE TABLE IF NOT EXISTS app.process_definitions (
    process_definition_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    name                  VARCHAR(255) NOT NULL,
    process_type          VARCHAR(64) NOT NULL,
    is_active             BOOLEAN NOT NULL DEFAULT true,
    version               INT NOT NULL DEFAULT 1,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by            UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at            TIMESTAMPTZ NULL,
    CONSTRAINT ck_process_definitions_type
        CHECK (process_type IN ('DEAL_LIFECYCLE', 'CLIENT_ONBOARDING', 'DOCUMENT_VERIFICATION'))
);

-- [S7.31]
CREATE TABLE IF NOT EXISTS app.stage_definitions (
    stage_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    process_definition_id UUID NOT NULL REFERENCES app.process_definitions(process_definition_id) ON DELETE CASCADE,
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    stage_name            VARCHAR(128) NOT NULL,
    sequence_order        INT NOT NULL,
    is_mandatory          BOOLEAN NOT NULL DEFAULT true,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_stage_definitions_order UNIQUE (process_definition_id, sequence_order),
    CONSTRAINT ck_stage_definitions_order CHECK (sequence_order > 0)
);

-- [S7.32]
CREATE TABLE IF NOT EXISTS app.sla_definitions (
    sla_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    stage_id        UUID NOT NULL REFERENCES app.stage_definitions(stage_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    duration_hours  INT NOT NULL,
    escalation_role VARCHAR(64) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_sla_definitions_duration CHECK (duration_hours > 0),
    CONSTRAINT uq_sla_definitions_stage UNIQUE (stage_id)
);

-- [S7.33]
CREATE TABLE IF NOT EXISTS app.workflow_templates (
    workflow_template_id  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    process_definition_id UUID NOT NULL REFERENCES app.process_definitions(process_definition_id) ON DELETE RESTRICT,
    title                 VARCHAR(255) NOT NULL,
    steps_config          JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_published          BOOLEAN NOT NULL DEFAULT false,
    version               INT NOT NULL DEFAULT 1,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by            UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at            TIMESTAMPTZ NULL
);
```

### 7.16 `app` — A-18 AutomationRule (Step 7, `[S7.34]`–`[S7.35]`)

```sql
-- [S7.34]
CREATE TABLE IF NOT EXISTS app.automation_rules (
    automation_rule_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id          UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    rule_name          VARCHAR(255) NOT NULL,
    event_trigger      VARCHAR(128) NOT NULL,
    conditions         JSONB NOT NULL DEFAULT '{}'::jsonb,
    actions            JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_active          BOOLEAN NOT NULL DEFAULT false,
    version            INT NOT NULL DEFAULT 1,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by         UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by         UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at         TIMESTAMPTZ NULL
);

-- [S7.35]
CREATE TABLE IF NOT EXISTS app.automation_execution_logs (
    execution_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    automation_rule_id UUID NOT NULL REFERENCES app.automation_rules(automation_rule_id) ON DELETE CASCADE,
    tenant_id          UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    status             VARCHAR(32) NOT NULL,
    error_message      TEXT NULL,
    executed_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_automation_execution_status
        CHECK (status IN ('SUCCESS', 'FAILED', 'SKIPPED')),
    CONSTRAINT ck_automation_execution_error
        CHECK ((status = 'FAILED' AND error_message IS NOT NULL) OR status <> 'FAILED')
);
```

### 7.17 `app` — A-20 AIPolicy and A-19 AIAgent (Step 7, `[S7.36]`–`[S7.39]`)

Policies are created before agents because `app.ai_agents.policy_id` references them (`[S7.36]`
precedes `[S7.37]`).

```sql
-- [S7.36]
CREATE TABLE IF NOT EXISTS app.ai_policies (
    ai_policy_id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id                        UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    policy_name                      VARCHAR(128) NOT NULL,
    max_allowed_autonomy             VARCHAR(8) NOT NULL DEFAULT 'L2',
    prohibited_domains               JSONB NOT NULL DEFAULT '["FINANCIAL_EXECUTION", "LEGAL_SUBMISSION"]'::jsonb,
    require_human_confirmation_threshold NUMERIC(5, 4) NOT NULL DEFAULT 0.85,
    version                          INT NOT NULL DEFAULT 1,
    created_at                       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by                       UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at                       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by                       UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at                       TIMESTAMPTZ NULL,
    -- INV-049: L5 is not a value in the domain, so it cannot be stored.
    CONSTRAINT ck_ai_policies_autonomy CHECK (max_allowed_autonomy IN ('L0', 'L1', 'L2', 'L3', 'L4')),
    CONSTRAINT ck_ai_policies_threshold
        CHECK (require_human_confirmation_threshold >= 0 AND require_human_confirmation_threshold <= 1)
);

-- [S7.37]
CREATE TABLE IF NOT EXISTS app.ai_agents (
    ai_agent_id    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    agent_code     VARCHAR(64) NOT NULL,
    name           VARCHAR(128) NOT NULL,
    autonomy_level VARCHAR(8) NOT NULL,
    is_enabled     BOOLEAN NOT NULL DEFAULT true,
    policy_id      UUID NULL REFERENCES app.ai_policies(ai_policy_id) ON DELETE RESTRICT,
    version        INT NOT NULL DEFAULT 1,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by     UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by     UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at     TIMESTAMPTZ NULL,
    CONSTRAINT ck_ai_agents_autonomy CHECK (autonomy_level IN ('L0', 'L1', 'L2', 'L3', 'L4')),
    CONSTRAINT uq_ai_agents_code UNIQUE (tenant_id, agent_code)
);

-- [S7.38]
CREATE TABLE IF NOT EXISTS app.ai_actions (
    action_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ai_agent_id       UUID NOT NULL REFERENCES app.ai_agents(ai_agent_id) ON DELETE CASCADE,
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    action_type       VARCHAR(64) NOT NULL,
    context_entity_id UUID NOT NULL,      -- identity-only, polymorphic (§5.5)
    proposed_payload  JSONB NOT NULL,
    confidence_score  NUMERIC(5, 4) NOT NULL,
    status            VARCHAR(32) NOT NULL DEFAULT 'PROPOSED',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_ai_actions_status
        CHECK (status IN ('PROPOSED', 'APPROVED', 'REJECTED', 'EXECUTED')),
    CONSTRAINT ck_ai_actions_confidence CHECK (confidence_score >= 0 AND confidence_score <= 1)
);

-- [S7.39]
CREATE TABLE IF NOT EXISTS app.ai_approval_gates (
    gate_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    action_id       UUID NOT NULL REFERENCES app.ai_actions(action_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    required_role   VARCHAR(64) NOT NULL,
    decided_by      UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    decision        VARCHAR(32) NOT NULL DEFAULT 'PENDING',
    decision_reason TEXT NULL,
    decided_at      TIMESTAMPTZ NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_ai_approval_decision CHECK (decision IN ('PENDING', 'APPROVED', 'REJECTED')),
    CONSTRAINT uq_ai_approval_gate_action UNIQUE (action_id, required_role),
    -- A decision must name a decider and a time; a pending gate must not.
    CONSTRAINT ck_ai_approval_decided
        CHECK ((decision = 'PENDING' AND decided_by IS NULL AND decided_at IS NULL)
            OR (decision <> 'PENDING' AND decided_by IS NOT NULL AND decided_at IS NOT NULL))
);
```

### 7.18 `app` — A-21 KnowledgeArticle (Step 7, `[S7.40]`–`[S7.41]`)

```sql
-- [S7.40]
CREATE TABLE IF NOT EXISTS app.knowledge_articles (
    knowledge_article_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    title                VARCHAR(255) NOT NULL,
    category             VARCHAR(64) NOT NULL,
    status               VARCHAR(32) NOT NULL DEFAULT 'DRAFT',
    version              INT NOT NULL DEFAULT 1,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by           UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by           UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at           TIMESTAMPTZ NULL,
    CONSTRAINT ck_knowledge_articles_status CHECK (status IN ('DRAFT', 'PUBLISHED', 'ARCHIVED'))
);

-- [S7.41]
CREATE TABLE IF NOT EXISTS app.knowledge_revisions (
    revision_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    knowledge_article_id UUID NOT NULL REFERENCES app.knowledge_articles(knowledge_article_id) ON DELETE CASCADE,
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    revision_number      INT NOT NULL,
    content_markdown     TEXT NOT NULL,
    embedding_vector     JSONB NULL,      -- no pgvector table in Package C (D13, §3.1)
    created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by           UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    CONSTRAINT uq_knowledge_revisions_number UNIQUE (knowledge_article_id, revision_number),
    CONSTRAINT ck_knowledge_revisions_number CHECK (revision_number > 0)
);
```

### 7.19 `app` — A-22 Metric, A-23 Notification (Step 7, `[S7.42]`–`[S7.43]`)

```sql
-- [S7.42] [C03-R1 DV-04] version ADDED; no deleted_at (§4.2).
CREATE TABLE IF NOT EXISTS app.metrics (
    metric_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    metric_code   VARCHAR(64) NOT NULL,
    period_start  DATE NOT NULL,
    period_end    DATE NOT NULL,
    metric_value  NUMERIC(15, 4) NOT NULL,
    dimensions    JSONB NOT NULL DEFAULT '{}'::jsonb,
    version       INT NOT NULL DEFAULT 1,
    calculated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_metrics_period CHECK (period_end >= period_start),
    CONSTRAINT uq_metrics_tenant_code_period UNIQUE (tenant_id, metric_code, period_start, period_end)
);

-- [S7.43] [C03-R1 DV-05] version ADDED; no deleted_at (§4.2).
CREATE TABLE IF NOT EXISTS app.notifications (
    notification_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    recipient_user_id UUID NOT NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    channel           VARCHAR(32) NOT NULL,
    title             VARCHAR(255) NOT NULL,
    body              TEXT NOT NULL,
    payload           JSONB NOT NULL DEFAULT '{}'::jsonb,
    delivery_status   VARCHAR(32) NOT NULL DEFAULT 'PENDING',
    sent_at           TIMESTAMPTZ NULL,
    read_at           TIMESTAMPTZ NULL,
    version           INT NOT NULL DEFAULT 1,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_notifications_channel CHECK (channel IN ('IN_APP', 'EMAIL', 'TELEGRAM', 'SMS')),
    CONSTRAINT ck_notifications_status
        CHECK (delivery_status IN ('PENDING', 'SENT', 'DELIVERED', 'READ', 'FAILED')),
    -- Timestamps must agree with the delivery state they describe.
    CONSTRAINT ck_notifications_sent CHECK (delivery_status = 'PENDING' OR sent_at IS NOT NULL),
    CONSTRAINT ck_notifications_read CHECK (read_at IS NULL OR delivery_status = 'READ')
);
```

### 7.20 `app` — A-24 Task (Step 7, `[S7.44]`–`[S7.46]`)

```sql
-- [S7.44]
CREATE TABLE IF NOT EXISTS app.tasks (
    task_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    title            VARCHAR(255) NOT NULL,
    description      TEXT NULL,
    status           VARCHAR(32) NOT NULL DEFAULT 'OPEN',
    priority         VARCHAR(16) NOT NULL DEFAULT 'MEDIUM',
    due_date         TIMESTAMPTZ NULL,
    assignee_user_id UUID NOT NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deal_id          UUID NULL REFERENCES app.deals(deal_id) ON DELETE RESTRICT,
    client_id        UUID NULL REFERENCES app.clients(client_id) ON DELETE RESTRICT,
    property_id      UUID NULL REFERENCES app.properties(property_id) ON DELETE RESTRICT,
    version          INT NOT NULL DEFAULT 1,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by       UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by       UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at       TIMESTAMPTZ NULL,
    CONSTRAINT ck_tasks_status CHECK (status IN ('OPEN', 'IN_PROGRESS', 'COMPLETED', 'CANCELLED')),
    CONSTRAINT ck_tasks_priority CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH', 'URGENT'))
);

-- [S7.45]
CREATE TABLE IF NOT EXISTS app.task_activities (
    activity_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id     UUID NOT NULL REFERENCES app.tasks(task_id) ON DELETE CASCADE,
    tenant_id   UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    action_type VARCHAR(64) NOT NULL,
    notes       TEXT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by  UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT
);

-- [S7.46]
CREATE TABLE IF NOT EXISTS app.task_reminders (
    reminder_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id       UUID NOT NULL REFERENCES app.tasks(task_id) ON DELETE CASCADE,
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    remind_at     TIMESTAMPTZ NOT NULL,
    is_dispatched BOOLEAN NOT NULL DEFAULT false,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
```

### 7.21 `app` — A-25 IntegrationAdapter, A-26 FeatureFlag (Step 7, `[S7.47]`–`[S7.48]`)

```sql
-- [S7.47]
CREATE TABLE IF NOT EXISTS app.integration_adapters (
    integration_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id              UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    provider               VARCHAR(64) NOT NULL,
    is_enabled             BOOLEAN NOT NULL DEFAULT false,
    credentials_encrypted  BYTEA NOT NULL,
    sync_frequency_minutes INT NOT NULL DEFAULT 60,
    last_synced_at         TIMESTAMPTZ NULL,
    version                INT NOT NULL DEFAULT 1,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by             UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by             UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at             TIMESTAMPTZ NULL,
    CONSTRAINT ck_integration_adapters_provider
        CHECK (provider IN ('ROSREESTR', 'CIAN', 'AVITO', 'DOMCLICK', 'SBER_API', 'FEDERAL_NOTARY')),
    CONSTRAINT uq_integration_adapters_provider UNIQUE (tenant_id, provider),
    CONSTRAINT ck_integration_sync_frequency CHECK (sync_frequency_minutes > 0)
);

-- [S7.48]
CREATE TABLE IF NOT EXISTS app.feature_flags (
    feature_flag_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    flag_key        VARCHAR(64) NOT NULL,
    is_enabled      BOOLEAN NOT NULL DEFAULT false,
    rules           JSONB NOT NULL DEFAULT '{}'::jsonb,
    version         INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by      UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by      UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT uq_feature_flags_key UNIQUE (tenant_id, flag_key)
);
```

### 7.22 Business-key indexes (Step 7, `[S7.50]`)

```sql
-- [S7.50] Business-key indexes ratified by C06 §3.1 (C06 owns coverage; kept because the
-- partial predicates depend on the deleted_at decisions in §4).
CREATE UNIQUE INDEX IF NOT EXISTS uq_properties_cadastral
    ON app.properties (cadastral_number)
    WHERE deleted_at IS NULL AND cadastral_number IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_organizations_inn
    ON app.organizations (inn)
    WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_deals_tenant_number
    ON app.deals (tenant_id, deal_number)
    WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_clients_tenant_snils
    ON app.clients (tenant_id, snils)
    WHERE deleted_at IS NULL AND snils IS NOT NULL;
```

### 7.23 `audit.audit_records` — A-27 AuditRecord (Step 8, `[S8.1]`–`[S8.2]`)

```sql
-- [S8.1] Partitioned parent (quarterly). PK must include the partition key.
-- No deleted_at, no version: append-only and tamper-proof (INV-070, §4.2).
CREATE TABLE IF NOT EXISTS audit.audit_records (
    audit_record_id UUID NOT NULL DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL,                 -- deliberately no FK (§5.5, C10 §14)
    actor_user_id   UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    action_type     VARCHAR(64) NOT NULL,
    entity_type     VARCHAR(64) NOT NULL,
    entity_id       UUID NOT NULL,                 -- identity-only, polymorphic (§5.5)
    old_values      JSONB NULL,
    new_values      JSONB NULL,
    ip_address      INET NULL,
    user_agent      TEXT NULL,
    recorded_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (recorded_at, audit_record_id),
    CONSTRAINT ck_audit_action_type
        CHECK (action_type IN ('LOGIN', 'RECORD_CREATED', 'RECORD_UPDATED', 'RECORD_DELETED',
                               'EXPORT', 'PERMISSION_CHANGE'))
) PARTITION BY RANGE (recorded_at);

-- [S8.2] Bootstrap-window partitions plus a DEFAULT safety net.
CREATE TABLE IF NOT EXISTS audit.audit_records_y2026q4 PARTITION OF audit.audit_records
    FOR VALUES FROM ('2026-10-01 00:00:00+00') TO ('2027-01-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS audit.audit_records_y2027q1 PARTITION OF audit.audit_records
    FOR VALUES FROM ('2027-01-01 00:00:00+00') TO ('2027-04-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS audit.audit_records_default PARTITION OF audit.audit_records DEFAULT;
```

**Documented PK exception.** OW-1's "<entity>_id" rule cannot hold for a `PARTITION BY RANGE` parent in
PostgreSQL 17: the partition key must participate in the primary key. `PRIMARY KEY (recorded_at,
audit_record_id)` is mandatory, not a style choice. `audit_record_id` remains the entity identifier used
by every consumer; the composite key is the physical consequence of partitioning.

### 7.24 Table count reconciliation

| Group | Tables | Running total |
|---|---|---|
| Identity plane (A-1): `public.users` + 4 children | 5 | 5 |
| Tenancy (A-3): `public.tenants`, `public.tenant_configurations` | 2 | 7 |
| `app` tables (A-2…A-26, including `chart_of_accounts`, `workspaces`, `business_ownership`) | 51 | 58 |
| `audit.audit_records` (A-27) | 1 | **59** |

Partitions (`audit_records_y2026q4`, `audit_records_y2027q1`, `audit_records_default`) are physical
children of one logical table and are not counted. `public.system_settings` (§2.6) and `outbox.*` are
not aggregate-owned and are not counted.

---

## 8. Conformance with C10

### 8.1 Authority split

| Question | Authority | Consequence |
|---|---|---|
| In what order are objects created? | **C10 §5** (steps 0–14), C10 §2 (dependency list) | §7 of this artifact is ordered to match C10's step sequence, so a reader can walk both documents in parallel. |
| Which aggregate owns a table? | **C03 §2** (this artifact) | C10 must not introduce a table without an owner recorded here. |
| What columns/constraints does a table have? | **C03 §7** for aggregate tables; C10 for bootstrap-owned objects (`public.system_settings`, `outbox.*`) | §8.2 lists every place the two currently disagree. |
| What is the RLS policy text? | **C04** §6/§7/§8 | C03 §6 states applicability only. |
| What is the index coverage? | **C06** | §7.22 reproduces the C10-ratified business-key indexes because their predicates depend on §4. |

### 8.2 Divergence register — a divergence between C03 and C10 is a defect

**Any difference between the DDL in §7 and the DDL for the same object in C10 is a defect**, not an
acceptable alternative rendering. Since C03 R1.3 is the later revision and is authoritative for the
aggregate mapping and column sets, the resolution is always to **amend C10**; it is never to relax C03.
The register below is exhaustive for objects that exist in both.

| ID | Object | C10 as written | C03 R1.3 (normative) | Why C03 differs | Action |
|---|---|---|---|---|---|
| DV-01 | `public.tenants` | no `deleted_at`; comment asserts the table "has no `deleted_at`" | `deleted_at TIMESTAMPTZ NULL` + `ck_tenants_deleted_implies_archived` | A-3 is one of the 21 soft-deletable aggregates (§4.2); the mandate enumerates it | amend C10 `[S5.1]` |
| DV-02 | `app.compliance_check_results` | has `deleted_at`, no `version` | no `deleted_at`, `version INT NOT NULL DEFAULT 1` | A-14 is in the 6 no-soft-delete aggregates, and is mutable (PC-PI-03) | amend C10 `[S7.28]` |
| DV-03 | `app.risk_scores` | has `deleted_at`, no `version` | no `deleted_at`, `version INT NOT NULL DEFAULT 1` | same as DV-02 (A-15) | amend C10 `[S7.29]` |
| DV-04 | `app.metrics` | no `version` | `version INT NOT NULL DEFAULT 1` | A-22 mutable root (PC-PI-03) | amend C10 `[S7.42]` |
| DV-05 | `app.notifications` | no `version` | `version INT NOT NULL DEFAULT 1` | A-23 mutable root; delivery state advances (PC-PI-03) | amend C10 `[S7.43]` |
| DV-06 | `app.extracted_data_records` | `document_id` and `document_version_id` → `ON DELETE CASCADE` | both `ON DELETE RESTRICT` | cross-aggregate edge, ADR-P0.6-B-007 (PC-PI-05); the cascade is also the subject of the C05 §3.4 / C07 §2 correction | amend C10 `[S7.22]`, C05 §3.4, C07 §2 |
| DV-07 | `app.workspaces`, `app.business_ownership` | absent | `[S7.51]`, `[S7.52]` | PC-PI-09: two of six mandated core concepts had no physical representation | add to C10 after `[S7.50]`; `app` table count 49 → 51 |
| DV-08a | `app.memberships.user_id` | `ON DELETE CASCADE` | `ON DELETE RESTRICT` | cross-aggregate A-2 → A-1; a user deletion must not erase membership/role history | amend C10 `[S7.03]` |
| DV-08b | `app.memberships.team_id` | `ON DELETE SET NULL` | `ON DELETE RESTRICT` | intra-aggregate sibling link (OW-4), not a composition; `SET NULL` silently falsifies the assignment | amend C10 `[S7.03]` |
| DV-09 | `fk_tenants_owner_user` | `ON DELETE SET NULL` | `ON DELETE RESTRICT` | cross-aggregate; nulling would be rejected by `ck_tenants_owner_required_for_independent` anyway (23514), so the dependency is made explicit | amend C10 `[S6.3]` |
| DV-10 | class: implicit `NO ACTION` | 130 of 166 `REFERENCES` clauses in C10 carry no `ON DELETE` (implicit `NO ACTION`) | every cross-aggregate FK states `RESTRICT` explicitly; every composition states `CASCADE`; two sibling links state `RESTRICT` | `NO ACTION` and `RESTRICT` differ in deferred-timing semantics and in what a reader can prove; the mandate requires the behaviour to be stated, not inferred | sweep C10 §12–§14 |
| DV-11 | class: state-completeness CHECK/UNIQUE constraints (`app.teams.status` + `ck_teams_status` + `uq_teams_org_name`, `ck_invitations_role`, `ck_deal_parties_one_identity`, `ck_documents_any_anchor`, `ck_doc_grants_subject`, `ck_extracted_review_complete`, `ck_financial_intents_approval`, `ck_ledger_no_self_reversal`, `ck_ai_approval_decided`, `ck_notifications_sent`, `ck_notifications_read`, `ck_tenants_deleted_implies_archived`) | absent | present | each closes a state that is otherwise reachable and forbidden (a deal party with no party, an approved intent with no approver, a decided gate with no decider, a team with no lifecycle state, an invitation with an arbitrary role) | add to C10 with each table (`[S5.1]`, `[S7.02]`, `[S7.04]`, `[S7.17]`, `[S7.19]`, `[S7.21]`, `[S7.22]`, `[S7.24]`, `[S7.25]`, `[S7.39]`, `[S7.43]`) |

DV-10 counts, for the record: of 166 `REFERENCES` clauses in C10's SQL blocks, 36 state an `ON DELETE`
(31 `CASCADE`, 3 `RESTRICT`, 2 `SET NULL`); 130 do not. After this revision, every FK in the package
states its behaviour, and no `SET NULL` remains.

### 8.3 What C03 deliberately does **not** duplicate

- C10's steps 0, 1, 2, 3, 4, 9, 10, 11, 12, 13 and 14 (database, roles, schemas, extensions, helper
  functions, outbox, triggers, RLS application, ownership convergence, seed, verification).
- C08's outbox DDL and C09's audit retention mechanics.
- C04's policy text (§6.4 records one expression divergence for C04's queue, not a C03 defect).

### 8.4 Artefacts that must follow this revision

| Artefact | Obligation |
|---|---|
| **C10** | Apply DV-01…DV-11 (§8.2). Until applied, C10 and C03 disagree and the disagreement is a defect. |
| **C05** | §3.4: change both Document→ExtractedData FKs to `RESTRICT`; §3.5: delete the "legs cascade" comment (PC-PI-07); §2 cascade matrix: add the sibling-link class (OW-4). |
| **C06** | Add index coverage for `app.workspaces` (3 partial uniques already published in §7.5) and `app.business_ownership` (the uniqueness in §7.6); confirm the `deleted_at` predicates in §7.22. |
| **C07** | §2 repeats the `CASCADE` for `document_id`/`document_version_id`; must be corrected to `RESTRICT` (PC-PI-05). |
| **C15 / C16** | Handoff checklist must state 59 tables / 51 `app` tables / 20 domains traced; C16 must not claim invariant coverage that this artifact does not provide (PC-PI-02 is C16's, not C03's). |
| **C04** | §6.1 restrictive expression (`tenant_id IS NOT NULL`) vs C10 §17.3 (`tenant_id = app.require_tenant_id()`): reconcile, C04 authoritative. |

### 8.5 Statement of conformance

1. **Order.** C10 is authoritative for execution order. §7 follows it. The two new tables are appended
   at `[S7.51]`/`[S7.52]`, after every object they reference, so §2's acyclicity claim in C10 is
   preserved without renumbering a single existing step.
2. **Mapping.** C03 is authoritative for aggregate → table. Each of the 59 tables has exactly one owner
   (§2.3); 51 of them are in schema `app` and are RLS-applicable by column presence (§6.1).
3. **Divergence.** Where C03 and C10 differ, the difference is enumerated (§8.2) and **is a defect in
   C10** to be corrected in C10's next revision. There is no "either is acceptable" reading.
4. **No verification claim.** Nothing in this artifact asserts that any of the above was executed,
   migrated, or tested. The DDL is published text for C10 to execute and for C12 to verify.

---

## R1 Changes

**Revision:** R1.3 — persistence completeness rewrite, 2026-11-22. Documentation only; no database was
created, migrated or queried in producing it.

| Finding | Severity | Resolution in this revision |
|---|---|---|
| **PC-PI-01** | High | §3 publishes a 20-row domain matrix (D1–D20) with aggregates, tables and explicit exclusions; 13 previously untraced domains (D1–D6, D11, D12, D14, D15, D17, D19, D20) now have a traceback. 20/20 traced, 7 exclusions justified (§3.2). |
| **PC-PI-03** | Medium | §4.1 VC-1 + §4.4: `version INT NOT NULL DEFAULT 1` added to A-14, A-15, A-22, A-23 in the DDL (`[S7.28]`, `[S7.29]`, `[S7.42]`, `[S7.43]`); absence on A-12/A-27 justified. |
| **PC-PI-04** | Medium | §4.1 SD-1/SD-2 state the rule; §4.2 enumerates 21 aggregates with `deleted_at` and 6 without; §4.3 reconciles to 26 of 59 tables, with the other 33 grouped by reason. No table's `deleted_at` is left implicit. |
| **PC-PI-05** | High | §5.2 + `[S7.22]` (DV-06): both Document→ExtractedData FKs are `ON DELETE RESTRICT`; the runtime consequence (`23503` on document delete) is documented as intended; C05 §3.4 and C07 §2 amendments are registered (§8.4). |
| **PC-PI-06** | Medium | §2: OW-1…OW-4 ownership rules, the 27-row aggregate→tables table, the 59-row table→owner index (exactly one owner each), the 13 cross-referenced tables with referencing aggregates/columns, and the 10 identity-only references that carry no FK (§5.5). |
| **PC-PI-07** | Low | §5.3 + `[S7.26]`: `posting_legs` keeps `RESTRICT`; the contradictory "legs cascade" comment is withdrawn and C05's comment correction is registered (§8.4). |
| **PC-PI-09** | High | §2.5 + `[S7.51]`/`[S7.52]`: `app.workspaces` (B03 §3.4, owner A-2, 3 cardinality indexes) and `app.business_ownership` (B03 §3.6, owner A-2, cross-aggregate identity-only with RESTRICT semantics) added. Aggregate count remains 27; the six concepts are stated as distinct and none is collapsed. |
| **PC-TH-04** | High | §7 publishes full `CREATE TABLE` DDL for all 27 aggregates and all 59 tables — column name, type, nullability, default, PK, FK, UNIQUE, CHECK, tenant key, `deleted_at`/`version` decision — including `public.tenants`, which had no DDL at all. |
| **PC-TH-05** | Medium | Same as PC-PI-04: the soft-deletable set is enumerated (21) rather than asserted ("25"), and C02 §4.1 is confirmed to match. |
| **PC-OS-09** | Medium | Same enumeration; plus §5.6 states the uniform tenant key (`tenant_id NOT NULL REFERENCES … RESTRICT`) and §4.3 groups the 33 non-soft-deletable tables, closing the "tenant scoping inconsistent" half of the finding for aggregate tables. |
| **DV-01…DV-11** | — | §8.2 divergence register: every C03↔C10 difference is itemised, justified and assigned to C10 (plus C05/C06/C07/C04) as a defect to correct. |

**Not resolved here, and deliberately out of scope:** PC-PI-02 (71-invariant enforcement matrix — C16/B05),
PC-PI-08 (lock-ordering guidance — C05 §4), and the C04/C10 restrictive-policy expression divergence
(recorded in §6.4, owned by C04).
