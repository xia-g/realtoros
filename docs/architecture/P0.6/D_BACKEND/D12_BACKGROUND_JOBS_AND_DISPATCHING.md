# D12 — Background Jobs & Asynchronous Dispatching

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D12  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-001`, `ADR-P0.6-D-005`

---

## 1. Background Worker Architecture

REALTOROS separates synchronous web API servicing from asynchronous task execution. Long-running or deferred tasks are processed by dedicated background workers:

```mermaid
flowchart TD
    subgraph WEB["FastAPI Web Processes (app_runtime)"]
        API["HTTP Endpoints"] --> UOW["Transaction + Outbox Staging"]
    end
    
    subgraph DB["PostgreSQL 17"]
        OUTBOX["outbox.outbox_events (Partitioned)"]
        APP_DB["app.* Tables"]
    end
    
    subgraph WORKERS["Background Workers"]
        PUB["OutboxPublisherWorker (outbox_publisher role)"]
        CONSUMER["DomainEventConsumerWorker (app_runtime / WORKER actor)"]
        SCHED["CronScheduledWorker (Scheduled SLA/Tax/Partition Jobs)"]
    end
    
    UOW -->|"Atomic Insert"| OUTBOX
    PUB -->|"claim_batch(50, 30)"| OUTBOX
    PUB -->|"Dispatch Event"| CONSUMER
    CONSUMER -->|"app.bind_session(tenant, NULL, WORKER)"| APP_DB
    SCHED -->|"app.bind_session(tenant, NULL, WORKER)"| APP_DB
```

---

## 2. Worker Taxonomy & Security Contexts

| Worker Type | Primary Function | DB Role | Session Prologue | Isolation Scope |
|---|---|---|---|---|
| **`OutboxPublisherWorker`** | Polls `outbox.outbox_events`, claims batches with leases, dispatches to event bus | `outbox_publisher` | **None (Tenant-free)** | Access restricted strictly to `outbox` schema via security-definer procedures |
| **`DomainEventConsumerWorker`** | Consumes events, executes cross-domain sagas, updates read projections | `app_runtime` | `app.bind_session(tenant_id, NULL, 'WORKER')` | Tenant-scoped via RLS; executes with system worker permissions |
| **`CronScheduledWorker`** | Periodic jobs: SLA alerts, listing expiry, cadastral sync, monthly audit partition creation | `app_runtime` | `app.bind_session(tenant_id, NULL, 'WORKER')` | Tenant-scoped per scheduled job |

---

## 3. Worker Concurrency & Lease Management

1. **Advisory Locking / Skip Locked:** Workers claim tasks using `FOR UPDATE SKIP LOCKED`, preventing race conditions across horizontally scaled worker instances.
2. **Lease Expiration Heartbeat:** Long-running jobs update their lease timestamp every 15 seconds. If a worker crashes, the abandoned lease expires after 30 seconds and is safely reclaimed by another worker.
3. **Graceful Shutdown (`SIGTERM` / `SIGINT`):** Workers intercept termination signals, finish active in-flight tasks within a 15-second grace period, release uncompleted leases, and close database connection pools cleanly.
