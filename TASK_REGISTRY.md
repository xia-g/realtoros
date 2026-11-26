# TASK_REGISTRY.md

## Section 1 — Task Status Definitions

| Status | Definition |
|--------|------------|
| PENDING | Task identified but not started |
| IN_PROGRESS | Task actively being worked on |
| COMPLETED | Task finished and verified |
| BLOCKED | Task cannot proceed due to dependency or owner decision |
| CANCELLED | Task cancelled; no longer required |
| DEFERRED | Task postponed to future phase |

## Section 2 — Master Task Registry

| Task ID | Title | Status | Priority | Complexity | Dependencies | Owner Decision Required | Evidence |
|---------|-------|--------|----------|------------|--------------|------------------------|----------|
| R1 | Bootstrap SQL Artifact Creation | PENDING | CRITICAL | MEDIUM | — | No | MASTER_ROADMAP.md Phase 1 |
| R2 | Bootstrap Validation Against Disposable PostgreSQL | PENDING | CRITICAL | MEDIUM | R1 | No | MASTER_ROADMAP.md Phase 1 |
| R3 | DSN Guard Allowlist Update | PENDING | CRITICAL | LOW | R1, R2 | Yes (D-06) | MASTER_ROADMAP.md Phase 2 |
| R4 | Staging DSN Configuration | PENDING | CRITICAL | LOW | R3 | Yes (D-02) | MASTER_ROADMAP.md Phase 2 |
| R5 | Backend Code Alignment with Canonical Schema | PENDING | HIGH | MEDIUM | R1, R2 | No | MASTER_ROADMAP.md Phase 2 |
| R6 | Legacy SLA Checker Removal | PENDING | LOW | LOW | R3, R4 | No | MASTER_ROADMAP.md Phase 3 |
| R7 | Obsolete Migration Archival | PENDING | LOW | LOW | R1, R2 | No | MASTER_ROADMAP.md Phase 3 |
| R8 | Staging Database Initialization | PENDING | CRITICAL | MEDIUM | R3, R4 | Yes (seed data) | MASTER_ROADMAP.md Phase 4 |
| R9 | Application Startup Verification | PENDING | HIGH | LOW | R3, R4, R8 | No | MASTER_ROADMAP.md Phase 4 |
| R10 | Accounting Integrity Tests | PENDING | HIGH | MEDIUM | R8, R9 | No | MASTER_ROADMAP.md Phase 5 |
| R11 | Canary Execution | BLOCKED | HIGH | MEDIUM | R8, R9, R10 | Yes (D-07, D-08) | MASTER_ROADMAP.md Phase 5 |
| R12 | Production Deployment | PENDING | MEDIUM | HIGH | R1-R11 | Yes (production access) | MASTER_ROADMAP.md Phase 6 |

## Section 3 — Task Status Summary

| Status | Count | Task IDs |
|--------|-------|----------|
| PENDING | 10 | R1, R2, R3, R4, R5, R6, R7, R8, R9, R10, R12 |
| IN_PROGRESS | 0 | — |
| COMPLETED | 0 | — |
| BLOCKED | 1 | R11 |
| CANCELLED | 0 | — |
| DEFERRED | 0 | — |

## Section 4 — Owner Decision Tasks

| Task ID | Decision ID | Decision Description | Status |
|---------|-------------|---------------------|--------|
| R3 | D-06 | Approve staging DSN target in DSN guard allowlist | Pending |
| R4 | D-02 | Approve staging DSN configuration | Pending |
| R8 | — | Approve seed data for migration 068 | Pending |
| R11 | D-07 | Approve canary budget | Pending |
| R11 | D-08 | Approve canary execution | Pending |
| R12 | — | Approve production deployment | Pending |

## Section 5 — Version

| Field | Value |
|-------|-------|
| Registry version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | MASTER_ROADMAP.md, P4-05.2C-5F/6A reports |

---

**Confidence: PARTIALLY VERIFIED** — Task registry derived from MASTER_ROADMAP.md and prior phase reports.
