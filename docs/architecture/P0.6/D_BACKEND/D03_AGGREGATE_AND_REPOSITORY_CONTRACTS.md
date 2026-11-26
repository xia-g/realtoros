# D03 — Aggregate & Repository Implementation Contracts

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D03  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE (R1 RECONCILED)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-002`, `ADR-P0.6-D-003`, `ADR-P0.6-D-008`  
**Reconciliation Target:** `C03_AGGREGATE_PERSISTENCE_MAPPING.md` §2.3, §4.4 (VC-1 26 versioned tables)

---

## 1. Aggregate Root & Repository Philosophy

In REALTOROS, an **Aggregate** represents a transactional consistency boundary. External code can only reference and mutate the aggregate through its **Aggregate Root**.

### 1.1 Fundamental Repository Constraints
1. **Repository per Aggregate Root:** There is exactly one repository interface per aggregate root. Internal child entities (e.g., `deal_parties` within `Deal`, or `property_rights` within `Property`) are saved and loaded strictly through their parent Aggregate Root repository.
2. **Abstract Protocol Interfaces:** All repositories are declared as Python `typing.Protocol` classes in `domain/repository.py`. Application services depend exclusively on these protocols, making unit testing trivial via in-memory fakes.
3. **No Database Leaks:** Repositories accept and return pure domain entities, never SQLAlchemy ORM models, row tuples, or raw dicts.
4. **Optimistic Locking (C03 §4.4 VC-1):** Enforced on exactly **26 tables**: 25 aggregate roots plus reference table `app.chart_of_accounts`. Repositories enforce `WHERE id = :id AND version = :expected_version` during updates, raising `ConcurrencyError` on mismatch. Absent on immutable ledger and audit tables (`app.ledger_entries`, `app.posting_legs`, `audit.audit_records`).
5. **Soft Delete Contract (C03 §4.2):** For all soft-deletable aggregates, repositories filter by `WHERE deleted_at IS NULL` by default. Deletion is implemented by recording `deleted_at = timezone.now()`.

---

## 2. Base Repository Protocol & Unit of Work

```python
from typing import Protocol, TypeVar, Generic, Sequence, Optional
from uuid import UUID
from datetime import datetime

T_Aggregate = TypeVar("T_Aggregate")

class Repository(Protocol[T_Aggregate]):
    """Generic base repository protocol."""
    
    async def get_by_id(self, entity_id: UUID) -> Optional[T_Aggregate]:
        """Retrieve aggregate by ID within the current tenant scope."""
        ...
        
    async def save(self, aggregate: T_Aggregate) -> None:
        """Insert or update aggregate root and cascade to owned child entities."""
        ...
        
    async def delete(self, entity_id: UUID) -> None:
        """Soft-delete aggregate root by setting deleted_at timestamp."""
        ...

class UnitOfWork(Protocol):
    """Transactional boundary managing repository sessions and domain events."""
    
    async def __aenter__(self) -> "UnitOfWork": ...
    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None: ...
    
    async def commit(self) -> None:
        """Commit current transaction and flush outbox events atomically."""
        ...
        
    async def rollback(self) -> None:
        """Rollback current transaction and discard uncommitted events."""
        ...
        
    def stage_event(self, event: object) -> None:
        """Stage a domain event to be written to outbox.outbox_events on commit."""
        ...
```

---

## 3. Authoritative Catalog of All 27 Aggregate Repositories & 59 Tables

Every entry below maps 1:1 to **Package C C03 §2.3** and the concurrency contract in **C03 §4.4 (VC-1)**:

| # | Aggregate ID & Root | Domain | Repository Protocol | Authoritative DB Tables (C03 §2.3) | Optimistic Lock (version) | Soft Delete (deleted_at) |
|---|---|---|---|---|---|---|
| 1 | A-1 `User` | D01 | `UserRepository` | `public.users` (root), `public.user_credentials`, `public.user_sessions`, `public.user_mfa_devices`, `public.user_recovery_tokens` | **YES** | **YES** |
| 2 | A-2 `Organization` | D02 | `OrganizationRepository` | `app.organizations` (root), `app.teams`, `app.memberships`, `app.invitations`, `app.delegations`, `app.workspaces`, `app.business_ownership` | **YES** | **YES** |
| 3 | A-3 `Tenant` | D02 | `TenantRepository` | `public.tenants` (root), `public.tenant_configurations` | **YES** | **YES** |
| 4 | A-4 `Client` | D03 | `ClientRepository` | `app.clients` (root), `app.client_preferences`, `app.client_qualification_history` | **YES** | **YES** |
| 5 | A-5 `Counterparty` | D03 | `CounterpartyRepository` | `app.counterparties` (root) | **YES** | **YES** |
| 6 | A-6 `Relationship` | D04 | `RelationshipRepository` | `app.relationships` (root), `app.interactions` | **YES** | **YES** |
| 7 | A-7 `Property` | D05 | `PropertyRepository` | `app.properties` (root), `app.listings`, `app.cadastral_references`, `app.property_rights` | **YES** | **YES** |
| 8 | A-8 `Deal` | D07 | `DealRepository` | `app.deals` (root), `app.deal_parties`, `app.deal_workflow_instances` | **YES** | **YES** |
| 9 | A-9 `Document` | D09 | `DocumentRepository` | `app.documents` (root), `app.document_versions`, `app.document_access_grants` | **YES** | **YES** |
| 10| A-10 `ExtractedData` | D11 | `ExtractedDataRepository` | `app.extracted_data_records` (root), `app.extracted_field_items` | **YES** | **YES** |
| 11| A-11 `FinancialIntent`| D12 | `FinancialIntentRepository`| `app.financial_intents` (root) | **YES** | **YES** |
| 12| A-12 `LedgerEntry` | D13 | `LedgerEntryRepository` | `app.ledger_entries` (root, immutable), `app.posting_legs` (immutable), `app.chart_of_accounts` (reference) | **NO on entries/legs**;<br>**YES on chart_of_accounts** (C03 §4.4) | **NO on entries/legs**;<br>**YES on chart_of_accounts** |
| 13| A-13 `TaxRegime` | D10 | `TaxRegimeRepository` | `app.tax_regimes` (root) | **YES** | **YES** |
| 14| A-14 `ComplianceCheck`| D16 | `ComplianceCheckRepository`| `app.compliance_check_results` (root, append-only) | **YES** | **NO** (Audit result) |
| 15| A-15 `RiskScore` | D16 | `RiskScoreRepository` | `app.risk_scores` (root, append-only) | **YES** | **NO** (Audit result) |
| 16| A-16 `ProcessDefinition`| D08| `ProcessDefinitionRepository`| `app.process_definitions` (root), `app.stage_definitions`, `app.sla_definitions` | **YES** | **YES** |
| 17| A-17 `WorkflowTemplate`| D08 | `WorkflowTemplateRepository`| `app.workflow_templates` (root) | **YES** | **YES** |
| 18| A-18 `AutomationRule`| D08 | `AutomationRuleRepository` | `app.automation_rules` (root), `app.automation_execution_logs` | **YES** | **YES** |
| 19| A-19 `AIAgent` | D15 | `AIAgentRepository` | `app.ai_agents` (root), `app.ai_actions`, `app.ai_approval_gates` | **YES** | **YES** |
| 20| A-20 `AIPolicy` | D15 | `AIPolicyRepository` | `app.ai_policies` (root) | **YES** | **YES** |
| 21| A-21 `KnowledgeArticle`| D14 | `KnowledgeArticleRepository`| `app.knowledge_articles` (root), `app.knowledge_revisions` | **YES** | **YES** |
| 22| A-22 `Metric` | D20 | `MetricRepository` | `app.metrics` (root) | **YES** | **YES** |
| 23| A-23 `Notification` | D17 | `NotificationRepository` | `app.notifications` (root) | **YES** | **YES** |
| 24| A-24 `Task` | D18 | `TaskRepository` | `app.tasks` (root), `app.task_activities`, `app.task_reminders` | **YES** | **YES** |
| 25| A-25 `IntegrationAdapter`| D19| `IntegrationAdapterRepository`| `app.integration_adapters` (root) | **YES** | **YES** |
| 26| A-26 `FeatureFlag` | D19 | `FeatureFlagRepository` | `app.feature_flags` (root) | **YES** | **YES** |
| 27| A-27 `AuditRecord` | D20 | `AuditRecordRepository` | `audit.audit_records` (root, partitioned, immutable) | **NO** (Immutable) | **NO** (Append-only) |

---

## 4. Aggregate Root Domain Event Lifecycle

Aggregate roots inherit from `AggregateRoot`:

```python
from dataclasses import dataclass, field
from typing import List, Optional
from datetime import datetime
from uuid import UUID

@dataclass
class DomainEvent:
    event_id: UUID
    occurred_at: datetime
    aggregate_id: UUID
    tenant_id: UUID
    event_type: str
    payload: dict

@dataclass
class AggregateRoot:
    id: UUID
    tenant_id: UUID
    version: int = 1
    deleted_at: Optional[datetime] = None
    _uncommitted_events: List[DomainEvent] = field(default_factory=list, init=False, repr=False)
    
    def record_event(self, event: DomainEvent) -> None:
        """Record a domain event to be dispatched upon persistence."""
        self._uncommitted_events.append(event)
        
    def poll_uncommitted_events(self) -> List[DomainEvent]:
        """Retrieve and clear all staged uncommitted domain events."""
        events = list(self._uncommitted_events)
        self._uncommitted_events.clear()
        return events
```

When an Application Service invokes `uow.commit()`, the Unit of Work extracts all uncommitted events via `poll_uncommitted_events()` and atomically inserts them into `outbox.event_dedup`, advances `outbox.aggregate_sequences`, and writes `outbox.outbox_events` in the exact same database transaction.
