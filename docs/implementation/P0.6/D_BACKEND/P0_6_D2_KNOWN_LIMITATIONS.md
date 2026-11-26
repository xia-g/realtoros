# REALTOROS — P0.6-D2 KNOWN LIMITATIONS & GATED SUBSYSTEMS

**Package:** `pkg-backend-002`  
**Phase:** P0.6-D Backend Architecture Alignment & Implementation  
**Status:** COMPLETE & DOCUMENTED

---

## 1. Intentionally Deferred & Gated Subsystems

The implementation strictly respects all upstream governance constraints, Owner decisions, and unresolved legal requirements:

### 1.1 Unresolved Legal Validation Gates (L-001 through L-007)
- **Legal Requirements:**
  - L-001: 152-FZ Personal Data Protection
  - L-002: 115-FZ Anti-Money Laundering (AML) / Rosfinmonitoring
  - L-003: Rosreestr Electronic Registration Protocols
  - L-004: DKP Contract Standard Templates
  - L-005: Electronic Signature Validity (63-FZ)
  - L-006: Document Retention Periods
  - L-007: Data Localization Compliance
- **Limitation Scope:** Per Owner Decision P0.6-B (recorded in `ev-024` and ADR-P0.6-C-008), this blocks autonomous business execution of regulatory domains **D10 (Russian Tax & Regulatory Support)** and **D16 (Risk Detection & Compliance)** ONLY.
- **Architectural Handling:** Both domains have complete domain models (`TaxRegime`, `ComplianceCheck`, `RiskScore`), but tool execution is enforced as fail-closed via `LegalGateRegistry`. Autonomous execution will only be enabled after explicit specialist legal sign-off is recorded.

### 1.2 Live Database Migrations & DDL Execution
- **Mandate:** The Owner explicitly prohibited running database migrations, DDL execution, Alembic upgrades, or database schema bootstrap during Phase P0.6-D.
- **Architectural Handling:** All persistence, concurrency, and multi-tenancy rules are implemented using domain protocols (`Repository[T]`, `UnitOfWork`) and tested via comprehensive in-memory test doubles (`InMemoryRepository`, `InMemoryUnitOfWork`). Live database bootstrapping will take place in Phase P0.6-E (Database Bootstrap & Migration Execution) upon explicit Owner authorization.

### 1.3 Consumer Deduplication Table (`app.consumer_dedup_log`)
- **Limitation:** In the independent review of Package C, Antigravity confirmed that `app.consumer_dedup_log` was not part of the approved C03/C10 database schema.
- **Architectural Handling:** To avoid introducing unapproved DDL or phantom tables, consumer-side idempotency is implemented strictly behind an abstract protocol (`AbstractConsumerDedupStore`) and in-memory runtime store (`InMemoryConsumerDedupStore`).

### 1.4 Git Commit and Remote Push
- **Mandate:** Antigravity and Hermes are prohibited from executing Git commits, merges, or pushes to remote repositories during governance/review tasks without explicit Owner direction.
- **Architectural Handling:** All newly implemented files remain cleanly in the working tree on branch `master` at HEAD `faabf30fe6fead08088f83ba971ba4d154b3e109`.
