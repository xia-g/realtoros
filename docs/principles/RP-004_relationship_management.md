# RP-004 — Relationship Management

## Principle ID

RP-004

## Name

Relationship Management

## Owner Approved

Yes

## Business Purpose

Client-property-deal-transaction relationships: deals linked to clients, properties, documents, tasks, workflows, checkpoints, and participants.

## Scope

- Deal-client-property relationships
- Deal participants
- Deal workflows and stages
- Deal checkpoints and transitions
- Deal document packages

## Out-of-Scope Boundaries

- Multi-party transaction escrow
- Cross-agency deal sharing

## Functional Expectations

Deal lifecycle from lead to registration with relationship tracking between deals, clients, properties, documents, tasks, workflows, and checkpoints.

## Acceptance Criteria

- Deal lifecycle state machine (lead → document_review → ready_for_accounting → completed)
- Deal stage transitions with condition verification
- Deal stage transitions with condition verification
- Deal participants linked to deals and clients
- Deal documents linked to deals and clients
- Deal checkpoints linked to deal stages

## Backend Modules

- backend/services/deal_service.py
- backend/repositories/deal_repository.py
- backend/services/deal_lifecycle_service.py

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

- public.deals
- public.deal_participants
- public.deal_document_packages
- public.deal_stage_transitions
- public.deal_checkpoints

## API Endpoints

- backend/api/routes/deals.py
- backend/api/routes/deal_workflow.py
- backend/api/routes/sla.py

## Related Principles

RP-001, RP-003, RP-004, RP-005, RP-006, RP-007

## Automated Tests

Deal lifecycle unit tests exist

## Verification Evidence

- ADR-042 (Accepted)
- backend/models/deal.py (_GUARDED_FIELDS)
- Migration 042b (lifecycle_stage column + CHECK + NOT NULL)
- Migration 045 (SLA progress/breach)

## Current Status

PARTIAL

## Confidence

PARTIALLY VERIFIED
