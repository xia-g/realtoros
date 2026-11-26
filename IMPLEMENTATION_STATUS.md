# IMPLEMENTATION_STATUS.md

## Section 1 — Module Completion Matrix

| Module ID | Status | Evidence | Missing Functionality | Known Defects | Architectural Deviations |
|-----------|--------|----------|----------------------|---------------|------------------------|
| Domain v2.0 | COMPLETE | `DOMAIN_COMPLETION.md` (all A1-A5.5 milestones tagged) | None known | None | None |
| Accounting v4 | PARTIAL | P4-05.2B-R4 (idempotency verified), P4-05.2C-5F (bootstrap spec) | Canary execution not authorized | None known | None |
| Deal Lifecycle | PARTIAL | ADR-042 (Accepted), `transition()` method exists | Automatic progression not wired | Manual mode only | None |
| Organization/Tenant | COMPLETE | Phase 0.3 (3fe18e8), Migration 065/066 | None known | None | None |
| Document Intake | PARTIAL | Checkpoint 3 (cf72d96), 14 E2E scenarios | Promotion on fresh DB blocked | `accounting.document_intake` absent from fresh alembic schema | None |
| Automation | PARTIAL (feature flags OFF) | `config/implementation_matrix.yaml`, `config.py` | Feature flags OFF, no runtime tables | `automation_tasks` table absent at runtime | Feature flags all default OFF |
| Knowledge Graph | PARTIAL | `backend/models/graph_node.py`, `graph_edge.py` | None known | None | None |
| Regulations | PARTIAL | `mcp/server/tools/deal_tools.py` | None known | None | None |
| Authentication | PARTIAL | `backend/config.py` security settings | None known | None | None |
| MCP Server | READ-ONLY | `config/mcp_tool_classification.yaml` | Write interface blocked | None | MCP write blocked |

## Section 2 — Completed Work (Evidence-Based)

| Work Item | Commit | Evidence | Tests | Status |
|-----------|--------|----------|-------|--------|
| Phase 0.3 — Multi-entity mapping | `3fe18e8158c951706c7c90370057223223fb4103` | `docs/project_status.md` line 9 | 87 tests | COMPLETE |
| P0/D6 Dual-Write | `38c9846ad735be6c2c4f2238e4ba6cf03fdbe957` | `docs/project_status.md` line 10 | 11 E2E tests | COMPLETE |
| Checkpoint 1 — Tenant scoping + outbox | `0e57cd1`, `27fe7d0` | `docs/project_status.md` line 11 | Integration tests | COMPLETE |
| Checkpoint 2 — Uploads tenant scoping | `d71d82d` | `docs/project_status.md` line 12 | Integration tests | COMPLETE |
| Checkpoint 3 — DocumentEventBridgeService | `cf72d96` | `docs/project_status.md` line 13 | Integration tests | COMPLETE |
| Checkpoint 4 — Document-to-accounting E2E | `eef44b6` | `docs/project_status.md` line 14 | 14 scenarios passing | COMPLETE |
| Task B02-P1 — Deal financial intent | `e8c7bc8` | `docs/project_status.md` line 15 | 20 unit + 13 integration | COMPLETE |
| Task B02-P1 Posting Rules | `8f2c5f5` | `docs/project_status.md` line 16 | 19 unit + 16 integration | COMPLETE |
| Task B02-P1 Phase 1 Onboarding | `d73f4c2`, `9346968` | `docs/project_status.md` line 17 | 191 tests | COMPLETE |
| Task B02-P1 Phase 2 Architecture | — | `B02_P1_PHASE2_ARCHITECTURE_READINESS.md` | Audit passed | COMPLETE |
| Task B02-P1 Phase 2 Implementation | — | `B02_P1_PHASE2C_ACCEPTANCE_AUDIT.md` | Accepted | COMPLETE |
| Task B02-P1 Phase 3A Observability | `59b68df` | `docs/project_status.md` line 87 | 19 metrics | COMPLETE |
| Task B02-P1 Phase 3B Observability | `5b1909d` | `docs/project_status.md` line 88 | Certified | COMPLETE |
| P4-01 Operational Readiness | — | `B02_P1_PHASE4_P4_01_OPERATIONAL_READINESS_DISCOVERY.md` | Assessment | COMPLETE |
| P4-02 Failure-Mode Chaos Testing | — | `B02_P1_PHASE4_P4_02_FAILURE_MODE_TESTING.md` | 100% passed | COMPLETE |
| P4-05.2B-AR1 Acceptance Review | — | SHA: `9626e43b...` | 9 critical invariants | COMPLETE |

## Section 3 — Missing Functionality

| Module | Missing Functionality | Priority | Evidence |
|--------|----------------------|----------|----------|
| Accounting v4 | Canary execution authorization | High | P4-05.2C-1 BLOCKED |
| Deal Lifecycle | Automatic progression | Medium | ADR-042, `config.py` flags OFF |
| Document Intake | Promotion on fresh DB | High | `docs/project_status.md` line 58 |
| Automation | Runtime task persistence | High | `config/implementation_matrix.yaml` |
| Automation | Worker execution | High | `config.py` flags all OFF |
| Authentication | None known | — | — |

## Section 4 — Known Defects

| Module | Defect | Severity | Evidence |
|--------|--------|----------|----------|
| Deal application service | `_resolve_public_document_id` returned RowMapping repr (FIXED) | Fixed | `docs/project_status.md` line 50 |
| Unit tests | 5 pre-existing failures in `test_deal_application_service.py` | Low | `docs/project_status.md` line 60 |
| Full pilot chain | promote → workflow → SLA → notification NOT executed | Medium | `docs/project_status.md` line 58 |
| Integration tests | Default to production DB, no disposable-DB override | Medium | `docs/project_status.md` line 59 |
| /health endpoint | Reports stale `migration_head=034_control_plane_schema` | Low | `docs/project_status.md` line 21 |
| Event publisher | Disabled (EVENT_PUBLISHER_ENABLED=0) | Low | `docs/project_status.md` line 22 |

## Section 5 — Architectural Corrections Required

| Correction | Description | Priority | Evidence |
|------------|-------------|----------|----------|
| DSN guard allowlist | Add staging target | Critical | `dsn_guard.py` lines 27-34 |
| Migration forward reference | 027/029 reference `public.companies` before 062 | Critical | Migrations 027 lines 19-37, 029 line 133 |
| Canonical schema bootstrap | Abandon migration replay, use SQL-first artifact | High | P4-05.2C-5F, 6A |
| Automation feature flags | Enable after canonical schema | Medium | `config.py` lines 84-97 |

## Section 6 — Version

| Field | Value |
|-------|-------|
| Status version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | `docs/project_status.md`, P4-05.2B-R4, P4-05.2C-5F/6A, `config/implementation_matrix.yaml` |

---

**Confidence: VERIFIED** — All fields sourced from `docs/project_status.md`, prior phase reports, and configuration files.
