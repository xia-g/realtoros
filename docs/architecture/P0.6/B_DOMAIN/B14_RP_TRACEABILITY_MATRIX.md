# B14 — RP Traceability Matrix

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B14  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Produce complete mappings between RP-001–RP-018 and Package B domains, aggregates, capabilities, invariants, journeys, events, shared services, API responsibilities, AI autonomy, and security boundaries.

Many-to-many mappings are used where appropriate.

**Rule:** Do not claim IMPLEMENTED or VERIFIED for architecture-only definitions. This matrix maps design intent, not implementation status.

---

## 2. RP → Domain Mapping

| RP | Principle | Domains Covered | Aggregates | Primary Package B Artifact |
|----|-----------|-----------------|------------|---------------------------|
| RP-001 | Unified Platform | D1–D20 (all), S1–S12 | All | B00, B01, B02, B13 |
| RP-002 | Multi-level Market Audience | D1, D2, D4, D6, D15, D17, D20 | A-1, A-2, A-4, A-8 | B01, B09 |
| RP-003 | Unified Data Model | D1–D20 (all) | All | B03, B04, B05 |
| RP-004 | Relationship Management | D3, D4, D6 | A-4, A-5, A-6, A-8 | B01, B03, B06 |
| RP-005 | Property Management | D5, D6 | A-7, A-8 | B01, B03, B06 |
| RP-006 | Transaction Lifecycle Management | D6, D11, D12 | A-8, A-16, A-17 | B06 |
| RP-007 | Document Management and Intelligence | D7, D8 | A-9, A-10 | B01, B03, B06 |
| RP-008 | Financial Accounting | D9, D6 | A-11, A-12 | B01, B03, B05, B06 |
| RP-009 | Russian Legal and Regulatory Alignment | D10, D16, D5 | A-13, A-14, A-15 | B12 |
| RP-010 | Unified Knowledge Base | D14, D13 | A-21 | B01, B03 |
| RP-011 | Intelligent Analysis and Risk Detection | D16, D13 | A-15 | B01, B10 |
| RP-012 | Hybrid AI Autonomy | D13, all (via AI actions) | A-19, A-20 | B08, B10 |
| RP-013 | Human Control and Accountability | D13, D6, D9, D10, D16 | A-19, A-27 | B06, B10 |
| RP-014 | Business Process Automation | D11, D12 | A-16, A-18 | B01 |
| RP-015 | Management Transparency | D15 | A-22 | B01 |
| RP-016 | Business-Domain Extensibility | D11, D12, D19 | A-16, A-18, A-25 | B01 |
| RP-017 | Security and Tenant Isolation | All (tenant-scoped) | All | B09, B11 |
| RP-018 | End-to-End Implementation Traceability | All | All | B14, B16 |

---

## 3. Domain → Capability Mapping

| Domain | Capabilities | Shared Services Consumed |
|--------|-------------|-------------------------|
| D1 | Auth, sessions, MFA, profile | S7 |
| D2 | Org lifecycle, teams, memberships, invitations, delegation | S7 |
| D3 | Relationships, interactions, stages | S2, S3 |
| D4 | Client/counterparty records, party roles, qualification | S2 |
| D5 | Properties, cadastral, listings, matching | S1, S2 |
| D6 | Deals, stages, parties, workflows, completion | S2, S3, S4, S5 |
| D7 | Documents, versions, lifecycle, access | S4, S5 |
| D8 | OCR, classification, extraction, ДКП normalization | S5, S12 |
| D9 | Chart of accounts, posting rules, financial intent, ledger | S5, S11 |
| D10 | Tax regimes, compliance checks, regulatory reports | S5 |
| D11 | Process definitions, workflow templates, SLAs | S6 |
| D12 | Automation rules, triggers, escalation | S3, S2, S8 |
| D13 | AI agents, actions, autonomy, approval gates | S10, S12, S5 |
| D14 | Knowledge articles, graph, retrieval, sync | S10 |
| D15 | Metrics, dashboards, reports, exports | S11 |
| D16 | Risk scoring, compliance checks, audit flags | S5 |
| D17 | Notifications, messages, delivery | S2 |
| D18 | Tasks, activities, calendar, reminders | S2, S3 |
| D19 | Integrations, adapters, webhooks, credentials | S8 |
| D20 | Tenant management, audit, feature flags, system health | S5, S7 |

---

## 4. Domain → Aggregate Mapping

| Domain | Aggregate(s) |
|--------|-------------|
| D1 | A-1 User |
| D2 | A-2 Organization |
| D3 | A-6 Relationship |
| D4 | A-4 Client, A-5 Counterparty |
| D5 | A-7 Property |
| D6 | A-8 Deal |
| D7 | A-9 Document |
| D8 | A-10 ExtractedData |
| D9 | A-11 FinancialIntent, A-12 LedgerEntry |
| D10 | A-13 TaxRegime, A-14 ComplianceCheckResult |
| D11 | A-16 ProcessDefinition, A-17 WorkflowTemplate |
| D12 | A-18 AutomationRule |
| D13 | A-19 AIAgent, A-20 AIPolicy |
| D14 | A-21 KnowledgeArticle |
| D15 | A-22 Metric |
| D16 | A-15 RiskScore |
| D17 | A-23 Notification |
| D18 | A-24 Task |
| D19 | A-25 IntegrationAdapter |
| D20 | A-26 FeatureFlag, A-27 AuditRecord |

---

## 5. Aggregate → Business Invariant Mapping

| Aggregate | Invariants |
|-----------|-----------|
| A-1 User | INV-001, INV-002, INV-003, INV-004 |
| A-2 Organization | INV-005, INV-006, INV-007, INV-008, INV-009 |
| A-4 Client | INV-013, INV-015, INV-016 |
| A-5 Counterparty | INV-014 |
| A-6 Relationship | INV-010, INV-011, INV-012 |
| A-7 Property | INV-017, INV-018, INV-019, INV-020, INV-021 |
| A-8 Deal | INV-022, INV-023, INV-024, INV-025, INV-026 |
| A-9 Document | INV-027, INV-028, INV-029, INV-030 |
| A-10 ExtractedData | INV-031, INV-032, INV-033 |
| A-11 FinancialIntent | INV-036, INV-037 |
| A-12 LedgerEntry | INV-034, INV-035, INV-038 |
| A-13 TaxRegime | INV-039, INV-040 |
| A-14 ComplianceCheckResult | INV-041, INV-042 |
| A-15 RiskScore | INV-059, INV-060, INV-061 |
| A-16 ProcessDefinition | INV-043, INV-044 |
| A-17 WorkflowTemplate | (inherits from ProcessDefinition) |
| A-18 AutomationRule | INV-045, INV-046, INV-047 |
| A-19 AIAgent | INV-048, INV-049, INV-050, INV-051, INV-052, INV-053 |
| A-20 AIPolicy | (INV-049 enforced via policy) |
| A-21 KnowledgeArticle | INV-054, INV-055, INV-056 |
| A-22 Metric | INV-057, INV-058 |
| A-23 Notification | INV-062, INV-063 |
| A-24 Task | INV-064, INV-065, INV-066 |
| A-25 IntegrationAdapter | INV-067, INV-068 |
| A-26 FeatureFlag | INV-069 |
| A-27 AuditRecord | INV-070, INV-071 |

Total: 71 invariants across 27 aggregates.

---

## 6. Domain → Journey Mapping

| Domain | Journeys |
|--------|----------|
| D1 | J1 |
| D2 | J1 (variation), J2, J3 |
| D3 | J4, J5, J6, J8, J10, J15 |
| D4 | J4, J5, J8, J9 |
| D5 | J7, J8 |
| D6 | J9, J10, J11, J12, J13, J14 |
| D7 | J7, J10, J11, J14 |
| D8 | J7, J11 |
| D9 | J12, J14 |
| D10 | J5, J13 |
| D11 | J9, J10, J16 |
| D12 | J4, J6, J10, J16 |
| D13 | J8, J11, J12 |
| D14 | (via AI context — indirect) |
| D15 | J16 |
| D16 | J10, J13, J14 |
| D17 | J4, J9, J10 |
| D18 | J4, J6, J9, J10, J15 |
| D19 | J7, J13, J14 |
| D20 | J2, J16 |

**Coverage:** All 16 journeys J1–J16 have domain ownership.

---

## 7. Domain → Event Mapping

| Domain | Events Published |
|--------|-----------------|
| D1 | UserRegistered, UserAuthenticated, SessionExpired, MFAEnabled, MFADisabled, PasswordReset, AccountDeactivated |
| D2 | OrganizationCreated, OrganizationUpdated, OrganizationSuspended, OrganizationArchived, TeamCreated, TeamDeleted, MembershipCreated, MembershipUpdated, InvitationSent, InvitationAccepted, DelegationCreated, DelegationRevoked |
| D3 | RelationshipCreated, RelationshipStageChanged, InteractionLogged, RelationshipOwnerAssigned, RelationshipEnded |
| D4 | ClientCreated, ClientQualified, ClientDisqualified, CounterpartyCreated, PartyRoleAssigned |
| D5 | PropertyCreated, PropertyUpdated, ListingCreated, ListingPublished, ListingUnpublished, PropertyStatusChanged, CadastralReferenceSet |
| D6 | DealCreated, DealStageAdvanced, DealPartyAssigned, DealWorkflowInstantiated, DealCompleted, DealCancelled, DealReopened |
| D7 | DocumentUploaded, DocumentVersioned, DocumentValidated, DocumentAccepted, DocumentRouted, DocumentArchived, DocumentAccessGranted, DocumentAccessRevoked |
| D8 | OCRCompleted, DocumentClassified, FieldsExtracted, ДКПNormalized, ExtractionSubmittedForVerification, ExtractionApproved, ExtractionRejected |
| D9 | FinancialIntentCreated, FinancialIntentSubmitted, FinancialIntentApproved, FinancialIntentRejected, FinancialIntentPosted, LedgerEntryCreated, LedgerEntryReversed, ReconciliationCompleted, FinancialStatementGenerated |
| D10 | TaxRegimeConfigured, ComplianceCheckPerformed, RegulatoryReportGenerated, RegulationUpdateRecorded, LegalAssumptionRecorded |
| D11 | ProcessDefinitionCreated, WorkflowTemplateCreated, StageDefined, SLADefined, TemplateActivated |
| D12 | AutomationRuleCreated, AutomationRuleExecuted, TaskAutoCreated, EscalationTriggered, FeatureFlagChanged |
| D13 | AIActionProposed, AIActionApproved, AIActionRejected, AIActionExecuted, AIAuditRecorded, AIPolicyChanged |
| D14 | KnowledgeIngested, KnowledgeSynced, KnowledgeEdgeCreated, KnowledgeRevisionCreated |
| D15 | MetricComputed, DashboardGenerated, ReportGenerated, DataExported |
| D16 | DealRiskScored, OwnershipRiskDetected, DealCompletenessChecked, ComplianceResultRecorded, AuditFlagRaised |
| D17 | NotificationCreated, NotificationDelivered, NotificationFailed, PreferenceUpdated |
| D18 | TaskCreated, TaskAssigned, TaskCompleted, ActivityLogged, ReminderCreated, TaskEscalated |
| D19 | IntegrationOnboarded, ExternalDataSynced, WebhookHandled, EventPublished, CredentialUpdated |
| D20 | TenantOnboarded, TenantSuspended, FeatureFlagChanged, AuditQueryPerformed |
| S5 | AuditRecordWritten |

**Coverage:** Every domain has unambiguous event ownership.

---

## 8. Domain → Shared Service Mapping

| Domain | Shared Services |
|--------|-----------------|
| D1 | S7 |
| D2 | S7 |
| D3 | S2, S3 |
| D4 | S2 |
| D5 | S1, S2 |
| D6 | S2, S3, S4, S5 |
| D7 | S4, S5 |
| D8 | S5, S12 |
| D9 | S5, S11 |
| D10 | S5 |
| D11 | S6 |
| D12 | S2, S3, S8 |
| D13 | S5, S10, S12 |
| D14 | S10 |
| D15 | S11 |
| D16 | S5 |
| D17 | S2 |
| D18 | S2, S3 |
| D19 | S8 |
| D20 | S5, S7 |

---

## 9. Domain → API Responsibility Mapping

| Domain | API Responsibility |
|--------|-------------------|
| D1 | Authentication, session, MFA, profile APIs |
| D2 | Organization, team, membership, invitation, delegation APIs |
| D3 | Relationship, interaction APIs |
| D4 | Client, counterparty, qualification APIs |
| D5 | Property, cadastral, listing, matching APIs |
| D6 | Deal, stage, party, workflow APIs |
| D7 | Document, version, lifecycle, access APIs |
| D8 | OCR, classification, extraction, verification APIs |
| D9 | Financial intent, posting, ledger, reconciliation, report APIs |
| D10 | Tax regime, compliance check, regulatory report APIs |
| D11 | Process definition, workflow template, SLA APIs |
| D12 | Automation rule, trigger, feature flag APIs |
| D13 | AI agent, action, approval, policy APIs |
| D14 | Knowledge article, graph, retrieval APIs |
| D15 | Metric, dashboard, report, export APIs |
| D16 | Risk score, compliance check APIs |
| D17 | Notification, message APIs |
| D18 | Task, activity, calendar, reminder APIs |
| D19 | Integration adapter, sync, webhook, credential APIs |
| D20 | Tenant, audit, feature flag, system health APIs |

---

## 10. Domain → AI Autonomy Mapping

| Domain | AI Autonomy Levels | L5 Prohibited |
|--------|-------------------|---------------|
| D1 | L0 | Yes (auth/account) |
| D2 | L0 | Yes (org/team/membership) |
| D3 | L1, L3, L4 | Yes (relationship ownership) |
| D4 | L1, L2 | Yes (onboarding/KYC) |
| D5 | L1, L2, L3, L4 | Yes (listing publication) |
| D6 | L1, L3, L4 | Yes (completion, money) |
| D7 | L1, L2, L3, L4 | Yes (validation/acceptance) |
| D8 | L2 | Yes (consequential extraction) |
| D9 | L2 | Yes (money movement, posting) |
| D10 | L1 | Yes (filings, legal) |
| D11 | L0, L1 | Yes (process definition) |
| D12 | L3, L4 | Yes (rule changes) |
| D13 | L0–L4 | Yes (L5 actions) |
| D14 | L1, L3, L4 | Yes (publication) |
| D15 | L1, L3, L4 | Yes (export) |
| D16 | L2 | Yes (clearance, legal) |
| D17 | L1, L3, L4 | Yes (bulk notifications) |
| D18 | L3, L4 | Yes (reassignment) |
| D19 | L0, L1 | Yes (external acts) |
| D20 | L0, L1 | Yes (admin actions) |

---

## 11. Domain → Security Boundary Mapping

| Domain | Security Boundary | Tenant-Isolated |
|--------|------------------|-----------------|
| D1 | Authentication boundary | No (platform-level) |
| D2 | Organization boundary | Yes |
| D3 | Relationship boundary | Yes |
| D4 | Client record boundary | Yes |
| D5 | Property boundary | Yes |
| D6 | Deal boundary | Yes |
| D7 | Document boundary | Yes |
| D8 | Extraction boundary | Yes |
| D9 | Financial boundary | Yes |
| D10 | Regulatory boundary | Yes |
| D11 | Process boundary | Yes |
| D12 | Automation boundary | Yes |
| D13 | AI boundary | Yes |
| D14 | Knowledge boundary | Yes |
| D15 | Analytics boundary | Yes |
| D16 | Risk boundary | Yes |
| D17 | Notification boundary | Yes |
| D18 | Task boundary | Yes |
| D19 | Integration boundary | Yes |
| D20 | Platform boundary | Yes (platform admin cross-tenant audited) |

---

## 12. Coverage Verification

| Mapping | Coverage | Status |
|---------|----------|--------|
| RP → Domain | 18/18 RPs mapped | Complete |
| Domain → Capability | 20/20 domains | Complete |
| Domain → Aggregate | 20/20 domains | Complete |
| Aggregate → Invariant | 27/27 aggregates | Complete |
| Domain → Journey | 16/16 journeys covered | Complete |
| Domain → Event | 20/20 domains | Complete |
| Domain → Shared Service | 20/20 domains | Complete |
| Domain → API Responsibility | 20/20 domains | Complete |
| Domain → AI Autonomy | 20/20 domains | Complete |
| Domain → Security Boundary | 20/20 domains | Complete |

All mappings are many-to-many where appropriate. No domain is unmapped.

**Rule:** This is architecture-only. No mapping claims IMPLEMENTED or VERIFIED status.

---

## 13. Principles Addressed

RP-001 through RP-018 (all 18, via this traceability matrix). RP-018 directly satisfied by this artifact.
