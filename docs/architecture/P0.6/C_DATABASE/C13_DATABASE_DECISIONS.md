# C13 — Database Architecture Decisions (ADR Register)

**Package:** P0.6-C — Database Architecture  
**Artifact:** C13  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — R1 REMEDIATED, AWAITING INDEPENDENT RE-REVIEW (not approved)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x  
**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. Purpose, Scope and Governance

This artifact is the decision register for Package C (`pkg-database-002`). It records **exactly eight**
decisions — `ADR-P0.6-C-001` … `ADR-P0.6-C-008` — that together explain *why* the physical database
architecture is shaped the way C01–C12 and C18 specify it. It specifies no new schema: where a
decision needs DDL, the authoritative text is the cited artifact.

The scope of this register is decision quality, not design completeness. Each ADR states the context,
the concrete problem, the decision, the rationale, the alternatives that were considered **with their
trade-offs**, the alternatives that were rejected **with the reason for rejection**, consequences
(positive and negative), the trade-offs knowingly accepted, dependencies, traceability, and the
verification criteria that must be executed later to prove the decision holds in a real cluster.

### 1.1 Status rules (binding)

1. All eight ADRs are **PROPOSED**. No ADR in this register is APPROVED, ACCEPTED, RATIFIED or
   otherwise closed.
2. Neither Hermes (the authoring agent) nor any reviewing agent can approve, accept, or downgrade a
   decision. Approval is an **Owner Architecture Decision** and exists only when the owner records it.
3. Status is never inferred from: the package's own readiness verdict, an independent review's
   verdict, an evidence manifest hash, a Project Memory record, or the fact that every other artifact
   in the package cites the decision.
4. The set of eight ADR IDs, their numbering and their decision areas are fixed. R1 folded new
   technical content into the two affected ADRs (`C-002`, `C-005`) rather than adding ADRs; that
   constraint is permanent for this package.

### 1.2 How to approve (governance note)

Approval of any Package C decision requires **two** things, in this order, and neither substitutes for
the other:

1. **An executed verification pass.** Every verification criterion attached to the ADR (the "must be
   executed later" tests) is run against a disposable PostgreSQL 17 instance, and the raw output is
   attached as evidence. Documentation review, code review and hash verification are not an executed
   verification pass. A criterion that does not pass blocks approval of the ADR it belongs to; it does
   not get reworded to pass.
2. **An explicit owner decision.** Only the owner approves. An independent reviewer may recommend; an
   agent may record that evidence exists; nobody but the owner converts PROPOSED to APPROVED. If the
   owner approves with a named exception, the exception is written into the ADR by the owner's
   instruction, not invented by an agent.

Until both have happened, each ADR below stays PROPOSED and Package C remains non-baseline, and no
downstream package may treat any decision here as settled.

---

## 2. ADR Summary Index

| ADR ID | Title | Status | Decision area | Alternatives (count) | Dependencies | Verification criteria (count) |
|---|---|---|---|---|---|---|
| **ADR-P0.6-C-001** | PostgreSQL 17 Canonical Engine & Clean Target-State Baseline | PROPOSED | Engine choice, baseline migration topology, schema/role creation order | 4 | ADR-P0.6-A-001, -A-004; ADR-P0.6-B-002; no upstream C ADR (root of 002–008) | 6 |
| **ADR-P0.6-C-002** | Single-Schema Multi-Tenancy: Permissive + Restrictive RLS, Fail-Closed Context, Definer Publisher | PROPOSED | Tenant isolation mechanism, role separation, audit/outbox RLS, publisher path | 6 | ADR-P0.6-A-001, -A-006; ADR-P0.6-B-006; B09, B11; C-001, C-003, C-005, C-007, C-008 | 8 |
| **ADR-P0.6-C-003** | Table-per-Aggregate Persistence with Identity-Only, Tenant-Composite Foreign Keys | PROPOSED | Aggregate persistence shape, cascade taxonomy, cross-aggregate reference rules | 4 | ADR-P0.6-A-005, -A-006; ADR-P0.6-B-003, -B-007; B04, B15; C-001, C-002, C-005, C-006 | 5 |
| **ADR-P0.6-C-004** | Hybrid Extracted Data Persistence (Typed Columns + Validated JSONB + Field Items) | PROPOSED | Document-extraction storage topology and validation depth | 4 | ADR-P0.6-A-002; ADR-P0.6-B-007; B12; C-003, C-006, C-007 | 6 |
| **ADR-P0.6-C-005** | Partitioned Transactional Outbox with Enforced Event Identity, Per-Aggregate Ordering and Lease-Based Reclaim | PROPOSED | Outbox storage topology, identity, ordering, delivery state machine, retention | 6 | ADR-P0.6-A-005; ADR-P0.6-B-004; B07, B08, B15; C-001, C-002, C-003, C-006 | 8 |
| **ADR-P0.6-C-006** | Partial Unique Index Strategy for Soft-Deleted Records | PROPOSED | Uniqueness of business keys under soft delete; which aggregates may soft-delete | 4 | ADR-P0.6-A-002; ADR-P0.6-B-007; B05, B12; C-002, C-003, C-007 | 5 |
| **ADR-P0.6-C-007** | Privilege-and-Trigger Immutable Ledger and Append-Only Attributed Audit Trail | PROPOSED | Financial/audit immutability, balance verification, audit attribution | 4 | ADR-P0.6-A-003, -A-008; ADR-P0.6-B-008; B05, B09, B11; C-002, C-003, C-004 | 7 |
| **ADR-P0.6-C-008** | Enforceable Legal Validation Gates for D10/D16 (L-001…L-007) | PROPOSED | How unresolved legal rules are prevented from becoming binding database behaviour | 4 | ADR-P0.6-A-002, -A-008; ADR-P0.6-B-005; B05, B12; C-001, C-003, C-007 | 6 |

**Totals:** 8 ADRs · 8 PROPOSED · 0 APPROVED · 36 alternatives documented · 51 verification criteria,
all **NOT EXECUTED** in R1.

---

## 3. Detailed Architectural Decision Records

### ADR-P0.6-C-001: PostgreSQL 17 Canonical Engine & Clean Target-State Baseline

**Status:** PROPOSED (R1, 2026-11-22) — not approved.

#### Context

The legacy codebase carried 68 Alembic revisions (`001`–`068`) with circular dependencies — revision
`027` references `public.companies`, which revision `062` creates — recorded as blocker `block-003`.
Naming, tenancy assumptions and constraint strategy are inconsistent across that chain, and it encodes
single-agent assumptions that Package B has already replaced (`B04`, `B16`). The owner approved a clean
target-state strategy in `ADR-P0.6-A-004` and `ADR-P0.6-B-002`: the legacy chain is not to be preserved
or repaired. Package C therefore inherits a choice about *what the physical baseline is*, and that
choice determines whether every other decision in this register is reproducible at all.

#### Problem

Without an authoritative engine version and a reproducible creation path, three things are unprovable:
that the schema can be created from the repository at all; that the tenancy, outbox and audit
mechanisms (C-002, C-005, C-007) can be created in a legal order (roles before policies, parent before
partition, `public.tenants` before every tenant-scoped table); and that a deployment is deterministic
rather than an accumulation of applied history. The package also has to decide what happens to existing
legacy data and to the 68 revision identifiers.

#### Decision

1. **PostgreSQL 17.x is the sole canonical engine.** No other engine is supported, tested or implied.
2. **The `001`–`068` chain is discarded, not repaired.** Revision identifiers are not reused and no
   `alembic_version` row for a legacy revision is ever written. There is no backward migration path to
   the legacy chain.
3. **A single canonical baseline** (`001_canonical_schema_baseline`) creates the complete schema:
   schemas `public`, `app`, `outbox`, `audit`; extensions `pgcrypto`, `pg_trgm` (and `btree_gist` where
   C06 requires exclusion constraints) created by name with pinned versions; all 27 aggregate root
   tables and their owned child tables; then outbox and audit objects; then roles, grants and RLS
   policies in the order fixed by C04 §5 (roles → context helpers → outbox definer objects → policies).
4. **Bootstrap is idempotent by construction**: create-if-absent for schemas/extensions, `CREATE OR
   REPLACE` for functions, `DROP POLICY IF EXISTS` before `CREATE POLICY`, catalogue-driven policy
   application (C04 §6.2) rather than a hand-maintained table list.
5. **No data migration from the legacy database is part of this decision.** Any legacy data disposition
   is a separately authorised cutover activity; it is not smuggled into the baseline migration.
6. **The baseline is the only object-creation authority.** Alembic is a runner for that single
   baseline, not a history of incremental design.

#### Rationale

Circular dependencies cannot be repaired without rewriting the chain, and rewriting the chain
reproduces the debt in a new form. A single baseline is the only artifact that can be *executed and
compared*: one file, one expected catalogue, one verifiable end state. It also collapses the ordering
problem into one place, which matters because RLS policies cannot be created before `public.tenants`
exists and the publisher functions cannot be created before their definer role does.

#### Alternatives considered

| # | Alternative | Trade-off |
|---|---|---|
| A | **PG17 + single clean baseline (SELECTED)** | Deterministic and executable, eliminates `block-003`; costs a hard cutover with no incremental history and no in-place upgrade from the legacy database. |
| B | Repair the `001`–`068` chain in place (fix circular FKs, re-order revisions, keep identifiers) | Preserves deployment continuity for any existing environment; costs a 68-step path whose end state still cannot be diffed against Package B, keeps `block-003` alive through the repair, and leaves legacy naming in the schema. |
| C | MySQL 8.0 / InnoDB as the engine | Broad hosting availability and familiar operations; costs the entire isolation model — no permissive/restrictive policy composition, no policy-forcing equivalent, no partitioned-table primary-key semantics matching C-005, no `SECURITY DEFINER` function-owner publisher pattern. Three other ADRs (C-002, C-005, C-007) would have to be redesigned, and `ADR-P0.6-A-004`'s clean target state would be preserved but unenforceable. |
| D | Pin PostgreSQL 16 instead of 17 | Slightly longer field history and lower minor-version churn at the moment of writing; costs a shorter support horizon and forces a re-verification pass of every SQL block in the package, since all `EXPLAIN`/catalogue evidence in R1 was specified against 17. No decision in this register depends on a PG17-only feature — the choice is lifecycle and consistency, not capability. |

#### Rejected alternatives and why

- **B (repair in place) — rejected.** The chain's defects are structural (a revision referencing a table
  created 35 revisions later), not local bugs. Repairing it satisfies a desire for continuity that no
  stakeholder asked for, while leaving two conflicting design languages in one repository. It cannot
  produce a catalogue that is diffable against `B04`/`B05`, which is the property Package D needs.
- **C (MySQL) — rejected.** It does not merely change a dialect; it invalidates C-002 (row-level security
  by policy pair), C-005 (partitioned PK plus dedup side table) and C-007 (trigger-plus-grant
  immutability with `SECURITY DEFINER` functions). The multi-tenant guarantee is the package's central
  claim, and it would have to be rebuilt on application-level filtering — the exact design B09 rejects.
- **D (PG16) — rejected, narrowly.** Technically viable; rejected because two engine versions in one
  architecture baseline is a review and test-matrix cost with no benefit, and because every catalogue
  assertion in C04/C06/C08 is written against 17.

#### Consequences

**Positive.** Deployments become deterministic and instantaneous; `block-003` is closed rather than
carried; the schema can be diffed against the domain model; RLS/outbox/audit DDL has exactly one
creation order; there is no legacy naming or legacy tenancy assumption anywhere in the physical design.

**Negative.** There is no incremental history to bisect when something breaks — the unit of diagnosis is
one large baseline. Any existing legacy environment needs a separately authorised cutover, which this
decision deliberately does not design. A single baseline is harder to review in one sitting than 68
small revisions, so review load concentrates. Pinning PG17 accepts the minor-version upgrade cadence of
a young major.

#### Trade-offs accepted

| Accepted cost | Why it is acceptable |
|---|---|
| No in-place upgrade from the legacy `001`–`068` database | The owner's clean-target-state decision already forfeits continuity; carrying it here would contradict `ADR-P0.6-A-004`. |
| One large baseline migration instead of a readable revision history | Reproducibility and diffability beat granularity; the baseline is generated from C02/C03, so the design lives in the artifacts, not in migration prose. |
| A newer major version | The package's guarantees depend on PostgreSQL semantics (policy composition, partitioned unique constraints), not on a specific minor release, and 17 is the version every catalogue assertion targets. |

#### Dependencies

- **Package A:** `ADR-P0.6-A-001` (unified platform — one cluster, one schema family) and
  `ADR-P0.6-A-004` (clean target state, no legacy preservation).
- **Package B:** `ADR-P0.6-B-002` (clean target-state domain model); `B16` §"Clean baseline".
- **Other Package C ADRs:** none upstream — this is the root decision. `C-002`, `C-003`, `C-004`,
  `C-005`, `C-006`, `C-007` and `C-008` all depend on it, because all of them describe objects that must
  be created by this baseline in this engine. `C10` (bootstrap) is the implementing artifact and is
  subordinate to this ADR for ordering.

#### Traceability

| Source | ID | Requirement | How this ADR satisfies it |
|---|---|---|---|
| Principles | RP-001 | Unified platform, one canonical data store | Single PG17 cluster, one schema family, one baseline |
| Principles | RP-003 | Unified data model, standard conventions | One baseline creates all tables under C02 §4 conventions |
| Principles | RP-016 | Business-domain extensibility | Baseline is generated from the aggregate catalog, so new aggregates extend it |
| Principles | RP-018 | End-to-end traceability | Deterministic baseline is the precondition for reproducible evidence |
| Package B | `ADR-P0.6-B-002` | Clean target-state domain model | Legacy chain discarded rather than repaired |
| Package B | `B05` (71 invariants) | Invariants must be enforceable | Baseline is the artifact that creates the constraints C18 maps |
| Risk register | `block-003` | Legacy circular migration dependency | Closed by discarding the chain |

#### Verification criteria (NOT EXECUTED)

**None of the following has been executed.** No PostgreSQL instance was contacted in R1; no DDL was
applied; no migration was run. Each row is a test that must be executed later, in a disposable PG17
instance, before this ADR can be approved.

| # | Test to execute | Pass condition | Status |
|---|---|---|---|
| V1 | `SELECT current_setting('server_version_num')::int / 10000` on the target instance | Returns `17` | **NOT EXECUTED** |
| V2 | Run the canonical baseline against an empty database, then count `pg_class` relations in `public`,`app`,`outbox`,`audit` | Relation count equals the count declared by C03+C08+C09 (expected 69 tables incl. partitions); zero uncreated references | **NOT EXECUTED** |
| V3 | `SELECT count(*) FROM alembic_version` and inspect its single row | Exactly one row, equal to the canonical baseline head; no row matching any `001`–`068` revision | **NOT EXECUTED** |
| V4 | `SELECT extname, extversion FROM pg_extension ORDER BY 1` | `plpgsql`, `pgcrypto`, `pg_trgm` present at the pinned versions, no others beyond the declared set | **NOT EXECUTED** |
| V5 | Execute the baseline a second time against the same instance | No error, no duplicate object, no duplicated policy (idempotency proven, not asserted) | **NOT EXECUTED** |
| V6 | Attempt a downgrade / legacy-path migration | Fails with an explicit "legacy chain not supported" error; no schema is altered | **NOT EXECUTED** |

---

### ADR-P0.6-C-002: Single-Schema Multi-Tenancy — Permissive + Restrictive RLS, Fail-Closed Context, Definer Publisher

**Status:** PROPOSED (R1, 2026-11-22) — not approved.

#### Context

REALTOROS serves multi-user agencies and solo independent realtors with the same product
(`RP-002`, `F-MED-01`, `B09`). The runtime connects through PgBouncer in **transaction pooling** mode, so
session state cannot be relied on. `B09 §10` sanctions exactly one cross-tenant read (compliance audit by
a platform auditor), and the transactional outbox must be dispatched across tenants by a background
worker that `C15 §4.1` forbids from running as a superuser or `BYPASSRLS` role. The pre-R1 design
specified a single `AS RESTRICTIVE FOR ALL` policy per table and no permissive policy anywhere, which in
PostgreSQL denies every row and every insert (`PC-TS-01`); it also left `audit.audit_records` and
`outbox.outbox_events` with no RLS at all (`PC-TS-02`, `PC-TS-03`), defined no publisher role
(`PC-TS-04`), and read `app.current_user_id` while setting it nowhere (`PC-TS-05`).

#### Problem

How does one kernel enforce isolation for three tenant shapes, survive connection pooling, permit exactly
one bounded cross-tenant reader (audit) and exactly one cross-tenant writer path (publisher), and fail
**loudly** when context is missing — without giving any network-reachable role blanket cross-tenant
capability? The failure mode to avoid is not "a leak"; it is "a control that is silently inert", which is
what the restrictive-only design produced.

#### Decision

1. **One database, one shared schema family**, `tenant_id UUID NOT NULL` on every business table, no
   nullable tenant column anywhere (`B09`, `C02`).
2. **Three tenant types with schema-enforced shape:** `tenant_type IN ('AGENCY','INDEPENDENT_REALTOR',
   'PLATFORM')` via `ck_tenants_tenant_type`; `ck_tenants_owner_shape` couples type to
   `organization_id`/`owner_user_id`; partial unique indexes `ux_tenants_one_per_organization`,
   `ux_tenants_one_personal_per_user`, `ux_tenants_single_platform`. Personal tenants are first-class,
   not a degraded agency.
3. **Transaction-local context only.** `app.bind_session(tenant_id, user_id, actor_type)` is the single
   supported binding path; it validates and sets `app.current_tenant_id`, `app.current_user_id`,
   `app.current_actor_type` with `set_config(..., true)`. A partially bound session is a refusal, not a
   default.
4. **Fail-closed helper functions.** `app.require_tenant_id()` and `app.require_user_id()` are
   `SECURITY DEFINER`, `STABLE`, `search_path = pg_catalog, pg_temp`, owned by `rls_context_owner`
   (NOLOGIN, no object privileges), granted only to `app_runtime` / `app_readonly_rep`. They raise
   SQLSTATE `42501` when the corresponding GUC is unset or empty. `app.try_*()` variants return NULL and
   are used only where a non-human actor is legitimate.
5. **Two policies per tenant-scoped table, and both are mandatory:**
   - `tenant_isolation_allow` — `AS PERMISSIVE FOR ALL TO app_runtime, app_readonly_rep`, `USING` and
     `WITH CHECK` `tenant_id = app.require_tenant_id()` → **this is the grant**;
   - `tenant_isolation_hard` — `AS RESTRICTIVE FOR ALL`, `USING`/`WITH CHECK` `tenant_id IS NOT NULL` →
     **this is the narrowing only**.
   Both tables carry `ENABLE` **and** `FORCE ROW LEVEL SECURITY`. A CI conformance gate (C04 §6.3)
   fails the build if any table in `app` lacks RLS, lacks forcing, or lacks at least one permissive and
   one restrictive policy.
6. **Audit RLS is explicit** (`audit.audit_records`): tenant-scoped `SELECT` and `INSERT` policies for
   `app_runtime` (INSERT exists because the audit trigger runs as the invoker under the writer's tenant);
   no `UPDATE`/`DELETE` policy at all — privilege removal, not policy, denies those; one bounded
   cross-tenant `SELECT` for `platform_auditor` (`USING (true)`, `SELECT`-only, distinct credential);
   and a restrictive `tenant_id IS NOT NULL` policy applying to every consumer including the auditor.
   `actor_type`/`actor_service_id` plus `ck_audit_actor_attribution` make attribution mandatory.
7. **Outbox RLS plus a definer publisher.** `app_runtime` gets a tenant-scoped policy on
   `outbox.outbox_events` (it must insert its own events in the producing transaction) and holds no
   `UPDATE`/`DELETE`/`TRUNCATE`. Cross-tenant dispatch runs through `outbox.claim_batch` and
   `outbox.mark_published`, which are `SECURITY DEFINER` and owned by `outbox_definer` — a **NOLOGIN**
   role with `SELECT` plus a *column list* `UPDATE` (lifecycle columns only) on `outbox_events`, and a
   `USING (true)` policy. `outbox_publisher` is a login role with **zero table privileges** that can
   execute those two functions and nothing else. A `BEFORE INSERT` shape guard forces
   `status='PENDING'`, `attempts=0`, cleared lease and `next_attempt_at=now()` for every non-definer
   insert, so the application cannot fabricate a published or pre-attempted event.
8. **Role set is closed and `NOINHERIT`:** `app_runtime`, `app_readonly_rep`, `outbox_publisher`,
   `platform_auditor`, `app_migrator` (the only `BYPASSRLS` role, CI-only), `outbox_definer`,
   `rls_context_owner`. `audit_logger` is retired.

#### Rationale

PostgreSQL computes visibility as *(OR of permissive) AND (AND of restrictive)*. That makes the
permissive policy the only place a grant can exist and the restrictive policy a hardening layer that
cannot accidentally become the decision. Separating the two roles — grant and narrow — is what makes the
control reviewable: a reviewer reads one expression to see who gets access. Fail-closed helpers convert
the worst failure mode (missing context ⇒ empty result, indistinguishable from "no data") into a loud
`42501` that middleware can branch on. The definer-function publisher keeps `USING (true)` off every
login role, which is the difference between a reviewed widening and a permanent credential capability.

#### Alternatives considered

| # | Alternative | Trade-off |
|---|---|---|
| A | **Permissive+restrictive pair, fail-closed helpers, definer publisher, explicit audit RLS (SELECTED)** | Correct kernel semantics and bounded blast radius; costs two policies per table (and per partition), helper indirection, and a publisher that cannot run ad-hoc SQL. |
| B | Keep `AS RESTRICTIVE FOR ALL` only (pre-R1 design) | Fewest objects and simplest mental model; costs a completely non-functional control — zero rows visible, all inserts rejected — while the document asserts the opposite (`PC-TS-01`). Reviewable only as a defect. |
| C | Schema-per-tenant (`tenant_<uuid>` schemas) | Physical separation and per-tenant backup/restore; costs migration fan-out over every schema, catalogue bloat at hundreds of tenants, cross-tenant reporting via unions, and no protection against a query in the wrong schema — the same class of application error as the wrong `tenant_id`, but harder to test. |
| D | Database-per-tenant | Strongest isolation and per-tenant blast-radius; costs connection-pool multiplication under PgBouncer, per-database migration orchestration, and cross-tenant analytics that must be assembled outside the database. For solo realtors it multiplies the smallest tier's cost. |
| E | Publisher via a login-role table policy (`CREATE POLICY ... TO outbox_publisher USING (true)`) | Simplest possible DDL and no function indirection; costs a network-reachable credential that can run arbitrary SQL (including reading and rewriting payloads) over every tenant's events — the precise complaint in `PC-TS-04`. |
| F | Publisher as `app_migrator` (already `BYPASSRLS`) | Zero new objects; costs handing a worker DDL and `BYPASSRLS`, explicitly forbidden by `C15 §4.1`, and makes every publisher bug a schema-wide incident. |

#### Rejected alternatives and why

- **B (restrictive-only) — rejected as non-functional.** The OR over an empty permissive set is false, so
  the AND is false for every row: reads return 0 rows and inserts raise. The pre-R1 scenarios 1, 2 and 5
  asserted success, which proves they were never executed. Keeping the design would mean approving a
  tenancy model that denies all traffic.
- **C (schema-per-tenant) — rejected.** It moves the isolation decision from a row predicate to a
  search-path/qualification decision, which is *application* state and therefore weaker than RLS, while
  multiplying migration and privilege surface by the tenant count. It also breaks the single-baseline
  decision (`C-001`) and makes the conformance gate of §6.3 unenforceable across an unbounded schema set.
- **D (database-per-tenant) — rejected.** Operationally unaffordable for `INDEPENDENT_REALTOR`
  (hundreds of tiny databases, each needing migration), and it makes `B09 §10`'s sanctioned cross-tenant
  audit read a federation problem instead of a policy.
- **E (login-role table policy) — rejected.** A `USING (true)` policy on a login role is a permanent,
  unbounded widening: row-level only, so payloads remain rewritable, and no column control. The alternative
  documented in C04 §8.3 is qualitatively different: `USING (true)` exists, but only for a NOLOGIN role
  reachable through two reviewed functions with fixed semantics.
- **F (`app_migrator` as publisher) — rejected.** Violates `C15 §4.1`; gives a runtime worker DDL and
  `BYPASSRLS`, and grants no ability to bound what it touches.

#### Consequences

**Positive.** Deny-by-default with one explicit grant per table; missing context is an error, not an empty
page; audit becomes tenant-isolated and attributable, closing a cross-tenant PII exposure; the outbox gets
policies instead of an implicit bypass; the only cross-tenant paths are one `SELECT`-only auditor role and
two definer functions on a NOLOGIN role; the CI gate makes the `PC-TS-01` defect class non-recurring.

**Negative.** Two policies per table means two policies per partition for `audit`/`outbox` parents, and a
table added without the pair silently reintroduces the old defect unless the gate runs. Every new table or
new policy must be re-reviewed against §4.1 semantics. The publisher loses ad-hoc SQL: triage now requires
`app_migrator` with justification, which is slower during incidents. `42501` is deliberately shared between
"context missing" and "policy denied", so middleware must distinguish by message, not code. Two NOLOGIN
roles (`outbox_definer`, `rls_context_owner`) are new single points of failure whose `ALTER ... OWNER TO`
must be ordered after role creation.

#### Trade-offs accepted

| Accepted cost | Why it is acceptable |
|---|---|
| `42501` is overloaded for both "no context" and "not permitted" | One middleware branch for "refused" is worth more than a custom SQLSTATE that drivers, ORMs and PgBouncer log pipelines handle inconsistently (C04 §3.2). |
| `platform_auditor` can read every tenant's audit rows | `B09 §10` designates this as the single sanctioned exception; bounded to `SELECT`, distinct credential, restrictive `NOT NULL` still applies. Logging of that access is a stated gap, not a claim. |
| Publisher cannot run arbitrary SQL against the outbox | Fixed-function semantics is the control; the operational cost is accepted at incident time. |
| `TRUNCATE` and foreign-key checks bypass RLS | Unavoidable PostgreSQL semantics; handled by never granting `TRUNCATE` and by tenant-composite FKs (`C-003`), both stated as limits rather than hidden. |
| RLS validates the *claim*, not entitlement to the tenant | Entitlement is an application control (A09 middleware); restated as residual risk R1 in C04 §15. |

#### Dependencies

- **Package A:** `ADR-P0.6-A-001` (one platform, shared schema family), `ADR-P0.6-A-006` (distinct
  user/organization/tenant/workspace/team concepts).
- **Package B:** `ADR-P0.6-B-006` (tenant-per-organization 1:1 plus personal tenants); `B09` §3, §4.1,
  §10; `B11` (access boundaries); `B16` (ADR register).
- **Other Package C ADRs:** `C-001` (baseline creates roles before policies); `C-003` (`tenant_id` exists
  on every aggregate and cross-aggregate FKs are tenant-composite, so FK checks cannot cross tenants);
  `C-005` (authoritative lease columns `claimed_at`/`claimed_by`/`locked_until`, `claim_batch` return
  shape, `attempts`/`next_attempt_at`); `C-007` (audit immutability is privilege **and** trigger — this ADR
  supplies the privilege layer); `C-008` (audit/retention policy objects that the auditor read touches).

#### Traceability

| Source | ID | Requirement | How this ADR satisfies it |
|---|---|---|---|
| Principles | RP-002 | Multi-level market audience incl. solo realtors | First-class `INDEPENDENT_REALTOR` personal tenant, same RLS guarantees |
| Principles | RP-017 | Security and tenant isolation, zero cross-tenant leakage | Kernel-enforced policy pair, forced RLS, CI conformance gate |
| Principles | RP-018 | End-to-end traceability | Attributed audit rows, tenant-scoped audit read |
| Mandated finding | `F-MED-01` | Uniform isolation for independent realtors | Personal-tenant type with schema-enforced 1:1 shape |
| Package B | `B09` §3, §4.1 | Tenant ownership of all record types | `tenant_id NOT NULL` everywhere; global identity tables stated as global |
| Package B | `B09` §10 | One sanctioned cross-tenant audit read | `platform_auditor` policy, bounded and justified |
| Package B | `B11` | Access boundaries → RLS expectations | Role matrix and policy pair realise the boundaries |
| Invariants | `INV-005`, `INV-047`, `INV-070`, `INV-071` | Org↔tenant 1:1; automation respects tenant bounds; audit immutable; audit references a tenant | Tenancy constraints in §2.1; tenant-composite policies; audit NOT NULL tenant + append-only |
| ADR matrix | `C16` RP-002, RP-017 rows | ADR reference for tenancy and isolation principles | This ADR is the governing decision for those rows |

#### Verification criteria (NOT EXECUTED)

**None of the following has been executed.** No PostgreSQL instance was contacted; no scenario was run.
The pre-R1 scenarios that asserted success are exactly what these tests replace.

| # | Test to execute | Pass condition | Status |
|---|---|---|---|
| V1 | As `app_runtime` with **no** bound context, `SELECT count(*) FROM app.deals` | Raises SQLSTATE `42501` with the `app.current_tenant_id is not set` message — not 0 rows | **NOT EXECUTED** |
| V2 | Bind tenant A, insert/select deals; bind tenant B, select | A sees only A rows, B only B; `INSERT` with `tenant_id = B` while bound to A raises `42501` | **NOT EXECUTED** |
| V3 | Run the C04 §6.3 conformance gate over `app` | Every relation: `rls_enabled`, `rls_forced`, `permissive_policies >= 1`, `restrictive_policies >= 1` | **NOT EXECUTED** |
| V4 | Bound to tenant A, `SELECT` audit rows written for tenant B; then `UPDATE`/`DELETE` any audit row | Zero B rows visible; `UPDATE`/`DELETE` raise `42501 permission denied` (privilege, before RLS) | **NOT EXECUTED** |
| V5 | As `app_runtime`, `UPDATE outbox.outbox_events SET status='PUBLISHED'` and `DELETE FROM outbox.outbox_events` | Both raise `42501`; `INSERT` of an event for the bound tenant succeeds and the shape guard forces `PENDING`/`attempts=0` | **NOT EXECUTED** |
| V6 | As `outbox_publisher`, `SELECT * FROM outbox.outbox_events`; then `SELECT * FROM outbox.claim_batch(10, 60)` | Direct select raises `42501`; `claim_batch` returns rows belonging to ≥2 tenants | **NOT EXECUTED** |
| V7 | Claim a batch, terminate the claiming connection, wait past `locked_until`, run the reclaim sweep, re-claim | The abandoned rows return to `PENDING` (or `DEAD_LETTER` at 5 attempts) and are delivered; no row remains stuck in `PROCESSING` | **NOT EXECUTED** |
| V8 | As `app_runtime`, `TRUNCATE app.deals` | Raises `42501` (no `TRUNCATE` privilege) and no rows are removed | **NOT EXECUTED** |

---

### ADR-P0.6-C-003: Table-per-Aggregate Persistence with Identity-Only, Tenant-Composite Foreign Keys

**Status:** PROPOSED (R1, 2026-11-22) — not approved.

#### Context

Package B defines 27 aggregates as strict transactional consistency boundaries (`B04`, `B15`) and
distinguishes six core concepts (`B03`, `ADR-P0.6-A-006`). The platform is a modular monolith
(`ADR-P0.6-A-005`): modules are separated logically, not by network, and are expected to be extractable
later without rewriting business code. The pre-R1 catalog also violated its own cascade rule in one place
(Document → ExtractedData `ON DELETE CASCADE`, `PC-PI-05`), which is the defect class this ADR exists to
make impossible to argue about.

#### Problem

Should persistence follow the aggregate boundary (many narrow tables, explicit identity references) or the
object graph (wide tables, navigation by FK, cascades everywhere)? The choice governs lock scope, cascade
safety, whether a legal/financial record can be destroyed by a neighbour's delete, and whether the
database can prevent a child row from referencing a parent in another tenant — because foreign-key checks
run as the constraint owner and bypass RLS (C04 §4.4).

#### Decision

1. **One table per aggregate root**, named by the C02 §4 convention, with PK `<singular_table>_id`.
2. **Owned child entities live in tables coupled to their root** and use `ON DELETE CASCADE`: they share
   the root's transaction and lifecycle. Cascade is permitted **only** inside one aggregate boundary.
3. **Every cross-aggregate reference is identity-only**: a UUID column with
   `FOREIGN KEY ... ON DELETE RESTRICT` (or `NO ACTION`). No cross-aggregate `CASCADE` exists anywhere,
   including Document → ExtractedData, which is cross-aggregate by `ADR-P0.6-B-007` and must be `RESTRICT`.
4. **Tenant-scoped cross-aggregate FKs are tenant-composite**: `FOREIGN KEY (tenant_id, other_id)
   REFERENCES other(tenant_id, other_id)`, with a supporting unique index on the referenced pair, so a
   child row cannot point at a parent in a different tenant even though the RI check bypasses RLS.
5. **No cross-aggregate database locks and no two-phase commit.** Coordination between aggregates is
   event-driven through the outbox (`C-005`); a multi-aggregate transaction may exist only inside one
   database transaction with ascending lock order, and it must still allocate outbox sequences in
   ascending `aggregate_id` order (C08 §2.3).
6. **`version INT NOT NULL DEFAULT 1`** on every mutable root, as the optimistic-concurrency token
   (`C15 §3.3`); immutable aggregates (ledger, audit) carry no version bump semantics.

#### Rationale

The aggregate boundary is the only boundary at which the domain guarantees consistency without
distributed coordination. Persisting along it keeps every write inside one aggregate's row set, which
keeps lock scope small and removes cross-aggregate deadlock cycles by construction. `RESTRICT` is the
correct default across boundaries because a deal referencing a property must not silently delete the
property, and a financial obligation must not vanish because a document was removed. Tenant-composite FKs
close the one hole that RLS cannot close.

#### Alternatives considered

| # | Alternative | Trade-off |
|---|---|---|
| A | **Table-per-aggregate, identity-only cross-aggregate FKs, tenant-composite keys (SELECTED)** | Small lock scope, clear ownership, extraction-ready; costs joins for reporting, 27+ root tables plus children, and `RESTRICT` means deletion needs explicit lifecycle orchestration. |
| B | One wide "entity" table with a type discriminator (single-table inheritance across domains) | One table, no joins, trivial cross-domain queries; costs the loss of the consistency boundary, per-aggregate constraints (a CHECK cannot depend on type-specific columns cleanly), nullable-column sprawl, and `B04`'s 27 aggregates become a `type` value — the aggregate catalog stops being expressible. |
| C | Object-graph persistence: FKs everywhere with `ON DELETE CASCADE`, navigation through relations | Simplest application model and least code; costs cross-boundary cascade deletes — a property delete cascading into deals, documents and financial intents. This is the defect recorded as `PC-PI-05` and it contradicts `ADR-P0.6-B-007` and `RP-008`. |
| D | One schema per aggregate (`deal.*`, `document.*`) inside the same database | Strong naming/ownership signal and per-module grants; costs cross-aggregate joins across schemas, 27× migration and privilege surface, and no isolation benefit because tenancy is row-level (`C-002`), not schema-level. |

#### Rejected alternatives and why

- **B (wide entity table) — rejected.** A discriminator column cannot express 27 different invariant sets;
  the constraints that carry the business rules (deal stage machine, document lifecycle, ledger
  balance) become application checks. It also violates `RP-003`'s uniform-typing intent in the opposite
  direction: uniformity bought with nullability.
- **C (cascade everywhere) — rejected.** It makes deletion a cross-domain operation with no review point:
  one `DELETE` can destroy accounting records. `B05`'s invariants and `RP-008` require the opposite. The
  pre-R1 catalog's single violation is proof that "we will be careful" is not a control.
- **D (schema-per-aggregate) — rejected.** It adds migration and grant fan-out with no isolation gain,
  and it makes the C04 §6.2 catalogue-driven RLS application harder to reason about (the loop is scoped to
  `app`). Any future module extraction is a service-boundary question, not a schema-boundary one.

#### Consequences

**Positive.** Writes stay inside one aggregate's row set, so contention is local and deadlock cycles across
aggregates are removed by design. Ownership is unambiguous: one table, one aggregate, one lifecycle.
Cross-aggregate references are explicit and auditable in the catalogue. Extraction into a service later
requires changing references, not the data model. Tenant-composite FKs close the RI bypass.

**Negative.** Reporting needs joins or read models; a naive dashboard query touches five tables.
`RESTRICT` means user-facing deletion flows must be orchestrated (soft delete first, purge later), which is
application work. The 27 root tables plus ~40 child tables produce a large baseline (see `C-001`).
Composite FKs require an extra unique index per referenced aggregate and widen child tables by one column.
`C05 §3.4` currently still shows the violating `CASCADE` for Document → ExtractedData; this ADR is
governing and that section must be corrected (`PC-PI-05` remains open in C05).

#### Trade-offs accepted

| Accepted cost | Why it is acceptable |
|---|---|
| More tables and more joins | The consistency boundary is worth more than join ergonomics; read models are Package D's problem, and partitioning/reporting views can absorb it. |
| `RESTRICT` forces orchestrated deletion | Deletion of a referenced aggregate is a business event that deserves orchestration and an audit trail, not a cascade. |
| Composite `(tenant_id, id)` FKs duplicate the key | One extra column and index per aggregate is cheap insurance against the one isolation hole RLS cannot see. |
| No cross-aggregate DB locks / no 2PC | Eventual consistency is already the contract in `B08`; 2PC would be a new distributed-systems dependency for a monolith. |

#### Dependencies

- **Package A:** `ADR-P0.6-A-005` (modular monolith, not premature microservices),
  `ADR-P0.6-A-006` (distinct core concepts incl. workspace/ownership).
- **Package B:** `ADR-P0.6-B-003` (aggregates independent of ORM models), `ADR-P0.6-B-007`
  (Document ≠ ExtractedData, hence `RESTRICT`); `B04` (27 aggregates), `B15` (aggregate boundaries),
  `B16`.
- **Other Package C ADRs:** `C-001` (baseline creates the tables); `C-002` (`tenant_id` and the
  composite-key rationale for FK/RLS interaction); `C-005` (event-driven cross-aggregate coordination);
  `C-006` (uniqueness must survive soft delete, which is why deletion is soft by default).

#### Traceability

| Source | ID | Requirement | How this ADR satisfies it |
|---|---|---|---|
| Principles | RP-003 | Unified data model and conventions | One table per aggregate under C02 §4 naming/PK rules |
| Principles | RP-004, RP-005, RP-006 | CRM, property, deal lifecycle structures | Aggregates A-4..A-8 persisted as their own roots with owned children |
| Principles | RP-016 | Business-domain extensibility | Identity-only references make later extraction a wiring change |
| Package B | `B04` (27 aggregates) | Aggregate catalog and ownership boundaries | 27 root tables, children bound to their root only |
| Package B | `B15` | Aggregate boundaries as consistency boundaries | Cascade permitted only inside one boundary |
| Package B | `ADR-P0.6-B-007` | Document and ExtractedData are separate aggregates | Cross-aggregate FK must be `RESTRICT`, never `CASCADE` |
| Invariants | `INV-005`, `INV-020`, `INV-023`, `INV-037` | 1:1 org↔tenant; listing→property; deal completeness; one ledger entry per intent | Expressed as FKs/unique keys on the owning aggregate, with cross-aggregate ones `RESTRICT` |
| ADR matrix | `C16` RP-003/004/005/006/016 rows | ADR reference for structural principles | This ADR is the governing decision for those rows |

#### Verification criteria (NOT EXECUTED)

**None of the following has been executed.** No DDL was applied; no catalogue was inspected.

| # | Test to execute | Pass condition | Status |
|---|---|---|---|
| V1 | Catalogue query over `pg_constraint` for all FKs crossing an aggregate boundary (`confdeltype`) | Every cross-aggregate FK is `'r'` (RESTRICT) or `'a'` (NO ACTION); **zero** `'c'` (CASCADE) across boundaries | **NOT EXECUTED** |
| V2 | Insert a document + extracted data, then `DELETE` the document | Raises `23503` (still referenced) instead of silently deleting extraction history | **NOT EXECUTED** |
| V3 | Delete an aggregate root that has owned children | Children are removed by cascade within the boundary; no orphan rows remain | **NOT EXECUTED** |
| V4 | Bound to tenant A, insert a child row whose `tenant_id = A` but whose parent id belongs to tenant B | Raises `23503` on the composite FK (proves the RLS bypass hole is closed) | **NOT EXECUTED** |
| V5 | Cross-check the 27 root tables in `pg_class` against `B04` aggregate IDs A-1..A-27 | 27/27 present, each mapped to exactly one aggregate; no table serves two roots | **NOT EXECUTED** |

---

### ADR-P0.6-C-004: Hybrid Extracted Data Persistence (Typed Columns + Validated JSONB + Field Items)

**Status:** PROPOSED (R1, 2026-11-22) — not approved.

#### Context

`F-MED-B01` requires Package C to evaluate and design hybrid persistence for extracted document data:
strongly typed relational columns for canonical identifiers and critical business values, and validated
JSONB for variable OCR payloads. Russian transaction documents (`ДКП`, `ДДУ`, `ЕГРН` extracts) share a small
set of statutory identifiers and vary widely in the rest of their clauses (`B12`, `ADR-P0.6-A-002`). The
pre-R1 design has three known weaknesses recorded by review: JSONB "validation" is object-ness only
(`PC-OS-01`), an unguarded `::numeric` cast can abort a whole extraction (`PC-OS-02`), and the field-item
tier lacks its own uniqueness/CHECK/index (`PC-OS-03`).

#### Problem

Where should a field live? If everything is typed, every new document form is a migration. If everything is
JSONB, no query can rely on a type, no invariant can be expressed, and OCR noise becomes committed truth.
The design has to answer, per field class, "typed, semi-structured, or per-field evidence", and it must be
able to reject a malformed value without destroying the extraction it belongs to.

#### Decision

1. **Tier 1 — typed relational columns** for the canonical identifiers the business actually queries and
   constrains: `cadastral_number`, `transaction_price`, `seller_inn`, `buyer_inn`, `contract_date`,
   `notary_registration_number` (and the `B12`-mandated `inn`/`kpp`/`ogrn` where applicable), each with a
   format `CHECK` and typed SQL type.
2. **Tier 2 — validated `JSONB`** (`extracted_fields_payload`) for the exhaustive, form-specific
   extraction, guarded by `CHECK (jsonb_typeof(...) = 'object')` plus a per-`document_type`
   required-key/shape validation executed in a validation function. Numeric coercion out of JSONB is
   **savepoint-protected** or pre-validated by regex, so a malformed OCR value produces a field-level
   error, never a transaction abort.
3. **Tier 3 — `app.extracted_field_items`** for OCR evidence: one row per field with bounding box,
   per-field confidence and the raw string, keyed to the extraction record and unique per
   `(extracted_data_id, field_key)`.
4. **Confidence bounds are constraints**, not conventions: `confidence_score` in `[0,1]` on both the
   record and the field items; a record below the review threshold cannot be approved without a
   reviewer (`INV-032`, C07 §4.1).
5. **Canonical-column synchronisation is derived, not authoritative-by-convention**: the sync trigger
   populates tier-1 columns from tier-2 payload, and a conflict between them is a reviewable error state,
   not a silently overwritten value.
6. **Physical extraction never mutates an approved record**: approved extractions are append-only and
   corrected by a new record referencing the superseded one.

#### Rationale

Typed columns are what the invariants and the query patterns need: `INV-017` (one cadastral reference),
`INV-040` (one active tax regime), deal and property lookups by number. JSONB is what the *form variance*
needs, and it is safe exactly to the degree the application cannot commit unstructured noise into it.
The three-tier split keeps evidence (tier 3) separate from interpretation (tiers 1–2), which is what makes
the review gate meaningful: a reviewer approves a field, not a blob.

#### Alternatives considered

| # | Alternative | Trade-off |
|---|---|---|
| A | **Three tiers: typed columns + validated JSONB + field items (SELECTED)** | Queryable, constrainable, form-extensible, reviewable per field; costs a sync path between tiers, three tables per extraction, and validation logic that must be maintained per document type. |
| B | Pure JSONB (single payload column, no typed columns) | One column absorbs any form with zero migrations; costs the loss of every constraint (`INV-017` becomes unenforceable), GIN-index-dependent queries, and no type safety on money/dates — the exact failure `PC-OS-01` records. |
| C | Pure relational (a column, or a table per document form, for every clause) | Full type safety and constraint power; costs a migration per form variant and a schema that cannot absorb the next ДДУ amendment without a release; OCR fields that the business never queries still get columns. |
| D | External document store (object storage / search index) with a pointer in PostgreSQL | Elastic field search and unlimited payload size; costs loss of transactional coupling to the aggregate, a second consistency domain inside one transaction, and no database-enforceable invariant on extracted values. |

#### Rejected alternatives and why

- **B (pure JSONB) — rejected.** "Validated JSONB" was the mandate; object-ness is not validation. With no
  typed columns, `INV-017` and the money invariants have no physical enforcement point, and every consumer
  must know the payload grammar. Index-only querying also makes the review gate's confidence comparison a
  JSON extraction per row.
- **C (pure relational) — rejected.** It converts form variance into release cadence, which is a product
  constraint, not a technical one: the business must be able to ingest a new document form before the next
  migration window.
- **D (external store) — rejected.** The extraction result must be transactionally consistent with the
  document aggregate and with the audit trail (`C-007`); a pointer into a second store reintroduces
  dual-write, the hazard `C-005` exists to remove.

#### Consequences

**Positive.** Transactional queries run on typed, indexed columns; new document forms need no DDL; each
extracted value has citable OCR evidence with a confidence score; the review gate (`INV-032`) is
enforceable; a malformed OCR value cannot abort an extraction transaction.

**Negative.** Three tables per extraction and a synchronisation trigger that must be maintained and tested;
validation logic per `document_type` is code the database cannot fully own; the sync path is a source of
divergence that must be monitored; tier-3 row counts grow with field count (10–40× the record count) and
need their own index strategy. **Open:** `C07` as published still validates object-ness only and still
contains an unguarded cast (`PC-OS-01`, `PC-OS-02`, `PC-OS-03`). This ADR records the required depth; the
verification criteria below will fail against unmodified C07 DDL, which is precisely why approval is gated
on execution rather than on prose.

#### Trade-offs accepted

| Accepted cost | Why it is acceptable |
|---|---|
| Sync trigger between tiers 1 and 2 | Alternatives are either no invariant (pure JSONB) or a migration per form (pure relational). |
| Validation lives partly in application/function code | The database enforces *shape* and *bounds*; semantic validation of a Russian contract is not expressible as a CHECK. |
| Larger row volume in tier 3 | Evidence per field is the point; the table is narrow and append-only, and is indexed by extraction + field key. |

#### Dependencies

- **Package A:** `ADR-P0.6-A-002` (Russian market focus — identifier set and form variance are Russian-specific).
- **Package B:** `ADR-P0.6-B-007` (Document ≠ ExtractedData — hence `RESTRICT` across the boundary and a
  separate root); `B12` (Russian domain fields); `B05` (`INV-017`, `INV-032`).
- **Other Package C ADRs:** `C-003` (aggregate boundary and identity-only reference to Document);
  `C-006` (uniqueness of cadastral/INN keys under soft delete); `C-007` (approved extractions are
  append-only and audited).

#### Traceability

| Source | ID | Requirement | How this ADR satisfies it |
|---|---|---|---|
| Mandated finding | `F-MED-B01` | Hybrid: typed columns for canonical identifiers, validated JSONB for variable data | Three-tier decision, tier 1 typed and constrained, tier 2 validated |
| Principles | RP-007 | Document management and intelligence | Extraction persisted as its own aggregate with evidence |
| Principles | RP-009 | Russian legal/regulatory alignment | Typed `cadastral_number`, `inn`, `contract_date`, `notary_registration_number` |
| Package B | `B12` | Russian field conventions | Column types and format CHECKs follow B12 |
| Invariants | `INV-017`, `INV-032` | One cadastral reference; low-confidence extraction requires review | Typed column + partial unique index (`C-006`); confidence CHECKs + review gate |
| ADR matrix | `C16` RP-007 row | ADR reference for document intelligence | This ADR is governing |

#### Verification criteria (NOT EXECUTED)

**None of the following has been executed.**

| # | Test to execute | Pass condition | Status |
|---|---|---|---|
| V1 | Insert a `ДКП` fixture and read tier-1 columns back | `cadastral_number`, `transaction_price`, `contract_date` populated and typed; no manual application parsing | **NOT EXECUTED** |
| V2 | Insert a `cadastral_number` with an invalid format | Raises `23514` (CHECK), row not stored | **NOT EXECUTED** |
| V3 | Insert `extracted_fields_payload` as a JSON array/string | Raises `23514` (`jsonb_typeof = 'object'`) | **NOT EXECUTED** |
| V4 | Insert a payload whose `transaction_price` is `"12 500 000 руб."` (non-castable) | The extraction transaction **commits**; the field is flagged/rejected at field level; no `22P02` abort of the whole extraction | **NOT EXECUTED** |
| V5 | Insert field items with `confidence_score` = 1.5 and duplicate `(extracted_data_id, field_key)` | First raises `23514`; second raises `23505` | **NOT EXECUTED** |
| V6 | `EXPLAIN (ANALYZE)` a lookup by `cadastral_number` and a lookup by a tier-3 field key | Index scan on the typed/partial index; no sequential scan of `extracted_data_records` at fixture scale | **NOT EXECUTED** |

---

### ADR-P0.6-C-005: Partitioned Transactional Outbox with Enforced Event Identity, Per-Aggregate Ordering and Lease-Based Reclaim

**Status:** PROPOSED (R1, 2026-11-22) — not approved.

#### Context

`F-MED-B02` mandates a centralized outbox with partitioning driven by workload, tenant isolation and
retention, plus **reliable** transactional event publication. `B07` publishes ~100 event types and requires
"exactly one outbox event per subscriber-relevant state change" (§8) and per-aggregate ordering with no
cross-aggregate ordering (§7); `B08` routes all cross-domain consistency through this channel. The pre-R1
design got two hard things right — the partitioned PK and `FOR UPDATE SKIP LOCKED` — and four things
wrong: no lease, so a crashed publisher stranded events (`PC-OS-04`); an unenforceable "unique `event_id`"
claim (`PC-OS-05`); per-aggregate ordering asserted but not constructed (`PC-OS-06`); and retries counted
at claim with no backoff (`PC-OS-07`).

#### Problem

The outbox is the platform's write-amplification centre and its reliability claim is contractual. Four
questions must be answered in a way PostgreSQL can *enforce*, not merely permit: (a) what guarantees row
identity on a `RANGE (occurred_at)`-partitioned table; (b) how is `event_id` made globally unique when a
unique index on the partitioned table cannot express it; (c) how is per-aggregate order made identical to
commit order; (d) how does a crashed publisher stop being a permanent event loss?

#### Decision

1. **Storage topology:** `outbox.outbox_events`, `PARTITION BY RANGE (occurred_at)`, monthly partitions
   plus an explicitly empty `DEFAULT` safety partition. Retention is `DETACH`/`DROP` of whole partitions,
   never row `DELETE`, with every action recorded in `outbox.partition_maintenance_log`.
2. **Row identity, not event identity:** `PRIMARY KEY (occurred_at, event_id)`. This is the strongest
   legal constraint on this partitioned table and is documented as *row* identity (§1.3). The package
   makes no claim that `event_id` is unique in `outbox_events`, because PostgreSQL rejects
   `UNIQUE (event_id)` on a partitioned table that does not include the partition key.
3. **Global event identity is enforced in a side table:** `outbox.event_dedup (event_id UUID PRIMARY KEY,
   occurred_at, produced_at)`, deliberately **not** partitioned, written in the same transaction as the
   event via `INSERT ... ON CONFLICT (event_id) DO NOTHING RETURNING event_id`, with the outbox insert
   chained to that result. Zero rows returned ⇒ no outbox row. No FK to the partitioned table (it would
   block partition detach and force composite keys).
4. **Per-aggregate ordering by construction:** `outbox_events.aggregate_seq BIGINT NOT NULL` allocated from
   `outbox.aggregate_sequences (aggregate_id PK, last_seq)` through `INSERT ... ON CONFLICT (aggregate_id)
   DO UPDATE SET last_seq = s.last_seq + 1 RETURNING s.last_seq`, which takes an exclusive row lock. That
   yields: no duplicates, no gaps (same transaction as the insert), and order identical to commit order
   (writer *n+1* blocks until writer *n* commits). Ordering is never derived from `occurred_at` or
   `event_version`; `event_version` is a semver payload-schema version (`VARCHAR(16)`), not a counter.
5. **Lease-based claim and expired-lease reclaim:** the state machine is
   `PENDING → PROCESSING (leased) → PUBLISHED`, with `claimed_at`, `claimed_by`, `locked_until`
   (`ck_outbox_lease_matches_status`: a row is leased exactly while `PROCESSING`). The poll predicate is the
   union `(status='PENDING' AND next_attempt_at <= now()) OR (status='PROCESSING' AND locked_until < now())`.
   A single-instance reclaim sweep (transaction-scoped advisory lock) returns expired leases to `PENDING`
   with backoff, or dead-letters them at the attempt ceiling. Recovery latency is stated as *bounded by
   `lease_seconds + backoff`* — the pre-R1 "immediate failover" claim is withdrawn.
6. **Attempts and backoff are failure-based:** `attempts` increments **only** on an explicit failure or an
   abandoned lease, never on a clean claim (`ck_outbox_attempts` bounds it to 0..5). Retry delay is
   `LEAST(5s * 2^attempts, 1h)` written to `next_attempt_at`, with jitter applied at the edge so a batch
   failure does not re-enter as a thundering herd. At 5 failed attempts the row becomes `DEAD_LETTER` and a
   copy row is written to `outbox.outbox_dead_letter` **in the same statement**, `status` being the single
   source of truth and the archive being one-way.
7. **Ack is fenced by `claimed_by`** and is naturally idempotent (0 rows updated on a duplicate ack). The
   fence is deliberately weak: a false-positive ack would lose an event, a duplicate publish is already
   permitted by at-least-once.

#### Rationale

Partitioning is mandated, and partitioning is what makes retention metadata-only. Under that constraint,
event identity and per-aggregate ordering *cannot* live on the event table, so they live in two narrow,
non-partitioned tables — one row per event id, one row per aggregate. This is the only arrangement that
satisfies all three requirements at once: partitioning retained, identity enforced by the database, order
equal to commit order. The lease is what converts "at-least-once" from an aspiration into a recovery path
with a bounded latency.

#### Alternatives considered

| # | Alternative | Trade-off |
|---|---|---|
| A | **Partitioned log + `event_dedup` + `aggregate_sequences` + lease (SELECTED)** | All three guarantees enforced, retention metadata-only; costs one narrow table per aggregate, +1 heap tuple and +2 index entries per event on the producer path, and a second write target in the producing transaction. |
| B | Non-partitioned `outbox_events` with `event_id` as PK (global uniqueness native, partitioning abandoned) | Textbook dedup (`ON CONFLICT (event_id)`) and the simplest identity story; costs mandated partitioning, retention by `DELETE`+`VACUUM` on the table the dispatcher polls, unbounded bloat, and random-UUID index scatter at 10⁸ rows. |
| C | Application-only dedup (Redis `SETNX` / pre-`SELECT`), no database constraint | Zero database cost; costs check-then-act races under `READ COMMITTED` (two instances both insert), a second datastore written outside the transaction (dual write — the hazard the outbox exists to remove), and silent duplicates on Redis eviction. |
| D | Change-data-capture from the database log (logical replication / Debezium) instead of an outbox table | No producer-side write cost and no poller; costs a second moving system on the critical path, ordering and filtering expressed outside the database, payload construction from row images (not domain events), and loss of the in-transaction dedup gate. Promptly reintroduces "publish a payload you did not model". |
| E | Claim without a lease (row lock only), relying on lock release on disconnect | Simplest possible claim; **this is the pre-R1 design** and it strands rows in `PROCESSING` forever (`PC-OS-04`): the lock is released, the status is not. |
| F | Retain by row `DELETE` on a partition-less table with an `archived` flag | One table, no partition management; costs the poll index degrading over the entire history and retention becoming a `DELETE` storm on the hottest table. |

#### Rejected alternatives and why

- **B (non-partitioned) — rejected.** It solves identity by abandoning the mandated storage topology and
  converts retention into a maintenance hazard on the dispatch path. Additionally a UUIDv4 PK scatters
  inserts across the whole index (write amplification), which is the opposite of what a write-amplification
  centre needs.
- **C (application dedup) — rejected.** A uniqueness invariant enforced nowhere is a comment. `B07 §8`
  requires exactly one event per subscriber-relevant state change, and the concurrent case is the only case
  that matters.
- **D (CDC) — rejected.** It would replace a database-enforced transactional contract with a second
  system's configuration surface, and it cannot dedupe a *command* (it only sees committed rows). It is
  also incompatible with the in-process bus implied by `ADR-P0.6-A-005`.
- **E (lock-only claim) — rejected.** Proven defective: crash between claim-commit and publish leaves
  `PROCESSING` rows no query re-selects. A lease plus an explicit reclaim predicate is the minimum fix.
- **F (row delete retention) — rejected.** Contradicts the mandated partitioning and makes the poll
  predicate scan history.

#### Consequences

**Positive.** A committed event cannot be silently lost while its partition is retained; a crashed
publisher recovers within `lease_seconds + backoff`; a retried command cannot create a second event; a
consumer has a monotonic, gapless per-aggregate token to order and dedupe on; retention is a metadata
operation that never touches the poll path; dead letters survive partition drops; `status` is a single
source of truth.

**Negative.** Per-aggregate throughput is bounded by one aggregate's commit latency (a single row lock on
`aggregate_sequences`) — acceptable because aggregates are single-threaded by definition, but it is a real
ceiling. Multi-aggregate transactions must allocate sequences in ascending `aggregate_id` order or deadlock
(`40P01`). The producer path pays an extra tuple and two index entries per event. No global ordering exists
and consumers must not assume it. Dedup is bounded by its retention window: a replay older than the window
is re-accepted, so consumer idempotency remains mandatory. The ack fence is weak by choice.

#### Trade-offs accepted

| Accepted cost | Why it is acceptable |
|---|---|
| Identity and ordering live in side tables, not on the event row | Partitioning is mandated and makes on-table uniqueness impossible; a narrow table per event / per aggregate is the cheapest correct form. |
| Per-aggregate lock serialises writers of one aggregate | Domain aggregates are single-threaded by boundary definition; contention is one narrow row, not the log. |
| Attempt ceiling of 5 with ≤1 h backoff | Bounded recovery and no poison-pill loop; a genuinely broken consumer is a dead-letter triage task, not an infinite retry. |
| Weak ack fencing (worker id, no per-claim token) | A duplicate publish is permitted by at-least-once; a lost event is not. The weaker fence never loses an event. |

#### Dependencies

- **Package A:** `ADR-P0.6-A-005` (modular monolith — the dispatcher may be in-process today and out of
  process later without changing this contract).
- **Package B:** `ADR-P0.6-B-004` (outbox as mandatory constraint); `B07` §4, §5, §7, §8 (envelope,
  semver `event_version`, ordering split, exactly-one-event); `B08` (consistency routing); `B15`
  (handoff contract).
- **Other Package C ADRs:** `C-001` (baseline creates schemas, tables, partitions and indexes in order);
  `C-002` (RLS on the outbox and the `outbox_definer` publisher path — this ADR supplies the columns and
  functions that path operates on); `C-003` (events are produced inside the aggregate's transaction);
  `C-006` (events are never soft-deleted; retention is partition-based, not `deleted_at`-based).

#### Traceability

| Source | ID | Requirement | How this ADR satisfies it |
|---|---|---|---|
| Mandated finding | `F-MED-B02` | Centralized outbox, partitioning by workload/tenant/retention, **reliable** publication | Partitioned log, tenant column + RLS, lease-based reclaim |
| Principles | RP-006, RP-018 | Transaction lifecycle; end-to-end traceability | Event per state change, monotonic per-aggregate order, attributed retention log |
| Package B | `B07` §8 | Exactly one outbox event per subscriber-relevant state change | `event_dedup` PK gate in the producing statement |
| Package B | `B07` §7 | Per-aggregate ordering guaranteed; cross-aggregate not | `aggregate_seq` allocated under a row lock; no global order claimed |
| Package B | `B07` §5 | `event_version` is a semver schema version | `VARCHAR(16)` semver, explicitly not an ordering token |
| Invariants | `INV-047`, `INV-066` | Automation and tasks respect tenant scope | `tenant_id NOT NULL` on every event + tenant-scoped RLS |
| ADR matrix | `C16` RP-006/RP-018 rows | ADR reference for event traceability | This ADR is now referenced by those rows (previously unreferenced — `PC-TH-01`) |

#### Verification criteria (NOT EXECUTED)

**None of the following has been executed.** No crash test, no concurrency test, no DDL was run.

| # | Test to execute | Pass condition | Status |
|---|---|---|---|
| V1 | Produce an event, then roll back the producing transaction | Neither an `outbox_events` row nor an `event_dedup` row exists | **NOT EXECUTED** |
| V2 | Produce the same `event_id` twice (simulating a retried command) | Second producing statement inserts 0 event rows, raises nothing, and the log still holds exactly one event | **NOT EXECUTED** |
| V3 | Two concurrent producers emit 100 events for one aggregate | `aggregate_seq` values are 1..N, distinct, gapless, and in commit order | **NOT EXECUTED** |
| V4 | Claim a batch, kill the publisher before publish, wait past `locked_until`, run the reclaim sweep, re-claim | Rows return to `PENDING`, are published, `attempts` incremented by exactly 1, no row stuck in `PROCESSING` | **NOT EXECUTED** |
| V5 | Publish successfully on the first attempt | `attempts = 0` and `published_at` set (proves attempts is not a claim counter) | **NOT EXECUTED** |
| V6 | Fail one event 5 times, observing `next_attempt_at` | Delays ≈ 5 s, 10 s, 20 s, 40 s (capped at 1 h), then `DEAD_LETTER` with exactly one archive row written in the same statement | **NOT EXECUTED** |
| V7 | `ALTER TABLE outbox.outbox_events ADD CONSTRAINT u UNIQUE (event_id)` | Server rejects with "unique constraint on partitioned table must include all partitioning columns" (proves the documented impossibility claim rather than asserting it) | **NOT EXECUTED** |
| V8 | Consumer reads one aggregate's events ordered by `aggregate_seq` while producers commit concurrently | Observed order equals commit order; no gaps, no duplicates, no reordering | **NOT EXECUTED** |

---

### ADR-P0.6-C-006: Partial Unique Index Strategy for Soft-Deleted Records

**Status:** PROPOSED (R1, 2026-11-22) — not approved.

#### Context

`F-LOW-B02` mandates partial unique indexes using `WHERE deleted_at IS NULL` for soft-deleted records.
Business keys in REALTOROS are re-usable over time: a cadastral number can return to market, an INN can be
re-registered, a deal number repeats across years, a client's SNILS is one-per-person but a client record
may be archived and re-created. The pre-R1 package also carried an unresolved inconsistency: "25
soft-deletable aggregates" was asserted in three places, contradicted by the 4 aggregates in C03 that
actually declared `deleted_at`, and in tension with the ledger/audit immutability requirement
(`PC-TH-05`, `PC-OS-09`).

#### Problem

A plain `UNIQUE` constraint treats a soft-deleted row as live, so re-creating an archived entity fails — the
product behaviour customers see as "the system says this cadastral number already exists". At the same
time, applying `deleted_at` universally is impossible: soft delete is an `UPDATE`, and the ledger and audit
tables reject every `UPDATE` by trigger. Which aggregates may soft-delete, and how is uniqueness expressed
so that restore and re-creation both behave?

#### Decision

1. **Every domain uniqueness constraint on a soft-deletable table is a partial unique index**
   `... WHERE deleted_at IS NULL` (plus `AND <key> IS NOT NULL` where the key is optional), never a plain
   `UNIQUE` constraint.
2. **The soft-deletable set is enumerated once, in C02 §4.1, and applied consistently**: 21 aggregates carry
   the full audit/lifecycle mixin (`deleted_at`, `version`); 6 immutable/append-only aggregates are
   explicitly **exempt** (`A-12` ledger, `A-14` compliance results, `A-15` risk scores, `A-22` metrics,
   `A-23` notifications, `A-27` audit). Any artifact stating a different count is wrong and defers to
   C02 §4.1.
3. **Tenant-scoped business keys include `tenant_id` in the index** (`(tenant_id, deal_number)`,
   `(tenant_id, snils)`, `(tenant_id, inn)`); genuinely global keys (`public.users.email`,
   `app.organizations.inn` where the business rule is national) do not.
4. **Restore is a uniqueness event**: un-deleting a row re-enters it into the partial index, so a restore
   that collides with a live row must fail — the application resolves the conflict explicitly rather than
   the database silently allowing two active rows.
5. **Immutable aggregates are never soft-deleted**; their key uniqueness is a plain constraint on an
   append-only table, and correction is by reversal/supersession, not by delete (`C-007`).

#### Rationale

A partial unique index encodes exactly the business rule "unique among live records", which is what the
domain actually means; a plain constraint encodes "unique among all records ever", which the domain never
means. Enumerating the soft-deletable set once converts a repeated ambiguity into a single reviewable
table, and exempting the immutable aggregates resolves the contradiction with `C-007` before it becomes a
runtime trigger conflict.

#### Alternatives considered

| # | Alternative | Trade-off |
|---|---|---|
| A | **Partial unique indexes `WHERE deleted_at IS NULL`, enumerated soft-delete set, immutable aggregates exempt (SELECTED)** | Matches the business rule and survives archive/re-create; costs one index per business key (write cost), and an index that must be re-created whenever the predicate changes. |
| B | Plain `UNIQUE` constraints plus hard `DELETE` for "archived" records | Simplest indexing and no predicate to maintain; costs the loss of the archival trail and of referential continuity — deleting a property that a historical deal references becomes impossible or destructive, and audit attribution loses its subject. |
| C | Archive table per aggregate (move row to `*_archive` on delete) | Clean live tables with plain constraints; costs doubling the table count, cross-table referential integrity, and a move operation that is a write on both sides — plus every query that needs history must union two tables. |
| D | Nullable "unique key" surrogate rewritten on delete (e.g. append a timestamp to the key) | Keeps plain constraints and a single table; costs mutating business data to encode lifecycle (the archived row no longer holds the real cadastral number), which corrupts reporting and breaks the audit claim that a stored value is what was observed. |

#### Rejected alternatives and why

- **B (hard delete) — rejected.** `RP-018` and `C-007` require the record and its audit trail to persist;
  hard-deleting a referenced aggregate also collides with `C-003`'s `RESTRICT` rule, turning deletion into a
  cascade decision this package has already refused.
- **C (archive tables) — rejected.** It doubles the schema for a feature a predicate solves, and the "move"
  is itself a delete plus an insert across a boundary no transaction can make atomic with the audit row's
  subject reference.
- **D (key rewriting) — rejected.** It destroys the meaning of stored data to satisfy an index. A cadastral
  number that mutates on archive cannot be reported on, and a reviewer cannot tell an OCR error from a
  lifecycle artefact.

#### Consequences

**Positive.** Re-creating an archived entity works; uniqueness applies exactly where the business needs it;
the soft-delete set is enumerable and reviewable; the ledger/audit tables are provably free of a column that
would break their immutability triggers; restore conflicts surface as `23505` rather than as silent
duplicates.

**Negative.** Every business key carries an additional index and the write cost that implies; partial
indexes appear in `pg_indexes` with predicates that must be read to understand them (a reviewer cannot
infer the rule from the constraint name alone); changing a predicate requires `DROP`/`CREATE` on a large
table; and the 21/6 split means application code must know which aggregates have `deleted_at` — a per-table
read-path rule, not a global one.

#### Trade-offs accepted

| Accepted cost | Why it is acceptable |
|---|---|
| Index write cost per business key, per soft-deletable table | Uniqueness among live rows is a core correctness property; the indexes are also the read paths for those keys. |
| Predicate-based rules are less discoverable than constraints | C02 §4.1 is the single enumeration; C06 §2 is the index catalog; both are cited here so the rule has one home. |
| No `deleted_at` on 6 aggregates | Their immutability is a legal requirement; the loss of uniformity is the price of `INV-038`/`INV-070`. |

#### Dependencies

- **Package A:** `ADR-P0.6-A-002` (Russian key formats — cadastral/INN/SNILS are the keys this applies to).
- **Package B:** `ADR-P0.6-B-007` (Document ≠ ExtractedData — soft delete applies to Document, not to
  extraction evidence); `B05` (`INV-017`, `INV-021`, `INV-040`), `B12`.
- **Other Package C ADRs:** `C-002` (tenant-scoped predicates need `tenant_id`); `C-003`
  (`RESTRICT` makes soft delete the deletion mechanism, which is why this ADR exists); `C-007`
  (immutable aggregates are exempt from the mixin).

#### Traceability

| Source | ID | Requirement | How this ADR satisfies it |
|---|---|---|---|
| Mandated finding | `F-LOW-B02` | Partial unique indexes `WHERE deleted_at IS NULL` where applicable | Universal rule for soft-deletable tables |
| Principles | RP-003, RP-018 | Uniform model; traceability of records | Consistent enforcement + archival preservation |
| Package B | `B05` | `INV-017` cadastral, `INV-021` one active listing per channel, `INV-040` one active tax regime | All three are partial unique indexes with `WHERE deleted_at IS NULL` (C06 §2) |
| Package B | `B12` | Russian identifier formats | Key formats and tenant/global scoping per B12 |
| Invariants | `INV-017`, `INV-021`, `INV-040` | Uniqueness of the three business keys | Indexes 1, 7, 8 of C06 §2 |
| ADR matrix | `C16` RP-005 row | ADR reference for property/uniqueness | C16 RP-005 cites C-003 and C-006 |

#### Verification criteria (NOT EXECUTED)

**None of the following has been executed.**

| # | Test to execute | Pass condition | Status |
|---|---|---|---|
| V1 | Insert two properties with the same `cadastral_number`, then soft-delete the first and insert a third | Second insert raises `23505`; after the soft delete the third insert succeeds | **NOT EXECUTED** |
| V2 | Soft-delete two rows that share a business key | Both succeed (two archived rows may share a key) | **NOT EXECUTED** |
| V3 | `SELECT indexname, indexdef FROM pg_indexes WHERE indexdef LIKE '%deleted_at IS NULL%'` cross-checked against C06 §2 | Every enumerated business key has a partial unique index with the stated predicate; none is missing | **NOT EXECUTED** |
| V4 | `SELECT column_name FROM information_schema.columns WHERE table_name IN ('ledger_entries','audit_records','compliance_check_results','risk_scores','metrics','notifications') AND column_name = 'deleted_at'` | Returns zero rows (the 6 immutable aggregates carry no `deleted_at`) | **NOT EXECUTED** |
| V5 | Soft-delete row A, insert live row B with the same key, then un-delete A | Raise `23505` on the restore; no state where two live rows share the key | **NOT EXECUTED** |

---

### ADR-P0.6-C-007: Privilege-and-Trigger Immutable Ledger and Append-Only Attributed Audit Trail

**Status:** PROPOSED (R1, 2026-11-22) — not approved.

#### Context

`RP-008` and `INV-038` require posted ledger entries to be immutable, with correction by reversal; `RP-018`
and `INV-070` require audit records to be immutable and `INV-071` requires each to reference a tenant.
Russian accounting and 152-FZ/115-FZ obligations make tamper-evidence a legal requirement, not a
preference. The pre-R1 design relied on triggers alone (`PC-TS-07`), left the audit trigger unfireable
because it dereferenced `OLD.id`/`NEW.id` under a `<table>_id` PK convention (`PC-TS-06`), left
`actor_user_id` nullable with no actor set anywhere (`PC-TS-05`), and had no RLS on the audit table
(`PC-TS-02`).

#### Problem

Two record classes must be immutable, but immutability has to survive three different adversaries: a buggy
application, a compromised application credential, and a future migration that "just needs to fix one row".
A trigger alone defeats only the first two and only if the code reaches it; a privilege revocation alone
defeats only the roles it covers. Audit is worse: it must be immutable *and* readable per tenant *and*
attributable to an actor, and its writer runs as the invoker under the writer's tenant context.

#### Decision

1. **Ledger immutability is two layers plus a balance proof.** `app_runtime` holds no `UPDATE`/`DELETE` on
   `app.ledger_entries` or `app.posting_legs` (privilege layer, `42501` before any trigger fires), and
   `BEFORE UPDATE OR DELETE` triggers raise unconditionally (second layer). A **deferred constraint
   trigger** on `posting_legs` asserts `sum(DEBIT) = sum(CREDIT)` per `ledger_entry_id` at commit.
2. **Correction is reversal.** A correcting entry references the original through
   `reverses_entry_id` (self-FK) and carries `is_reversal = true`; the original is never touched. There is
   no "edit" operation anywhere in the design.
3. **Audit is append-only by privilege and by trigger.** `app_runtime` holds `SELECT` and `INSERT` on
   `audit.audit_records` and no `UPDATE`/`DELETE`; the tamper trigger remains as the second layer; RLS
   (from `C-002`) scopes reads to the tenant and denies writes to any role that is not inserting as the
   writer.
4. **Audit rows carry mandatory attribution.** `actor_type IN ('USER','SERVICE','WORKER')`,
   `actor_service_id` for non-human actors, and `ck_audit_actor_attribution`: a `USER` row must have
   `actor_user_id`; a `SERVICE`/`WORKER` row must have at least one of user or service identity.
5. **The audit trigger is PK-agnostic and runs as the invoker.** `TG_ARGV[0]` names the primary-key column
   per attached table; the id is extracted with `(to_jsonb(NEW) ->> TG_ARGV[0])::uuid`; timing is `AFTER`
   so the row describes a change that passed constraints; `SECURITY INVOKER` so the audit insert is
   evaluated against the writer's tenant; `app.require_tenant_id()` / `app.require_user_id()` make missing
   context a hard error; `tenant_id` is treated as immutable on the audited row.
6. **Retention is configuration, not a literal.** Audit partitions are detached/dropped per
   `audit.retention_policy` (C11 §6), with the statutory period unresolved (`L-006`); no number is
   hard-coded in DDL.

#### Rationale

Defence in depth is the only honest position for records with legal force: privilege removal stops every
role that was granted the right to write, the trigger stops anything that reaches the table anyway
(including a future over-broad grant), and the deferred balance constraint makes an unbalanced entry
uncommittable rather than merely discouraged. Attribution is part of immutability's purpose — an immutable
row with no actor is not evidence. Making the trigger PK-agnostic removes the single defect that made the
whole audit trail non-functional, and making it `SECURITY INVOKER` is what allows the audit table to have
RLS at all.

#### Alternatives considered

| # | Alternative | Trade-off |
|---|---|---|
| A | **Privilege revocation + trigger + deferred balance constraint; attributed append-only audit with invoker trigger (SELECTED)** | Survives bug, compromised credential and careless migration; costs a trigger per audited table, an ordering dependency (deferred constraint fires at commit), and a sync obligation between C09/C04 and the attached-table list. |
| B | Application-layer enforcement only (no triggers, no revocations) | No database objects, portable to any store; costs nothing enforceable — a `psql` session, a migration or a compromised credential rewrites history silently. Directly contradicts `INV-038`/`INV-070`. |
| C | Trigger-only immutability (pre-R1 design) | Simple and sufficient against ordinary application bugs; costs nothing against a role that keeps `UPDATE` — and `app_migrator` always does. Recorded as `PC-TS-07`. |
| D | External WORM/immutable store (object lock, append-only log service) as the system of record | Strongest tamper evidence with third-party attestation; costs a second consistency domain inside the financial transaction, network dependency on every posting, and no transactional read consistency for reporting. |

#### Rejected alternatives and why

- **B (application-only) — rejected.** The claim being made is legal tamper-evidence. An application check
  is a code path with a bypass, and the threat model includes a compromised application credential.
- **C (trigger-only) — rejected.** Leaves `UPDATE`/`DELETE` granted; the trigger becomes the only barrier,
  and the review's own evidence (`PC-TS-07`) is that this was stated as defence in depth while only one
  layer existed.
- **D (external WORM) — rejected.** Posting must be transactional with the ledger rows and the audit row;
  an external store makes every posting a distributed transaction. It also cannot serve the per-tenant
  audit read that `B09 §10` requires without a synchronisation problem.

#### Consequences

**Positive.** Posted entries cannot be altered by any runtime role; corrections have a signed, linked
reversal path; an unbalanced entry cannot commit; audit is immutable, tenant-isolated, and attributable to
a user or a named service; the audit trigger fires on every audited table regardless of PK naming; the
retention period is a data change rather than a migration.

**Negative.** Corrections require application support (a reversal UI/API), so "fix the number" becomes a
product feature. Deferred constraints mean an unbalanced entry is detected at `COMMIT`, not at the offending
`INSERT`, which complicates error mapping. Every audited table needs a trigger attachment and its PK column
name declared, so a new table can silently lack audit until attached — a checklist obligation. Audit volume
grows with every mutation (full-row JSONB snapshots), which is why partitioning is mandatory. The
`platform_auditor` cross-tenant read is unavoidable and its own access is not logged (stated gap, C04 §15
R4).

#### Trade-offs accepted

| Accepted cost | Why it is acceptable |
|---|---|
| Reversal-only correction | Legal and accounting correctness; "edit history" is the defect, not the feature. |
| Commit-time balance detection | A half-written entry must not exist even momentarily; deferral is the only way to insert legs one at a time. |
| Full-row JSONB snapshots in audit | Evidence value exceeds storage cost, and partitions make retention metadata-only. |
| Attach-per-table obligation | Enumerated in C04 §9.3; a missing attachment is a review finding, not a silent gap, because the trigger raises on `TG_NARGS < 1`. |

#### Dependencies

- **Package A:** `ADR-P0.6-A-003` (hybrid AI autonomy — human attribution of consequential actions),
  `ADR-P0.6-A-008` (AI prohibited from L5 actions such as money movement).
- **Package B:** `ADR-P0.6-B-008` (financial obligation ≠ payment execution — ledger is the obligation's
  record); `B05` (`INV-035`–`INV-038`, `INV-070`, `INV-071`); `B09` §10; `B11`.
- **Other Package C ADRs:** `C-002` (audit RLS, actor GUCs, role privileges — this ADR assumes them);
  `C-003` (ledger/posting-leg boundary and `RESTRICT` FKs); `C-004` (approved extractions are append-only);
  `C-006` (ledger and audit are exempt from `deleted_at`).

#### Traceability

| Source | ID | Requirement | How this ADR satisfies it |
|---|---|---|---|
| Principles | RP-008 | Financial accounting integrity | Immutable double-entry ledger with deferred balance proof and reversal-only correction |
| Principles | RP-018 | End-to-end traceability | Attributed, immutable, partitioned audit trail |
| Principles | RP-013 | Human control and accountability | `ck_audit_actor_attribution`; `USER` rows require a user id |
| Package B | `B05` `INV-038` | Posted entry immutable; reversal creates a correcting entry | Privilege + trigger + `reverses_entry_id` |
| Package B | `B05` `INV-070`, `INV-071` | Audit immutable; every audit record references a tenant | Append-only by privilege/trigger; `tenant_id NOT NULL` + restrictive policy |
| Package B | `B05` `INV-035`–`INV-037` | Deterministic posting; approval before posting; one entry per intent | Deferred balance constraint plus unique intent reference |
| ADR matrix | `C16` RP-008/RP-018 rows | ADR reference for accounting and traceability | This ADR is governing for both rows |

#### Verification criteria (NOT EXECUTED)

**None of the following has been executed.**

| # | Test to execute | Pass condition | Status |
|---|---|---|---|
| V1 | As `app_runtime`, `UPDATE app.ledger_entries SET amount = ...` and `DELETE FROM app.ledger_entries` | Both raise `42501 permission denied` at the privilege layer (before any trigger fires) | **NOT EXECUTED** |
| V2 | As the table owner (with RLS forced), `UPDATE app.posting_legs` | Raises the immutability exception from the trigger — proves the second layer exists independently of grants | **NOT EXECUTED** |
| V3 | Insert an entry whose debit legs ≠ credit legs, then `COMMIT` | `COMMIT` fails with the balance exception; nothing is persisted | **NOT EXECUTED** |
| V4 | `UPDATE`/`DELETE` an `audit.audit_records` row as `app_runtime` | Raises `42501`; no row changed | **NOT EXECUTED** |
| V5 | `INSERT`/`UPDATE`/`DELETE` a row in each audited table (`app.deals`, `app.organizations`, `app.memberships`, `app.financial_intents`, `app.documents`) | One audit row per operation; `entity_id` equals the table's `<table>_id` value (proves `TG_ARGV[0]`, no `record has no field "id"` error) | **NOT EXECUTED** |
| V6 | With `actor_type = 'USER'` but `app.current_user_id` unset, mutate an audited table | Raises `42501` (fail-closed) and no audit row is written; with `actor_type='WORKER'` the row is written with `actor_service_id = session_user` | **NOT EXECUTED** |
| V7 | Post entry E, then post reversal R with `reverses_entry_id = E` | Both rows persist; net balance is zero; any attempt to modify E still fails | **NOT EXECUTED** |

---

### ADR-P0.6-C-008: Enforceable Legal Validation Gates for D10/D16 (L-001…L-007)

**Status:** PROPOSED (R1, 2026-11-22) — not approved.

#### Context

`L-001`…`L-007` are unresolved specialist legal questions (152-FZ consent scope, 115-FZ reporting thresholds,
218-FZ cadastral extract evidentiary status, ГК РФ required clauses, 63-FZ signature equivalence, archival
retention period, data localisation). Owner Decision P0.6-B ruled that legal validation blocks
**implementation of regulatory domains D10 (tax/regulatory) and D16 (risk/compliance) only**, and does not
block database architecture. Package C must therefore design those domains as placeholders without
asserting unvalidated legal semantics.

The pre-R1 version of this ADR was a deferral register rather than a decision (`PC-TH-08`): it said "store
neutrally" and named `is_advisory = true` as a mitigation, but nothing in the schema prevented an
implementer from ignoring it, or from hard-coding a 115-FZ threshold as a `CHECK` in a later migration.

#### Problem

How does a database *prevent* unvalidated legal rules from becoming binding system behaviour, when the same
database is the place where rules usually become binding? A note in a document is not a control: the next
implementer writes `CHECK (amount < 600000)` and the architecture has silently acquired a legal position
that no lawyer approved.

#### Decision

1. **A gate registry is a table, not a paragraph.** `app.legal_gates (gate_id, description, status IN
   ('OPEN','VALIDATED'), validated_by, validated_at, evidence_ref)` is seeded with `L-001`…`L-007` at
   `OPEN`. Every D10/D16 table that carries a legally-contested semantic references its governing gate via
   `legal_gate_id UUID NOT NULL REFERENCES app.legal_gates(gate_id)`.
2. **Advisory-only enforcement in the schema.** D10/D16 result tables carry
   `CHECK (is_advisory = true)` (compliance results, `INV-041`) and an equivalent
   `is_binding = false` / `evaluation_source = 'MODEL_ADVISORY'` constraint on risk scores. These are
   constraints, not comments: removing them requires a reviewed migration that cites a `VALIDATED` gate.
3. **No statutory constant is encoded.** Thresholds, periods and any numeric legal parameter live in
   configuration rows (`app.regulatory_parameters`) that are **empty at bootstrap** and whose insertion
   requires the referenced gate to be `VALIDATED` (enforced by trigger). No `CHECK`, default or generated
   expression may contain a statutory number.
4. **Retention is policy-driven, never literal.** Audit and record retention read
   `audit.retention_policy` (C11 §6) with a provisional default explicitly labelled unresolved (`L-006`);
   no DDL hard-codes 3, 5 or 75 years.
5. **Legal gates do not block unrelated work.** D10/D16 tables exist, accept advisory data, and are
   non-binding by constraint; every other domain proceeds independently.
6. **Gate validation is a data change with an audit trail:** flipping `status` to `VALIDATED` is an audited
   mutation (`C-007`) carrying `validated_by`, `validated_at` and an evidence reference.

#### Rationale

A deferral becomes a control only when the *default behaviour of the schema* is the deferred state. Making
"advisory" a `CHECK` means the un-validated semantics cannot be expressed at all; making statutory numbers
configuration rows that the gate guards means the number arrives as data with a citation, not as DDL with no
author. Both are reviewable in the catalogue, and both fail closed if the implementer tries to encode a
legal conclusion early.

#### Alternatives considered

| # | Alternative | Trade-off |
|---|---|---|
| A | **Gate registry + advisory-only CHECKs + gated parameter rows (SELECTED)** | Enforcement is structural and reviewable; costs two extra tables, a trigger on parameter insertion, and a migration whenever a gate is validated and non-advisory semantics are enabled. |
| B | Defer D10/D16 entirely — create no tables until legal validation returns | Zero risk of premature legal semantics; costs blocking the parts of D10/D16 that are legally settled (tax-regime *storage*, advisory scoring) and leaves the domain absent from the aggregate map, which the owner's decision explicitly did not require. |
| C | Encode current best-guess thresholds and periods now, correct them later | Fastest path to a working product; costs a system that asserts legal positions the owner has not validated — and "later" corrections leave historical rows computed under a rule nobody approved. |
| D | Feature flags / configuration only (no schema constraints), documented as advisory in C14 | Minimal schema change; costs nothing enforceable — the flag can be flipped, the note can be ignored, and no catalogue inspection can tell an advisory column from a binding one (this is the `PC-TH-08` defect). |

#### Rejected alternatives and why

- **B (defer entirely) — rejected.** It overshoots the owner's decision: P0.6-B blocks *implementation of
  the contested rules*, not the existence of the storage. It also removes D10/D16 from the schema trace that
  `C18` covers, creating the appearance of an omission rather than a control.
- **C (encode guesses) — rejected.** The package would then contain legal assertions with no authority
  behind them, and historical compliance results would be uninterpretable after the rule changes — the
  worst outcome for a K1-class personal-data system.
- **D (flags/notes only) — rejected.** This is exactly what the review rejected (`PC-TH-08`): a mitigation
  that nothing prevents an implementer from ignoring. A constraint that must be dropped in a reviewed
  migration is a different class of control from a sentence in a document.

#### Consequences

**Positive.** No unvalidated legal rule can become a `CHECK`, default or generated expression; advisory
status is visible in the catalogue, not only in prose; statutory numbers arrive as cited data after legal
sign-off; gate validation is itself audited; D10/D16 can be built (storage, advisory scoring) without waiting
for counsel, and cannot be *bound* to a legal position before counsel returns.

**Negative.** Two extra tables and a trigger, plus a `legal_gate_id` column on D10/D16 tables. Enabling
non-advisory behaviour later requires a migration that drops a `CHECK` — deliberate friction, but real work.
The `regulatory_parameters` table is empty at bootstrap, so any D10/D16 feature that needs a threshold is
non-functional until legal validation returns; that is the intended state and must be communicated to the
product roadmap. Risk scores and compliance results cannot be used as legal conclusions by any consumer, and
no API may present them as such.

#### Trade-offs accepted

| Accepted cost | Why it is acceptable |
|---|---|
| D10/D16 threshold-dependent features are inert until sign-off | The alternative is asserting legal positions without authority in a regulated system. |
| Dropping an advisory `CHECK` is a reviewed migration | The friction *is* the control; it forces a citation at the moment the semantics change status. |
| An extra column and FK on D10/D16 tables | Minimal cost for making the gate reference auditable per row. |

#### Dependencies

- **Package A:** `ADR-P0.6-A-002` (Russian market focus — the regulated domain itself),
  `ADR-P0.6-A-008` (AI prohibited from L5 actions — reporting/filing is human-only).
- **Package B:** `ADR-P0.6-B-005` (AI autonomy levels; L5 prohibitions); `B05` (`INV-041`, `INV-042`,
  `INV-048`, `INV-049`), `B12`.
- **Other Package C ADRs:** `C-001` (baseline seeds the gate registry and empty parameter table);
  `C-003` (D10/D16 aggregates are ordinary aggregates with ordinary boundaries);
  `C-007` (gate validation is an audited mutation; retention is policy-driven).

#### Traceability

| Source | ID | Requirement | How this ADR satisfies it |
|---|---|---|---|
| Owner mandate | `L-001`…`L-007` (block-007) | Legal validation required before implementing contested rules in D10/D16 | Gate registry + advisory-only constraints + gated parameters |
| Owner decision | P0.6-B ruling | Legal gates block D10/D16 implementation only, not database design | Domains modelled; binding semantics blocked structurally |
| Principles | RP-009 | Russian legal/regulatory alignment | Gates are the mechanism by which alignment is claimed only when validated |
| Principles | RP-011 | Intelligent analysis and risk detection as advisory | `is_advisory = true` as a constraint |
| Principles | RP-013 | Human control and accountability | No autonomous reporting/filing; `INV-042` human review |
| Package B | `B05` `INV-041`, `INV-042`, `INV-049` | Results advisory; human review before submission; L5 prohibited | Advisory CHECK; gate-gated parameters; L5 prohibition unchanged |
| ADR matrix | `C16` RP-009/RP-011 rows | ADR reference for regulatory alignment and advisory analysis | This ADR is governing for both rows |

#### Verification criteria (NOT EXECUTED)

**None of the following has been executed.**

| # | Test to execute | Pass condition | Status |
|---|---|---|---|
| V1 | `SELECT gate_id, status FROM app.legal_gates ORDER BY 1` after bootstrap | Exactly 7 rows (`L-001`…`L-007`), all `OPEN`, each with non-null description | **NOT EXECUTED** |
| V2 | Attempt `INSERT INTO app.compliance_check_results (...) VALUES (..., is_advisory = false, ...)` | Raises `23514` (advisory CHECK); no row stored | **NOT EXECUTED** |
| V3 | `INSERT INTO app.regulatory_parameters` referencing a gate still `OPEN` | Raises the gate trigger exception; insert is refused | **NOT EXECUTED** |
| V4 | Static catalogue inspection: search `pg_constraint`, `pg_attrdef` and `pg_proc` for numeric statutory literals (e.g. 600000, 5 years, 75) in D10/D16 objects | Zero matches (no statutory constant encoded in DDL) | **NOT EXECUTED** |
| V5 | `SELECT count(*) FROM app.regulatory_parameters` immediately after a clean bootstrap | Returns 0 (no legal parameter ships as data) | **NOT EXECUTED** |
| V6 | Flip `L-006` to `VALIDATED` with a validation record, then insert a retention parameter and read `audit.audit_records` | Parameter insert succeeds only after the flip; the flip itself produced an attributed audit row referencing the platform tenant | **NOT EXECUTED** |

---

## 4. Cross-ADR Dependency Summary

| ADR | Upstream Package A/B | Upstream Package C | Downstream Package C |
|---|---|---|---|
| C-001 | A-001, A-004, B-002 | — (root) | C-002 … C-008, C10 |
| C-002 | A-001, A-006, B-006, B09, B11 | C-001 | C-003, C-004, C-005, C-007, C-008 |
| C-003 | A-005, A-006, B-003, B-007, B04, B15 | C-001, C-002 | C-004, C-005, C-006, C-007, C-008 |
| C-004 | A-002, B-007, B05, B12 | C-003, C-006, C-007 | C-006 (cadastral key), C-007 (append-only extraction) |
| C-005 | A-005, B-004, B07, B08, B15 | C-001, C-002, C-003, C-006 | C-002 (lease columns), C15 (§3.2 in-transaction insert) |
| C-006 | A-002, B-007, B05, B12 | C-002, C-003, C-007 | C-004 (cadastral uniqueness) |
| C-007 | A-003, A-008, B-008, B05, B09, B11 | C-002, C-003, C-004 | C-006 (immutable exemption), C-008 (audited gate change) |
| C-008 | A-002, A-008, B-005, B05, B12 | C-001, C-003, C-007 | none (leaf decision) |

No cycle exists in this graph: `C-001` is the root, `C-008` is a leaf, and every other edge points from a
structural decision toward a mechanism that consumes it.

---

## 5. What This Register Does Not Claim

- No verification criterion in this artifact has been executed. There is no executed RLS scenario, no
  bootstrap log, no crash-recovery test, no catalogue dump. Every "NOT EXECUTED" marker is literal.
- No ADR asserts that the package as a whole is complete, correct or approvable. Several ADRs record
  defects that live in *other* artifacts (C05 §3.4 cascade, C07 validation depth) and state plainly that
  their verification criteria will fail until those artifacts are corrected.
- No ADR asserts legal compliance. `C-008` exists to prevent unvalidated legal positions from being encoded;
  it does not supply any.
- Approval is not expressed, implied or delegated anywhere in this document.

---

## R1 Changes

**Baseline reviewed:** `independent_review/P0_6_C_TRACEABILITY_AND_HANDOFF_REVIEW.md` §4 (ADR quality) and
`independent_review/P0_6_C_INDEPENDENT_ARCHITECTURE_REVIEW.md` §4 (consolidated register), 2026-11-22.

**Finding resolved in this artifact:**

| Finding | Severity | Status | Where resolved |
|---|---|---|---|
| **PC-TH-07** — not one of the 8 ADRs recorded rejected alternatives; owner asked to approve 8 decisions with no documented alternative or trade-off | Medium | **RESOLVED** | Every ADR now carries §"Alternatives considered" (36 alternatives total, each with its own trade-off), §"Rejected alternatives and why" (reason per rejected option), §"Consequences" (positive **and** negative), §"Trade-offs accepted", §"Dependencies", §"Traceability" and §"Verification criteria (NOT EXECUTED)". Summary index in §2 records the per-ADR counts. |
| **PC-TH-08** — ADR-C-008 is a deferral register, not an enforceable gate; `is_advisory = true` is an ordinary column no constraint prevents an implementer from ignoring | Low | **RESOLVED** | ADR-P0.6-C-008 §Decision items 1–3: `app.legal_gates` registry with per-row `legal_gate_id` FK, `CHECK (is_advisory = true)` as a schema constraint, `app.regulatory_parameters` empty at bootstrap with a gate-`VALIDATED` trigger; verification criteria V2–V5 assert the enforcement exists. |

**ADR-content findings also addressed (content of the ADRs themselves, not the artifacts that own the
defect):**

| Finding | Where it affected this register | What changed |
|---|---|---|
| **PC-TH-01** — ADR-P0.6-C-005 unreferenced from any principle row | C-005 had no traceability basis | C-005 §Traceability now binds `RP-006`/`RP-018` and `B07 §7`/`§8` explicitly; C16's rows are cited as the consumer |
| **PC-TS-01** (Critical) — restrictive-only policy denied all rows | C-002 asserted "cross-tenant leakage physically blocked" on a non-functional mechanism | C-002 rewritten around the permissive+restrictive pair, `FORCE RLS`, fail-closed `require_*` helpers and the CI conformance gate; the defective alternative is documented and rejected with its mechanism |
| **PC-TS-02 / PC-TS-03** — audit and outbox had no RLS | C-002 did not mention either schema | C-002 §Decision 6–7 add explicit audit and outbox policies, the `outbox_definer` `SECURITY DEFINER` publisher and the privilege reductions |
| **PC-TS-04** — no publisher role existed | C-002 was silent on cross-tenant worker access | C-002 §Decision 7 + alternatives E/F; verification V6–V7 |
| **PC-TS-05 / PC-TS-06** — actor never set; audit trigger used `OLD.id`/`NEW.id` | C-007 claimed attribution and a working audit trail | C-007 §Decision 4–5 (mandatory attribution CHECK, `TG_ARGV`-based invoker trigger); verification V5–V6 |
| **PC-TS-07** — immutability by trigger only | C-007 claimed defence in depth | C-007 §Decision 1 (privilege layer **and** trigger, tested separately in V1 vs V2) |
| **PC-OS-04** (Critical) — crashed publisher stranded events | C-005 claimed "guaranteed delivery" and automatic failover | C-005 §Decision 5 (lease + `locked_until` reclaim + advisory-lock sweep); verification V4 |
| **PC-OS-05** — "unique `event_id`" unenforceable | C-005 asserted consumer dedup on a constraint that cannot exist | C-005 §Decision 2–3 (composite PK documented as row identity only; `event_dedup` as the enforced mechanism); verification V2, V7 |
| **PC-OS-06** — per-aggregate ordering asserted, not constructed | C-005 claimed ordered delivery | C-005 §Decision 4 (`aggregate_sequences` row-lock allocation, order == commit order, `event_version` demoted to semver); verification V3, V8 |
| **PC-OS-07** — retry counted at claim, no backoff | C-005 had no retry semantics | C-005 §Decision 6 (`attempts` on failure only, capped exponential backoff, single-statement dead-letter); verification V5–V6, V8 |
| **PC-TH-05** — "25 soft-deletable aggregates" unenumerated and contradictory | C-006 restated the wrong count | C-006 defers to the C02 §4.1 enumeration (21 + 6 exempt) and makes the exemption a verification criterion (V4) |
| **PC-PI-05** — cross-aggregate `CASCADE` violated the cascade rule | C-003 stated the rule while C05 violated it, with no acknowledgement | C-003 §Decision 3 states `RESTRICT` is mandatory for Document → ExtractedData and records that C05 §3.4 remains non-conformant; verification V1 asserts zero cross-boundary cascades |

**Deliberately not changed by this artifact:** no ADR status was altered (all eight remain PROPOSED; none is
APPROVED, ACCEPTED or RATIFIED); no DDL, migration, code, database or git operation was performed; no other
artifact was edited, including `C05` and `C07` whose open findings (`PC-PI-05`, `PC-OS-01`–`PC-OS-03`) are
referenced here but resolved in their own artifacts; `independent_review/` and `docs/project_memory/` were
not touched.
