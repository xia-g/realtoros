# B07 — Domain Event Catalog

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B07  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Define the domain event catalog: event naming conventions, event ownership, event payload semantics, event versioning, idempotency expectations, delivery and retry expectations, and outbox requirements as an architectural constraint.

Define ownership of each business fact and prevent multiple domains from becoming competing sources of truth.

No infrastructure-specific implementation is introduced prematurely (this is architecture, not implementation).

---

## 2. Event Naming Convention

Domain events follow the pattern:

```
<Domain>.<Entity>.<EventType>
```

Where:
- `<Domain>` — the domain ID and name (e.g., `D6.Deal`, `D7.Document`, `D9.FinancialIntent`)
- `<Entity>` — the entity within the domain (e.g., `Deal`, `Document`, `LedgerEntry`)
- `<EventType>` — past-tense verb describing what happened (e.g., `Created`, `StageAdvanced`, `Completed`)

Examples:
- `D6.Deal.DealCreated`
- `D7.Document.DocumentAccepted`
- `D9.FinancialIntent.FinancialIntentApproved`
- `D13.AIAgent.AIActionProposed`
- `D18.Task.TaskCompleted`

All events are immutable facts — they describe what already happened, not what should happen.

---

## 3. Event Ownership

Each event is owned by exactly one domain (the domain that owns the aggregate root whose state changed). No event is owned by two domains.

| Event | Owning Domain | Owning Aggregate | Description |
|-------|--------------|-----------------|-------------|
| D1.User.UserRegistered | D1 | A-1 User | User registered |
| D1.User.UserAuthenticated | D1 | A-1 User | User authenticated |
| D1.User.MFAEnabled | D1 | A-1 User | MFA enabled |
| D1.User.AccountDeactivated | D1 | A-1 User | Account deactivated |
| D2.Organization.OrganizationCreated | D2 | A-2 Organization | Organization created |
| D2.Organization.TeamCreated | D2 | A-2 Organization | Team created |
| D2.Organization.MembershipCreated | D2 | A-2 Organization | Membership created |
| D2.Organization.InvitationSent | D2 | A-2 Organization | Invitation sent |
| D2.Organization.DelegationCreated | D2 | A-2 Organization | Delegation created |
| D3.Relationship.RelationshipCreated | D3 | A-6 Relationship | Relationship created |
| D3.Relationship.InteractionLogged | D3 | A-6 Relationship | Interaction logged |
| D4.Client.ClientCreated | D4 | A-4 Client | Client created |
| D4.Client.ClientQualified | D4 | A-4 Client | Client qualified |
| D5.Property.PropertyCreated | D5 | A-7 Property | Property created |
| D5.Property.ListingPublished | D5 | A-7 Property | Listing published |
| D6.Deal.DealCreated | D6 | A-8 Deal | Deal created |
| D6.Deal.DealStageAdvanced | D6 | A-8 Deal | Deal stage advanced |
| D6.Deal.DealCompleted | D6 | A-8 Deal | Deal completed |
| D7.Document.DocumentUploaded | D7 | A-9 Document | Document uploaded |
| D7.Document.DocumentAccepted | D7 | A-9 Document | Document accepted |
| D7.Document.DocumentRouted | D7 | A-9 Document | Document routed |
| D8.DocumentIntelligence.OCRCompleted | D8 | A-10 ExtractedData | OCR completed |
| D8.DocumentIntelligence.ExtractionApproved | D8 | A-10 ExtractedData | Extraction approved |
| D9.FinancialIntent.FinancialIntentCreated | D9 | A-11 FinancialIntent | Financial intent created |
| D9.FinancialIntent.FinancialIntentApproved | D9 | A-11 FinancialIntent | Financial intent approved |
| D9.LedgerEntry.LedgerEntryCreated | D9 | A-12 LedgerEntry | Ledger entry created |
| D10.TaxRegime.TaxRegimeConfigured | D10 | A-13 TaxRegime | Tax regime configured |
| D10.Compliance.ComplianceCheckPerformed | D10 | A-14 ComplianceCheckResult | Compliance check performed |
| D11.Process.ProcessDefinitionCreated | D11 | A-16 ProcessDefinition | Process definition created |
| D12.Automation.AutomationRuleExecuted | D12 | A-18 AutomationRule | Automation rule executed |
| D12.Automation.TaskAutoCreated | D12 | A-18 AutomationRule | Task auto-created |
| D13.AIAgent.AIActionProposed | D13 | A-19 AIAgent | AI action proposed |
| D13.AIAgent.AIActionExecuted | D13 | A-19 AIAgent | AI action executed |
| D14.Knowledge.KnowledgeIngested | D14 | A-21 KnowledgeArticle | Knowledge ingested |
| D15.Analytics.MetricComputed | D15 | A-22 Metric | Metric computed |
| D16.Risk.DealRiskScored | D16 | A-15 RiskScore | Deal risk scored |
| D17.Notification.NotificationCreated | D17 | A-23 Notification | Notification created |
| D18.Task.TaskCreated | D18 | A-24 Task | Task created |
| D19.Integration.ExternalDataSynced | D19 | A-25 IntegrationAdapter | External data synced |
| D20.Admin.TenantOnboarded | D20 | A-27 AuditRecord (tenant) | Tenant onboarded |
| S5.Audit.AuditRecordWritten | S5 (shared) | A-27 AuditRecord | Audit record written |

**Ownership rule:** The owning domain publishes the event. Consuming domains react via event handlers but never modify the owning domain's state directly. They may update their own aggregate state in response.

---

## 4. Event Payload Semantics

Every domain event payload includes:

| Field | Type | Description |
|-------|------|-------------|
| `event_id` | UUID | Unique event identifier |
| `event_type` | String | Full event type name (e.g., `D6.Deal.DealCreated`) |
| `event_version` | String | Schema version (semver, e.g., `1.0.0`) |
| `occurred_at` | Timestamp | When the event occurred (UTC) |
| `aggregate_id` | UUID | ID of the aggregate root |
| `aggregate_type` | String | Type of aggregate (e.g., `Deal`) |
| `tenant_id` | UUID | Tenant for isolation (or null for platform-level) |
| `organization_id` | UUID | Organization (optional) |
| `user_id` | UUID | User who caused the event (or system) |
| `causation_id` | UUID | ID of the command that caused this event |
| `correlation_id` | UUID | ID for tracing related events across domains |
| `payload` | Object | Domain-specific event data |
| `signature` | String | Cryptographic signature for integrity (optional, platform-level) |

**Domain-specific payload examples:**

`D6.Deal.DealCreated` payload:
```json
{
  "deal_id": "uuid",
  "deal_type": "sale",
  "client_id": "uuid",
  "counterparty_id": "uuid",
  "property_id": "uuid",
  "responsible_agent_id": "uuid",
  "tenant_id": "uuid",
  "organization_id": "uuid"
}
```

`D9.FinancialIntent.FinancialIntentApproved` payload:
```json
{
  "financial_intent_id": "uuid",
  "deal_id": "uuid",
  "amount": 100000,
  "currency": "RUB",
  "approved_by": "uuid",
  "approved_at": "2026-01-01T00:00:00Z",
  "tenant_id": "uuid"
}
```

`D13.AIAgent.AIActionProposed` payload:
```json
{
  "ai_action_id": "uuid",
  "agent_id": "uuid",
  "action_type": "extract_fields",
  "autonomy_level": "L2",
  "confidence_score": 0.92,
  "input_data": {...},
  "tenant_id": "uuid",
  "organization_id": "uuid"
}
```

---

## 5. Event Versioning

Events are versioned using semantic versioning (major.minor.patch):

- **Patch version change:** Backward-compatible addition of optional fields
- **Minor version change:** Backward-compatible addition of new fields with defaults
- **Major version change:** Breaking change; requires new event type and migration strategy

**Versioning rules:**
- Consumers must handle unknown fields gracefully (forward compatibility)
- Producers must not remove fields without a major version bump
- Event schema changes are recorded in the event catalog (this document)
- Old event versions remain readable by consumers that support them

**Example:** `D6.Deal.DealCreated` version `1.0.0` → `1.1.0` adds optional `commission_amount` field with default `0`.

---

## 6. Idempotency Expectations

| Aspect | Expectation |
|--------|-------------|
| Event consumption | Consumers must be idempotent — processing the same event twice must not create duplicate state |
| Deduplication key | `event_id` is the deduplication key; consumers track processed event IDs |
| Redelivery | Events may be redelivered (at-least-once); consumers must handle duplicates |
| Command deduplication | Commands use `causation_id` for deduplication at the source |

**Idempotency rule:** If a consumer has already processed `event_id`, it must acknowledge and skip without side effects.

---

## 7. Delivery and Retry Expectations

| Aspect | Expectation |
|--------|-------------|
| Delivery guarantee | At-least-once (not exactly-once) |
| Ordering | Per-aggregate ordering guaranteed; cross-aggregate ordering not guaranteed |
| Retry policy | Exponential backoff with jitter; max retry count configurable |
| Dead letter queue | Failed events after max retries go to DLQ with error context |
| Poison pill handling | Events that consistently fail are quarantined, not retried indefinitely |

---

## 8. Outbox Requirement (Architectural Constraint)

**The outbox pattern is a mandatory architectural constraint for Package C (Database Architecture).**

| Requirement | Description |
|-------------|-------------|
| Atomicity | Domain events and aggregate state changes must be written atomically in the same database transaction |
| Outbox table | Events are written to an outbox table within the same transaction as the aggregate update |
| Event publishing | A separate process publishes outbox events to the event bus (S8) |
| No dual-write | Application must not write to the database and publish to the event bus separately |
| Guarantee | Every state change that has subscribers must result in exactly one outbox event |

**Rationale:** Prevents inconsistency between aggregate state and published events. Package C will implement outbox tables and a polling/push publisher.

---

## 9. Event Consumer Responsibilities

Consuming domains must:
1. Acknowledge receipt (for at-least-once delivery)
2. Deduplicate by `event_id`
3. Update only their own aggregate state
4. Publish their own events if their state change has downstream subscribers
5. Handle ordering per-aggregate (not globally)
6. Route failures to DLQ with context

Consuming domains must NOT:
1. Modify the publishing domain's aggregate state
2. Assume global event ordering
3. Publish events on behalf of another domain

---

## 10. Cross-Domain Event Flow Example (Deal Journey)

```
D6.Deal.DealCreated
  → D9.FinancialIntent (create financial intent for deal)
  → D18.Task (create deal tasks)
  → D17.Notification (notify parties)
  → S5.Audit (audit record)

D7.Document.DocumentAccepted
  → D6.Deal (validate deal completion precondition)
  → D14.Knowledge (sync document to knowledge)
  → S5.Audit

D9.FinancialIntent.FinancialIntentApproved
  → D9.LedgerEntry (create ledger entry)
  → D17.Notification (notify stakeholders)
  → S5.Audit

D13.AIAgent.AIActionProposed
  → D13.AIAgent (approval gate — human approval)
  → S5.Audit (audit AI proposal)
```

---

## 11. Principles Addressed

RP-001 (Unified Platform), RP-003 (Unified Data Model), RP-006 (Transaction Lifecycle Management), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control and Accountability), RP-014 (Business Process Automation), RP-017 (Security and Tenant Isolation), RP-018 (End-to-End Implementation Traceability).
