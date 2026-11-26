# B05 — Business Invariants

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B05  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Define critical business invariants per domain. Invariants are business rules that must always hold true; they are enforced transactionally within aggregate boundaries (B04) and validated at domain boundaries.

Each invariant specifies: invariant ID, domain, statement, enforcement scope, violation consequence, and related aggregate.

---

## 2. Invariant Format

| Field | Meaning |
|-------|---------|
| Invariant ID | Unique ID (INV-XXX) |
| Domain | Domain responsible |
| Statement | The invariant rule |
| Enforcement | Where enforced (aggregate boundary / domain boundary / platform level) |
| Violation consequence | What happens when violated |
| Related aggregate | Aggregate that enforces it |

---

## 3. Invariants by Domain

### D1 — Identity, Accounts & Access

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-001 | A user account exists independently of any organization membership. | Aggregate boundary (User) | Reject org-creation without user | A-1 User |
| INV-002 | A user has exactly one active credential set at a time. | Aggregate boundary (User) | Reject duplicate credentials | A-1 User |
| INV-003 | MFA devices are tied to exactly one user. | Aggregate boundary (User) | Reject cross-user MFA device | A-1 User |
| INV-004 | A session belongs to exactly one user. | Aggregate boundary (User) | Reject orphan session | A-1 User |

### D2 — Organizations, Agencies & Teams

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-005 | An organization maps to exactly one tenant for data isolation. | Aggregate boundary (Organization) | Reject org without tenant | A-2 Organization |
| INV-006 | A team belongs to exactly one organization. | Aggregate boundary (Organization) | Reject team without org | A-2 Organization |
| INV-007 | Team membership implies organization membership. | Aggregate boundary (Organization) | Reject team member not in org | A-2 Organization |
| INV-008 | A user can belong to multiple organizations simultaneously. | Aggregate boundary (Organization) | Allow (supported) | A-2 Organization |
| INV-009 | Each membership has exactly one role within its organization. | Aggregate boundary (Organization) | Reject multi-role membership | A-2 Organization |

### D3 — CRM & Relationship Management

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-010 | A relationship is between exactly one user (agent) and one client/counterparty. | Aggregate boundary (Relationship) | Reject multi-party relationship | A-6 Relationship |
| INV-011 | Relationship ownership is exclusive within an organization (one owning agent). | Aggregate boundary (Relationship) | Reject duplicate owners | A-6 Relationship |
| INV-012 | An interaction belongs to exactly one relationship. | Aggregate boundary (Relationship) | Reject orphan interaction | A-6 Relationship |

### D4 — Clients & Counterparties

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-013 | A client is owned by exactly one organization or user. | Aggregate boundary (Client) | Reject unowned client | A-4 Client |
| INV-014 | A counterparty is owned by exactly one organization or user. | Aggregate boundary (Counterparty) | Reject unowned counterparty | A-5 Counterparty |
| INV-015 | A client has exactly one qualification status at a time. | Aggregate boundary (Client) | Reject ambiguous status | A-4 Client |
| INV-016 | A client can have multiple party roles across different deals. | Domain boundary (D4→D6) | Allow (supported) | A-4 Client |

### D5 — Property & Listing Management

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-017 | A property has exactly one cadastral reference (where applicable in Russia). | Aggregate boundary (Property) | Reject duplicate cadastral | A-7 Property |
| INV-018 | A property is owned by exactly one organization or user. | Aggregate boundary (Property) | Reject unowned property | A-7 Property |
| INV-019 | A property has exactly one status at a time. | Aggregate boundary (Property) | Reject conflicting status | A-7 Property |
| INV-020 | A listing references exactly one property. | Aggregate boundary (Property) | Reject listing without property | A-7 Property |
| INV-021 | A property can have multiple listings but only one active listing per market channel. | Aggregate boundary (Property) | Reject duplicate active per channel | A-7 Property |

### D6 — Deal & Transaction Management

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-022 | A deal has exactly one lifecycle stage at a time. | Aggregate boundary (Deal) | Reject concurrent stages | A-8 Deal |
| INV-023 | A deal requires at least one client party and one property reference. | Aggregate boundary (Deal) | Reject incomplete deal | A-8 Deal |
| INV-024 | Deal stage transitions follow the defined state machine (B06). | Aggregate boundary (Deal) | Reject invalid transition | A-8 Deal |
| INV-025 | Deal completion requires all preconditions: documents verified, compliance cleared, financial intent recorded. | Domain boundary (D6→D7/D16/D9) | Reject incomplete completion | A-8 Deal |
| INV-026 | A deal has exactly one deal state at any time. | Aggregate boundary (Deal) | Reject dual state | A-8 Deal |

### D7 — Document Management

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-027 | A document has exactly one lifecycle state at a time. | Aggregate boundary (Document) | Reject concurrent states | A-9 Document |
| INV-028 | Document lifecycle transitions follow the defined state machine. | Aggregate boundary (Document) | Reject invalid transition | A-9 Document |
| INV-029 | Document versions are immutable; new versions create new version records. | Aggregate boundary (Document) | Reject version mutation | A-9 Document |
| INV-030 | A document is owned by exactly one organization or user. | Aggregate boundary (Document) | Reject unowned document | A-9 Document |

### D8 — Document Intelligence & OCR

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-031 | Extracted data always references exactly one source document and version. | Aggregate boundary (ExtractedData) | Reject orphan extracted data | A-10 ExtractedData |
| INV-032 | Low-confidence extraction requires human review before approval. | Domain boundary (D8→human) | Auto-reject low confidence | A-10 ExtractedData |
| INV-033 | Verification status transitions: pending → approved | rejected (no reverse). | Reject invalid transition | A-10 ExtractedData |

### D9 — Financial Accounting

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-034 | All ledger entries are tenant-scoped. | Aggregate boundary (LedgerEntry) | Reject un-tenantized entry | A-12 LedgerEntry |
| INV-035 | Posting rules are deterministic: same input → same ledger entries. | Domain boundary (D9) | Reject non-deterministic posting | A-12 LedgerEntry |
| INV-036 | A financial intent must be approved before it can be posted as a ledger entry. | Aggregate boundary (FinancialIntent) | Reject unapproved posting | A-11 FinancialIntent |
| INV-037 | A posted financial intent creates exactly one ledger entry. | Aggregate boundary (FinancialIntent) | Reject duplicate posting | A-11 FinancialIntent |
| INV-038 | A posted ledger entry is immutable; reversal creates a new correcting entry (not deletion). | Aggregate boundary (LedgerEntry) | Reject entry mutation | A-12 LedgerEntry |

### D10 — Russian Tax and Regulatory Support

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-039 | A tax regime belongs to exactly one organization/tenant. | Aggregate boundary (TaxRegime) | Reject un-tenantized regime | A-13 TaxRegime |
| INV-040 | An organization has one active tax regime at a time. | Aggregate boundary (TaxRegime) | Reject multiple active | A-13 TaxRegime |
| INV-041 | Compliance check results are advisory, not legal conclusions. | Domain boundary (D10) | Flag as advisory | A-14 ComplianceCheckResult |
| INV-042 | Regulatory reporting requires human review before submission (L5 human-only). | Platform level (D20/G) | Block auto-submission | A-14 ComplianceCheckResult |

### D11 — Business Process Management

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-043 | A process definition has at least one stage. | Aggregate boundary (ProcessDefinition) | Reject empty process | A-16 ProcessDefinition |
| INV-044 | An SLA definition is associated with a process stage. | Aggregate boundary (ProcessDefinition) | Reject SLA without stage | A-16 ProcessDefinition |

### D12 — Workflow Automation

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-045 | Automation rules are deterministic and rule-based (not AI-driven). | Domain boundary (D12 vs D13) | Reject AI-driven rule | A-18 AutomationRule |
| INV-046 | Automation is feature-flagged; inactive when flags are OFF. | Aggregate boundary (AutomationRule) | Skip execution | A-18 AutomationRule |
| INV-047 | Automation actions respect tenant boundaries. | Aggregate boundary (AutomationRule) | Reject cross-tenant action | A-18 AutomationRule |

### D13 — AI Agents and AI Operations

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-048 | Every AI action has an assigned autonomy level (L0–L5). | Aggregate boundary (AIAgent) | Reject unlevelled action | A-19 AIAgent |
| INV-049 | L5 actions are prohibited for AI (money movement, legal judgments, regulatory filings, notarization). | Platform level (ADR-P0.6-A-008) | Block execution | A-19 AIAgent |
| INV-050 | Every consequential AI action requires human approval before or after execution. | Domain boundary (D13→human) | Block autonomous execution | A-19 AIAgent |
| INV-051 | Every AI action is auditable and attributable to user/organization. | Aggregate boundary (AIAgent) | Reject unauditable action | A-19 AIAgent |
| INV-052 | AI context is scoped to the user's current workspace/organization/tenant. | Domain boundary (D13→S12) | Reject cross-tenant context | A-19 AIAgent |
| INV-053 | AI does not receive implicit domain authority merely because it can execute a technical operation. | Platform level (D20/G) | Deny implicit authority | A-19 AIAgent |

### D14 — Knowledge Management

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-054 | Knowledge is scoped to exactly one organization/tenant. | Aggregate boundary (KnowledgeArticle) | Reject cross-tenant knowledge | A-21 KnowledgeArticle |
| INV-055 | Document-to-knowledge sync is event-driven (via S8). | Domain boundary (D7/D8→D14) | Reject manual-only sync | A-21 KnowledgeArticle |
| INV-056 | Knowledge revisions are tracked and immutable. | Aggregate boundary (KnowledgeArticle) | Reject revision mutation | A-21 KnowledgeArticle |

### D15 — Analytics and Reporting

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-057 | All analytics are tenant-scoped. | Aggregate boundary (Metric) | Reject cross-tenant metric | A-22 Metric |
| INV-058 | Metric computation is deterministic given the same input data. | Domain boundary (D15) | Reject non-deterministic metric | A-22 Metric |

### D16 — Risk Detection and Compliance

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-059 | Risk scores are advisory, not legal conclusions. | Domain boundary (D16) | Flag as advisory | A-15 RiskScore |
| INV-060 | Compliance results require human (compliance officer) review before acting. | Domain boundary (D16→human) | Block auto-act | A-14 ComplianceCheckResult |
| INV-061 | Risk scoring is deterministic given the same inputs. | Domain boundary (D16) | Reject non-deterministic score | A-15 RiskScore |

### D17 — Communications and Notifications

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-062 | Notifications are scoped to the recipient's tenant/organization. | Aggregate boundary (Notification) | Reject cross-tenant notification | A-23 Notification |
| INV-063 | Delivery status is tracked for every notification. | Aggregate boundary (Notification) | Reject untracked notification | A-23 Notification |

### D18 — Tasks, Activities and Calendar

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-064 | A task has exactly one assignee (owner) and one status at a time. | Aggregate boundary (Task) | Reject multi-assignee task | A-24 Task |
| INV-065 | Task status follows the defined lifecycle. | Aggregate boundary (Task) | Reject invalid transition | A-24 Task |
| INV-066 | Tasks are scoped to tenant/organization. | Aggregate boundary (Task) | Reject cross-tenant task | A-24 Task |

### D19 — External Integrations

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-067 | Integration credentials are tenant-scoped. | Aggregate boundary (IntegrationAdapter) | Reject cross-tenant credential | A-25 IntegrationAdapter |
| INV-068 | External data is treated as untrusted until validated. | Domain boundary (D19) | Quarantine unvalidated data | A-25 IntegrationAdapter |

### D20 — Platform Administration and Governance

| ID | Statement | Enforcement | Violation | Aggregate |
|----|-----------|-------------|-----------|-----------|
| INV-069 | Feature flags are per-organization. | Aggregate boundary (FeatureFlag) | Reject cross-org flag | A-26 FeatureFlag |
| INV-070 | Audit records are immutable once written. | Aggregate boundary (AuditRecord) | Reject audit mutation | A-27 AuditRecord |
| INV-071 | Every audit record references a tenant (or platform-level for cross-tenant admin actions). | Aggregate boundary (AuditRecord) | Reject un-tenantized audit | A-27 AuditRecord |

---

## 4. Cross-Domain Invariant Dependencies

Some invariants span multiple domains. These are enforced via domain events and cross-domain contracts (B06–B08), not distributed transactions:

| Invariant | Domains Involved | Enforcement Mechanism |
|-----------|-----------------|----------------------|
| INV-025 (Deal completion preconditions) | D6, D7, D16, D9 | Domain events: DocumentAccepted, ComplianceResultRecorded, FinancialIntentPosted → Deal validates all before completion |
| INV-032 (Low-confidence extraction review) | D8, human reviewer | Domain event: ExtractionSubmittedForVerification → human approves/rejects |
| INV-050 (Consequential AI approval) | D13, human | Domain event: AIActionProposed → approval gate → AIActionApproved/Rejected |

---

## 5. Invariant Enforcement Summary

| Enforcement Level | Count | Invariants |
|-------------------|-------|------------|
| Aggregate boundary (transactional) | 52 | INV-001–033, 034–038, 039–040, 043–044, 045–047, 048–051, 054–057, 064–067, 069–071 |
| Domain boundary (cross-domain events) | 10 | INV-016, 025, 032, 041, 042, 045, 050, 055, 058, 060, 061, 068 |
| Platform level (ADR/enforcement) | 3 | INV-049, 053, 042 |

Total: 71 invariants across 20 domains.

---

## 6. Principles Addressed

RP-001 (Unified Platform), RP-003 (Unified Data Model), RP-004 (Relationship Management), RP-005 (Property Management), RP-006 (Transaction Lifecycle Management), RP-007 (Document Management and Intelligence), RP-008 (Financial Accounting), RP-009 (Russian Legal and Regulatory Alignment), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control and Accountability), RP-017 (Security and Tenant Isolation), RP-018 (End-to-End Implementation Traceability).
