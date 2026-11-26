# MODULE_REGISTER.md

## Section 1 — Module Classification Statuses

| Status | Definition | Evidence Requirement |
|--------|------------|---------------------|
| COMPLETE | Implementation and acceptance evidence verified | Code + tests + acceptance report |
| IMPLEMENTED | Code exists, independent acceptance incomplete | Code only |
| PARTIAL | Some required functionality missing | Code + gap analysis |
| NOT_IMPLEMENTED | Required functionality absent | No code |
| BLOCKED | Dependency or architectural issue prevents completion | Blocker documentation |
| OBSOLETE | Implementation should be removed or replaced | Deprecation evidence |
| UNKNOWN | Insufficient evidence | None |

## Section 2 — Complete Module Register

| Module ID | Business Responsibility | Technical Responsibility | Source Paths | Public Interfaces | DB Dependencies | External Integrations | Background Processing | Tests | Status | Missing Functionality | Known Defects | Architectural Deviations | Evidence |
|-----------|------------------------|--------------------------|--------------|-------------------|-----------------|----------------------|----------------------|-------|--------|----------------------|---------------|------------------------|----------|
| Domain v2.0 | Knowledge model (facts, agreements, identity, evolution, graph, explainability, provenance, revision) | Domain model layer, pure functions, no I/O | `DOMAIN_COMPLETION.md`, `backend/domain/` | Domain model interfaces | None | None | None | All A1-A5.5 milestones | COMPLETE | None known | None | None | `DOMAIN_COMPLETION.md` |
| Accounting v4 | Event identity, reservation, posting, tax, ledger, reconciliation, reporting | Accounting orchestration, event processing | `backend/accounting/` | API routes, orchestrator CLI | `accounting.accounting_event` (partitioned), `event_identity_reservation`, `tax_regime`, `tax_period` | None | Worker supervision (4 loops) | 99 unit + integration | PARTIAL | Canary execution pending | None known | None | P4-05.2B-R4, P4-05.2C-5F |
| Deal Lifecycle | Deal state machine, checkpoint gating, event emission | State transitions, SLA tracking | `backend/models/deal.py`, `backend/services/deal_lifecycle_service.py` | `transition()` method | `deals`, `deal_slas`, `deal_checkpoints` | None | None | Unit tests exist | PARTIAL | Automatic progression not wired | Manual mode only | None | ADR-042 (Accepted), `docs/project_status.md` |
| Organization/Tenant | Multi-org isolation, company↔org mapping | Tenant scoping, FK restrict | `backend/services/organization/`, `compliance.company_organization_mapping` | `AccountingTenant` dependency | `compliance.organization_profiles`, `company_organization_mapping` | None | None | 87 tests | COMPLETE | None known | None | None | Phase 0.3 (3fe18e8), Migration 065/066 |
| Document Intake | OCR → analysis → deal promotion | Document processing pipeline | `backend/services/document_intake/`, `backend/api/routes/documents.py` | Upload, promote, resolve | `public.document_intake`, `accounting.document_intake` | OCRNode (Tesseract 5) | None | 14 E2E scenarios | PARTIAL | Promotion on fresh DB blocked | `accounting.document_intake` absent from fresh alembic schema | None | Checkpoint 3 (cf72d96), `docs/project_status.md` line 58 |
| Automation | Task scheduling, claiming, execution, DLQ | Task state machine, advisory lock claiming | `backend/services/automation/`, migrations 049-057 | TaskOrchestrator, ScheduleService | `automation.automation_tasks` (NOT created at runtime) | None | Scheduler tick (not enabled) | 1040 automation+consumer tests | PARTIAL | Feature flags OFF, no runtime tables | `automation_tasks` table absent at runtime | Feature flags all default OFF | `config/implementation_matrix.yaml`, `config.py` |
| Knowledge Graph | Graph persistence, traversal, enrichment | Graph nodes/edges, traversal queries | `backend/services/knowledge_*`, `backend/infrastructure/knowledge_persistence/` | KnowledgeQueryEngine | `graph_nodes`, `graph_edges` | None | None | Unit tests exist | PARTIAL | None known | None | None | `backend/models/graph_node.py`, `graph_edge.py` |
| Regulations | Compliance checking, rule evaluation | Rule catalog, compliance validation | `backend/services/regulation_*`, `backend/compliance/` | `get_regulation`, `validate_document_package` | `regulations`, `regulation_versions`, `regulation_rules` | Росреестр, ФНС, Минфин | None | Unit tests exist | PARTIAL | None known | None | None | `mcp/server/tools/deal_tools.py` |
| Authentication | JWT, OAuth, roles | Auth middleware, token validation | `backend/api/routes/auth.py`, `auth_mcp.py` | `/auth/*` endpoints | `users` | None | None | Unit tests exist | PARTIAL | None known | None | None | `backend/config.py` security settings |
| MCP Server | Read-only project context + deal governance tools | Context aggregation, deal compliance | `mcp/server/main.py`, `mcp/server/tools/` | 25+ MCP tools | None | None | None | Unit tests exist | READ-ONLY | Write interface blocked | None | MCP write blocked | `config/mcp_tool_classification.yaml` |

## Section 3 — Status Summary

| Status | Count | Modules |
|--------|-------|---------|
| COMPLETE | 3 | Domain v2.0, Organization/Tenant, MCP Server (read-only) |
| IMPLEMENTED | 0 | — |
| PARTIAL | 7 | Accounting v4, Deal Lifecycle, Document Intake, Automation, Knowledge Graph, Regulations, Authentication |
| NOT_IMPLEMENTED | 0 | — |
| BLOCKED | 0 | — |
| OBSOLETE | 0 | — |
| UNKNOWN | 0 | — |

**Confidence: PARTIALLY VERIFIED** — Based on source inspection and prior phase reports; individual module testing not completed for all modules.
