# D08 — Transactional Outbox Integration & Event Publishing

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D08  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE (R1 RECONCILED)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-005`, `ADR-P0.6-C-005`  
**Reconciliation Target:** `C08 §1.3, §2.2–2.3, §5, §6.5` (Composite PK, `event_dedup`, `aggregate_sequences`, backoff formula)

---

## 1. Outbox Philosophy: Guaranteed At-Least-Once Delivery

To eliminate dual-write hazards and distributed transactions across microservices or queues, REALTOROS adopts a **Centralized Transactional Outbox** pattern, specified in Package C (`C08_TRANSACTIONAL_OUTBOX_ARCHITECTURE.md`).

When a business operation mutates aggregate state:
1. The aggregate state update and the domain event record are written to the database **in the exact same SQL transaction**.
2. If the transaction commits, both the state change and the event are persisted.
3. If the transaction rolls back, neither is persisted.
4. An autonomous background publisher daemon polls unconsumed events from `outbox.outbox_events` and dispatches them to internal handlers or external message brokers.

---

## 2. Global Event Identity & Physical Outbox Schema (D1-HIGH-03)

### 2.1 The Partitioning Constraint on Global Identity
Because `outbox.outbox_events` is range-partitioned monthly by `occurred_at`, PostgreSQL requires the partition key to be part of the primary key. Therefore:
- **Composite Primary Key:** `PRIMARY KEY (occurred_at, event_id)` on `outbox.outbox_events`.
- A unique index on `outbox.outbox_events` alone **cannot** guarantee global uniqueness of `event_id` across different partitions.

### 2.2 Global Deduplication Table (`outbox.event_dedup`)
To guarantee global uniqueness of `event_id` across all partitions and time horizons without partition pruning overhead, Package C specifies the dedicated unpartitioned side-table:

```sql
CREATE TABLE outbox.event_dedup (
    event_id    uuid        PRIMARY KEY,
    occurred_at timestamptz NOT NULL,
    inserted_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
```

### 2.3 Strict Aggregate Sequence Authority (`outbox.aggregate_sequences`)
To ensure deterministic, gap-free, sequential ordering of domain events per aggregate root:

```sql
CREATE TABLE outbox.aggregate_sequences (
    aggregate_type text   NOT NULL,
    aggregate_id   uuid   NOT NULL,
    current_seq    bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (aggregate_type, aggregate_id)
);
```

---

## 3. Atomic UnitOfWork Producer Staging (D1-HIGH-03)

When an Application Service commits a business transaction via `uow.commit()`, the following statements execute atomically within the primary SQL transaction:

```mermaid
sequenceDiagram
    autonumber
    participant App as Application Service
    participant UoW as Unit of Work
    participant DB as PostgreSQL Transaction

    App->>UoW: uow.commit()
    UoW->>DB: Mutate Aggregate State (app.* tables)
    UoW->>DB: INSERT INTO outbox.event_dedup (event_id, occurred_at)
    Note over DB: Enforces global event_id uniqueness across all partitions
    UoW->>DB: INSERT INTO outbox.aggregate_sequences ... ON CONFLICT DO UPDATE SET current_seq = current_seq + 1 RETURNING current_seq
    Note over DB: Allocates exact consecutive aggregate_seq
    UoW->>DB: INSERT INTO outbox.outbox_events (event_id, tenant_id, aggregate_type, aggregate_id, aggregate_seq, occurred_at, event_type, payload, status='PENDING')
    UoW->>DB: COMMIT;
```

### 3.1 Python Producer Code Contract
```python
async def commit(self):
    events = self._collect_staged_events()
    
    for event in events:
        # 1. Enforce global event identity via dedup side-table
        await self._session.execute(
            text("INSERT INTO outbox.event_dedup (event_id, occurred_at) VALUES (:eid, :occ)"),
            {"eid": str(event.event_id), "occ": event.occurred_at}
        )
        
        # 2. Allocate consecutive per-aggregate sequence
        res = await self._session.execute(
            text("""
                INSERT INTO outbox.aggregate_sequences (aggregate_type, aggregate_id, current_seq)
                VALUES (:atype, :aid, 1)
                ON CONFLICT (aggregate_type, aggregate_id)
                DO UPDATE SET current_seq = outbox.aggregate_sequences.current_seq + 1
                RETURNING current_seq
            """),
            {"atype": event.aggregate_type, "aid": str(event.aggregate_id)}
        )
        allocated_seq = res.scalar_one()
        
        # 3. Insert partitioned outbox record with allocated sequence
        await self._session.execute(
            text("""
                INSERT INTO outbox.outbox_events (
                    event_id, tenant_id, aggregate_type, aggregate_id,
                    aggregate_seq, occurred_at, event_type, payload, status
                ) VALUES (
                    :event_id, :tenant_id, :aggregate_type, :aggregate_id,
                    :aggregate_seq, :occurred_at, :event_type, :payload, 'PENDING'
                )
            """),
            {
                "event_id": str(event.event_id),
                "tenant_id": str(event.tenant_id),
                "aggregate_type": event.aggregate_type,
                "aggregate_id": str(event.aggregate_id),
                "aggregate_seq": allocated_seq,
                "occurred_at": event.occurred_at,
                "event_type": event.event_type,
                "payload": json.dumps(event.payload),
            }
        )
        
    await self._session.commit()
```

---

## 4. The Publisher Daemon & Exponential Backoff (D1-LOW-02)

The Outbox Publisher runs as an autonomous background daemon under database role `outbox_publisher` (tenant-free):
1. **Batch Claiming:** Calls `outbox.claim_batch(batch_size => 50, lease_seconds => 30)` using `FOR UPDATE SKIP LOCKED`.
2. **Exponential Backoff Formula (C08 §6.5):**
   When event delivery fails, `failed_attempts` is incremented, and `next_attempt_at` is scheduled using truncated exponential backoff with full jitter:
   $$\text{delay} = \min\left(M, B \times 2^{\text{failed\_attempts}}\right) \pm \text{jitter}$$
   where base backoff $B = 1.0\,\text{s}$, maximum backoff $M = 300.0\,\text{s}$, and jitter $\in [0, 0.5 \times \text{delay}]$.
3. **Dead-Letter Triage:** If `failed_attempts >= 5`, the event is transitioned to status `DEAD_LETTER` and archived into `outbox.dead_letter_events`. Replaying dead-lettered events requires human operator triage.
