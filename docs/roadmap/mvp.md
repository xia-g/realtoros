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

## Current

**MCP consolidation** — checkpoint locked on `master` through `dedd02f` (`docs/architecture/mcp-project-memory-evidence.md` §19). Static surfaces: stdio 29; HTTP catalog 46 = 37 registry + 9 unavailable; standard MCP-over-HTTP implemented (`81a5317`). Historical P3-A1 numbers (44/35/9, PID 1890113, `initialize -32601`) are SUPERSEDED. Branch A/S3 work remains uncommitted; positive ownership, admin mutation and publisher-on remain UNVERIFIED.

## Next

- Consolidate Branch A/S3 work (owner-scoped, hunk-level)
- Isolated staging: positive tenant ownership, admin mutation, publisher-on gate
- Deployment to production
- Performance tuning under load
