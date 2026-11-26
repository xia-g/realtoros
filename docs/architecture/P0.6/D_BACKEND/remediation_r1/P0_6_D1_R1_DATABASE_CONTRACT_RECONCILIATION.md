# P0.6-D1-R1 DATABASE CONTRACT RECONCILIATION
## Complete 27-Aggregate & 59-Table Machine-Checkable Mapping

**Role:** Hermes — Chief Architect / Backend Architecture Lead  
**Package:** `pkg-backend-002` (Backend Architecture P0.6-D)  
**Remediation Phase:** P0.6-D1-R1  
**Baseline Git Commit:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Target Specifications:** `C03_AGGREGATE_PERSISTENCE_MAPPING.md` §2.3, §4.4 & `C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md`  
**Findings Resolved:** `D1-CRIT-03`, `D1-HIGH-04`  
**Date:** 2026-11-22

---

## 1. Discrepancy Investigation & Corrections (D1-CRIT-03)

The independent review identified table and schema naming drift between early D02/D03 drafts and Package C C03. Every reported discrepancy has been forensically audited and reconciled to C03 §2.3:

1. **`app.users` vs `public.users`:**  
   - *Investigation:* User identity belongs to the global identity plane, which is shared across all tenants and workspaces.  
   - *Correction:* All user authentication and session tables reside in the `public` schema (`public.users`, `public.user_credentials`, `public.user_sessions`, `public.user_mfa_devices`, `public.user_recovery_tokens`).
2. **`app.tenants` vs `public.tenants`:**  
   - *Investigation:* The tenancy catalog defines tenant boundaries and must be queryable during session resolution prior to tenant-specific RLS activation.  
   - *Correction:* `public.tenants` and `public.tenant_configurations` reside in `public`.
3. **`app.deal_milestones` vs `app.deal_workflow_instances`:**  
   - *Investigation:* In C03 §2.3 row 27, the 1:1 state holder entity for Deal workflow progression is canonically named `app.deal_workflow_instances`.  
   - *Correction:* Table reference updated to `app.deal_workflow_instances`.
4. **`app.client_profiles` vs `app.client_preferences`:**  
   - *Investigation:* Client preferences are mapped to `app.client_preferences` (C03 §2.3 row 16).  
   - *Correction:* Table reference updated to `app.client_preferences`.
5. **`app.deal_participants` vs `app.deal_parties`:**  
   - *Investigation:* Transaction participants are mapped to `app.deal_parties` (C03 §2.3 row 26).  
   - *Correction:* Table reference updated to `app.deal_parties`.
6. **Role Definitions & Assignments:**  
   - *Investigation:* Roles are represented through `app.memberships` (with role attributes) and `app.delegations` (C03 §2.3 rows 8 and 10), avoiding premature standalone role tables.  
   - *Correction:* Standalone role table references removed.

---

## 2. Complete Machine-Checkable 59-Table Ownership Index (1:1 with C03 §2.3)

Every table below appears exactly once as aggregate-owned, totaling **59 aggregate-owned tables** across **27 aggregates**, plus 8 infrastructure tables:

| # | Authoritative Table Name | Schema | Owning Aggregate Root | Role in Aggregate | Optimistic Concurrency | Soft Delete Support | Foreign Key Semantics |
|---|---|---|---|---|---|---|---|
| 1 | `public.users` | `public` | A-1 User | Root | `version: int` | `deleted_at` | Identity plane; no inbound CASCADE FKs |
| 2 | `public.user_credentials` | `public` | A-1 User | Child (Composition) | Inherits root | Inherits root | `ON DELETE CASCADE` from `public.users` |
| 3 | `public.user_sessions` | `public` | A-1 User | Child (Composition) | Inherits root | Inherits root | `ON DELETE CASCADE` from `public.users` |
| 4 | `public.user_mfa_devices` | `public` | A-1 User | Child (Composition) | Inherits root | Inherits root | `ON DELETE CASCADE` from `public.users` |
| 5 | `public.user_recovery_tokens` | `public` | A-1 User | Child (Composition) | Inherits root | Inherits root | `ON DELETE CASCADE` from `public.users` |
| 6 | `app.organizations` | `app` | A-2 Organization | Root | `version: int` | `deleted_at` | Tenant-scoped root; cross-aggregate FK RESTRICT |
| 7 | `app.teams` | `app` | A-2 Organization | Child (Lifecycle) | Inherits root | `deleted_at` | `ON DELETE CASCADE` from `app.organizations` |
| 8 | `app.memberships` | `app` | A-2 Organization | Child (Lifecycle) | Inherits root | `deleted_at` | `ON DELETE CASCADE` from `app.organizations` |
| 9 | `app.invitations` | `app` | A-2 Organization | Child (Lifecycle) | Inherits root | `deleted_at` | `ON DELETE CASCADE` from `app.organizations` |
| 10 | `app.delegations` | `app` | A-2 Organization | Child | Inherits root | `deleted_at` | `ON DELETE CASCADE` from `app.organizations` |
| 11 | `app.workspaces` | `app` | A-2 Organization | Entity (B03 §3.4) | Inherits root | `deleted_at` | `ON DELETE CASCADE` from `app.organizations` |
| 12 | `app.business_ownership` | `app` | A-2 Organization | Entity (B03 §3.6) | Inherits root | `deleted_at` | Identity-only relation |
| 13 | `public.tenants` | `public` | A-3 Tenant | Root | `version: int` | `deleted_at` | Global tenancy catalog; cross-aggregate FK RESTRICT |
| 14 | `public.tenant_configurations`| `public` | A-3 Tenant | Child (1:1) | Inherits root | Inherits root | `ON DELETE CASCADE` from `public.tenants` |
| 15 | `app.clients` | `app` | A-4 Client | Root | `version: int` | `deleted_at` | CRM client root; FK RESTRICT |
| 16 | `app.client_preferences` | `app` | A-4 Client | Child (1:1) | Inherits root | Inherits root | `ON DELETE CASCADE` from `app.clients` |
| 17 | `app.client_qualification_history`| `app`| A-4 Client | Child (Append-only) | Inherits root | None | `ON DELETE CASCADE` from `app.clients` |
| 18 | `app.counterparties` | `app` | A-5 Counterparty | Root | `version: int` | `deleted_at` | Counterparty catalog; FK RESTRICT |
| 19 | `app.relationships` | `app` | A-6 Relationship | Root | `version: int` | `deleted_at` | Relationship root; FK RESTRICT |
| 20 | `app.interactions` | `app` | A-6 Relationship | Child (Append-only) | Inherits root | None | `ON DELETE CASCADE` from `app.relationships` |
| 21 | `app.properties` | `app` | A-7 Property | Root | `version: int` | `deleted_at` | Real estate asset root; partial unique cadastral |
| 22 | `app.listings` | `app` | A-7 Property | Child (Lifecycle) | Inherits root | `deleted_at` | `ON DELETE CASCADE` from `app.properties` |
| 23 | `app.cadastral_references` | `app` | A-7 Property | Child (Append-only) | Inherits root | None | `ON DELETE CASCADE` from `app.properties` |
| 24 | `app.property_rights` | `app` | A-7 Property | Child (Composition) | Inherits root | `deleted_at` | `ON DELETE CASCADE` from `app.properties` |
| 25 | `app.deals` | `app` | A-8 Deal | Root | `version: int` | `deleted_at` | Deal root; cross-aggregate FK RESTRICT |
| 26 | `app.deal_parties` | `app` | A-8 Deal | Child (Composition) | Inherits root | `deleted_at` | `ON DELETE CASCADE` from `app.deals` |
| 27 | `app.deal_workflow_instances`| `app`| A-8 Deal | Child (1:1 State) | Inherits root | None | `ON DELETE CASCADE` from `app.deals` |
| 28 | `app.documents` | `app` | A-9 Document | Root | `version: int` | `deleted_at` | Document metadata root; FK RESTRICT |
| 29 | `app.document_versions` | `app` | A-9 Document | Child (Immutable) | Inherits root | None | `ON DELETE CASCADE` from `app.documents` |
| 30 | `app.document_access_grants` | `app` | A-9 Document | Child (Composition) | Inherits root | `deleted_at` | `ON DELETE CASCADE` from `app.documents` |
| 31 | `app.extracted_data_records` | `app` | A-10 ExtractedData | Root | `version: int` | `deleted_at` | OCR extraction root; FK RESTRICT |
| 32 | `app.extracted_field_items` | `app` | A-10 ExtractedData | Child (Composition) | Inherits root | None | `ON DELETE CASCADE` from `app.extracted_data_records` |
| 33 | `app.financial_intents` | `app` | A-11 FinancialIntent| Root | `version: int` | `deleted_at` | Financial obligation root; FK RESTRICT |
| 34 | `app.ledger_entries` | `app` | A-12 LedgerEntry | Root (Immutable) | **None** (Immutable) | None | Append-only double-entry ledger |
| 35 | `app.posting_legs` | `app` | A-12 LedgerEntry | Child (Immutable) | **None** (Immutable) | None | `ON DELETE RESTRICT` (balanced lines) |
| 36 | `app.chart_of_accounts` | `app` | A-12 LedgerEntry | Reference Data | **`version: int` (VC-1)**| `deleted_at` | Reference accounts; FK RESTRICT |
| 37 | `app.tax_regimes` | `app` | A-13 TaxRegime | Root | `version: int` | `deleted_at` | Regulatory tax brackets; L-001..L-007 gated |
| 38 | `app.compliance_check_results`| `app`| A-14 ComplianceCheck| Root (Append-only) | `version: int` | None | Compliance screening results; L-001..L-007 gated |
| 39 | `app.risk_scores` | `app` | A-15 RiskScore | Root (Append-only) | `version: int` | None | Transaction risk scores; L-001..L-007 gated |
| 40 | `app.process_definitions` | `app` | A-16 ProcessDef | Root | `version: int` | `deleted_at` | Process definition root; FK RESTRICT |
| 41 | `app.stage_definitions` | `app` | A-16 ProcessDef | Child (Composition) | Inherits root | `deleted_at` | `ON DELETE CASCADE` from `app.process_definitions` |
| 42 | `app.sla_definitions` | `app` | A-16 ProcessDef | Child (1:1) | Inherits root | `deleted_at` | `ON DELETE CASCADE` from `app.stage_definitions` |
| 43 | `app.workflow_templates` | `app` | A-17 WorkflowTemplate| Root | `version: int` | `deleted_at` | Workflow template catalog; FK RESTRICT |
| 44 | `app.automation_rules` | `app` | A-18 AutomationRule | Root | `version: int` | `deleted_at` | Automation rule root; FK RESTRICT |
| 45 | `app.automation_execution_logs`| `app`| A-18 AutomationRule | Child (Append-only) | Inherits root | None | `ON DELETE CASCADE` from `app.automation_rules` |
| 46 | `app.ai_agents` | `app` | A-19 AIAgent | Root | `version: int` | `deleted_at` | AI agent runtime identity; FK RESTRICT |
| 47 | `app.ai_actions` | `app` | A-19 AIAgent | Child (Proposal Log) | Inherits root | None | `ON DELETE CASCADE` from `app.ai_agents` |
| 48 | `app.ai_approval_gates` | `app` | A-19 AIAgent | Child (Composition) | Inherits root | `deleted_at` | `ON DELETE CASCADE` from `app.ai_agents` |
| 49 | `app.ai_policies` | `app` | A-20 AIPolicy | Root | `version: int` | `deleted_at` | Tenant AI autonomy policy; FK RESTRICT |
| 50 | `app.knowledge_articles` | `app` | A-21 KnowledgeArt | Root | `version: int` | `deleted_at` | Knowledge base article root; FK RESTRICT |
| 51 | `app.knowledge_revisions` | `app` | A-21 KnowledgeArt | Child (Immutable) | Inherits root | None | `ON DELETE CASCADE` from `app.knowledge_articles` |
| 52 | `app.metrics` | `app` | A-22 Metric | Root | `version: int` | `deleted_at` | Operational metrics root; FK RESTRICT |
| 53 | `app.notifications` | `app` | A-23 Notification | Root | `version: int` | `deleted_at` | User notification root; FK RESTRICT |
| 54 | `app.tasks` | `app` | A-24 Task | Root | `version: int` | `deleted_at` | User task root; FK RESTRICT |
| 55 | `app.task_activities` | `app` | A-24 Task | Child (Append-only) | Inherits root | None | `ON DELETE CASCADE` from `app.tasks` |
| 56 | `app.task_reminders` | `app` | A-24 Task | Child (Composition) | Inherits root | `deleted_at` | `ON DELETE CASCADE` from `app.tasks` |
| 57 | `app.integration_adapters` | `app` | A-25 Integration | Root | `version: int` | `deleted_at` | External gateway adapter catalog; FK RESTRICT |
| 58 | `app.feature_flags` | `app` | A-26 FeatureFlag | Root | `version: int` | `deleted_at` | Tenant feature toggle root; FK RESTRICT |
| 59 | `audit.audit_records` | `audit` | A-27 AuditRecord | Root (Partitioned) | **None** (Immutable) | **None** (Append-only) | Range-partitioned quarterly; 4-layer immutability |

---

## 3. Concurrency Contract Reconciliation (D1-HIGH-04 / VC-1)

Per Package C `C03 §4.4 (VC-1)`:
- Optimistic locking (`version int NOT NULL DEFAULT 1`) is mandatory on **exactly 26 tables**:
  - The root tables of aggregates A-1 through A-11, A-13 through A-26 (25 tables).
  - Plus reference data table `app.chart_of_accounts` (1 table).
- Explicitly absent on immutable ledger and audit tables:
  - `app.ledger_entries` (immutable transaction header).
  - `app.posting_legs` (immutable posting legs).
  - `audit.audit_records` (immutable append-only audit trail).
- All repository protocols in `D03` enforce this exact contract.
