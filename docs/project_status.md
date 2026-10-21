# Project Status

## Active
- Backend API running on :8090
- Frontend (Next.js) running on :3000
- Database realtoros (test data, 2026-10-20): 6 clients, 3 properties, 0 deals, 6 documents
- 4 regulations loaded (218-ФЗ, 102-ФЗ, 214-ФЗ, 115-ФЗ)
- Alembic head: 060_normalize_deal_workflow_playbook_fk; repository expects 061_unique_knowledge_revision_number (not applied)
- 102 partitions (pg_inherits, 2026-10-20)
- MCP (static, 2026-10-21): stdio 29; HTTP catalog 46 = 37 registry + 9 unavailable; `search_project_memory` and `get_project_document` present; standard MCP-over-HTTP implemented (`81a5317`). Historical (P3-A1 2026-10-20, PID 1890113): 44/35/9, `initialize -32601` — SUPERSEDED. Runtime after the 2026-10-21 restart not re-verified here. Not production-ready.
- `/health` still reports stale `migration_head=034_control_plane_schema`; not a DB-state source
- Event publisher disabled (EVENT_PUBLISHER_ENABLED=0)

## Pending
- Production deployment with NGINX reverse proxy
- DNS setup for 5 subdomains
- SSL certificates (Let's Encrypt)

## Infrastructure → Completed
- Database: realtoros @ 127.0.0.1:5432 (user: realtoros)
- Backend port changed from 8000 to 8090
- Frontend port: 3000
- PostgreSQL trust auth → realtoros user with password

## Frontend → Completed
- next build succeeds (0 type errors)
- Layout: sidebar + content + copilot drawer
- Pages: Dashboard, Login, Deals list, Deal Workspace ([id]), Clients, Documents, Operations, Admin
- Admin page: domains, settings, health widgets

## Backend Fixes → Completed
- Fixed structlog logging config (ProcessorFormatter compatibility)
- Fixed corrupted api/router.py
- Fixed missing dependencies (apscheduler, tiktoken, langchain-core)

## Remediation → R-01 (Document → Deal promotion)

**Registry:** canonical status = this file (`docs/development_rules.md` §MCP Access); remediation artifacts live under `test/` (`remediation-01`, `remediation-gate-R1`); B5 gate log = `docs/epics/program-b/b5-business-automation/rollout-execution-log.md`.

**Defect:** `backend/application/deal_application_service.py::_resolve_public_document_id` returned the string repr of the selected `RowMapping` instead of its `document_id` (duplicate-checksum path). Fixed by one expression: `str(min(results, key=lambda r: r["created_at"])["document_id"])`. Diff is confined to that method.

**Verified (ad-hoc, isolated):**
- Unit: `TestPublicDocumentResolutionUsesChecksum` → 5 passed (under `.venv` and `venv/`); new focused tests cover duplicate-checksum → earliest id, empty → None, no-hash → None.
- DB E2E on throwaway cluster `127.0.0.1:55433` (`/tmp/b5pg`, trust auth, alembic head `060`): 2 duplicate-checksum rows → earliest `document_id` selected; unknown checksum → None; resolve is side-effect free.
- Endpoints confirmed registered (live OpenAPI): `GET /api/v1/deals/{deal_id}/workflow/checkpoint`, `POST /api/v1/deals/{deal_id}/workflow/check_overdue`.

**Limitations / blockers:**
- Full pilot chain (promote → workflow → SLA → `sla.breached` → B5 task → NotificationRequest) NOT executed: `accounting.document_intake` is absent from the fresh alembic schema (head `060` does not create it; migration `044` documents it as out-of-band), so `promote_to_deal` cannot run on a freshly migrated DB.
- Integration tests default to the production DB (`DATABASE_SYNC_URL` → `realtoros@127.0.0.1:5432`); no disposable-DB override is configured.
- 5 pre-existing, unrelated failures remain in `backend/tests/unit/application/test_deal_application_service.py` (stale mocks on `get_deal`/`list_deals`; one unit test reaching the real DB).

**Next gate:** STG-08 (SLA overdue scan) — preparation only; feature flags NOT enabled (requires a separate gate).
