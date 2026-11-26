# RP-017 — Security and Tenant Isolation

## Principle ID

RP-017

## Name

Security and Tenant Isolation

## Owner Approved

Yes

## Business Purpose

organization_id boundary on all accounting data; multi-organization isolation; role-based access control.

## Scope

- Multi-tenant organization isolation
- organization_id boundary on all accounting data
- Role-based access control (accountant, auditor, admin, system_operator, readonly)

## Out-of-Scope Boundaries

- Cross-tenant data sharing
- External identity provider integration beyond JWT/OAuth

## Functional Expectations

organization_id boundary on all accounting data; multi-organization isolation; role-based access control.

## Acceptance Criteria

- organization_id boundary on all accounting data
- Multi-organization isolation
- Role-based access control (accountant, auditor, admin, system_operator, readonly)

## Backend Modules

- backend/services/organization/
- backend/accounting/services/onboarding.py
- backend/accounting/orchestrator/dsn_guard.py

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

- compliance.organization_profiles
- compliance.company_organization_mapping
- public.organization_members

## API Endpoints

- backend/api/routes/organizations_v2.py

## Related Principles

RP-001, RP-002, RP-003, RP-004, RP-008

## Automated Tests

- 87 tests (Phase 0.3, commit 3fe18e8)
- 41 tenant/compliance/cli tests

## Verification Evidence

- ADR-005 (Accepted)
- ADR-054 (Accepted)
- Migration 044 (deals.organization_id FK)
- Migration 065 (company_organization_mapping table)
- Migration 066 (FK restrict on mapping table)

## Current Status

COMPLETE

## Confidence

VERIFIED
