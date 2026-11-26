# C00 — Package C Mandated Requirements (Binding Input)

**Package:** P0.6-C — Database Architecture (pkg-database-002)  
**Artifact:** C00  
**Phase:** P0.6-C  
**Status:** AUTHORIZED — DESIGN NOT STARTED  
**Owner Decision:** P0.6-B Domain Architecture — APPROVED, 2026-11-22  
**Mode:** Architecture design only — no implementation, no migrations, no database changes

---

## 1. Purpose

This documents the binding constraints the owner placed on Package C when approving Package B on 2026-11-22. It is the first input any Package C author must read. It creates no design; it only records authority.

---

## 2. Owner-Mandated Requirements (exact wording)

**F-MED-B01 — Extracted Data Storage:** Package C must evaluate and design hybrid persistence: strongly typed relational columns for canonical identifiers and critical business values; validated JSONB for variable, unstructured OCR extraction data.

**F-MED-B02 — Transactional Outbox:** Package C must use the centralized outbox architecture as the preferred target: centralized `outbox_events` storage; partitioning strategy based on workload, tenant isolation and retention requirements; reliable transactional event publication.

**F-LOW-B02 — Soft Deletion:** Package C must implement appropriate partial unique indexes for soft-deleted records, using `WHERE deleted_at IS NULL` where applicable.

The exact database implementation and partitioning design remain within Package C architecture scope.

---

## 3. Package B Inputs Consumed by Package C

| Input | Artifact | What Package C takes |
|-------|----------|----------------------|
| Core domain model | B03 | Six distinct core concepts; entity relationships |
| Aggregate catalog | B04 | 27 aggregate roots, ownership boundaries, identity-only cross-aggregate references |
| Business invariants | B05 | 71 invariants as constraint requirements |
| Lifecycle state machines | B06 | 9 lifecycles → state columns, transition validity |
| Domain event catalog | B07 | ~100 events, payload schema, outbox requirement |
| Inter-domain contracts | B08 | 20 contracts, consistency models |
| Tenancy & ownership | B09 | Tenant ownership rule for all 27 record types; isolation requirements |
| Domain security model | B11 | Access boundaries → RLS / authorization expectations |
| Russian domain rules | B12 | cadastral_number, inn, kpp, ogrn, tax_regime_type fields |
| Dependency map | B13 | Implementation ordering |
| RP traceability | B14 | Principle mapping per table |

B15 (Package C Handoff) and B16 (ADR register) are also binding context.

---

## 4. Legal Gates (Open)

L-001 through L-007 remain **unresolved** specialist legal validation requirements. Legal validation is mandatory before implementation of regulatory domains **D10 and D16** only, and does not block unrelated architecture work. Package C must design these domains as schema placeholders without asserting unvalidated legal semantics.

Tracked as block-007.

---

## 5. Authorization Boundary

Authorized by Owner Decision P0.6-B: **Package C Database Architecture design only.**

NOT authorized: database implementation, migrations, destructive operations, production changes, git commits or pushes, database connections, alembic execution.

Package C output requires **independent review** and **separate owner approval** before it acquires baseline status.

---

## 6. Exit Criterion

Package C is complete only when its deliverables are published, its evidence manifest hashes verified, its Project Memory records synchronized and read-after-write verified, and the package holds status `READY_FOR_INDEPENDENT_REVIEW`.
