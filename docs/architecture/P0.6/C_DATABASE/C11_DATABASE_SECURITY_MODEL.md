# C11 — Database Security Model

**Package:** P0.6-C — Database Architecture  
**Artifact:** C11  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — R1 REMEDIATED, AWAITING INDEPENDENT RE-REVIEW (not approved)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x  
**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. Purpose, Scope and Verification Status

C11 is the **security model**: the layers that protect tenant data, the threats they
address, and the Russian regulatory obligations (152-FZ, class K1) the design is trying
to satisfy. Enforcement mechanics live in C04 (roles, grants, RLS policies, session
context); this document does not restate them in a second, drifting form — it classifies
each control, states what it does and does not cover, and records what has been proven.

### 1.1 Verification status (read before relying on anything below)

**No security behaviour described in this document — and in particular no RLS behaviour
— has been execution-verified in R1.** R1 was a documentation remediation: no database
was contacted, no DDL applied, no policy exercised, no test executed. Every control is a
*design claim* with a stated evidence requirement; the package's entire RLS mechanism is
specified, not proven.

| Claim class | Evidence in R1 | Evidence required before approval |
|---|---|---|
| RLS isolates tenants | design only | C04 §13 scenarios 1–6 executed, transcripts attached |
| Missing context fails closed | design only | C04 §13.4, §14 T6 executed |
| Audit trail is tenant-isolated | design only | C04 §14 T1 executed |
| Audit trail is immutable | design only | C04 §14 T2 executed (privilege layer *and* trigger layer) |
| Outbox is tenant-isolated and publishable | design only | C04 §14 T3, T4 executed |
| Audit rows carry an actor | design only | C04 §14 T5, T6 executed |
| Losing the runtime credential does not expose data | design only | C04 §14 T3/N-series executed as `app_runtime` |
| 152-FZ compliance | **not asserted** | legal review of §5; L-006 and L-007 resolutions |

The distinction matters because the previous revision of this document asserted
compliance properties ("every query affecting personal data records records the
initiating user identifier") that the schema could not deliver. Those claims are listed
and withdrawn in §8.

---

## 2. Security Philosophy: Layered, and Honest About Each Layer

Defence in depth is the design intent (RP-017). Layering only helps if each layer is
described with its real boundary, so every control below states its failure mode.

```
+----------------------------------------------------------------------------------------------------+
|                            Database security layers and their boundaries                           |
+----------------------------------------------------------------------------------------------------+
| L1  Network & wire      TLS 1.3, private subnets, Unix socket for local hops                       |
|                         Fails if: a credential is stolen from a host inside the network            |
| L2  Role separation     app_runtime: DML only, NOBYPASSRLS, no DELETE on ledger/audit/outbox       |
|                         Fails if: app_migrator credentials are reachable from a runtime host       |
| L3  Row-level security  permissive tenant policy + restrictive NOT NULL policy, fail-closed loud   |
|                         Fails if: a role holds BYPASSRLS, or TRUNCATE, or the claim is unverified  |
| L4  Field encryption    AES-256-GCM for integration credentials, Argon2id for passwords            |
|                         Fails if: the key lives next to the ciphertext                             |
| L5  Audit integrity     privilege revocation + immutability trigger + mandatory actor attribution  |
|                         Fails if: a DDL-capable role disables the trigger AND holds UPDATE         |
| L6  Pool isolation      set_config(..., true): context dies at COMMIT/ROLLBACK                     |
|                         Fails if: any code path sets the GUC at session scope                      |
+----------------------------------------------------------------------------------------------------+
```

Each "fails if" is a control that must be tested, not a rhetorical flourish: §6 maps
them to the tests that discharge them.

---

## 3. Layer Specifications

### 3.1 L1 — Network and wire

* TLS 1.3 with `sslmode=verify-full` for every TCP connection; `pg_hba.conf` rejects
  `hostssl`-less entries for the application subnets.
* Backend→PgBouncer hops inside the cluster use Unix sockets with `0770` permissions on
  the socket directory, so a container escape into a sibling pod is required to reach
  the socket.
* Port 5432 is never published; access is limited to application and CI subnets.

Boundary: this layer protects the *channel* and the *reachability* of the database. It
does not protect against a compromised application host, which is exactly why L2/L3
exist.

### 3.2 L2 — Role separation (grants, not intentions)

The runtime role is `app_runtime`: `NOSUPERUSER`, `NOBYPASSRLS`, `NOCREATEDB`,
`NOCREATEROLE`, `NOINHERIT`, no DDL, no `TRUNCATE`. The full matrix with per-grant
justification is C04 §10; the security-relevant deltas from the previous revision are:

| Previous grant | Corrected grant | Security reason |
|---|---|---|
| `SELECT, INSERT, UPDATE, DELETE` on `app` | `SELECT, INSERT, UPDATE`; `DELETE` and `TRUNCATE` revoked | business rows are soft-deleted; hard delete destroys audit subjects and ledger referents |
| `UPDATE, DELETE` on `app.ledger_entries`, `app.posting_legs` | revoked | append-only ledger (INV-038): immutability no longer depends on a single trigger |
| `SELECT, INSERT, UPDATE, DELETE` on `outbox` | `SELECT, INSERT` on `outbox.outbox_events` only | the request path may emit events; it may not rewrite or delete them |
| `SELECT, INSERT` on `audit` | `SELECT, INSERT` on `audit.audit_records`, tenant-scoped by RLS, no `UPDATE`/`DELETE` | audit snapshots contain full-row PII; they must be neither cross-tenant readable nor mutable |
| (no publisher role) | `outbox_publisher`: **no table privileges**, `EXECUTE` on two functions | the only cross-tenant path is a reviewed, bounded function — not a blanket policy |
| (no auditor role) | `platform_auditor`: `SELECT` on `audit.audit_records` only | sanctioned cross-tenant read (B09 §10), write-impossible |
| `audit_logger` role | retired | the audit trigger writes as the invoker under the invoker's tenant context |

`app_migrator` retains `BYPASSRLS` and DDL because Alembic cannot operate otherwise.
That is a **residual risk**, not a control: see §4 R2. No other role holds `BYPASSRLS`,
and no runtime connection string is derived from `app_migrator`.

### 3.3 L3 — Row-level security and fail-closed context

C04 owns the DDL. The security properties this layer is claimed to provide:

1. **Tenant-scoped visibility.** One permissive policy per table grants
   `tenant_id = app.require_tenant_id()`; one restrictive policy narrows with
   `tenant_id IS NOT NULL`. Permissive policies are OR-ed into the grant; restrictive
   policies are AND-ed onto it. A table with no permissive policy grants nothing —
   which is why the previous "one restrictive policy" design denied all access.
2. **Loud fail-closed.** With no bound tenant, the policy expression raises SQLSTATE
   `42501` instead of returning zero rows. A silent empty result is indistinguishable
   from an empty tenant and hides misconfiguration; an error does not.
3. **Write injection blocked.** `WITH CHECK` on the same expression rejects any row
   whose `tenant_id` is not the transaction tenant, and the audit trigger additionally
   rejects `tenant_id` mutation on `UPDATE`.
4. **Coverage includes audit and outbox.** Both schemas are `ENABLE` + `FORCE` RLS.
   Previously neither had RLS, so both were cross-tenant read/write surfaces for the
   runtime role.

Boundary: RLS validates the **tenant claim**, never the caller's *entitlement* to it.
Authorisation (does this user hold an active membership in this tenant?) is an
application-layer control (B09 §11.1, A09). RLS also does not protect `TRUNCATE` and is
not applied to foreign-key validation — both are handled by privilege revocation and by
composite keys in C05, not by policies.

### 3.4 L4 — Field-level cryptographic protection

| Data | Mechanism | Notes |
|---|---|---|
| `public.user_credentials.password_hash` | Argon2id, memory 64 MB, iterations 3, parallelism 4 | plaintext never persisted; parameters are a baseline to be re-tuned as hardware changes |
| `app.integration_adapters.credentials_encrypted` (`BYTEA`) | AES-256-GCM, per-tenant data key wrapped by a master key (HSM or KMS) | AEAD: ciphertext is bound to tenant and adapter id as associated data |
| `public.user_mfa_devices.secret_encrypted` | envelope encryption, same master-key hierarchy | rotation re-wraps data keys without rewriting rows |
| `app.documents` object bodies | not encrypted at the database layer | MinIO/S3 server-side encryption is a storage-layer control (Package D), **not** a database claim |

Boundary that the previous revision blurred: **encryption at rest does not affect query
visibility.** A role that can `SELECT` an encrypted column reads the plaintext through
the application's decryption path. Confidentiality for those columns therefore rests on
L2/L3, not on L4. L4 protects backups, volume snapshots and stolen media.

Key management is a dependency, not a delivered control: no HSM/KMS integration exists
in R1, and no key-rotation test has been run.

### 3.5 L5 — Audit integrity and attribution

The audit trail is the evidence layer for every other control, so it carries three
independent protections:

1. **Privilege layer.** `app_runtime` holds `SELECT` (tenant-scoped) and `INSERT` only.
   `UPDATE`/`DELETE` are revoked, so tampering fails with `42501` before any trigger
   runs. This was the PC-TS-07 gap: a trigger-only design collapses if the trigger is
   disabled or has a bug.
2. **Isolation layer.** `audit.audit_records` is `ENABLE` + `FORCE` RLS. Reads are
   tenant-scoped; the only cross-tenant reader is `platform_auditor`, which cannot
   write. Partitions carry no direct grants, so a query cannot sidestep the parent's
   policies.
3. **Attribution layer.** Every mutation of an audited table writes
   `actor_type` (`USER`/`SERVICE`/`WORKER`) and either `actor_user_id` (human) or
   `actor_service_id` (system, derived from `session_user`). A row with neither is
   rejected by `ck_audit_actor_attribution`. The trigger extracts the entity key from
   `to_jsonb(row) ->> TG_ARGV[0]`, so it works for `deal_id`-style primary keys — the
   previous `OLD.id` reference raised `record "new" has no field "id"` on every audited
   table.

Boundary, stated plainly: **`SELECT` is not audited.** Read access to client and
document data is recorded by application access logs (A09/S5) if and when those exist;
this document does not claim row-level read auditing, and §4 R8 records the gap.
`platform_auditor` cross-tenant reads are *supposed* to be logged (B09 §10) — no
mechanism in this design does so. That is an accepted, listed gap.

### 3.6 L6 — Connection-pool transactional isolation

`set_config(name, value, true)` is transaction-local. At `COMMIT`/`ROLLBACK` the value
is discarded; because no session-level value is ever set, the setting becomes unset and
the next borrower of the pooled socket starts clean. C04 §11 defines the prologue
(`app.bind_session`), the reset assertions and the prohibition on session-scope `SET`.

Boundary: correctness depends on every code path using `is_local = true`. A single
`set_config(..., false)` or `SET app.current_tenant_id = ...` reintroduces cross-request
leakage, and no database-side guard can detect it (the GUC can be read but not
distinguished as local vs session by a policy). This is a code-review control and a test
control (C04 §13.6c), not a DDL control.

---

## 4. Threat Model

| # | Threat | Mitigated by | Residual risk |
|---|---|---|---|
| T1 | SQL injection adds `OR 1=1`, or omits `WHERE tenant_id` | L3 policies: the predicate is applied by the executor, not the query author | none beyond RLS correctness; unverified in R1 |
| T2 | Stolen `app_runtime` credential | L2/L3: DML only, tenant-scoped, no `DELETE`, no DDL, no `BYPASSRLS` | attacker can act **within any tenant it can name** — R1 (below) |
| T3 | Stolen `outbox_publisher` credential | L2: no table privileges; only `claim_batch`/`mark_published` | attacker can consume/complete events across tenants (denial + payload read), cannot alter payloads or delete history |
| T4 | Stolen `app_migrator` credential (`BYPASSRLS` + DDL) | CI-only credential, no runtime network path, secret manager, no role membership in the app path | **total compromise**; privileged-operation logging is not specified anywhere in Package C |
| T5 | Compromised API process legitimately binds a foreign tenant | A09 middleware membership check (application layer) | RLS cannot distinguish a malicious bind from a legitimate one |
| T6 | Insider DBA reads data | L4 (encrypted columns) for credentials only; RLS is bypassed by superusers | no protection for business rows; no privileged-operation logging specified |
| T7 | Backup / snapshot exfiltration | L4 field encryption; storage-level encryption (Package D) | unencrypted business columns are exposed; not verified |
| T8 | Audit tampering to hide an action | L5 privilege revocation + trigger + partition-level grant denial | a role with both DDL and `UPDATE` (only `app_migrator`) can defeat both |
| T9 | Reused pooled connection leaks a tenant | L6 `is_local` + reset assertions | a code path using session scope defeats it; test C04 §13.6c is the detector |
| T10 | Cross-tenant FK reference creates a data path | C05 composite `(tenant_id, <pk>)` keys | must be verified in C05; RLS does not apply to RI checks |

---

## 5. Russian Regulatory Obligations (152-FZ, class K1)

This section states what the design does and — explicitly — which legal conclusions are
**not** drawn. Legal validation is owned by C14 (L-006, L-007) and by counsel; no
statutory period or certification is asserted here.

### 5.1 Storage localisation (L-007)

Design constraint: primary database, backups and read replicas must reside in data
centres inside the Russian Federation. This is a deployment requirement on Package D's
infrastructure; **no evidence exists in R1** that any environment satisfies it, and the
architecture cannot enforce it. Recorded as an open dependency, not a compliance claim.

### 5.2 Personal data inventory and minimisation

| Store | Personal data present | Protection |
|---|---|---|
| `public.users`, `public.user_credentials` | identity, contact, credential hash | global by design; no RLS (documented residual R3 in C04 §15) |
| `app.clients` | name, phone, e-mail, SNILS, passport data | RLS tenant isolation; audited on mutation |
| `app.documents` (+ versions, extracted data) | scans and OCR text of identity documents | RLS tenant isolation; audited on mutation; object bodies in S3 (Package D) |
| `audit.audit_records` | full-row JSONB snapshots of the above | RLS tenant isolation; immutable |
| `outbox.outbox_events` | aggregate state inside `event_payload` | RLS tenant isolation; publisher path reads cross-tenant by construction |

Minimisation rule: `old_values`/`new_values` snapshots must be column-filtered per
audited table so that secrets (credential hashes, MFA secrets, integration credentials)
never enter the audit trail. This is a **trigger-configuration requirement**; the
current generic trigger snapshots the whole row and therefore **violates** it for
credential-bearing tables. No credential-bearing table is in the audited set today;
the constraint must be enforced before one is added.

### 5.3 Data subject rights: erasure vs. retention

A 152-FZ erasure request cannot delete rows that the accounting and audit regime
requires. The design therefore distinguishes:

* **Business rows** (`app.clients`, `app.documents`, …): soft delete (`deleted_at`), then
  de-identification — personal identifiers overwritten with deterministic tombstones
  while surrogate keys survive, so ledger and audit references remain resolvable.
* **Ledger rows** (`app.ledger_entries`, `app.posting_legs`): never erased; they retain
  references to the now-de-identified client. Immutability is a privilege-layer property
  (C04 §10.2), so de-identification cannot silently rewrite them.
* **Audit rows**: never erased by the runtime role; erasure is expressed through the
  de-identification of the subject, not the deletion of the evidence.

Status: the procedure is described; **no de-identification routine, tombstone table or
test exists**. The previous revision described this as if designed in full; it is not.

### 5.4 Class K1 (уровень защищённости K1)

The design provides controls that are *consistent with* K1 expectations for database
access control: identified and authenticated subjects, role-based least privilege,
per-tenant isolation, security-event registration, and integrity protection of the
audit trail. **K1 certification is not claimed.** The following K1-relevant controls are
absent in R1 and would be prerequisites for any certification attempt: security-event
logging of privileged operations (`pgaudit` or equivalent), integrity verification of
the DBMS itself, a documented key-management procedure, and a monitoring/incident
process.

---

## 6. Retention and Deletion Policy (resolves PC-TS-10)

The previous revision hard-coded "5 years per 152-FZ / 115-FZ" into the partitioning
design while C14 (L-006) records the statutory period as unresolved (candidates cited
there: 3, 5 and 75 years). A legal conclusion must not be baked into a partition
cadence.

```sql
CREATE TABLE IF NOT EXISTS audit.retention_policy (
    policy_key         text PRIMARY KEY,
    retention_months   int  NOT NULL CHECK (retention_months BETWEEN 1 AND 1200),
    legal_basis        text NOT NULL,
    is_provisional     boolean NOT NULL DEFAULT true,
    effective_from     timestamptz NOT NULL DEFAULT clock_timestamp(),
    reviewed_by        text NULL,
    reviewed_at        timestamptz NULL
);

INSERT INTO audit.retention_policy
    (policy_key, retention_months, legal_basis, is_provisional)
VALUES
    ('AUDIT_RECORDS', 60,
     'Interim default pending legal validation L-006 (3 vs 5 vs 75 years unresolved)',
     true)
ON CONFLICT (policy_key) DO NOTHING;
```

Rules that follow from this table:

1. **Partition cadence is independent of retention.** `audit.audit_records` is
   quarter-partitioned (C02 §5.2) because quarters are a convenient unit for detach and
   archive, not because the law says five years.
2. **Retention is enforced by a maintenance job** that reads
   `audit.retention_policy.retention_months` and detaches partitions older than the
   policy horizon. Any horizon below 36 months is rejected by the job (guard against a
   policy row edited by mistake), and the job is a no-op while
   `is_provisional = true` beyond the guard floor.
3. **L-006 resolution is a data change**, not a migration: counsel's answer updates one
   row, `is_provisional` becomes `false`, `reviewed_by`/`reviewed_at` are set.
4. **Outbox retention is operational, not legal** (30 days, C02 §5.1) and is stated
   separately so it cannot be confused with the audit horizon.
5. **Financial records** are governed by C14's own determination; this document asserts
   no period for the ledger.

The table lives in `audit`, is owned by `app_migrator`, and is granted to nobody at
runtime: it is configuration read by a maintenance job, not by the application.

---

## 7. Verification Obligations Before Approval

Package C may not be approved, and Package D may not consume these documents as
"security verified", until the following have been executed and their transcripts
attached to the R1 remediation report:

| # | Obligation | Discharged by |
|---|---|---|
| V1 | Six tenancy scenarios pass with the stated SQLSTATEs | C04 §13 |
| V2 | Audit cross-tenant read returns 0 rows | C04 §14 T1 |
| V3 | Audit `UPDATE`/`DELETE` denied at the privilege layer | C04 §14 T2 |
| V4 | Outbox read isolation and write denial | C04 §14 T3 |
| V5 | Publisher claims across tenants, cannot read the table directly | C04 §14 T4 |
| V6 | Audit trigger fires on real `deal_id`/`document_id` keys | C04 §14 T5 |
| V7 | Human mutation without an actor is rejected | C04 §14 T6 |
| V8 | Policy conformance query passes for every table in `app` | C04 §6.3 |
| V9 | Pooled reuse under load leaks no tenant | C04 §13.6c |
| V10 | Legal review of §5 and §6 completes; L-006 and L-007 resolved | C14 / counsel |

---

## 8. Claims Withdrawn in R1

Removed because the corrected design does not support them. Each is listed so the
re-review can confirm nothing survives by accident.

| Withdrawn claim (previous text) | Why it was false | Replacement statement |
|---|---|---|
| "If `app.current_tenant_id` is unset or manipulated, 0 rows are returned **or** a `check_violation` is raised" | the policy was restrictive-only, so it returned 0 rows even *with* context; and RLS `WITH CHECK` raises `42501`, never `23514` | missing context raises `42501` with a guard message; cross-tenant inserts raise `42501` from the policy — C04 §4, §13.3, §13.4 |
| "`app_runtime` … `SELECT`, `INSERT`, `UPDATE`, `DELETE` on `app` and `outbox`" | over-privileged: `DELETE` defeats soft delete and outbox history; `UPDATE` on outbox lets a request forge publication | C04 §10.2 |
| "Every query affecting personal data records the initiating user identifier" | `SELECT` is not audited at all, and `app.current_user_id` was set by nobody | every **mutation** of an audited table records a verified actor; reads are not audited (see §3.5, §5.2) |
| "Database triggers prevent updating or deleting audit records. Any attempt raises an uncatchable exception" | true only while the trigger exists; a trigger-only design is a single point of failure and the runtime role previously held `UPDATE` | privilege revocation first, trigger second — C04 §7.4 |
| "Kernel-Level RLS: tenant_id cannot be spoofed" | the mechanism as specified granted nothing; and a compromised app process can bind any tenant id | RLS prevents cross-tenant reads/writes **for the bound tenant claim**; entitlement is an application control |
| "Audit logs are preserved for 5 years per 152-FZ, 115-FZ" | statutory period unresolved (L-006) | configurable policy with a provisional 60-month default — §6 |
| "152-FZ/K1 compliance" framing throughout | no executed controls, no privileged-operation logging | controls *consistent with* K1 expectations; certification not claimed — §5.4 |

---

## 9. Residual Risk Register (security view)

Consolidated from C04 §15; repeated here because this is the document a compliance
reviewer reads first.

| # | Risk | Compensating control | Status |
|---|---|---|---|
| R1 | Application can bind any tenant id | A09 middleware membership check | not implemented |
| R2 | `app_migrator` holds `BYPASSRLS` + DDL | CI-only path, no runtime credentials | partial; no privileged-operation audit |
| R3 | `public.users`/`public.tenants` global, no RLS | application authorisation | by design, documented |
| R4 | `platform_auditor` reads across tenants, access not logged | separate credential, `SELECT`-only | reading not audited — gap |
| R5 | `TRUNCATE` bypasses RLS | privilege never granted | control in place (DDL) |
| R6 | FK checks bypass RLS | C05 composite tenant keys | to verify in C05 |
| R7 | No RLS behaviour execution-verified | §7 verification obligations | open — blocks approval |
| R8 | Read access to PII not audited | A09/S5 application logs | not implemented |
| R9 | Key management (HSM/KMS) not integrated | none | open |
| R10 | Storage localisation (L-007) unverified | none | open, Package D |

---

## R1 Changes

**Resolved findings:** PC-TS-01, PC-TS-02, PC-TS-03, PC-TS-04, PC-TS-05, PC-TS-06,
PC-TS-07, PC-TS-08, PC-TS-09, PC-TS-10.

| Finding | Resolution in this document |
|---|---|
| PC-TS-01 (Critical) | L3 rewritten: permissive/restrictive composition stated with the deny-all root cause; no policy DDL duplicated here (C04 §4, §6 owns it); the false "0 rows or check_violation" claim withdrawn (§8) |
| PC-TS-02 (Critical) | L5 states audit is `ENABLE`+`FORCE` RLS with a tenant-scoped read policy and a bounded `platform_auditor` exception; the previous "every query is attributed" claim withdrawn (§3.5, §8) |
| PC-TS-03 (High) | §3.2 grant table: outbox reduced to `SELECT, INSERT` on `outbox_events`; isolation listed as an L3 property |
| PC-TS-04 (High) | `outbox_publisher` with zero table privileges and `EXECUTE` on two functions; threat T3 states its blast radius |
| PC-TS-05 (High) | §3.5 attribution layer: `actor_type` + `actor_user_id`/`actor_service_id`, `ck_audit_actor_attribution`; RP-013 attribution now scoped to mutations, not reads |
| PC-TS-06 (High) | §3.5: trigger extracts the key via `TG_ARGV[0]`, audited tables must pass their PK column |
| PC-TS-07 (Medium) | §3.2 and §3.5: ledger/audit immutability is privilege revocation **plus** trigger, not trigger alone |
| PC-TS-08 (Medium) | §8 withdrawal table: `42501 insufficient_privilege`, never `23514 check_violation`, for RLS rejections |
| PC-TS-09 (Medium) | 1:1 tenant ownership is a schema constraint (C04 §2.1); this document's tenancy description no longer relies on convention |
| PC-TS-10 (Medium) | §6: retention becomes a configurable, explicitly provisional policy row; no statutory period asserted |

**Explicit non-claims added in R1:** no RLS behaviour executed (§1.1), no K1
certification (§5.4), no read auditing (§3.5), no key-management integration (§3.4), no
storage-localisation evidence (§5.1). Withdrawn claims are enumerated in §8 so that
nothing contradicted by the corrected design survives in this file.
