# B01 — Domain Inventory (D1–D20)

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B01  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Define all 20 functional domains D1–D20 from Package A A05. For every domain this document specifies: purpose, business capabilities, responsibilities, explicit non-responsibilities, owned concepts and records, business invariants, commands and queries, domain events, dependencies, upstream and downstream interactions, RP-001–RP-018 mapping, related journeys J1–J16, AI autonomy constraints, human approval requirements, and security/tenant isolation requirements.

This inventory prevents overlapping ownership, circular dependencies, generic god-domains, duplicate business logic, and unclear ownership of critical records.

---

## 2. Domain Inventory Summary

| ID | Domain | Classification | Primary Owner Concept | Tenant-Isolated |
|----|--------|---------------|----------------------|-----------------|
| D1 | Identity, Accounts & Access | Core | User identity | No (platform-level) |
| D2 | Organizations, Agencies & Teams | Core | Organization | Yes (per-org tenant) |
| D3 | CRM & Relationship Management | Core | Relationship | Yes |
| D4 | Clients & Counterparties | Core | Client / Counterparty | Yes |
| D5 | Property & Listing Management | Core | Property / Listing | Yes |
| D6 | Deal & Transaction Management | Core | Deal | Yes |
| D7 | Document Management | Core | Document | Yes |
| D8 | Document Intelligence & OCR | Core | Extracted data / Document intelligence | Yes |
| D9 | Financial Accounting | Core | Financial obligation / Ledger entry | Yes |
| D10 | Russian Tax and Regulatory Support | Core | Tax regime / Regulatory requirement | Yes |
| D11 | Business Process Management | Core | Process definition / Workflow template | Yes |
| D12 | Workflow Automation | Core | Automation rule / Trigger | Yes |
| D13 | AI Agents and AI Operations | Core | AI agent / AI action / Approval | Yes |
| D14 | Knowledge Management | Core | Knowledge article / Knowledge graph edge | Yes |
| D15 | Analytics and Reporting | Core | Metric / Report | Yes |
| D16 | Risk Detection and Compliance | Core | Risk score / Compliance result | Yes |
| D17 | Communications and Notifications | Shared Platform | Notification / Message | Yes (scoped) |
| D18 | Tasks, Activities and Calendar | Shared Platform | Task / Activity / Calendar entry | Yes |
| D19 | External Integrations | Core | Integration adapter / External event | Yes (per-tenant credentials) |
| D20 | Platform Administration and Governance | Core | Tenant / Audit query / Feature flag | Yes (platform admin) |

---

## 3. Detailed Domain Definitions

### D1 — Identity, Accounts & Access

**Purpose:** User authentication, account lifecycle, sessions, MFA, password management, profile.

**Business capabilities:**
- User registration and account lifecycle
- Authentication (login/logout), session management
- MFA (multi-factor authentication)
- Password management and account recovery
- User profile management

**Responsibilities:**
- Authenticate users and issue access tokens
- Manage user account state (active, locked, recovered, deactivated)
- Enforce MFA policy
- Maintain user profile independent of any organization

**Explicit non-responsibilities:**
- Does NOT manage organization membership (D2)
- Does NOT manage tenant provisioning (D20)
- Does NOT authorize access to business data (S7 / D2)
- Does NOT manage roles within organizations (D2 / S7)

**Owned concepts and records:** User account, credentials, session, MFA device, recovery token, user profile.

**Business invariants:**
- A user account exists independently of any organization membership.
- A user may have at most one active session per device/context (platform policy).
- MFA enrollment is optional but enforced when required by organization policy.

**Commands:** RegisterUser, AuthenticateUser, RefreshSession, LogoutUser, EnableMFA, DisableMFA, ResetPassword, UpdateProfile, DeactivateAccount.

**Queries:** GetUserProfile, GetSession, IsUserAuthenticated, GetMFAStatus.

**Domain events:** UserRegistered, UserAuthenticated, SessionExpired, MFAEnabled, MFADisabled, PasswordReset, AccountDeactivated.

**Dependencies:** None (platform foundation). Consumed by D2, S7.

**Upstream/downstream:** Upstream to all domains (authentication prerequisite). Downstream: none.

**RP mapping:** RP-001, RP-002, RP-003, RP-017.

**Related journeys:** J1 (step 1–2).

**AI autonomy constraints:** AI cannot authenticate on behalf of a user (L5 human-only). AI may not manage sessions or credentials.

**Human approval requirements:** Account deactivation requires human (admin) approval.

**Security/tenant isolation:** Platform-level (not tenant-scoped). User identity is global; tenant scope is applied via membership (D2).

---

### D2 — Organizations, Agencies & Teams

**Purpose:** Organization lifecycle, team lifecycle, membership, invitations, delegation, tenant mapping.

**Business capabilities:**
- Organization creation and onboarding (tax regime, legal form)
- Team formation within an organization
- Membership management (user ↔ organization)
- Invitations (org admin invites user → membership with role)
- Role assignment within organization/team
- Delegation (time-bound, revocable)
- Organization → tenant mapping (1:1 for data isolation)

**Responsibilities:**
- Create and manage organizations
- Manage organization lifecycle (active, suspended, archived)
- Create and manage teams within organizations
- Manage memberships, roles, invitations
- Map each organization to exactly one tenant

**Explicit non-responsibilities:**
- Does NOT manage user authentication (D1)
- Does NOT own client/property/deal data (D4/D5/D6)
- Does NOT enforce tenant isolation directly (enforced by G/C via tenant mapping)
- Does NOT manage workspace lifecycle independently (A04 model; workspace is a container concept)

**Owned concepts and records:** Organization, team, membership, invitation, role, delegation, tenant mapping.

**Business invariants:**
- An organization maps to exactly one tenant for data isolation (RP-017).
- A team belongs to exactly one organization.
- Team membership implies organization membership.
- A user can belong to multiple organizations simultaneously.
- Each membership has exactly one role within that organization.

**Commands:** CreateOrganization, UpdateOrganization, SuspendOrganization, ArchiveOrganization, CreateTeam, UpdateTeam, DeleteTeam, InviteUser, AcceptInvitation, RejectInvitation, AssignRole, CreateDelegation, RevokeDelegation, MapOrganizationToTenant.

**Queries:** GetOrganization, GetTeams, GetMemberships, GetInvitations, GetUserOrganizations, GetTenantForOrganization.

**Domain events:** OrganizationCreated, OrganizationUpdated, OrganizationSuspended, OrganizationArchived, TeamCreated, TeamDeleted, MembershipCreated, MembershipUpdated, InvitationSent, InvitationAccepted, DelegationCreated, DelegationRevoked.

**Dependencies:** D1 (user identity), A04 model.

**Upstream/downstream:** Upstream to all tenant-isolated domains (provides tenant mapping). Downstream: D1.

**RP mapping:** RP-001, RP-002, RP-004, RP-017.

**Related journeys:** J1 (variation: agency-affiliated), J2, J3.

**AI autonomy constraints:** AI cannot create organizations or invite users (business consequential, L2 preparation max; human approves). AI may suggest team structures.

**Human approval requirements:** Organization creation, membership role changes, delegation creation require human approval.

**Security/tenant isolation:** Defines the organization→tenant mapping that underpins all tenant isolation. No implicit cross-organization access.

---

### D3 — CRM & Relationship Management

**Purpose:** Manage clients, counterparties, relationships, interactions, relationship history, relationship stages.

**Business capabilities:**
- Relationship tracking between users and clients/counterparties
- Interaction logging (calls, meetings, messages)
- Relationship stage progression
- Relationship ownership (which agent owns which relationship)
- Relationship graph (client ↔ counterparty ↔ property ↔ deal)

**Responsibilities:**
- Track relationship state and stage
- Log interactions
- Maintain relationship ownership
- Surface relationship history

**Explicit non-responsibilities:**
- Does NOT own client/counterparty records (D4 owns the record; D3 owns the relationship layer)
- Does NOT manage deals (D6)
- Does NOT manage properties (D5)
- Does NOT manage documents (D7)

**Owned concepts and records:** Relationship, interaction, relationship stage, relationship ownership, interaction history.

**Business invariants:**
- A relationship is always between a user (agent) and a client/counterparty.
- Relationship ownership is exclusive within an organization (one owning agent).
- Relationship stage progression follows D4 client lifecycle.

**Commands:** CreateRelationship, UpdateRelationshipStage, LogInteraction, AssignRelationshipOwner, GetRelationshipHistory, EndRelationship.

**Queries:** GetRelationship, GetInteractions, GetRelationshipStage, GetRelationshipsForClient, GetRelationshipsForUser.

**Domain events:** RelationshipCreated, RelationshipStageChanged, InteractionLogged, RelationshipOwnerAssigned, RelationshipEnded.

**Dependencies:** D1, D2 (ownership), D4 (clients/counterparties).

**Upstream/downstream:** Upstream: D1, D2, D4. Downstream: D4, D6.

**RP mapping:** RP-001, RP-003, RP-004.

**Related journeys:** J4, J5, J6, J8, J10, J15.

**AI autonomy constraints:** AI may recommend next relationship actions (L1). AI may draft interaction summaries (L2 preparation; human reviews).

**Human approval requirements:** Relationship ownership transfer requires human approval.

**Security/tenant isolation:** Tenant-isolated. Relationships visible only within the owning organization's tenant.

---

### D4 — Clients & Counterparties

**Purpose:** Client and counterparty management as transaction parties. Client onboarding, counterparty identification, role in transaction (buyer/seller/landlord/tenant), document signing parties.

**Business capabilities:**
- Client onboarding and record management
- Counterparty identification and record management
- Party-role assignment in transactions (buyer, seller, landlord, tenant, etc.)
- Client qualification status management
- Client preferences and needs tracking

**Responsibilities:**
- Create and manage client/counterparty records
- Assign party roles in transactions
- Manage client qualification status
- Track client preferences, budget, timeline

**Explicit non-responsibilities:**
- Does NOT manage relationships/interactions (D3)
- Does NOT manage deals (D6)
- Does NOT manage properties (D5)
- Does NOT manage documents (D7)

**Owned concepts and records:** Client, counterparty, party-role assignment, client qualification status, client preferences.

**Business invariants:**
- A client or counterparty is owned by an organization (or individual user when unaffiliated).
- A client can have multiple party roles across different deals.
- Client qualification status follows a defined lifecycle (lead → qualified → active → disqualified).
- Client ↔ contact distinction: a client is a transaction party; a contact is a person within a client organization (D3/D4 boundary).

**Commands:** CreateClient, UpdateClient, QualifyClient, DisqualifyClient, CreateCounterparty, UpdateCounterparty, AssignPartyRole, SetClientPreferences.

**Queries:** GetClient, GetCounterparty, GetClientsForOrganization, GetClientsByQualificationStatus, GetPartyRolesForDeal.

**Domain events:** ClientCreated, ClientQualified, ClientDisqualified, CounterpartyCreated, PartyRoleAssigned.

**Dependencies:** D3 (CRM), D2 (ownership), D10 (regulatory KYC).

**Upstream/downstream:** Upstream: D1, D2, D3, D10. Downstream: D3, D6.

**RP mapping:** RP-001, RP-003, RP-004, RP-009.

**Related journeys:** J4, J5, J8, J9.

**AI autonomy constraints:** AI may suggest client qualification (L2 preparation; compliance officer approves). AI cannot onboard a client autonomously (regulatory).

**Human approval requirements:** Client qualification/re-qualification requires human (agent/manager) approval. KYC checks require human review (D10).

**Security/tenant isolation:** Tenant-isolated. Client records visible only within owning organization's tenant. Personal clients for independent realtors in personal tenant.

---

### D5 — Property & Listing Management

**Purpose:** Property records, cadastral data, listings, property matching. Distinct: Property (the real estate asset) vs Listing (market representation).

**Business capabilities:**
- Property intake and record management
- Cadastral number management (Russian cadastral identity)
- Listing creation and publication status
- Property status management
- Matching criteria management
- Listing publication coordination (portals via D19)

**Responsibilities:**
- Create and manage property records
- Manage cadastral data and property rights references
- Create and manage listings (market representation of a property)
- Track listing publication status
- Manage property-to-client matching criteria

**Explicit non-responsibilities:**
- Does NOT own clients (D4)
- Does NOT manage deals (D6) — though property is referenced by deals
- Does NOT manage documents (D7) — though ownership docs are linked
- Property ≠ Listing: property is the asset; listing is its market representation

**Owned concepts and records:** Property, cadastral reference, property rights, listing, listing publication status, matching criteria, property status.

**Business invariants:**
- A property is owned by an organization (or individual user).
- A property has exactly one cadastral reference (where applicable in Russia).
- A listing references exactly one property.
- A property can have multiple listings (e.g., sale + rental) but only one active listing per market channel.
- Property ≠ Listing is never conflated.

**Commands:** CreateProperty, UpdateProperty, SetCadastralReference, CreateListing, UpdateListing, PublishListing, UnpublishListing, SetPropertyStatus, DefineMatchingCriteria.

**Queries:** GetProperty, GetListing, GetPropertiesForOrganization, GetListingsByStatus, GetMatchingProperties.

**Domain events:** PropertyCreated, PropertyUpdated, ListingCreated, ListingPublished, ListingUnpublished, PropertyStatusChanged, CadastralReferenceSet.

**Dependencies:** D2 (ownership), D10 (regulatory), D19 (portal integration).

**Upstream/downstream:** Upstream: D1, D2, D10, D19. Downstream: D6, D8.

**RP mapping:** RP-001, RP-003, RP-005, RP-009.

**Related journeys:** J7, J8.

**AI autonomy constraints:** AI may suggest property matches (L1 recommendation; agent selects). AI may extract property fields from documents (L2 preparation; human reviews).

**Human approval requirements:** Listing publication requires human (agent) approval. Cadastral data entry requires human verification.

**Security/tenant isolation:** Tenant-isolated. Properties and listings visible only within owning organization's tenant.

---

### D6 — Deal & Transaction Management

**Purpose:** Deal lifecycle, stages, negotiation, coordination, completion. Distinct: Deal ≠ Task or Workflow (deal is the transaction; tasks/workflows support it).

**Business capabilities:**
- Deal creation and record management
- Deal stage progression (initiation → verification → mortgage → registration → closing)
- Deal workflow instantiation (from D11 templates)
- Transaction party assignment (client, counterparty, agents)
- Transaction coordination
- Deal completion and post-transaction state

**Responsibilities:**
- Create and manage deal records
- Enforce deal stage transitions
- Instantiate deal workflows
- Track deal parties and their roles
- Coordinate transaction completion

**Explicit non-responsibilities:**
- Does NOT manage tasks independently (D18/S3) — though deal creates tasks
- Does NOT manage workflow definitions (D11) — though deal uses templates
- Does NOT manage documents (D7) — though documents link to deals
- Does NOT manage financial posting (D9) — though deal generates financial intent

**Owned concepts and records:** Deal, deal stage, deal party assignment, deal workflow instance, deal state, transaction participants.

**Business invariants:**
- A deal has exactly one lifecycle state at any time.
- Deal stage transitions follow the defined state machine (B06).
- A deal requires at least one client party and one property reference.
- Deal completion requires all preconditions (documents verified, compliance cleared, financial intent recorded).
- Deal ≠ Task: a task supports a deal but is not the deal itself.

**Commands:** CreateDeal, UpdateDeal, AdvanceDealStage, AssignDealParty, InstantiateDealWorkflow, CompleteDeal, CancelDeal, ReopenDeal.

**Queries:** GetDeal, GetDealsForOrganization, GetDealsByStage, GetDealParties, GetDealWorkflowState.

**Domain events:** DealCreated, DealStageAdvanced, DealPartyAssigned, DealWorkflowInstantiated, DealCompleted, DealCancelled, DealReopened.

**Dependencies:** D3, D4, D5, D7 (documents), D8 (OCR), D9 (accounting), D10 (regulatory), D11 (BPM), D12 (automation), D16 (risk).

**Upstream/downstream:** Upstream: D1, D2, D3, D4, D5, D7, D10, D11. Downstream: D7, D8, D9, D10, D16.

**RP mapping:** RP-001, RP-003, RP-004, RP-005, RP-006, RP-007, RP-008, RP-009.

**Related journeys:** J9, J10, J11, J12, J13, J14.

**AI autonomy constraints:** AI may prepare deal documents (L2; human approves). AI may score deal risk (L2; compliance officer reviews). AI cannot complete a deal or move money (L5 human-only).

**Human approval requirements:** Deal stage advancement (certain stages), deal completion, party assignment changes require human approval.

**Security/tenant isolation:** Tenant-isolated. Deals visible only within owning organization's tenant. Cross-organization deal sharing via explicit agreement (D2/D20).

---

### D7 — Document Management

**Purpose:** Document intake, storage, versioning, lifecycle, promotion. Lifecycle: UPLOADED → VALIDATED → ACCEPTED → PROCESSING → ANALYZED → READY → ROUTED → ARCHIVED.

**Business capabilities:**
- Document upload and storage
- Document versioning
- Document lifecycle state management
- Document access control
- Document promotion (routing to deal/client/property)
- Document archive

**Responsibilities:**
- Manage document records and versions
- Enforce document lifecycle state transitions
- Control document access
- Route documents to business objects (deals, clients, properties)

**Explicit non-responsibilities:**
- Does NOT perform OCR/extraction (D8)
- Does NOT classify documents (D8) — though D7 stores classification results
- Does NOT manage document intelligence (D8)
- Document ≠ Extracted data: D7 manages the document; D8 manages extracted data

**Owned concepts and records:** Document, document version, document lifecycle state, document access grant, document-storage reference.

**Business invariants:**
- A document has exactly one lifecycle state at any time.
- Document lifecycle transitions follow the defined state machine (B06).
- A document is owned by an organization (or individual user).
- Document versions are immutable; new versions create new records.
- Document ≠ Extracted data is never conflated.

**Commands:** UploadDocument, NewDocumentVersion, ValidateDocument, AcceptDocument, RouteDocument, ArchiveDocument, RestoreDocument, GrantDocumentAccess, RevokeDocumentAccess.

**Queries:** GetDocument, GetDocumentVersions, GetDocumentsForDeal, GetDocumentsByLifecycleState, GetDocumentAccessGrants.

**Domain events:** DocumentUploaded, DocumentVersioned, DocumentValidated, DocumentAccepted, DocumentRouted, DocumentArchived, DocumentAccessGranted, DocumentAccessRevoked.

**Dependencies:** D1, D2 (tenant), D6 (deal context), D8 (OCR feedback loop).

**Upstream/downstream:** Upstream: D1, D2, D6, D8. Downstream: D8, D6.

**RP mapping:** RP-001, RP-003, RP-004, RP-006, RP-007.

**Related journeys:** J7, J10, J11, J14.

**AI autonomy constraints:** AI may process documents (L2 preparation; human reviewer approves). AI cannot route or archive documents autonomously for consequential documents.

**Human approval requirements:** Document validation/acceptance requires human reviewer (D8 review routes). Document routing to a deal requires human confirmation.

**Security/tenant isolation:** Tenant-isolated. Document access controlled by organization/role (S7). Cross-organization document sharing via explicit agreement.

---

### D8 — Document Intelligence & OCR

**Purpose:** OCR processing, document classification, data extraction, verification, ДКП→contract normalization. Distinct: Document ≠ Extracted data.

**Business capabilities:**
- OCR text extraction (Tesseract 5, CPU-only, rus+eng)
- Document type classification
- Field extraction from documents
- ДКП→contract normalization (Russian contract standard)
- Verification routing and human review
- Extracted data management (separate from document)

**Responsibilities:**
- Extract text from documents via OCR
- Classify document type
- Extract structured fields
- Normalize ДКП to contract representation
- Route extracted data for human verification
- Manage extracted data records (distinct from document records)

**Explicit non-responsibilities:**
- Does NOT manage document storage/lifecycle (D7)
- Does NOT make legal determinations (D10/D16)
- Does NOT execute transactions (D6)
- Document ≠ Extracted data: D8 produces extracted data; D7 owns the document

**Owned concepts and records:** OCR result, document classification, extracted field, extracted data record, verification status, ДКП normalization result.

**Business invariants:**
- Every OCR result references exactly one document version.
- Extracted data is versioned and linked to the source document.
- ДКП→contract normalization produces a normalized contract representation, not a legal determination.
- Low-confidence extraction requires human review.

**Commands:** ProcessOCR, ClassifyDocument, ExtractFields, NormalizeДКП, SubmitForVerification, ApproveExtraction, RejectExtraction, GetExtractedData.

**Queries:** GetOCRResult, GetDocumentClassification, GetExtractedFields, GetVerificationStatus, GetExtractedDataForDocument.

**Domain events:** OCRCompleted, DocumentClassified, FieldsExtracted, ДКПNormalized, ExtractionSubmittedForVerification, ExtractionApproved, ExtractionRejected.

**Dependencies:** D7 (documents), LLM provider (external), OCRNode (external platform service).

**Upstream/downstream:** Upstream: D7. Downstream: D7 (verification feedback), D6 (deal context), D16 (risk checks).

**RP mapping:** RP-001, RP-003, RP-007, RP-012.

**Related journeys:** J7, J11.

**AI autonomy constraints:** AI document processing is L2 preparation — human reviewer must approve before extraction is trusted. AI classification is L1/L2 — human confirms.

**Human approval requirements:** Consequential extraction approval requires human reviewer. ДКП normalization requires human legal review (L-004 pending).

**Security/tenant isolation:** Tenant-isolated. Extracted data inherits the tenant of its source document.

---

### D9 — Financial Accounting

**Purpose:** Ledger, posting rules, financial intent, tenant-level accounting. Distinct: Financial obligation ≠ Payment execution.

**Business capabilities:**
- Chart of accounts management
- Posting rules management (deterministic, auditable)
- Financial intent persistence (deal financial intent: commission, deposit, expenses)
- Ledger entry creation (tenant-level)
- Reconciliation (bank data matching)
- Financial statement generation

**Responsibilities:**
- Manage chart of accounts per tenant
- Apply posting rules to financial intents
- Create tenant-level ledger entries
- Reconcile ledger with bank notifications
- Generate financial reports

**Explicit non-responsibilities:**
- Does NOT execute money movement (D19/bank integrations; L5 human-only)
- Does NOT manage deals (D6) — though deals generate financial intent
- Does NOT manage tax computation (D10) — though D9 uses tax regimes
- Financial obligation ≠ Payment execution: D9 records obligations; payment execution is external via D19

**Owned concepts and records:** Chart of accounts, posting rule, financial intent, ledger entry, reconciliation record, financial statement.

**Business invariants:**
- All ledger entries are tenant-scoped (RP-017).
- Posting rules are deterministic: same input → same ledger entries.
- Financial intent requires human approval before posting (RP-012, RP-013).
- A ledger entry is immutable once posted (reversal via correcting entry, not deletion).
- Financial obligation ≠ Payment execution is never conflated.

**Commands:** CreateFinancialIntent, ApproveFinancialIntent, ApplyPostingRule, CreateLedgerEntry, ReverseLedgerEntry, ReconcileLedger, GenerateFinancialStatement, ConfigureChartOfAccounts.

**Queries:** GetLedgerEntries, GetFinancialIntent, GetPostingRules, GetReconciliationStatus, GetFinancialStatement.

**Domain events:** FinancialIntentCreated, FinancialIntentApproved, LedgerEntryCreated, LedgerEntryReversed, ReconciliationCompleted, FinancialStatementGenerated.

**Dependencies:** D6 (deal context), D2 (tenant/organization), D10 (tax regimes), D19 (bank integrations).

**Upstream/downstream:** Upstream: D1, D2, D6, D10, D19. Downstream: D15 (analytics), D16 (risk).

**RP mapping:** RP-001, RP-003, RP-008, RP-017.

**Related journeys:** J12, J14.

**AI autonomy constraints:** AI may prepare financial intent (L2 preparation; human approves before posting). AI cannot post ledger entries autonomously. AI cannot initiate money movement (L5 prohibited).

**Human approval requirements:** Financial intent approval before posting requires human (accountant/manager). Posting rule changes require human approval.

**Security/tenant isolation:** Tenant-level accounting. Ledger entries visible only within the tenant. Cross-tenant financial access prohibited.

---

### D10 — Russian Tax and Regulatory Support

**Purpose:** Tax regimes, regulatory checks, reporting, compliance. Russian market only. Legal assumptions L-001–L-007 pending specialist validation.

**Business capabilities:**
- Tax regime management (Russian tax regimes)
- Regulatory requirement tracking
- Compliance checking (deal-level)
- Regulatory reporting (to authorities where required)
- Regulation update management (Rosreestr, FNS, Minfin)

**Responsibilities:**
- Manage tax regimes per organization/tenant
- Track regulatory requirements applicable to real estate transactions
- Perform compliance checks on deals
- Generate regulatory reports
- Track regulation updates

**Explicit non-responsibilities:**
- Does NOT provide legal advice (platform supports checks; legal conclusions require specialist validation)
- Does NOT execute regulatory filings (L5 human-only; external via D19)
- Does NOT determine tax liability (computes based on configured regimes; human validates)
- Does NOT invent legal requirements

**Owned concepts and records:** Tax regime, regulatory requirement, compliance check result, regulatory report, regulation update, legal assumption (L-001–L-007).

**Business invariants:**
- Tax regime configuration is per organization/tenant.
- Compliance check results are advisory, not legal conclusions.
- Regulatory reporting requires human review before submission (L5).
- Legal assumptions L-001–L-007 are marked pending specialist validation.

**Commands:** ConfigureTaxRegime, TrackRegulatoryRequirement, RunComplianceCheck, GenerateRegulatoryReport, RecordRegulationUpdate, RecordLegalAssumption.

**Queries:** GetTaxRegime, GetComplianceStatus, GetRegulatoryReports, GetPendingLegalAssumptions.

**Domain events:** TaxRegimeConfigured, ComplianceCheckPerformed, RegulatoryReportGenerated, RegulationUpdateRecorded, LegalAssumptionRecorded.

**Dependencies:** D6 (deals), D9 (accounting), external regulation sources.

**Upstream/downstream:** Upstream: D1, D2, D6, D9. Downstream: D6, D9, D16.

**RP mapping:** RP-001, RP-003, RP-009.

**Related journeys:** J5, J13.

**AI autonomy constraints:** AI may flag regulatory issues (L1/L2 preparation). AI cannot file regulatory reports or make legal determinations (L5 human-only).

**Human approval requirements:** Regulatory report submission requires human (compliance officer). Legal conclusions require specialist validation.

**Security/tenant isolation:** Tenant-isolated. Compliance results scoped to the tenant's organization.

**Legal validation:** L-001–L-007 from Package A A12 recorded as unresolved validation dependencies in B17.

---

### D11 — Business Process Management

**Purpose:** Process definitions, workflow templates, automation design, stage definitions, role assignments, SLA definitions.

**Business capabilities:**
- Process definition management
- Workflow template management
- Stage definition management
- Role assignment within processes
- SLA definition management

**Responsibilities:**
- Define business processes (e.g., deal workflow)
- Create workflow templates
- Define process stages and transitions
- Assign roles to process steps
- Define SLAs for process steps

**Explicit non-responsibilities:**
- Does NOT execute workflows (S6 Workflow Engine executes; D11 defines)
- Does NOT manage deal instances (D6) — though deals use D11 templates
- Does NOT manage automation triggers (D12) — though D12 uses D11 definitions

**Owned concepts and records:** Process definition, workflow template, stage definition, role assignment, SLA definition.

**Business invariants:**
- A process definition has at least one stage.
- A workflow template is derived from a process definition.
- SLA definitions are associated with process stages.

**Commands:** CreateProcessDefinition, UpdateProcessDefinition, CreateWorkflowTemplate, DefineStage, AssignRoleToStage, DefineSLA, ActivateTemplate, DeactivateTemplate.

**Queries:** GetProcessDefinition, GetWorkflowTemplates, GetStagesForProcess, GetSLAForStage.

**Domain events:** ProcessDefinitionCreated, WorkflowTemplateCreated, StageDefined, SLADefined, TemplateActivated.

**Dependencies:** D6 (deal lifecycle uses templates), D12 (automation uses definitions).

**Upstream/downstream:** Upstream: D1, D2. Downstream: D6, D12, S6.

**RP mapping:** RP-001, RP-003, RP-006, RP-014.

**Related journeys:** J9, J10, J16.

**AI autonomy constraints:** AI may suggest process templates (L1). AI cannot activate or modify process definitions autonomously (business consequential).

**Human approval requirements:** Process definition activation/deactivation requires human (process owner/manager).

**Security/tenant isolation:** Tenant-isolated. Process templates scoped to organization/tenant.

---

### D12 — Workflow Automation

**Purpose:** Trigger-based automation, task creation, escalation, recovery, feature-flagged activation.

**Business capabilities:**
- Event-triggered actions
- Automatic task creation (via D18/S3)
- Escalation on SLA breach
- Error recovery
- Feature-flagged activation (block-005: automation feature flags default OFF)

**Responsibilities:**
- Evaluate trigger conditions against events
- Create tasks automatically
- Escalate overdue items
- Recover from automation errors
- Manage feature flags for automation

**Explicit non-responsibilities:**
- Does NOT define workflows (D11) — though D12 executes D11-triggered automation
- Does NOT manage tasks independently (D18/S3) — though D12 creates tasks
- Does NOT send notifications directly (D17/S2) — though D12 triggers notifications
- Rule-based deterministic automation (distinct from D13 AI agents)

**Owned concepts and records:** Automation rule, trigger condition, automation execution, feature flag, escalation record, recovery record.

**Business invariants:**
- Automation rules are deterministic and rule-based (not AI-driven).
- Automation is feature-flagged; inactive when flags are OFF.
- Automation actions respect tenant boundaries.
- D12 (rule-based) ≠ D13 (AI-based) — complementary, never conflated.

**Commands:** CreateAutomationRule, UpdateAutomationRule, EnableAutomation, DisableAutomation, ExecuteAutomationRule, EscalateItem, RecoverFromError, SetFeatureFlag.

**Queries:** GetAutomationRules, GetAutomationExecutions, GetFeatureFlags, GetEscalations.

**Domain events:** AutomationRuleCreated, AutomationRuleExecuted, TaskAutoCreated, EscalationTriggered, FeatureFlagChanged.

**Dependencies:** D11 (BPM), D17 (notifications), D18 (tasks), S8 (event mechanisms).

**Upstream/downstream:** Upstream: D1, D2, D6, D11. Downstream: D17, D18.

**RP mapping:** RP-001, RP-003, RP-006, RP-008, RP-012, RP-014.

**Related journeys:** J4, J6, J10, J16.

**AI autonomy constraints:** D12 is rule-based automation (L3/L4 within policy). D13 AI agents are separate. D12 cannot make AI-driven decisions.

**Human approval requirements:** Automation rule creation/editing requires human (process owner). Feature flag changes require human (org admin).

**Security/tenant isolation:** Tenant-isolated. Automation rules scoped to organization/tenant.

---

### D13 — AI Agents and AI Operations

**Purpose:** AI agents, tools, autonomy levels, human approval, audit. Distinct from D12 (rule-based automation).

**Business capabilities:**
- AI agent orchestration
- Tool authorization for AI agents
- Autonomy level enforcement (L0–L5)
- Human approval gates for AI actions
- Confidence scoring and uncertainty flagging
- Risk classification of AI actions
- Audit of AI actions

**Responsibilities:**
- Orchestrate AI agents across domains
- Enforce autonomy level boundaries
- Manage human approval gates for AI actions
- Audit all AI actions
- Classify AI action risk levels

**Explicit non-responsibilities:**
- Does NOT execute money movement (L5 prohibited — ADR-P0.6-A-008)
- Does NOT make legal judgments (L5 prohibited)
- Does NOT file regulatory reports (L5 prohibited)
- Does NOT notarize documents (L5 prohibited)
- D13 (AI) ≠ D12 (rule-based automation) — never conflated
- AI does not receive implicit domain authority merely because it can execute a technical operation

**Owned concepts and records:** AI agent, AI action, autonomy level, approval gate, confidence score, risk classification, AI audit record, AI policy.

**Business invariants:**
- Every AI action has an assigned autonomy level (L0–L5).
- L5 actions are prohibited for AI (money movement, legal judgments, regulatory filings, notarization).
- Every consequential AI action requires human approval before or after execution.
- Every AI action is auditable and attributable to user/organization.
- AI context is scoped to user's current workspace/organization/tenant.

**Commands:** InvokeAIAgent, AuthorizeAITool, SetAutonomyLevel, RequestAIApproval, ApproveAIAction, RejectAIAction, SetAIPolicy, GetAIAuditRecord.

**Queries:** GetAIAgents, GetAIPendingApprovals, GetAIAuditTrail, GetAIPolicy, GetAIConfidence.

**Domain events:** AIActionProposed, AIActionApproved, AIActionRejected, AIActionExecuted, AIAuditRecorded, AIPolicyChanged.

**Dependencies:** D7, D8, D14 (knowledge), LLM provider (external), A07 model, S12 (AI context).

**Upstream/downstream:** Upstream: D1, D2, D7, D8, D14. Downstream: D7, D8, D9, D16.

**RP mapping:** RP-001, RP-003, RP-007, RP-008, RP-010, RP-011, RP-012, RP-013, RP-017.

**Related journeys:** J8, J11, J12.

**AI autonomy constraints:** Defined by L0–L5 model and G1–G5 gates. L5 prohibitions enforced at platform level.

**Human approval requirements:** High/critical risk AI actions require human approval before execution (G1–G5).

**Security/tenant isolation:** AI context scoped to tenant. Cross-tenant AI data access prohibited.

---

### D14 — Knowledge Management

**Purpose:** Knowledge base, retrieval, grounding, graph. Document-to-knowledge sync.

**Business capabilities:**
- Knowledge ingestion
- Document-to-knowledge sync (via D7/D8 events)
- Knowledge retrieval (semantic/keyword)
- Grounding for AI agents
- Knowledge graph management
- Revision tracking

**Responsibilities:**
- Ingest knowledge from documents and deals
- Maintain knowledge graph
- Provide retrieval and grounding for AI
- Track knowledge revisions

**Explicit non-responsibilities:**
- Does NOT manage documents (D7) — though D14 syncs from documents
- Does NOT perform OCR (D8)
- Does NOT manage AI agents (D13) — though D13 uses D14 for context

**Owned concepts and records:** Knowledge article, knowledge graph node, knowledge graph edge, retrieval result, revision record.

**Business invariants:**
- Knowledge is scoped to organization/tenant.
- Document-to-knowledge sync is event-driven (via S8).
- Knowledge revisions are tracked and immutable.

**Commands:** IngestKnowledge, SyncDocumentToKnowledge, QueryKnowledge, CreateKnowledgeEdge, UpdateKnowledgeRevision, GetGroundingContext.

**Queries:** GetKnowledgeArticle, GetKnowledgeGraph, GetGroundingContextForAI, GetRevisions.

**Domain events:** KnowledgeIngested, KnowledgeSynced, KnowledgeEdgeCreated, KnowledgeRevisionCreated.

**Dependencies:** D7, D8, D10, S10 (knowledge retrieval).

**Upstream/downstream:** Upstream: D1, D2, D7, D8. Downstream: D13, S10.

**RP mapping:** RP-001, RP-003, RP-007, RP-010, RP-011.

**Related journeys:** J8 (indirect via AI context).

**AI autonomy constraints:** AI knowledge access is read-only grounding (L1). AI cannot modify knowledge autonomously.

**Human approval requirements:** Knowledge publication to org-wide base requires human (knowledge manager).

**Security/tenant isolation:** Tenant-isolated. Knowledge visible only within the organization's tenant.

---

### D15 — Analytics and Reporting

**Purpose:** Dashboards, metrics, exports, management transparency.

**Business capabilities:**
- Dashboard generation
- Metric computation
- Report generation
- Data export
- Agent performance analysis
- Financial reporting

**Responsibilities:**
- Compute metrics from deal, financial, activity data
- Generate dashboards per organization
- Generate financial and compliance reports
- Export data for management review

**Explicit non-responsibilities:**
- Does NOT manage deals (D6) — though D15 reads deal data
- Does NOT manage financial records (D9) — though D15 reads ledger data
- Does NOT create dashboards for cross-tenant data

**Owned concepts and records:** Metric, dashboard, report, export, analytics snapshot.

**Business invariants:**
- All analytics are tenant-scoped.
- Metric computation is deterministic given the same input data.
- Exports are auditable (who exported what, when).

**Commands:** ComputeMetric, GenerateDashboard, GenerateReport, ExportData, CreateAnalyticsSnapshot.

**Queries:** GetMetric, GetDashboard, GetReport, GetAnalyticsSnapshot.

**Domain events:** MetricComputed, DashboardGenerated, ReportGenerated, DataExported.

**Dependencies:** D6, D9, D17, D18, S11 (reporting service).

**Upstream/downstream:** Upstream: D1, D2, D6, D9. Downstream: none (consumed by users).

**RP mapping:** RP-001, RP-003, RP-008, RP-015.

**Related journeys:** J16.

**AI autonomy constraints:** AI may suggest metrics (L1). AI cannot generate or export reports autonomously (management consequential).

**Human approval requirements:** Report export to external parties requires human approval.

**Security/tenant isolation:** Tenant-isolated. Analytics scoped to organization/tenant.

---

### D16 — Risk Detection and Compliance

**Purpose:** Risk scoring, compliance checking, audit. Ownership risk, minor owners, mortgage, restrictions, deal completeness.

**Business capabilities:**
- Deal risk scoring
- Ownership risk detection
- Minor owner detection
- Mortgage/restriction checks (via D19 Rosreestr)
- Deal completeness checking
- Compliance audit

**Responsibilities:**
- Score deal risk
- Detect ownership risks
- Check for minors, mortgages, restrictions
- Check deal completeness
- Produce compliance results and audit flags

**Explicit non-responsibilities:**
- Does NOT provide legal advice (compliance results are advisory)
- Does NOT execute regulatory filings (L5 human-only)
- Does NOT manage deals (D6) — though D16 scores deals

**Owned concepts and records:** Risk score, compliance result, deal completeness score, audit flag, ownership risk record.

**Business invariants:**
- Risk scores are advisory, not legal conclusions.
- Compliance results require human (compliance officer) review before acting.
- Risk scoring is deterministic given the same inputs.

**Commands:** ScoreDealRisk, CheckOwnershipRisk, CheckDealCompleteness, RecordComplianceResult, RaiseAuditFlag.

**Queries:** GetRiskScore, GetComplianceStatus, GetDealCompletenessScore, GetAuditFlags.

**Domain events:** DealRiskScored, OwnershipRiskDetected, DealCompletenessChecked, ComplianceResultRecorded, AuditFlagRaised.

**Dependencies:** D6, D7, D10, D19 (Rosreestr external).

**Upstream/downstream:** Upstream: D1, D2, D6, D7, D10. Downstream: D6, D9, D15.

**RP mapping:** RP-001, RP-003, RP-006, RP-007, RP-009, RP-011.

**Related journeys:** J10, J13, J14.

**AI autonomy constraints:** AI may score risk (L2 preparation; compliance officer reviews). AI cannot make compliance determinations (L5 for regulatory).

**Human approval requirements:** Compliance clearance for deal completion requires human (compliance officer).

**Security/tenant isolation:** Tenant-isolated. Risk/compliance results scoped to tenant.

**Legal validation:** L-002 (115-ФЗ AML), L-003 (Rosreestr) pending specialist validation (B17).

---

### D17 — Communications and Notifications

**Purpose:** In-platform messaging, notifications, email/integration channels. Shared Platform Capability.

**Business capabilities:**
- In-app notification creation and delivery
- Email notification delivery
- Message threading
- Notification preferences management
- Delivery tracking

**Responsibilities:**
- Create and deliver notifications
- Manage notification preferences
- Track delivery status
- Support message threading

**Explicit non-responsibilities:**
- Does NOT manage tasks (D18) — though D17 notifies about tasks
- Does NOT manage communications content policy (D20 governance)
- Does NOT send notifications cross-tenant

**Owned concepts and records:** Notification, message, delivery status, notification preference, message thread.

**Business invariants:**
- Notifications are scoped to recipient's tenant/organization.
- Delivery status is tracked for every notification.
- Notification preferences are per-user.

**Commands:** CreateNotification, SendEmail, UpdateNotificationPreferences, TrackDelivery, CreateMessageThread.

**Queries:** GetNotifications, GetDeliveryStatus, GetNotificationPreferences.

**Domain events:** NotificationCreated, NotificationDelivered, NotificationFailed, PreferenceUpdated.

**Dependencies:** D1, D2, S2 (notifications service), external email providers.

**Upstream/downstream:** Upstream: D1, D2, D6, D12. Downstream: none (delivery channel).

**RP mapping:** RP-001, RP-002, RP-003.

**Related journeys:** J4, J9, J10.

**AI autonomy constraints:** AI may draft notification content (L1; user sends). AI cannot send notifications autonomously without policy grant.

**Human approval requirements:** Bulk org-wide notifications require human (org admin) approval.

**Security/tenant isolation:** Tenant-isolated. Notifications scoped to recipient's tenant.

---

### D18 — Tasks, Activities and Calendar

**Purpose:** Task lifecycle, activities, calendar, reminders. Shared Platform Capability.

**Business capabilities:**
- Task creation and assignment
- Task status progression
- Activity logging
- Calendar entry management
- Reminder management
- Task escalation

**Responsibilities:**
- Create and manage tasks
- Assign tasks to users
- Track task status
- Log activities related to tasks/deals
- Manage calendar entries and reminders

**Explicit non-responsibilities:**
- Does NOT manage deals (D6) — though tasks relate to deals
- Does NOT manage workflows (D11) — though tasks may be workflow-generated
- Does NOT send notifications directly (D17) — though D18 triggers notifications

**Owned concepts and records:** Task, activity, calendar entry, reminder, task assignment.

**Business invariants:**
- A task has exactly one assignee (owner) and one status at any time.
- Task status follows a defined lifecycle.
- Tasks are scoped to tenant/organization.
- D18 tasks ≠ D11 workflow definitions: tasks are instances; workflows are definitions.

**Commands:** CreateTask, AssignTask, UpdateTaskStatus, LogActivity, CreateCalendarEntry, CreateReminder, EscalateTask, CompleteTask.

**Queries:** GetTask, GetTasksForUser, GetTasksByStatus, GetActivitiesForDeal, GetCalendarEntries.

**Domain events:** TaskCreated, TaskAssigned, TaskCompleted, ActivityLogged, ReminderCreated, TaskEscalated.

**Dependencies:** D1, D2, D6, D12 (automation creates tasks).

**Upstream/downstream:** Upstream: D1, D2, D6, D12. Downstream: D17 (notifications about tasks).

**RP mapping:** RP-001, RP-003, RP-006, RP-014.

**Related journeys:** J4, J6, J9, J10, J15.

**AI autonomy constraints:** AI may create tasks within automation policy (L3/L4). AI cannot assign tasks to users without authorization.

**Human approval requirements:** Task reassignment to another user requires human (assigner) authorization.

**Security/tenant isolation:** Tenant-isolated. Tasks visible within organization/team scope.

---

### D19 — External Integrations

**Purpose:** Integration framework, adapters, event publishing/subscribing. Banks, Rosreestr, notaries, listing portals.

**Business capabilities:**
- Integration onboarding and adapter management
- Bank integration (payment notifications)
- Rosreestr integration (property registration, ownership checks)
- Notary integration (notarization status)
- Listing portal integration (publication)
- Event publishing and webhook handling
- Credential management for external services

**Responsibilities:**
- Manage integration adapters
- Sync data with external systems
- Handle webhooks and external callbacks
- Publish events to external systems
- Manage external credentials

**Explicit non-responsibilities:**
- Does NOT execute money movement (bank integration notifies; D9 records; L5 human-only)
- Does NOT perform legal registrations (Rosreestr provides data; human files)
- Does NOT notarize documents (notary provides status; human executes)
- Does NOT manage integrations cross-tenant

**Owned concepts and records:** Integration adapter, integration configuration, external event, webhook, external credential, sync record.

**Business invariants:**
- Integration credentials are tenant-scoped.
- External data is treated as untrusted until validated.
- Integration actions respect tenant boundaries.

**Commands:** OnboardIntegration, ConfigureAdapter, SyncExternalData, HandleWebhook, PublishEvent, ManageCredential, GetIntegrationStatus.

**Queries:** GetIntegrations, GetAdapterStatus, GetExternalEvents, GetSyncRecords.

**Domain events:** IntegrationOnboarded, ExternalDataSynced, WebhookHandled, EventPublished, CredentialUpdated.

**Dependencies:** A03 boundaries, S8 (event mechanisms), D5 (portals), D9 (banks), D10 (registry).

**Upstream/downstream:** Upstream: D1, D2, D5, D9, D10, D16. Downstream: D9, D16, D5.

**RP mapping:** RP-001, RP-003, RP-009, RP-017.

**Related journeys:** J7, J13, J14.

**AI autonomy constraints:** AI cannot interact with external systems autonomously (L5 for external consequential acts).

**Human approval requirements:** Integration onboarding requires human (org admin). Credential changes require human approval.

**Security/tenant isolation:** Tenant-scoped credentials. No cross-tenant integration data leakage.

---

### D20 — Platform Administration and Governance

**Purpose:** Tenant management, audit trail, admin oversight, feature flags. Core Product Domain.

**Business capabilities:**
- Tenant onboarding and management
- Audit trail viewing and querying
- Feature flag management
- System health monitoring
- Admin oversight (platform admin, org admin, compliance officer, auditor)

**Responsibilities:**
- Onboard and manage tenants
- View and query audit trails
- Manage feature flags (per organization)
- Oversee system health
- Provide admin roles and access

**Explicit non-responsibilities:**
- Does NOT manage business data directly (D2–D19) — though D20 oversees them
- Does NOT enforce tenant isolation (G/C enforces; D20 manages tenant lifecycle)
- Does NOT manage authentication (D1)

**Owned concepts and records:** Tenant, audit query, feature flag, admin role, system health record.

**Business invariants:**
- Tenant lifecycle is managed by platform admin.
- Feature flags are per-organization.
- Audit queries are immutable and auditable.

**Commands:** OnboardTenant, SuspendTenant, ArchiveTenant, QueryAuditTrail, SetFeatureFlag, GetSystemHealth.

**Queries:** GetTenants, GetAuditRecords, GetFeatureFlags, GetSystemHealth.

**Domain events:** TenantOnboarded, TenantSuspended, FeatureFlagChanged, AuditQueryPerformed.

**Dependencies:** All domains (audit), S5 (audit trail), S7 (permissions).

**Upstream/downstream:** Upstream: all domains (generate audit events). Downstream: none (consumed by admins).

**RP mapping:** RP-001, RP-003, RP-015, RP-017, RP-018.

**Related journeys:** J2 (tenant creation), J16.

**AI autonomy constraints:** AI cannot modify tenant configuration or feature flags (admin consequential). AI may view audit trails (read-only).

**Human approval requirements:** Tenant onboarding/suspension requires platform admin. Feature flag changes require org admin.

**Security/tenant isolation:** Platform admin crosses tenants (by design, audited). Org admin scoped to own tenant.

---

## 4. Cross-Domain Overlap Resolution

| Overlap | Resolution |
|---------|-----------|
| D3 (CRM) vs D4 (Clients & Counterparties) | D3 = relationship/interaction layer; D4 = transaction-party records. D4 depends on D3. |
| D6 (Deal) vs D11 (BPM) | D6 = deal-specific lifecycle; D11 = generic process definitions. D6 uses D11 templates. |
| D12 (Workflow Automation) vs D13 (AI Agents) | D12 = rule-based deterministic automation; D13 = AI-based with human approval. Complementary. |
| D17 (Notifications) vs D18 (Tasks) | D17 = message/notification delivery; D18 = task lifecycle. D12 creates tasks, D17 delivers notifications. |
| D7 (Document) vs D8 (Document Intelligence) | D7 = document storage/lifecycle; D8 = OCR/extraction/classification. Document ≠ Extracted data. |
| D9 (Financial) vs D6 (Deal) | D9 = ledger/financial intent; D6 = deal transaction. D6 generates financial intent; D9 posts it. |
| Property vs Listing (within D5) | Property = the asset; Listing = market representation. Never conflated. |

---

## 5. Principles Addressed

RP-001 through RP-018 — see B14 for complete domain-level traceability matrix.

Primary: RP-001 (Unified Platform), RP-003 (Unified Data Model), RP-004 (Relationship Management), RP-017 (Security and Tenant Isolation).
