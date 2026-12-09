# Roadmap — MVP to Production

## Completed ✅

### Sprint 1 — Domain Model
Users, Clients, Properties, Deals, Documents, Leads, Tasks, Roles

### Sprint 2 — Service Layer
CRUD + business logic services for all entities

### Sprint 3 — Agent Runtime + Knowledge
FastMCP server, Knowledge Graph, Embeddings, Context Builder

### Sprint 4 — Memory + Security (P4, P5, P6)
Memory Layer, Security Layer, Agent Runtime

### Sprint 5 — Deal Lifecycle + Governance
Compliance Engine, Risk Engine, Deal Governance, Document Requirements

### Sprint 6A — Regulatory Intelligence
Rosreestr/FNS/CBR adapters, RegulationParser, RegulationDiff

### Sprint 6B — Deal Operations
Playbooks, SLA, Timeline, Stakeholders, Document Validation, Deal Health

### P2 OCR — Document analysis after Tesseract (2026-12-09, `b1866ee`)
Tesseract text → Qwen4 structuring → `doc-analysis/1.0` JSON with checksum-validated
identifiers, per-field confidence and routing by document type; CLI `analyze`/`eval`/`sft`
and a golden set for the fine-tuning loop. Real-model acceptance pending on the dev host.

### Sprint 7A — Analytics
Business Metrics, Funnel, Team Performance, Portfolio, Predictions

### Sprint 7B — Executive Dashboard
KPI, War Rooms, Executive AI Copilot, Telegram Assistant

### Sprint 8 — Autonomous Operations
Task Orchestrator, Assignment, Escalation, Deal Recovery, Executive Actions

### Sprint 8.5-8.8 — Production Hardening
Architecture review, real event emission, partitioning, CHECK constraints, FK fixes, Agent budgets, 25 adversarial tests

### Sprint UI-1 — Platform Configuration
PlatformSettings, DomainConfigService, 180 URL routes, NGINX config, RBAC matrix

### Sprint UI-2 — Operations Console
Next.js 15 frontend: CRM, Deal Workspace, Documents, AI Copilot, Admin Console

### Program B — Accounting Core v5 & Operational Readiness (B02-P1)
- Phase 0.3 / P0-D6: Tenant Isolation & Dual-Write Reconciliation (`3fe18e8`, `38c9846`)
- Phase 1: Deal Accounting Bridge, Posting Rules & Company Onboarding (`e8c7bc8`, `8f2c5f5`, `d73f4c2`)
- Phase 2: Orchestrator Architecture, Concurrency Locks & Supervised Loops (Phases 2A, 2B, 2C)
- Phase 3: Prometheus Observability & Hardening (`59b68df`, `5b1909d`)
- Phase 4: Operational Readiness Discovery (P4-01) & Chaos Testing (P4-02) Verified (100% pass)

## Current

**P0B — Database/RLS restoration package `096`–`108` — APPLIED AND VERIFIED** (2026-12-07):
Chain `096 → 096g → 097 → 098 → 098B → drift resolver → 099 → 100 → 101 → init_runtime_privileges → 107 → 108 → verify-only`
was applied to the target database (`127.0.0.1:5432`, 4149 tenants) on 2026-12-07 14:32:02–14:32:03Z inside the
Authorised window 14:30–15:00 UTC, strictly in the authorised order; every step OK, `verify-only` reports `missing=[]`.
Runtime checks under the runtime `NOBYPASSRLS` role passed: privilege matrix matches the design, every negative write
refused with `42501`. Data unchanged: 4149 tenants, 57 ledger entries without legs, 0 posting legs, 0 schedule rows.
Backup/rollback readiness was proven before the window by a scratch restore. Evidence
`ev-p0b-rollout-applied-20261207`, `ev-p0b-runtime-checks-target-20261207`, `ev-p0b-restore-proof-20261207`.
Branch `opus/p0-6-green-suites`, HEAD `e89e8a1` (working tree not committed at sync time).

## Next

- Owner decision on the application release: compatible app version, runtime checks and smoke tests.
- Owner decision on production acceptance scope: tenant isolation, posting/idempotency, audit, outbox, scheduler, monitoring.
- Step 10a `apply_sla_scan_schedule --apply` stays outside this approval: it needs its own ticket and explicit authorisation, and creates exactly one row for `schedule_key = 'sla_overdue_scan'`. Its rollback is a single-row `DELETE` with expected `DELETE 1`; it is not automated (no `--rollback` in the executor).
- Separate work item `wi-p2-mcp-suite-repair`: MCP suite must pass its own acceptance before MCP enters the first production release.
