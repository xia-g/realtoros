# P0_5_HERMES_TASK_LIFECYCLE_SPECIFICATION.md

## Section 1 — Executive Summary

This document defines the mandatory Hermes task lifecycle for REALTOROS Project Memory & Execution Governance. The lifecycle is permanent and applies to every future task, not only P0.5.

---

## Section 2 — Scope and Safety Declaration

| Attribute | Value |
|-----------|-------|
| Repository | `/home/xiag/real-estate-os` |
| Branch | `master` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Database writes | None performed |
| Git mutations | None performed |
| Source modifications | None performed |
| MCP write attempts | None performed |

---

## Section 3 — Mandatory Task Lifecycle (12 Steps)

| Step | Phase | Action | Required Evidence |
|------|-------|--------|-------------------|
| 1 | Pre-flight | Identify repository, branch, Git HEAD | `git rev-parse HEAD`, `git branch --show-current` |
| 2 | Pre-flight | Read Chief Architect role + P1–P14 requirements | `HERMES_CHIEF_ARCHITECT_ROLE.md` |
| 3 | Pre-flight | Retrieve Project State | `docs/project_memory/PROJECT_STATE.json` |
| 4 | Pre-flight | Retrieve roadmap and phase status | `docs/project_status.md` |
| 5 | Pre-flight | Retrieve architecture decisions | `docs/project_memory/ARCHITECTURE_DECISIONS.json` |
| 6 | Pre-flight | Retrieve tasks, dependencies, blockers | `docs/project_memory/WORK_ITEMS.json`, `BLOCKERS.json` |
| 7 | Pre-flight | Retrieve verification evidence | `docs/project_memory/VERIFICATION_EVIDENCE.json` |
| 8 | Pre-flight | Determine task position in roadmap | `docs/project_memory/WORK_ITEMS.json` |
| 9 | Pre-flight | Identify task status (completed/partial/blocked/not started) | `WORK_ITEMS.json` status field |
| 10 | Pre-flight | Identify architecture conflicts | `TARGET_ARCHITECTURE.md`, `ARCHITECTURE_DECISIONS.json` |
| 11 | Pre-flight | Identify required owner authorization | D-01 through D-09 status |
| 12 | Pre-flight | Establish task scope and acceptance criteria | Defined criteria with verification methods |

### Execution Phase (Steps 13–18)

| Step | Phase | Action | Required Evidence |
|------|-------|--------|-------------------|
| 13 | Execution | Maintain task status | `WORK_ITEMS.json` |
| 14 | Execution | Track implementation progress | Progress updates |
| 15 | Execution | Record architectural decisions | `ARCHITECTURE_DECISIONS.json` |
| 16 | Execution | Record blockers | `BLOCKERS.json` |
| 17 | Execution | Track dependencies | `WORK_ITEMS.json` dependencies |
| 18 | Execution | Preserve verification evidence | `VERIFICATION_EVIDENCE.json` |

### Completion Phase (Steps 19–30)

| Step | Phase | Action | Required Evidence |
|------|-------|--------|-------------------|
| 19 | Completion | Update task status | `WORK_ITEMS.json` |
| 20 | Completion | Record implementation results | File diffs, SHA-256 hashes |
| 21 | Completion | Record verification results | Exit codes, test counts |
| 22 | Completion | Register evidence references | `VERIFICATION_EVIDENCE.json` |
| 23 | Completion | Record modified files | `git diff --name-status` |
| 24 | Completion | Record Git state | `git status --porcelain=v1 -uall` |
| 25 | Completion | Record unresolved issues | `WORK_ITEMS.json` unresolved_issues |
| 26 | Completion | Update dependent tasks | `WORK_ITEMS.json` dependencies |
| 27 | Completion | Update overall project progress | `PROJECT_STATE.json` |
| 28 | Completion | Recalculate production readiness | `PRODUCTION_READINESS.json` |
| 29 | Completion | Identify next recommended task | `WORK_ITEMS.json` |
| 30 | Completion | Persist all updates to Project Memory | All `docs/project_memory/` files |

---

## Section 4 — STOP Conditions

| Condition | Required Action |
|-----------|-----------------|
| Project State Recovery cannot be completed | STOP, report missing `docs/project_memory/` files |
| Critical project state missing or contradictory | STOP, report inconsistency |
| Task conflicts with approved architecture | STOP, report `TARGET_ARCHITECTURE.md` reference |
| Destructive operation without owner authorization | STOP, request owner authorization |
| Git state differs from expected baseline | STOP, report HEAD/branch/status |

---

## Section 5 — Reporting Formats

### PROJECT STATE RECOVERY Report (Before Every Task)

```
PROJECT STATE RECOVERY
- Project: realtoros
- Repository: /home/xiag/real-estate-os
- Branch: master
- Git HEAD: <sha1>
- Current phase: <phase>
- Overall status: <status>
- Latest accepted baseline: <baseline>
- Current architecture status: <status>
- Completed work: <list>
- Active work: <list>
- Outstanding work: <list>
- Critical blockers: <list>
- Relevant approved decisions: <list>
- Production readiness: <status>
- Requested task position: <position>
- Required owner authorization: <yes/no>
- MCP status: <available/unavailable>
- Recovery source: <MCP / repository snapshot>
- Next recommended action: <action>
```

### TASK COMPLETION & PROJECT SYNCHRONIZATION Report (After Every Task)

```
TASK COMPLETION & PROJECT SYNCHRONIZATION REPORT
- Task ID: <task_id>
- Task result: <completed/failed/blocked>
- Implementation status: <pending/in_progress/completed/verified>
- Verification status: <not_verified/verified>
- Modified files: <file list>
- Git state: <HEAD, branch, status>
- Evidence registered: <evidence IDs>
- Decisions registered: <decision IDs>
- Blockers added/resolved: <blocker IDs>
- Dependencies updated: <dependency IDs>
- MCP synchronization result: <success/unavailable>
- Repository snapshot result: <created/not_created>
- Current project phase: <phase>
- Overall project status: <status>
- Remaining production requirements: <count>
- Next recommended task: <task_id>
```

---

## Section 6 — Acceptance Rules

| Rule | Description |
|------|-------------|
| Never report VERIFIED without evidence | Requires test results, SHA-256 hashes, acceptance reports |
| Never report ACCEPTED without authority | Requires owner approval |
| No invented progress | All claims backed by evidence |
| No contradiction without STOP | Contradictory state triggers STOP condition |
| Project Memory update required | Task not complete until Project Memory updated |

---

## Section 7 — Version

| Field | Value |
|-------|-------|
| Specification version | 1.0.0 |
| Last updated | 2026-11-21 |
| Evidence references | `P0_1_HERMES_GOVERNANCE_AUDIT.md`, `P0_2_HERMES_SESSION_ENFORCEMENT_DESIGN.md`, `P0_2_MCP_OPERATIONAL_WORKFLOW.md`, `P0_2_GOVERNANCE_ACCEPTANCE_CRITERIA.md`, `real-estate-os/.hermes.md` |
