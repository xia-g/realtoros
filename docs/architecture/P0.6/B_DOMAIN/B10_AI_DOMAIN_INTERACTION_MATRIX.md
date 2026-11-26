# B10 — AI Domain Interaction Matrix

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B10  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

For every domain, specify:

- AI-readable data
- AI-proposable actions
- AI-executable actions
- Human-only actions
- Approval gates
- Permission checks
- Audit requirements
- Reversal or compensation strategy
- Data disclosure constraints

Preserves Package A L0–L5 autonomy model and G1–G5 human approval gates (A07, ADR-P0.6-A-003, ADR-P0.6-A-008).

**Rule:** No AI execution may bypass domain invariants or authorization policies. AI must not receive implicit domain authority merely because it can execute a technical operation.

---

## 2. Autonomy Level Reference (L0–L5)

| Level | Name | Definition |
|-------|------|------------|
| L0 | Human only | Human performs action; AI may observe/log |
| L1 | AI recommendation | AI proposes; human decides and executes |
| L2 | AI preparation | AI prepares draft/artifact; human reviews and approves execution |
| L3 | AI execution with prior authorization | AI executes within a specific, pre-authorized action and scope |
| L4 | AI autonomous execution within granted policy | AI executes autonomously within org-granted policy (low-risk, repeatable); auditable, revocable |
| L5 | Human-only decision | AI may not act; exclusively human (legal judgments, financial commitments, externally consequential acts) |

**L5 prohibited actions (AI never):** money movement, legal judgments, regulatory filings, notarization, externally consequential acts.

---

## 3. AI Domain Interaction Matrix

### D1 — Identity, Accounts & Access

| Aspect | Specification |
|--------|--------------|
| AI-readable data | User profile (read-only, own tenant), authentication status |
| AI-proposable actions | Profile update suggestions, MFA enrollment recommendations |
| AI-executable actions | None (L0 human-only for authentication/account management) |
| Human-only actions | Registration, login, password reset, MFA setup, account deactivation |
| Approval gates | G1: account deactivation requires admin approval |
| Permission checks | User must own profile; admin for deactivation |
| Audit requirements | All auth events audited (login, MFA, deactivation) |
| Reversal/compensation | Account reactivation, credential reset |
| Data disclosure constraints | Credentials and password hashes never disclosed to AI |
| Autonomy level | L0 (human-only) |

### D2 — Organizations, Agencies & Teams

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Organization structure, team composition, membership lists (own tenant) |
| AI-proposable actions | Team structure suggestions, role assignment recommendations |
| AI-executable actions | None (L0 human-only for org/team/membership management) |
| Human-only actions | Organization creation, team creation, invitation, role assignment |
| Approval gates | G1: org creation, membership changes, delegation |
| Permission checks | Org admin for org/team actions; user for own membership |
| Audit requirements | All org/team/membership changes audited |
| Reversal/compensation | Membership removal, team deletion, delegation revocation |
| Data disclosure constraints | Org billing/tax data restricted to org admin |
| Autonomy level | L0 (human-only) |

### D3 — CRM & Relationship Management

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Relationships, interactions, relationship stages (own tenant) |
| AI-proposable actions | Next-best-action suggestions, relationship stage change recommendations |
| AI-executable actions | Interaction logging within policy (L3/L4) |
| Human-only actions | Relationship ownership transfer, relationship creation |
| Approval gates | G1: relationship ownership transfer |
| Permission checks | Relationship owner for modifications; org admin for transfer |
| Audit requirements | All interactions and stage changes audited |
| Reversal/compensation | Relationship end, interaction correction |
| Data disclosure constraints | Client contact details scoped to owning org |
| Autonomy level | L1 (recommendation) for stage changes; L3/L4 for interaction logging within policy |

### D4 — Clients & Counterparties

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Client/counterparty records, qualification status, preferences (own tenant) |
| AI-proposable actions | Qualification recommendations, party-role assignment suggestions |
| AI-executable actions | None (client onboarding is regulatory — L2 max with human approval) |
| Human-only actions | Client onboarding, qualification/re-qualification, KYC approval |
| Approval gates | G1: client qualification requires agent/manager; KYC requires compliance officer |
| Permission checks | Client owner for modifications; compliance officer for KYC |
| Audit requirements | All client changes and qualification decisions audited |
| Reversal/compensation | Client disqualification, record correction |
| Data disclosure constraints | Personal data (152-ФЗ) scoped to owning org; AI access limited to non-sensitive fields |
| Autonomy level | L1 (recommendation) for qualification; L2 (preparation) for data enrichment; human approves |

### D5 — Property & Listing Management

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Property records, cadastral data, listings, matching criteria (own tenant) |
| AI-proposable actions | Property matching recommendations, listing price suggestions, property status change suggestions |
| AI-executable actions | Property field extraction from documents (L2 preparation; human reviews) |
| Human-only actions | Listing publication, cadastral data entry, property status changes |
| Approval gates | G1: listing publication requires agent approval; cadastral verification |
| Permission checks | Property owner for modifications; org admin for publication |
| Audit requirements | All property/listing changes audited |
| Reversal/compensation | Listing unpublish, property status revert |
| Data disclosure constraints | Cadastral data scoped to owning org; property owner details restricted |
| Autonomy level | L1 (recommendation) for matching/pricing; L2 (preparation) for field extraction; human approves listing |

### D6 — Deal & Transaction Management

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Deals, deal stages, parties, transaction state (own tenant) |
| AI-proposable actions | Deal stage advancement suggestions, party assignment recommendations, deal completion readiness |
| AI-executable actions | Deal workflow instantiation within policy (L3/L4) |
| Human-only actions | Deal creation, deal completion, stage advancement (certain stages), party assignment |
| Approval gates | G1: deal creation and stage advancement; G5: deal completion (money movement) |
| Permission checks | Deal owner/responsible agent; compliance officer for compliance gates |
| Audit requirements | All deal changes and stage transitions audited |
| Reversal/compensation | Deal cancellation, deal reopen (with manager approval) |
| Data disclosure constraints | Deal parties scoped to tenant; financial deal data restricted |
| Autonomy level | L1 (recommendation) for stage/party; L3/L4 for workflow instantiation; L5 human-only for completion |

### D7 — Document Management

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Documents, versions, lifecycle states, access grants (own tenant) |
| AI-proposable actions | Document classification suggestions, lifecycle transition suggestions, routing suggestions |
| AI-executable actions | Document storage operations within policy (L3/L4) |
| Human-only actions | Document validation, acceptance, routing to deal |
| Approval gates | G2: document validation/acceptance requires human reviewer; G1: routing to deal |
| Permission checks | Document owner for modifications; reviewer for validation |
| Audit requirements | All document lifecycle transitions audited |
| Reversal/compensation | Document version rollback, access revocation |
| Data disclosure constraints | Document content scoped to tenant; sensitive docs restricted by role |
| Autonomy level | L1 (recommendation) for classification/routing; L2 (preparation) for validation draft; L3/L4 for storage ops; human approves validation/acceptance |

### D8 — Document Intelligence & OCR

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Document content (for processing), OCR results, extracted fields (own tenant) |
| AI-proposable actions | Document type classification, field extraction, ДКП→contract normalization |
| AI-executable actions | OCR text extraction, classification, field extraction (L2 preparation; human reviews) |
| Human-only actions | Consequential extraction approval, ДКП normalization legal review |
| Approval gates | G2: extraction approval requires human reviewer; L-004: ДКП normalization legal review |
| Permission checks | Document owner for processing; reviewer for approval |
| Audit requirements | All OCR/extraction actions audited with confidence scores |
| Reversal/compensation | Extraction rejection, re-processing |
| Data disclosure constraints | Document content scoped to tenant; PII in documents restricted per 152-ФЗ |
| Autonomy level | L2 (preparation) — AI extracts/classifies; human reviewer approves before trust |

### D9 — Financial Accounting

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Chart of accounts, financial intents, ledger entries (read-only), financial statements (own tenant) |
| AI-proposable actions | Financial intent preparation, posting rule suggestions, reconciliation matching suggestions |
| AI-executable actions | None (posting is automated only after human approval; money movement is L5 prohibited) |
| Human-only actions | Financial intent approval, posting rule configuration, money movement decisions |
| Approval gates | G3: financial intent approval before posting; G5: money movement (AI prohibited) |
| Permission checks | Accountant for financial intent; org admin for posting rules |
| Audit requirements | All financial intent and ledger entry actions audited |
| Reversal/compensation | Ledger entry reversal via correcting entry |
| Data disclosure constraints | Financial data tenant-scoped; bank details restricted |
| Autonomy level | L2 (preparation) for intent drafting; human approves before posting; L5 prohibited for money movement |

### D10 — Russian Tax and Regulatory Support

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Tax regimes, regulatory requirements, compliance check results (own tenant) |
| AI-proposable actions | Tax regime suggestions, regulatory requirement tracking, compliance check recommendations |
| AI-executable actions | None (regulatory filings are L5 human-only; legal conclusions require specialist) |
| Human-only actions | Regulatory report submission, legal determinations, tax regime activation |
| Approval gates | G5: regulatory filing submission (AI prohibited); compliance officer review |
| Permission checks | Compliance officer for regulatory actions; org admin for tax regime |
| Audit requirements | All compliance checks and regulatory reports audited |
| Reversal/compensation | Compliance result correction, report amendment |
| Data disclosure constraints | Regulatory data scoped to tenant; legal assumptions L-001–L-007 pending validation |
| Autonomy level | L1 (recommendation) for compliance flags; L5 prohibited for filings/legal determinations |

### D11 — Business Process Management

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Process definitions, workflow templates, stage definitions, SLA definitions (own tenant) |
| AI-proposable actions | Process template suggestions, stage optimization recommendations |
| AI-executable actions | None (process definition is business consequential — L0 human-only) |
| Human-only actions | Process definition creation/activation, SLA definition |
| Approval gates | G1: process definition activation/deactivation |
| Permission checks | Process owner/manager for definitions |
| Audit requirements | All process definition changes audited |
| Reversal/compensation | Template deactivation, process versioning |
| Data disclosure constraints | Process definitions scoped to tenant |
| Autonomy level | L0 (human-only) for process definitions; L1 (recommendation) for optimization |

### D12 — Workflow Automation

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Automation rules, trigger conditions, feature flags, execution history (own tenant) |
| AI-proposable actions | Automation rule suggestions, trigger optimization recommendations |
| AI-executable actions | Rule-based task creation, escalation, reminder sending (L3/L4 within policy) |
| Human-only actions | Automation rule creation/editing, feature flag changes |
| Approval gates | G1: automation rule creation/editing; feature flag changes |
| Permission checks | Process owner for rules; org admin for feature flags |
| Audit requirements | All automation rule executions audited |
| Reversal/compensation | Task cancellation, escalation de-escalation |
| Data disclosure constraints | Automation rules scoped to tenant |
| Autonomy level | L3 (prior authorization) for rule-based actions; L4 within granted automation policy |

### D13 — AI Agents and AI Operations

| Aspect | Specification |
|--------|--------------|
| AI-readable data | AI agent definitions, AI policies, approval gates, audit records (own tenant) |
| AI-proposable actions | AI action proposals, autonomy level adjustments, policy updates |
| AI-executable actions | AI actions within autonomy level and policy (L0–L4 per agent config) |
| Human-only actions | AI policy changes, L5 prohibited actions, AI action approval (consequential) |
| Approval gates | G1–G5: AI action approval per autonomy level; L5 prohibited |
| Permission checks | AI policy grants action permissions; org admin sets policy |
| Audit requirements | ALL AI actions audited with agent, input, output, confidence, approver |
| Reversal/compensation | AI action reversal, compensation via correction action |
| Data disclosure constraints | AI context scoped to tenant; no cross-tenant AI data |
| Autonomy level | L0–L4 per agent configuration; L5 never for AI |

### D14 — Knowledge Management

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Knowledge articles, graph edges, retrieval results (own tenant) |
| AI-proposable actions | Knowledge article suggestions, graph edge recommendations |
| AI-executable actions | Knowledge retrieval for grounding (L1 read-only); knowledge sync from documents (L3/L4) |
| Human-only actions | Knowledge publication to org-wide base, knowledge editing |
| Approval gates | G1: knowledge publication requires knowledge manager approval |
| Permission checks | Knowledge manager for publication; user for own contributions |
| Audit requirements | All knowledge changes and retrievals audited |
| Reversal/compensation | Knowledge article archival, graph edge removal |
| Data disclosure constraints | Knowledge scoped to tenant; no cross-tenant knowledge |
| Autonomy level | L1 (read-only grounding) for AI retrieval; L3/L4 for document-to-knowledge sync; human approves publication |

### D15 — Analytics and Reporting

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Metrics, dashboards, reports (own tenant) |
| AI-proposable actions | Metric suggestions, report format recommendations, anomaly detection |
| AI-executable actions | Metric computation within policy (L3/L4) |
| Human-only actions | Report export to external parties, dashboard publication |
| Approval gates | G1: report export requires human approval |
| Permission checks | Org admin for report export; viewer for own dashboard |
| Audit requirements | All report generation and exports audited |
| Reversal/compensation | Report regeneration, dashboard reset |
| Data disclosure constraints | Analytics scoped to tenant; exports audited |
| Autonomy level | L1 (recommendation) for metrics; L3/L4 for computation; human approves export |

### D16 — Risk Detection and Compliance

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Risk scores, compliance results, deal data for risk assessment (own tenant) |
| AI-proposable actions | Risk score suggestions, compliance check recommendations, deal completeness flags |
| AI-executable actions | Risk scoring computation (L2 preparation; compliance officer reviews) |
| Human-only actions | Compliance clearance for deal completion, regulatory determinations |
| Approval gates | G4: compliance clearance requires compliance officer; G5: legal determinations |
| Permission checks | Compliance officer for compliance actions; agent for risk viewing |
| Audit requirements | All risk scores and compliance results audited |
| Reversal/compensation | Risk score recalculation, compliance result appeal |
| Data disclosure constraints | Risk data scoped to tenant; legal assumptions L-001–L-007 pending validation |
| Autonomy level | L2 (preparation) for risk scoring; human officer reviews; L5 prohibited for legal/regulatory determinations |

### D17 — Communications and Notifications

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Notifications, message threads, delivery status, preferences (own tenant) |
| AI-proposable actions | Notification content drafting, message thread summaries |
| AI-executable actions | Notification drafting within policy (L1); notification delivery within automation policy (L3/L4) |
| Human-only actions | Sending notifications (user sends), bulk org-wide notifications |
| Approval gates | G1: bulk org-wide notifications require org admin approval |
| Permission checks | Recipient for own notifications; sender for own messages; org admin for bulk |
| Audit requirements | All notification creation and delivery audited |
| Reversal/compensation | Notification recall (if supported), delivery retry |
| Data disclosure constraints | Notifications scoped to recipient tenant |
| Autonomy level | L1 (drafting; user sends); L3/L4 (delivery within policy) |

### D18 — Tasks, Activities and Calendar

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Tasks, activities, calendar entries, reminders (own tenant) |
| AI-proposable actions | Task creation suggestions, task assignment recommendations, reminder suggestions |
| AI-executable actions | Task creation within automation policy (L3/L4), reminder creation |
| Human-only actions | Task reassignment to another user, task escalation decisions |
| Approval gates | G1: task reassignment requires assigner authorization |
| Permission checks | Task assignee for own tasks; manager for team tasks |
| Audit requirements | All task lifecycle changes audited |
| Reversal/compensation | Task cancellation, task reopen |
| Data disclosure constraints | Tasks scoped to tenant/organization/team |
| Autonomy level | L3/L4 (task creation within automation policy); L1 for assignment recommendations |

### D19 — External Integrations

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Integration adapter configurations, sync status (read-only, own tenant) |
| AI-proposable actions | Integration sync suggestions, adapter configuration recommendations |
| AI-executable actions | None (external system interaction is L5 — externally consequential) |
| Human-only actions | Integration onboarding, credential management, external action execution |
| Approval gates | G1: integration onboarding requires org admin; G5: external consequential acts |
| Permission checks | Org admin for integration config; user for own connected accounts |
| Audit requirements | All integration actions and credential changes audited |
| Reversal/compensation | Integration deactivation, credential rotation |
| Data disclosure constraints | External credentials never disclosed to AI; integration data scoped to tenant |
| Autonomy level | L0 (human-only) for external interaction; L1 (recommendation) for config |

### D20 — Platform Administration and Governance

| Aspect | Specification |
|--------|--------------|
| AI-readable data | Tenant list (read-only), audit trails (read-only), feature flags (read-only) |
| AI-proposable actions | Tenant health suggestions, feature flag recommendations |
| AI-executable actions | None (admin actions are L0 human-only) |
| Human-only actions | Tenant onboarding/suspension, feature flag changes, audit oversight |
| Approval gates | G1: tenant onboarding requires platform admin; feature flag changes require org admin |
| Permission checks | Platform admin for tenant actions; org admin for org settings |
| Audit requirements | All admin actions audited (cross-tenant admin access audited) |
| Reversal/compensation | Tenant reactivation, feature flag rollback |
| Data disclosure constraints | Cross-tenant admin access audited; tenant data scoped |
| Autonomy level | L0 (human-only) for admin; L1 (recommendation) for health/flags |

---

## 4. AI Permission and Approval Gate Summary

| Gate | Domains | Human Approver Role |
|------|---------|---------------------|
| G1 | D1, D2, D4, D5, D6, D11, D12, D15, D17, D18, D19, D20 | Admin / manager / process owner |
| G2 | D7, D8 | Reviewer / compliance officer |
| G3 | D9 | Accountant / manager |
| G4 | D10, D16 | Compliance officer |
| G5 | D6, D9, D10, D13, D16, D19 | Human exclusively (AI prohibited) |

**Rule:** AI cannot self-approve. Every gate requires a recorded human approver with the appropriate role.

---

## 5. Reversal and Compensation Strategy

| Domain | Reversal Mechanism |
|--------|-------------------|
| D1 Identity | Account reactivation, credential reset |
| D2 Organization | Membership removal, team deletion, delegation revocation |
| D3 CRM | Relationship end, interaction correction |
| D4 Clients | Client disqualification, record correction |
| D5 Property | Listing unpublish, property status revert |
| D6 Deal | Deal cancellation, deal reopen (manager approval) |
| D7 Document | Version rollback, access revocation |
| D8 OCR/Intel | Extraction rejection, re-processing |
| D9 Accounting | Ledger entry reversal via correcting entry |
| D10 Tax/Reg | Compliance result correction, report amendment |
| D11 BPM | Template deactivation, process versioning |
| D12 Automation | Task cancellation, escalation de-escalation |
| D13 AI | AI action reversal, compensation via correction action |
| D14 Knowledge | Article archival, graph edge removal |
| D15 Analytics | Report regeneration, dashboard reset |
| D16 Risk | Risk score recalculation, compliance result appeal |
| D17 Notifications | Notification recall, delivery retry |
| D18 Tasks | Task cancellation, task reopen |
| D19 Integrations | Integration deactivation, credential rotation |
| D20 Admin | Tenant reactivation, feature flag rollback |

**Rule:** Every AI action must have a defined reversal or compensation strategy before it can be approved for execution.

---

## 6. Data Disclosure Constraints

| Data Type | Disclosure Constraint |
|-----------|----------------------|
| Credentials/password hashes | Never disclosed to AI (D1) |
| Personal data (152-ФЗ) | Scoped to owning org; AI access limited to non-sensitive fields (D4) |
| Cadastral data | Scoped to owning org (D5) |
| Financial data | Tenant-scoped; bank details restricted (D9) |
| External credentials | Never disclosed to AI (D19) |
| Legal assumptions L-001–L-007 | Pending specialist validation; not treated as legal conclusions (D10/D16) |
| Cross-tenant data | Never disclosed across tenants (all domains) |
| Audit records | Immutable; access scoped per role (D20/S5) |

---

## 7. Principles Addressed

RP-001 (Unified Platform), RP-003 (Unified Data Model), RP-007 (Document Management and Intelligence), RP-008 (Financial Accounting), RP-009 (Russian Legal and Regulatory Alignment), RP-010 (Unified Knowledge Base), RP-011 (Intelligent Analysis and Risk Detection), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control and Accountability), RP-017 (Security and Tenant Isolation).
