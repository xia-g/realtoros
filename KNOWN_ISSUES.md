# KNOWN_ISSUES.md

## Section 1 — Issue Status Definitions

| Status | Definition |
|--------|------------|
| OPEN | Issue identified; not yet resolved |
| FIXED | Issue resolved; fix deployed |
| MITIGATED | Workaround in place; root cause not fully resolved |
| BLOCKED | Cannot resolve without owner decision or external dependency |
| DEFERRED | Postponed to future phase |
| CLOSED | Issue closed; no longer relevant |

## Section 2 — Critical Issues

| Issue ID | Title | Severity | Status | Description | Evidence | Required Action |
|----------|-------|----------|--------|-------------|----------|-----------------|
| KI-01 | DSN guard excludes staging database | Critical | OPEN | DSN guard allowlist (`dsn_guard.py` lines 27-34) permits only disposable socket (`/tmp/hermes-p03-pg-GedB/sock:55450/realtoros_mig`). Application cannot connect to any staging database. | `dsn_guard.py` lines 27-34; P4-05.2C-3/4/5F | Add staging target to ALLOWED_TARGETS (D-06 owner decision) |
| KI-02 | Migration forward reference blocker | Critical | OPEN | Migrations 027/029 add FKs to `public.companies(id)` which doesn't exist until migration 062. Full replay (001→070) impossible on empty database. | Migrations 027 lines 19-37, 029 line 133, 062 line 52; P4-05.2C-5D/5E | Use canonical schema bootstrap (Option B); abandon migration replay for new DB |
| KI-03 | Seed data not available for migration 068 | Critical | OPEN | Migration 068 backfills tax_regime/tax_period from companies+organization_profiles+company_organization_mapping. On empty database, these tables exist but have 0 rows. | Migration 068 lines 44-219; P4-05.2C-5F | Provide seed data or skip migration 068 (owner decision) |
| KI-04 | Automation feature flags all default OFF | High | OPEN | All automation feature flags (persistence, scheduler, execution, delivery) default to False in `config.py`. No runtime task persistence, no scheduler, no worker execution. | `config.py` lines 84-97; `config/implementation_matrix.yaml` | Enable flags after canonical schema (owner decision) |
| KI-05 | No runtime automation_tasks table | High | OPEN | Migration 049 creates `automation.automation_tasks` but it's not applied at runtime. Task API is file-backed (backlog.json) only. | `config/implementation_matrix.yaml`; Migration 049 | Apply migration 049 after canonical schema; or include in bootstrap |

## Section 3 — Medium Issues

| Issue ID | Title | Severity | Status | Description | Evidence | Required Action |
|----------|-------|----------|--------|-------------|----------|-----------------|
| KI-06 | Bootstrap artifact not tested | Medium | OPEN | Controlled bootstrap SQL not tested against actual staging database. | P4-05.2C-5F | Test against disposable PostgreSQL (R2) |
| KI-07 | Schema equivalence not verified | Medium | OPEN | Schema equivalence between bootstrap and canonical not executed. Requires disposable PostgreSQL. | P4-05.2C-5F | Run verification queries (R2) |
| KI-08 | 30-minute recovery objective not measured | Medium | OPEN | Restore drill with representative data not performed. Empty DB restore (17ms) doesn't establish RTO. | P4-05.2C-4 | Restore drill with representative data |
| KI-09 | Models/__init__.py empty | Low | OPEN | `backend/models/__init__.py` is 0 bytes. Models may not be auto-registered. | `backend/models/__init__.py` | Confirm model registration mechanism |
| KI-010 | /health reports stale migration_head | Low | OPEN | `/health` endpoint reports `migration_head=034_control_plane_schema` which doesn't reflect actual DB state. | `docs/project_status.md` line 21 | Fix health check to report actual alembic_version |

## Section 4 — Low Issues

| Issue ID | Title | Severity | Status | Description | Evidence | Required Action |
|----------|-------|----------|--------|-------------|----------|-----------------|
| KI-011 | Event publisher disabled | Low | OPEN | `EVENT_PUBLISHER_ENABLED=0`; event publishing not active. | `docs/project_status.md` line 22 | Enable after canonical schema |
| KI-012 | Integration tests use production DB | Medium | OPEN | Integration tests default to `DATABASE_SYNC_URL` → production DB; no disposable-DB override configured. | `docs/project_status.md` line 59 | Configure disposable-DB override for tests |
| KI-013 | 5 pre-existing unit test failures | Low | OPEN | 5 failures in `backend/tests/unit/application/test_deal_application_service.py` (stale mocks, one test reaching real DB). | `docs/project_status.md` line 60 | Fix stale mocks; isolate DB-dependent tests |

## Section 5 — Resolved Issues

| Issue ID | Title | Severity | Status | Resolution | Evidence |
|----------|-------|----------|--------|------------|----------|
| KI-R1 | Document→Deal promotion duplicate-checksum bug | Fixed | FIXED | `backend/application/deal_application_service.py::_resolve_public_document_id` fixed to return `document_id` instead of RowMapping repr | `docs/project_status.md` line 50-51 |
| KI-R2 | Legacy SLA checker registered but never scheduled | Mitigated | MITIGATED | `legacy_sla_checker_registration_enabled()` guard prevents dual scanning; new SLA scan (automation_schedules → S5 → S6) is authoritative | `backend/main.py` lines 33-53, `config.py` line 91 |

## Section 6 — Version

| Field | Value |
|-------|-------|
| Issues version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | `docs/project_status.md`, `dsn_guard.py`, Migration 027/029/062, `config.py`, P4-05.2C-5F/6A |

---

**Confidence: VERIFIED** — All issues sourced from `docs/project_status.md`, migration source analysis, and prior phase reports.
