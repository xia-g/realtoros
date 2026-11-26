# RP-005 — Property Management

## Principle ID

RP-005

## Name

Property Management

## Owner Approved

Yes

## Business Purpose

Property lifecycle management with cadastral number (кадастровый номер) as the definitive Russian property identifier.

## Scope

- Property creation and management
- Cadastral number tracking
- Property type classification

## Out-of-Scope Boundaries

- Property valuation
- Property listing syndication

## Functional Expectations

Properties are managed with cadastral numbers as definitive identifiers. Partial unique index on cadastral_number WHERE cadastral_number IS NOT NULL.

## Acceptance Criteria

- Property creation with cadastral_number
- Partial unique index on cadastral_number WHERE NOT NULL
- Property type management

## Backend Modules

- backend/services/property_service.py
- backend/repositories/property_repository.py

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

- public.properties

## API Endpoints

- backend/api/properties.py

## Related Principles

RP-001, RP-003, RP-004, RP-006

## Automated Tests

Property tests exist

## Verification Evidence

- Migration 037 (cadastral_number partial unique index WHERE cadastral_number IS NOT NULL)

## Current Status

PARTIAL

## Confidence

VERIFIED
