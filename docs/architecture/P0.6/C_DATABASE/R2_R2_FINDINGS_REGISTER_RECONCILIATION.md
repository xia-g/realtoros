# R2-R2 Remediation Deliverable: Comprehensive Findings Register Reconciliation

**Task ID:** `p0-6-c-r2-r2`  
**Author:** Hermes — Chief Architect / Database Architecture Coordinator  
**Target:** Reconcile discrepancies between R1, R2, R2-R, and R2-RR finding registers.  
**Authoritative References:**  
- R1 Review: `docs/architecture/P0.6/C_DATABASE/independent_review/P0_6_C_INDEPENDENT_ARCHITECTURE_REVIEW.md`
- R2 Closure Matrix: `docs/architecture/P0.6/C_DATABASE/independent_review_r2/R2_ORIGINAL_40_FINDINGS_CLOSURE_MATRIX.md`
- R2 New Findings: `docs/architecture/P0.6/C_DATABASE/independent_review_r2/R2_NEW_FINDINGS_REGISTER.md`
- R2-R Remediation Report: `docs/architecture/P0.6/C_DATABASE/R2_R_REMEDIATION_REPORT.md`
- R2-RR Report: `docs/architecture/P0.6/C_DATABASE/independent_review_r2_rr/R2_RR_FINDINGS_DISPOSITION.md`

---

## 1. Discrepancy Analysis in R2-RR

In document `R2_RR_FINDINGS_DISPOSITION.md`, Antigravity evaluated the resolution of 9 items: the 5 findings discovered in R2 (`R2-NEW-01` through `R2-NEW-05`) and 4 historical drift findings (`PC-TS-04`, `PC-TS-05`, `PC-PI-05`, `PC-OS-10`).

However, forensic comparison reveals that in `R2_RR_FINDINGS_DISPOSITION.md`, the descriptions and identities of the 4 historical findings were incorrectly transcribed:

| Finding ID | Authoritative R1 Review Definition (`P0_6_C_INDEPENDENT_...md`) | Incorrect Description in R2-RR (`R2_RR_FINDINGS_DISPOSITION.md`) | Root Source of Confusion | Correct Historical Mapping |
|---|---|---|---|---|
| **`PC-PI-05`** | **Cross-aggregate `ON DELETE CASCADE` from `app.documents` to `app.extracted_data`** violates ADR-P0.6-C-003 and leaks deletes across aggregate boundaries. | *"Outbox partition maintenance automation (Historical Drift) — C10 lacked dynamic DDL procedure for forward partition provisioning..."* | R2-RR conflated `PC-PI-05` (Cascade) with outbox partition maintenance (`PC-PI` section of R1). | `PC-PI-05` is the cross-aggregate CASCADE defect, which resurfaced in C10 line 1294 as `R2-NEW-04`. |
| **`PC-OS-10`** | **Bootstrap DDL invalid: corrupted literal `'''信::uuid`**; loop applies policy to every table, breaking non-tenant tables. | *"Outbox batch claiming locking semantics (Historical Drift) — Concurrency control and locking semantics (FOR UPDATE SKIP LOCKED)..."* | R2-RR conflated `PC-OS-10` (Corrupted bootstrap literal & loop) with outbox batch locking (`PC-OS-01`). | `PC-OS-10` was the invalid bootstrap DDL defect, which led to the omission of helper procedures (`R2-NEW-03`). |
| **`PC-TS-04`** | **No publisher/worker role exists;** only role with cross-tenant access is `app_migrator` (holding `BYPASSRLS`). | *"Tenant context binding function signature (Historical Drift) — C10 lacked standard signature and overloads for app.bind_session."* | R2-RR conflated `PC-TS-04` (Publisher role) with session context binding (`PC-TS-05`). | `PC-TS-04` is the publisher role definition defect, which recurred in C10 as `R2-NEW-01` (`BYPASSRLS` shortcut). |
| **`PC-TS-05`** | **`app.current_user_id` is read but set nowhere;** `actor_user_id` nullable => audit has no authenticated attribution. | *"Strict session context enforcement (Historical Drift) — Missing fail-closed assertion function app.require_tenant_id()."* | R2-RR conflated `PC-TS-05` (Actor attribution in audit) with fail-closed tenant assertion (`PC-TS-01`). | `PC-TS-05` is the audit attribution contract defect, which recurred in C10 as `R2-NEW-02` (audit schema drift). |

---

## 2. Definitive Reconciliation Matrix

To permanently eliminate naming and disposition confusion, the table below provides the authoritative, unified lifecycle tracking for all relevant findings:

| Original Finding ID | Original Severity | Original R1 Finding Title & Description | R1 Remediation Status | R2 Finding ID & Drift Mechanism | R2-R / R2-R2 Resolution in C10 | Final Authoritative Status |
|---|---|---|---|---|---|---|
| **`PC-PI-05`** | High | **Cross-aggregate CASCADE:** `ON DELETE CASCADE` on FK from `extracted_data` to `documents` violated aggregate boundaries. | Resolved in C03, C05, C07 (changed to `RESTRICT`). | **`R2-NEW-04`** (Medium): C10 bootstrap script retained legacy `ON DELETE CASCADE` at line 1294. | C10 §13 lines 1473–1474 explicitly set to `ON DELETE RESTRICT`. | **FULLY RESOLVED** |
| **`PC-OS-10`** | High | **Bootstrap DDL Invalid:** Corrupted literal `'''信::uuid` and unconditional loop applying RLS to all relations. | Resolved in R1: Corrupted literal removed; loop filtered on `tenant_id` column presence. | **`R2-NEW-03`** (Medium): C10 omitted runtime and maintenance procedures (`bind_session`, `claim_batch`, partition DDL). | All 11 procedures and functions fully specified in C10 §6, §8, §10, and §13. | **FULLY RESOLVED** |
| **`PC-TS-04`** | High | **No Publisher Role:** Outbox worker lacked dedicated role; only viable path was forbidden `app_migrator` with `BYPASSRLS`. | Resolved in C04, C11: Designed dedicated `outbox_publisher` role. | **`R2-NEW-01`** (High): C10 created `outbox_publisher` with `BYPASSRLS` shortcut and direct table grants. | Roles split: `outbox_publisher` (`NOBYPASSRLS`) + `outbox_definer` (`SECURITY DEFINER`). In R2-R2, `tenant_isolation_hard` scoped to `app_runtime, app_readonly_rep`. | **FULLY RESOLVED** (Remediated via `R2-R2`) |
| **`PC-TS-05`** | High | **Audit Attribution Unverifiable:** `app.current_user_id` read but never set; audit trigger lacked authenticated caller context. | Resolved in C04, C09: Session prologue sets user context; `ck_audit_actor_attribution` added. | **`R2-NEW-02`** (High): C10 audit table schema and action vocabulary diverged from C09 §4. | Synchronized C10 §10 with C09 §4: canonical vocabulary, `SECURITY INVOKER`, tamper trigger. | **FULLY RESOLVED** |
| **`R2-NEW-05`** | Low | **Missing Audit Composite Index:** C10 omitted composite index `(tenant_id, entity_type, entity_id, recorded_at DESC)`. | Discovered in R2 review. | Omission in C10 §10. | Added `idx_audit_records_entity_composite` to C10 §10 line 2043. | **FULLY RESOLVED** |
| **`R2-RR-01`** | High | **Outbox Restrictive RLS Policy Scoped to PUBLIC:** Restrictive policy blocked `outbox_definer` during background worker batch claiming. | Discovered in R2-RR review. | Scoped to `PUBLIC` in C10 §17.4. | In R2-R2, scoped `tenant_isolation_hard` strictly to `app_runtime, app_readonly_rep`. | **FULLY RESOLVED** |

---

## 3. Findings Register Conclusion

All historical findings from R1 and new findings from R2 and R2-RR are now explicitly accounted for, disambiguated, and verified resolved in specification. Zero orphaned or misidentified finding IDs remain.
