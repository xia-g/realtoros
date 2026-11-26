# B03 — Core Domain Model

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B03  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Define the conceptual domain model independently of database tables. This model captures the business concepts, their attributes, and their relationships — not ORM entities or schema design. Package C will translate this into database tables.

This model deliberately does NOT conflate:
- Property with Listing
- Client with Contact
- Deal with Task or Workflow
- Document with Extracted data
- User with Organization
- Organization with Tenant
- Tenant with Workspace
- Financial obligation with Payment execution

---

## 2. Six Distinct Core Concepts (ADR-P0.6-A-006)

These six concepts are the foundation of the model and are never collapsed:

| Concept | Description | Identity |
|---------|-------------|----------|
| User | Natural person with personal account/credentials | `user_id` |
| Organization | Legal/business entity (agency, brokerage, team-as-org) | `organization_id` |
| Tenant | Data-isolation boundary | `tenant_id` |
| Workspace | Personal or organizational container for work | `workspace_id` |
| Team | Grouping of users within an organization | `team_id` |
| Business Ownership | Legal/operational owner of a record | Owner ref + organization ref |

---

## 3. Concept Definitions and Attributes

### 3.1 User (Identity)

A natural person who uses the platform. Exists independently of any organization.

**Attributes:**
- `user_id` — unique identifier
- `email` — primary contact
- `phone` — phone number
- `full_name` — display name
- `password_hash` — credential hash
- `mfa_enabled` — boolean
- `mfa_devices` — list of registered MFA devices
- `account_status` — active | locked | recovered | deactivated
- `profile` — personal profile data (address, photo, etc.)
- `created_at`, `updated_at`

**Relationships:**
- User 1→N Membership (belongs to multiple organizations)
- User 1→N TeamMembership (belongs to multiple teams)
- User 1→1 PersonalWorkspace (owned workspace)
- User N→M Workspace (accesses organizational workspaces via membership)

---

### 3.2 Organization

A legal/business entity (agency, brokerage, team-as-organization). Owns data and employs/engages users.

**Attributes:**
- `organization_id` — unique identifier
- `legal_name` — registered legal name
- `trade_name` — operating name
- `legal_form` — ООО, ИП, АО, etc. (Russian legal form)
- `tax_regime` — tax regime (USN, OSNO, etc.)
- `inn` — Taxpayer Identification Number (Russia)
- `kpp` — Tax registration reason code (Russia)
- `ogrn` — State Registration Number (Russia)
- `address` — legal address
- `status` — active | suspended | archived
- `created_at`, `updated_at`

**Relationships:**
- Organization 1→N Membership (users belong to org)
- Organization 1→N Team (teams within org)
- Organization 1→1 Tenant (data isolation boundary)
- Organization 1→N Workspace (org-owned workspaces)

---

### 3.3 Tenant

A data-isolation boundary. All data created within a tenant is isolated from other tenants.

**Attributes:**
- `tenant_id` — unique identifier
- `organization_id` — referencing organization (1:1)
- `status` — active | suspended | archived
- `created_at`

**Relationships:**
- Tenant 1→1 Organization
- Tenant 1→N Records (all domain records are tenant-scoped)

**Rule:** Each organization maps to exactly one tenant. Independent professionals (unaffiliated users) have a personal tenant.

---

### 3.4 Workspace

A personal or organizational container for work.

**Attributes:**
- `workspace_id` — unique identifier
- `owner_type` — user | organization
- `owner_id` — reference to user or organization
- `workspace_type` — personal | organizational | team
- `name` — workspace name
- `status` — active | archived
- `created_at`

**Relationships:**
- Workspace → Owner (user or organization)
- User 1→1 PersonalWorkspace (user-owned)
- Organization 1→N OrganizationalWorkspace
- Team 1→1 TeamWorkspace (within org workspace)

**Rule:** A user's personal workspace is separate from organizational workspaces, even for the same user.

---

### 3.5 Team

A grouping of users within an organization for collaboration and work distribution.

**Attributes:**
- `team_id` — unique identifier
- `organization_id` — referencing organization
- `name` — team name
- `team_lead_id` — referencing user (team lead)
- `status` — active | archived
- `created_at`

**Relationships:**
- Team → Organization (many-to-one)
- Team N→M User (via TeamMembership)
- Team 1→1 TeamWorkspace

**Rule:** Team membership implies organization membership. A user can be in multiple teams (potentially across organizations).

---

### 3.6 Business Ownership

Which organization/user legally and operationally owns a client, property, deal, document, or knowledge item.

**Attributes:**
- `owned_record_id` — reference to the owned record
- `owned_record_type` — client | property | deal | document | knowledge | ...
- `owner_type` — organization | user
- `owner_id` — reference to organization or user
- `tenant_id` — the tenant the record lives in

**Rule:** Business ownership is independent of user identity. A user may create a record but the organization owns it. An independent professional owns their personal records.

---

## 4. Business Domain Concepts

### 4.1 Client

A transaction party (buyer, seller, landlord, tenant, etc.).

**Attributes:**
- `client_id` — unique identifier
- `owner_type` — organization | user
- `owner_id` — referencing owner
- `tenant_id` — tenant for isolation
- `first_name`, `last_name`, `middle_name`
- `phone`, `email`
- `qualification_status` — lead | qualified | active | disqualified
- `preferences` — client preferences (budget, property type, location, timeline)
- `source` — referral | site | telegram | call | other | lead_conversion
- `created_at`, `updated_at`

**Distinction:** Client ≠ Contact. A contact is a person within a client organization; D3 manages relationship-level contacts, D4 owns the client record.

---

### 4.2 Counterparty

The other party in a transaction (opposite side from the client).

**Attributes:**
- `counterparty_id` — unique identifier
- `owner_type`, `owner_id`
- `tenant_id`
- `first_name`, `last_name`, `middle_name` or `legal_name` (for org counterparties)
- `phone`, `email`
- `role_in_transaction` — buyer | seller | landlord | tenant | other
- `created_at`, `updated_at`

---

### 4.3 Relationship

The association between a user (agent) and a client/counterparty.

**Attributes:**
- `relationship_id` — unique identifier
- `user_id` — referencing agent
- `party_id` — referencing client or counterparty
- `party_type` — client | counterparty
- `stage` — relationship stage
- `ownership` — exclusive owning agent within org
- `created_at`, `updated_at`

---

### 4.4 Interaction

A logged interaction between an agent and a client/counterparty.

**Attributes:**
- `interaction_id` — unique identifier
- `relationship_id` — referencing relationship
- `interaction_type` — call | meeting | message | viewing | other
- `interaction_at` — timestamp
- `notes` — interaction notes
- `created_at`

---

### 4.5 Property

A real estate asset. Property ≠ Listing.

**Attributes:**
- `property_id` — unique identifier
- `owner_type`, `owner_id`
- `tenant_id`
- `property_type` — apartment | house | commercial | land
- `cadastral_number` — Russian cadastral identifier
- `address` — property address
- `area_sqm` — area in square meters
- `rooms` — room count
- `floor`, `total_floors`
- `property_status` — draft | active | under_offer | sold | withdrawn | archived
- `ownership_rights` — ownership rights references
- `created_at`, `updated_at`

---

### 4.6 Listing

The market representation of a property. Listing ≠ Property.

**Attributes:**
- `listing_id` — unique identifier
- `property_id` — referencing property (1 listing → 1 property)
- `owner_type`, `owner_id`
- `tenant_id`
- `listing_type` — sale | rental
- `price`, `currency` — RUB
- `listing_status` — draft | published | unpublished | archived
- `published_at`, `unpublished_at`
- `portal_references` — external listing portal IDs
- `created_at`, `updated_at`

**Invariant:** A listing references exactly one property. A property can have multiple listings (sale + rental) but one active listing per market channel.

---

### 4.7 Deal

A transaction between parties. Deal ≠ Task or Workflow.

**Attributes:**
- `deal_id` — unique identifier
- `owner_type`, `owner_id`
- `tenant_id`
- `deal_type` — sale | purchase | rental | other
- `deal_stage` — initiation | verification | mortgage | registration | closing
- `deal_status` — draft | active | completed | cancelled | archived
- `property_id` — referencing property
- `client_id` — referencing primary client party
- `counterparty_id` — referencing primary counterparty party
- `responsible_agent_id` — referencing user
- `commission_amount`, `commission_currency`
- `deposit_amount`, `deposit_currency`
- `created_at`, `updated_at`, `completed_at`

---

### 4.8 Deal Party

A participant in a deal with a specific role.

**Attributes:**
- `deal_party_id` — unique identifier
- `deal_id` — referencing deal
- `party_id` — referencing client or counterparty
- `party_type` — client | counterparty
- `role` — buyer | seller | landlord | tenant | agent | notary | other
- `is_primary` — boolean (primary party)

---

### 4.9 Document

A document asset. Document ≠ Extracted data.

**Attributes:**
- `document_id` — unique identifier
- `owner_type`, `owner_id`
- `tenant_id`
- `document_type` — passport | egrn | purchase_agreement | mortgage_contract | other
- `lifecycle_state` — UPLOADED | VALIDATED | ACCEPTED | PROCESSING | ANALYZED | READY | ROUTED | ARCHIVED
- `storage_reference` — reference to stored object
- `version` — version number
- `file_name`, `file_size`, `mime_type`
- `created_at`, `updated_at`

---

### 4.10 Document Version

An immutable version of a document.

**Attributes:**
- `document_version_id` — unique identifier
- `document_id` — referencing document
- `version_number` — integer
- `storage_reference` — reference to stored object version
- `checksum` — integrity checksum
- `created_at`

**Invariant:** Document versions are immutable; new versions create new version records.

---

### 4.11 Extracted Data

Data extracted from a document via OCR/intelligence. Extracted data ≠ Document.

**Attributes:**
- `extracted_data_id` — unique identifier
- `document_id` — referencing source document
- `document_version_id` — referencing source document version
- `extraction_type` — ocr | classification | field_extraction | normalization
- `extracted_fields` — structured extracted fields (JSON)
- `confidence_score` — confidence (0–1)
- `verification_status` — pending | approved | rejected
- `verified_by` — referencing user (human reviewer)
- `created_at`

**Invariant:** Extracted data always references its source document and version.

---

### 4.12 Financial Intent

A proposed financial transaction (commission, deposit, expense). Requires human approval before posting.

**Attributes:**
- `financial_intent_id` — unique identifier
- `deal_id` — referencing deal
- `tenant_id`
- `intent_type` — commission | deposit | expense | other
- `amount`, `currency` — RUB
- `description` — intent description
- `status` — draft | submitted | approved | rejected | posted
- `approved_by` — referencing user (approver)
- `posted_at` — timestamp when posted to ledger
- `created_at`

**Invariant:** Financial intent must be approved before it can be posted as a ledger entry.

---

### 4.13 Ledger Entry

An immutable accounting entry. Tenant-scoped.

**Attributes:**
- `ledger_entry_id` — unique identifier
- `tenant_id`
- `account_debit`, `account_credit` — chart of accounts references
- `amount_debit`, `amount_credit` — RUB
- `reference_type` — deal | financial_intent | reconciliation | other
- `reference_id` — reference to source
- `status` — posted | reversed
- `reversal_entry_id` — if reversed, references correcting entry
- `posted_at`, `created_at`

**Invariant:** Ledger entries are immutable once posted; reversal creates a new correcting entry, not a deletion.

---

### 4.14 Tax Regime

A Russian tax regime configuration for an organization.

**Attributes:**
- `tax_regime_id` — unique identifier
- `organization_id`, `tenant_id`
- `regime_type` — USN | OSNO | ENSD | PSN | other (Russian tax regimes)
- `effective_from`, `effective_to`
- `is_active` — boolean
- `created_at`

---

### 4.15 Compliance Check Result

The result of a regulatory/compliance check on a deal.

**Attributes:**
- `compliance_check_id` — unique identifier
- `deal_id` — referencing deal
- `tenant_id`
- `check_type` — ownership | mortgage | minor | restriction | completeness | other
- `check_result` — pass | fail | advisory
- `risk_level` — low | medium | high | critical
- `details` — check details
- `validated_by` — referencing user (compliance officer)
- `validated_at`
- `created_at`

**Invariant:** Compliance results are advisory, not legal conclusions.

---

### 4.16 Risk Score

A risk score for a deal or transaction.

**Attributes:**
- `risk_score_id` — unique identifier
- `deal_id` — referencing deal
- `tenant_id`
- `score_type` — ownership_risk | completeness_risk | regulatory_risk | other
- `score_value` — numeric score
- `risk_level` — low | medium | high | critical
- `factors` — contributing risk factors
- `created_at`

---

### 4.17 Process Definition

A business process definition (workflow template source).

**Attributes:**
- `process_definition_id` — unique identifier
- `tenant_id`
- `process_name` — e.g. "deal workflow", "document onboarding"
- `version` — version number
- `status` — draft | active | archived
- `stages` — ordered list of stage definitions
- `created_at`

---

### 4.18 Workflow Template

A template derived from a process definition, used to instantiate workflows.

**Attributes:**
- `workflow_template_id` — unique identifier
- `process_definition_id` — referencing process definition
- `template_name`
- `is_active` — boolean
- `created_at`

---

### 4.19 Automation Rule

A rule-based deterministic automation rule (D12, not AI).

**Attributes:**
- `automation_rule_id` — unique identifier
- `tenant_id`
- `rule_name`
- `trigger_condition` — condition expression
- `trigger_action` — action to execute
- `is_enabled` — boolean (feature-flagged)
- `created_at`

---

### 4.20 AI Agent

An AI agent definition with autonomy level.

**Attributes:**
- `ai_agent_id` — unique identifier
- `tenant_id`
- `agent_name` — e.g. "Document Intelligence Agent", "Deal Matching Agent"
- `autonomy_level` — L0 | L1 | L2 | L3 | L4 | L5
- `permitted_actions` — list of allowed action types
- `ai_policy_id` — referencing organization AI policy
- `is_active` — boolean
- `created_at`

---

### 4.21 AI Action

An action performed or proposed by an AI agent.

**Attributes:**
- `ai_action_id` — unique identifier
- `agent_id` — referencing AI agent
- `tenant_id`
- `action_type` — e.g. "extract_fields", "match_properties", "prepare_financial_intent"
- `autonomy_level` — L0–L5 at execution time
- `status` — proposed | approved | rejected | executed | failed
- `input_data` — input to the AI
- `output_data` — output from the AI
- `confidence_score` — confidence (0–1)
- `approved_by` — referencing user (if approved)
- `executed_at`, `created_at`

**Invariant:** Every AI action is auditable and attributable to user/organization.

---

### 4.22 AI Approval Gate

A human approval requirement for an AI action.

**Attributes:**
- `approval_gate_id` — unique identifier
- `ai_action_id` — referencing AI action
- `required_approver_role` — e.g. compliance officer, accountant, manager
- `status` — pending | approved | rejected
- `approved_by`, `approved_at`
- `created_at`

---

### 4.23 AI Policy

Organization-level AI autonomy policy.

**Attributes:**
- `ai_policy_id` — unique identifier
- `tenant_id`
- `policy_name`
- `default_autonomy_level` — default level for new agents
- `prohibited_actions` — list of prohibited action types (L5)
- `approval_required_for` — list of action types requiring human approval
- `is_active` — boolean
- `created_at`

---

### 4.24 Knowledge Article

A knowledge base article.

**Attributes:**
- `knowledge_article_id` — unique identifier
- `tenant_id`
- `title`, `content`
- `source_type` — document | deal | regulation | user_contribution
- `source_id` — reference to source
- `status` — draft | published | archived
- `version` — version number
- `created_at`, `updated_at`

---

### 4.25 Knowledge Graph Edge

A relationship in the knowledge graph.

**Attributes:**
- `edge_id` — unique identifier
- `tenant_id`
- `source_entity_id`, `source_entity_type`
- `target_entity_id`, `target_entity_type`
- `relationship_type`
- `weight` — relationship strength
- `created_at`

---

### 4.26 Metric

A computed metric for analytics.

**Attributes:**
- `metric_id` — unique identifier
- `tenant_id`
- `metric_name` — e.g. "deal_conversion_rate", "agent_revenue"
- `metric_value` — numeric value
- `period` — time period
- `dimensions` — breakdown dimensions (agent, team, property type)
- `computed_at`

---

### 4.27 Notification

A notification delivered to a user.

**Attributes:**
- `notification_id` — unique identifier
- `tenant_id`
- `recipient_user_id` — referencing user
- `notification_type` — deal_update | task_assigned | document_ready | alert | other
- `title`, `content`
- `delivery_status` — pending | delivered | failed
- `read_at` — timestamp when read
- `created_at`

---

### 4.28 Task

A task assigned to a user. Task ≠ Workflow definition.

**Attributes:**
- `task_id` — unique identifier
- `tenant_id`
- `task_type` — deal_related | document_related | follow_up | other
- `title`, `description`
- `assignee_user_id` — referencing user
- `status` — open | in_progress | completed | cancelled | escalated
- `priority` — low | medium | high | urgent
- `due_date`
- `related_entity_id`, `related_entity_type` — deal | document | client | property
- `created_at`, `updated_at`

---

### 4.29 Activity

A logged activity related to a task or deal.

**Attributes:**
- `activity_id` — unique identifier
- `tenant_id`
- `activity_type` — call | meeting | email | status_change | other
- `activity_at`
- `related_entity_id`, `related_entity_type`
- `notes`
- `created_at`

---

### 4.30 Integration Adapter

An external system integration adapter.

**Attributes:**
- `integration_id` — unique identifier
- `tenant_id`
- `integration_type` — bank | rosreestr | notary | portal | other
- `adapter_name`
- `configuration` — integration configuration
- `credentials_reference` — reference to stored credentials
- `status` — active | inactive | error
- `created_at`, `updated_at`

---

### 4.31 Feature Flag

An organization-level feature flag.

**Attributes:**
- `feature_flag_id` — unique identifier
- `tenant_id`
- `flag_name` — e.g. "automation_activation", "ai_agents"
- `is_enabled` — boolean
- `created_at`, `updated_at`

---

### 4.32 Tenant

Data-isolation boundary (also listed in section 2 as core concept; repeated here as domain record).

**Attributes:**
- `tenant_id`, `organization_id`, `status`, `created_at`

---

## 5. Relationships Summary

```
User 1→N Membership → Organization 1→1 Tenant
User 1→N TeamMembership → Team → Organization
User 1→1 PersonalWorkspace
Organization 1→N Workspace
Team 1→1 TeamWorkspace

Organization/User 1→N Client/Counterparty (Business Ownership)
Client/Counterparty 1→N Deal (via Deal Party)
Property 1→1 Listing (Listing → Property)
Deal 1→N Document
Document 1→N Document Version
Document 1→N Extracted Data (Extracted data → Document)
Deal 1→N Financial Intent
Financial Intent 1→0..1 Ledger Entry
Organization 1→N Tax Regime
Deal 1→N Compliance Check Result
Deal 1→N Risk Score
Process Definition 1→N Workflow Template
Organization 1→N Automation Rule
Organization 1→N AI Agent / AI Policy
AI Agent 1→N AI Action
AI Action 1→0..1 AI Approval Gate
Document/Deal 1→N Knowledge Article
Organization 1→N Metric / Dashboard / Report
Organization 1→N Notification
Organization/User 1→N Task
Organization 1→N Integration Adapter
Platform 1→N Tenant
Organization 1→N Feature Flag
All domains → Audit Record (via S5)
```

---

## 6. Non-Conflation Verification

| Pair | Status | Justification |
|------|--------|--------------|
| Property vs Listing | ✓ Distinct | Property = asset (D5); Listing = market representation (D5). Listing references Property. |
| Client vs Contact | ✓ Distinct | Client = transaction party (D4); Contact = person within client org / relationship contact (D3). |
| Deal vs Task/Workflow | ✓ Distinct | Deal = transaction (D6); Task = unit of work (D18); Workflow = process definition (D11/S6). |
| Document vs Extracted Data | ✓ Distinct | Document = stored asset (D7); Extracted data = OCR/intelligence output (D8). Extracted data references Document. |
| User vs Organization | ✓ Distinct | User = natural person (D1); Organization = legal entity (D2). Connected via Membership. |
| Organization vs Tenant | ✓ Distinct | Organization = legal entity (D2); Tenant = data boundary (D2/D20). 1:1 mapping but separate concepts. |
| Tenant vs Workspace | ✓ Distinct | Tenant = isolation boundary; Workspace = container for work. Different lifecycle. |
| Financial Obligation vs Payment Execution | ✓ Distinct | Financial obligation = ledger intent (D9); Payment execution = external bank movement (D19, L5 human-only). |

---

## 7. Principles Addressed

RP-001 (Unified Platform), RP-003 (Unified Data Model), RP-004 (Relationship Management), RP-005 (Property Management), RP-006 (Transaction Lifecycle Management), RP-007 (Document Management and Intelligence), RP-008 (Financial Accounting), RP-010 (Unified Knowledge Base), RP-012 (Hybrid AI Autonomy), RP-017 (Security and Tenant Isolation).
