# D04 — Application Services & Use Cases Architecture

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D04  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE (R1 RECONCILED)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-002`, `ADR-P0.6-D-004`, `ADR-P0.6-D-005`  
**Reconciliation Target:** `C08 §7, §11`, `C15 §7` (Consumer deduplication, ordering, and DLQ triage)

---

## 1. Application Layer Responsibilities

The Application Layer is the orchestrator of business use cases. It sits directly between the API Transport layer and the Domain model:
1. **Transaction Management:** Demarcates transactional boundaries using the `UnitOfWork` pattern.
2. **Security & Context Enforcement:** Verifies that the current actor has permission to execute the use case within the bound `TenantContext`.
3. **Domain Invocation:** Retrieves aggregates from repositories, invokes domain methods, and passes output to presentation DTOs.
4. **Event Coordination:** Collects uncommitted domain events emitted by aggregates and stages them in the Transactional Outbox.
5. **No Business Rules in Handlers:** Business invariant validation belongs strictly inside Domain Entities and Invariants; application services merely coordinate.

---

## 2. Command & Query Separation (CQRS)

REALTOROS adopts a pragmatic CQRS design within each domain module:

```mermaid
flowchart LR
    subgraph API["FastAPI Transport"]
        REQ["HTTP Request"]
    end
    
    subgraph APP["Application Layer"]
        CH["Command Handler (Mutating)"]
        QH["Query Handler (Read-Only)"]
    end
    
    subgraph DOMAIN["Domain & Persistence"]
        AGG["Aggregate Root"]
        UOW["UnitOfWork + Outbox"]
        READ_DB["Fast Read Projection (app_readonly_rep)"]
    end
    
    REQ -->|"POST / PUT / DELETE"| CH
    REQ -->|"GET"| QH
    
    CH -->|"Load / Mutate"| AGG
    CH -->|"Commit & Stage Events"| UOW
    QH -->|"Query Projections"| READ_DB
```

### 2.1 Command Handlers
- Pure mutating operations.
- Takes a typed `Command` dataclass (e.g., `AdvanceDealStageCommand`, `CreateListingCommand`).
- Executes within a write transaction on connection role `app_runtime`.
- Loads exactly one primary Aggregate Root, invokes domain state transition, and persists via `uow.commit()`.

### 2.2 Query Handlers
- Pure read-only operations.
- Takes a typed `Query` dataclass (e.g., `GetDealSummaryQuery`, `SearchPropertiesQuery`).
- Executes within a read transaction on connection role `app_readonly_rep` (or `app_runtime`).
- Can bypass ORM aggregate reconstruction for performance, executing optimized relational projections directly into output DTOs.
- Guaranteed zero side effects.

---

## 3. Standard Command Handler Implementation Pattern

```python
from dataclasses import dataclass
from uuid import UUID
from backend.platform.session.context import TenantContext
from backend.domains.deal.domain.repository import DealRepository
from backend.platform.errors.base import NotFoundError, ConcurrencyError

@dataclass(frozen=True)
class AdvanceDealStageCommand:
    deal_id: UUID
    target_stage: str
    expected_version: int

class AdvanceDealStageHandler:
    def __init__(self, uow_factory, deal_repo: DealRepository):
        self._uow_factory = uow_factory
        self._deal_repo = deal_repo

    async def handle(self, cmd: AdvanceDealStageCommand, ctx: TenantContext) -> DealDTO:
        async with self._uow_factory(ctx) as uow:
            # 1. Retrieve aggregate within tenant scope
            deal = await self._deal_repo.get_by_id(cmd.deal_id)
            if not deal:
                raise NotFoundError(f"Deal {cmd.deal_id} not found in tenant {ctx.tenant_id}")
                
            # 2. Check optimistic locking version
            if deal.version != cmd.expected_version:
                raise ConcurrencyError("Deal was modified by another transaction")

            # 3. Execute domain state transition (invariants checked here)
            deal.advance_stage(target_stage=cmd.target_stage, actor_id=ctx.user_id)

            # 4. Save aggregate (stages uncommitted events into outbox)
            await self._deal_repo.save(deal)
            
            # 5. Commit transaction & outbox events atomically
            await uow.commit()

            return DealDTO.from_entity(deal)
```

---

## 4. Cross-Aggregate Saga Orchestration & Consumer Reliability

When a business process spans multiple aggregates (e.g., Deal Completion requiring Payment Settlement and Document Finalization), execution follows the **Choreographed Saga Pattern** mediated by the Transactional Outbox:

### 4.1 Consumer Deduplication Store (`app.consumer_dedup_log`)
To uphold the at-least-once delivery contract from Package C (`C08 §11` and `C15 §7`), event consumers MUST be strictly idempotent:
1. Every consumer executes within a bound session: `app.bind_session(tenant_id, NULL, 'WORKER', service_id)`.
2. Inside the consumer's business transaction, the consumer inserts into `app.consumer_dedup_log (consumer_name, event_id, processed_at)` with `ON CONFLICT DO NOTHING`.
3. If the insert affects 0 rows, the event has already been applied; the consumer skips execution immediately.

### 4.2 Strict Per-Aggregate Sequence Ordering
Consumers inspect `aggregate_seq`:
- If an event arrives with `aggregate_seq > expected_seq`, it is placed in an in-memory reordering buffer or rejected for scheduled redelivery.
- Events for the same `aggregate_id` are processed in strict ascending sequence.

### 4.3 Dead-Letter Queue (DLQ) Triage Contract
Per `C08 §7`:
- If an event fails processing across 5 consecutive retry attempts, the publisher moves it to `outbox.dead_letter_events`.
- **Operator-Driven Triage:** Moving an event out of the DLQ requires explicit human operator action via the administrative API (`POST /api/v1/platform/dlq/{event_id}/replay`). Automatic continuous loops are forbidden to prevent poisoning consumer queues.
