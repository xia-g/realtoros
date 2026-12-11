# Project Status

> **CURRENT STATE — canonical, 2026-12-08.** Project memory (`docs/project_memory/`) is the source of truth; read `PROJECT_STATE.json` first.
>
> - Phase: **P0B closed on a fresh target**; the application release acceptance ran on it on 2026-12-08 and passed.
> - Database: `.env` target rebuilt from `canonical_schema_bootstrap.sql` + DDL `090`–`109`, `init_runtime_privileges` after `108`, alembic stamped `001_canonical_schema_baseline`, partitions created; demo agency + random data (22 tenants, 63 clients). Old 4149-tenant DB dropped after a `pg_dump` (`/tmp/freshdb/old_target_20261208.dump`, sha256 `bca777b9…b16c1`).
> - Migration `109_soft_delete_read_policy` applied on the target: the restrictive `tenant_read_not_deleted` policy is gone from `app.clients` and `app.properties` (it made every soft delete fail with 42501); reads filter `deleted_at IS NULL` in the API modules. Rollback file exists; **not** applied to any other database yet.
> - Acceptance evidence `ev-app-release-acceptance-20261208`: startup under NOBYPASSRLS (`rolsuper=False`, `rolbypassrls=False`), `/health` and `/health/ready` 200, HTTP round on clients/properties/deals/dashboard, posting 201 with an idempotent replay (`idempotent-original-status: 201`), posting errors in `application/problem+json`, runtime INSERT into `automation.automation_schedules` refused with 42501. Suite: app + P0B 109 passed, frontend `vitest` 44 passed, `tsc` clean.
> - Known gap: older endpoints (clients 404) still answer `application/json` with `detail`, not RFC 7807; only the posting endpoints were in scope.
> - OCR stage (2026-12-09, commit `b1866ee`): post-Tesseract analysis with Qwen4 — `backend/ai/document_analysis` (JSON contract `doc-analysis/1.0`, checksum-validated anchors, per-field confidence, routing by document type), wired into the `/upload` job response and `public.document_intake.metadata.analysis`; when the model is down it degrades to anchors-only + manual review. CLI `backend/scripts/doc_analysis.py` (`analyze`/`eval`/`sft`), golden set from DKP 4471-СМ. Unit: 3175 passed, 11 skipped. **Not verified:** real Qwen4 call and the dev-DB write.
> - Next action: accept the OCR stage on the dev host (`AI_QWEN_ENDPOINT`/`AI_QWEN_MODEL`, `eval` baseline, then SFT + LoRA) — task `ocr-qwen4-dev-acceptance-finetune`; after that, apply `109` to the remaining databases in their own window with a backup; step 10a (`apply_sla_scan_schedule --apply`) stays a separate, explicitly authorised ticket.
> - Fresh-DB bootstrap (2026-12-11, `8683caf`): `backend/scripts/bootstrap_test_db.py` builds an empty database to the test state in one command (runtime role, canonical bootstrap + DDL `090`–`115` with `098B` via its sealing wrapper, partitions, optional alembic stamp and seed, `init_runtime_privileges` twice) and is idempotent. `docs/architecture/target-database/RUNBOOK_FRESH_DB.md` rewritten for a foreign host. Verified from zero on `reos_zero_v2` and `reos_zero_v3` (new DB + new role): RC 0, `RESULT: OK`, API `/health`/`/health/ready` 200, login 200, clients/deals 200. Evidence `ev-fresh-db-bootstrap-helper-20261211`.
> - Repository: branch `opus/p0-6-green-suites`, HEAD `8683caf` (pushed).
> - Dev DB has two QA logins for the browser and vitest checks: `qa.mobile@example.com` and `test@example.com`, password `Realtoros2026!`, admin role.
>
> Everything below this block is the historical log written before 2026-12-08 and is superseded where it conflicts with the block above.

## Historical log (as of 2026-10-21)

## Active
- Backend API running on :8090
- Frontend (Next.js) running on :3000
- Database realtoros (test data, 2026-10-20): 6 clients, 3 properties, 0 deals, 6 documents
- 4 regulations loaded (218-ФЗ, 102-ФЗ, 214-ФЗ, 115-ФЗ)
- Alembic head: 068_backfill_company_tax_regimes (linear chain 001-068 verified; disposable DB at /tmp/hermes-p03-pg-GedB/sock:55450 active at head 068)
- Phase 0.3 committed to master: 3fe18e8158c951706c7c90370057223223fb4103 (explicit tenant-to-company mapping, 1:N cardinality)
- P0/D6 Dual-Write committed to master: 38c9846ad735be6c2c4f2238e4ba6cf03fdbe957 (intake dual-write reconciliation and tenant isolation)
- Checkpoint 1 committed to master: 0e57cd1 (deal application service tenant scoping & outbox) and 27fe7d0 (Migration 067 uq_ed_primary_doc partial unique index)
- Checkpoint 2 committed to master: d71d82d (uploads.py tenant scoping, organization_id overwrite fix, frontend company_id alignment)
- Checkpoint 3 committed to master: cf72d96 (DocumentEventBridgeService, classification matrix, semantic guards, promotion route)
- Checkpoint 4 committed to master: eef44b6 (test_document_to_accounting_e2e.py 14 scenarios passing, full atomic rollback, idempotency, operator override audit immutability, cross-company isolation)
- Task B02-P1 committed to master: e8c7bc8 (deal financial intent persistence, deterministic deduplication, advisory locking, pending recognition states)
- Task B02-P1 Posting Rules Alignment committed to master: 8f2c5f5 (align posting rules with deal recognition and company tax policy; 0 collisions; dynamic VAT; advisory locking; strict idempotency; full COA validation)
- Task B02-P1 Phase 1 Onboarding committed to master: d73f4c2 (atomic company onboarding service, Migration 068 backfill, 2026 fiscal periods, zero historical event activation)
- Regression & Integration suite: 183 passed (31 onboarding unit, 16 onboarding e2e, 19 posting unit, 16 posting e2e, 20 deal accounting unit, 13 deal accounting e2e, 14 document bridge e2e, 13 dual-write e2e, 41 tenant/compliance/cli tests) against disposable PostgreSQL 17.10 cluster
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

## Remediation → R-02 (Accounting & Document Intake Reconciliation)

**Registry:** canonical status = this file (`docs/development_rules.md` §MCP Access); audit log = `docs/epics/program-b/accounting-document-reconciliation.md`; backlog tasks = `b02-p0-tenant-isolation`, `b02-p1-deal-accounting-bridge`, `b02-p1-posting-rules-alignment`, `b02-p1-orchestrator-activation`, `b02-p2-ocr-review-routes`, `b02-p2-ocr-async-eventloop-fix`.

**Progress & Current State:**
- **Phase 0.3 Completed (`3fe18e8`):** Multi-entity 1:N explicit mapping (`compliance.company_organization_mapping`), strict FK restrict (Migration 066), Platform Operator CLI (`manage_tenant_mappings.py`), `AccountingTenant` dependency. 87 tests passing.
- **P0/D6 Dual-Write Completed (`38c9846`):** Reconciled intake dual-write to `public.document_intake` (`organization_id`) and `accounting.document_intake` (`company_id`) using a single shared database connection. Form parameter compatibility and tenant isolation enforced in `documents.py`. 11 E2E tests passing (`test_document_dual_write_e2e.py`).
- **Accounting Integration Design Correction Gate Completed:**
  1. *Schema Contracts:* `accounting.accounting_event` is partitioned by `RANGE (event_date)` with compound PK `(id, event_date)`. Uniqueness across partitions cannot be enforced on `source_id` directly; anchored in unpartitioned `accounting.event_document` via partial unique index `uq_ed_primary_doc (document_id) WHERE role = 'primary'` (Migration 067).
  2. *Classification Matrix:* Contracts propose planned obligations (zero auto-post); fulfillment acts/UPDs generate accrual `sale`/`purchase`; cash receipts/orders generate cash events; EGRN extracts generate zero events.
  3. *Field Extraction Guards:* Semantic total matching (prohibiting `max(amounts)`), formal issue date enforcement (prohibiting upload timestamps), explicit currency and CBR conversion, counterparty INN matching.
  4. *Audit Immutability:* Operator overrides stored in `operator_overrides` JSONB while raw extracted fields and OCR text remain strictly immutable.
  5. *Safe uploads.py Remediation:* Injects `AccountingTenant`, eliminates fallback inserting `company_id` into `public.document_intake.organization_id`.

- **Checkpoint 1 Completed (`0e57cd1`, `27fe7d0`):** Enforced tenant scoping and transactional outbox in `deal_application_service.py`; added Migration 067 for `uq_ed_primary_doc` partial unique index on primary event document.
- **Checkpoint 2 Completed (`d71d82d`):** Enforced tenant scoping and eliminated `organization_id` overwrite in `uploads.py` (`confirm_job_property` and `get_upload_job`); aligned frontend `company_id` parameter passing.
- **Checkpoint 3 Completed (`cf72d96`):** Implemented `DocumentEventBridgeService`, mounted promotion route `POST /accounting/documents/{document_id}/promote-event`, wired document import module, and implemented semantic amount/date parsing guards.
- **Checkpoint 4 Completed (`eef44b6`):** Implemented and verified comprehensive 14-scenario E2E integration test suite (`test_document_to_accounting_e2e.py`) against disposable PostgreSQL 17.10 cluster; full regression suite passing at 137/137 tests.
- **Task B02-P1 Completed (`e8c7bc8`):** Implemented Deal financial intent persistence and deduplication bridge (`DealAccountingService`, `DealAccountingConsumer`, `AccountingIntentPayload`). Enforced tenant isolation with `organization_id` aggregate propagation, dynamic `compliance.company_organization_mapping` resolution, transactional `pg_advisory_xact_lock` serialization, scoped `(company_id, deal_id, event_type)` deduplication, deterministic SHA-256 fingerprinting, atomic writes across `accounting_batch`, `accounting_event`, and `recognition_snapshot`, and Owner Decisions (Option A: closing_date fallback to start_date; Option B: pending recognition and pending decision states). Verified with 20 unit tests and 13 full integration scenarios (`test_deal_accounting.py`) against disposable PostgreSQL 17.10 cluster.
- **Task B02-P1 Posting Rules Alignment Completed (`8f2c5f5`):** Implemented `AgencyCommissionRevenue` (DR 62 / CR 90.01 + dynamic VAT for OSNO / pure revenue for USN), `ClientDeposit` (DR 51 / CR 76 for deal deposits), modified `ExpensePayment` (removed `agent_commission`) and `ClientPayment` (excluded deal deposits). Enforced strict mutual exclusivity invariant (1 event -> exactly 1 rule), transactional atomicity, `pg_advisory_xact_lock` concurrency protection, idempotency check with conflicting fingerprint detection, company-scoped chart of accounts validation, and recognition/decision lifecycle gates (`recognition_status in ('recognized', 'confirmed')`, `requires_review = false`, `decision_state = 'included'`). Verified with 19 unit tests (`test_posting_rules.py`) and 16 integration scenarios (`test_posting_engine_e2e.py`) against disposable PostgreSQL 17.10 cluster.
- **Task B02-P1 Phase 1 Onboarding Completed (`d73f4c2`, `9346968`):** Implemented `AccountingOnboardingService` (`onboard_company`, `ensure_accounting_onboarding`), Migration 068 (`068_backfill_company_tax_regimes`), `backend/api/routes/companies.py` route delegation, and `manage_tenant_mappings.py` CLI integration. Idempotently backfilled 140 objectively derivable companies with 2026 fiscal periods (123 unmapped and 64 conflicting companies safely audited and skipped fail-closed; 262 existing configs preserved untouched). Remediated lock ordering across API and CLI (`pg_advisory_xact_lock(company_id)` before organization mapping row locks) and enforced caller-managed transaction precondition (`conn.is_in_transaction()`). Fully verified with 191 passing tests across 10 suites against disposable PostgreSQL 17.10 cluster; zero accidental historical event posting (all 386 historical events remain in `processing_state = 'new'`). Formally accepted under `B02_P1_FINAL_ACCEPTANCE_AUDIT.md`.
- **Task B02-P1 Phase 2 Architecture & Operational Readiness Gate Completed:** Completed comprehensive independent audit of Accounting Core v5 orchestrator background processing. Identified critical defects (DEF-01 through DEF-08). Established target-state architecture: atomic claim queries with `SELECT ... FOR UPDATE SKIP LOCKED`, crash-recovery lease reclamation, connection pool isolation (`get_worker_pool`), and worker supervision design. Approved Decision 1 (Zero-Migration path) and Decision 2 (Historical events quarantine >= 2026-11-14). Recorded in `B02_P1_PHASE2_ARCHITECTURE_READINESS.md`.
- **Task B02-P1 Phase 2 Implementation Completed (Phases 2A, 2B, 2C):** Implemented atomic batch claim queries (`claim_recognition_batch`, `claim_decision_batch`, `claim_retry_batch`) with version fencing (`version = version + 1`), lease timeout reclamation (`reclaim_stale_leases`), dedicated asyncpg connection pool (`get_worker_pool`, min=2, max=5), `LeaseHeartbeat` cooperative background renewal with 15-renewal cap and task cancellation at interval 16, bounded backlog drain mechanics (up to 10 cycles = 500 events burst), and `WorkerSupervisor` managing 4 supervised loops with graceful shutdown (`ACCOUNTING_WORKERS_SHUTDOWN_TIMEOUT_SEC`). Enforced single-worker Uvicorn topology validation. Formally accepted in `B02_P1_PHASE2C_ACCEPTANCE_AUDIT.md`.
- **Task B02-P1 Phase 3A Observability Completed (`59b68df`):** Implemented canonical Prometheus text exposition (`GET /metrics`), wired `PrometheusAccountingExporter` into FastAPI lifespan, registered 19 metrics (counters, gauges, histograms), bounded label vocabulary, and strict forbidden token guards (`FORBIDDEN_METRIC_TOKENS`) preventing PII and tenant leaks. Formally accepted in `B02_P1_PHASE3A_POST_COMMIT_AUDIT.md`.
- **Task B02-P1 Phase 3B Observability Hardening Completed (`5b1909d`):** Remediated PostgreSQL 17 `FILTER (WHERE ...)` syntax in backlog query, default dictionary keys in `health_snapshot`, Pydantic settings indentation, and test fixture DSN resolution. Formally certified and committed in `5b1909dd6fe5c51f5750b4c11441f2f84dca3550`.
- **Task B02-P1 Phase 4 / P4-01 Operational Readiness Discovery Completed:** Comprehensive 10-domain operational assessment of accounting workers subsystem, runbooks (kill-switch, manual lease reclaim, DLQ reprocessing, rollback), and failure-mode validation plan. Documented in `B02_P1_PHASE4_P4_01_OPERATIONAL_READINESS_DISCOVERY.md`.
- **Task B02-P1 Phase 4 / P4-02 Failure-Mode & Chaos Testing Completed:** Executed all 6 chaos scenarios against disposable staging PostgreSQL cluster (Worker SIGKILL, DB outage, lease expiry, 5-worker concurrent race with 100 events, 1000-event backlog surge, poison pill DLQ routing). 100% passed with machine-verifiable evidence. Documented in `B02_P1_PHASE4_P4_02_FAILURE_MODE_TESTING.md`.

**Next Gate:** Program B Task `b02-p1-orchestrator-activation` Phase 4 / P4-03 Operational Staging Dry-Run & Monitoring Assets (Prometheus scrape configs, Alertmanager alert rules, batch size 15 tuning, and pool size 10 expansion).
