# RP-002 — Multi-level Market Audience

## Principle ID

RP-002

## Name

Multi-level Market Audience

## Owner Approved

Yes

## Business Purpose

The platform is designed for real estate agencies, independent real estate agents, real estate teams, organizations and other participants in the real estate market. Clients interact with the platform through authorized workflows. The architecture must support different organizational structures, user roles, permissions and tenant boundaries.

## Scope

- Multi-tenant organization isolation
- User roles and permissions
- Company-to-organization mapping (1:N)
- Tenant-scoped data access

## Out-of-Scope Boundaries

- Multi-region deployment (Russian Federation only)
- International expansion

## Functional Expectations

Architecture supports different organizational structures, user roles, permissions and tenant boundaries. REALTOROS is not limited to a single agency or individual agent.

## Acceptance Criteria

- Organization profiles with tax regime, INN, region
- Company-to-organization mapping with FK restrict
- Tenant-scoped data access (organization_id boundary)
- Role-based access (accountant, auditor, admin, system_operator, readonly)

## Backend Modules

- backend/services/organization/
- backend/compliance/

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

- compliance.organization_profiles
- compliance.company_organization_mapping
- public.organization_members

## API Endpoints

- backend/api/routes/organizations_v2.py

## Related Principles

RP-001, RP-017

## Automated Tests

- 87 tests (Phase 0.3, commit 3fe18e8)
- 41 tenant/compliance/cli tests

## Verification Evidence

- Migration 043 (organization_profiles)
- Migration 065 (company_organization_mapping)
- Migration 066 (FK restrict)
- ADR-054 (Accepted)
- docs/project_status.md line 69

## Current Status

PARTIAL

## Confidence

VERIFIED
