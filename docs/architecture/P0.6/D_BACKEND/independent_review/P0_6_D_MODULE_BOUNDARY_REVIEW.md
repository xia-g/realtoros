# P0.6-D MODULE BOUNDARY REVIEW — Package D (pkg-backend-002)

## 1. Review Header

| Attribute | Value |
|-----------|-------|
| **Review** | Independent Architecture Acceptance Review — P0.6-D1 |
| **Artifact reviewed** | D01 (Modular Monolith Structure), D02 (Domain Module Mapping), D00 (Overview) |
| **Canonical inputs** | Package A (`pkg-product-001`, ADR-P0.6-A-001..008), Package B (`pkg-domain-001`, ADR-P0.6-B-001..008), Package C (`pkg-database-002`, C03 §2–§3) |
| **Review date** | 2026-11-22 |
| **Method** | Static document-against-document comparison (read-only; no runtime verification) |

## 2. Scope

Verify:
- All 20 domains mapped correctly (D02).
- Module boundaries respect Package B bounded contexts (D02 vs B01/B04).
- Four-layer architecture internally consistent (D01).
- Dependency direction enforced (D01 §4, diagram-01, diagram-02).
- No circular dependencies introduced (D01, diagram-02).
- Shared kernel does not become a dumping ground (D01 `platform/` vs `domains/`).
- Cross-module communication uses explicit contracts (D01 §5, D04 §4).

## 3. Findings

### A. Domain-to-Module 1:1 Mapping — PASS (structural)

D02 §1 maps all 20 domains (D01–D20) to exactly one backend module under `backend/domains/`, each with primary aggregates and DB tables owned. Count is correct: 20 domains, 20 modules.

**Finding D1-BND-01 (Low):** D02 §1 row D20 lists `audit.audit_logs` and `outbox.outbox_events` as tables owned by `platform_admin`. Package C assigns `audit.audit_records` to A-27 AuditRecord (aggregate-owned, not platform-admin) and `outbox.*` to C08 infrastructure (not domain-owned). This is part of the broader audit-table naming divergence (see D1-CRIT-02 in main review). Severity: Low (symptom of CRIT-02).

### B. Module Boundaries vs Package B Bounded Contexts — PARTIAL

D01 §5 and D02 §2 state cross-module rules:
- Zero cross-module direct ORM navigation; references as opaque identity keys (UUID).
- Synchronous cross-module calls only via public Application Service interfaces via `__init__.py`.
- Asynchronous cross-module decoupling via Domain Events → Transactional Outbox → Dispatcher.

These align with Package B B08 inter-domain contracts and ADR-P0.6-B-004 (outbox as mandatory constraint). Structurally consistent.

**Finding D1-BND-02 (Medium):** D02 §2.10 (D10 regulatory) and §2.16 (D16 compliance) mark aggregates as "SUBJECT TO LEGAL GATES L-001..L-007. Autonomous execution strictly prohibited." However, no module-boundary enforcement contract is specified — there is no compile-time or runtime mechanism in the boundary that prevents an L3/L4 tool from executing a regulatory-adjacent action without legal sign-off. The boundary is documented as a convention, not enforced. This duplicates D1-HIGH-05.

### C. Four-Layer Architecture — PASS (structural)

D01 §3 defines four layers per domain module:
1. Domain (entities, value objects, invariants, events, repository protocols)
2. Application (commands, queries, handlers, services, DTOs)
3. Infrastructure (SQLAlchemy models, repository_impl, mappers, adapters)
4. API (router, schemas, dependencies, endpoints)

Diagram-02 shows the layer dependency graph: API → APP, APP → DOMAIN, INFRA → DOMAIN, INFRA → APP. This is a clean onion/clean-architecture layering. Domain layer has zero external dependencies. Consistent internally.

**Finding D1-BND-03 (Low):** diagram-02 shows `INFRA --> APP` (infrastructure depends on application) in addition to `INFRA --> DOMAIN` and `APP --> DOMAIN`. This creates a potential dependency cycle risk: API → APP ← INFRA → DOMAIN, and APP → DOMAIN. If infrastructure depends on application DTOs and application depends on domain, and infrastructure also depends on domain, there's no direct cycle, but the `INFRA --> APP` edge is unusual for clean architecture (typically app depends on infra abstractions, not vice versa). Documented but not justified. Low severity.

### D. Dependency Direction — PASS (documented, not enforced)

D01 §4 states dependency flow is strictly unidirectional and inward. The four governing constraints are listed:
1. Domain layer pure (no FastAPI/SQLAlchemy/asyncpg imports).
2. Repository decoupling via `typing.Protocol`.
3. Infrastructure implements protocols.
4. API translates only (thin transport adapter).

These are documented conventions. No linting, import-gating, or architectural test is specified to enforce them at build/CI time. Package D1 provides no mechanism to prevent a developer from importing a SQLAlchemy model into the domain layer.

**Finding D1-BND-04 (Medium):** No enforcement mechanism (lint rule, archunit-style test, import guard) is specified to enforce the unidirectional dependency rule. Without it, the "strictly unidirectional" claim is convention-only. Medium severity — architectural drift risk.

### E. Shared Kernel Not a Dumping Ground — PARTIAL

D01 `backend/platform/` hosts cross-cutting concerns: session/RLS, outbox, audit, auth, AI gateway, errors, idempotency, database pool. These are genuine platform concerns (RP-007 shared platform services, ADR-P0.6-A-007 S1–S12). No evidence of the platform becoming a dumping ground for domain logic.

However, D01 diagram-01 shows `DOMAINS --> PLATFORM` (domains depend on platform) AND `ROUTER --> DOMAINS`. Combined with D01 §4 `INFRA --> APP` and `INFRA --> DOMAIN`, the platform is a dependency of all domains. This is expected for shared kernel but must remain free of domain-specific logic. No contract is stated defining what may vs may not live in `platform/`.

**Finding D1-BND-05 (Low):** No platform-boundary contract specifying which concerns belong in `platform/` vs `domain/`. Risk of platform becoming a dumping ground as implementation proceeds. Low severity.

### F. Cross-Module Communication via Explicit Contracts — PARTIAL

D01 §5 defines explicit contracts:
- Repository protocols (`typing.Protocol`) in domain layer.
- Application service interfaces exposed via `__init__.py`.
- Domain events via outbox for async cross-module decoupling.

These are explicit and well-defined. Consistent with Package B B08.

**Finding D1-BND-06 (Medium):** D04 §4 saga orchestration describes cross-aggregate sagas via outbox events but provides no concrete consumer contract (dedup store, ordering on `aggregate_seq`, dead-letter handling, compensation). C08 §7 and §11 mandate consumer idempotency on `event_id` and ordering on `aggregate_seq`. Package D does not specify how a consuming module implements these contracts. This is part of D1-HIGH-02 / D1-MED-02 in the main review.

## 4. Evidence

| Source | Location | What it establishes |
|--------|----------|---------------------|
| D01 §2 | `docs/architecture/P0.6/D_BACKEND/D01_MODULAR_MONOLITH_STRUCTURE.md:24-93` | Target directory layout, 20 domain modules, platform kernel |
| D01 §3-4 | `D01_MODULAR_MONOLITH_STRUCTURE.md:97-153` | Four-layer architecture, dependency inversion rules |
| D01 §5 | `D01_MODULAR_MONOLITH_STRUCTURE.md:157-162` | Cross-module communication governance |
| D02 §1 | `D02_DOMAIN_MODULE_MAPPING.md:17-38` | 20 domain → module mapping matrix |
| D02 §2 | `D02_DOMAIN_MODULE_MAPPING.md:42-140` | Detailed module responsibilities & boundary invariants |
| diagram-01 | `diagram-01-modular-monolith-layout.mmd` | App → Platform → Domains dependency graph |
| diagram-02 | `diagram-02-clean-target-layers.mmd` | Four-layer onion dependency graph |
| C03 §2-3 | Package C C03 | Aggregate ownership, identity-only FKs, table ownership |
| B08 | Package B (referenced) | Inter-domain contracts |

## 5. Verdict on Module Boundaries

**PARTIAL.** The module boundary structure is well-designed and structurally consistent: 20 domains mapped 1:1, four-layer onion, unidirectional dependency flow, explicit contracts via protocols and outbox events. However:

- Dependency direction is documented, not enforced (no lint/arch test).
- No platform-boundary contract (dumping-ground risk).
- Cross-module saga consumer contracts not specified (dedup, ordering, DLQ).
- Regulatory/compliance legal gates are convention-only, not boundary-enforced.

D2 implementation may proceed in safe areas (platform kernel, domain module scaffolding with pure domain layer) only after D1-BND-04 (enforcement) and D1-BND-06 (saga consumer contract) are addressed. The Critical findings from the main review (D1-CRIT-03 table naming divergence vs C03) must be resolved first before any repository contract is implemented.
