# RP-007 — Document Management and Intelligence

## Principle ID

RP-007

## Name

Document Management and Intelligence

## Owner Approved

Yes

## Business Purpose

Document upload, OCR, semantic analysis, classification, deal resolution, and promotion to accounting events.

## Scope

- Document upload with metadata
- OCR (Tesseract 5 CPU, rus+eng)
- Semantic analysis and classification
- Deal resolution (match document to existing deal)
- Domain pipeline bridge (facts → agreement → identity → evolution → graph → provenance → revision)

## Out-of-Scope Boundaries

- Multi-format document conversion beyond OCR
- External document storage integration

## Functional Expectations

Documents are uploaded, processed through OCR and semantic analysis, classified, resolved to deals, and promoted to accounting events through the knowledge pipeline.

## Acceptance Criteria

- Document upload with metadata
- OCR processing with Tesseract 5 (CPU, rus+eng)
- Semantic analysis and classification
- Deal resolution matching documents to existing deals
- Domain pipeline bridge from facts through revision

## Backend Modules

- backend/services/document_intake/
- backend/services/document_lifecycle.py
- backend/services/document_package_service.py

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

- public.document_intake
- accounting.document_intake

## API Endpoints

- backend/api/routes/documents.py
- backend/api/routes/uploads.py
- backend/api/routes/promote_to_deal.py

## Related Principles

RP-001, RP-003, RP-004, RP-006, RP-008

## Automated Tests

- 14 document-to-accounting E2E scenarios

## Verification Evidence

- Checkpoint 3 (cf72d96) — DocumentEventBridgeService
- Checkpoint 4 (eef44b6) — 14-scenario E2E integration test suite
- Migration 048 (public.document_intake)
- Migration 063 (accounting.document_intake)

## Current Status

PARTIAL

## Confidence

VERIFIED
