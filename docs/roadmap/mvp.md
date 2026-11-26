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

**B02-P1 Phase 4 / P4-03 — Operational Staging Dry-Run & Monitoring Assets**:
Authoring Prometheus scrape configurations, Alertmanager alert rules in `deploy/monitoring/`, worker batch size / pool tuning, and final pre-activation gate.

## Next

- Author monitoring assets (`prometheus.yml` scrape job, Alertmanager alert rules)
- Operational staging dry-run on disposable cluster
- Owner authorization gate for production activation (`ACCOUNTING_WORKERS_ENABLED=True`)
- Deployment to production with NGINX reverse proxy
