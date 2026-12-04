# MASTER_ROADMAP.md

> **Historical record.** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

## Section 1 — Roadmap Overview

This roadmap organizes work by modules and dependencies, not by historical phase numbering. It represents the shortest safe critical path to production readiness.

## Section 2 — Phase 1: Canonical Schema Baseline (MEDIUM)

### Task R1 — Bootstrap SQL Artifact Creation

| Field | Value |
|-------|-------|
| Task ID | R1 |
| Business objective | Deterministic database initialization without migration replay |
| Technical objective | Create versioned SQL artifact with all canonical schema objects |
| Current state | Migration chain has forward reference blocker (027→062); full replay impossible |
| Required outcome | SQL file that creates all required schemas, tables, constraints, indexes, extensions |
| Dependencies | DATABASE_BLUEPRINT.md, Migration 062 DDL (19-column companies table) |
| Implementation scope | ~200 lines of SQL DDL |
| Acceptance criteria | All 19-column public.companies table; accounting/compliance/automation schemas; event_identity_reservation with UNIQUE constraint |
| Verification procedure | Fresh PostgreSQL 17 instance; execute SQL; verify `information_schema` matches expected |
| Responsible agent | Devops / Architect |
| Priority | CRITICAL |
| Complexity | MEDIUM |
| Destructive risk | None (read-only design; execution requires owner authorization) |

### Task R2 — Bootstrap Validation Against Disposable PostgreSQL

| Field | Value |
|-------|-------|
| Task ID | R2 |
| Business objective | Prove bootstrap SQL is reproducible and correct |
| Technical objective | Execute bootstrap against disposable PostgreSQL 17; verify schema equivalence |
| Current state | Not tested |
| Required outcome | Bootstrap executes without errors; all expected objects present |
| Dependencies | R1 |
| Implementation scope | Test script + verification queries |
| Acceptance criteria | `to_regclass()` confirms all tables; `pg_constraint` confirms all constraints; `pg_indexes` confirms all indexes |
| Verification procedure | Run bootstrap on /tmp/hermes-p03-pg-GedB/sock:55450 or new disposable cluster; compare schema |
| Responsible agent | Devops |
| Priority | CRITICAL |
| Complexity | MEDIUM |
| Destructive risk | None (disposable database only) |

## Section 3 — Phase 2: Backend Alignment (MEDIUM)

### Task R3 — DSN Guard Allowlist Update

| Field | Value |
|-------|-------|
| Task ID | R3 |
| Business objective | Allow application to connect to staging database |
| Technical objective | Add staging PostgreSQL target to DSN guard allowlist |
| Current state | Allowlist = disposable socket only; production DSN rejected | 
| Required outcome | Staging DSN added to ALLOWED_TARGETS; production DSN still rejected (fail-closed preserved) |
| Dependencies | R1, R2 (staging target identity known) |
| Implementation scope | Modify `backend/accounting/orchestrator/dsn_guard.py` ALLOWED_TARGETS list |
| Acceptance criteria | Staging DSN passes validation; production DSN still fails validation; fail-closed behavior preserved |
| Verification procedure | Unit test: staging DSN → AllowedTarget; production DSN → DSNGuardError |
| Responsible agent | Devops / Architect |
| Priority | CRITICAL |
| Complexity | LOW |
| Destructive risk | None (configuration only; execution requires owner authorization D-06) |

### Task R4 — Staging DSN Configuration

| Field | Value |
|-------|-------|
| Task ID | R4 |
| Business objective | Configure application to use staging DSN in staging environment |
| Technical objective | Set DATABASE_URL/DATABASE_SYNC_URL for staging target |
| Current state | Config points to production `127.0.0.1:5432/real_estate_os` |
| Required outcome | Staging environment uses staging DSN; production DSN unchanged |
| Dependencies | R3 |
| Implementation scope | Environment variable configuration; .env.staging (new file, outside tracked source) |
| Acceptance criteria | Application starts against staging DB; health check passes |
| Verification procedure | Start FastAPI with staging DSN; verify `/health` responds |
| Responsible agent | Devops |
| Priority | CRITICAL |
| Complexity | LOW |
| Destructive risk | None (configuration only; execution requires owner authorization D-02) |

### Task R5 — Backend Code Alignment with Canonical Schema

| Field | Value |
|-------|-------|
| Task ID | R5 |
| Business objective | Ensure all backend code is consistent with canonical database schema |
| Technical objective | Cross-reference ORM models, repository queries, raw SQL against canonical schema |
| Current state | Models/__init__.py empty (0 bytes); potential model registration gaps |
| Required outcome | All models registered; all queries reference existing columns; all FKs resolve |
| Dependencies | R1, R2 |
| Implementation scope | Review `backend/models/*.py`, `backend/repositories/*.py`, `backend/services/*` |
| Acceptance criteria | No references to nonexistent tables/columns; all FKs valid; models importable |
| Verification procedure | Python import check; SQLAlchemy metadata validation against canonical schema |
| Responsible agent | Architect / Coder |
| Priority | HIGH |
| Complexity | MEDIUM |
| Destructive risk | None (read-only analysis; code changes require owner authorization) |

## Section 4 — Phase 3: Legacy Elimination (LOW, After Replacement)

### Task R6 — Legacy SLA Checker Removal

| Field | Value |
|-------|-------|
| Task ID | R6 |
| Business objective | Remove retired legacy SLA checker |
| Technical objective | Remove `legacy_sla_checker_registration_enabled` and related code from `backend/main.py` |
| Current state | **DONE 2026-11-28** — guard, feature flag, `register_task("sla-overdue-checker")` block and its pre-canonical SQL removed; retirement test replaced by a removal assertion |
| Required outcome | Legacy checker code removed; no dual scanning possible |
| Dependencies | R3, R4 (new SLA scan must be operational first) |
| Implementation scope | `backend/main.py`, `backend/config.py`, `backend/tests/unit/automation/test_sla_scan_schedule.py` |
| Acceptance criteria | No references to legacy checker; no dual scanning at any flag combination |
| Verification procedure | Code review; grep for legacy references |
| Responsible agent | Coder |
| Priority | LOW |
| Complexity | LOW |
| Destructive risk | None (code already retired; removal requires owner authorization) |

### Task R7 — Obsolete Migration Archival

| Field | Value |
|-------|-------|
| Task ID | R7 |
| Business objective | Archive superseded migrations as documentation |
| Technical objective | Move migrations 001→025, 026→029, 030→048, 049→057 to archive directory |
| Current state | **DONE** — `backend/migrations/versions/` holds one active migration (`001_canonical_schema_baseline.py`); 70 superseded files are in `backend/migrations/legacy_archive/` |
| Required outcome | Active migrations reduced to 058→070 (plus canonical bootstrap) |
| Dependencies | R1, R2 (canonical schema verified) |
| Implementation scope | Create `backend/migrations/versions/archived/`; move files |
| Acceptance criteria | `alembic upgrade head` works with active migrations; archived files preserved |
| Verification procedure | Alembic check; git diff of moved files |
| Responsible agent | Architect |
| Priority | LOW |
| Complexity | LOW |
| Destructive risk | None (files moved, not deleted; execution requires owner authorization) |

## Section 5 — Phase 4: Fresh System Integration (MEDIUM)

### Task R8 — Staging Database Initialization

| Field | Value |
|-------|-------|
| Task ID | R8 |
| Business objective | Initialize staging database with canonical schema |
| Technical objective | Execute bootstrap SQL against staging PostgreSQL; seed required data |
| Current state | **Bootstrap verified on an empty local cluster 2026-11-28** (`realtoros_e2e`): exit 0, no errors. Three gaps found and fixed in the canonical DDL — `public.companies`, `public.obligations` (was created by an HTTP startup hook, now removed) and `automation.automation_schedules` (its absence made the SLA schedule bootstrap fail). Staging provisioning and seed data still await owner authorization. |
| Required outcome | Staging DB has all canonical schema objects; seed data present |
| Dependencies | R1, R2, R3, R4, seed data approval |
| Implementation scope | Execute bootstrap SQL; insert seed companies, org_profiles, mappings; run migration 068 |
| Acceptance criteria | All tables present; alembic_version = 070; seed data verifiable |
| Verification procedure | Schema equivalence check; `SELECT count(*)` on seed tables |
| Responsible agent | Devops / Owner (seed data decision) |
| Priority | CRITICAL |
| Complexity | MEDIUM |
| Destructive risk | None (staging database only; execution requires owner authorization) |

### Task R9 — Application Startup Verification

| Field | Value |
|-------|-------|
| Task ID | R9 |
| Business objective | Verify application starts and connects to staging database |
| Technical objective | Run FastAPI against staging DB; verify health check |
| Current state | **Verified on the fresh local cluster 2026-11-28**: `/health` 200, `/health/ready` 200, `/openapi.json` 200, `/api/v1/obligations` 200, `/api/v1/companies` 200, zero errors in the startup log. The DSN guard now accepts operator targets via `REALTOROS_ALLOWED_DSN_TARGETS` (fail-closed on malformed entries). Staging run still awaits owner authorization. |
| Required outcome | Application starts; `/health` responds; DSN guard accepts staging |
| Dependencies | R3, R4, R8 |
| Implementation scope | Start uvicorn; curl health endpoint |
| Acceptance criteria | Application starts without errors; database connectivity confirmed |
| Verification procedure | `curl http://localhost:8090/health`; check logs for database_connected |
| Responsible agent | Devops |
| Priority | HIGH |
| Complexity | LOW |
| Destructive risk | None (read-only verification; execution requires owner authorization) |

## Section 6 — Phase 5: Functional Acceptance (HIGH)

### Task R10 — Accounting Integrity Tests

| Field | Value |
|-------|-------|
| Task ID | R10 |
| Business objective | Verify accounting event deduplication and reservation concurrency |
| Technical objective | Run accounting test suite against staging database |
| Current state | Tests verified against disposable DB (P4-05.2B) |
| Required outcome | All accounting tests pass against staging DB |
| Dependencies | R8, R9 |
| Implementation scope | Run `backend/tests/unit/accounting/`, `backend/tests/integration/accounting/` |
| Acceptance criteria | 99 unit + integration tests pass; reservation concurrency verified |
| Verification procedure | pytest suite; exit code 0 |
| Responsible agent | QA / Coder |
| Priority | HIGH |
| Complexity | MEDIUM |
| Destructive risk | None (test execution only) |

### Task R11 — Canary Execution (Owner Authorization Required)

| Field | Value |
|-------|-------|
| Task ID | R11 |
| Business objective | Execute controlled canary event creation |
| Technical objective | Run create_canary.py with bounded limits against staging |
| Current state | Canary not authorized (P4-05.2C-2 BLOCKED) |
| Required outcome | Canary event created; exactly-once semantics verified; DLQ cutoff verified |
| Dependencies | R8, R9, R10, D-07/D-08 owner decisions |
| Implementation scope | Execute create_canary with max 1,000 events, batch 50, 60 min, 1 worker |
| Acceptance criteria | Event created exactly once; reservation uniqueness enforced; no duplicates |
| Verification procedure | Query event_identity_reservation; verify UNIQUE constraint; check DLQ empty |
| Responsible agent | Owner (authorization) + Coder (execution) |
| Priority | HIGH |
| Complexity | MEDIUM |
| Destructive risk | Low (staging database; bounded canary limits) |

## Section 7 — Phase 6: Production Deployment (MEDIUM, Future)

### Task R12 — Production Deployment

| Field | Value |
|-------|-------|
| Task ID | R12 |
| Business objective | Deploy to production server |
| Technical objective | NGINX reverse proxy, SSL certificates, DNS setup |
| Current state | Not deployed | 
| Required outcome | Application accessible via api.spcnn.ru:8090, ai.spcnn.ru:3000 |
| Dependencies | R1-R11 complete; owner authorization |
| Implementation scope | `DEPLOY_MIGRATE.md`, `DEPLOY_QUICK.md` procedures |
| Acceptance criteria | Backend health check passes; frontend loads; SSL valid |
| Verification procedure | `curl -k https://api.spcnn.ru/health`; `curl -k https://ai.spcnn.ru` |
| Responsible agent | Devops / Owner |
| Priority | MEDIUM |
| Complexity | HIGH |
| Destructive risk | High (production data; requires explicit owner authorization) |

## Section 8 — Critical Path Summary

| Phase | Tasks | Dependencies | Estimated Complexity |
|-------|-------|--------------|---------------------|
| 1 — Canonical Schema Baseline | R1, R2 | — | MEDIUM |
| 2 — Backend Alignment | R3, R4, R5 | R1, R2 | MEDIUM |
| 3 — Legacy Elimination | R6, R7 | R1, R2 | LOW |
| 4 — Fresh System Integration | R8, R9 | R3, R4, R8 | MEDIUM |
| 5 — Functional Acceptance | R10, R11 | R8, R9 | HIGH |
| 6 — Production Deployment | R12 | R1-R11 | HIGH |

**Shortest safe critical path:** R1 → R2 → R3 → R4 → R5 → R8 → R9 → R10 → R11

**Owner authorization required for:** R3 (D-06), R4 (D-02), R8 (seed data), R11 (D-07, D-08), R12 (production access)

## Section 9 — Version

| Field | Value |
|-------|-------|
| Roadmap version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | P4-05.2C-5F, 6A reports; `docs/project_status.md`; `config/implementation_matrix.yaml` |

---

**Confidence: PARTIALLY VERIFIED** — Roadmap based on architecture analysis; task estimates are relative and require owner validation.
