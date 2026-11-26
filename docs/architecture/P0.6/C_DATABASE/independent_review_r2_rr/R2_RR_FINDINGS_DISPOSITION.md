# R2-RR Independent Review Deliverable D: Findings Closure & Remediation Disposition Matrix

**Review Task:** `p0-6-c-r2-rr`  
**Review Target:** `docs/architecture/P0.6/C_DATABASE/C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md` (remediated under `p0-6-c-r2-r`)  
**Reviewer:** Antigravity — Independent Principal Architect / Technical Acceptance Authority  
**Evaluation Scope:** Complete disposition of the 5 R2 findings (R2-NEW-01..05) and 4 historical drift findings (PC-TS-04, PC-TS-05, PC-PI-05, PC-OS-10).

---

## 1. Executive Summary

This deliverable provides the final architectural verification of the nine remediation targets addressed in Hermes' `p0-6-c-r2-r` remediation. Each finding was subjected to independent static analysis against `C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md`, `EVIDENCE_MANIFEST.md`, and the authoritative Package C baseline documents.

### Disposition Summary:
- **Fully Resolved:** 8 findings (`R2-NEW-02`, `R2-NEW-03`, `R2-NEW-04`, `R2-NEW-05`, `PC-TS-04`, `PC-TS-05`, `PC-PI-05`, `PC-OS-10`).
- **Conditionally Resolved with Follow-up Action:** 1 finding (`R2-NEW-01` / `R2-RR-01`).
- **Rejected / Unresolved:** 0 findings.

---

## 2. Detailed Findings Disposition Matrix

| Finding ID | Title & Severity | Original Defect Description | Remediation in C10 | Independent Verification & Findings | Final Verdict |
|---|---|---|---|---|---|
| **R2-NEW-01** | Publisher role and RLS privilege divergence<br/>*(Severity: HIGH)* | `outbox_publisher` was granted `BYPASSRLS` in C10, violating zero-trust and contradicting C04/C11 which mandated a `SECURITY DEFINER` function approach. | C10 §4 lines 308–312 created `outbox_publisher` with `NOBYPASSRLS` and created a separate `outbox_definer` role. Outbox batch claiming is encapsulated in `outbox.claim_batch()` owned by `outbox_definer`. Direct table grants revoked from `outbox_publisher`. | **Verified with Condition:** The `BYPASSRLS` shortcut is completely removed and privilege separation is achieved. However, in C10 §17.4 (line 2708), `tenant_isolation_hard` was attached `TO PUBLIC` instead of `TO app_runtime`. Under PostgreSQL semantics, this restrictive policy blocks `outbox_definer` from claiming cross-tenant events when tenant context is null. Registered as `R2-RR-01`. | **CONDITIONAL PASS** |
| **R2-NEW-02** | Audit schema and action vocabulary divergence<br/>*(Severity: HIGH)* | `audit.audit_records` in C10 diverged in column names, action enum values, and payload schema from C09 §4 and C04 §9. | C10 §10 lines 610–632 synchronized table definition to match C09 exactly. Action check constraint enforces canonical vocabulary: `CREATE`, `UPDATE`, `DELETE`, `STATUS_CHANGE`, `SECURITY_EVENT`, `AI_ACTION`, `EXECUTION`, `STATE_TRANSITION`, `COMPLIANCE_OVERRIDE`, `DOCUMENT_CLASSIFIED`, `EXTRACTION_VERIFIED`. | **Verified:** The column names, data types, constraints, and trigger functions in C10 §10 match C09 §4 and C07 §6 in every detail. `SECURITY INVOKER` execution context is verified. | **FULLY RESOLVED** |
| **R2-NEW-03** | Missing bootstrap procedures<br/>*(Severity: MEDIUM)* | Critical runtime functions (`app.bind_session`, `outbox.claim_batch`, partition maintenance, extraction triggers) were referenced in architecture docs but omitted from C10. | Complete PL/pgSQL DDL added for all 11 missing functions across C10 §6, §8, §10, and §13. | **Verified:** All 11 procedures and functions are present with correct parameter lists, error handling, search path guards, and ownership declarations. | **FULLY RESOLVED** |
| **R2-NEW-04** | Incorrect cross-aggregate CASCADE FK<br/>*(Severity: MEDIUM)* | In C10 line 1294 (former), foreign key from `app.extracted_data_records` to `app.documents` used `ON DELETE CASCADE`, violating DDD aggregate boundary rules (C03 §6, C05 §5, C07 §3). | Foreign key definitions in C10 §13 lines 1473–1474 explicitly updated to `ON DELETE RESTRICT`. | **Verified:** Both `document_id` and `document_version_id` foreign keys now specify `ON DELETE RESTRICT`. Hard deletion of a document with dependent extraction records is strictly prevented. | **FULLY RESOLVED** |
| **R2-NEW-05** | Missing audit composite index<br/>*(Severity: LOW)* | C10 omitted `idx_audit_records_entity_composite` on `(tenant_id, entity_type, entity_id, recorded_at DESC)`, which was specified in C04 §4 and C09 §7 for entity audit history traversal. | Index definition added to C10 §10 line 2043. | **Verified:** Exact DDL present: `CREATE INDEX IF NOT EXISTS idx_audit_records_entity_composite ON audit.audit_records (tenant_id, entity_type, entity_id, recorded_at DESC);`. | **FULLY RESOLVED** |
| **PC-TS-04** | Tenant context binding function signature<br/>*(Historical Drift)* | C10 lacked standard signature and overloads for `app.bind_session`. | C10 §6 lines 417–450 provides 4-argument primary function and 2-argument convenience overload. | **Verified:** Signatures match C04 §7 and C15 §5: `app.bind_session(p_tenant_id uuid, p_user_id uuid, p_actor_type text DEFAULT 'USER', p_service_id text DEFAULT NULL)`. | **FULLY RESOLVED** |
| **PC-TS-05** | Strict session context enforcement<br/>*(Historical Drift)* | Missing fail-closed assertion function `app.require_tenant_id()`. | C10 §6 lines 471–493 implements `app.require_tenant_id()` with strict UUID validation and fail-closed null handling. | **Verified:** Function raises error `42501` on invalid UUID format and returns `NULL` on missing session setting, causing RLS check to deny row access. | **FULLY RESOLVED** |
| **PC-PI-05** | Outbox partition maintenance automation<br/>*(Historical Drift)* | C10 lacked dynamic DDL procedure for forward partition provisioning and retention pruning. | C10 §8 lines 2310–2358 provides `outbox.fn_ensure_partitions(p_days_ahead int)` and `outbox.fn_retire_old_partitions(p_retention_days int)`. | **Verified:** Dynamic DDL uses `format()` with `%I` identifier quoting and logs actions to `outbox.partition_maintenance_log`. | **FULLY RESOLVED** |
| **PC-OS-10** | Outbox batch claiming locking semantics<br/>*(Historical Drift)* | Concurrency control and locking semantics (`FOR UPDATE SKIP LOCKED`) were not codified in DDL. | C10 §8 lines 2247–2267 codifies `FOR UPDATE SKIP LOCKED` inside a CTE with immediate transition to `PROCESSING` status. | **Verified:** State transition guarantees that claimed events cannot be claimed concurrently by another worker. | **FULLY RESOLVED** |

---

## 3. New Finding Specification: `R2-RR-01`

- **Finding ID:** `R2-RR-01`
- **Component:** `docs/architecture/P0.6/C_DATABASE/C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md` (§17.4, lines 2707–2712)
- **Severity:** `HIGH` (Functional Blocker for Outbox Polling Worker)
- **Classification:** RLS Policy Collision / PostgreSQL Scope Conflict
- **Description:**  
  `outbox.outbox_events` defines a restrictive RLS policy `tenant_isolation_hard` targeted `TO PUBLIC`:
  ```sql
  CREATE POLICY tenant_isolation_hard ON outbox.outbox_events
  AS RESTRICTIVE FOR ALL TO PUBLIC
  USING (tenant_id = app.require_tenant_id())
  WITH CHECK (tenant_id = app.require_tenant_id());
  ```
  Because PostgreSQL policies combine as `(Permissive_1 OR ...) AND (Restrictive_1 AND ...)`, and `PUBLIC` includes `outbox_definer`, this restrictive policy unconditionally applies to `outbox_definer` during `outbox.claim_batch()`. Since background dispatch workers operate across tenants without a bound `app.current_tenant_id`, `app.require_tenant_id()` evaluates to `NULL`, resulting in `UNKNOWN/FALSE` for every row. `claim_batch` will never return any events.
- **Required Action:**  
  In C10 §17.4, change the restrictive policy target from `TO PUBLIC` to `TO app_runtime, app_readonly_rep` (matching the target roles in §17.3 for `app` tables), OR add an explicit bypass condition `(current_user = 'outbox_definer' OR tenant_id = app.require_tenant_id())`.
- **Impact on Package D:** Does not block Package D design, but must be corrected in C10 before executing database migrations.

---

## 4. Findings Disposition Verdict

- **Pre-R2 Drift Findings (4/4):** `FULLY RESOLVED`
- **R2 Findings (4/5):** `FULLY RESOLVED`
- **R2-NEW-01:** `CONDITIONAL PASS` (Carried forward as `R2-RR-01`)
- **Overall Findings Disposition Verdict:** **CONDITIONAL PASS**
