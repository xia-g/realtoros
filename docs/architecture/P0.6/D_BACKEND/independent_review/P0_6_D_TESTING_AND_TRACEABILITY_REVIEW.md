# P0.6-D TESTING AND TRACEABILITY REVIEW — Package D (pkg-backend-002)

## 1. Review Header

| Attribute | Value |
|-----------|-------|
| **Review** | Independent Architecture Acceptance Review — P0.6-D1 |
| **Artifacts reviewed** | D14 (Testing Architecture), D15 (RP Traceability Matrix), D00–D13 (for traceability targets) |
| **Canonical inputs** | RP-001..RP-018 (`docs/principles/REGISTRY.md`), Package C C12 (verification & test strategy), ADR-P0.6-D-008 (zero DB execution) |
| **Review date** | 2026-11-22 |
| **Method** | Static document-against-document comparison (read-only; no runtime verification, no test execution) |

## 2. Scope

Verify per the review mandate (Sections J and K):
- Unit tests can run without PostgreSQL (D14).
- Protocol fakes faithfully model contracts (D14).
- ASGI tests do not silently require a real database (D14).
- Integration tests properly separated (D14).
- No test implicitly runs migrations (D14).
- Test strategy covers tenancy, authorization, outbox, audit, idempotency (D14).
- All RP-001..RP-018 mappings verified (D15 vs REGISTRY.md).
- Mappings point to concrete modules, contracts, tests, evidence (not merely descriptive).

## 3. Findings — Testing Architecture (D14)

### Finding D1-TEST-01 (Medium) — Level 4 ORM schema tests target non-existent SQLAlchemy models

D14 §2.4 "Level 4: ORM Mapping & Schema Conformance Tests" statically reflects SQLAlchemy Table declarations and compares them against Package C. However, under the clean target-state strategy (ADR-P0.6-D-003), no SQLAlchemy models exist yet — they are to be created in D2 under `domains/*/infrastructure/models.py`. A test level specified against a non-existent codebase cannot run and provides no verification value at D1.

**Evidence:** D14 §2.4 lines 67–70; D16 §3 legacy retirement (flat `backend/models/*.py` to be replaced by modular models in D2).

**Architectural impact:** Level 4 tests are specified but have nothing to test against. This is a gap in the test strategy — there is no mechanism to verify ORM-to-C03 conformance before D2 models are written.

**Required correction:** Reframe Level 4 as a D2 gating activity (run after models are created) or specify a static schema-parser test that reads C03 DDL text directly without requiring SQLAlchemy models.

**Acceptance criteria:** Level 4 test target defined (SQLAlchemy models post-D2, or static C03 DDL parser); test can run without PostgreSQL.

---

### Finding D1-TEST-02 (Medium) — No RLS session-binding, outbox, or audit test specified

D14 describes four levels: pure domain unit tests, application use-case tests with fakes, FastAPI contract tests with dependency overrides, ORM schema tests. None of these cover:
- `app.bind_session` invocation before every transaction (tenancy)
- RLS `42501` missing-context / tenant-breach mapping
- Outbox `claim_batch`/`mark_published` publisher path
- Audit immutability (no UPDATE/DELETE on `audit.audit_records`)
- Idempotency key middleware

C12 (Package C) T1–T5 are the acceptance tests Package D inherits, but D14 does not reference them or specify equivalents.

**Evidence:** D14 (all levels, no RLS/outbox/audit/idempotency test levels); Package C C12 §3–§8 (T1–T5 catalogue); C15 §10 criterion 17 (test suite SPECIFIED, 0 tests run).

**Architectural impact:** The most security-critical behaviors (tenant isolation, outbox delivery, audit immutability) have no test coverage specified. A regression in `bind_session` or RLS would not be caught.

**Required correction:** Add test levels for RLS session binding, 42501 mapping, outbox publisher permissions, audit immutability, and idempotency middleware. Reference C12 T1–T5.

**Acceptance criteria:** Test strategy explicitly covers tenancy, authorization, outbox, audit, idempotency; C12 T1–T5 referenced or mirrored.

---

### Finding D1-TEST-03 (Medium) — No test for repository protocol conformance (fake vs real contract drift)

D14 Level 2 uses in-memory fake repositories implementing `typing.Protocol`. But there is no test verifying that the fake's method signatures match the real repository protocol, nor that the real implementation (to be written in D2) conforms to the protocol. Fake/protocol drift would make unit tests pass while the real implementation fails at runtime.

**Evidence:** D14 §2.2 (FakeDealRepository example); D03 §1.1 (repository protocols as Protocol).

**Architectural impact:** Protocol/implementation drift undetected until integration (which is deferred to P1 per zero-DB rule).

**Required correction:** Add a protocol-conformance check (e.g., `typing` runtime check or a test that instantiates the fake against the Protocol) to Level 2.

**Acceptance criteria:** Fake repositories verified to implement domain Protocols; conformance checked in CI.

---

### Finding D1-TEST-04 (Low) — No test for idempotency middleware payload-hash mismatch

D11 §3.1 states "Payload Hash Mismatch: If the same key is reused with a different request payload, the middleware raises 422." D14 does not specify a test for this behavior.

**Evidence:** D11 §3.1 lines 105–108; D14 (no idempotency test level).

**Architectural impact:** Idempotency payload-mismatch behavior unverified.

**Required correction:** Add contract test for idempotency payload-hash mismatch returning 422.

**Acceptance criteria:** Idempotency payload-mismatch test specified.

---

### Finding D1-TEST-05 (Low) — Integration test separation not defined

D14 states integration tests are "properly separated" but does not define where they live, how they're gated, or that they require PostgreSQL (and thus cannot run in P0.6-D zero-DB phase).

**Evidence:** D14 §1 (zero-DB philosophy); D14 test levels (no integration level defined).

**Architectural impact:** Risk that integration tests are accidentally run in the zero-DB phase and fail, or that they implicitly run migrations.

**Required correction:** Define integration test location, gating (PostgreSQL required, run in P1 only), and explicit no-migration rule.

**Acceptance criteria:** Integration tests separated; marked as requiring PostgreSQL; no implicit migration execution.

---

## 4. Findings — Traceability (D15)

### Finding D1-TRACE-01 (High) — RP mappings point to document sections, not concrete modules/contracts/tests/evidence

D15 maps all 18 RP principles to Package D artifacts (D00–D17) and modules, but the "Realizing Backend Modules & Components" and "Applicable ADRs" columns point to document sections and ADR IDs, not to concrete module paths, contracts, tests, or evidence IDs. For example:
- RP-001 → `D00, D01, D05` → `backend/app/`, `backend/domains/` → ADR-P0.6-D-001/003
- RP-017 → `D06, D07` → `platform/session/`, `platform/auth/` → ADR-P0.6-D-004/ADR-P0.6-C-002

None of the mappings reference test files, evidence records, or specific contracts. RP-018 requires end-to-end traceability principle ↔ module ↔ test ↔ evidence.

**Evidence:** D15 §1 lines 19–36 (full matrix); `docs/principles/REGISTRY.md` (principle table shows module mappings + evidence but most principles are PARTIAL/PARTIALLY VERIFIED).

**Architectural impact:** Traceability is descriptive, not verifiable. An auditor cannot follow an RP principle to a concrete test or evidence record. RP-018 compliance is claimed but not demonstrated.

**Required correction:** Rework D15 mappings to reference concrete module paths (e.g., `backend/domains/deal/domain/entities.py`), specific contracts (repository Protocol names), test files, and evidence IDs.

**Acceptance criteria:** Every RP principle maps to concrete modules, contracts, tests, and evidence; traceability is bidirectional and verifiable.

---

### Finding D1-TRACE-02 (Medium) — D15 claims 100% bidirectional coverage but REGISTRY.md shows principles as PARTIAL/PARTIALLY VERIFIED

D15 asserts "100% bidirectional coverage mapped in D15" (D00 §5 item 4). However, `docs/principles/REGISTRY.md` shows most principles with status PARTIAL and confidence PARTIALLY VERIFIED (e.g., RP-003 PARTIALLY VERIFIED, RP-012 PARTIALLY VERIFIED, RP-016 PLANNED). Package D cannot claim 100% traceability while the principle registry itself records partial verification.

**Evidence:** D00 §5 item 4; D15 RP-018 row; `docs/principles/REGISTRY.md` lines 29–46.

**Architectural impact:** Traceability claim overstates actual verification status.

**Required correction:** Align D15 coverage claims with REGISTRY.md verification status; mark which principles Package D concretely realizes vs. which remain partial.

**Acceptance criteria:** D15 coverage claims consistent with REGISTRY.md; partial principles identified.

---

### Finding D1-TRACE-03 (Low) — D15 omits Workspace/Team/Business-Ownership module mapping for RP-002

D15 maps RP-002 to `domains/identity/` and `domains/organization/` only. Package C C03 §2.5 establishes six distinct core concepts (User, Organization, Tenant, Workspace, Team, Business Ownership) with physical representations (`app.workspaces`, `app.teams`, `app.business_ownership`) that D15 does not map to any module.

**Evidence:** D15 RP-002 row; C03 §2.5 lines 210–217.

**Architectural impact:** Workspace, Team, and Business Ownership concepts are not traced to backend modules, violating RP-018 traceability.

**Required correction:** Add module mappings for Workspace (`domains/organization`), Team (`domains/organization`), Business Ownership (`domains/organization`) to RP-002 row.

**Acceptance criteria:** All six core concepts mapped to modules in D15.

---

## 5. Evidence

| Source | Location | What it establishes |
|--------|----------|---------------------|
| D14 §1–4 | `D14_TESTING_ARCHITECTURE.md` | Test levels, protocol fakes, ASGI contract tests, ORM schema tests |
| D15 §1 | `D15_RP_TRACEABILITY_MATRIX.md` | RP-001..RP-018 mapping matrix |
| `docs/principles/REGISTRY.md` | lines 29–46 | Principle verification status (PARTIAL/PARTIALLY VERIFIED/PLANNED) |
| C12 §3–§8 | Package C C12 | T1–T5 acceptance test catalogue |
| ADR-P0.6-D-008 | D17 | Zero DB execution during design |
| C03 §2.5 | Package C C03 | Six distinct core concepts physical representation |

---

## 6. Verdict on Testing and Traceability

**FAIL (traceability) / PARTIAL (testing).**

The testing architecture has the correct zero-DB philosophy and four test levels, but lacks test coverage for RLS session binding, outbox publisher permissions, audit immutability, idempotency, and protocol-conformance. Level 4 ORM tests target non-existent models.

Traceability (D15) covers all 18 RP principles but mappings are descriptive (document sections/ADRs) rather than concrete (modules/contracts/tests/evidence), and D15's 100% coverage claim contradicts REGISTRY.md's PARTIAL/PARTIALLY VERIFIED status. RP-018 traceability is not demonstrated.

D2 implementation may proceed in safe areas (pure domain unit tests, protocol fakes) only after D1-TRACE-01 (concrete traceability targets) is addressed. Critical findings from other review areas (audit table name, bind_session signature, table naming) block repository-contract tests entirely.
