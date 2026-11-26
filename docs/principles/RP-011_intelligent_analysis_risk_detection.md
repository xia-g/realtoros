# RP-011 — Intelligent Analysis and Risk Detection

## Principle ID

RP-011

## Name

Intelligent Analysis and Risk Detection

## Owner Approved

Yes

## Business Purpose

AI-powered document analysis, inconsistency detection, deadline monitoring, and risk assessment for real estate transactions.

## Scope

- AI document analysis and classification
- Inconsistency detection in documents and deals
- Deadline monitoring (SLA tracking)
- Risk assessment for deals
- AI audit services

## Out-of-Scope Boundaries

- Predictive analytics beyond deal risk
- External risk data integration

## Functional Expectations

AI analyzes documents for inconsistencies, monitors deadlines, and assesses deal risk. Documents are processed through OCR and semantic analysis, with risk flags raised for inconsistencies.

## Acceptance Criteria

- AI document analysis and classification
- Inconsistency detection in documents and deals
- Deadline monitoring (SLA tracking)
- Risk assessment for deals
- AI audit services

## Backend Modules

- backend/ai/classifier/
- backend/ai/embeddings/
- backend/ai/extraction/
- backend/ai/graph/
- backend/ai/ocr/
- backend/ai/pipeline/
- backend/ai/providers/
- backend/ai/resolution/
- backend/ai/search/
- backend/services/ai_audit_service.py
- backend/services/risk_assessment_service.py

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

- public.ai_call_log
- public.agent_tool_calls

## API Endpoints

- backend/api/routes/processing.py

## Related Principles

RP-001, RP-007, RP-010, RP-012

## Automated Tests

AI tests exist

## Verification Evidence

- README.md: OCR Node (Tesseract 5 CPU), Qwen2.5-32B (llama.cpp), intfloat/multilingual-e5-small

## Current Status

PARTIAL

## Confidence

PARTIALLY VERIFIED
