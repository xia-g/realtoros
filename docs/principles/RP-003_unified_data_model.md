# RP-003 — Unified Data Model

## Principle ID

RP-003

## Name

Unified Data Model

## Owner Approved

Yes

## Business Purpose

A single coherent data model across all domains (accounting, compliance, automation, public domain).

## Scope

- SQLAlchemy DeclarativeBase with UUIDMixin and TimestampMixin
- Consistent UUID primary keys
- Consistent timestamps (created_at, updated_at)
- Four schemas: public, accounting, compliance, automation

## Out-of-Scope Boundaries

- Multi-database deployment
- NoSQL stores
- External data warehousing

## Functional Expectations

Single coherent data model across all domains with consistent primary keys, timestamps, and schema organization.

## Acceptance Criteria

- SQLAlchemy DeclarativeBase base class
- UUIDMixin with UUID primary keys
- TimestampMixin with created_at/updated_at
- Four schemas: public, accounting, compliance, automation

## Backend Modules

- backend/database.py
- backend/models/
- backend/repositories/

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

All tables in public/accounting/compliance/automation schemas (~48 tables)

## API Endpoints

All route modules under /api/v1

## Related Principles

RP-001, RP-004, RP-005, RP-006, RP-007, RP-008

## Automated Tests

Schema equivalence not yet tested

## Verification Evidence

- backend/database.py: DeclarativeBase
- backend/models/base.py: UUIDMixin, TimestampMixin

## Current Status

PARTIAL

## Confidence

PARTIALLY VERIFIED
