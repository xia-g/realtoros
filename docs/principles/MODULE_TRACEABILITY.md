# MODULE_TRACEABILITY.md

## Principle-to-Module Traceability Matrix

This document provides the many-to-many traceability between principles (RP-001 through RP-018) and implementing modules. All mappings are derived from actual source code inspection, not assumptions.

## Principle → Module Mapping

| Principle ID | Principle Name | Backend Modules | Frontend Modules | Database Objects | API Endpoints | Tests | Evidence |
|--------------|----------------|-----------------|------------------|------------------|---------------|-------|----------|
| RP-001 | Unified Platform | backend/api/, backend/services/, backend/accounting/, backend/compliance/, backend/ai/ | frontend/ (Next.js App Router) | ~48 tables across public/accounting/compliance/automation | ~45 routes under /api/v1 | 183 regression + integration; 99 unit accounting; 1172 unit automation | PRODUCT_SPECIFICATION.md F1–F9; MODULE_REGISTER.md; backend/api/router.py |
| RP-002 | Multi-level Market Audience | backend/services/organization/, backend/compliance/ | frontend/ | compliance.organization_profiles, compliance.company_organization_mapping, public.organization_members | backend/api/routes/organizations_v2.py | 87 tests (Phase 0.3); 41 tenant/compliance/cli tests | Migration 043; Migration 065/066; ADR-054 |
| RP-003 | Unified Data Model | backend/database.py, backend/models/, backend/repositories/ | frontend/ | All tables in public/accounting/compliance/automation | All route modules | Schema equivalence not yet tested | backend/database.py (DeclarativeBase); backend/models/base.py (UUIDMixin, TimestampMixin) |
| RP-004 | Relationship Management | backend/services/deal_service.py, backend/repositories/deal_repository.py, backend/services/deal_lifecycle_service.py | frontend/ | public.deals, public.deal_participants, public.deal_document_packages, public.deal_stage_transitions, public.deal_checkpoints | backend/api/routes/deals.py, backend/api/routes/deal_workflow.py, backend/api/routes/sla.py | Deal lifecycle unit tests | ADR-042 (Accepted); backend/models/deal.py (_GUARDED_FIELDS); Migration 042b |
| RP-005 | Property Management | backend/services/property_service.py, backend/repositories/property_repository.py | frontend/ | public.properties | backend/api/properties.py | Property tests exist | Migration 037 (cadastral_number partial unique index) |
| RP-006 | Transaction Lifecycle Management | backend/services/deal_lifecycle_service.py, backend/api/routes/deal_workflow.py | frontend/ | public.deals, public.deal_checkpoints, public.deal_slas, public.deal_playbooks, public.deal_playbook_stages, public.deal_playbook_checkpoints | backend/api/routes/deal_workflow.py, backend/api/routes/sla.py, backend/api/routes/deal_workflow_start.py | Deal lifecycle tests | ADR-042; Migration 042b (lifecycle_stage); Migration 045 (SLA progress/breach) |
| RP-007 | Document Management and Intelligence | backend/services/document_intake/, backend/services/document_lifecycle.py, backend/services/document_package_service.py | frontend/ | public.document_intake, accounting.document_intake | backend/api/routes/documents.py, backend/api/routes/uploads.py, backend/api/routes/promote_to_deal.py | 14 document-to-accounting E2E scenarios | Checkpoint 3 (cf72d96); Checkpoint 4 (eef44b6); Migration 048; Migration 063 |
| RP-008 | Financial Accounting | backend/accounting/orchestrator/, backend/services/accounting/, backend/accounting/ledger/, backend/accounting/tax/, backend/accounting/report/, backend/accounting/reconciliation/, backend/accounting/rules/ | frontend/ | accounting.tax_regime, accounting.tax_period, accounting.accounting_batch, accounting.accounting_event (partitioned), accounting.accounting_decision, accounting.decision_explanation, accounting.recognition_snapshot, accounting.event_transaction, accounting.event_document, accounting.event_identity_reservation, accounting.chart_of_accounts, accounting.ledger_entry, accounting.ledger_line, accounting.posting_batch, accounting.posting_decision_link, accounting.tax_policy, accounting.tax_policy_version, accounting.tax_rule, accounting.tax_assignment, accounting.tax_register, accounting.tax_register_entry, accounting.tax_explanation | backend/api/routes/accounting.py, backend/accounting/tax/api/routes.py, backend/accounting/report/routes.py, backend/accounting/reconciliation/routes.py, backend/accounting/ledger/api/routes.py | 99 unit accounting; 1172 unit automation; 16 concurrent worker; G1–G10 (10/10) | P4-05.2B-R4; P4-05.2B-AR1; create_canary.py; Migration 070 |
| RP-009 | Russian Legal and Regulatory Alignment | backend/services/regulation_service.py, backend/services/regulation_sync_service.py, backend/services/regulation_impact_service_v2.py, backend/compliance/ | frontend/ | public.regulations, public.regulation_versions, public.regulation_change_events, public.regulation_sync_jobs, public.regulation_sync_logs, public.regulation_sources, public.regulation_impacts, public.regulation_requirement_mappings | MCP deal governance tools (check_deal_completeness, validate_document_package, get_regulation, check_deal_status, check_deal_risks, get_regulation_updates, get_next_actions) | Compliance tests exist | mcp/server/tools/deal_tools.py; Migration 019; Migration 013; Migration 014 |
| RP-010 | Unified Knowledge Base | backend/services/knowledge_query.py, backend/services/knowledge_graph_traversal.py, backend/services/knowledge_edge_writer.py, backend/infrastructure/knowledge_persistence/postgresql_knowledge_revision_writer.py | frontend/ | public.knowledge_revisions, public.graph_nodes, public.graph_edges, public.knowledge_sessions, public.knowledge_messages, public.document_chunks, public.embeddings | backend/api/routes/knowledge_*.py (10 modules) | Knowledge tests exist | DOMAIN_COMPLETION.md (all A1–A5.5); Migration 064; Migration 061 |
| RP-011 | Intelligent Analysis and Risk Detection | backend/ai/classifier/, backend/ai/embeddings/, backend/ai/extraction/, backend/ai/graph/, backend/ai/ocr/, backend/ai/pipeline/, backend/ai/providers/, backend/ai/resolution/, backend/ai/search/, backend/services/ai_audit_service.py, backend/services/risk_assessment_service.py | frontend/ | public.ai_call_log, public.agent_tool_calls | backend/api/routes/processing.py | AI tests exist | README.md (OCR Node Tesseract 5 CPU; Qwen2.5-32B llama.cpp; intfloat/multilingual-e5-small) |
| RP-012 | Hybrid AI Autonomy | backend/accounting/orchestrator/create_canary.py, backend/accounting/orchestrator/event_dispatcher.py, backend/accounting/orchestrator/supervisor.py, backend/services/accounting/posting.py, backend/services/accounting/closing.py | frontend/ | accounting.event_identity_reservation, accounting.automation_dead_letters | backend/accounting/orchestrator/run_worker.py (CLI); Accounting control routes | G1–G10 (10/10); 16 concurrent worker tests; G9 worker restart test | P4-05.2B-R4; create_canary.py lines 148-154; pg_advisory_xact_lock; UniqueViolationError sqlstate 23505 |
| RP-013 | Human Control and Accountability | backend/accounting/orchestrator/supervisor.py, backend/accounting/orchestrator/run_worker.py, backend/accounting/orchestrator/execution_budget.py, backend/accounting/orchestrator/job_scheduler.py | frontend/ | accounting.automation_dead_letters, accounting.automation_job_executions | backend/accounting/orchestrator/verify_decision.py (CLI); Accounting control routes | G9 worker restart test; Canary concurrency tests | Execution budget atomic MAX_TOTAL_EVENTS reservation; pg_advisory_xact_lock; DLQ cutoff |
| RP-014 | Business Process Automation | backend/services/automation/task_orchestrator.py, backend/services/automation/scheduler.py, backend/services/automation/execution_service.py, backend/services/automation/reminder_service.py, backend/services/automation/escalation_service.py, backend/services/automation/recovery_service.py, backend/services/automation/notification_delivery_service.py | frontend/ | automation.automation_tasks (NOT created at runtime), automation.automation_job_executions, automation.automation_schedules, automation.automation_dead_letters, automation.automation_reminders, automation.automation_escalations | Not exposed at HTTP level | 1040 automation+consumer tests passed (1204 total) | config.py (all AUTOMATION_* flags default OFF); config/implementation_matrix.yaml |
| RP-015 | Management Transparency | backend/accounting/metrics/collector.py, backend/accounting/metrics/exporter.py, backend/core/observability.py | frontend/ | accounting.system_metrics_snapshot, accounting.control_action, accounting.approval_workflow | GET /metrics; /health | Observability tests exist | P4-05.2C Phase 3A (19 metrics, FORBIDDEN_METRIC_TOKENS); P4-05.2C Phase 3B |
| RP-016 | Business-Domain Extensibility | None documented | frontend/ | Schema-per-domain pattern (public/accounting/compliance/automation) | Route-per-domain pattern | None specifically for extensibility | No explicit extensibility framework found; modular structure provides natural boundaries |
| RP-017 | Security and Tenant Isolation | backend/services/organization/, backend/accounting/services/onboarding.py, backend/accounting/orchestrator/dsn_guard.py | frontend/ | compliance.organization_profiles, compliance.company_organization_mapping, public.organization_members | backend/api/routes/organizations_v2.py | 87 tests (Phase 0.3); 41 tenant/compliance/cli tests | ADR-005; ADR-054; Migration 044; Migration 065; Migration 066 |
| RP-018 | End-to-End Implementation Traceability | None (governance layer) | frontend/ | None | None | None | This document; MODULE_REGISTER.md; IMPLEMENTATION_STATUS.md; ARCHITECTURAL_DECISION_LOG.md |

## Module → Principle Mapping

| Module | Implements Principles |
|--------|----------------------|
| backend/accounting/orchestrator/create_canary.py | RP-008, RP-012 |
| backend/accounting/orchestrator/supervisor.py | RP-008, RP-013 |
| backend/accounting/orchestrator/dsn_guard.py | RP-008, RP-013, RP-017 |
| backend/services/organization/ | RP-002, RP-017 |
| backend/models/deal.py | RP-001, RP-004, RP-006 |
| backend/ai/pipeline/ | RP-007, RP-011 |

## Principles Without Implementation

| Principle ID | Principle Name | Status | Gap |
|--------------|----------------|--------|-----|
| RP-016 | Business-Domain Extensibility | PLANNED | No extensibility framework documented; schema-per-domain pattern provides natural boundaries but no formal plugin mechanism |
| RP-018 | End-to-End Implementation Traceability | PLANNED | This document is the first step; principle registry (docs/principles/) must be created and maintained |

## Principles Without Any Implementation

| Principle ID | Principle Name | Recommendation |
|--------------|----------------|----------------|
| RP-016 | Business-Domain Extensibility | PLANNED — Document extension points; schema-per-domain pattern provides natural boundaries but no formal plugin mechanism |
| RP-018 | End-to-End Implementation Traceability | PLANNED — This traceability document is the first step; principle registry (docs/principles/) must be created and maintained |

## Principles with Implementation Gaps

| Principle ID | Principle Name | Gap Type | Gap Description | Required Evidence |
|--------------|----------------|----------|-----------------|-------------------|
| RP-003 | Unified Data Model | Verification gap | Schema equivalence against canonical blueprint not tested | Run information_schema comparison against DATABASE_BLUEPRINT.md |
| RP-004 | Relationship Management | Feature gap | Automatic deal progression not wired | Enable automation scheduler; verify state transitions |
| RP-007 | Document Management | Deployment gap | accounting.document_intake absent from fresh alembic schema | Create document_intake table in canonical schema; verify promotion |
| RP-008 | Financial Accounting | Verification gap | Canary execution not authorized | Owner decision D-07/D-08; execute canary tests against staging |
| RP-011 | Intelligent Analysis | Evidence gap | No production deployment verification for AI components | Deploy and test OCR/LLM/vector search pipeline |
| RP-012 | Hybrid AI Autonomy | Boundary gap | AI escalation boundaries not formally defined | Define escalation workflow; test override logging |
| RP-013 | Human Control | Workflow gap | Human approval workflow not implemented | Implement approval workflow; test override audit |
| RP-014 | Business Process Automation | Runtime gap | Feature flags all default OFF; automation_tasks table not at runtime | Enable flags; create automation_tasks table in canonical schema |
| RP-015 | Management Transparency | Configuration gap | Alertmanager rules not configured | Configure alerting rules; verify dashboard |
