# TRACEABILITY_RULES.md

## Purpose

This document defines the mandatory rules for maintaining traceability between business principles (RP-001 through RP-018) and their implementing modules in the REALTOROS project.

## Rule R-01 — Permanent Principle IDs

Principle IDs RP-001 through RP-018 are permanent. They must never be silently reassigned or reused. If a principle is deprecated, its ID and history must be retained for traceability.

## Rule R-02 — Evidence-Backed Status

Implementation status must not be assigned based solely on code existence. It must be supported by tests and verification evidence:
- **PLANNED**: Principle identified but no implementation started — no evidence required
- **IN_PROGRESS**: Implementation actively being worked on — code exists but incomplete
- **IMPLEMENTED**: Code exists, independent acceptance incomplete — code only
- **PARTIAL**: Some required functionality missing — code + gap analysis
- **VERIFIED**: Implementation and acceptance evidence verified — code + tests + acceptance report
- **BLOCKED**: Dependency or architectural issue prevents completion — blocker documentation
- **DEPRECATED**: Implementation should be removed or replaced — deprecation evidence

## Rule R-03 — Preserve Traceability

All changes must preserve traceability between principles, modules, tests, and acceptance reports. When a module is created, modified, or deleted, the corresponding principle traceability must be updated to reflect the change.

## Rule R-04 — Resolve Conflicts Before Commit

Conflicts between principle statuses must be identified and resolved before commit. If two principles conflict (e.g., one principle's implementation breaks another's invariant), the conflict must be documented and resolved through owner decision.

## Rule R-05 — No Destructive Database Operations Without Authorization

No destructive database operations (DDL/DML) may be performed without explicit owner authorization. This includes migrations, schema changes, and data modifications.

## Rule R-06 — MCP is Read-Only

MCP remains a read-only navigation interface. Principle registry updates occur through repository files (docs/principles/), not MCP writes. MCP provides navigation and retrieval of principle documents via get_project_document() and search_project().

## Rule R-07 — SHA-256 Verification

Every principle file must have a SHA-256 hash computed and recorded. The SHA-256 must be recorded in the REGISTRY.md master index and updated whenever the principle file changes.

## Rule R-08 — Status Changes Require Review

Status changes require Hermes review and owner approval. Hermes reviews the change against architecture, evidence, and target architecture. The owner approves the status change.

## Rule R-09 — VERIFIED Requires Verification

PRINCIPLES with VERIFIED status must have successful relevant verification. VERIFIED cannot be claimed based solely on documentation or code existence. Test exit codes, test counts, and acceptance reports must be recorded.

## Rule R-10 — Deprecated Principles Retain Identity

Deprecated principles must retain their historical identity and traceability. The principle ID must not be reused, and the principle file must remain in the registry with DEPRECATED status.

## Rule R-11 — New Business Capabilities Reference Principles

Every new business capability must reference one or more RP identifiers. New modules must identify the principles they support.

## Rule R-12 — Many-to-Many Mapping

A module may support multiple principles. A principle may span multiple modules. The traceability matrix must reflect this many-to-many relationship in both directions (principle → modules and module → principles).

## Rule R-13 — Repository as Canonical Source

The repository files in docs/principles/ are the canonical source of truth for principle definitions, statuses, and traceability. MCP serves as a read-only navigation interface.

## Rule R-14 — Owner Approval for Principle Meaning Changes

Changes to principle meaning require owner approval. Changing the definition or scope of an existing principle requires owner review and approval.

## Rule R-15 — Evidence References Must Be Real

All evidence references in principle files must point to actual files, reports, or test results that exist in the repository. Do not cite non-existent files or reports.
