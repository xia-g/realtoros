# Correction work order — P-4 / P-5 (P45-IR-01 … P45-IR-10)

Status: **AUTHORIZED — development only**. Issued 2026-12-01 after the Owner verdict
`P-4/P-5 = FAIL`, correction AUTHORIZED, `P-2 = DEFERRED`, production readiness
`NOT VERIFIED`. DDL / RLS / canonical bootstrap stay frozen; approved roles and the
tenant model are not touched. No commit or push without separate authorization.

Baseline: `e973ca1` (`opus/p0-6-green-suites`).

## 0. Governing decisions

- The only public stage-change endpoint is `PATCH /deals/{id}/status`.
- One application service and one transition graph serve every caller. The graph is
  `APPROVED_STAGE_TRANSITIONS` in `backend/domains/deal/models.py`; every other table is
  derived from it, never maintained by hand.
- Ratified edges added to the P-5 specification: `CANCELLED -> ARCHIVED` allowed;
  `COMPLETED -> CANCELLED` refused. Archiving a completed deal must not turn it into a
  lost one, archiving a cancelled deal must not turn it into a won one.
- `actor` is not part of the trusted server context: it is removed from request models
  and service signatures, and stays derived from `TenantContext.user_id`.
- `backend/app/router.py` is not part of the production runtime (`backend.main:app`
  mounts `backend.api.router` only); its bypass route is removed, not promoted.
- Accounting stays `DEFERRED`: no `accounting.*` reads, no postings, no balances.

## 1. Traceability matrix

| Finding | Change (file) | Test | Acceptance criterion |
|---|---|---|---|
| P45-IR-01 Deal + Outbox are not atomic | `backend/application/deal_application_service.py` (`advance_status` no longer commits), `backend/api/deals.py` (PATCH stages the outbox event in the same transaction and commits once) | `tests/integration/app/test_deal_status_atomic.py` | A forced outbox INSERT failure leaves `app.deals.deal_stage` unchanged (no partial commit); a successful PATCH leaves exactly one committed deal row change and one committed outbox row |
| P45-IR-02 graph conflict and multiple entries | `backend/services/deal_lifecycle_service.py` (transitions derived from `APPROVED_STAGE_TRANSITIONS`), `backend/application/workflow_application_service.py` (`advance_workflow` delegates to `DealApplicationService.advance_status`), `backend/api/routes/deal_workflow.py`, `backend/app/router.py` (bypass route removed) | `backend/tests/unit/services/test_deal_lifecycle_service.py`, `tests/integration/app/test_stage_single_entry.py` | `VALID_STATUS_TRANSITIONS` is a derived alias; a status the graph refuses is refused identically by `PATCH /status` and `POST /workflow/advance`; no third entry exists |
| P45-IR-03 workflow read path has no tenant predicate | `backend/application/workflow_application_service.py` (`get_workflow`, `_get_deal` take `tenant_id`), `backend/api/routes/deal_workflow.py` (verified tenant dependency) | `tests/integration/app/test_workflow_tenant_scope.py` | A foreign-tenant `deal_id` answers 404 on both `GET /workflow` and the snapshot returned by advance, even on a privileged connection |
| P45-IR-04 two tid↔membership mechanisms | `backend/api/dependencies.py` (single `membership_tenant_matches`), `backend/api/routes/deals_v2.py` (uses it) | `tests/integration/f2/test_tenant_membership_single_mechanism.py` | Exactly one SQL rule maps `tid` to membership; both call sites go through it; mismatch is refused in both |
| P45-IR-05 dashboard misclassifies archived deals | `backend/api/routes/dashboard.py` (outcome CASE on `deal_stage` + `actual_closing_date`), `backend/application/deal_application_service.py` (sets `actual_closing_date` on `COMPLETED`), `frontend/app/page.tsx` (CRM wording) | `tests/integration/app/test_dashboard_outcome_semantics.py` | `ARCHIVED` after `COMPLETED` counts as won; `ARCHIVED` after `CANCELLED` counts as lost; neither flips; money is labelled CRM deal value, `money.available=false` |
| P45-IR-06 bootstrap defect is not closed by 092 | `docs/implementation/P0.6/FINAL_REACCEPTANCE/DEFECT_OUTBOX_MAINTENANCE_001_20261130.md` (status note) | — (tracked defect, no code) | Defect stays open as a canonical-bootstrap blocker; migration 092 is documented as dev-only |
| P45-IR-07 unused `actor` | `backend/api/deals.py` (`StatusTransitionRequestModel`), `backend/api/routes/deal_workflow.py`, `backend/application/deal_application_service.py`, `backend/application/workflow_application_service.py` | unit + integration suites | No request model or signature accepts `actor`; incoming `actor` is ignored (unknown field), attribution comes from the verified user id |
| P45-IR-08 request-path `asyncpg.connect` | `backend/platform/database/asyncpg_pool.py` (new bounded pool), `backend/api/clients.py`, `backend/api/routes/auth.py`, `backend/api/routes/dashboard.py` | `backend/tests/unit/platform/test_asyncpg_pool.py`, integration suites | No `asyncpg.connect` in a request path; connections come from one bounded pool with server-side timeouts; the pool closes on shutdown |
| P45-IR-09 CO-1 not proven under NOBYPASSRLS | `tests/integration/f2/test_login_tenant_mint.py` | same file | The real login path is exercised with a NOBYPASSRLS DSN in both privilege modes: with a privileged DSN it mints `tid`; with the RLS DSN it must not fabricate one and tenant reads must fail closed (403) |
| P45-IR-10 `xml_nested_block` uncovered | `backend/services/knowledge/security/xml_detector.py` (no change expected), `tests/unit/services/knowledge/test_xml_detector_nested_block.py` | new test file | `xml_nested_block` fires for a privileged container opened inside untrusted content, and does not fire for benign markup |

## 2. Ordered execution

1. P45-IR-01 and P45-IR-02 (blocking pair).
2. P45-IR-03 and P45-IR-04 (tenant isolation).
3. P45-IR-05 (dashboard semantics).
4. P45-IR-07, P45-IR-08, P45-IR-09, P45-IR-10.
5. Full run: Mode 1 (setup DSN + `realtoros_rls`), Mode 2 (fully unprivileged), `backend/tests/unit`.
6. Independent Antigravity review; no PASS is claimed before it.

## 3. Out of scope

- `accounting.*` activation (P-2, DEFERRED), any DDL/RLS/bootstrap change, any
  production deployment, any commit or push.
