# RP-013 — Human Control and Accountability

## Principle ID

RP-013

## Name

Human Control and Accountability

## Owner Approved

Yes

## Business Purpose

Authorization and traceability for financially significant, legally significant and irreversible operations. AI escalates important decisions to authorized humans.

## Scope

- Execution budget enforcement (atomic MAX_TOTAL_EVENTS reservation)
- Advisory lock serialization for concurrent operations
- Dead letter queue cutoff for failed operations
- Worker supervision and lifecycle management
- Operator override audit trails

## Out-of-Scope Boundaries

- Autonomous financial decision-making without human approval
- Autonomous legal decision-making without human approval
- Autonomous irreversible decision-making without human approval

## Functional Expectations

AI operates within explicit permissions, audit requirements and business invariants. Financially significant, legally significant and irreversible operations must have appropriate authorization and traceability. AI escalates important, sensitive or irreversible decisions to authorized humans.

## Acceptance Criteria

- Execution budget enforcement (atomic MAX_TOTAL_EVENTS reservation)
- Advisory lock serialization for concurrent operations
- Dead letter queue cutoff for failed operations
- Worker supervision and lifecycle management
- Operator override audit trails

## Backend Modules

- backend/accounting/orchestrator/supervisor.py
- backend/accounting/orchestrator/run_worker.py
- backend/accounting/orchestrator/execution_budget.py
- backend/accounting/orchestrator/job_scheduler.py

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

- accounting.automation_dead_letters
- accounting.automation_job_executions

## API Endpoints

- backend/accounting/orchestrator/verify_decision.py (CLI)
- Accounting control routes

## Related Principles

RP-001, RP-008, RP-012, RP-017

## Automated Tests

- G9 worker restart test
- Canary concurrency tests

## Verification Evidence

- Execution budget atomic MAX_TOTAL_EVENTS reservation
- pg_advisory_xact_lock serialization
- DLQ cutoff

## Current Status

PARTIAL

## Confidence

PARTIALLY VERIFIED
