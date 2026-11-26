# D13 — Observability & Diagnostics Architecture

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D13  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-001`

---

## 1. Observability Pillars

REALTOROS incorporates end-to-end observability across all four pillars:

```mermaid
flowchart LR
    APP["FastAPI Application & Workers"]
    
    APP --> LOGS["Structured JSON Logs (stdout)"]
    APP --> METRICS["Prometheus Metrics (/metrics)"]
    APP --> TRACES["OpenTelemetry Spans (OTLP)"]
    APP --> HEALTH["Health Probes (/healthz)"]
    
    LOGS --> LOG_AGGR["Centralized Log Aggregator"]
    METRICS --> PROM["Prometheus / Grafana"]
    TRACES --> JAEGER["Distributed Tracing Collector"]
    HEALTH --> K8S["Container Orchestrator / NGINX"]
```

---

## 2. Structured JSON Logging Contract

All application logs are emitted to `stdout` in single-line JSON format with strict standard fields:

```json
{
  "timestamp": "2026-11-22T17:26:26.123Z",
  "level": "INFO",
  "logger": "backend.domains.deal.handlers",
  "message": "Deal stage advanced successfully",
  "correlation_id": "c7e2b1a0-9876-4321-fedc-ba9876543210",
  "tenant_id": "a1c5d9f0-1234-5678-9abc-def012345678",
  "user_id": "b2f6b8e8-6e5a-4e2a-9e1b-0e1a2b3c4d5e",
  "actor_type": "USER",
  "http_method": "POST",
  "http_path": "/api/v1/deals/b2f6b8e8/advance-stage",
  "status_code": 200,
  "duration_ms": 42.5,
  "deal_id": "b2f6b8e8-6e5a-4e2a-9e1b-0e1a2b3c4d5e",
  "from_stage": "NEGOTIATION",
  "to_stage": "DEPOSIT_PENDING"
}
```

---

## 3. Core Prometheus Metrics

Exported via endpoint `GET /metrics`:

| Metric Name | Type | Labels | Description |
|---|---|---|---|
| `http_requests_total` | Counter | `method`, `endpoint`, `status` | Total HTTP requests handled |
| `http_request_duration_seconds` | Histogram | `method`, `endpoint` | Latency distribution of HTTP endpoints |
| `outbox_events_pending_gauge` | Gauge | `tenant_id` | Number of unpublished events in outbox |
| `outbox_events_published_total` | Counter | `event_type` | Total events successfully published |
| `outbox_publish_latency_seconds` | Histogram | `event_type` | Time from event creation to successful publish |
| `ai_tool_executions_total` | Counter | `tool_name`, `status` | Total tool calls executed by AI agents |
| `ai_approvals_pending_gauge` | Gauge | `gate_type` | Unresolved HITL approval requests |
| `db_connection_pool_active` | Gauge | `role` | Currently borrowed database connections |
| `db_connection_pool_idle` | Gauge | `role` | Idle connections available in pool |

---

## 4. Health Check Endpoints

- **`GET /healthz/live` (Liveness Probe):** Returns `200 OK` if the web application process is responsive.
- **`GET /healthz/ready` (Readiness Probe):** Returns `200 OK` only when:
  1. Primary PostgreSQL connection pool can acquire and release a test socket.
  2. Transactional outbox lag is within acceptable bounds (< 1,000 pending events).
  3. Redis / in-memory cache connection is operational.
