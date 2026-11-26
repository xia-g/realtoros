# P0.6-C — Tenancy & Security Review

**Role:** Antigravity — Independent Principal Architect / Database Architecture Reviewer
**Package:** `pkg-database-002` (P0.6-C Database Architecture)
**Repository:** `/home/xiag/real-estate-os`
**Branch / Baseline:** `master` @ `faabf30fe6fead08088f83ba971ba4d154b3e109`
**Status:** INDEPENDENT REVIEW — FINDINGS (not approved)
**Date:** 2026-11-22
**Review mode:** Strict independent, adversarial read-only. This is the highest-risk area of the package.

---

## 1. Scope and Method

Read in full: `C04_TENANCY_AND_RLS_ARCHITECTURE.md`, `C11_DATABASE_SECURITY_MODEL.md`, `C09_AUDIT_AND_COMPLIANCE_PERSISTENCE.md`, `C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md` §RLS block, `C01 §RLS`, `C02 §6`.
Cross-checked against `B09_TENANCY_AND_OWNERSHIP_MODEL.md`, `B11_DOMAIN_SECURITY_MODEL.md`, ADR-P0.6-B-001, ADR-P0.6-B-006, RP-017.

Checks executed:

```
grep -rn "PERMISSIVE" *.md                     -> 0 hits (no permissive policy anywhere in the package)
grep -rc "CREATE POLICY" *.md                  -> C01:1  C04:1  C10:1
grep -rn "ROW LEVEL SECURITY" *.md             -> app schema only; no hit in C09 for audit, none for outbox
grep -rn "current_user_id" *.md                -> C09:165 only (read, never written by any artifact)
grep -rn "OLD.id\|NEW.id" *.md                 -> C09:171,178,185
grep -rn "tenant_type" *.md                    -> C03:142, C04:21-22 (no constraint, no uniqueness rule)
grep -n "SET LOCAL\|set_config" *.md           -> C01,C02,C04,C11 (consistent: app.current_tenant_id, is_local=true)
```

---

## 2. Six Tenancy Scenarios — mechanism-by-mechanism verdict

| # | Scenario (C04 §5) | Enforcement named | SQL/policy quoted in artifact | Can it pass as specified? |
|---|---|---|---|---|
| 1 | Intra-tenant read/write | `tenant_isolation_policy` | yes (C04 §2.2, `app.deals` only) | **NO** — see PC-TS-01 |
| 2 | Cross-tenant read isolation | same policy | yes | **NO** — same cause |
| 3 | Cross-tenant write injection block | `WITH CHECK` clause | yes | Partly — expectation text is technically wrong (PC-TS-06) |
| 4 | Missing context fail-safe | `NULLIF(current_setting(...), '')::uuid` | yes | YES — NULL comparison yields no rows, correct behaviour |
| 5 | Independent realtor isolation | same policy + `tenant_type` | described only | **NO** — same cause as 1/2 |
| 6 | Concurrent pooled isolation | `set_config(..., true)` | yes | YES by construction (is_local resets at commit) |

Scenario 4 and 6 are genuinely well designed. Scenarios 1, 2 and 5 are the core function of the whole package and they do not hold up — see below.

---

## 3. RLS Technical Challenge

### 3.1 PC-TS-01 (Critical) — a RESTRICTIVE-only policy denies everything

`C04 §2.2` — the canonical policy for every table:

```sql
CREATE POLICY tenant_isolation_policy ON app.deals
    AS RESTRICTIVE
    FOR ALL
    TO application_role
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
```

`C10 §"1. Enable RLS on all tables in app schema"` generates the same policy in a `DO` loop over `pg_tables`.
`grep -rn "PERMISSIVE" *.md` → **0 hits in the entire package.**

PostgreSQL semantics: when RLS is enabled and **no permissive policy** exists for a role, the default is *deny all rows*. Permissive policies are OR-ed to grant access; restrictive policies can only remove access. A single `AS RESTRICTIVE FOR ALL` policy therefore grants nothing.

Impact: as specified, `app_runtime` reads **zero rows from every table in `app`** and cannot insert anything (INSERT requires a permissive `WITH CHECK` to pass). Scenarios 1, 2 and 5 in the same document assert the opposite outcome ("Insertion succeeds; query returns the inserted deal"). The enforcement mechanism at the centre of the architecture is non-functional, and the document's own test expectations prove it was never executed.
Remediation: add one `AS PERMISSIVE FOR ALL TO app_runtime` policy per table (or make the tenant policy permissive and keep a separate restrictive policy for hardening), and state explicitly which policies are permissive vs restrictive.
Owner decision required: no (defect), but the owner should require evidence of an executed RLS test before approval.

### 3.2 What C04 gets right (stated for fairness)

- `set_config('app.current_tenant_id', :id, true)` is transaction-local — the correct choice under PgBouncer transaction pooling (C04 §2.1, C02 §6, C11 §3.6, C15 §3.1 all agree).
- `FORCE ROW LEVEL SECURITY` is specified — table owners are not exempt (C04 §2.3 point 1).
- `NULLIF(current_setting(..., true), '')::uuid` correctly handles the unset case (C04 §2.3 point 3).
- `WITH CHECK` is present alongside `USING`, so write-injection is addressed in principle (C04 §2.2).
- The tenant setting name is consistent across C01, C02, C04, C09 and C11 — no naming drift.

### 3.3 PC-TS-02 (Critical) — `audit.audit_records` has no RLS and the app role can read all tenants

`C09 §3.1` creates `audit.audit_records` with `tenant_id UUID NOT NULL` but no RLS statement. `grep "ROW LEVEL SECURITY" C09` → no hits. C10's bootstrap loop covers `WHERE schemaname = 'app'` only — `audit` and `outbox` are excluded.
`C11 §3.2` grants `app_runtime`: "`SELECT`, `INSERT` on `audit`".

Impact: every tenant's audit rows — including `old_values` / `new_values` JSONB **full-row snapshots** of `app.clients`, `app.documents` and `app.users` (C09 §4 attaches the audit trigger to exactly those tables) — are readable by any request that connects as `app_runtime`, regardless of `app.current_tenant_id`. That is a direct cross-tenant personal-data exposure, contradicting RP-017, C11 §4.2 ("every query affecting personal data records records the initiating user identifier") and the 152-FZ/K1 claim in C11 §1.
Remediation: RLS on `audit.audit_records` keyed on `tenant_id` (plus a `FOR SELECT` policy for the platform-tenant/auditor role), and reduce `app_runtime` to `INSERT` only on audit.
Owner decision required: no — but this is a release-blocking defect for any design claiming K1 compliance.

### 3.4 PC-TS-03 (High) — the outbox is a cross-tenant read/write surface

`C08 §2` creates `outbox.outbox_events` with `tenant_id` but no RLS. `C11 §3.2` grants `app_runtime` "`SELECT`, `INSERT`, `UPDATE`, `DELETE` on `app` and `outbox`".
Impact: any tenant-scoped request can `SELECT * FROM outbox.outbox_events` and read every other tenant's event payloads (which per C15 §3.2 contain aggregate state: `event_payload JSONB`), and can `UPDATE`/`DELETE` others' events — destroying event history for other tenants. Combined with PC-TS-04 there is no privileged-but-bounded publisher path either.
Remediation: RLS on the outbox with a dedicated publisher role (`outbox_publisher`) granted `SELECT ... FOR UPDATE SKIP LOCKED` and `UPDATE` on status columns only; remove outbox `DELETE` from `app_runtime`.

### 3.5 PC-TS-04 (High) — no publisher/worker role; the only workable path is the forbidden one

C04 §3 defines four roles: `app_runtime`, `app_migrator` (BYPASSRLS + DDL), `app_readonly_rep`, `audit_logger` (INSERT on audit only). None can read the outbox across tenants and update status.
C15 §4.1 forbids application code from running "under `SUPERUSER` or roles with `BYPASSRLS`". The only role with cross-tenant access is `app_migrator` — which is exactly the forbidden one, and additionally holds DDL rights.
Impact: the transactional outbox cannot be published without violating the package's own security rule. Either the publisher uses `app_migrator` (violating C15 §4.1 and granting DDL to a worker), or it reads nothing.
Remediation: define `outbox_publisher` with explicit RLS policies that permit cross-tenant `SELECT` on `outbox_events` only, no DDL, no BYPASSRLS, plus a documented justification for the widening.

### 3.6 PC-TS-05 (High) — actor attribution is undefined, so the audit trail has no actor

`C09 §4` reads `v_user_id := NULLIF(current_setting('app.current_user_id', true), '')::uuid)`. `grep -rn "current_user_id"` returns **that one line only** — no artifact instructs anyone to set `app.current_user_id`, and `C02 §6` / `C04 §2.1` / `C15 §3.1` set only `app.current_tenant_id`.
`audit.audit_records.actor_user_id` is declared `UUID NULL`.
Impact: every audit row will carry `actor_user_id = NULL` unless an implementer invents the missing contract; RP-013 (human accountability) and C11 §4.2's claim of per-query attribution are therefore unmet. Financial and approval audit entries become unattributable.
Remediation: define `app.current_user_id` in the same middleware contract as the tenant, make `actor_user_id` non-nullable for mutation actions, and add a trigger guard rejecting writes with NULL actor outside system jobs.

### 3.7 PC-TS-06 (High) — the generic audit trigger cannot fire on the tables it is attached to

`C09 §4`:
```sql
... TG_TABLE_NAME, OLD.id, to_jsonb(OLD) ...
... TG_TABLE_NAME, NEW.id, to_jsonb(OLD), to_jsonb(NEW) ...
```
`C02 §4` fixes the PK convention as "Singular table name + `_id`" → `deal_id`, `document_id`, `organization_id`. `C09` itself uses `ledger_entry_id`, `leg_id`, `audit_record_id`. There is no `id` column on `app.deals`, `app.organizations`, `app.memberships`, `app.financial_intents` or `app.documents`.
Impact: the trigger raises `record "new" has no field "id"` on the first UPDATE/INSERT against every attached table — i.e. audit capture fails closed at runtime on the five most sensitive tables. This is a concrete, reproducible defect, not a documentation nit.
Remediation: use `to_jsonb(NEW)->>(TG_ARGV[0])` with the PK column name passed as a trigger argument (standard pattern), or standardise on a real `id` column.

### 3.8 PC-TS-07 (Medium) — immutability relies on a single mechanism

`C11 §3.2` grants `app_runtime` `UPDATE, DELETE` on all of `app`. Ledger and audit immutability is enforced **only** by triggers (C09 §2.2, §3.2). There is no `REVOKE UPDATE, DELETE ON app.ledger_entries, app.posting_legs FROM app_runtime`.
Impact: defence-in-depth is claimed in C11 §1 but not implemented — a single `ALTER TABLE ... DISABLE TRIGGER` by the DDL-capable role, or a trigger bug, removes all protection. Grants should make rewriting ledger rows impossible for the runtime role.
Remediation: revoke UPDATE/DELETE on ledger tables from `app_runtime`; keep triggers as the second layer.

### 3.9 PC-TS-08 (Medium) — Scenario 3 states the wrong error class

C04 §5 Scenario 3 expects "`check_violation` (new row violates row-level security policy)". PostgreSQL reports an RLS `WITH CHECK` failure as SQLSTATE **42501 `insufficient_privilege`**; `check_violation` (23514) is for CHECK constraints. The test as written would assert the wrong exception and fail.
Remediation: assert SQLSTATE 42501 (message "new row violates row-level security policy").

### 3.10 PC-TS-09 (Medium) — personal-tenant model has no integrity constraint

`C03 §142` declares `tenant_type VARCHAR(32) NOT NULL (AGENCY, INDEPENDENT_REALTOR, PLATFORM)` but no CHECK constraint, no uniqueness rule binding an INDEPENDENT_REALTOR tenant to exactly one user, and no rule preventing an AGENCY tenant from having no organization.
Impact: the owner-mandated "personal tenant provisioning for independent realtors is mandatory" is satisfied only by convention; nothing in the schema prevents a conflated or duplicate personal tenant, and the 1:1 claims in C04 §1 are unenforced.
Remediation: `CHECK (tenant_type IN (...))`, plus a partial unique index enforcing one personal tenant per user and one tenant per organization.

### 3.11 PC-TS-10 (Medium) — audit retention is hard-coded before legal validation

`C02 §5.2`: "Legally mandated audit logs are preserved for 5 years per Russian compliance standards (152-FZ, 115-FZ)". `C14 §2` (L-006) states the statutory period is unresolved ("3 vs 5 vs 75 years").
Impact: a legal conclusion is baked into the partitioning/retention design while ADR-P0.6-C-008 claims deferral. If legal validation returns 3 or 75 years, the partition cadence and archive policy must be reworked.
Remediation: make retention a configurable policy parameter with a neutral default, and cite it as a deferred value pending L-006.

---

## 4. Role & Privilege Matrix (as specified)

| Role | Attributes (specified) | Grants (specified) | Verdict |
|---|---|---|---|
| `app_runtime` | NOSUPERUSER, NOBYPASSRLS, NOCREATEDB | USAGE on schemas; SELECT/INSERT/UPDATE/DELETE on `app`; SELECT/INSERT/UPDATE/DELETE on `outbox`; SELECT/INSERT on `audit` | Over-privileged: DELETE on business tables (defeats soft delete), full DML on outbox, SELECT on all-tenant audit |
| `app_migrator` | NOSUPERUSER, **BYPASSRLS** | ALL on schemas, DDL | Acceptable only if strictly CI-only; also the only role capable of publishing the outbox (PC-TS-04) |
| `app_readonly_rep` | NOBYPASSRLS | USAGE; SELECT on `app` | **Non-functional**: with the restrictive-only policy it reads nothing (PC-TS-01); "scoped to specific tenant" is not expressible without a policy |
| `audit_logger` | NOBYPASSRLS | USAGE on audit; INSERT on audit tables | OK |
| *missing* | — | — | `outbox_publisher` / worker role absent (PC-TS-04) |

`DELETE` on `app` for `app_runtime` also contradicts the soft-deletion architecture (C05 §1.4, C06 §2, C15 §3.4) — the runtime role should not be able to hard-delete business rows at all.

---

## 5. Audit & Retention Assessment

| Requirement | Design | Verdict |
|---|---|---|
| Append-only by construction | trigger raises on UPDATE/DELETE (C09 §3.2) | PARTIAL — trigger only; no grant revocation (PC-TS-07) |
| Actor attribution mandatory | `actor_user_id UUID NULL` + undefined `app.current_user_id` | **FAIL** (PC-TS-05) |
| Audit cannot be rewritten by app role | `app_runtime` has INSERT+SELECT on audit, no UPDATE/DELETE | OK |
| Audit readable only by owning tenant | no RLS on audit | **FAIL** (PC-TS-02) |
| Audit trigger captures all sensitive tables | attached to 5 tables, uses non-existent `id` column | **FAIL** (PC-TS-06) |
| Retention per Russian law | 5 years hard-coded while L-006 unresolved | PARTIAL (PC-TS-10) |
| Partitioning for volume | quarterly RANGE on `recorded_at`, PK includes partition key | OK |
| Erasure vs ledger retention | C11 §4.3 de-identification procedure described in prose only | PARTIAL — no schema-level support (no anonymisation tombstone table, no column-level policy) |

---

## 6. Findings Summary

| ID | Severity | Subject | Owner decision required |
|---|---|---|---|
| PC-TS-01 | **Critical** | RESTRICTIVE-only RLS policy with zero PERMISSIVE → deny-all; scenarios 1/2/5 cannot pass | no (evidence of executed test required) |
| PC-TS-02 | **Critical** | `audit.audit_records` has no RLS; `app_runtime` can read all tenants' audit snapshots (PII) | no |
| PC-TS-03 | High | Outbox has no RLS; app role can read/modify/delete other tenants' events | no |
| PC-TS-04 | High | No publisher/worker role; only viable path is the BYPASSRLS role the handoff forbids | no |
| PC-TS-05 | High | `app.current_user_id` never set; `actor_user_id` nullable → audit has no actor | no |
| PC-TS-06 | High | Audit trigger uses `OLD.id`/`NEW.id`, columns that do not exist under the PK convention | no |
| PC-TS-07 | Medium | Ledger/audit immutability by trigger only; UPDATE/DELETE not revoked from runtime role | no |
| PC-TS-08 | Medium | Scenario 3 asserts wrong SQLSTATE (`check_violation` vs `insufficient_privilege`) | no |
| PC-TS-09 | Medium | Personal-tenant 1:1 claims have no CHECK/unique enforcement | no |
| PC-TS-10 | Medium | 5-year audit retention hard-coded ahead of L-006 legal validation | **yes** (or accept as interim) |

Critical: 2. High: 4. Medium: 4. Low: 0.

## 7. Verdict for this scope

**FAIL** — two Critical findings. The tenancy architecture is conceptually sound (transaction-local context, FORCE RLS, WITH CHECK, NULLIF fail-safe) but its central mechanism does not function as written (PC-TS-01), and the audit trail — the evidence layer for every other control — is both cross-tenant readable (PC-TS-02) and non-functional as a trigger (PC-TS-06). These must be remediated before Package C can be approved or Package D started.
