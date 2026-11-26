# B04 — Aggregate Catalog

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B04  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Identify aggregate roots and consistency boundaries for the domain model. Aggregates are NOT derived from existing ORM models; they are designed from business invariants and transactional consistency requirements.

For each aggregate: aggregate root, owned entities and value objects, identity, invariants, transactional consistency requirements, concurrency considerations, cross-aggregate references, lifecycle and deletion policy, tenant ownership, event publication rules.

Design guidance:
- Avoid oversized aggregates.
- Avoid cross-aggregate transactional coupling.
- Cross-aggregate references are by identity only (foreign-key-style references, not object navigation).
- Each aggregate is a consistency boundary — all invariants within an aggregate are enforced transactionally.

---

## 2. Aggregate Design Principles

| Principle | Rule |
|-----------|------|
| Consistency boundary | All invariants within an aggregate must be enforceable in a single transaction |
| Identity reference | Cross-aggregate references use identity only (no object navigation across aggregates) |
| Small aggregates | Prefer smaller aggregates; large aggregates increase contention |
| Event publication | Each aggregate root publishes domain events on state change |
| Tenant ownership | Every aggregate root is tenant-scoped (except platform-level aggregates) |
| Deletion policy | Soft delete (deleted_at) unless legal hold requires retention |

---

## 3. Aggregate Catalog

### A-1 — User Aggregate

**Aggregate root:** User (`user_id`)

**Owned entities:**
- Credential (password hash, MFA devices)
- Session
- RecoveryToken

**Owned value objects:**
- Email, Phone, PersonalProfile

**Identity:** `user_id`

**Invariants:**
- A user has exactly one active credential set.
- MFA devices are tied to a single user.
- Sessions belong to exactly one user.

**Transactional consistency:** User creation, credential update, MFA toggle, session creation are transactional within the aggregate.

**Concurrency:** Optimistic concurrency on `user_id` (version field). Session operations are per-user serialized.

**Cross-aggregate references:** References Organization via membership (D2 aggregate), not direct.

**Lifecycle/deletion:** Account deactivation → soft delete. Credentials and sessions are purged per retention policy.

**Tenant ownership:** Not tenant-scoped (platform-level identity). Tenant scope applied via membership (D2).

**Event publication:** UserRegistered, UserAuthenticated, MFAEnabled, MFADisabled, PasswordReset, AccountDeactivated.

---

### A-2 — Organization Aggregate

**Aggregate root:** Organization (`organization_id`)

**Owned entities:**
- Team
- Membership
- Invitation
- Delegation

**Owned value objects:**
- Role, LegalForm, TaxRegimeConfig, Address

**Identity:** `organization_id`

**Invariants:**
- An organization has exactly one tenant mapping.
- A team belongs to exactly one organization.
- Team membership implies organization membership.
- An invitation is tied to exactly one organization.

**Transactional consistency:** Organization creation, team creation, membership change, invitation sent/accepted are transactional within the aggregate.

**Concurrency:** Optimistic concurrency on `organization_id`. Membership changes within an org are serialized.

**Cross-aggregate references:** References Tenant (D20/D2 boundary). References User (D1) via membership (identity only).

**Lifecycle/deletion:** Organization archival → soft delete. Cascades to teams, memberships, invitations (soft delete). Data retention per legal hold.

**Tenant ownership:** Tenant-scoped; tenant mapping is owned by this aggregate.

**Event publication:** OrganizationCreated, OrganizationSuspended, OrganizationArchived, TeamCreated, TeamDeleted, MembershipCreated, InvitationSent, InvitationAccepted, DelegationCreated.

---

### A-3 — Tenant Aggregate

**Aggregate root:** Tenant (`tenant_id`)

**Owned entities:** None (tenant is a boundary marker)

**Owned value objects:** TenantStatus, TenantConfiguration

**Identity:** `tenant_id`

**Invariants:**
- A tenant maps to exactly one organization (or personal user for independent professionals).
- All records within a tenant share `tenant_id`.

**Transactional consistency:** Tenant creation, suspension, activation are transactional.

**Concurrency:** Optimistic concurrency on `tenant_id`.

**Cross-aggregate references:** References Organization (1:1). Referenced by all tenant-scoped aggregates via `tenant_id`.

**Lifecycle/deletion:** Tenant archival suspends all data access. Hard delete only after legal retention period expires.

**Tenant ownership:** This IS the tenant boundary. Owned by D20 (platform admin) for lifecycle; D2 defines the org→tenant mapping.

**Event publication:** TenantOnboarded, TenantSuspended, TenantArchived.

---

### A-4 — Client Aggregate

**Aggregate root:** Client (`client_id`)

**Owned entities:**
- ClientPreference
- ClientQualificationHistory

**Owned value objects:**
- ContactInfo, ClientSource

**Identity:** `client_id`

**Invariants:**
- A client is owned by exactly one organization or user.
- A client has exactly one qualification status at a time.
- Qualification status transitions follow the defined lifecycle.

**Transactional consistency:** Client creation, qualification change, preference update are transactional.

**Concurrency:** Optimistic concurrency on `client_id`. Qualification changes are serialized per client.

**Cross-aggregate references:** References Deal (via Deal Party — identity only). References Organization/User (owner — identity only).

**Lifecycle/deletion:** Soft delete on deactivation. Retained per legal hold (transaction documents may reference client).

**Tenant ownership:** Tenant-scoped via `tenant_id`.

**Event publication:** ClientCreated, ClientQualified, ClientDisqualified.

---

### A-5 — Counterparty Aggregate

**Aggregate root:** Counterparty (`counterparty_id`)

**Owned entities:** None

**Owned value objects:** ContactInfo, PartyRole

**Identity:** `counterparty_id`

**Invariants:**
- A counterparty is owned by exactly one organization or user.

**Transactional consistency:** Counterparty creation/update is transactional.

**Concurrency:** Optimistic concurrency on `counterparty_id`.

**Cross-aggregate references:** References Deal (via Deal Party — identity only).

**Lifecycle/deletion:** Soft delete.

**Tenant ownership:** Tenant-scoped.

**Event publication:** CounterpartyCreated, CounterpartyUpdated.

---

### A-6 — Relationship Aggregate

**Aggregate root:** Relationship (`relationship_id`)

**Owned entities:**
- Interaction

**Owned value objects:**
- RelationshipStage

**Identity:** `relationship_id`

**Invariants:**
- A relationship is between exactly one user (agent) and one client/counterparty.
- Relationship ownership is exclusive within an organization (one owning agent).
- Interactions belong to exactly one relationship.

**Transactional consistency:** Relationship creation, stage change, interaction logging are transactional within the aggregate.

**Concurrency:** Optimistic concurrency on `relationship_id`. Interaction appends are serialized per relationship.

**Cross-aggregate references:** References User (D1), Client/Counterparty (D4/D5) via identity only.

**Lifecycle/deletion:** Relationship end → soft delete. Interactions retained per audit policy.

**Tenant ownership:** Tenant-scoped (inherited from owner organization/user).

**Event publication:** RelationshipCreated, RelationshipStageChanged, InteractionLogged, RelationshipEnded.

---

### A-7 — Property Aggregate

**Aggregate root:** Property (`property_id`)

**Owned entities:**
- Listing
- CadastralReference

**Owned value objects:**
- Address, PropertyRights, PropertyCharacteristics

**Identity:** `property_id`

**Invariants:**
- A property has exactly one cadastral reference (where applicable).
- A property is owned by exactly one organization or user.
- A property has exactly one status at a time.
- Listings belong to exactly one property.

**Transactional consistency:** Property creation, cadastral reference set, listing creation, status change are transactional.

**Concurrency:** Optimistic concurrency on `property_id`. Listing publication is serialized per property.

**Cross-aggregate references:** References Deal (deal references property — identity only). References Organization/User (owner — identity only).

**Lifecycle/deletion:** Property withdrawal/archive → soft delete. Listings cascaded (unpublished).

**Tenant ownership:** Tenant-scoped.

**Event publication:** PropertyCreated, PropertyUpdated, ListingCreated, ListingPublished, ListingUnpublished, CadastralReferenceSet, PropertyStatusChanged.

---

### A-8 — Deal Aggregate

**Aggregate root:** Deal (`deal_id`)

**Owned entities:**
- DealParty
- DealWorkflowInstance

**Owned value objects:**
- DealStage, CommissionAmount, DepositAmount

**Identity:** `deal_id`

**Invariants:**
- A deal has exactly one lifecycle stage at a time.
- A deal requires at least one client party and one property reference.
- Deal stage transitions follow the defined state machine.
- Deal completion requires all preconditions (documents verified, compliance cleared, financial intent recorded).

**Transactional consistency:** Deal creation, stage advancement, party assignment, workflow instantiation, completion are transactional within the aggregate.

**Concurrency:** Optimistic concurrency on `deal_id`. Stage advancement is serialized per deal (prevents concurrent conflicting transitions).

**Cross-aggregate references:** References Client/Counterparty (via Deal Party — identity only). References Property (identity only). References Document (deal-linked documents — identity only). References FinancialIntent (D9 — identity only).

**Lifecycle/deletion:** Deal cancellation → soft delete. Completed deals retained per legal hold (transaction records).

**Tenant ownership:** Tenant-scoped.

**Event publication:** DealCreated, DealStageAdvanced, DealPartyAssigned, DealWorkflowInstantiated, DealCompleted, DealCancelled, DealReopened.

---

### A-9 — Document Aggregate

**Aggregate root:** Document (`document_id`)

**Owned entities:**
- DocumentVersion

**Owned value objects:**
- LifecycleState, AccessGrant

**Identity:** `document_id`

**Invariants:**
- A document has exactly one lifecycle state at a time.
- Document versions are immutable; new versions create new version records.
- A document is owned by exactly one organization or user.
- Document ≠ Extracted data (extracted data is owned by D8 aggregate).

**Transactional consistency:** Document upload, versioning, lifecycle transition, access grant/revoke are transactional.

**Concurrency:** Optimistic concurrency on `document_id`. Lifecycle transitions are serialized per document.

**Cross-aggregate references:** References Deal (deal-linked documents — identity only). References Organization/User (owner — identity only). Referenced by ExtractedData (D8) — identity only.

**Lifecycle/deletion:** Archive → soft delete. Versions retained per retention policy.

**Tenant ownership:** Tenant-scoped.

**Event publication:** DocumentUploaded, DocumentVersioned, DocumentValidated, DocumentAccepted, DocumentRouted, DocumentArchived, DocumentAccessGranted, DocumentAccessRevoked.

---

### A-10 — Extracted Data Aggregate

**Aggregate root:** ExtractedData (`extracted_data_id`)

**Owned entities:** None

**Owned value objects:**
- ExtractedFields, VerificationStatus, ConfidenceScore

**Identity:** `extracted_data_id`

**Invariants:**
- Extracted data always references exactly one source document and version.
- Low-confidence extraction requires human review before approval.
- Verification status transitions: pending → approved | rejected.

**Transactional consistency:** Extraction creation, verification approval/rejection are transactional.

**Concurrency:** Optimistic concurrency on `extracted_data_id`. Verification is serialized per extracted data.

**Cross-aggregate references:** References Document (source — identity only).

**Lifecycle/deletion:** Retained with source document. Deleted when source document is purged.

**Tenant ownership:** Tenant-scoped (inherited from source document).

**Event publication:** OCRCompleted, DocumentClassified, FieldsExtracted, ExtractionSubmittedForVerification, ExtractionApproved, ExtractionRejected.

---

### A-11 — Financial Intent Aggregate

**Aggregate root:** FinancialIntent (`financial_intent_id`)

**Owned entities:** None

**Owned value objects:**
- Amount, Currency, IntentStatus

**Identity:** `financial_intent_id`

**Invariants:**
- A financial intent references exactly one deal.
- A financial intent must be approved before posting.
- A posted financial intent creates exactly one ledger entry.

**Transactional consistency:** Intent creation, submission, approval, rejection, posting are transactional.

**Concurrency:** Optimistic concurrency on `financial_intent_id`. Approval and posting are serialized per intent.

**Cross-aggregate references:** References Deal (identity only). References LedgerEntry (D9 — identity only, created on posting).

**Lifecycle/deletion:** Rejected intents retained for audit. Posted intents linked to ledger entry.

**Tenant ownership:** Tenant-scoped.

**Event publication:** FinancialIntentCreated, FinancialIntentSubmitted, FinancialIntentApproved, FinancialIntentRejected, FinancialIntentPosted.

---

### A-12 — Ledger Entry Aggregate

**Aggregate root:** LedgerEntry (`ledger_entry_id`)

**Owned entities:** None

**Owned value objects:**
- AccountReference, Amount, ReversalReference

**Identity:** `ledger_entry_id`

**Invariants:**
- A ledger entry is tenant-scoped.
- A posted ledger entry is immutable; reversal creates a new correcting entry.
- Debit and credit amounts balance per posting rule.

**Transactional consistency:** Ledger entry creation (posting), reversal are transactional.

**Concurrency:** Optimistic concurrency on `ledger_entry_id`. Posting is serialized per tenant (advisory lock on tenant).

**Cross-aggregate references:** References FinancialIntent (identity only). References Deal (identity only, via financial intent).

**Lifecycle/deletion:** Never deleted. Reversed via correcting entry. Retained per legal hold (accounting records).

**Tenant ownership:** Tenant-scoped via `tenant_id`.

**Event publication:** LedgerEntryCreated, LedgerEntryReversed.

---

### A-13 — Tax Regime Aggregate

**Aggregate root:** TaxRegime (`tax_regime_id`)

**Owned entities:** None

**Owned value objects:** RegimeType, EffectivePeriod

**Identity:** `tax_regime_id`

**Invariants:**
- A tax regime belongs to exactly one organization/tenant.
- An organization has one active tax regime at a time.

**Transactional consistency:** Tax regime creation/activation is transactional.

**Concurrency:** Optimistic concurrency on `tax_regime_id`. Activation is serialized per organization.

**Cross-aggregate references:** References Organization (identity only).

**Lifecycle/deletion:** Soft delete on deactivation. Historical regimes retained for audit.

**Tenant ownership:** Tenant-scoped.

**Event publication:** TaxRegimeConfigured, TaxRegimeActivated, TaxRegimeDeactivated.

---

### A-14 — Compliance Check Aggregate

**Aggregate root:** ComplianceCheckResult (`compliance_check_id`)

**Owned entities:** None

**Owned value objects:**
- CheckType, CheckResult, RiskLevel

**Identity:** `compliance_check_id`

**Invariants:**
- A compliance check references exactly one deal.
- Results are advisory, not legal conclusions.

**Transactional consistency:** Compliance check execution and result recording are transactional.

**Concurrency:** Optimistic concurrency on `compliance_check_id`.

**Cross-aggregate references:** References Deal (identity only).

**Lifecycle/deletion:** Retained per audit policy.

**Tenant ownership:** Tenant-scoped.

**Event publication:** ComplianceCheckPerformed, ComplianceResultRecorded.

---

### A-15 — Risk Score Aggregate

**Aggregate root:** RiskScore (`risk_score_id`)

**Owned entities:** None

**Owned value objects:**
- ScoreType, ScoreValue, RiskLevel, RiskFactors

**Identity:** `risk_score_id`

**Invariants:**
- A risk score references exactly one deal.

**Transactional consistency:** Risk score creation is transactional.

**Concurrency:** Optimistic concurrency on `risk_score_id`.

**Cross-aggregate references:** References Deal (identity only).

**Lifecycle/deletion:** Retained per audit policy.

**Tenant ownership:** Tenant-scoped.

**Event publication:** DealRiskScored.

---

### A-16 — Process Definition Aggregate

**Aggregate root:** ProcessDefinition (`process_definition_id`)

**Owned entities:**
- StageDefinition
- RoleAssignment
- SLADefinition

**Owned value objects:**
- ProcessStatus

**Identity:** `process_definition_id`

**Invariants:**
- A process definition has at least one stage.
- An SLA definition is associated with a process stage.

**Transactional consistency:** Process definition creation, stage definition, SLA definition are transactional.

**Concurrency:** Optimistic concurrency on `process_definition_id`. Activation is serialized per tenant.

**Cross-aggregate references:** Referenced by WorkflowTemplate (identity only) and DealWorkflowInstance (identity only).

**Lifecycle/deletion:** Deactivation → soft delete. Active templates referenced by deals cannot be deleted.

**Tenant ownership:** Tenant-scoped.

**Event publication:** ProcessDefinitionCreated, StageDefined, SLADefined, TemplateActivated.

---

### A-17 — Workflow Template Aggregate

**Aggregate root:** WorkflowTemplate (`workflow_template_id`)

**Owned entities:** None

**Owned value objects:** TemplateStatus

**Identity:** `workflow_template_id`

**Invariants:**
- A workflow template is derived from exactly one process definition.

**Transactional consistency:** Template creation/activation is transactional.

**Concurrency:** Optimistic concurrency on `workflow_template_id`.

**Cross-aggregate references:** References ProcessDefinition (identity only).

**Lifecycle/deletion:** Deactivation → soft delete.

**Tenant ownership:** Tenant-scoped.

**Event publication:** WorkflowTemplateCreated, TemplateActivated.

---

### A-18 — Automation Rule Aggregate

**Aggregate root:** AutomationRule (`automation_rule_id`)

**Owned entities:** None

**Owned value objects:**
- TriggerCondition, TriggerAction, FeatureFlagState

**Identity:** `automation_rule_id`

**Invariants:**
- An automation rule is rule-based (not AI-driven).
- Automation is feature-flagged; inactive when flags are OFF.

**Transactional consistency:** Rule creation, enable/disable, execution are transactional.

**Concurrency:** Optimistic concurrency on `automation_rule_id`. Execution is serialized per rule.

**Cross-aggregate references:** References Task (D18 — creates tasks, identity only). References Notification (D17 — triggers notifications, identity only).

**Lifecycle/deletion:** Deletion → soft delete. Historical executions retained.

**Tenant ownership:** Tenant-scoped.

**Event publication:** AutomationRuleCreated, AutomationRuleExecuted, TaskAutoCreated, EscalationTriggered.

---

### A-19 — AI Agent Aggregate

**Aggregate root:** AIAgent (`ai_agent_id`)

**Owned entities:**
- AIAction
- AIApprovalGate

**Owned value objects:**
- AutonomyLevel, ConfidenceScore, RiskClassification

**Identity:** `ai_agent_id`

**Invariants:**
- An AI agent has exactly one autonomy level at a time.
- L5 actions are prohibited for AI.
- Every AI action is attributable to an agent.

**Transactional consistency:** Agent action proposal, approval, execution are transactional.

**Concurrency:** Optimistic concurrency on `ai_agent_id`. Action execution is serialized per agent.

**Cross-aggregate references:** References AI Policy (identity only). References Document/Deal (context — identity only).

**Lifecycle/deletion:** Deactivation → soft delete. AI actions retained for audit.

**Tenant ownership:** Tenant-scoped.

**Event publication:** AIActionProposed, AIActionApproved, AIActionRejected, AIActionExecuted, AIAuditRecorded.

---

### A-20 — AI Policy Aggregate

**Aggregate root:** AIPolicy (`ai_policy_id`)

**Owned entities:** None

**Owned value objects:**
- ProhibitedActions, ApprovalRequiredActions

**Identity:** `ai_policy_id`

**Invariants:**
- An AI policy belongs to exactly one tenant/organization.
- Prohibited actions (L5) are enforced at platform level.

**Transactional consistency:** Policy creation/update is transactional.

**Concurrency:** Optimistic concurrency on `ai_policy_id`.

**Cross-aggregate references:** Referenced by AIAgent (identity only).

**Lifecycle/deletion:** Deactivation → soft delete.

**Tenant ownership:** Tenant-scoped.

**Event publication:** AIPolicyCreated, AIPolicyUpdated, AIPolicyDeactivated.

---

### A-21 — Knowledge Article Aggregate

**Aggregate root:** KnowledgeArticle (`knowledge_article_id`)

**Owned entities:** None

**Owned value objects:**
- ArticleStatus, ArticleVersion

**Identity:** `knowledge_article_id`

**Invariants:**
- A knowledge article is scoped to exactly one tenant.
- Article versions are tracked.

**Transactional consistency:** Article creation, publication, revision are transactional.

**Concurrency:** Optimistic concurrency on `knowledge_article_id`.

**Cross-aggregate references:** References Document (source — identity only). References Deal (source — identity only).

**Lifecycle/deletion:** Archive → soft delete.

**Tenant ownership:** Tenant-scoped.

**Event publication:** KnowledgeIngested, KnowledgeSynced, KnowledgeRevisionCreated.

---

### A-22 — Metric Aggregate

**Aggregate root:** Metric (`metric_id`)

**Owned entities:** None

**Owned value objects:** MetricValue, TimePeriod

**Identity:** `metric_id`

**Invariants:**
- A metric is tenant-scoped.
- Metric computation is deterministic given the same inputs.

**Transactional consistency:** Metric computation and storage are transactional.

**Concurrency:** Optimistic concurrency on `metric_id`.

**Cross-aggregate references:** References Deal/LedgerEntry (source data — identity only).

**Lifecycle/deletion:** Soft delete on removal. Historical metrics retained for trend analysis.

**Tenant ownership:** Tenant-scoped.

**Event publication:** MetricComputed.

---

### A-23 — Notification Aggregate

**Aggregate root:** Notification (`notification_id`)

**Owned entities:** None

**Owned value objects:**
- DeliveryStatus, NotificationPreference

**Identity:** `notification_id`

**Invariants:**
- A notification is scoped to exactly one recipient user within a tenant.
- Delivery status is tracked for every notification.

**Transactional consistency:** Notification creation and delivery tracking are transactional.

**Concurrency:** Optimistic concurrency on `notification_id`.

**Cross-aggregate references:** References User (recipient — identity only).

**Lifecycle/deletion:** Soft delete after retention period.

**Tenant ownership:** Tenant-scoped.

**Event publication:** NotificationCreated, NotificationDelivered, NotificationFailed.

---

### A-24 — Task Aggregate

**Aggregate root:** Task (`task_id`)

**Owned entities:**
- Activity
- Reminder

**Owned value objects:**
- TaskStatus, TaskPriority

**Identity:** `task_id`

**Invariants:**
- A task has exactly one assignee and one status at a time.
- Task status follows the defined lifecycle.
- Activities and reminders belong to exactly one task.

**Transactional consistency:** Task creation, assignment, status change, activity logging are transactional.

**Concurrency:** Optimistic concurrency on `task_id`. Status changes are serialized per task.

**Cross-aggregate references:** References Deal/Document/Client/Property (related entity — identity only). References User (assignee — identity only).

**Lifecycle/deletion:** Cancellation → soft delete. Completed tasks retained per policy.

**Tenant ownership:** Tenant-scoped.

**Event publication:** TaskCreated, TaskAssigned, TaskCompleted, ActivityLogged, ReminderCreated, TaskEscalated.

---

### A-25 — Integration Adapter Aggregate

**Aggregate root:** IntegrationAdapter (`integration_id`)

**Owned entities:** None

**Owned value objects:**
- IntegrationStatus, ExternalCredential

**Identity:** `integration_id`

**Invariants:**
- Integration credentials are tenant-scoped.
- External data is treated as untrusted until validated.

**Transactional consistency:** Adapter configuration, credential management, sync record creation are transactional.

**Concurrency:** Optimistic concurrency on `integration_id`.

**Cross-aggregate references:** References Deal/Document/Property (sync targets — identity only).

**Lifecycle/deletion:** Deactivation → soft delete. Credentials rotated per security policy.

**Tenant ownership:** Tenant-scoped.

**Event publication:** IntegrationOnboarded, ExternalDataSynced, WebhookHandled, EventPublished, CredentialUpdated.

---

### A-26 — Feature Flag Aggregate

**Aggregate root:** FeatureFlag (`feature_flag_id`)

**Owned entities:** None

**Owned value objects:** FlagState

**Identity:** `feature_flag_id`

**Invariants:**
- A feature flag belongs to exactly one tenant/organization.

**Transactional consistency:** Flag creation/update is transactional.

**Concurrency:** Optimistic concurrency on `feature_flag_id`.

**Cross-aggregate references:** Referenced by AutomationRule (identity only).

**Lifecycle/deletion:** Soft delete.

**Tenant ownership:** Tenant-scoped.

**Event publication:** FeatureFlagChanged.

---

### A-27 — Audit Record Aggregate

**Aggregate root:** AuditRecord (`audit_record_id`)

**Owned entities:** None

**Owned value objects:**
- AuditEventType, AuditSubject

**Identity:** `audit_record_id`

**Invariants:**
- An audit record is immutable once written.
- Every audit record references a tenant (or platform-level for cross-tenant admin actions).

**Transactional consistency:** Audit record writing is transactional (append-only).

**Concurrency:** Append-only; no updates. Concurrency handled by insert serialization.

**Cross-aggregate references:** References any domain record (subject — identity only).

**Lifecycle/deletion:** Never deleted (immutable audit trail). Retained per legal hold.

**Tenant ownership:** Tenant-scoped (platform admin records may be cross-tenant but audited).

**Event publication:** AuditRecordWritten (platform-level, via S5).

---

## 4. Cross-Aggregate Reference Summary

| Aggregate | References (identity only) |
|-----------|---------------------------|
| User | None (platform-level) |
| Organization | Tenant, User (via membership) |
| Tenant | Organization |
| Client | Organization/User (owner) |
| Counterparty | Organization/User (owner) |
| Relationship | User, Client/Counterparty |
| Property | Organization/User (owner) |
| Listing | Property |
| Deal | Client/Counterparty, Property, Document, FinancialIntent |
| Document | Deal, Organization/User (owner) |
| ExtractedData | Document |
| FinancialIntent | Deal, LedgerEntry |
| LedgerEntry | FinancialIntent, Deal |
| TaxRegime | Organization |
| ComplianceCheckResult | Deal |
| RiskScore | Deal |
| ProcessDefinition | None |
| WorkflowTemplate | ProcessDefinition |
| AutomationRule | Task, Notification |
| AIAgent | AIPolicy, Document, Deal (context) |
| AIPolicy | None |
| KnowledgeArticle | Document, Deal |
| Metric | Deal, LedgerEntry |
| Notification | User |
| Task | Deal/Document/Client/Property, User |
| IntegrationAdapter | Deal/Document/Property |
| FeatureFlag | None |
| AuditRecord | Any domain record |

No cross-aggregate transactional coupling: each aggregate is its own consistency boundary. Cross-aggregate operations use domain events (saga-like orchestration via S6 Workflow Engine) rather than distributed transactions.

---

## 5. Aggregate Size Validation

| Aggregate | Owned Entities | Size Assessment |
|-----------|---------------|-----------------|
| User | 3 (Credential, Session, RecoveryToken) | Small ✓ |
| Organization | 4 (Team, Membership, Invitation, Delegation) | Medium ✓ |
| Deal | 2 (DealParty, DealWorkflowInstance) | Medium ✓ |
| Document | 1 (DocumentVersion) | Small ✓ |
| Relationship | 1 (Interaction) | Small ✓ |
| Property | 2 (Listing, CadastralReference) | Small ✓ |
| AIAgent | 2 (AIAction, AIApprovalGate) | Medium ✓ |
| Task | 2 (Activity, Reminder) | Small ✓ |
| All others | 0–1 | Small ✓ |

No oversized aggregates. All aggregates are within transactional consistency bounds.

---

## 6. Deletion Policy Summary

| Aggregate | Deletion Policy | Rationale |
|-----------|----------------|-----------|
| User | Soft delete | Account recovery and audit |
| Organization | Soft delete | Data retention, audit |
| Tenant | Soft delete, hard after retention | Legal hold |
| Client/Counterparty | Soft delete | Transaction references |
| Deal | Soft delete | Legal/tax retention |
| Document | Soft delete (archive) | Legal evidence |
| LedgerEntry | Never delete (reverse only) | Accounting immutability |
| AuditRecord | Never delete (immutable) | Compliance |
| All others | Soft delete | Standard |

---

## 7. Principles Addressed

RP-003 (Unified Data Model), RP-006 (Transaction Lifecycle Management), RP-007 (Document Management and Intelligence), RP-008 (Financial Accounting), RP-013 (Human Control and Accountability), RP-017 (Security and Tenant Isolation), RP-018 (End-to-End Implementation Traceability).
