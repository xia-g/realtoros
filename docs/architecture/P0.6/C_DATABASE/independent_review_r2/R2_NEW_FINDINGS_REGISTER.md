# REALTOROS — P0.6-C-R2 INDEPENDENT ARCHITECTURE REVIEW
## New Architectural & Implementation Findings Register (R2)

**Role:** Antigravity — Independent Principal Architect / Database Architect / Security Architect  
**Package:** `pkg-database-002` (P0.6-C Database Architecture)  
**Task ID:** `p0-6-c-r2`  
**Review Target:** Post-Remediation Package C Artifacts  
**Baseline Git HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Review Date:** 2026-11-22  

---

### 1. Executive Summary

During the R2 review, Antigravity identified **5 new architectural and implementation findings** (0 Critical, 2 High, 2 Medium, 1 Low). 

Importantly, none of these findings represent fundamental flaws in the target architecture design; rather, all 5 stem from **divergence between the normative architecture documents (C04, C05, C07, C08, C09, C11) and the canonical bootstrap initialization script (C10)**. 

Because C10 is intended to serve as the executable baseline for Package D migrations and local sandbox provisioning, these discrepancies must be reconciled.

---

### 2. Register of New Findings

```
================================================================================
FINDING ID:      R2-NEW-01
SEVERITY:        High
AFFECTED SLICE:  Slice R2-A (Tenancy & Security) / Slice R2-B (Outbox)
AFFECTED FILES:  C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md (vs C04, C11, R1 Report)
================================================================================
DESCRIPTION:
In C04 §8, C11 §3.1, and Section 4.1 of the R1 Remediation Report, the architecture
explicitly promises:
  "No application or worker role holds BYPASSRLS... outbox_publisher role has
   NO table access; cross-tenant reads are mediated via a dedicated NOLOGIN
   outbox_definer role and SECURITY DEFINER function outbox.claim_batch()."

However, in the actual bootstrap DDL of C10 (Line 475):
  CREATE ROLE outbox_publisher WITH LOGIN PASSWORD 'placeholder' BYPASSRLS CONNECTION LIMIT 20;
  GRANT SELECT, UPDATE ON ALL TABLES IN SCHEMA outbox TO outbox_publisher;

Furthermore, `outbox_definer` and `outbox.claim_batch()` are NEVER created anywhere in C10.
C10 implements the exact insecure shortcut that R1 claimed was eliminated.

IMPACT:
If C10 is executed as written, the `outbox_publisher` worker process runs with
full `BYPASSRLS` privileges in PostgreSQL, violating the least-privilege boundary
and the dual-policy security model established in ADR-P0.6-C-003.

REQUIRED REMEDIATION:
1. In C10 §3, revoke `BYPASSRLS` from `outbox_publisher`:
   CREATE ROLE outbox_publisher WITH LOGIN NOBYPASSRLS CONNECTION LIMIT 20;
2. Create role `outbox_definer WITH NOLOGIN NOINHERIT;`.
3. Add the DDL for `outbox.claim_batch()` as defined in C04 §8, owned by `outbox_definer`.
4. Grant EXECUTE on `outbox.claim_batch()` to `outbox_publisher`.
5. Revoke direct SELECT/UPDATE on `outbox.outbox_events` from `outbox_publisher`.
```

```
================================================================================
FINDING ID:      R2-NEW-02
SEVERITY:        High
AFFECTED SLICE:  Slice R2-A (Tenancy & Security - Audit Subsystem)
AFFECTED FILES:  C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md (vs C09)
================================================================================
DESCRIPTION:
C09_AUDIT_AND_COMPLIANCE_PERSISTENCE.md specifies a modernized audit schema:
- Columns: `actor_type` ('USER', 'SERVICE', 'SYSTEM'), `actor_user_id`, `actor_service_id`.
- Constraints: `ck_audit_actor_type`, `ck_audit_actor_attribution` (ensuring actor_user_id
  is NOT NULL when actor_type = 'USER'), `ck_audit_action_type`.
- Action vocabulary: `CHECK (action_type IN ('INSERT', 'UPDATE', 'DELETE'))`.
- Trigger: `app.fn_audit_entity_changes` defined as SECURITY INVOKER.

However, in C10:
- `audit.audit_records` DDL lacks `actor_type`, `actor_service_id`, and `ck_audit_actor_attribution`.
- C10's trigger writes action types: `'RECORD_CREATED'`, `'RECORD_UPDATED'`, `'RECORD_DELETED'`.
- C10's trigger is defined as SECURITY DEFINER instead of SECURITY INVOKER.

IMPACT:
1. If C09's table definition is used, C10's audit trigger will immediately fail with
   a `check_violation` constraint error due to the mismatch in action vocabulary.
2. In C10, automated audit attribution to services versus human users is impossible
   because the columns and constraints do not exist in the bootstrap DDL.

REQUIRED REMEDIATION:
Synchronize `audit.audit_records` table definition and `app.fn_audit_entity_changes`
trigger in C10 §7 and §10 to match the exact schema and vocabulary specified in C09.
```

```
================================================================================
FINDING ID:      R2-NEW-03
SEVERITY:        Medium
AFFECTED SLICE:  Slice R2-A / Slice R2-B (Bootstrap Completeness)
AFFECTED FILES:  C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md
================================================================================
DESCRIPTION:
Several stored procedures and functions specified across the design documents are
missing from the canonical bootstrap script in C10:
1. `app.bind_session(p_tenant_id uuid, p_user_id uuid, p_actor_type text)` (defined in C04 §7;
   mandatory for application runtime session prologue in C15 §5).
2. `outbox.claim_batch(...)` and `outbox.mark_published(...)` (defined in C04 §8 / C08 §4).
3. `outbox.fn_ensure_partitions()` and `outbox.fn_retire_partition()` (defined in C08 §9).
4. `app.fn_validate_extraction_payload()` and `app.fn_sync_extracted_canonical_columns()`
   (defined in C07 §3).

IMPACT:
C10 cannot be executed standalone to bootstrap a fully functional local development
environment, because core runtime procedures and maintenance functions are missing.

REQUIRED REMEDIATION:
Incorporate the missing stored procedures and triggers from C04, C07, and C08 into
the appropriate sections of C10.
```

```
================================================================================
FINDING ID:      R2-NEW-04
SEVERITY:        Medium
AFFECTED SLICE:  Slice R2-C (Persistence & Invariant Integrity)
AFFECTED FILES:  C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md (Line 1294)
================================================================================
DESCRIPTION:
In resolving finding `PC-PI-05`, C03, C05, and C07 updated the cross-aggregate foreign key
from `app.extracted_data_records` to `app.documents` from `ON DELETE CASCADE` to
`ON DELETE RESTRICT`, preserving Aggregate boundary integrity (A-11 Document vs A-12 ExtractedData).

However, in C10 Line 1294:
  document_id UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE CASCADE,
  document_version_id UUID NOT NULL REFERENCES app.document_versions(version_id) ON DELETE CASCADE,

C10 retains `ON DELETE CASCADE`, directly contradicting C03, C05, C07, ADR-P0.6-C-007,
and the remediation report.

IMPACT:
If a document record is deleted, its extracted OCR and classification data would be
cascaded out of existence rather than halted by `RESTRICT`, violating ADR-P0.6-C-007.

REQUIRED REMEDIATION:
Change `ON DELETE CASCADE` to `ON DELETE RESTRICT` for `document_id` and `document_version_id`
on `app.extracted_data_records` in C10 Line 1294.
```

```
================================================================================
FINDING ID:      R2-NEW-05
SEVERITY:        Low
AFFECTED SLICE:  Slice R2-A (Audit Query Performance)
AFFECTED FILES:  C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md
================================================================================
DESCRIPTION:
C09 §3 specifies an index on `audit.audit_records(tenant_id, entity_type, entity_id)`
to support entity audit timeline queries. C10 created indexes on `created_at` and
`tenant_id`, but omitted the composite index on `(entity_type, entity_id)`.

IMPACT:
Sub-optimal query performance when fetching audit history for a specific business entity
(e.g., viewing audit trail for Deal #123).

REQUIRED REMEDIATION:
Add `CREATE INDEX idx_audit_entity ON audit.audit_records(tenant_id, entity_type, entity_id);`
to C10 §10.
```

---

### 3. Summary & Remediation Roadmap

All 5 new findings are **contained entirely within the bootstrap script C10**. The architectural designs in C01 through C09 and C11 through C18 are sound and do not require conceptual restructuring. 

Hermes can resolve all 5 findings in a single targeted update to `C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md` prior to Package D migration execution.
