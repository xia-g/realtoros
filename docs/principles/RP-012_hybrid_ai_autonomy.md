# RP-012 — Hybrid AI Autonomy

## Principle ID

RP-012

## Name

Hybrid AI Autonomy

## Owner Approved

Yes

## Business Purpose

AI analyzes documents and structured business information, extracts and classifies information, identifies missing/inconsistent/suspicious data, monitors deadlines and process states, recommends next actions, and executes explicitly authorized routine operations. Financially significant, legally significant and irreversible operations must have appropriate authorization and traceability. AI escalates important, sensitive or irreversible decisions to authorized humans.

## Scope

- Document analysis and information extraction
- Missing/inconsistent/suspicious data identification
- Deadline and process state monitoring
- Next action recommendation
- Explicitly authorized routine operation execution
- Human escalation for significant decisions

## Out-of-Scope Boundaries

- Autonomous financial decisions without human authorization
- Autonomous legal decisions without human authorization
- Autonomous irreversible decisions without human authorization

## Functional Expectations

AI operates within explicit permissions, audit requirements and business invariants. Financially significant, legally significant and irreversible operations must have appropriate authorization and traceability. AI escalates important, sensitive or irreversible decisions to authorized humans.

## Acceptance Criteria

- AI analysis and information extraction
- Missing/inconsistent/suspicious data identification
- Deadline and process state monitoring
- Next action recommendation
- Explicitly authorized routine operation execution
- Human escalation for significant decisions

## Backend Modules

- backend/accounting/orchestrator/create_canary.py
- backend/accounting/orchestrator/event_dispatcher.py
- backend/accounting/orchestrator/supervisor.py
- backend/services/accounting/posting.py
- backend/services/accounting/closing.py

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

- accounting.event_identity_reservation
- accounting.automation_dead_letters

## API Endpoints

- backend/accounting/orchestrator/run_worker.py (CLI)
- Accounting control routes

## Related Principles

RP-001, RP-008, RP-013, RP-017

## Automated Tests

- G1–G10 idempotency tests (10/10)
- 16 concurrent worker tests
- G9 worker restart test

## Verification Evidence

- P4-05.2B-R4 (idempotency verified)
- create_canary.py lines 148-154 (ON CONFLICT DO NOTHING + retry loop)
- pg_advisory_xact_lock serialization verified
- UniqueViolationError (sqlstate 23505) catchable

## Current Status

PARTIAL

## Confidence

PARTIALLY VERIFIED
