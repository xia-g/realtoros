NEXT PRODUCT TASK

Task: Production window — apply 109_soft_delete_read_policy to the production database and roll the application release onto it
Source: docs/project_memory/PROJECT_STATE.json (canonical state, 2026-12-08); docs/architecture/target-database/WO_APPLICATION_RELEASE_ACCEPTANCE.md §7
Current status: The `.env` target was rebuilt from canonical bootstrap + DDL 090–109 on 2026-12-08, migration 109 is applied there, and the application release acceptance (§4) passed on it — evidence ev-app-release-acceptance-20261208. App + P0B integration 109 passed, frontend vitest 44 passed, tsc clean, mobile login verified in the browser at 390px. Branch opus/p0-6-green-suites, HEAD 64dfa36 pushed.
Dependencies:
  - Owner approval of the production window (server, date and time, start in TZ, duration, end)
  - Fresh `pg_dump` of the production database plus a proven restore into a scratch database before any DDL
  - The deploy step order stays: `init_runtime_privileges --verify-only` before the API starts
  - Step 10a apply_sla_scan_schedule --apply needs its own ticket and explicit authorisation; it is not part of this approval
  - MCP suite repair (wi-p2-mcp-suite-repair) remains a separate blocker for the first release; it does not block release approval itself
Acceptance criteria:
  - 109 applied in the window with the verification block reporting zero remaining `tenant_read_not_deleted` policies on app.clients and app.properties
  - Soft delete works under the runtime role: DELETE 204, re-read 404, row still present with deleted_at set
  - The same §4 acceptance probe passes against production: NOBYPASSRLS startup, health/ready 200, posting 201 with idempotent replay, problem+json on posting errors, runtime INSERT into automation.automation_schedules refused with 42501
  - Results attached as evidence per surface (tenant isolation, posting/idempotency, audit, outbox, scheduler, monitoring)
Why this is next: the dev target is closed and accepted; the only remaining gates are the production application of 109 with the release, and the separately authorised schedule row.

Previous value (superseded 2026-12-08): "Owner decision on the application release and production acceptance for package 096–108 (migrations are applied)". The decision was taken, the fresh target was built and the acceptance ran there; that gate is closed.
