# RP-006 — Transaction Lifecycle Management

## Principle ID

RP-006

## Name

Transaction Lifecycle Management

## Owner Approved

Yes

## Business Purpose

Deal lifecycle management from lead to registration with state machine, checkpoint gating, and event emission.

## Scope

- Deal lifecycle state machine
- Checkpoint gating for stage transitions
- Event emission on state changes
- SLA tracking with breach detection

## Out-of-Scope Boundaries

- Multi-party escrow workflows
- Cross-agency deal handoff

## Functional Expectations

Deal lifecycle management from lead to registration with state machine transitions, checkpoint gating, SLA tracking, and event emission.

## Acceptance Criteria

- Deal lifecycle state machine (lead → document_review → ready_for_accounting → completed)
- Checkpoint gating for stage transitions
- SLA tracking with breach detection
- Event emission on state changes

## Backend Modules

- backend/services/deal_lifecycle_service.py
- backend/api/routes/deal_workflow.py

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

- public.deals
- public.deal_checkpoints
- public.deal_slas
- public.deal_playbooks
- public.deal_playbook_stages
- public.deal_playbook_checkpoints

## API Endpoints

- backend/api/routes/deal_workflow.py
- backend/api/routes/sla.py
- backend/api/routes/deal_workflow_start.py

## Related Principles

RP-001, RP-003, RP-004, RP-005, RP-007

## Automated Tests

Deal lifecycle unit tests exist

## Verification Evidence

- ADR-042 (Accepted)
- backend/models/deal.py (lifecycle_stage, _GUARDED_FIELDS)
- Migration 042b (lifecycle_stage column + CHECK + NOT NULL)
- Migration 045 (SLA progress/breach)

## Current Status

PARTIAL

## Confidence

VERIFIED
