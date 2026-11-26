# REGISTRY.md

## Project Identity

| Attribute | Value |
|-----------|-------|
| Project ID | `realtoros` |
| Project Name | Real Estate OS |
| Repository | `/home/xiag/real-estate-os` |
| Branch | `master` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |

## Registry Purpose

This registry is the canonical, repository-backed source of truth for the 18 permanent business principles (RP-001 through RP-018) of REALTOROS. Each principle is traceable to its actual backend modules, frontend modules, database objects, API endpoints, tests, and verification evidence.

The registry supports ongoing development, architectural review, implementation tracking, and independent acceptance.

MCP remains a read-only navigation interface. The repository files in `docs/principles/` are the canonical source of truth.

## Permanent ID Policy

Principle IDs RP-001 through RP-018 are permanent. They must never be silently reassigned or reused. Changes to principle meaning require owner approval.

## Principle Index

| ID | Name | Owner Approved | Status | Confidence | Backend Modules | Verification Evidence | Dependencies |
|----|------|----------------|--------|------------|-----------------|---------------------|--------------|
| RP-001 | Unified Platform | Yes | PARTIAL | VERIFIED | backend/api/, backend/services/, backend/accounting/, backend/compliance/, backend/ai/ | PRODUCT_SPECIFICATION.md F1–F9; 183 tests | — |
| RP-002 | Multi-level Market Audience | Yes | PARTIAL | VERIFIED | backend/services/organization/, backend/compliance/ | Phase 0.3 (3fe18e8); 87 tests | RP-001 |
| RP-003 | Unified Data Model | Yes | PARTIAL | PARTIALLY VERIFIED | backend/database.py, backend/models/, backend/repositories/ | SQLAlchemy DeclarativeBase; UUID PKs | RP-001 |
| RP-004 | Relationship Management | Yes | PARTIAL | PARTIALLY VERIFIED | backend/services/deal_service.py, backend/repositories/deal_repository.py, backend/services/deal_lifecycle_service.py | ADR-042; DealLifecycleService | RP-001, RP-003, RP-005 |
| RP-005 | Property Management | Yes | PARTIAL | VERIFIED | backend/services/property_service.py, backend/repositories/property_repository.py | Migration 037 (cadastral_number) | RP-001, RP-003 |
| RP-006 | Transaction Lifecycle Management | Yes | PARTIAL | VERIFIED | backend/services/deal_lifecycle_service.py, backend/api/routes/deal_workflow.py | ADR-042; Migration 042b/045 | RP-001, RP-003, RP-004, RP-005 |
| RP-007 | Document Management and Intelligence | Yes | PARTIAL | VERIFIED | backend/services/document_intake/, backend/services/document_lifecycle.py, backend/services/document_package_service.py | Checkpoint 3/4; 14 E2E scenarios | RP-001, RP-003, RP-004, RP-006 |
| RP-008 | Financial Accounting | Yes | PARTIAL | PARTIALLY VERIFIED | backend/accounting/orchestrator/, backend/services/accounting/, backend/accounting/ledger/, backend/accounting/tax/, backend/accounting/report/, backend/accounting/reconciliation/, backend/accounting/rules/ | P4-05.2B-R4; create_canary.py | RP-001, RP-003, RP-009, RP-013, RP-017 |
| RP-009 | Russian Legal and Regulatory Alignment | Yes | PARTIAL | PARTIALLY VERIFIED | backend/services/regulation_service.py, backend/services/regulation_sync_service.py, backend/services/regulation_impact_service_v2.py, backend/compliance/ | MCP deal tools; compliance routes | RP-001, RP-003, RP-006, RP-007, RP-008 |
| RP-010 | Unified Knowledge Base | Yes | COMPLETE | VERIFIED | backend/services/knowledge_query.py, backend/services/knowledge_graph_traversal.py, backend/services/knowledge_edge_writer.py, backend/infrastructure/knowledge_persistence/postgresql_knowledge_revision_writer.py | DOMAIN_COMPLETION.md; Migration 064 | RP-001, RP-003, RP-007, RP-011 |
| RP-011 | Intelligent Analysis and Risk Detection | Yes | PARTIAL | PARTIALLY VERIFIED | backend/ai/, backend/services/ai_audit_service.py, backend/services/risk_assessment_service.py | backend/ai/; OCR Node; Qwen2.5-32B | RP-001, RP-007, RP-010, RP-012 |
| RP-012 | Hybrid AI Autonomy | Yes | PARTIAL | PARTIALLY VERIFIED | backend/accounting/orchestrator/create_canary.py, backend/accounting/orchestrator/event_dispatcher.py, backend/accounting/orchestrator/supervisor.py, backend/services/accounting/posting.py, backend/services/accounting/closing.py | create_canary.py; G1–G10 (10/10) | RP-001, RP-008, RP-013, RP-017 |
| RP-013 | Human Control and Accountability | Yes | PARTIAL | PARTIALLY VERIFIED | backend/accounting/orchestrator/supervisor.py, backend/accounting/orchestrator/run_worker.py, backend/accounting/orchestrator/execution_budget.py, backend/accounting/orchestrator/job_scheduler.py | Execution budget; advisory lock; DLQ | RP-001, RP-008, RP-012, RP-017 |
| RP-014 | Business Process Automation | Yes | PARTIAL | PARTIALLY VERIFIED | backend/services/automation/task_orchestrator.py, backend/services/automation/scheduler.py, backend/services/automation/execution_service.py, backend/services/automation/reminder_service.py, backend/services/automation/escalation_service.py, backend/services/automation/recovery_service.py, backend/services/automation/notification_delivery_service.py | Feature flags OFF; no runtime tables | RP-001, RP-006, RP-008, RP-012 |
| RP-015 | Management Transparency | Yes | PARTIAL | VERIFIED | backend/accounting/metrics/collector.py, backend/accounting/metrics/exporter.py, backend/core/observability.py | 19 metrics; P4-05.2C Phase 3A/3B | RP-001, RP-008, RP-013 |
| RP-016 | Business-Domain Extensibility | Yes | PLANNED | PARTIALLY VERIFIED | None documented | Schema-per-domain pattern | RP-001, RP-003 |
| RP-017 | Security and Tenant Isolation | Yes | COMPLETE | VERIFIED | backend/services/organization/, backend/accounting/services/onboarding.py, backend/accounting/orchestrator/dsn_guard.py | ADR-005/054; Migration 044/065/066 | RP-001, RP-002, RP-003, RP-004, RP-008 |
| RP-018 | End-to-End Implementation Traceability | Yes | PLANNED | VERIFIED | None (governance layer) | This registry schema | RP-001 through RP-017 |

## Registry Maintenance Rules

- Every new business capability must reference one or more RP identifiers.
- Every relevant module must identify the principles it supports.
- A module may support multiple principles.
- A principle may span multiple modules.
- Implementation status must be evidence-backed.
- IMPLEMENTED and VERIFIED are distinct states.
- VERIFIED requires successful relevant verification.
- Principle IDs are permanent and cannot be silently reused.
- Deprecated principles must retain historical identity and traceability.
- MCP remains a read-only navigation interface.
- The repository remains the canonical source of truth.

## Relationship to Project Architecture and MCP

- **Project Architecture**: The registry is anchored in `TARGET_ARCHITECTURE.md` and `DATABASE_BLUEPRINT.md`. Module mappings are cross-referenced with `MODULE_REGISTER.md` and `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md`.
- **MCP Navigation**: MCP provides read-only access to project documents via `get_project_document(path)` and `search_project(query)`. The registry files in `docs/principles/` are accessible through these MCP tools. MCP does not provide write access to the registry.
- **MCP Canonical Source**: The repository files are the canonical source of truth. MCP serves as a read-only access layer.

## Registry Maintenance

Changes to principle status, acceptance criteria, or module mappings must be made through repository file updates. Each update requires:
1. Hermes review against architecture and evidence
2. Owner approval for status changes
3. SHA-256 computation for each modified file
4. Traceability confirmation (principle ↔ module ↔ test ↔ evidence)

## Last Updated

2026-11-20
