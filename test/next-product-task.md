NEXT PRODUCT TASK

Task: Owner decision on the application release and production acceptance for package 096–108 (migrations are applied)
Source: docs/project_memory/PROJECT_STATE.json (canonical state, 2026-12-07T14:35Z); docs/architecture/target-database/WO_PRODUCTION_ROLLOUT_107_108.md §9
Current status: The chain 098B → resolver → 099 → 100 → 101 → init → 107 → 108 → init → verify-only was applied to the target database (127.0.0.1:5432) at 2026-12-07 14:32:02–14:32:03Z inside the authorised 14:30–15:00 UTC window. Every step OK, verify-only missing=[]. Runtime checks under NOBYPASSRLS passed, all negative writes refused with 42501. Data unchanged: 4149 tenants, 57 ledger entries without legs, 0 posting legs, 0 schedule rows. Evidence ev-p0b-rollout-applied-20261207 and ev-p0b-runtime-checks-target-20261207. Branch opus/p0-6-green-suites, HEAD e89e8a1; no commits or push.
Dependencies:
  - Owner approval of the application release (compatible app version, runtime checks, smoke tests)
  - Owner approval of production acceptance scope (tenant isolation, posting/idempotency, audit, outbox, scheduler, monitoring)
  - Step 10a apply_sla_scan_schedule --apply needs its own ticket and explicit authorisation; it is not part of this approval
  - MCP suite repair (wi-p2-mcp-suite-repair) remains a separate blocker for the first release; it does not block release approval itself
Acceptance criteria:
  - Release approval recorded with the app version and the deploy step order (init_runtime_privileges --verify-only before start)
  - Production acceptance results attached as evidence per surface (tenant isolation, posting/idempotency, audit, outbox, scheduler, monitoring)
  - Step 10a, if authorised separately, records exactly one row for schedule_key = 'sla_overdue_scan' and its rollback is the single-row DELETE with expected DELETE 1
Why this is next: The database half of P0B is closed and verified on the target; the only remaining gates are the application release, production acceptance, and the separately authorised schedule row.

Previous value (superseded 2026-12-07): "Owner approval of the P0B rollout window (package 096–108), then read-only preflight on the named target database". The window was approved, the preflight passed, and the chain was applied; that gate is closed.
