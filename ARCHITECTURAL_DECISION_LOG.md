# ARCHITECTURAL_DECISION_LOG.md

## Section 1 — Decision Log Overview

| Decision ID | Title | Status | Relevance | Automation Related | Evidence |
|-------------|-------|--------|-----------|-------------------|----------|
| ADR-001 | Business Events as append-only journal, cancellation via compensating events | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-002 | Runtime Business Facts, caching policy and invalidation | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-003 | Rules Catalog with effective_from/effective_to, Default Rules vs Organization Overrides conflict resolution | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-004 | Explainability Pipeline — Dependency Report → Reasoning Graph → LLM Renderer | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-005 | Multi-organization isolation — organization_id as mandatory boundary | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-006 | Event Versioning, Rule Evaluation Trace, Task Provenance, Eligibility Cache, Rules Catalog Validation | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-010 | Rule Versioning — ComplianceRule → RuleVersion → EffectivePeriod | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-011 | Rule Storage — YAML Defaults + Database Overrides | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-012 | Override Priority — LAW > MANUAL > IMPORT > DEFAULT | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-013 | Ledger Boundary — Input Isolation | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-013 | Requirement Expression AST — ALL/ANY/NOT/FACT Tree | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-014 | Rule Evaluation Trace — structured tree of results | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-014 | Tax Assignment Layer — Separate from Ledger | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-015 | DueRule Model — flexible DSL for due dates | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-015 | Report — Generated Artifact, Not Business Logic | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-016 | RulesResolver Architecture — deterministic merge Default + Override | UNKNOWN | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-020 | Deal Lifecycle Validation Contract — State Machine, Checkpoint Gating, Event Emission | Draft | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-030 | Append-only Event Log vs Full Event Sourcing | Draft | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-042 | Deal Lifecycle State Machine — two-tier canonical states, transition ownership | Accepted | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-043 | Automation Bounded Context — Task State, Scheduling, Idempotency, Escalation | Accepted | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-051 | Entity Resolution Contract — Canonical Identity, Confidence Levels, Merge Policy, Ownership | Accepted | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-052 | Single Edge Writer — KnowledgeEdgeWriter and Event-Driven Edges | Accepted | MEDIUM | YES | `config/adr_registry.yaml` |
| ADR-054 | Organization Membership — canonical user↔org membership | Accepted | MEDIUM | YES | `config/adr_registry.yaml` |

## Section 2 — Accepted Decisions (Implementation-Relevant)

| Decision | Title | Status | Impact | Evidence |
|----------|-------|--------|--------|----------|
| ADR-042 | Deal Lifecycle State Machine | Accepted | Defines deal states, checkpoint gating, event emission | `config/adr_registry.yaml` line 97-101 |
| ADR-043 | Automation Bounded Context | Accepted | Defines task state machine, scheduling, idempotency, escalation | `config/adr_registry.yaml` line 103-107 |
| ADR-051 | Entity Resolution Contract | Accepted | Defines canonical identity, confidence levels, merge policy | `config/adr_registry.yaml` line 109-113 |
| ADR-052 | Single Edge Writer | Accepted | Defines KnowledgeEdgeWriter and event-driven edges | `config/adr_registry.yaml` line 115-119 |
| ADR-054 | Organization Membership | Accepted | Defines canonical user↔org membership | `config/adr_registry.yaml` line 121-125 |

## Section 3 — Draft Decisions (Requires Owner Review)

| Decision | Title | Status | Impact | Evidence |
|----------|-------|--------|--------|----------|
| ADR-020 | Deal Lifecycle Validation Contract | Draft | State machine, checkpoint gating, event emission | `config/adr_registry.yaml` line 85-89 |
| ADR-030 | Append-only Event Log vs Full Event Sourcing | Draft | Event sourcing strategy | `config/adr_registry.yaml` line 91-95 |

## Section 4 — Unknown Decisions (Requires Investigation)

| Decision | Title | Status | Impact | Evidence |
|----------|-------|--------|--------|----------|
| ADR-001 through ADR-016 | Various domain decisions | UNKNOWN | MEDIUM each | `config/adr_registry.yaml` lines 1-84 |

## Section 5 — Architecture Corrections (P4-05.2C Series)

| Decision | Title | Status | Impact | Evidence |
|----------|-------|--------|--------|----------|
| Option B — Canonical schema bootstrap | Abandon migration replay, use SQL-first artifact | Proposed | Eliminates forward reference blocker (027→062) | P4-05.2C-5F, 6A |
| DSN guard expansion | Add staging target to allowlist | Proposed (D-06) | Enables staging database connection | P4-05.2C-3, 4, 5F |
| Migration 069/070 approval | Approve event identity reservation manifest | Proposed (D-03) | Required for canary execution | P4-05.2C-5A, 5B |
| Seed data for migration 068 | Provide companies, org_profiles, mappings | Proposed | Required for tax regime backfill | P4-05.2C-5F |

## Section 6 — Version

| Field | Value |
|-------|-------|
| Log version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | `config/adr_registry.yaml`, P4-05.2C-5F/6A reports |

---

**Confidence: VERIFIED** — All ADR statuses sourced from `config/adr_registry.yaml`; corrections sourced from P4-05.2C phase reports.
