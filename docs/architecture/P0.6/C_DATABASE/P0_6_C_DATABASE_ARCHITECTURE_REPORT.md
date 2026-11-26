# REALTOROS — P0.6-C DATABASE ARCHITECTURE REPORT
## Greenfield Physical Database Blueprint for PostgreSQL 17

**Role:** Hermes — Chief Architect / Database Architecture Lead  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**Package:** `pkg-database-002` (Database Architecture)  
**Phase:** P0.6-C  
**Task ID:** `p0-6-c`  
**Current Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Status:** **READY FOR INDEPENDENT REVIEW**  
**Date:** 2026-11-22

---

## 1. Executive Summary

In accordance with owner authorization for phase **P0.6-C Database Architecture Design**, this report presents the complete physical database architecture for REALTOROS.

Operating under the owner-approved **Clean Target-State Strategy (ADR-P0.6-A-004 & ADR-P0.6-B-002)**, the legacy Alembic migration chain (migrations 001–068) has been superseded. Package C designs a clean, unified, enterprise-grade PostgreSQL 17 relational persistence model matching the approved Domain Architecture (`pkg-domain-001`, artifacts B01–B17).

All deliverables have been published under `docs/architecture/P0.6/C_DATABASE/`. No migrations have been executed, no database tables altered, and no git commits performed. The package is delivered strictly as an authoritative architectural blueprint ready for independent review.

---

## 2. Fulfillment of Owner-Mandated Requirements

| Mandate ID | Description | Architectural Solution | Deliverable Reference |
|------------|-------------|------------------------|-----------------------|
| **F-MED-B01** | Hybrid Extracted Data Persistence | Three-Tier Hybrid Architecture: strongly typed relational columns for canonical identifiers (`cadastral_number`, `transaction_price`, `seller_inn`, `buyer_inn`, `contract_date`), validated JSONB dictionary for variable document structures, and granular child table for word-level OCR bounding boxes. | [C07](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C07_EXTRACTED_DATA_HYBRID_STORAGE.md), [ADR-P0.6-C-004](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C13_DATABASE_DECISIONS.md#adr-p06-c-004-hybrid-extracted-data-persistence-typed-relational--validated-jsonb) |
| **F-MED-B02** | Centralized Transactional Outbox | Single centralized `outbox.outbox_events` table range-partitioned monthly by `occurred_at`. State changes and domain events committed in the same ACID transaction. Asynchronous workers poll via `FOR UPDATE SKIP LOCKED`. Dead-letter table for poisoned messages. | [C08](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C08_TRANSACTIONAL_OUTBOX_ARCHITECTURE.md), [ADR-P0.6-C-005](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C13_DATABASE_DECISIONS.md#adr-p06-c-005-centralized-partitioned-transactional-outbox-for-domain-event-reliability) |
| **F-LOW-B02** | Soft Deletion Indexing | All domain uniqueness constraints across the 25 soft-deletable aggregates implemented as PostgreSQL partial unique indexes filtering `WHERE deleted_at IS NULL`. Prevents unique conflicts upon re-creating archived assets. | [C06](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C06_INDEX_AND_CONSTRAINT_STRATEGY.md), [ADR-P0.6-C-006](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C13_DATABASE_DECISIONS.md#adr-p06-c-006-partial-unique-index-strategy-for-soft-deleted-records) |
| **F-MED-01** | Personal Tenants for Solo Realtors | First-class **Personal Tenants** (`tenant_type = 'INDEPENDENT_REALTOR'`) provisioned for solo professionals. Eliminates nullable `tenant_id` columns across the entire database. 100% uniform Row-Level Security (RLS) policies. | [C04](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C04_TENANCY_AND_RLS_ARCHITECTURE.md), [ADR-P0.6-C-002](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C13_DATABASE_DECISIONS.md#adr-p06-c-002-single-schema-multi-tenancy-with-row-level-security--personal-tenants) |
| **block-007** | Russian Legal Gates (L-001–L-007) | Neutral schema design for regulatory domains D10 and D16. Fields stored neutrally with `is_advisory = true`. Contested legal semantics deferred until specialist legal validation is completed. | [C14](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C14_OPEN_QUESTIONS_AND_RISKS.md), [ADR-P0.6-C-008](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C13_DATABASE_DECISIONS.md#adr-p06-c-008-legal-validation-isolation-gates-l-001l-007-schema-deferrals) |

---

## 3. Package C Deliverables Catalog

The Package C deliverable suite consists of 18 dedicated architectural specifications, 6 editable Mermaid diagrams, and this root report:

1. [C00 — Package C Mandated Requirements (Binding Input)](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C00_PACKAGE_C_MANDATED_REQUIREMENTS.md)
2. [C01 — Database Architecture Overview](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C01_DATABASE_ARCHITECTURE_OVERVIEW.md)
3. [C02 — Schema and Namespace Strategy](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C02_SCHEMA_AND_NAMESPACE_STRATEGY.md)
4. [C03 — Aggregate Persistence Mapping (All 27 Aggregates)](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C03_AGGREGATE_PERSISTENCE_MAPPING.md)
5. [C04 — Tenancy and Row-Level Security (RLS) Architecture](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C04_TENANCY_AND_RLS_ARCHITECTURE.md)
6. [C05 — Relationships and Referential Integrity Architecture](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C05_RELATIONSHIPS_AND_INTEGRITY.md)
7. [C06 — Index and Constraint Strategy](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C06_INDEX_AND_CONSTRAINT_STRATEGY.md)
8. [C07 — Extracted Data Hybrid Storage Architecture](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C07_EXTRACTED_DATA_HYBRID_STORAGE.md)
9. [C08 — Transactional Outbox Architecture](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C08_TRANSACTIONAL_OUTBOX_ARCHITECTURE.md)
10. [C09 — Audit and Compliance Persistence Architecture](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C09_AUDIT_AND_COMPLIANCE_PERSISTENCE.md)
11. [C10 — Bootstrap and Initialization Architecture](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md)
12. [C11 — Database Security Model](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C11_DATABASE_SECURITY_MODEL.md)
13. [C12 — Verification and Test Strategy](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C12_VERIFICATION_AND_TEST_STRATEGY.md)
14. [C13 — Database Architecture Decisions (ADR Register)](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C13_DATABASE_DECISIONS.md)
15. [C14 — Open Questions and Technical Risks](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C14_OPEN_QUESTIONS_AND_RISKS.md)
16. [C15 — Package D Handoff (Backend Architecture Specification)](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C15_PACKAGE_D_HANDOFF.md)
17. [C16 — RP Principles Traceability Matrix](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C16_RP_TRACEABILITY_MATRIX.md)
18. [C17 — Database Architecture Diagrams (Mermaid)](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C17_DATABASE_ARCHITECTURE_DIAGRAMS.md)
19. [EVIDENCE_MANIFEST.md](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/EVIDENCE_MANIFEST.md)

---

## 4. Key Architectural Decisions Summary (ADR-P0.6-C-001 through 008)

All decisions hold status **PROPOSED** pending independent review and owner decision:
- **ADR-P0.6-C-001:** PostgreSQL 17 Canonical Engine & Clean Target-State Baseline (supersedes legacy migrations 001–068).
- **ADR-P0.6-C-002:** Single-Schema Multi-Tenancy with Row-Level Security & Personal Tenants for Solo Realtors.
- **ADR-P0.6-C-003:** Table-per-Aggregate Persistence with Identity-Only Cross-Aggregate Foreign Keys.
- **ADR-P0.6-C-004:** Hybrid Extracted Data Persistence (Typed Relational Core + Validated JSONB Payload).
- **ADR-P0.6-C-005:** Centralized Partitioned Transactional Outbox for Domain Event Reliability.
- **ADR-P0.6-C-006:** Partial Unique Index Strategy for Soft-Deleted Records (`WHERE deleted_at IS NULL`).
- **ADR-P0.6-C-007:** Trigger-Enforced Immutable Double-Entry Ledger & Append-Only Audit Trail.
- **ADR-P0.6-C-008:** Legal Validation Isolation Gates (L-001–L-007 Schema Deferrals for Domains D10 & D16).

---

## 5. Next Authorized Step

Package C is complete and published. In accordance with the permanent execution protocol, the next step is **Independent Acceptance Review by Antigravity**, followed by **Owner Architecture Decision**.
