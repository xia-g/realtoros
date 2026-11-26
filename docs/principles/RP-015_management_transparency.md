# RP-015 — Management Transparency

## Principle ID

RP-015

## Name

Management Transparency

## Owner Approved

Yes

## Business Purpose

Observability, metrics, reporting, and health checks for management oversight of the platform.

## Scope

- Metrics collection and exposition (Prometheus text format)
- Health check endpoints
- Observability exporters
- System state snapshots

## Out-of-Scope Boundaries

- External monitoring system integration
- Alerting rule configuration beyond basic metrics

## Functional Expectations

Management transparency through metrics collection, health checks, observability exporters, and system state snapshots.

## Acceptance Criteria

- Metrics collection and exposition (Prometheus text format)
- Health check endpoints
- Observability exporters
- System state snapshots

## Backend Modules

- backend/accounting/metrics/collector.py
- backend/accounting/metrics/exporter.py
- backend/core/observability.py

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

- accounting.system_metrics_snapshot
- accounting.control_action
- accounting.approval_workflow

## API Endpoints

- GET /metrics
- /health

## Related Principles

RP-001, RP-008, RP-013

## Automated Tests

Observability tests exist

## Verification Evidence

- P4-05.2C Phase 3A (19 metrics, FORBIDDEN_METRIC_TOKENS)
- P4-05.2C Phase 3B (PostgreSQL FILTER fix)

## Current Status

PARTIAL

## Confidence

VERIFIED
