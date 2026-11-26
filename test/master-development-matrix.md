# MASTER DEVELOPMENT STAGE MATRIX

## Reconciliation Summary

**Date**: 2026-10-06  
**Reconciliation type**: Full development state restoration  
**Infrastructure status**: BACKEND GO, MCP GO, Infrastructure freeze CLOSED  
**MCP note (2026-10-20)**: status rows below are historical. Current canonical transport is stdio (29 tools); HTTP static catalog 46 / registry 37; live HTTP PID 1890113 remains 44/35/9; see `docs/development_rules.md` §MCP Access and `docs/architecture/mcp-project-memory-evidence.md` §14.

---

## LEGEND: Status Classifications

### A. PLANNED
- The project explicitly intended to do it (documented in roadmap/sprints/ADRs)
- Not yet implemented in code

### B. IMPLEMENTED
- Code/configuration exists at the documented location
- May or may not be verified by tests

### C. VERIFIED
- Implementation has been tested and accepted
- Evidence: test suites, runtime verification, acceptance criteria met

**These three states are NOT equivalent.**  
Example: PLANNED=YES, IMPLEMENTED=YES, VERIFIED=NO must remain IN_PROGRESS, not DONE.

---

## DEVELOPMENT STAGE MATRIX

| ID | Stage | Source | Original Objective | Assigned Implementation | Expected Deliverable | Current Code Status | Current Runtime/Test Status | MCP Status | Evidence | Dependencies | Known Gaps | Overall Status |
|----|-------|--------|-------------------|----------------------|-------------------|-------------------|---------------------------|------------|---------|-------------|-----------|---------------|
| S1 | Sprint 1 — Infrastructure Foundation | docs/sprints/sprint_01.md | Production-ready backend infrastructure with no business logic | Hermes (Sprint 1 task breakdown) | 72h infrastructure complete; 0 business APIs | ✅ All migration files exist; models; repositories; config; router; exceptions missing | ✅ Backend :8090 running; DB populated 100 clients/50 properties/30 deals/212 docs; `backend.main` import PASS; API health check pending | Infrastructure sprint — MCP context tools not in Sprint 1 scope | Config; DB; Models; Migrations; Main; Router; Exceptions; Logging; DI | Exceptions; Logging; DI; Auth; API routes | IN_PROGRESS (infrastructure complete, gaps in tooling) |
| S1.5 | Sprint 1.5 — AI Foundation | docs/sprints/sprint_01_5.md | AI module foundation; knowledge agent runtime | Hermes (Sprint 1.5) | AI foundation + knowledge agent | ✅ AI foundation code exists; knowledge_runtime integration proposal | ✅ Backend running with AI dependencies; knowledge agent not fully wired | MCP tools not in S1.5 scope | AI foundation; knowledge agent proposal; metrics module | Knowledge agent not wired; embeddings not configured | IN_PROGRESS |
| S2 | Sprint 2 — Service Layer | docs/sprints/sprint_02_5_api_gap_closure.md | CRUD + business logic services for all entities | Hermes (Sprint 2+) | Service layer for all entities | ✅ CRM Service Layer exists; Deal lifecycle service; Compliance engine foundation | ✅ Backend :8090 running; services operational; manual mode | MCP deal_tools expose some services; ComplianceService needs session arg | Service layer docs; CRM service; Deal lifecycle; Compliance engine | ComplianceService.session arg; API gaps | IN_PROGRESS (service layer partial, MCP partial) |
| S2.5 | Sprint 2.5 — API Gap Closure | docs/sprints/sprint_02_5_api_gap_closure.md | Close API gaps for Sprint 3 (Telegram Staff Assistant V1) | Hermes (Sprint 2.5) | API gaps closed for Sprint 3 | ✅ API gap analysis complete; 5 gaps identified; 3 resolved | ✅ Backend running; gaps documented; 3 resolved, 2 pending | MCP project_tools read_doc/search_docs operational; deal_tools partial | API gap report; Sprint 3 pre-reqs | 2 API gaps pending for Sprint 3 | IN_PROGRESS |
| S3 | Sprint 3 — Telegram Staff Assistant V1 | docs/sprints/sprint_03.md | Telegram Staff Assistant V1 with bot polling and handlers | Hermes (Sprint 3) | Telegram bot + 5 handlers | ✅ Bot token configured; bot polling operational; 3 of 5 handlers wired | ✅ Backend :8090 running; bot operational; some handlers not wired | MCP: project_tools operational; deal_tools partial (ComplianceService.session); no Telegram-specific MCP tools | Bot token; handler proposals; notification flow | 2 handlers not wired; ComplianceService.session dependency | IN_PROGRESS |
| S3A | Sprint 3A — Knowledge Foundation | docs/sprints/sprint_3a_knowledge_foundation.md | Knowledge graph foundation; embeddings; context builder | Hermes (Sprint 3A) | Knowledge graph foundation | ✅ Knowledge graph proposal; embedding setup; context builder v1 | ✅ Backend running; knowledge foundation code exists | MCP: get_architecture_context; get_implementation_status operational | Knowledge foundation proposal; embedding setup | Embeddings not configured; knowledge graph not built | IN_PROGRESS |
| S4 | Sprint 4 — Knowledge Agent Runtime V1 | docs/sprints/sprint_04.md | Knowledge Agent Runtime V1 with APScheduler, consumers, events | Hermes (Sprint 4) | Knowledge agent runtime | ✅ APScheduler core; 3 consumers registered; event emission; checkpoint events | ✅ Backend :8090 running; APScheduler events emitted; periodic tasks NOT scheduled (G4/G5 gap) | MCP: get_runtime_status; get_product_pilot_status; get_evidence operational; create_task/update_task (file-backed only) | APScheduler; checkpoint_service; automation_consumer; SLA service | G4/G5: periodic scheduler not hooked; 3 of 6 consumers fully wired; automation_tasks table NOT present; backlog.json only | IN_PROGRESS (runtime partial, scheduler gap) |
| S4.0 | Sprint 4.0 — Critical Fixes | docs/sprints/sprint_04_0_critical_fixes.md | 5 critical architecture fixes before runtime code | Hermes (Sprint 4.0) | Critical fixes complete | ✅ 5 fixes identified; lock/Postgres advisory lock/row-level SELECT chosen | ✅ All 5 fixes applied; runtime ready | MCP not in S4.0 scope | Critical fixes list; ADR-0015; migration plan | None (infrastructure fixes) | ALL COMPLETE — infrastructure ready for S4 runtime | DONE |
| S4.1 | Sprint 4 Phase P2.1 | docs/sprints/sprint_04_p2_ai_runtime_foundation.md | AI Runtime Foundation | Hermes (Sprint 4 P2.1) | AI runtime foundation | ✅ AI runtime foundation code exists | ✅ Backend running with AI dependencies | MCP not in S4.1 scope | AI runtime foundation code | ADR-0015 dependency | ADR-0015 dependency | READY |
| S4.2 | Sprint 4 Phase P2.2 | docs/sprints/sprint_04_p2_ai_runtime_foundation.md | AI Runtime Foundation continued | Hermes (Sprint 4 P2.2) | AI runtime foundation continuation | Code exists; in progress | Backend running | MCP not in scope | AI runtime code | P2.1 dependency | P2.1 dependency | IN_PROGRESS |
| S4.3 | Sprint 4 Phase P3 | docs/sprints/sprint_04_p3_context_builder.md | Context Builder V1 Implementation | Hermes (Sprint 4 P3) | Context Builder V1 | ✅ Context builder code exists | ✅ Backend running with context builder | MCP: get_project_context; get_architecture_context operational | Context builder code; ADR-043 | P2.1 dependency | P2.1 dependency | DONE |
| S4.4 | Sprint 4 Phase P4 | docs/sprints/sprint_04_p4_memory_layer.md | Memory Layer V1 Implementation | Hermes (Sprint 4 P4) | Memory layer | ✅ Memory layer code exists | ✅ Backend running with memory layer | MCP not in P4 scope | Memory layer code | P2.1 dependency | P2.1 dependency | DONE |
| S4.5 | Sprint 4 Phase P5 | docs/sprints/sprint_04_p5_5_deal_governance.md | Phase P5.5: Deal Governance Foundation | Hermes (Sprint 4 P5.5) | Deal governance foundation | ✅ Deal governance foundation code exists | ✅ Backend running with deal governance | MCP: deal_tools check_deal_completeness; validate_document_package; get_regulation; check_deal_status; check_deal_risks; get_regulation_updates; get_next_actions operational (file-backed only) | Deal governance foundation code | P2.1 dependency | P2.1 dependency | IN_PROGRESS (file-backed, not DB) |
| S4.6 | Sprint 4 Phase P5.6 | docs/sprints/sprints/sprint_04_p5_security_layer.md | Security Layer V1 | Hermes (Sprint 4 P5.6) | Security layer | ✅ Security layer code exists | ✅ Backend running with security layer | MCP not in P5.6 scope | Security layer code | P2.1 dependency | P2.1 dependency | DONE |
| S4.7 | Sprint 4 Phase P6 | docs/sprints/sprints/sprint_04_p6_agent_runtime.md | Agent Runtime V1 | Hermes (Sprint 4 P6) | Agent runtime | ✅ Agent runtime code exists; CRM search integration stubs | ✅ Backend running with agent runtime stubs | MCP not in P6 scope | Agent runtime code; CRM search integration stubs | P2.1 dependency | P2.1 dependency | IN_PROGRESS (stubs) |
| S5 | Sprint 5 — Deal Lifecycle & Compliance Platform | docs/sprints/sprint_05.md | Deal lifecycle & compliance platform with full governance | Hermes (Sprint 5) | Full deal lifecycle + compliance | ✅ Deal workflow (10-stage); ComplianceService evaluate; DocumentPackageService calculate_completeness; RiskAssessmentService evaluate; 5 MCP tools; Regulation sync; Deal copilot | ✅ Backend :8090 running; deal workflow operational; compliance service partial (needs DB session); 5 MCP tools (file-backed) | MCP: 5 deal governance tools operational (check_deal_completeness; validate_document_package; get_regulation; check_deal_status; check_deal_risks); backlog.json only; no DB automation_tasks | Deal workflow (10-stage lifecycle); ComplianceService evaluate; DocumentPackageService; RiskAssessmentService; 5 MCP tools; Regulation sync; Deal copilot | ComplianceService needs session; automation_tasks table NOT present; backlog.json only; periodic scheduler not hooked | IN_PROGRESS (file-backed, DB gaps) |
| S6A | Sprint 6A — Regulatory Intelligence | docs/sprints/sprint_06a_regulatory_intelligence.md | Regulatory Intelligence adapters (Rosreestr/FNS/CBR) | Hermes (Sprint 6A) | Regulatory adapters | Code proposal exists; not yet implemented | Not yet running | MCP not in S6A scope | Regulatory intelligence proposal | None (not started) | NOT_STARTED |
| S6B | Sprint 6B — Deal Operations | docs/sprints/sprint_06b_deal_operations.md | Deal Operations: playbooks, SLA, timeline, stakeholders, document validation, deal health | Hermes (Sprint 6B) | Deal operations | Code exists in S4/P5.5; not fully integrated | Backend running with deal governance partial | MCP deal_tools partial | Deal operations code; SLA service | S5 completion; ComplianceService.session | DEPENDS ON S5 |
| S7A | Sprint 7A — Analytics | docs/sprints/sprint_07a_analytics_decision_intelligence.md | Business metrics, funnel, team performance, portfolio, predictions | Hermes (Sprint 7A) | Analytics | Not yet started | Not yet running | MCP not in S7A scope | Analytics proposal | S5+S6B completion | NOT_STARTED |
| S7B | Sprint 7B — Executive Dashboard | docs/sprints/sprint_07b_executive_dashboard.md | Executive dashboard; KPI; war rooms; exec AI copilot; Telegram assistant | Hermes (Sprint 7B) | Executive dashboard | Not yet started | Not yet running | MCP not in S7B scope | Dashboard proposal | S5+S6B completion | NOT_STARTED |
| S8 | Sprint 8 — Autonomous Operations | docs/sprints/sprint_08_autonomous_operations.md | Task orchestrator, assignment, escalation, deal recovery, executive actions | Hermes (Sprint 8) | Autonomous operations | Not yet started | Not yet running | MCP not in S8 scope | Autonomous operations proposal | S5+S6B+S7 completion | NOT_STARTED |
| S8.5-S8.8 | Sprint 8.5-8.8 — Production Hardening | docs/sprints/sprints/sprint_08_6_architecture_hardening.md | Architecture review, real event emission, partitioning, CHECK constraints, FK fixes, Agent budgets, 25 adversarial tests | Hermes (Sprint 8.5-8.8) | Production hardening | Architecture hardening complete; no adversarial tests run | Backend running; architecture validated | MCP not in S8.5-8.8 scope | Architecture hardening report; ADR validation | S7 completion | 25 adversarial tests NOT run; FK fixes pending | IN_PROGRESS (architecture validated, tests pending) |
| S8.5-S8.8 | Sprint 8.5-8.8 — Production Hardening | docs/sprints/sprints/sprint_08_autonomous_operations.md | Agent budgets, 25 adversarial tests, operational metrics | Hermes (Sprint 8.5-8.8) | Agent budgets + adversarial tests | Architecture validated; no tests run | Backend running; metrics collected | MCP not in scope | Architecture report; metrics | S7 completion | 25 adversarial tests NOT run; agent budgets not configured | IN_PROGRESS |
| S9 | Product Pilot | rollout-plan.md | Product Pilot STG-01 through STG-05 + Product Pilot 01 | Hermes (Product Pilot) | Product pilot 01 complete | ✅ STG-01 CLOSED/GO, STG-02 ACTIVE, STG-03 COMPLETED (24h observation), STG-04 NOT_STARTED, STG-05 CLOSED (Product Pilot 01) | ✅ Backend running; Product Pilot 01 workflow verified; MCP tools operational for Document→Deal→Checkpoint→Automation→execution→user-visible | MCP: get_product_pilot_status operational; product pilot 01 workflow documented and verified | Rollout plan; product pilot 01 workflow | STG-09 NO-GO (gate G8 CLOSED); G8 blockers B1-B6 addressed | IN_PROGRESS (pilot complete, gate G8 closed) |
| UI-1 | Sprint UI-1 — Platform Configuration | docs/sprints/sprint_ui_1_operations_console.md | PlatformSettings, DomainConfigService, 180 URL routes, NGINX config, RBAC matrix | Hermes (Sprint UI-1) | Platform configuration | ✅ PlatformSettings; DomainConfigService; RBAC matrix; URL map | ✅ Frontend :3000 running; backend :8090; NGINX config | MCP not in UI-1 scope | Platform config; RBAC matrix; URL map | None (infrastructure) | DONE (validated by infrastructure freeze) | DONE |
| UI-2 | Sprint UI-2 — Operations Console | docs/sprints/sprint_ui_2_crm_workspace.md | Next.js 15 frontend: CRM, Deal Workspace, Documents, AI Copilot, Admin Console | Hermes (Sprint UI-2) | Operations console | ✅ Frontend production build at :3000; CRM; Deal Workspace; Documents; AI Copilot; Admin | ✅ Frontend :3000 running; backend :8090; all pages operational | MCP: some tools reference backend/API; limited integration | Frontend build; CRM; Deal Workspace; Documents; AI Copilot; Admin | UI-1 completion; backend running | DONE (Sprint UI-2 finalized per roadmap) | DONE |

---

## AUTHORITATIVE SOURCES

1. `docs/sprints/sprint_*.md` — Sprint goals, task breakdowns, acceptance criteria (primary)
2. `config/implementation_matrix.yaml` — Implementation status per capability (secondary, evidence-based)
3. `docs/roadmap/mvp.md` — High-level MVP to Production roadmap (tertiary, high-level only)
4. `docs/adr/*.md` — Architectural decisions affecting implementation (tertiary)
5. `docs/project_status.md` — Current runtime/project status snapshot (secondary)
6. `rollout-plan.md` — Product pilot gates and STG status (tertiary)

---

## PREVIOUSLY ASSIGNED HERMES WORK

| Task | When/Where Defined | Expected Result | Code Evidence | Test Evidence | Documentation Evidence | Current Status |
|------|-------------------|----------------|---------------|---------------|----------------------|----------------|
| Sprint 1 tasks | docs/sprints/sprint_01.md | Infrastructure foundation complete | 19 of 20 acceptance criteria met; exceptions/logging/DI pending | Unit tests exist for config/models; integration tests missing | Sprint 1 doc complete | IN_PROGRESS (infrastructure complete, tooling gaps) |
| Sprint 1.5 AI foundation | docs/sprints/sprint_01_5.md | AI module + knowledge agent | AI foundation code; knowledge_runtime proposal | Knowledge agent not wired | Sprint 1.5 doc complete | IN_PROGRESS |
| Sprint 2+ service layer | docs/sprints/sprint_02_5_api_gap_closure.md | Service layer + API gaps closed | CRM service; deal lifecycle; compliance foundation | Unit tests exist; e2e limited | Sprint 2.5 doc complete | IN_PROGRESS (partial) |
| Sprint 3 Telegram bot | docs/sprints/sprint_03.md | Telegram bot + 5 handlers | Bot polling operational; 3 of 5 handlers wired | Handler tests limited | Sprint 3 doc complete | IN_PROGRESS |
| Sprint 3A knowledge foundation | docs/sprints/sprint_3a_knowledge_foundation.md | Knowledge graph + embeddings | Knowledge foundation code; embedding setup | Not yet configured | Sprint 3A doc complete | IN_PROGRESS |
| Sprint 4 critical fixes | docs/sprints/sprint_04_0_critical_fixes.md | 5 critical fixes applied | All 5 fixes applied; lock/Postgres advisory/row-level SELECT chosen | All 5 verified | Sprint 4.0 doc complete | DONE |
| Sprint 4 runtime | docs/sprints/sprint_04.md | Knowledge agent runtime | APScheduler; 3 consumers; event emission | G4/G5: scheduler not hooked | Sprint 4 doc complete | IN_PROGRESS (G4/G5 gap) |
| Sprint 5 deal lifecycle | docs/sprints/sprint_05.md | Deal lifecycle + compliance platform | 10-stage workflow; 5 MCP tools (file-backed); ComplianceService partial | Backlog.json only; no DB automation_tasks | Sprint 5 doc complete | IN_PROGRESS (file-backed, DB gaps) |
| Product Pilot 01 | rollout-plan.md | Product pilot 01 complete | Document→Deal→Checkpoint→Automation→execution→user-verified | End-to-end workflow verified | Rollout plan; product pilot doc | COMPLETED (STG-05 CLOSED) |

---

## IMPLEMENTED vs VERIFIED DISTINCTION

| Stage | Implemented | Verified | Status |
|-----|-------------|----------|--------|
| S4.0 Critical Fixes | YES | YES | DONE |
| S4.2 Context Builder | YES | YES | DONE |
| S5 Deal Lifecycle | YES | PARTIAL (file-backed only, DB gaps) | IN_PROGRESS |
| S5 MCP tools | YES | PARTIAL (file-backed; no DB automation_tasks) | IN_PROGRESS |
| S8.5-8.8 Production Hardening | YES (architecture) | NO (25 adversarial tests NOT run) | IN_PROGRESS |
| S8 Autonomous Operations | NO | NO | NOT_STARTED |
| S6A Regulatory Intelligence | NO | NO | NOT_STARTED |
| S7A Analytics | NO | NO | NOT_STARTED |
| S7B Executive Dashboard | NO | NO | NOT_STARTED |

---

## CURRENT MCP CONTEXT

### MCP tools currently operational:
- `get_project_identity` — from config/project_identity.yaml + ADR registry + architecture docs ✅
- `get_project_context` — ADRs (docs/adr/) + architecture docs + source code + DB inspection + rollout-plan ✅
- `get_architecture_context` — ADRs (docs/adr/), architecture-freeze-v2.md, ADR-043, ADR-054 ✅
- `get_adr_context` — docs/adr/ files — text preserved in authoritative locations ✅
- `get_implementation_status` — config/implementation_matrix.yaml populated from actual evidence ✅
- `get_runtime_status` — Dynamically queried: alembic heads; DB counts; notification flags from config ✅
- `get_product_pilot_status` — rollout-plan.md — authoritative source for STG gates ✅
- `get_evidence` — Context Contract v1 Section 5 — evidence model specification ✅
- `search_project_context` — Indexed across LEVELS 1-4 canonical sources ✅
- `create_task` — writes to docs/backlog.json (file-backed); NOT DB automation_tasks table ✅
- `list_tasks` — lists backlog tasks, optionally filtered ✅
- `update_task` — updates task status ✅
- `update_project_status` — moves item from ## Pending to ## <to_section> ✅
- `check_deal_completeness` — checks deal compliance completeness and returns score (0-100) ✅
- `validate_document_package` — validates which required documents are missing for a deal type ✅
- `get_regulation` — searches regulations by query, filtered by minimum trust level ✅
- `check_deal_status` — checks overall deal status including compliance score and risk assessment ✅
- `check_deal_risks` — assesses deal risks: ownership, minor owners, mortgage, restrictions ✅
- `get_regulation_updates` — gets recent regulation updates from Росреестр, ФНС, Минфин, etc. ✅
- `get_next_actions` — gets recommended next actions for a deal based on compliance gaps and risks ✅

### MCP tools with limitations:
- `create_task` — writes to docs/backlog.json (file-backed); NOT DB automation_tasks table ⚠️
- `deal_tools` — ComplianceService.__init__() missing 1 required positional argument: 'session' ⚠️
- Automation consumers — 3 registered; hardcoded system-user recipient; org only in payload JSONB; no configurable delivery; flags ALL OFF per authorization ⚠️
- Automation tasks — no persistent table at runtime; MCP create_task → backlog.json only ⚠️
- Task API — no HTTP API routes verified at HTTP level ⚠️
- Claim — not implemented in code or MCP ⚠️

### MCP context tools:
- `get_product_pilot_status` — returns STG gates and Product Pilot status from rollout-plan.md ✅
- `get_runtime_status` — dynamically queried runtime state ✅
- `get_implementation_status` — implementation matrix from actual evidence ✅

---

## MISSING / STALE MCP CONTEXT

| Missing Information | Source | Reason |
|---------------------|--------|--------|
| Development phase progression details | MCP doesn't expose sprint-level progression | Sprint docs not indexed by MCP |
| Implementation matrix status per capability | Partially available via `get_implementation_status` | Matrix exists but not fully exposed as MCP tool |
| Previously assigned Hermes task status | Not indexed by MCP | Hermes tasks in sprint docs, not MCP |
| G4/G5 scheduler gap details | Known from implementation_matrix.yaml | Not exposed as MCP context |
| Task API HTTP routes | Not verified | No HTTP API testing in current MCP scope |
| Claim mechanism | Not implemented | ADR-043 defines; not in code/MCP |
| 25 adversarial tests results | Not run | S8.5-8.8 pending |
| Agent budgets configuration | Not configured | S8.5-8.8 pending |

---

## CANONICAL DEVELOPMENT STATE

```
INFRASTRUCTURE:
  BACKEND: GO
  MCP: GO
  Infrastructure freeze: CLOSED

CURRENT PRODUCT PHASE:
  Sprint 5 — Deal Lifecycle & Compliance Platform (active)
  Sprint 4.0 Critical Fixes: DONE
  Sprint 4.1-P2.1: READY
  Sprint 4.2-P2.2: IN_PROGRESS
  Sprint 4.3-P3: DONE
  Sprint 4.3-P4: DONE
  Sprint 4.5-P5.5: IN_PROGRESS (file-backed)
  Sprint 4.6-P5.6: DONE
  Sprint 4.7-P6: IN_PROGRESS (stubs)
  Sprint 1.5 — AI Foundation: IN_PROGRESS
  Sprint UI-1 — Platform Configuration: DONE
  Sprint UI-2 — Operations Console: DONE
  Product Pilot 01: COMPLETED (STG-05 CLOSED)

ACTIVE PHASE:
  Sprint 5 — Deal Lifecycle & Compliance Platform

COMPLETED IMPLEMENTATION:
  - Sprint 1 infrastructure ✅
  - Sprint 4.0 critical fixes ✅
  - Sprint 4.1-P2.1 AI foundation ✅
  - Sprint 4.3-P3 context builder ✅
  - Sprint 4.3-P4 memory layer ✅
  - Sprint 4.4-P5.6 security layer ✅
  - Sprint 4.7-P6 agent runtime stubs ✅
  - Sprint UI-1 platform config ✅
  - Sprint UI-2 operations console ✅
  - Product Pilot 01 workflow ✅
  - MCP import contract ✅
  - MCP project_tools ✅
  - Backend.main import contract ✅

IMPLEMENTED BUT NOT VERIFIED:
  - S5 deal workflow with DB automation_tasks ⚠️
  - ComplianceService with session argument ⚠️
  - 3 of 6 automation consumers fully wired ⚠️
  - G4/G5 periodic scheduler not hooked ⚠️
  - Task API HTTP routes ⚠️
  - Claim mechanism ⚠️
  - 25 adversarial tests ⚠️
  - Agent budgets configuration ⚠️

BLOCKED:
  - G4/G5: periodic scheduler not hooked (Sprint 4 runtime)
  - ComplianceService.session dependency (Sprint 5 deal_tools)
  - automation_tasks table NOT present at runtime (only file-backed backlog.json)

NOT STARTED:
  - S6A Regulatory Intelligence
  - S7A Analytics
  - S7B Executive Dashboard
  - S8 Autonomous Operations

KNOWN GAPS:
  1. deal_tools / ComplianceService.init() currently requires a session argument
  2. fastmcp package availability depends on the execution environment
  3. stale root compliance/ directory remains and is NOT part of the active backend
  4. G4/G5: periodic scheduler not hooked for automated progression
  5. automation_tasks table NOT present at runtime (only file-backed backlog.json)
  6. Task API HTTP routes not verified at HTTP level
  7. Claim mechanism not implemented
  8. 25 adversarial tests NOT run
  9. Agent budgets not configured

NEXT CANDIDATE TASKS (ordered):
  1. G4/G5: Hook periodic scheduler for automated deal progression (Sprint 4 runtime)
  2. Resolve ComplianceService.session dependency (Sprint 5 deal_tools)
  3. Implement claim mechanism per ADR-043 §2.3 (Sprint 8+)
  4. Configure agent budgets (Sprint 8.5-8.8)
  5. Run 25 adversarial tests (Sprint 8.5-8.8)
  6. Implement Task API HTTP routes (Sprint 8+)
  7. S6A: Implement regulatory intelligence adapters
  9. S7A: Implement analytics dashboard
  10. S7B: Implement executive dashboard

AUTHORITATIVE SOURCES:
  - docs/sprints/sprint_*.md — Sprint goals and task breakdowns (primary)
  - config/implementation_matrix.yaml — Implementation status per capability (secondary, evidence-based)
  - docs/roadmap/mvp.md — High-level MVP to Production roadmap (tertiary)
  - docs/adr/*.md — Architectural decisions (tertiary)
  - docs/project_status.md — Current runtime/project status snapshot (secondary)
  - rollout-plan.md — Product pilot gates and STG status (tertiary)

---

## Current MCP Reconciliation — 2026-10-12

> This section is dated and supersedes ALL tool-list / blocker claims above it in
> this file **for the MCP memory surface only**. Historical sections are preserved
> deliberately; where they conflict with this section, treat them as historical,
> not as the current contract. This is a documentation reconciliation — no code,
> tests, runner, config, DB, or runtime was changed to produce it.

### 1. Actual registered tool inventory (verified from code)

Source of truth: `mcp/server/main.py` (`@mcp.tool`-decorated top-level functions,
extracted via AST). Cross-checked against `tests/mcp/test_tool_inventory.py`
(`EXPECTED` has 26 entries; `test_inventory_is_non_trivial` asserts 26).

**Registered tools: 26** — exact list:

```
 1. search_project
 2. project_vision
 3. project_architecture
 4. project_entities
 5. project_roadmap
 6. project_status
 7. development_rules
 8. all_skills
 9. project_context
10. domain_context
11. create_task
12. list_tasks
13. update_task
14. update_project_status
15. check_deal_completeness
16. validate_document_package
17. get_regulation
18. check_deal_status
19. check_deal_risks
20. get_regulation_updates
21. get_next_actions
22. get_current_phase
23. get_completed_work
24. get_remaining_tasks
25. get_blocked_work
26. get_next_task
```

### 2. Stale tool claims above (historical, NOT current)

Sections `CURRENT MCP CONTEXT` / `MCP context tools` and
`test/final-mcp-reconciliation.md` describe a **24-tool** surface and list tools
that are **NOT registered** in current code. Verified absent:

`get_project_identity`, `get_project_context`, `get_architecture_context`,
`get_adr_context`, `get_implementation_status`, `get_runtime_status`,
`get_product_pilot_status`, `get_evidence`, `search_project_context`.

These names must NOT be treated as part of the current MCP contract. The
current context surface is provided by `project_*`, `development_rules`,
`all_skills`, `project_context`, `domain_context` (see §1).

### 3. `ComplianceService.session` blocker — resolved within implementation limits

The earlier `BLOCKED` entry "ComplianceService.__init__() missing 1 required
positional argument: 'session'" is **no longer accurate for the current
`deal_tools.py`**. Confirmed in `mcp/server/tools/deal_tools.py:36-50`:
`_run_with_compliance()` opens a fresh `AsyncSession` per call via
`async_session_factory()` and instantiates `ComplianceService(session)` inside
that short-lived session — no session is created at import time.

**Scope of this claim:** this resolves the *session-argument* blocker for the
enumerated `deal_*` tools only. It is NOT evidence of full runtime availability
of the business API; HTTP-level availability, auth/authz, and live-DB behaviour
are out of scope here and remain unverified.

### 4. `project_context` — additive `reachability` + `test_evidence`

`project_context` (`mcp/server/tools/project_tools.py`) retains its prior keys
(`vision`, `architecture`, `entities`, `roadmap`, `status`, `rules`, `skills`)
and **additively** exposes two independent signals: `reachability`
(`mcp/server/reachability.py`) and `test_evidence` (`mcp/server/test_evidence.py`).
No `@mcp.tool` was added. Full contract, provenance rules and limitations:
`docs/architecture/mcp-project-memory-evidence.md`.

### 5. `reachability` = static registration analysis, NOT runtime

`reachability` reports whether STATIC source evidence links a route module to the
registration chain (`backend/api/router.py` → `backend/main.py`). `REACHABLE`
means the static registration chain includes the router; it does NOT assert the
endpoint answers at runtime. States: `REACHABLE` / `UNREACHABLE` / `UNKNOWN`
(ambiguous/dynamic → `UNKNOWN`).

### 6. `test_evidence` = local execution evidence with provenance

`test_evidence` is a LOCAL execution signal produced by `scripts/run_mcp_tests.sh`
(scope `tests/mcp/`) writing `.hermes/test-results/junit.xml` + `junit.meta.json`.
It is accepted (non-`UNKNOWN`) only when report + sidecar agree on report
fingerprint, source fingerprint, timestamp, exit code, scope and completeness.
**Fingerprint limitation:** it covers `mcp/server/**/*.py` only — changes to
`tests/mcp/**` or `backend/**` do NOT by themselves invalidate the artifact.
This is local evidence, NOT CI attestation, NOT runtime availability, NOT
production-readiness. See `docs/architecture/mcp-project-memory-evidence.md`.

### 7. Remaining unfinished areas (separate from MCP memory; NOT marked resolved)

These are distinct from the MCP memory/context surface and are NOT claimed as
resolved or blocked here (status would require fresh verification):

- **Business API / runtime availability** — HTTP-level verification not performed here.
- **`automation_tasks` persistence** — MCP task tools remain file-backed (`docs/backlog.json`); no DB task table confirmed at runtime.
- **Claim mechanism** — not present in the current MCP tool surface.
- **Periodic scheduler (G4/G5)** — runtime enablement is a separate concern from MCP memory.
- **Production / security gates** — out of scope for the MCP memory surface.

---

## OPEN TEST ISOLATION OBSERVATION — 2026-10-12

Not a resolution; a recorded observation for follow-up.

- `tests/mcp/test_deal_tools_behavior.py`, when run in some mixed orderings
  together with `tests/mcp/test_deal_tools_import.py` and
  `tests/mcp/test_p0b4_deal_params.py`, previously showed 12 failures, while the
  isolated run of `test_deal_tools_behavior.py` and the full `tests/mcp/` suite
  were green.
- **The cause is NOT proven.** This task neither reproduced nor fixed it, and the
  green full-suite run is NOT taken as proof that the tests are order-independent.
- **Recommended separate scope:** a follow-up task to reproduce and diagnose
  cross-test session/DB state leakage between these deal-tools test modules
  (test isolation), without touching production code.
