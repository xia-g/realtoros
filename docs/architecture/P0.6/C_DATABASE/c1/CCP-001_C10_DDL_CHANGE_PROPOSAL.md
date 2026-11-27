# CCP-001 — C10 DDL Change Proposal (C1 Findings Remediation)

**Proposer:** Opus 5.5 (orchestrator), work item `p0-6-c-c1`
**Target artifact:** `backend/migrations/ddl/canonical_schema_bootstrap.sql` (C10 S7.22 zone)
**Baseline:** commit `1ca792b`, branch `p0-6-full-state-sync`
**Status:** PROPOSED — NOT APPLIED. Requires owner authorization before execution.
**Scope of authorization:** ONLY the changes in this document (CHANGE-1…6). The alembic baseline-migration defects (path fallback, asyncpg multi-command) are **explicitly OUT OF SCOPE** and are handled in a separate proposal, CCP-000 — approval of CCP-001 does NOT authorize them.
**Findings addressed:** CRIT-03, CRIT-04, MAJ-01, MAJ-03, MAJ-04, MAJ-05, MAJ-06 (+ MIN-01 deferred note only).

**Change policy:** every change is idempotent (`IF NOT EXISTS` / `DROP … IF EXISTS` first), keeps `search_path = pg_catalog, pg_temp` discipline, and preserves RLS tenant isolation. Order matters: CHANGE-1a before CHANGE-1b/1; CHANGE-4 requires nothing (schema_version exists); CHANGE-5 replaces the sync function body.

---

## CHANGE-1 — Tenant-composite foreign keys (CRIT-03)

**1a. Parent guarantee — HARD PREREQUISITE for 1b (verified 2026-11-27: parents lack unique indexes).**
`app.documents` has only `documents_pkey (document_id)`; `app.document_versions` has only `uq_document_versions_number (document_id, version_number)` — neither provides the `(tenant_id, …)` unique key the composite FK requires. CREATE CONSTRAINT in 1b will FAIL unless 1a is applied first. 1a and 1b must be applied as one unit, in this order:
```sql
CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_tenant_document
    ON app.documents (tenant_id, document_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_document_versions_tenant_version
    ON app.document_versions (tenant_id, version_id);
```
**1b. Child FKs (replaces single-column FKs):**
```sql
ALTER TABLE app.extracted_data_records
    DROP CONSTRAINT IF EXISTS extracted_data_records_document_id_fkey;
ALTER TABLE app.extracted_data_records
    ADD CONSTRAINT fk_edr_tenant_document
    FOREIGN KEY (tenant_id, document_id)
    REFERENCES app.documents (tenant_id, document_id) ON DELETE RESTRICT;

ALTER TABLE app.extracted_data_records
    DROP CONSTRAINT IF EXISTS extracted_data_records_document_version_id_fkey;
ALTER TABLE app.extracted_data_records
    ADD CONSTRAINT fk_edr_tenant_document_version
    FOREIGN KEY (tenant_id, document_version_id)
    REFERENCES app.document_versions (tenant_id, version_id) ON DELETE RESTRICT;
```
**Risk:** LOW. UUID-v7 document_ids are globally unique in practice; the composite constraint only adds the tenant-match guarantee. Existing data must satisfy `(tenant_id, document_id)` consistency — verified by CHECK query in §Pre-apply validation.

## CHANGE-2 — Q1 serving index (CRIT-04)

```sql
CREATE INDEX IF NOT EXISTS idx_edr_tenant_document
    ON app.extracted_data_records (tenant_id, document_id);
```
CHANGE-2b (deferred, needs Q1 latency data): covering `(tenant_id, document_id, document_version_id)`.

## CHANGE-3 — Soft-delete exclusion from read paths (MAJ-01)

**HARD CONSTRAINT (owner-mandated): the existing pair `tenant_isolation_allow` (PERMISSIVE) and `tenant_isolation_hard` (RESTRICTIVE) MUST NOT be altered, dropped, or recreated.** This change only ADDS one new RESTRICTIVE SELECT policy. Bootstrap's RLS DO-loop must gain the same addition so clean bootstrap reproduces it.

Read-path exclusion of soft-deleted rows, implemented as an additional RESTRICTIVE policy (never permissive — a permissive read policy could be bypassed by dropping the permissive pair, whereas restrictive policies always intersect):

```sql
CREATE POLICY tenant_read_not_deleted ON app.extracted_data_records
    AS RESTRICTIVE FOR SELECT
    USING (deleted_at IS NULL);
```
- Tenant isolation stays with `tenant_isolation_hard` (RESTRICTIVE, FOR ALL, tenant predicate) — untouched.
- Writes (UPDATE setting `deleted_at`) remain possible: the restrictive SELECT policy does not apply to UPDATE.
- The bootstrap DO-loop gains, after `tenant_isolation_hard`, a conditional: tables having a `deleted_at` column AND listed in the C1 read-path set (`app.extracted_data_records` first; extensible) get `tenant_read_not_deleted` with `DROP POLICY IF EXISTS` for idempotency.
- Alternative (B) — VIEW/application-level filter only — rejected: bypassable via direct SQL, contradicts fail-closed posture (ADR-P0.6-C-006).

## CHANGE-4 — Registry FK for class/version pairing (MAJ-03 + MAJ-04)

```sql
ALTER TABLE app.extracted_data_records
    DROP CONSTRAINT IF EXISTS ck_extracted_class;  -- no-op: constraint does not exist at 1ca792b (kept for idempotency across revisions)
ALTER TABLE app.extracted_data_records
    ADD CONSTRAINT fk_edr_class_version
    FOREIGN KEY (document_classification, schema_version)
    REFERENCES app.document_class_schemas (document_class, schema_version);
```
The 9-value closed set lives only in `document_class_schemas` (enforced there by `ck_dcs_class`) + registry rows. `fn_validate_extraction_payload` remains for required-key validation (its job per C07 §3.1(c)); the composite FK makes the class/version pairing declarative — currently it is trigger-enforced only.

## CHANGE-5 — Complete tier-1 sync (MAJ-05)

Replace `app.fn_sync_extracted_canonical_columns` body so the remaining **5** unsynced tier-1 columns mirror from `extracted_fields_payload` when tier-1 is NULL (guarded parsing; raw survives on failure per PC-OS-02). Current function (DDL lines 2135+) already handles `cadastral_number`, `transaction_price`, `contract_date`.

```sql
CREATE OR REPLACE FUNCTION app.fn_sync_extracted_canonical_columns()
RETURNS TRIGGER LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp AS $$
DECLARE p JSONB := NEW.extracted_fields_payload;
BEGIN
    NEW.cadastral_number            := COALESCE(NEW.cadastral_number, p->>'cadastral_number');
    NEW.currency                    := COALESCE(NEW.currency, p->>'currency');
    NEW.seller_inn                  := COALESCE(NEW.seller_inn, p->>'seller_inn');
    NEW.buyer_inn                   := COALESCE(NEW.buyer_inn, p->>'buyer_inn');
    NEW.seller_name                 := COALESCE(NEW.seller_name, p->>'seller_name');
    NEW.buyer_name                  := COALESCE(NEW.buyer_name, p->>'buyer_name');
    NEW.notary_registration_number  := COALESCE(NEW.notary_registration_number, p->>'notary_registration_number');
    NEW.transaction_price           := COALESCE(NEW.transaction_price,
                                        (CASE WHEN p->>'transaction_price' ~ '^\d+(\.\d+)?$'
                                         THEN (p->>'transaction_price')::numeric(15,2) END));
    NEW.contract_date               := COALESCE(NEW.contract_date,
                                        (CASE WHEN p->>'contract_date' ~ '^\d{4}-\d{2}-\d{2}$'
                                         THEN (p->>'contract_date')::date END));
    RETURN NEW;
END $$;
```
(Trigger attachment unchanged from `1ca792b` — already present.) Column names to be diffed against the live T12–T20 list at apply time; the six previously-unsynced columns are the target set.

## CHANGE-6 — Audit trail with PII masking (MAJ-06)

```sql
-- Preconditions:
-- 1) fn_audit_entity_changes' row serializer applies the C09 §4.5 mask to
--    extracted_fields_payload (passport series/number, SNILS, INN -> '***<len:N>').
-- 2) C09 §5.4 attachment list gains app.extracted_data_records (pk column: extracted_data_id).
CREATE TRIGGER trg_audit_extracted_data_records
    AFTER INSERT OR UPDATE OR DELETE ON app.extracted_data_records
    FOR EACH ROW EXECUTE FUNCTION app.fn_audit_entity_changes('extracted_data_id');
```
Note (from independent review): the audit function is `app.fn_audit_entity_changes` (DDL lines 238–387), not `fn_audit_write`. The serializer extension (PII masking of `extracted_fields_payload`) is a required part of this change and needs C09-owner sign-off, since it modifies the shared audit function's behavior.

---

## Pre-apply validation (must pass on a clean bootstrap copy)

```sql
-- 1. tenant/document consistency for CHANGE-1
SELECT count(*) FROM app.extracted_data_records e
  JOIN app.documents d ON d.document_id = e.document_id
 WHERE d.tenant_id <> e.tenant_id;                       -- must be 0
-- 2. class/version registry coverage for CHANGE-4
SELECT count(*) FROM app.extracted_data_records e
  LEFT JOIN app.document_class_schemas s
    ON s.document_class = e.document_classification AND s.schema_version = e.schema_version
 WHERE s.document_class IS NULL;                          -- must be 0
-- 3. idempotency: run full CCP-001 twice; second run is a no-op
```

## Explicitly NOT proposed
- Global UNIQUE on `extracted_data_records.cadastral_number` (MAJ-02): uniqueness authority stays on `app.properties` (INV-017); extraction records are observations, tenant-scoped non-unique. See DR-03 in the findings response.
- CHECK on `bounding_box` (MIN-01): deferred to Package D (coordinate unit unratified).
- CHECK for INV-032 (MIN-02): trigger-enforcement is correct; declarative CHECK cannot express the conditional.
- DEFAULT on `confidence_score` (MIN-03): NOT NULL without default is intentional.
- Dropping I7 (MIN-04): rejected; concurrency predicates use it.

## Rollback
Each CHANGE is independently reversible (`DROP CONSTRAINT/Index/Trigger/Policy` + restore of prior function body from git history of this file). No data migrations are involved; nothing here mutates row data.

## Out of scope → CCP-000
The alembic baseline-migration defects (absolute-path fallback, asyncpg multi-command execution) are **NOT** part of this proposal and are not authorized by its approval. See `CCP-000_BASELINE_MIGRATION_FIX.md`.
