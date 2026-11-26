# CURRENT_ARCHITECTURE.md

## Section 1 — System Boundaries

| Boundary | Technology | Port/Interface | Status | Evidence |
|-----------|-----------|----------------|--------|----------|
| Backend API | FastAPI (uvicorn/gunicorn) | 8090 | Running | `backend/main.py`, `docs/project_status.md` |
| Frontend | Next.js App Router | 3000 | Running | `frontend/`, `docs/project_status.md` |
| Database (production) | PostgreSQL 17 | 127.0.0.1:5432/realtoros | Running | `docs/project_status.md` |
| Database (disposable) | PostgreSQL 17 | /tmp/hermes-p03-pg-GedB/sock:55450/realtoros_mig | Active | P4-05.2C-3 Infrastructure Report |
| OCR Node | Tesseract 5 (CPU) | 8001 | Configured | `README.md`, `.hermes.md` |
| LLM | Qwen2.5-32B (llama.cpp) | 8002 | Configured | `.hermes.md`, `config/ai_roles.yaml` |
| MCP Server | FastMCP (stdio) | stdio | Running | `mcp/server/main.py`, `run_mcp.py` |
| Nginx reverse proxy | Not configured | 80/443 | Pending | `DEPLOY_MIGRATE.md`, `DEPLOY_QUICK.md` |

## Section 2 — Domain Modules

| Module | Responsibility | Source Path | Status | Evidence |
|--------|---------------|-------------|--------|----------|
| Domain v2.0 | Knowledge model (facts, agreements, identity, evolution, graph, explainability, provenance, revision) | `DOMAIN_COMPLETION.md`, `backend/domain/` | COMPLETE | All A1-A5.5 milestones tagged |
| Accounting v4 | Event identity, reservation, posting, tax, ledger, reconciliation, reporting | `backend/accounting/` | PARTIAL | Migration 026-070, P4-05.2B-R4 |
| Deal Lifecycle | State machine, checkpoint gating, event emission | `backend/models/deal.py`, `backend/services/deal_lifecycle_service.py` | PARTIAL | ADR-042 (Accepted) |
| Organization/Tenant | Multi-org isolation, company↔org mapping | `backend/services/organization/`, `compliance.company_organization_mapping` | COMPLETE | Phase 0.3 (3fe18e8) |
| Document Intake | OCR → analysis → deal promotion | `backend/services/document_intake/`, `backend/api/routes/documents.py` | PARTIAL | Checkpoint 3 (cf72d96) |
| Automation | Task scheduling, claiming, execution, DLQ | `backend/services/automation/`, migrations 049-057 | PARTIAL (flags OFF) | config.py feature flags |
| Knowledge Graph | Graph persistence, traversal, enrichment | `backend/services/knowledge_*`, `backend/infrastructure/knowledge_persistence/` | PARTIAL | `backend/models/graph_node.py`, `graph_edge.py` |
| Regulations | Compliance checking, rule evaluation | `backend/services/regulation_*`, `backend/compliance/` | PARTIAL | `backend/api/routes/regulation_*` |
| Authentication | JWT, OAuth, roles | `backend/api/routes/auth.py`, `auth_mcp.py` | PARTIAL | `backend/config.py` security settings |
| MCP Server | Read-only project context + deal governance tools | `mcp/server/main.py`, `mcp/server/tools/` | READ-ONLY | `mcp_tool_classification.yaml` |

## Section 3 — Core Entities

| Entity | Model Path | DB Table | Status | Evidence |
|--------|------------|----------|--------|----------|
| Deal | `backend/models/deal.py` | `deals` | ACTIVE | `backend/models/deal.py` line 15 |
| Client | `backend/models/client.py` | `clients` | ACTIVE | `backend/models/client.py` line 13 |
| Property | `backend/models/property.py` | `properties` | ACTIVE | `backend/models/` directory |
| User | `backend/models/user.py` | `users` | ACTIVE | `backend/models/` directory |
| OrganizationProfile | `backend/services/organization/` | `compliance.organization_profiles` | ACTIVE | Migration 043 |
| CompanyOrganizationMapping | `backend/services/organization/` | `compliance.company_organization_mapping` | ACTIVE | Migration 065 |
| AccountingEvent | `backend/accounting/orchestrator/` | `accounting.accounting_event` (partitioned) | ACTIVE | Migration 026 lines 113-147 |
| EventIdentityReservation | `backend/accounting/orchestrator/create_canary.py` | `accounting.event_identity_reservation` | ACTIVE | Migration 070 |
| AutomationTask | `backend/services/automation/task_orchestrator.py` | `automation.automation_tasks` | NOT_CREATED_AT_RUNTIME | Migration 049, config/implementation_matrix.yaml |

## Section 4 — Database Access Layer

| Component | Path | Classification | Evidence |
|-----------|------|----------------|----------|
| SQLAlchemy async engine | `backend/database.py:10-15` | ACTIVE | `create_async_engine(settings.DATABASE_URL)` |
| Session factory | `backend/database.py:17-21` | ACTIVE | `async_sessionmaker` |
| Declarative base | `backend/database.py:24-27` | ACTIVE | `Base(DeclarativeBase)` |
| Dependency | `backend/database.py:30-39` | ACTIVE | `get_session()` FastAPI dependency |
| Accounting connection pool | `backend/accounting/db/pool.py` | ACTIVE | asyncpg singleton with DSN guard |
| DSN guard | `backend/accounting/orchestrator/dsn_guard.py` | ACTIVE | Allowlist = disposable socket only |

## Section 5 — API Routes Inventory

| Route Module | Path | Classification |
|-------------|------|----------------|
| accounting | `backend/api/routes/accounting.py` | ACTIVE |
| ledger | `backend/accounting/ledger/api/routes.py` | ACTIVE |
| tax | `backend/accounting/tax/api/routes.py` | ACTIVE |
| report | `backend/accounting/report/routes.py` | ACTIVE |
| reconciliation | `backend/accounting/reconciliation/routes.py` | ACTIVE |
| control | `backend/accounting/control/routes.py` | ACTIVE |
| deals | `backend/api/deals.py` | ACTIVE |
| clients | `backend/api/clients.py` | ACTIVE |
| properties | `backend/api/properties.py` | ACTIVE |
| users | `backend/api/users.py` | ACTIVE |
| organizations_v2 | `backend/api/routes/organizations_v2.py` | ACTIVE |
| deal_workflow | `backend/api/routes/deal_workflow.py` | ACTIVE |
| documents | `backend/api/routes/documents.py` | ACTIVE |
| knowledge (10 modules) | `backend/api/routes/knowledge_*.py` | ACTIVE |
| auth | `backend/api/routes/auth.py`, `auth_mcp.py` | ACTIVE |
| notifications | `backend/api/routes/notifications.py` | ACTIVE |
| sla | `backend/api/routes/sla.py` | ACTIVE |
| ~20 additional | `backend/api/routes/*.py` | ACTIVE/LEGACY |

## Section 6 — MCP Server Configuration

| Attribute | Value | Evidence |
|-----------|-------|----------|
| Server name | RealEstateOS | `mcp/server/main.py` line 37 |
| Transport | stdio (default), http, sse, streamable-http | `run_mcp.py` lines 81-83 |
| Tools count | 25+ | `config/mcp_tool_classification.yaml` line 6 |
| Write capability | NONE (read-only) | `config/mcp_tool_classification.yaml`, P4-05.2C governance |
| CORE_CONTEXT tools | 3 (get_project_status, get_all_skills, project_context) | `config/mcp_tool_classification.yaml` |
| DOMAIN tools | 18+ | `config/mcp_tool_classification.yaml` |
| DEAL tools | 7 | `config/mcp_tool_classification.yaml` |
| BACKLOG tools | 4 | `config/mcp_tool_classification.yaml` |
| RUNTIME tools | 0 | `config/mcp_tool_classification.yaml` |

## Section 7 — Feature Flags (config.py)

| Flag | Default | Classification | Evidence |
|------|---------|----------------|----------|
| AUTOMATION_PERSISTENCE_ENABLED | False | Feature-flagged | `backend/config.py` line 84 |
| AUTOMATION_SCHEDULER_ENABLED | False | Feature-flagged | `backend/config.py` line 85 |
| AUTOMATION_SLA_SCAN_ENABLED | False | Feature-flagged | `backend/config.py` line 90 |
| AUTOMATION_LEGACY_SLA_CHECKER_ENABLED | False | DEPRECATED | `backend/config.py` line 91 |
| AUTOMATION_NOTIFICATION_DISPATCH_ENABLED | False | Feature-flagged | `backend/config.py` line 92 |
| NOTIFICATION_DELIVERY_ENABLED | False | Feature-flagged | `backend/config.py` line 94 |
| NOTIFICATION_PROVIDER | "stub" | Not production-capable | `backend/config.py` line 97 |

## Section 8 — Test Coverage

| Suite | Count | Status | Evidence |
|-------|-------|--------|----------|
| Unit accounting | 99 | PASS | P4-05.2B verification |
| Unit automation | 1172 | PASS (collection errors pre-existing) | P4-05.2B verification |
| Integration concurrent worker | 16 | PASS | P4-05.2B verification |
| Regression & Integration | 183 | PASS | `docs/project_status.md` line 18 |
| Document-to-accounting E2E | 14 | PASS | `docs/project_status.md` line 81 |
| Deal accounting unit | 20 | PASS | `docs/project_status.md` line 82 |
| Posting rules unit | 19 | PASS | `docs/project_status.md` line 83 |
| Posting engine E2E | 16 | PASS | `docs/project_status.md` line 83 |
| Onboarding unit | 31 | PASS | `docs/project_status.md` line 69 |
| Onboarding E2E | 16 | PASS | `docs/project_status.md` line 69 |
| Posting unit | 19 | PASS | `docs/project_status.md` line 69 |
| Posting E2E | 16 | PASS | `docs/project_status.md` line 69 |
| Dual-write E2E | 11 | PASS | `docs/project_status.md` line 70 |
| Tenant/compliance/cli | 41 | PASS | `docs/project_status.md` line 18 |

## Section 9 — Migration Chain

| Metric | Value |
|--------|-------|
| Total migration files | 71 (001→070) |
| HEAD migration | `070_event_identity_reservation` |
| Graph integrity | Linear with single merge (047) |
| Forward reference blocker | Migrations 027/029 reference `public.companies` (created in 062) |

## Section 10 — Known Gaps (Current Architecture)

| Gap | Severity | Evidence |
|-----|----------|----------|
| DSN guard excludes staging | Critical | `dsn_guard.py` lines 27-34 |
| Migration 027/029 forward reference | Critical | Migrations 027 lines 19-37, 029 line 133 |
| Automation feature flags OFF | High | `config.py` lines 84-97 |
| No runtime automation_tasks table | High | `config/implementation_matrix.yaml` |
| MCP write interface blocked | Medium | `config/mcp_tool_classification.yaml` |
| No production deployment | Medium | `DEPLOY_MIGRATE.md`, `DEPLOY_QUICK.md` |
| /health reports stale migration_head | Low | `docs/project_status.md` line 21 |

**Confidence: VERIFIED** — All fields sourced from actual project files and prior phase reports.
