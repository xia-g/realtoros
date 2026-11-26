# RP-001 — Unified Platform

## Principle ID

RP-001

## Name

Unified Platform

## Owner Approved

Yes

## Business Purpose

A unified intelligent operating platform for the real estate market that connects real estate agencies, independent agents, teams, clients, properties, transactions, documents, financial operations and business processes into one coherent system.

## Scope

- Document processing pipeline (OCR, semantic analysis, classification)
- Deal management (full lifecycle from lead to registration)
- Russian tax accounting (USN/OSNO/PSN)
- Compliance checking (deal completeness validation)
- Knowledge management (document-to-knowledge graph pipeline)
- Automation (task scheduling and execution, feature-flagged)
- Notification delivery (feature-flagged)

## Out-of-Scope Boundaries

- Multi-region deployment (Russian Federation only)
- Mobile applications
- Third-party API integrations beyond document import
- Production deployment (NGINX, SSL, DNS — pending)

## Functional Expectations

Users manage their complete operational workflow — from the first client interaction to transaction completion, financial accounting and subsequent relationship management — within a single platform.

## Acceptance Criteria

- Single platform connects agencies, agents, teams, clients, properties, transactions, documents, financial operations and business processes
- AI-powered backend (FastAPI) and Next.js frontend
- PostgreSQL 17 database with accounting, compliance and automation schemas
- Document processing with OCR (Tesseract 5 CPU) and semantic analysis
- Deal lifecycle state machine with checkpoint gating
- Event-driven accounting with exactly-once reservation
- Compliance validation against regulatory checkpoints

## Backend Modules

- backend/api/ (route modules)
- backend/services/ (business services)
- backend/accounting/ (accounting subsystem)
- backend/compliance/ (compliance checking)
- backend/ai/ (AI document analysis)

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

~48 tables across public/accounting/compliance/automation schemas

## API Endpoints

~45 routes under /api/v1

## Related Principles

RP-002, RP-003, RP-004, RP-005, RP-006, RP-007, RP-008

## Automated Tests

- 183 regression + integration tests (docs/project_status.md line 18)
- 99 unit accounting tests
- 1172 unit automation tests

## Verification Evidence

- README.md: Tech stack and architecture
- PRODUCT_SPECIFICATION.md: Functional scope F1–F9
- MODULE_REGISTER.md: Module status matrix
- IMPLEMENTATION_STATUS.md: Implementation status (COMPLETE)
- backend/api/router.py: ~45 route modules

## Current Status

PARTIAL

## Confidence

VERIFIED
