# RP-010 — Unified Knowledge Base

## Principle ID

RP-010

## Name

Unified Knowledge Base

## Owner Approved

Yes

## Business Purpose

Document-to-knowledge graph pipeline with revision tracking, explainability, and provenance. Documents are transformed into structured knowledge with full revision history.

## Scope

- Document processing through knowledge pipeline
- Knowledge graph construction and traversal
- Knowledge revision tracking
- Explainability and provenance
- Business fact extraction
- Agreement extraction
- Identity resolution
- Knowledge evolution

## Out-of-Scope Boundaries

- External knowledge base integration
- Multi-language knowledge processing beyond Russian

## Functional Expectations

Documents are transformed into structured knowledge through a pipeline: business facts → agreements → canonical identity → knowledge evolution → knowledge graph → explainability → provenance → knowledge revision. All stages produce immutable value objects.

## Acceptance Criteria

- Document processing through knowledge pipeline
- Knowledge graph construction and traversal
- Knowledge revision tracking with immutability
- Explainability and provenance tracking
- Business fact, agreement, identity extraction

## Backend Modules

- backend/services/knowledge_query.py
- backend/services/knowledge_graph_traversal.py
- backend/services/knowledge_edge_writer.py
- backend/infrastructure/knowledge_persistence/postgresql_knowledge_revision_writer.py

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

- public.knowledge_revisions
- public.graph_nodes
- public.graph_edges
- public.knowledge_sessions
- public.knowledge_messages
- public.document_chunks
- public.embeddings

## API Endpoints

- backend/api/routes/knowledge_*.py (10 modules)

## Related Principles

RP-001, RP-003, RP-007, RP-011

## Automated Tests

Knowledge tests exist

## Verification Evidence

- DOMAIN_COMPLETION.md (all A1–A5.5 milestones tagged)
- Migration 064 (knowledge_revisions bootstrap)
- Migration 061 (unique constraint on knowledge_revisions)

## Current Status

COMPLETE

## Confidence

VERIFIED
