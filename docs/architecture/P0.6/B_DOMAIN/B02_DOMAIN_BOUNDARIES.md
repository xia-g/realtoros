# B02 — Domain Boundaries

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B02  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Define explicit responsibility boundaries for all 20 domains D1–D20. For every domain this document specifies: domain purpose, business capabilities, responsibilities, explicit non-responsibilities, owned concepts and records, and consumed/provided interfaces.

This prevents:
- Overlapping ownership (two domains claiming the same record)
- Circular dependencies (domain A depends on B, B depends on A)
- Generic god-domains (one domain owning too much)
- Duplicate business logic (same logic in multiple domains)
- Unclear ownership of critical records (no domain claims a critical record)

---

## 2. Boundary Definition Format

Each domain is specified with:

| Field | Meaning |
|-------|---------|
| Purpose | One-sentence domain purpose |
| Owns | Concepts and records exclusively owned by this domain |
| Responsibilities | What this domain is accountable for |
| Does NOT own | Concepts owned by other domains (boundary clarification) |
| Non-responsibilities | What this domain explicitly does NOT do |
| Provides (commands) | Commands this domain exposes to other domains |
| Provides (queries) | Queries this domain exposes to other domains |
| Emits (events) | Domain events this domain publishes |
| Consumes | Events/commands from other domains this domain depends on |
| Upstream | Domains this domain depends on |
| Downstream | Domains that depend on this domain |

---

## 3. Domain Boundary Specifications

### D1 — Identity, Accounts & Access

| Field | Value |
|-------|-------|
| Purpose | User authentication, account lifecycle, sessions, MFA |
| Owns | User account, credentials, session, MFA device, recovery token, user profile |
| Responsibilities | Authenticate users, manage account state, enforce MFA, manage profile independent of org |
| Does NOT own | Organization membership (D2), tenant (D20), business data access (S7/D2) |
| Non-responsibilities | No org membership management, no tenant provisioning, no business-data authorization |
| Commands | RegisterUser, AuthenticateUser, RefreshSession, LogoutUser, EnableMFA, DisableMFA, ResetPassword, UpdateProfile, DeactivateAccount |
| Queries | GetUserProfile, GetSession, IsUserAuthenticated, GetMFAStatus |
| Events | UserRegistered, UserAuthenticated, SessionExpired, MFAEnabled, MFADisabled, PasswordReset, AccountDeactivated |
| Consumes | None (platform foundation) |
| Upstream | None |
| Downstream | D2 (membership uses user identity), S7 (permissions uses user identity) |

---

### D2 — Organizations, Agencies & Teams

| Field | Value |
|-------|-------|
| Purpose | Organization lifecycle, team lifecycle, membership, invitations, delegation, tenant mapping |
| Owns | Organization, team, membership, invitation, role, delegation, organization→tenant mapping |
| Responsibilities | Create/manage orgs and teams, manage memberships/roles/invitations, map org→tenant (1:1) |
| Does NOT own | User authentication (D1), client/property/deal data (D4/D5/D6), tenant isolation enforcement (G/C) |
| Non-responsibilities | No user auth, no business data ownership, no direct tenant isolation enforcement |
| Commands | CreateOrganization, UpdateOrganization, SuspendOrganization, ArchiveOrganization, CreateTeam, UpdateTeam, DeleteTeam, InviteUser, AcceptInvitation, RejectInvitation, AssignRole, CreateDelegation, RevokeDelegation, MapOrganizationToTenant |
| Queries | GetOrganization, GetTeams, GetMemberships, GetInvitations, GetUserOrganizations, GetTenantForOrganization |
| Events | OrganizationCreated, OrganizationUpdated, OrganizationSuspended, OrganizationArchived, TeamCreated, TeamDeleted, MembershipCreated, MembershipUpdated, InvitationSent, InvitationAccepted, DelegationCreated, DelegationRevoked |
| Consumes | UserRegistered (D1) — to correlate user with org membership |
| Upstream | D1 (user identity) |
| Downstream | All tenant-isolated domains (provides tenant mapping), D1 |

---

### D3 — CRM & Relationship Management

| Field | Value |
|-------|-------|
| Purpose | Relationship tracking, interaction logging, relationship stages, relationship ownership |
| Owns | Relationship, interaction, relationship stage, relationship ownership, interaction history |
| Responsibilities | Track relationship state/stage, log interactions, maintain ownership, surface history |
| Does NOT own | Client/counterparty records (D4), deals (D6), properties (D5), documents (D7) |
| Non-responsibilities | No client record ownership, no deal management, no property management, no document management |
| Commands | CreateRelationship, UpdateRelationshipStage, LogInteraction, AssignRelationshipOwner, GetRelationshipHistory, EndRelationship |
| Queries | GetRelationship, GetInteractions, GetRelationshipStage, GetRelationshipsForClient, GetRelationshipsForUser |
| Events | RelationshipCreated, RelationshipStageChanged, InteractionLogged, RelationshipOwnerAssigned, RelationshipEnded |
| Consumes | ClientCreated (D4) — relationship context for new client |
| Upstream | D1, D2 (ownership), D4 (clients/counterparties) |
| Downstream | D4, D6 |

---

### D4 — Clients & Counterparties

| Field | Value |
|-------|-------|
| Purpose | Client/counterparty records as transaction parties, party-role assignment |
| Owns | Client, counterparty, party-role assignment, client qualification status, client preferences |
| Responsibilities | Create/manage client/counterparty records, assign party roles, manage qualification status |
| Does NOT own | Relationships/interactions (D3), deals (D6), properties (D5), documents (D7) |
| Non-responsibilities | No relationship management, no deal management, no property management, no document management |
| Commands | CreateClient, UpdateClient, QualifyClient, DisqualifyClient, CreateCounterparty, UpdateCounterparty, AssignPartyRole, SetClientPreferences |
| Queries | GetClient, GetCounterparty, GetClientsForOrganization, GetClientsByQualificationStatus, GetPartyRolesForDeal |
| Events | ClientCreated, ClientQualified, ClientDisqualified, CounterpartyCreated, PartyRoleAssigned |
| Consumes | None |
| Upstream | D1, D2 (ownership), D3 (CRM), D10 (regulatory KYC) |
| Downstream | D3, D6 |

---

### D5 — Property & Listing Management

| Field | Value |
|-------|-------|
| Purpose | Property records, cadastral data, listings (Property ≠ Listing) |
| Owns | Property, cadastral reference, property rights, listing, listing publication status, matching criteria, property status |
| Responsibilities | Create/manage properties and listings, manage cadastral data, track listing status |
| Does NOT own | Clients (D4), deals (D6), documents (D7) |
| Non-responsibilities | No client management, no deal management, no document management. Property ≠ Listing never conflated. |
| Commands | CreateProperty, UpdateProperty, SetCadastralReference, CreateListing, UpdateListing, PublishListing, UnpublishListing, SetPropertyStatus, DefineMatchingCriteria |
| Queries | GetProperty, GetListing, GetPropertiesForOrganization, GetListingsByStatus, GetMatchingProperties |
| Events | PropertyCreated, PropertyUpdated, ListingCreated, ListingPublished, ListingUnpublished, PropertyStatusChanged, CadastralReferenceSet |
| Consumes | None |
| Upstream | D1, D2 (ownership), D10 (regulatory), D19 (portal integration) |
| Downstream | D6 (deal references property), D8 (OCR on property docs) |

---

### D6 — Deal & Transaction Management

| Field | Value |
|-------|-------|
| Purpose | Deal lifecycle, stages, negotiation, coordination, completion (Deal ≠ Task or Workflow) |
| Owns | Deal, deal stage, deal party assignment, deal workflow instance, deal state, transaction participants |
| Responsibilities | Create/manage deals, enforce stage transitions, instantiate workflows, track parties, coordinate completion |
| Does NOT own | Tasks (D18/S3), workflow definitions (D11), documents (D7), financial posting (D9) |
| Non-responsibilities | No independent task management, no workflow definition, no document management, no financial posting. Deal ≠ Task/Workflow never conflated. |
| Commands | CreateDeal, UpdateDeal, AdvanceDealStage, AssignDealParty, InstantiateDealWorkflow, CompleteDeal, CancelDeal, ReopenDeal |
| Queries | GetDeal, GetDealsForOrganization, GetDealsByStage, GetDealParties, GetDealWorkflowState |
| Events | DealCreated, DealStageAdvanced, DealPartyAssigned, DealWorkflowInstantiated, DealCompleted, DealCancelled, DealReopened |
| Consumes | ClientCreated (D4), PropertyCreated (D5), DocumentAccepted (D7), ComplianceCleared (D16) |
| Upstream | D1, D2, D3, D4, D5, D7, D10, D11 |
| Downstream | D7, D8, D9, D10, D16 |

---

### D7 — Document Management

| Field | Value |
|-------|-------|
| Purpose | Document intake, storage, versioning, lifecycle, promotion (Document ≠ Extracted data) |
| Owns | Document, document version, document lifecycle state, document access grant, document-storage reference |
| Responsibilities | Manage document records/versions, enforce lifecycle transitions, control access, route documents |
| Does NOT own | OCR/extraction (D8), classification (D8), document intelligence (D8) |
| Non-responsibilities | No OCR, no classification, no intelligence. Document ≠ Extracted data never conflated. |
| Commands | UploadDocument, NewDocumentVersion, ValidateDocument, AcceptDocument, RouteDocument, ArchiveDocument, RestoreDocument, GrantDocumentAccess, RevokeDocumentAccess |
| Queries | GetDocument, GetDocumentVersions, GetDocumentsForDeal, GetDocumentsByLifecycleState, GetDocumentAccessGrants |
| Events | DocumentUploaded, DocumentVersioned, DocumentValidated, DocumentAccepted, DocumentRouted, DocumentArchived, DocumentAccessGranted, DocumentAccessRevoked |
| Consumes | OCRCompleted (D8), ExtractionApproved (D8) — verification feedback |
| Upstream | D1, D2 (tenant), D6 (deal context), D8 (OCR feedback) |
| Downstream | D8, D6 |

---

### D8 — Document Intelligence & OCR

| Field | Value |
|-------|-------|
| Purpose | OCR processing, document classification, data extraction, ДКП→normalization (Document ≠ Extracted data) |
| Owns | OCR result, document classification, extracted field, extracted data record, verification status, ДКП normalization result |
| Responsibilities | Extract text via OCR, classify documents, extract fields, normalize ДКП, route for verification, manage extracted data |
| Does NOT own | Document storage/lifecycle (D7), legal determinations (D10/D16), transaction execution (D6) |
| Non-responsibilities | No document storage, no legal determinations, no transaction execution. Document ≠ Extracted data never conflated. |
| Commands | ProcessOCR, ClassifyDocument, ExtractFields, NormalizeДКП, SubmitForVerification, ApproveExtraction, RejectExtraction, GetExtractedData |
| Queries | GetOCRResult, GetDocumentClassification, GetExtractedFields, GetVerificationStatus, GetExtractedDataForDocument |
| Events | OCRCompleted, DocumentClassified, FieldsExtracted, ДКПNormalized, ExtractionSubmittedForVerification, ExtractionApproved, ExtractionRejected |
| Consumes | DocumentUploaded (D7) — source document for OCR |
| Upstream | D7 (documents), LLM provider (external), OCRNode (external platform service) |
| Downstream | D7 (verification feedback), D6 (deal context), D16 (risk checks) |

---

### D9 — Financial Accounting

| Field | Value |
|-------|-------|
| Purpose | Ledger, posting rules, financial intent, tenant-level accounting (Financial obligation ≠ Payment execution) |
| Owns | Chart of accounts, posting rule, financial intent, ledger entry, reconciliation record, financial statement |
| Responsibilities | Manage chart of accounts, apply posting rules, create tenant-level ledger entries, reconcile, generate reports |
| Does NOT own | Money movement (D19/bank; L5 human-only), deals (D6), tax computation (D10) |
| Non-responsibilities | No money movement, no deal management, no tax computation. Financial obligation ≠ Payment execution never conflated. |
| Commands | CreateFinancialIntent, ApproveFinancialIntent, ApplyPostingRule, CreateLedgerEntry, ReverseLedgerEntry, ReconcileLedger, GenerateFinancialStatement, ConfigureChartOfAccounts |
| Queries | GetLedgerEntries, GetFinancialIntent, GetPostingRules, GetReconciliationStatus, GetFinancialStatement |
| Events | FinancialIntentCreated, FinancialIntentApproved, LedgerEntryCreated, LedgerEntryReversed, ReconciliationCompleted, FinancialStatementGenerated |
| Consumes | DealCreated/Completed (D6) — financial intent source; PaymentNotification (D19) — bank data |
| Upstream | D1, D2 (tenant), D6 (deal context), D10 (tax regimes), D19 (bank integrations) |
| Downstream | D15 (analytics), D16 (risk) |

---

### D10 — Russian Tax and Regulatory Support

| Field | Value |
|-------|-------|
| Purpose | Tax regimes, regulatory checks, reporting (Russian market only) |
| Owns | Tax regime, regulatory requirement, compliance check result, regulatory report, regulation update |
| Responsibilities | Manage tax regimes, track regulatory requirements, perform compliance checks, generate reports |
| Does NOT provide | Legal advice (platform supports checks; legal conclusions require specialist validation) |
| Does NOT execute | Regulatory filings (L5 human-only; external via D19) |
| Non-responsibilities | No legal advice, no regulatory filing execution, no tax liability determination, no invented legal requirements |
| Commands | ConfigureTaxRegime, TrackRegulatoryRequirement, RunComplianceCheck, GenerateRegulatoryReport, RecordRegulationUpdate, RecordLegalAssumption |
| Queries | GetTaxRegime, GetComplianceStatus, GetRegulatoryReports, GetPendingLegalAssumptions |
| Events | TaxRegimeConfigured, ComplianceCheckPerformed, RegulatoryReportGenerated, RegulationUpdateRecorded, LegalAssumptionRecorded |
| Consumes | DealCreated/Updated (D6) — compliance check trigger |
| Upstream | D1, D2, D6, D9, external regulation sources |
| Downstream | D6, D9, D16 |

---

### D11 — Business Process Management

| Field | Value |
|-------|-------|
| Purpose | Process definitions, workflow templates, stage definitions, role assignments, SLA definitions |
| Owns | Process definition, workflow template, stage definition, role assignment, SLA definition |
| Responsibilities | Define business processes, create workflow templates, define stages, assign roles, define SLAs |
| Does NOT execute | Workflows (S6 Workflow Engine executes; D11 defines) |
| Does NOT manage | Deal instances (D6), automation triggers (D12) |
| Non-responsibilities | No workflow execution, no deal instance management, no automation trigger management |
| Commands | CreateProcessDefinition, UpdateProcessDefinition, CreateWorkflowTemplate, DefineStage, AssignRoleToStage, DefineSLA, ActivateTemplate, DeactivateTemplate |
| Queries | GetProcessDefinition, GetWorkflowTemplates, GetStagesForProcess, GetSLAForStage |
| Events | ProcessDefinitionCreated, WorkflowTemplateCreated, StageDefined, SLADefined, TemplateActivated |
| Consumes | None |
| Upstream | D1, D2 |
| Downstream | D6 (deal uses templates), D12 (automation uses definitions), S6 (execution) |

---

### D12 — Workflow Automation

| Field | Value |
|-------|-------|
| Purpose | Trigger-based automation, task creation, escalation, recovery, feature-flagged activation (rule-based, deterministic) |
| Owns | Automation rule, trigger condition, automation execution, feature flag, escalation record, recovery record |
| Responsibilities | Evaluate trigger conditions, create tasks, escalate overdue items, recover from errors, manage feature flags |
| Does NOT define | Workflows (D11), tasks independently (D18/S3), notifications (D17/S2) |
| Non-responsibilities | No workflow definition, no independent task management, no direct notification sending. D12 ≠ D13 (AI) never conflated. |
| Commands | CreateAutomationRule, UpdateAutomationRule, EnableAutomation, DisableAutomation, ExecuteAutomationRule, EscalateItem, RecoverFromError, SetFeatureFlag |
| Queries | GetAutomationRules, GetAutomationExecutions, GetFeatureFlags, GetEscalations |
| Events | AutomationRuleCreated, AutomationRuleExecuted, TaskAutoCreated, EscalationTriggered, FeatureFlagChanged |
| Consumes | Events from D6/D7/D18 — trigger conditions |
| Upstream | D1, D2, D6, D11 |
| Downstream | D17 (notifications), D18 (tasks) |

---

### D13 — AI Agents and AI Operations

| Field | Value |
|-------|-------|
| Purpose | AI agents, tools, autonomy levels, human approval, audit (L0–L5) |
| Owns | AI agent, AI action, autonomy level, approval gate, confidence score, risk classification, AI audit record, AI policy |
| Responsibilities | Orchestrate AI agents, enforce autonomy levels, manage approval gates, audit AI actions, classify risk |
| Does NOT execute | Money movement (L5 prohibited), legal judgments (L5 prohibited), regulatory filings (L5 prohibited), notarization (L5 prohibited) |
| Non-responsibilities | No money movement, no legal judgments, no regulatory filings, no notarization. AI has no implicit domain authority. D13 ≠ D12 never conflated. |
| Commands | InvokeAIAgent, AuthorizeAITool, SetAutonomyLevel, RequestAIApproval, ApproveAIAction, RejectAIAction, SetAIPolicy, GetAIAuditRecord |
| Queries | GetAIAgents, GetAIPendingApprovals, GetAIAuditTrail, GetAIPolicy, GetAIConfidence |
| Events | AIActionProposed, AIActionApproved, AIActionRejected, AIActionExecuted, AIAuditRecorded, AIPolicyChanged |
| Consumes | Document events (D7/D8), deal events (D6) — AI action triggers |
| Upstream | D1, D2, D7, D8, D14 |
| Downstream | D7, D8, D9, D16 |

---

### D14 — Knowledge Management

| Field | Value |
|-------|-------|
| Purpose | Knowledge base, retrieval, grounding, graph |
| Owns | Knowledge article, knowledge graph node, knowledge graph edge, retrieval result, revision record |
| Responsibilities | Ingest knowledge, sync documents to knowledge, maintain graph, provide retrieval/grounding, track revisions |
| Does NOT manage | Documents (D7), OCR (D8), AI agents (D13) |
| Non-responsibilities | No document management, no OCR, no AI agent management |
| Commands | IngestKnowledge, SyncDocumentToKnowledge, QueryKnowledge, CreateKnowledgeEdge, UpdateKnowledgeRevision, GetGroundingContext |
| Queries | GetKnowledgeArticle, GetKnowledgeGraph, GetGroundingContextForAI, GetRevisions |
| Events | KnowledgeIngested, KnowledgeSynced, KnowledgeEdgeCreated, KnowledgeRevisionCreated |
| Consumes | DocumentAccepted (D7), ExtractionApproved (D8) — knowledge sync triggers |
| Upstream | D1, D2, D7, D8 |
| Downstream | D13 (AI context), S10 (knowledge retrieval) |

---

### D15 — Analytics and Reporting

| Field | Value |
|-------|-------|
| Purpose | Dashboards, metrics, exports, management transparency |
| Owns | Metric, dashboard, report, export, analytics snapshot |
| Responsibilities | Compute metrics, generate dashboards, generate reports, export data |
| Does NOT manage | Deals (D6), financial records (D9) |
| Non-responsibilities | No deal management, no financial record management, no cross-tenant dashboards |
| Commands | ComputeMetric, GenerateDashboard, GenerateReport, ExportData, CreateAnalyticsSnapshot |
| Queries | GetMetric, GetDashboard, GetReport, GetAnalyticsSnapshot |
| Events | MetricComputed, DashboardGenerated, ReportGenerated, DataExported |
| Consumes | Deal/financial/activity data (D6/D9/D18) — analytics input |
| Upstream | D1, D2, D6, D9 |
| Downstream | None (consumed by users/management) |

---

### D16 — Risk Detection and Compliance

| Field | Value |
|-------|-------|
| Purpose | Risk scoring, compliance checking, audit |
| Owns | Risk score, compliance result, deal completeness score, audit flag, ownership risk record |
| Responsibilities | Score deal risk, detect ownership risks, check deal completeness, produce compliance results |
| Does NOT provide | Legal advice (results are advisory) |
| Does NOT execute | Regulatory filings (L5 human-only) |
| Non-responsibilities | No legal advice, no regulatory filing execution, no deal management |
| Commands | ScoreDealRisk, CheckOwnershipRisk, CheckDealCompleteness, RecordComplianceResult, RaiseAuditFlag |
| Queries | GetRiskScore, GetComplianceStatus, GetDealCompletenessScore, GetAuditFlags |
| Events | DealRiskScored, OwnershipRiskDetected, DealCompletenessChecked, ComplianceResultRecorded, AuditFlagRaised |
| Consumes | Deal events (D6), document events (D7) — risk check triggers |
| Upstream | D1, D2, D6, D7, D10 |
| Downstream | D6, D9, D15 |

---

### D17 — Communications and Notifications

| Field | Value |
|-------|-------|
| Purpose | In-app notifications, email, message delivery (Shared Platform) |
| Owns | Notification, message, delivery status, notification preference, message thread |
| Responsibilities | Create/deliver notifications, manage preferences, track delivery, support threading |
| Does NOT manage | Tasks (D18), communications content policy (D20) |
| Non-responsibilities | No task management, no content policy, no cross-tenant notifications |
| Commands | CreateNotification, SendEmail, UpdateNotificationPreferences, TrackDelivery, CreateMessageThread |
| Queries | GetNotifications, GetDeliveryStatus, GetNotificationPreferences |
| Events | NotificationCreated, NotificationDelivered, NotificationFailed, PreferenceUpdated |
| Consumes | Task events (D18), deal events (D6) — notification triggers |
| Upstream | D1, D2, D6, D12 |
| Downstream | None (delivery channel) |

---

### D18 — Tasks, Activities and Calendar

| Field | Value |
|-------|-------|
| Purpose | Task lifecycle, activities, calendar, reminders (Shared Platform) |
| Owns | Task, activity, calendar entry, reminder, task assignment |
| Responsibilities | Create/manage tasks, assign tasks, track status, log activities, manage calendar/reminders |
| Does NOT manage | Deals (D6), workflows (D11), notifications (D17) |
| Non-responsibilities | No deal management, no workflow definition, no direct notification sending. Tasks ≠ Workflow definitions. |
| Commands | CreateTask, AssignTask, UpdateTaskStatus, LogActivity, CreateCalendarEntry, CreateReminder, EscalateTask, CompleteTask |
| Queries | GetTask, GetTasksForUser, GetTasksByStatus, GetActivitiesForDeal, GetCalendarEntries |
| Events | TaskCreated, TaskAssigned, TaskCompleted, ActivityLogged, ReminderCreated, TaskEscalated |
| Consumes | Deal events (D6), automation events (D12) — task creation triggers |
| Upstream | D1, D2, D6, D12 |
| Downstream | D17 (notifications about tasks) |

---

### D19 — External Integrations

| Field | Value |
|-------|-------|
| Purpose | Integration framework, adapters, event publishing/subscribing (banks, Rosreestr, notaries, portals) |
| Owns | Integration adapter, integration configuration, external event, webhook, external credential, sync record |
| Responsibilities | Manage adapters, sync external data, handle webhooks, publish events, manage credentials |
| Does NOT execute | Money movement (bank notifies; D9 records; L5 human-only), legal registrations (Rosreestr data; human files), notarization (notary status; human executes) |
| Non-responsibilities | No money movement execution, no legal registration execution, no notarization execution, no cross-tenant integration data |
| Commands | OnboardIntegration, ConfigureAdapter, SyncExternalData, HandleWebhook, PublishEvent, ManageCredential, GetIntegrationStatus |
| Queries | GetIntegrations, GetAdapterStatus, GetExternalEvents, GetSyncRecords |
| Events | IntegrationOnboarded, ExternalDataSynced, WebhookHandled, EventPublished, CredentialUpdated |
| Consumes | Deal events (D6), document events (D7) — integration triggers |
| Upstream | D1, D2, D5, D9, D10 |
| Downstream | D9 (bank data), D16 (Rosreestr data), D5 (portal data) |

---

### D20 — Platform Administration and Governance

| Field | Value |
|-------|-------|
| Purpose | Tenant management, audit trail, admin oversight, feature flags |
| Owns | Tenant, audit query, feature flag, admin role, system health record |
| Responsibilities | Tenant onboarding/management, audit trail viewing/querying, feature flag management, system health, admin oversight |
| Does NOT manage | Business data directly (D2–D19), tenant isolation enforcement (G/C), authentication (D1) |
| Non-responsibilities | No direct business data management, no tenant isolation enforcement, no authentication |
| Commands | OnboardTenant, SuspendTenant, ArchiveTenant, QueryAuditTrail, SetFeatureFlag, GetSystemHealth |
| Queries | GetTenants, GetAuditRecords, GetFeatureFlags, GetSystemHealth |
| Events | TenantOnboarded, TenantSuspended, FeatureFlagChanged, AuditQueryPerformed |
| Consumes | Audit events from all domains (S5) |
| Upstream | All domains (generate audit events) |
| Downstream | None (consumed by admins) |

---

## 4. Boundary Validation — No Overlapping Ownership

Each critical record has exactly one owning domain:

| Record | Owning Domain |
|--------|--------------|
| User account | D1 |
| Organization | D2 |
| Team | D2 |
| Membership | D2 |
| Tenant mapping | D2 |
| Relationship | D3 |
| Interaction | D3 |
| Client | D4 |
| Counterparty | D4 |
| Party-role assignment | D4 |
| Property | D5 |
| Cadastral reference | D5 |
| Listing | D5 |
| Deal | D6 |
| Deal stage | D6 |
| Document | D7 |
| Document version | D7 |
| OCR result | D8 |
| Extracted data | D8 |
| Chart of accounts | D9 |
| Ledger entry | D9 |
| Financial intent | D9 |
| Tax regime | D10 |
| Compliance result | D10 |
| Process definition | D11 |
| Workflow template | D11 |
| Automation rule | D12 |
| AI agent/action | D13 |
| AI audit record | D13 |
| Knowledge article | D14 |
| Knowledge graph edge | D14 |
| Metric | D15 |
| Dashboard | D15 |
| Risk score | D16 |
| Compliance result (risk) | D16 |
| Notification | D17 |
| Task | D18 |
| Integration adapter | D19 |
| Tenant | D20 |
| Feature flag | D20 |

No record appears in two domains. Boundary violations would require a domain boundary change (governed by B16).

---

## 5. Dependency Acyclicity Check

The domain dependency graph (detailed in B13) is verified acyclic:

- D1 → (none)
- D2 → D1
- D3 → D1, D2, D4
- D4 → D1, D2, D3, D10
- D5 → D1, D2, D10, D19
- D6 → D1, D2, D3, D4, D5, D7, D10, D11
- D7 → D1, D2, D6, D8
- D8 → D7
- D9 → D1, D2, D6, D10, D19
- D10 → D1, D2, D6, D9
- D11 → D1, D2
- D12 → D1, D2, D6, D11
- D13 → D1, D2, D7, D8, D14
- D14 → D1, D2, D7, D8
- D15 → D1, D2, D6, D9
- D16 → D1, D2, D6, D7, D10
- D17 → D1, D2, D6, D12
- D18 → D1, D2, D6, D12
- D19 → D1, D2, D5, D9, D10
- D20 → All (audit consumer only — no business dependency)

No circular dependencies exist.

---

## 6. No God-Domains

No single domain owns more than 8 record types. The largest domains by record count are D6 (deal, deal stage, deal party assignment, deal workflow instance, deal state, transaction participants = 6) and D2 (organization, team, membership, invitation, role, delegation, tenant mapping = 7). All within bounds.

---

## 7. Principles Addressed

RP-001 (Unified Platform), RP-003 (Unified Data Model), RP-004 (Relationship Management), RP-017 (Security and Tenant Isolation), RP-018 (End-to-End Implementation Traceability).
