# B06 — Lifecycle State Machines

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B06  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Define authoritative lifecycle state machines for all major domain objects. For each state machine: states, allowed transitions, preconditions, responsible actor, side effects, events, rejection/cancellation behavior, and human approval requirements.

State machines are enforced at aggregate boundaries (B04). Transitions are transactional within the aggregate.

---

## 2. State Machine Format

| Field | Meaning |
|-------|---------|
| Object | Domain object |
| Aggregate | Owning aggregate (B04) |
| States | All possible states |
| Initial state | Starting state |
| Terminal states | End states |
| Transitions | Allowed state → state transitions |
| Preconditions | What must be true before transition |
| Responsible actor | Who can trigger the transition |
| Side effects | What happens as a result |
| Event published | Domain event emitted |
| Rejection / cancellation | How invalid or cancelled transitions behave |
| Human approval | Whether human approval is required |

---

## 3. Client Lifecycle (D4)

**Aggregate:** A-4 Client

| State | Description |
|-------|-------------|
| lead | Initial — new lead acquired |
| qualified | Qualified as viable client |
| active | Active client in transaction |
| disqualified | Disqualified (not viable) |
| archived | Archived (terminal) |

**Transitions:**

| From → To | Precondition | Responsible Actor | Side Effects | Event | Human Approval |
|-----------|-------------|-------------------|--------------|-------|----------------|
| (init) → lead | Client record created | Agent | Create client record | ClientCreated | No |
| lead → qualified | Qualification criteria met; KYC check passed (D10) | Agent/Manager | Update qualification status | ClientQualified | Yes (agent/manager) |
| qualified → active | Client engaged in transaction | Agent | Link to deal | (via DealCreated) | No |
| lead → disqualified | Disqualification reason recorded | Agent/Manager | Update status | ClientDisqualified | Yes |
| qualified → disqualified | Disqualification reason recorded | Agent/Manager | Update status | ClientDisqualified | Yes |
| active → archived | Transaction complete; retention period | Manager | Archive client | (archive event) | Yes |
| * → archived | Legal hold override | Platform Admin | Suspend deletion | — | Yes |

**Rejection/Cancellation:** Disqualified client can be re-qualified (disqualified → qualified) with new KYC check. Archived clients cannot be unarchived without platform admin approval.

---

## 4. Relationship Lifecycle (D3)

**Aggregate:** A-6 Relationship

| State | Description |
|-------|-------------|
| established | Relationship created |
| active | Active interactions |
| dormant | No interactions for threshold period |
| ended | Relationship ended (terminal) |

**Transitions:**

| From → To | Precondition | Responsible Actor | Side Effects | Event | Human Approval |
|-----------|-------------|-------------------|--------------|-------|----------------|
| (init) → established | Client/counterparty exists; agent assigned | Agent | Create relationship | RelationshipCreated | No |
| established → active | First interaction logged | Agent | Log interaction | InteractionLogged | No |
| active → dormant | No interactions for configurable threshold | System (D12 automation) | Mark dormant | (automation event) | No |
| dormant → active | New interaction logged | Agent | Log interaction | InteractionLogged | No |
| * → ended | Relationship end reason recorded | Agent | End relationship | RelationshipEnded | Yes (ownership transfer requires approval) |

**Rejection/Cancellation:** Ended relationships cannot be reactivated; a new relationship must be created.

---

## 5. Property Lifecycle (D5)

**Aggregate:** A-7 Property

| State | Description |
|-------|-------------|
| draft | Property intake in progress |
| active | Property available |
| under_offer | Property has accepted offer |
| sold | Property sold (terminal for sale) |
| withdrawn | Property withdrawn from market |
| archived | Archived (terminal) |

**Transitions:**

| From → To | Precondition | Responsible Actor | Side Effects | Event | Human Approval |
|-----------|-------------|-------------------|--------------|-------|----------------|
| (init) → draft | Property record created | Agent | Create property | PropertyCreated | No |
| draft → active | Cadastral reference set; ownership docs verified | Agent | Set cadastral ref | CadastralReferenceSet, PropertyStatusChanged | Yes (cadastral verification) |
| active → under_offer | Offer accepted; deal created | Agent | Link to deal | PropertyStatusChanged | Yes |
| under_offer → sold | Deal completed | Agent | Mark sold | PropertyStatusChanged | Yes (deal completion) |
| active → withdrawn | Owner withdraws | Agent/Owner | Mark withdrawn | PropertyStatusChanged | Yes |
| * → archived | Retention period | Manager | Archive property | (archive) | Yes |

**Rejection/Cancellation:** Withdrawn property can be reactivated (withdrawn → active) with agent confirmation. Sold properties cannot be reactivated.

---

## 6. Listing Lifecycle (D5)

**Aggregate:** A-7 Property (Listing is owned entity within Property aggregate)

| State | Description |
|-------|-------------|
| draft | Listing being prepared |
| published | Listing published to market/portals |
| unpublished | Listing removed from market |
| archived | Archived (terminal) |

**Transitions:**

| From → To | Precondition | Responsible Actor | Side Effects | Event | Human Approval |
|-----------|-------------|-------------------|--------------|-------|----------------|
| (init) → draft | Property active; listing data complete | Agent | Create listing | ListingCreated | No |
| draft → published | Listing verified; agent approval | Agent | Publish to portals (D19) | ListingPublished | Yes (agent) |
| published → unpublished | Agent or owner request | Agent | Unpublish from portals | ListingUnpublished | Yes |
| unpublished → draft | Relist preparation | Agent | Update listing data | ListingCreated (update) | No |
| * → archived | Retention period | Manager | Archive listing | (archive) | Yes |

**Rejection/Cancellation:** Unpublished listings can be re-drafted and re-published.

---

## 7. Deal Lifecycle (D6)

**Aggregate:** A-8 Deal

| State | Description |
|-------|-------------|
| initiation | Deal created, parties assigned |
| verification | Documents being verified |
| mortgage | Mortgage/financing in progress |
| registration | Registration with Rosreestr |
| closing | Finalizing transaction |
| completed | Transaction complete (terminal) |
| cancelled | Deal cancelled (terminal) |
| archived | Archived (terminal) |

**Transitions:**

| From → To | Precondition | Responsible Actor | Side Effects | Event | Human Approval |
|-----------|-------------|-------------------|--------------|-------|----------------|
| (init) → initiation | Client + property + agent assigned | Agent | Create deal | DealCreated | Yes (deal creation) |
| initiation → verification | Documents uploaded | Agent | Start doc verification | DealStageAdvanced | Yes |
| verification → mortgage | All documents validated/accepted | Compliance Officer | Start mortgage process | DealStageAdvanced | Yes (compliance) |
| mortgage → registration | Mortgage approved | Agent/Bank | Start registration | DealStageAdvanced | Yes |
| registration → closing | Registration complete | Notary/Agent | Prepare closing | DealStageAdvanced | Yes (notary) |
| closing → completed | Payment confirmed; all docs signed | Agent/Notary | Mark complete; financial entries | DealCompleted | Yes (completion) |
| * → cancelled | Cancellation reason; preconditions not met | Agent/Manager | Cancel deal | DealCancelled | Yes |
| completed → archived | Retention period | Manager | Archive deal | (archive) | Yes |

**Rejection/Cancellation:** Cancelled deals cannot be reopened without manager approval (ReopenDeal). Completion requires INV-025 preconditions.

---

## 8. Document Lifecycle (D7)

**Aggregate:** A-9 Document

| State | Description |
|-------|-------------|
| UPLOADED | Document uploaded, not yet validated |
| VALIDATED | Document validated (format, virus scan) |
| ACCEPTED | Document accepted for transaction use |
| PROCESSING | OCR/intelligence processing |
| ANALYZED | Analysis complete, extracted data ready |
| READY | Ready for use in deal |
| ROUTED | Routed to deal/client/property |
| ARCHIVED | Archived (terminal) |

**Transitions (from .hermes.md lifecycle):**

| From → To | Precondition | Responsible Actor | Side Effects | Event | Human Approval |
|-----------|-------------|-------------------|--------------|-------|----------------|
| (init) → UPLOADED | File uploaded; virus scan passed | User/System | Store document | DocumentUploaded | No |
| UPLOADED → VALIDATED | Validation checks passed | Validator/System | Mark validated | DocumentValidated | Yes (reviewer) |
| VALIDATED → ACCEPTED | Content accepted for use | Reviewer | Mark accepted | DocumentAccepted | Yes (reviewer) |
| ACCEPTED → PROCESSING | OCR/intelligence processing started | System (D8) | Start OCR | (processing event) | No |
| PROCESSING → ANALYZED | Extraction complete | System (D8) | Store extracted data | (analysis event) | No |
| ANALYZED → READY | Extracted data verified | Reviewer | Mark ready | (ready event) | Yes |
| READY → ROUTED | Routed to deal/client/property | Agent | Link to deal | DocumentRouted | Yes (routing) |
| * → ARCHIVED | Retention period / deal complete | Manager | Archive document | DocumentArchived | Yes |

**Rejection/Cancellation:** Validation failure → document returns to UPLOADED with rejection reason. Re-upload required.

---

## 9. Financial Intent Lifecycle (D9)

**Aggregate:** A-11 FinancialIntent

| State | Description |
|-------|-------------|
| draft | Intent being prepared |
| submitted | Submitted for approval |
| approved | Approved for posting |
| rejected | Rejected (terminal) |
| posted | Posted to ledger (terminal) |

**Transitions:**

| From → To | Precondition | Responsible Actor | Side Effects | Event | Human Approval |
|-----------|-------------|-------------------|--------------|-------|----------------|
| (init) → draft | Deal exists; financial data entered | Agent/Accountant | Create intent | FinancialIntentCreated | No |
| draft → submitted | Intent complete | Agent/Accountant | Submit for approval | FinancialIntentSubmitted | No |
| submitted → approved | Approver verifies intent | Accountant/Manager | Approve posting | FinancialIntentApproved | Yes (approver) |
| submitted → rejected | Approver rejects | Accountant/Manager | Record rejection | FinancialIntentRejected | Yes |
| approved → posted | Posting rules applied | System (D9) | Create ledger entry | FinancialIntentPosted | No (posting is automated post-approval) |
| draft → rejected | Withdrawal before submission | Agent/Accountant | Record rejection | FinancialIntentRejected | No |

**Rejection/Cancellation:** Rejected intents can be resubmitted as new drafts. Posted intents cannot be reversed within the intent; reversal is at ledger entry level (A-12).

---

## 10. Ledger Entry Lifecycle (D9)

**Aggregate:** A-12 LedgerEntry

| State | Description |
|-------|-------------|
| posted | Entry posted to ledger |
| reversed | Entry reversed by correcting entry (terminal) |

**Transitions:**

| From → To | Precondition | Responsible Actor | Side Effects | Event | Human Approval |
|-----------|-------------|-------------------|--------------|-------|----------------|
| (init) → posted | Financial intent approved; posting rules applied | System (D9) | Create immutable entry | LedgerEntryCreated | Yes (prior approval at intent level) |
| posted → reversed | Correction needed; reversal authorized | Accountant | Create correcting entry | LedgerEntryReversed | Yes (accountant) |

**Rejection/Cancellation:** Posted entries are never deleted. Reversal creates a new entry that offsets the original.

---

## 11. Compliance Check Lifecycle (D10/D16)

**Aggregate:** A-14 ComplianceCheckResult

| State | Description |
|-------|-------------|
| pending | Check queued |
| completed | Check executed, result recorded |
| cleared | Deal cleared for continuation |
| blocked | Deal blocked by compliance issue (terminal for this check) |

**Transitions:**

| From → To | Precondition | Responsible Actor | Side Effects | Event | Human Approval |
|-----------|-------------|-------------------|--------------|-------|----------------|
| (init) → pending | Deal exists; check type defined | System (D16) | Queue check | (check queued) | No |
| pending → completed | Check executed; result determined | System (D16) | Record result | ComplianceCheckPerformed | No |
| completed → cleared | Result acceptable; reviewer confirms | Compliance Officer | Clear deal | ComplianceResultRecorded | Yes (compliance officer) |
| completed → blocked | Result unacceptable | Compliance Officer | Block deal | ComplianceResultRecorded | Yes |

**Rejection/Cancellation:** Blocked deals require resolution (new documents, corrected info) before re-check.

---

## 12. Risk Score Lifecycle (D16)

**Aggregate:** A-15 RiskScore

| State | Description |
|-------|-------------|
| calculated | Score computed |
| reviewed | Score reviewed by compliance officer |
| superseded | New score replaces this (terminal) |

**Transitions:**

| From → To | Precondition | Responsible Actor | Side Effects | Event | Human Approval |
|-----------|-------------|-------------------|--------------|-------|----------------|
| (init) → calculated | Deal data available; risk factors assessed | System (D16) | Compute score | DealRiskScored | No |
| calculated → reviewed | Compliance officer reviews | Compliance Officer | Record review | (review event) | Yes |
| * → superseded | New score calculated | System (D16) | Mark old as superseded | (supersede event) | No |

---

## 13. AI Action Lifecycle (D13)

**Aggregate:** A-19 AIAgent

| State | Description |
|-------|-------------|
| proposed | AI proposed an action |
| approved | Human approved |
| rejected | Human rejected |
| executed | Action executed |
| failed | Execution failed |
| cancelled | Cancelled before execution |

**Transitions:**

| From → To | Precondition | Responsible Actor | Side Effects | Event | Human Approval |
|-----------|-------------|-------------------|--------------|-------|----------------|
| (init) → proposed | AI agent invoked; action within policy | AI Agent | Prepare action | AIActionProposed | Depends on level |
| proposed → approved | Human approver authorizes | Human Approver | Authorize execution | AIActionApproved | Yes (for L1/L2) |
| proposed → rejected | Human approver rejects | Human Approver | Record rejection | AIActionRejected | Yes |
| approved → executed | Execution within autonomy level | AI Agent/System | Execute action | AIActionExecuted | No (already approved) |
| proposed → executed | L3/L4 within policy (pre-authorized) | AI Agent/System | Execute action | AIActionExecuted | No (pre-authorized) |
| * → failed | Execution error | System | Record error | (failure event) | No |
| * → cancelled | Cancelled before/during | Human/System | Cancel action | (cancel event) | No |

**Rejection/Cancellation:** Rejected actions cannot be re-executed; a new proposal is required. Failed actions go to DLQ with retry/escalation.

---

## 14. Task Lifecycle (D18)

**Aggregate:** A-24 Task

| State | Description |
|-------|-------------|
| open | Task created, not started |
| in_progress | Task being worked on |
| completed | Task completed |
| cancelled | Task cancelled (terminal) |
| escalated | Task escalated to manager |

**Transitions:**

| From → To | Precondition | Responsible Actor | Side Effects | Event | Human Approval |
|-----------|-------------|-------------------|--------------|-------|----------------|
| (init) → open | Task created | Agent/System (D12) | Create task | TaskCreated | No |
| open → in_progress | Assignee starts work | Assignee | Mark in progress | (status change) | No |
| in_progress → completed | Work finished | Assignee | Mark complete | TaskCompleted | No |
| * → cancelled | Cancellation reason | Assignee/Manager | Cancel task | (cancel event) | Yes (manager for others' tasks) |
| * → escalated | SLA breach or assignee request | System/D12 | Escalate | TaskEscalated | No |

---

## 15. Human Approval Gate Summary (G1–G5)

| Gate | Applies To | Required By |
|------|-----------|-------------|
| G1 | Deal creation / stage advancement | INV-022, INV-025 |
| G2 | Document validation / acceptance | INV-027, INV-028 |
| G3 | Financial intent approval | INV-036 |
| G4 | Compliance clearance | INV-060 |
| G5 | AI consequential actions | INV-048–050 |

All gates require a recorded human approver with appropriate role. AI cannot self-approve.

---

## 16. Principles Addressed

RP-006 (Transaction Lifecycle Management), RP-007 (Document Management and Intelligence), RP-008 (Financial Accounting), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control and Accountability), RP-017 (Security and Tenant Isolation).
