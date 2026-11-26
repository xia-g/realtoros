# P0.6-D AUDIT AND OUTBOX REVIEW — Package D (pkg-backend-002)

## 1. Review Header

| Attribute | Value |
|-----------|-------|
| **Review** | Independent Architecture Acceptance Review — P0.6-D1 |
| **Artifacts reviewed** | D09 (Audit Logging Integration), D08 (Transactional Outbox Integration) |
| **Canonical inputs** | Package C C09 (audit & compliance persistence), C08 (transactional outbox), C04 (tenancy & RLS), C15 (Package D handoff) |
| **Review date** | 2026-11-22 |
| **Method** | Static document-against-document comparison, including line-by-line D09 vs C09 comparison (read-only; no runtime verification) |

## 2. Scope

Verify per the review mandate (Sections F and G):
- D09 vs C09 line by line: canonical audit table and schema names.
- Investigate the apparent naming difference: D09 `audit.audit_logs` vs Package C `audit.audit_records`. Determine terminology vs real contract divergence.
- Actor identity, immutable audit semantics, audit event vocabulary, transactional consistency, trigger/application responsibilities, audit failure behavior.
- Outbox: publisher permissions, SECURITY DEFINER contracts, `claim_batch` and `mark_published`, lease lifecycle, crash recovery, retry and backoff, dead-letter behavior, deduplication, aggregate event sequencing, publisher shutdown and restart.

## 3. Audit Architecture — D09 vs C09 (line-by-line comparison)

### 3.1 Table and schema name — REAL CONTRACT DIVERGENCE (Critical)

| Element | D09 (Package D) | C09 (Package C) | Status |
|---------|-----------------|-----------------|--------|
| Table | `audit.audit_logs` | `audit.audit_records` | **DIVERGENT** |
| Partitions | `audit.audit_logs_yYYYYmMM` (monthly) | `audit.audit_records_yYYYYqQ` (quarterly) | **DIVERGENT** |
| Primary key | `log_id` (UUID, implied single-column) | `(recorded_at, audit_record_id)` composite (partition key must be in PK) | **DIVERGENT** |
| Partition cadence | Monthly | Quarterly | **DIVERGENT** |
| Actor columns | `actor_id` (UUID), `actor_type` | `actor_user_id` (UUID NULL), `actor_type`, `actor_service_id` (VARCHAR) | **DIVERGENT** |
| Attribution constraint | None specified | `ck_audit_actor_attribution` CHECK (USER→user+no-service; SERVICE/WORKER→service+no-user) | **DIVERGENT** |
| Action vocabulary | Business actions (`DEAL.ADVANCE_STAGE`, `DOC.SIGNED`, `ACC.JOURNAL_POSTED`, `AI.TOOL_INVOKED`, `CONSENT.GRANTED`) | Restricted to `INSERT`/`UPDATE`/`DELETE` via `ck_audit_action_type` CHECK | **DIVERGENT** |
| Before/after columns | `before_state`, `after_state` (JSONB) | `old_values`, `new_values` (JSONB) | Naming divergent |
| Timestamp column | `timestamp` | `recorded_at` | **DIVERGENT** |
| IP/UA columns | `client_ip`, `user_agent` | `ip_address`, `user_agent` | Naming divergent |
| Immutability | Trigger-only ("row-level triggers abort UPDATE/DELETE") | Four layers: L1 privilege revoke + L2 RLS FORCE + L3 trigger + L4 ownership | **DIVERGENT** (D09 weaker) |
| Tenant FK | None stated (D09 doesn't discuss tenant_id FK) | `tenant_id` UUID NOT NULL, deliberate NO FK to public.tenants (audit rows outlive tenant archival) | **DIVERGENT** |

**Evidence:** D09 §1 lines 17–18; D09 §2 lines 31–46 (AuditEntry dataclass); D09 §4 lines 76–105 (INSERT into audit.audit_logs); C09 §4.1 lines 346–391 (audit_records CREATE TABLE with composite PK, ck_audit_actor_attribution, ck_audit_action_type); C09 §4.2 lines 410–425 (quarterly partitions); C09 §2 (four immutability layers); C05 §10.3 (tenant_id deliberate no-FK).

**This is a real contract divergence, not mere terminology.** The table name, primary key structure, partition cadence, actor attribution model, action vocabulary, and immutability enforcement model all differ. Package D's D09 cannot be implemented against Package C's C09 without reconciliation.

**Finding D1-AUD-01 (Critical):** Audit table name and contract divergence (`audit.audit_logs` vs `audit.audit_records`). Cross-referenced as D1-CRIT-02 in the main review.

---

### 3.2 Immutability semantics — D09 weaker than C09 (High)

D09 §1: "At the PostgreSQL level, table `audit.audit_logs` is protected by row-level triggers that abort any `UPDATE` or `DELETE` statement." This is trigger-only (L3 in C09's model).

C09 §2 explicitly rejects trigger-only as insufficient (defeatable by disabled trigger, trigger bug, SECURITY DEFINER path, or TRUNCATE). C09 mandates four independent layers:
- L1: REVOKE UPDATE, DELETE, TRUNCATE from `app_runtime`
- L2: ENABLE + FORCE RLS, no UPDATE/DELETE policy
- L3: BEFORE UPDATE/DELETE row triggers + BEFORE TRUNCATE statement triggers
- L4: Table ownership by `app_migrator`, DDL CI-only

**Finding D1-AUD-02 (High):** D09 specifies trigger-only immutability; C09 mandates four layers. Cross-referenced as D1-HIGH-02 in the main review.

**Evidence:** D09 §1 lines 17–18; C09 §2 lines 70–84.

---

### 3.3 Actor identity and attribution

D09 `AuditEntry`: `actor_id: Optional[UUID]`, `actor_type: str` ('USER' | 'SERVICE' | 'WORKER'). Single actor identity column.

C09 `audit_records`: `actor_user_id` (UUID NULL, FK to public.users), `actor_type`, `actor_service_id` (VARCHAR(64) NULL), with `ck_audit_actor_attribution` CHECK enforcing:
- USER → actor_user_id NOT NULL, actor_service_id NULL
- SERVICE/WORKER → actor_user_id NULL, actor_service_id NOT NULL
- No anonymous rows (neither set = invalid)

D09 does not express this mutual-exclusion constraint. Its `actor_id` column cannot represent the SERVICE/WORKER service-identity case without a user.

**Finding D1-AUD-03 (Medium):** Audit actor attribution model diverges from C09 `ck_audit_actor_attribution`; D09 cannot express SERVICE identity without a human user. Cross-referenced as D1-LOW-03 in the main review (elevated to Medium here given the attribution constraint is security-critical).

**Evidence:** D09 §2 lines 31–46; C09 §4.1 lines 370–377 (ck_audit_actor_attribution).

---

### 3.4 Audit event vocabulary

D09 §3 catalog uses business-action vocabulary: `DEAL.ADVANCE_STAGE`, `DOCUMENT.SIGN`, `ACC.JOURNAL_POSTED`, `AI.TOOL_INVOKED`, `CONSENT.GRANTED`.

C09 `ck_audit_action_type` CHECK restricts `action_type` to `INSERT`/`UPDATE`/`DELETE` only — "The vocabulary is exactly the three mutations this trail can witness. A new action type is a migration, not a configuration change."

D09's business-action vocabulary cannot be stored directly in C09's `audit_records.action_type` column (would violate the CHECK). D09 does not explain how business actions map to the three mutation types.

**Finding D1-AUD-04 (Medium):** D09 audit event vocabulary (`DEAL.ADVANCE_STAGE` etc.) is incompatible with C09 `action_type` CHECK (`INSERT`/`UPDATE`/`DELETE` only). No mapping specified.

**Evidence:** D09 §3 lines 54–62; C09 §4.1 lines 379–390 (ck_audit_action_type).

---

### 3.5 Transactional consistency and trigger responsibilities

D09 §4 `AuditRecorder.record_transactional` inserts audit rows directly within the active business transaction via `session.execute(INSERT INTO audit.audit_logs ...)`. This is application-driven, inline recording.

C09 §2–§4 specifies audit immutability via database triggers and RLS, with the audit table partitioned and RLS-scoped. C15 §8.3 states "no `UPDATE`/`DELETE` statements against `audit.audit_records`" and immutability enforced twice (revoked privileges + trigger). C09 does not specify an application-side `AuditRecorder` writing directly; the trigger model (`app.fn_audit_entity_changes`) is the C09 mechanism.

D09 does not address:
- RLS on the audit table (C04 §7, C12 T2.9 requires audit RLS)
- The `ck_audit_actor_attribution` trigger guard
- Partition-aware inserts (quarterly partitions)

**Finding D1-AUD-05 (Medium):** D09 application-driven audit recording does not reconcile with C09 trigger/RLS/partition model; no RLS or partition handling specified in D09.

**Evidence:** D09 §4 lines 75–105; C09 §4 (partitions, RLS references); C04 §7 (audit RLS); C15 §8.3.

---

### 3.6 Audit failure behavior

D09 does not specify audit failure behavior (what happens when the audit insert fails — should the business transaction abort? Is audit a best-effort or mandatory sidecar?).

C09 INV-070 / INV-071: audit is mandatory and tamper-proof; every audit record references a tenant. C04 §9.2 / C15 require audit attribution. If the audit insert fails, the business transaction must not silently succeed.

**Finding D1-AUD-06 (Medium):** No audit failure behavior specified (mandatory vs best-effort, transaction abort on audit failure).

**Evidence:** D09 (no failure behavior section); C09 INV-070/INV-071 (C18).

---

## 4. Transactional Outbox — D08 vs C08

### 4.1 Producer atomicity — PASS (structurally aligned)

D08 §2.1 and §2.2 describe the UnitOfWork outbox staging: aggregate state change + outbox row insert in the same transaction, commit atomically. This aligns with C08 §5 producer sequence (aggregate UPDATE + dedup + sequence + outbox in one statement set, one transaction).

**Evidence:** D08 §2.1 lines 47–79; C08 §5 lines 397–462.

---

### 4.2 `event_id` global uniqueness — MISSTATED (High)

D08/D03 imply `event_id` is a unique event identity in `outbox.outbox_events`.

C08 §1.3 explicitly states: **`event_id` is NOT globally unique in `outbox.outbox_events`.** The partitioned table PK is `(occurred_at, event_id)`. Global event identity is enforced by the non-partitioned side table `outbox.event_dedup` (PK on `event_id`). C08 §3.1–3.4 rejects Design A (non-partitioned unique PK) and Design C (application-only), selecting Design B (dedup side-table).

D08 does not mention `outbox.event_dedup`, `outbox.aggregate_sequences`, or the dedup gate at all.

**Finding D1-OUT-01 (High):** Outbox `event_id` global uniqueness misstated; `outbox.event_dedup` dedup side-table and `outbox.aggregate_sequences` ordering authority not specified in Package D. Cross-referenced as D1-HIGH-03 in the main review.

**Evidence:** D08 §2 (OutboxEventRecord, no dedup); C08 §1.3, §2.2, §2.3 (event_dedup, aggregate_sequences); C08 §3.2 (Design B selected).

---

### 4.3 Publisher permissions and SECURITY DEFINER — NOT SPECIFIED in D08

C04 §8.2 / C15 §6 specify the publisher path:
- `outbox_publisher` role: LOGIN, NOBYPASSRLS, NO table privileges, only `USAGE` on schema `outbox`, may `EXECUTE outbox.claim_batch(int,int)` and `outbox.mark_published(uuid,timestamptz,text,text)`.
- `outbox_definer` (NOLOGIN) owns the functions with column-list UPDATE (cannot rewrite `event_payload` or `tenant_id`).
- `app_runtime` gets `42501` on `claim_batch` (EXECUTE not granted).
- Publisher never reads business tables (`app.*`); no `USAGE` on schema `app`.

D08 §3 describes the publisher daemon conceptually but does not specify:
- `outbox_publisher` role restrictions
- SECURITY DEFINER functions `claim_batch`/`mark_published`
- Column-limited UPDATE on the definer
- `app_runtime` 42501 on claim_batch

**Finding D1-OUT-02 (High):** Publisher security contract (SECURITY DEFINER, role restrictions, column-limited UPDATE) not specified in D08; publisher permissions diverge from C04 §8.2/C15 §6.

**Evidence:** D08 §3 (publisher daemon, no security contract); C04 §8.2, §10.1; C15 §6.

---

### 4.4 `claim_batch` and `mark_published` signatures

D08 §3 sequence diagram: `claim_batch(50, 30)`, `mark_published(event_id)`.

C08 §6 / C15 §6 specify `claim_batch(batch_size, lease_seconds)` and `mark_published(event_id, occurred_at, status, outcome, error)`. D08's `mark_published(event_id)` is a simplified signature that omits `occurred_at`, `status`, `outcome`, `error` parameters.

C15 §6.5 discloses a divergence: C08 §6.1 says `FAILED` is never written in R1 (failed attempt → PENDING with backoff), while C04 §8.2's `mark_published` accepts `'FAILED'` as a status. Package D does not address this.

**Finding D1-OUT-03 (Medium):** `claim_batch`/`mark_published` signatures and the `FAILED` status divergence (C08 vs C04) not reconciled in D08.

**Evidence:** D08 §3 diagram lines 98–116; C08 §6; C15 §6.5 (FAILED divergence).

---

### 4.5 Lease lifecycle and crash recovery

D08 §3: lease via `claim_batch(50, 30)` (30s lease), `release_claim(event_id, error)` on failure, dead-letter at attempts >= 5.

C08 §6: lease with `locked_until`, `claimed_at`, `claimed_by`; expired-lease reclaim via sweep (no `release_claim` function — the sweep reclaims PROCESSING rows where `locked_until < NOW()`); `attempts` counts **failed** attempts (not claim count); dead-letter at 5 failed attempts; exponential backoff; `next_attempt_at`.

D08 mentions `release_claim` which does not exist in C08's state machine (reclaim is via the expired-lease sweep). D08 does not define the exponential backoff formula or `next_attempt_at` calculation.

**Finding D1-OUT-04 (Medium):** Lease lifecycle diverges — D08 `release_claim` vs C08 expired-lease sweep; backoff formula not defined; `attempts` semantics unclear (claim counter vs failure counter).

**Evidence:** D08 §3 diagram; C08 §6.1–6.5 (state machine, lease, attempts, backoff).

---

### 4.6 Dead-letter behavior

D08 §3 diagram: `mark_dead_letter(event_id, error)` → DLQ alert.

C08 §2.4 / C15 §7.4: `outbox.outbox_dead_letter` archive table, one-way, no unique constraint on `event_id` (replayed failed events produce multiple archive rows), `dead_letter_reason` CHECK (`MAX_ATTEMPTS`, `LEASE_EXHAUSTED`, `MANUAL`), triage is an operator action (no automatic retry of dead letters), replay resets status to PENDING with attempts=0.

D08 does not specify `outbox.dead_letter` table, the archive-is-copy semantics, operator triage, or replay contract.

**Finding D1-OUT-05 (Medium):** Dead-letter archive contract (`outbox.outbox_dead_letter`, operator triage, replay) not specified in D08.

**Evidence:** D08 §3 diagram; C08 §2.4; C15 §7.4.

---

### 4.7 Consumer deduplication and aggregate sequencing

D08 §4: consumers must deduplicate on `event_id` and verify `aggregate_seq` is strictly consecutive; out-of-order events go to a reordering buffer.

C08 §7 / C15 §7: at-least-once delivery, dedup on `event_id` in consumer's own store in the same transaction as state change, order on `aggregate_seq` (never `occurred_at`), gap = waiting condition not error, DLQ triage operator action.

D08 §4 is broadly aligned with C08 §7 but does not specify the consumer's own dedup store table or the `aggregate_seq` allocation mechanism (`outbox.aggregate_sequences`).

**Finding D1-OUT-06 (Medium):** Consumer dedup store contract and `aggregate_sequences` ordering authority not specified in D08.

**Evidence:** D08 §4; C08 §7, §2.3.

---

### 4.8 Publisher shutdown and restart

D08 §3 does not specify graceful shutdown (SIGTERM/SIGINT), in-flight task completion, lease release on shutdown, or restart behavior.

C12 / C08 imply worker lifecycle but D08 does not address it. D12 §3.3 mentions graceful shutdown generically for workers but not the outbox publisher specifically.

**Finding D1-OUT-07 (Low):** Publisher shutdown/restart and lease release on termination not specified.

**Evidence:** D08 (no shutdown section); D12 §3.3 (generic worker shutdown, not outbox-specific).

---

## 5. Findings Register (this review area)

| ID | Severity | Finding |
|----|----------|---------|
| D1-AUD-01 | Critical | `audit.audit_logs` (D09) vs `audit.audit_records` (C09) — real contract divergence (table, PK, partitions, vocabulary, immutability) |
| D1-AUD-02 | High | Trigger-only immutability (D09) vs four-layer C09 |
| D1-AUD-03 | Medium | Actor attribution model diverges from C09 `ck_audit_actor_attribution` |
| D1-AUD-04 | Medium | Business-action vocabulary incompatible with C09 `action_type` CHECK (`INSERT`/`UPDATE`/`DELETE`) |
| D1-AUD-05 | Medium | Application-driven AuditRecorder vs C09 trigger/RLS/partition model |
| D1-AUD-06 | Medium | No audit failure behavior specified |
| D1-OUT-01 | High | `event_id` global uniqueness misstated; `event_dedup`/`aggregate_sequences` not specified |
| D1-OUT-02 | High | Publisher SECURITY DEFINER/role contract not specified |
| D1-OUT-03 | Medium | `claim_batch`/`mark_published` signatures; `FAILED` status divergence |
| D1-OUT-04 | Medium | Lease lifecycle (`release_claim` vs sweep); backoff formula undefined |
| D1-OUT-05 | Medium | Dead-letter archive contract not specified |
| D1-OUT-06 | Medium | Consumer dedup store + `aggregate_sequences` not specified |
| D1-OUT-07 | Low | Publisher shutdown/restart not specified |

---

## 6. Evidence

| Source | Location | What it establishes |
|--------|----------|---------------------|
| D09 §1–4 | `D09_AUDIT_LOGGING_INTEGRATION.md` | audit_logs table, trigger-only immutability, AuditEntry, AuditRecorder, business-action vocabulary |
| C09 §1–4 | Package C C09 | audit_records table, composite PK (recorded_at, audit_record_id), quarterly partitions, ck_audit_actor_attribution, ck_audit_action_type, four immutability layers |
| C09 §2 | Package C C09 | trigger-only immutability explicitly rejected; four layers L1–L4 |
| C05 §10.3 | Package C C05 | tenant_id deliberate no-FK on audit_records |
| C04 §7, §8.2 | Package C C04 | audit RLS; publisher SECURITY DEFINER contract |
| C08 §1–7 | Package C C08 | outbox_events partitioned PK, event_dedup, aggregate_sequences, claim_batch/mark_published, state machine, dead-letter, consumer contract |
| C15 §6, §7, §8.3 | Package C C15 | Package D outbox publisher contract, FAILED divergence, no UPDATE/DELETE on audit |
| C18 INV-070/071 | Package C C18 | audit immutability and tenant attribution invariants |

---

## 7. Verdict on Audit and Outbox

**FAIL.** The audit and outbox designs are **not consistent** with Package C:

- **Critical:** D09 `audit.audit_logs` vs C09 `audit.audit_records` is a real contract divergence (table name, PK, partitions, attribution, vocabulary, immutability model).
- **High:** D09 trigger-only immutability is weaker than C09's four-layer model; D08 misstates `event_id` uniqueness and omits the `event_dedup` dedup mechanism; D08 omits the publisher SECURITY DEFINER/role contract.
- **Medium:** Actor attribution, action vocabulary, AuditRecorder vs trigger model, claim/mark_published signatures, lease lifecycle, dead-letter archive, consumer dedup store — all unreconciled.

D2 implementation must not begin on the audit or outbox layer until D1-AUD-01 and D1-OUT-01/02 are corrected and Package C is owner-approved. No database runtime behavior was verified in this review.
