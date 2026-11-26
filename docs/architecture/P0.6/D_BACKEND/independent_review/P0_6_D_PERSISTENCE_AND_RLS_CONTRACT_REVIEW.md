# P0.6-D PERSISTENCE AND RLS CONTRACT REVIEW — Package D (pkg-backend-002)

## 1. Review Header

| Attribute | Value |
|-----------|-------|
| **Review** | Independent Architecture Acceptance Review — P0.6-D1 |
| **Artifacts reviewed** | D03 (Aggregate & Repository Contracts), D07 (Tenant Context & RLS Lifecycle), D04 (Application Services) |
| **Canonical inputs** | Package C C03 (aggregate persistence mapping), C04 (tenancy & RLS), C05 (relationships & integrity), C15 (Package D handoff), ADR-P0.6-C-002..005 |
| **Review date** | 2026-11-22 |
| **Method** | Static document-against-document comparison (read-only; no runtime verification) |

## 2. Scope

Verify per the review mandate (Section B and E):
- Aggregate ownership, repository protocol, persistence mapping (D03 vs C03/C05).
- Identity and lifecycle, optimistic concurrency, unit of work integration (D03 vs C03 §4).
- Transaction boundaries, cross-aggregate references (D03/D04 vs C05).
- No repository contract contradicts Package C's identity-only FK and aggregate persistence strategy.
- `app.bind_session` signatures and overload resolution (D07 vs C04/C10).
- Tenant context initialization, actor identity propagation (D07 vs C04 §3).
- Transaction-scoped context, PgBouncer transaction pooling compatibility (D07 vs C04 §3.1).
- Connection reuse and context cleanup, rollback behavior (D07).
- Missing context rejection (D07 vs C04 `require_tenant_id()`).
- SQLSTATE 42501 mapping (D07 vs C04 §11.3).
- No application-level bypass of RLS (D07/D03 vs C04).

## 3. Findings — Persistence (Aggregate & Repository Contracts)

### Finding D1-PER-01 (Critical) — Aggregate/table naming divergence vs Package C

D03 §3 table "DB Tables Mapped" and D02 §1 "DB Tables Owned (C03)" list table names that diverge materially from Package C C03 §2.3:

| D02/D03 name | Package C C03 §2.3 name | Divergence |
|--------------|-------------------------|------------|
| `app.users` | `public.users` | Schema placement wrong (A-1 User root is in `public`, not `app`) |
| `app.user_credentials` | `public.user_credentials` | Schema placement wrong |
| `app.roles` | — | Not in C03 aggregate table list (role concept not a separate aggregate in C03) |
| `app.user_role_assignments` | — | Not in C03 |
| `app.organizations` | `app.organizations` | Match |
| `app.tenants` | `public.tenants` | Schema placement wrong (A-3 Tenant root is in `public`) |
| `app.deal_milestones` | `app.deal_workflow_instances` | Name mismatch (A-8 Deal child) |
| `app.client_profiles` | `app.client_preferences` | Name mismatch (A-4 child) |
| `app.client_consents` | `app.client_qualification_history` | Name mismatch |
| `app.deal_participants` | `app.deal_parties` | Name mismatch (A-8 child) |

**Evidence:** D02 §1 lines 19–38; D03 §3 lines 75–101; C03 §2.3 lines 123–181 (table → owning aggregate index, 59 rows).

**Architectural impact:** Repository contracts in D03 reference tables that do not exist in the Package C canonical schema. Implementing D03's `Repository` protocols against these names would produce a schema that cannot be mapped to C03's 59 aggregate-owned tables. Cross-aggregate FK identity-only strategy (C05 §5, all `ON DELETE RESTRICT`) is not reflected in D03's table list, so repository implementations cannot enforce the correct `ON DELETE` semantics.

**Required correction:** Reconcile D02 §1 and D03 §3 table names to C03 §2.3 exactly (schema placement `public.` vs `app.`, root table names, child table names). Regenerate the repository protocol catalog from C03's 59-table ownership index.

**Acceptance criteria:** Every table named in D02 §1 / D03 §3 appears exactly once in C03 §2.3 with identical schema qualification and table name; all 59 tables accounted for; identity-only FK `ON DELETE RESTRICT` cross-aggregate semantics documented per table.

---

### Finding D1-PER-02 (Critical) — `app.bind_session` signature / overload divergence

D07 documents `app.bind_session` as a **3-parameter** function:
```sql
SELECT app.bind_session(
    p_tenant_id  => :tenant_id,     -- uuid, NOT NULL
    p_user_id    => :user_id,       -- uuid, NULL for SERVICE/WORKER
    p_actor_type => :actor_type     -- 'USER' | 'SERVICE' | 'WORKER'
);
```
D07 Python `TenantSessionManager.session()` calls it with `(tenant_id, user_id, actor_type)` unconditionally, passing `ctx.user_id` even for SERVICE/WORKER actors.

Package C C04 §3.3 and C10 specify `app.bind_session` as a **4-parameter** function:
```sql
CREATE OR REPLACE FUNCTION app.bind_session(
    p_tenant_id  uuid,
    p_user_id    uuid,
    p_actor_type text DEFAULT 'USER',
    p_service_id text   -- 4th parameter present in C10 remediated DDL
)
```
C04 §3.1 states `app.current_user_id` is `''` for non-human actors; `bind_session` requires `p_user_id = NULL` when `actor_type = 'USER'` is FALSE, and raises `42501` when `actor_type = 'USER' AND p_user_id IS NULL`. C09 `ck_audit_actor_attribution` requires `(actor_type = 'USER' AND actor_user_id IS NOT NULL AND actor_service_id IS NULL) OR (actor_type IN ('SERVICE','WORKER') AND actor_user_id IS NULL AND actor_service_id IS NOT NULL)`.

The R2-RR2 bind_session signature review (C_DATABASE/independent_review_r2_rr2/R2_RR2_BIND_SESSION_SIGNATURE_REVIEW.md) verified all four calling conventions resolve without ambiguity in PostgreSQL: 3-arg, 4-arg, and the `NULL` user_id variants.

**Evidence:** D07 §1.1 lines 20–32; D07 §2 Python lines 47–83; C04 §3.3 lines 244–278; C04 §3.1 lines 121–125; C09 §4.1 lines 346–390 (ck_audit_actor_attribution); R2-RR2 bind_session review.

**Architectural impact:** D07's Python code passes `ctx.user_id` unconditionally, violating the C09 attribution constraint for SERVICE/WORKER actors (would set `actor_user_id` non-NULL with `actor_type != 'USER'`, violating `ck_audit_actor_attribution`). The 3-parameter overload does not exist in Package C's canonical `bind_session`; calls would fail at runtime with a function-resolution error or incorrect attribution.

**Required correction:** Update D07 to document the 4-parameter `bind_session(tenant_id, user_id, actor_type, service_id)`; update the Python `TenantSessionManager` to pass `user_id=NULL` and `service_id=<service identity>` for SERVICE/WORKER actors, and `user_id=<user>`, `service_id=NULL` for USER actors. Add validation that `actor_type='USER'` requires non-NULL `user_id`.

**Acceptance criteria:** D07 bind_session signature matches C04/C10 4-parameter overload; Python caller respects actor_type → (user_id, service_id) mapping; all four R2-RR2 calling conventions documented as supported.

---

### Finding D1-PER-03 (High) — Missing-context error classification lacks bound-vs-unbound distinction

D07 §3.1 maps all `42501` to either HTTP 500 ("missing context is a server bug") or HTTP 403 ("tenant breach attempt"). C04 §11.3 / C15 §5.2 mandates a sharper distinction:
- `42501` from `app.require_tenant_id()` on a **bound** session = client-visible denial (403).
- `42501` caused by a **missing** context (no `bind_session` called) = server-side defect (500), logged with correlation ID, never retried in the aborted transaction.

D07 does not distinguish the two `42501` origins in its middleware error-handling rules (D07 §3.1 rules 1–3). Rule 2 says missing context is 500, but rule 1 says "never retry on 42501" without distinguishing whether the 42501 came from a missing-context guard (server defect) vs a WITH CHECK violation (client denial).

**Evidence:** D07 §3.1 lines 107–110; C04 §11.3 rule 4 (C15 §5.2); C04 §3.2 `require_tenant_id()` raises `42501` when setting missing.

**Architectural impact:** Without distinguishing the two `42501` origins, the backend cannot correctly classify a missing-session prologue (a critical server defect requiring incident response) from a legitimate tenant-isolation denial (a normal 403). This undermines the fail-closed tenant isolation guarantee.

**Required correction:** Update D07 §3.1 middleware mapping to distinguish (a) `42501` with missing `app.current_tenant_id` GUC → HTTP 500 + incident log + correlation ID, never retry; (b) `42501` with `WITH CHECK` violation on a bound session → HTTP 403.

**Acceptance criteria:** Middleware can distinguish missing-context 42501 from tenant-breach 42501; missing context is logged as server defect with correlation ID; bound-session tenant breach returns 403.

---

### Finding D1-PER-04 (High) — Optimistic concurrency scope mismatch

D03 §3 table column "Optimistic Lock" marks 25 of 27 aggregates as `Yes (version)`, with `Interaction` and `DocumentRevision` as `No`. D03 §1.4 states every aggregate root with concurrent update potential maintains `version: int`.

Package C C03 §4.4 (VC-1) states `version INT NOT NULL DEFAULT 1` is present on **25 mutable roots plus `app.chart_of_accounts`** (26 tables), and deliberately absent on `app.ledger_entries`, `app.posting_legs`, and `audit.audit_records`. `app.chart_of_accounts` is inside A-12 LedgerEntry but is mutable reference data and carries `version`.

D03 omits `app.chart_of_accounts` from its versioning discussion and does not enumerate the 6 immutable/soft-delete-exempt aggregates correctly.

**Evidence:** D03 §3 lines 75–101; D03 §1.1 rule 4 lines 21–22; C03 §4.4 lines 374–392; C03 §4.2 lines 328–356.

**Architectural impact:** Repository implementations following D03 would not add `version`/`optimistic locking` to `app.chart_of_accounts`, contradicting C03 VC-1. Conversely D03 marks some aggregates as versioned that C03 treats as immutable (e.g. audit-related). This creates concurrency-contract mismatches at the repository layer.

**Required correction:** Reconcile D03 §3 "Optimistic Lock" column to C03 §4.4: 25 roots + `app.chart_of_accounts` versioned; `app.ledger_entries`, `app.posting_legs`, `audit.audit_records` without version. Update D03 §1.4 rule 4 to reference C03 VC-1.

**Acceptance criteria:** D03 optimistic-lock table matches C03 §4.4 exactly (26 versioned tables, 3 unversioned immutable); `chart_of_accounts` included as versioned reference table.

---

### Finding D1-PER-05 (Medium) — Soft-delete set not reconciled to C03

D03 §1.1 rule 5 states "For the 21 aggregates that support deletion, repositories filter by `WHERE deleted_at IS NULL` by default." D03 §3 "Soft Delete" column marks 21 aggregates as Yes and 6 as No/Immutable.

Package C C03 §4.2 enumerates exactly 21 soft-deletable aggregates and 6 exempt (A-12 LedgerEntry, A-14 ComplianceCheck, A-15 RiskScore, A-22 Metric, A-23 Notification, A-27 AuditRecord), with reasons. D03 does not enumerate the 6 exempt or their reasons, and does not state that `deleted_at` is forbidden on immutable tables (soft delete IS an UPDATE, rejected by immutability triggers).

**Evidence:** D03 §1.1 rule 5 lines 22–23; D03 §3 lines 75–101; C03 §4.2 lines 328–356; C03 §4.3 lines 358–372.

**Architectural impact:** A repository implementation following D03 might add `deleted_at` to `audit.audit_records` or `app.ledger_entries`, which would be rejected by immutability triggers (`trg_audit_tamper_proof`, `fn_prevent_ledger_mutation`) at runtime.

**Required correction:** Enumerate the 6 exempt aggregates in D03 with reasons; state that `deleted_at` is absent by design on immutable/append-only aggregates and that soft-delete (UPDATE) is forbidden there.

**Acceptance criteria:** D03 lists 21 soft-deletable + 6 exempt with reasons; no `deleted_at` on `app.ledger_entries`, `app.posting_legs`, `audit.audit_records`, `app.compliance_check_results`, `app.risk_scores`, `app.metrics`, `app.notifications`.

---

### Finding D1-PER-06 (Medium) — Cross-aggregate identity-only FK contracts not specified in repository layer

D01 §5 rule 1 states cross-module references are stored as opaque identity keys (UUID). C05 §5 mandates all cross-aggregate FKs use `ON DELETE RESTRICT` and intra-aggregate compositions use `ON DELETE CASCADE`. D03 does not document which FKs are cross-aggregate (RESTRICT) vs intra-aggregate (CASCADE) in its repository contract table.

**Evidence:** D03 §3 (no ON DELETE column); C05 §5 lines 405–501 (FK catalog with class and ON DELETE).

**Architectural impact:** Repository implementations cannot enforce the correct cascade/restrict semantics without the FK classification. This risks orphaned rows or unintended cascading deletes across aggregate boundaries.

**Required correction:** Add an FK classification column (Cross/Intra-C/Intra-S with ON DELETE) to D03 §3, sourced from C05 §5.

**Acceptance criteria:** D03 documents ON DELETE semantics for every cross-aggregate and intra-aggregate FK matching C05 §5.

---

### Finding D1-PER-07 (Medium) — Transaction boundary / rollback context cleanup not fully specified

D07 §2 `TenantSessionManager.session()` calls `session.rollback()` on exception and `_current_tenant_ctx.reset(token)` in `finally`. It does not specify:
- Whether `_current_tenant_ctx.reset(token)` runs before or after rollback (ordering matters for error logging that needs tenant context).
- That `bind_session` GUCs are transaction-local (`set_config(..., true)`) and thus cleared at COMMIT/ROLLBACK automatically — under PgBouncer transaction pooling this is the key safety property.
- No explicit statement that a new checkout from the pool never inherits a previous transaction's GUCs.

**Evidence:** D07 §2 lines 47–83; C04 §3.1 (transaction-local set_config); C15 §5.1 (prologue, transaction-local settings cleared at COMMIT/ROLLBACK).

**Architectural impact:** If context cleanup ordering is wrong, error logging after rollback may emit the wrong tenant_id, or a context could leak across pooled connections if the reset is skipped.

**Required correction:** Document context-reset ordering (reset after rollback, before session close), state that GUCs are transaction-local and cleared at COMMIT/ROLLBACK, and that pool checkout starts with no tenant context.

**Acceptance criteria:** Context reset ordering documented; transaction-locality of bind_session GUCs stated; pool-checkout clean-context guarantee stated.

---

## 4. Findings — Tenant Context and RLS

### Finding D1-RLS-01 (Critical) — bind_session signature divergence (see D1-PER-02)

Cross-referenced as D1-CRIT-01 in the main review. D07's 3-parameter `bind_session` vs C04/C10's 4-parameter overload, and the unconditional `ctx.user_id` passing in Python.

---

### Finding D1-RLS-02 (High) — Client-supplied `X-Tenant-ID` can override JWT-bound tenant

D05 §2.1 `get_tenant_context`:
```python
tenant_id = UUID(x_tenant_id or claims.get("default_tenant_id"))
```
The `X-Tenant-ID` header is accepted from the client and used if present, falling back to the JWT `tid` claim. C04 §15 residual assumption 2 states: "RLS cannot validate entitlement to the claimed tenant. A process that can call `bind_session` can bind any tenant id. Authorization is A09/B11 middleware work."

Accepting a client-supplied tenant ID means a client can attempt to bind any tenant. While RLS will filter rows to that tenant, there is no authorization check that the actor is entitled to that tenant. This is a tenant-isolation bypass vector at the application boundary.

**Evidence:** D05 §2.1 lines 72–88; C04 §15 assumption 2 (C15 §11 residual assumption 2).

**Architectural impact:** Client can supply arbitrary `X-Tenant-ID`. Without middleware authorization (B11/A09) verifying the actor's membership in that tenant, the backend binds and serves a tenant the actor may not belong to. RLS confines data access to that tenant but does not prevent the actor from choosing a tenant they shouldn't access.

**Required correction:** Remove client-supplied `X-Tenant-ID` override; derive `tenant_id` from JWT `tid` claim (or a single default tenant resolved server-side via membership resolution). Add explicit authorization check that actor is a member of the bound tenant before invoking `bind_session`.

**Acceptance criteria:** `tenant_id` derived solely from authenticated JWT claims; `X-Tenant-ID` not used to override bound tenant; membership authorization check precedes `bind_session` invocation.

---

### Finding D1-RLS-03 (High) — Missing-context 42501 classification (see D1-PER-03)

Cross-referenced as D1-HIGH-01 / D1-PER-03. D07 middleware mapping does not distinguish missing-context (server 500) from tenant-breach (client 403).

---

### Finding D1-RLS-04 (Medium) — No explicit "no application-level bypass of RLS" guarantee

D07 states RLS is enforced but does not explicitly prohibit application code from bypassing RLS (e.g., via `app_migrator` credentials at runtime, `SET ROLE`, or session-scoped GUCs). C04 §4.4 and C15 §9 prohibition 1 state: no application code under SUPERUSER or BYPASSRLS; only `app_migrator` CI-only.

D07 does not state that `app_runtime` (the FastAPI role) holds NOBYPASSRLS and cannot disable RLS, nor that session-scoped `SET app.current_tenant_id = ...` is forbidden.

**Evidence:** D07 (no explicit bypass prohibition); C04 §4.4 limits table; C15 §9 prohibition 1 & 6.

**Architectural impact:** Without an explicit no-bypass contract, implementation could introduce a runtime escape hatch that defeats RLS.

**Required correction:** Add explicit contract: FastAPI runtime role `app_runtime` is NOBYPASSRLS; session-scoped GUC setting is forbidden; only `app_migrator` (CI-only) holds BYPASSRLS and is never reachable from runtime.

**Acceptance criteria:** Documented prohibition of RLS bypass; runtime role attributes stated; session-scoped GUC prohibition stated.

---

## 5. Evidence

| Source | Location | What it establishes |
|--------|----------|---------------------|
| D03 §1-3 | `D03_AGGREGATE_AND_REPOSITORY_CONTRACTS.md` | Repository protocols, UoW, optimistic lock, soft-delete, 27 aggregate catalog |
| D07 §1-4 | `D07_TENANT_CONTEXT_AND_RLS_LIFECYCLE.md` | bind_session prologue, Python session manager, 42501 mapping, worker exceptions |
| D05 §2.1 | `D05_API_ARCHITECTURE_AND_CONTRACTS.md:72-88` | get_tenant_context, X-Tenant-ID client override |
| C03 §2.2-2.4 | Package C C03 | Aggregate/table ownership (59 tables), identity-only FKs, ON DELETE catalog |
| C03 §4.1-4.4 | Package C C03 | Soft-delete 21/6 enumeration, version placement (26 tables) |
| C04 §3 | Package C C04 | bind_session 4-parameter overload, require_tenant_id, transaction-local GUCs |
| C04 §4.4, §11.3 | Package C C04 | RLS limits, middleware error mapping, no-bypass |
| C05 §5 | Package C C05 | FK catalog, ON DELETE RESTRICT/CASCADE classification |
| C15 §5, §9, §11 | Package C C15 | Package D runtime contract, prohibitions, residual assumptions |
| R2-RR2 bind_session review | Package C independent review | bind_session 4-parameter overload verified |

## 6. Verdict on Persistence and RLS

**FAIL.** The persistence and RLS design has the correct *shape* (bind_session prologue, transaction-local GUCs, repository protocols, optimistic locking, soft-delete) but fails on multiple **Critical** contract divergences with Package C:

- `app.bind_session` signature mismatch (3-param vs 4-param) — D1-PER-02 / D1-RLS-01.
- Aggregate/table naming and schema-placement mismatch vs C03 — D1-PER-01.
- Optimistic concurrency scope mismatch (chart_of_accounts omitted) — D1-PER-04.
- Soft-delete set not reconciled (6 exempt aggregates not enumerated) — D1-PER-05.

And **High** tenant-isolation defects:
- Client-supplied `X-Tenant-ID` override — D1-RLS-02.
- Missing-context 42501 not distinguished from tenant-breach — D1-PER-03 / D1-RLS-03.
- Cross-aggregate FK ON DELETE semantics not specified in repository contracts — D1-PER-06.

D2 implementation must not begin on the persistence/RLS layer until D1-PER-01, D1-PER-02, D1-RLS-01, and D1-RLS-02 are corrected and Package C is owner-approved.
