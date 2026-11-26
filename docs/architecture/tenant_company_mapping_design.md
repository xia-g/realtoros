# TENANT-TO-COMPANY MAPPING DESIGN — Phase 0.3

**Role:** Antigravity — Principal Architect / Security Auditor  
**Mode:** STRICT READ-ONLY — DESIGN ONLY  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `e8fd1150aed30c1398cdd951ac7b99272ebca087`  
**Status:** Design proposal — NOT approved for implementation  

---

## 0. Authoritative decisions (owner-mandated)

| Decision | Value |
|---|---|
| UUID unification | REJECTED |
| `public.companies.id = 1d51315b-1a7d-494f-ae9d-ec710fb0de33` | Remains — Individual entrepreneur, INN `780527855675`, tax regime USN/PSN |
| `compliance.organization_profiles.organization_id = c5b3428e-433a-4ec8-90b4-354829dbbd93` | Remains — Pilot Test Org, INN `7700000000`, legal entity, tax regime OSNO |
| `seed_production_demo.py` | NOT modified |
| Fail-closed authorization | NOT weakened |
| Existing records | NOT automatically mapped |

---

## 1. Verified facts (read-only inspection)

### 1.1 Current mapping mechanism (broken)

`backend/api/tenant_accounting.py:30-36`:
```sql
SELECT c.id::text
  FROM public.companies c
  JOIN compliance.organization_profiles op ON op.organization_id = c.id
 WHERE op.organization_id = $1::uuid
 LIMIT 1
```
This JOIN requires `company.id == profile.organization_id`. Since `1d51315b... ≠ c5b3428e...`, the JOIN returns zero rows → `resolve_accounting_company()` returns `None` → HTTP 403 `ACCOUNTING_TENANT_UNMAPPED`.

### 1.2 Alternative broken path

`backend/application/deal_application_service.py:1033-1057` (`_resolve_organization_id`):
```python
existing = await self._session.get(OrganizationProfileTable, company_id)
if existing:
    return company_id
return None
```
This looks up `OrganizationProfileTable` by PK `organization_id = company_id` — same UUID-equality assumption, also broken.

### 1.3 Foreign key inventory (from PostgreSQL catalogs)

| Constraint | Table | Column | References | ON DELETE | ON UPDATE |
|---|---|---|---|---|---|
| `deals_organization_id_fkey` | `public.deals` | `organization_id` | `compliance.organization_profiles(organization_id)` | SET NULL | NO ACTION |
| `fk_notifications_organization_id` | `public.notifications` | `organization_id` | `compliance.organization_profiles(organization_id)` | SET NULL | NO ACTION |
| `fk_org_members_organization_id` | `public.organization_members` | `organization_id` | `compliance.organization_profiles(organization_id)` | RESTRICT | NO ACTION |
| `fk_obligations_company` | `public.obligations` | `company_id` | `public.companies(id)` | CASCADE | NO ACTION |

**No FK links `public.companies.id` ↔ `compliance.organization_profiles.organization_id`.** No FK from automation tables to `organization_profiles`. `accounting.document_intake.company_id` has NO FK constraint (verified via catalog: no FK references `document_intake`).

### 1.4 Dependent records (production DB, read-only)

| Table | Rows referencing `1d51315b...` (company) | Rows referencing `c5b3428e...` (org profile) |
|---|---|---|
| `public.companies` | 1 (itself) | 0 |
| `compliance.organization_profiles` | 0 | 1 (itself) |
| `accounting.tax_regime` | 1 (`company_id`) | N/A |
| `public.obligations` | 0 | N/A |
| `accounting.document_intake` | 0 (empty table) | N/A |
| `public.deals` | 0 (no rows match either UUID) | 0 (no rows match either UUID) |
| `public.organization_members` | N/A | 1 (`b29fa172-...`, user=`4a1a33c8-...`, role=admin, status=active) |
| `public.notifications` | N/A | 1 |
| `automation.automation_job_executions` | N/A | 1 |
| `automation.automation_tasks/reminders/escalations/dead_letters` | 0 | 0 |

### 1.5 Import script assumption (now rejected)

`backend/compliance/import_from_companies.py:74`: `organization_id = companies.id` — this import strategy explicitly assumes UUID equality, which the owner has rejected. This script does NOT run automatically and is not part of the hot path.

### 1.6 Routes depending on `get_accounting_tenant` (15 routes)

All of these routes call `resolve_accounting_company()` which uses the broken JOIN:

| File | Route(s) |
|---|---|
| `backend/api/routes/promote_to_deal.py` | POST /{id}/promote-to-deal, GET /deals/{id}/requirements, GET /deals/{id}/timeline, POST /{id}/bind-to-deal/{deal_id} |
| `backend/api/routes/deal_documents.py` | 2 routes |
| `backend/api/routes/deal_resolution.py` | 1 route |
| `backend/api/routes/documents.py` | 2 routes |
| `backend/api/routes/uploads.py` | 1 route |
| `backend/api/routes/processing.py` | 3 routes |
| `backend/api/routes/accounting.py` | 1 route |
| `backend/api/routes/routing.py` | 2 routes |
| `backend/accounting/api/routes.py` | 1 route |
| `backend/accounting/ledger/api/routes.py` | 2 routes |
| `backend/accounting/report/routes.py` | 1 route |
| `backend/accounting/tax/api/routes.py` | 3 routes |
| `backend/accounting/reconciliation/routes.py` | 1 route |

### 1.7 Import script TODO comment (verified)

`backend/compliance/import_from_companies.py:96-97`:
```
# - LegacyCompanyMapping: создать ADR-007 и mapping таблицу
#   после Stream 1, когда будет определена стратегия обратной совместимости.
```
This confirms the project already anticipated needing a separate mapping table.

---

## 2. Business rule analysis (questions 1–10)

### Q1: Can one tenant own/manage multiple accounting companies?

**UNRESOLVED — owner decision required.** The schema does not enforce cardinality. The proposed mapping table supports both 1:1 and 1:N (one organization_id → many company_id rows), but no business rule in code or migration establishes which is correct.

### Q2: Can one accounting company belong to multiple tenants?

**UNRESOLVED — owner decision required.** Same as Q1 — the mapping table design supports N:1 (many organization_id → one company_id) but no business rule establishes this.

### Q3: Does the relationship need effective dates, active status, or revocation history?

**RECOMMENDED: Yes.** The mapping is a security boundary — changing it must be auditable, revocable, and time-bounded. Without `status` and `revoked_at`, there is no way to safely decommission a mapping without deleting historical accounting records tied to the old company.

### Q4: Does mapping creation require administrator or owner approval?

**RECOMMENDED: Yes.** Mapping creation is a trust boundary establishment — it links a SaaS tenant (billing/access control) to a legal accounting entity (tax/ledger). This should require an actor with explicit authority (e.g., `accounting_admin` or `owner` role), not an unauthenticated API caller.

### Q5: How are company ownership and tenant membership independently verified?

- **Tenant membership**: `public.organization_members` — FK to `compliance.organization_profiles(organization_id)` and `public.users(id)`, status CHECK `active/suspended/revoked/archived`. Verified via `get_active_tenant_context()` (`backend/api/dependencies.py:128-202`).
- **Company ownership**: No explicit ownership table exists. `public.companies` has no `owner_id` or `created_by` FK to users. Ownership is implicit via the (broken) mapping assumption.
- **Gap**: No verified link between the user who creates a company via `POST /companies` and the company record itself.

### Q6: How do accounting services resolve company from authenticated tenant context?

Currently via `resolve_accounting_company(organization_id)` → broken JOIN → returns `None` for all tenants. With the mapping table, this becomes:
```sql
SELECT m.company_id::text
  FROM compliance.company_organization_mapping m
 WHERE m.organization_id = $1::uuid
   AND m.status = 'active'
   AND (m.revoked_at IS NULL OR m.revoked_at > now())
```

### Q7: How should Gate D resolve organization identity without trusting caller-supplied UUIDs?

Gate D (`_resolve_organization_id` in `deal_application_service.py:1033-1057`) must:
1. Accept `company_id` from the authenticated tenant context (NOT from caller body)
2. Look up `compliance.company_organization_mapping` where `company_id = :company_id AND status = 'active'`
3. Return `m.organization_id` — NOT `company_id`
4. Return `None` if no active mapping → fail closed

### Q8: Do existing endpoints/integrations assume UUID equality?

**Yes — critically.**
- `tenant_accounting.py:33` — `op.organization_id = c.id` JOIN
- `deal_application_service.py:1050` — `OrganizationProfileTable` lookup by `company_id` as PK
- `import_from_companies.py:74` — `organization_id = companies.id` import strategy
- `044_add_organization_id_to_deals.py:66-74` — backfill assumes `a.company_id` maps to `op.organization_id`

### Q9: Should mapping be scoped by role, permissions, or accounting capabilities?

**RECOMMENDED: No role-scoping on the mapping itself.** The mapping establishes the trust boundary. Role-based permissions should be checked separately (via `organization_members.role_code`). Scoping the mapping by role would create a combinatorial authorization matrix that is hard to audit.

### Q10: Can a mapping be changed safely without transferring historical accounting records?

**Yes — if the mapping is append-only with status changes.** Historical `accounting.document_intake.company_id` values remain valid as historical references. Changing a mapping from (org A → company X) to (org A → company Y) does not require updating historical rows — they remain tied to company X as historical fact. New writes use the new active mapping.

**UNRESOLVED:** Whether historical documents should be re-attributed when a mapping changes. Owner decision required.

---

## 3. Database design

### 3.1 Recommended: Dedicated mapping table `compliance.company_organization_mapping`

**Rationale vs. adding `organization_id` to `public.companies`:**

| Criterion | Dedicated mapping table | Add `organization_id` to `public.companies` |
|---|---|---|
| Cardinality flexibility | Supports 1:1, 1:N, M:1 | Enforces 1:N only (one org per company) |
| Historical preservation | Append-only with status changes | Single column — change overwrites history |
| Revocation/audit | `revoked_at`, `revoked_by` columns | No revocation history |
| Rollback safety | Drop table — no data loss | ALTER COLUMN drop — destructive |
| Existing table untouched | Yes | Modifies production table |
| Clear trust boundary | Explicit table purpose | Implicit column semantics |

**Decision: Dedicated mapping table.**

### 3.2 Schema (migration 065 design)

```sql
CREATE TABLE compliance.company_organization_mapping (
    id              UUID        NOT NULL DEFAULT gen_random_uuid(),
    organization_id UUID        NOT NULL,
    company_id      UUID        NOT NULL,
    status          VARCHAR(20) NOT NULL DEFAULT 'active',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by      VARCHAR(100),
    revoked_by      VARCHAR(100),
    revoked_at      TIMESTAMPTZ,
    CONSTRAINT pk_company_organization_mapping PRIMARY KEY (id),
    CONSTRAINT fk_mapping_organization
        FOREIGN KEY (organization_id)
        REFERENCES compliance.organization_profiles(organization_id)
        ON DELETE CASCADE,
    CONSTRAINT fk_mapping_company
        FOREIGN KEY (company_id)
        REFERENCES public.companies(id)
        ON DELETE CASCADE,
    CONSTRAINT uq_mapping_active_org_company
        UNIQUE (organization_id, company_id)
        DEFERRABLE INITIALLY IMMEDIATE,
    CONSTRAINT ck_mapping_status
        CHECK (status IN ('active', 'revoked'))
);

CREATE INDEX idx_mapping_org_active
    ON compliance.company_organization_mapping (organization_id, status)
    WHERE status = 'active';

CREATE INDEX idx_mapping_company_active
    ON compliance.company_organization_mapping (company_id, status)
    WHERE status = 'active';
```

**No automatic row insertion.** Migration creates an empty table. Existing company `1d51315b...` and organization `c5b3428e...` are NOT mapped automatically.

### 3.3 TOCTOU analysis

| Risk | Mitigation |
|---|---|
| Mapping revoked between tenant resolution and DB write | Single transaction: resolve mapping + perform write in same transaction; re-validate `status = 'active'` at write time |
| Duplicate concurrent mapping creation | `UNIQUE (organization_id, company_id)` constraint prevents duplicates; second insert fails with unique violation |
| Mapping deleted mid-request | `ON DELETE CASCADE` would orphan references — use status-based soft delete (`revoked_at`) instead of hard delete; application checks `status = 'active'` |

### 3.4 Transaction boundaries

Mapping creation/revocation: single transaction with `SELECT ... FOR UPDATE` on existing mapping rows for the same `(organization_id, company_id)` pair to prevent concurrent conflicting changes.

Accounting document writes: resolve mapping inside the same transaction as the document write; validate mapping is active at write time.

---

## 4. Security requirements

| Requirement | Implementation |
|---|---|
| Fail-closed when no active mapping | `resolve_accounting_company()` returns `None` → HTTP 403 `ACCOUNTING_TENANT_UNMAPPED` |
| No arbitrary tenant/company substitution | Company resolved exclusively from mapping table, never from caller-supplied value |
| No cross-tenant accounting document access | All accounting queries include `company_id` from resolved tenant mapping |
| No access based solely on caller `company_id` | `reject_foreign_company()` and `resolve_requested_company()` already enforce this; unchanged |
| Independent authorization of tenant + mapping | Tenant verified via `organization_members`; mapping verified via `company_organization_mapping`; both must succeed |
| No implicit mapping (name/INN/UUID) | Mapping table is the ONLY source of truth |
| No automatic mapping of existing records | Migration creates empty table; no INSERT of existing pairs |
| Auditable creation/modification/revocation | `created_by`, `revoked_by`, `revoked_at`, `updated_at` columns |

---

## 5. Application impact

### 5.1 `backend/api/tenant_accounting.py`

**Function `resolve_accounting_company`** (line 50-54): Replace `MAPPING_SQL` JOIN with mapping table query:
```sql
SELECT m.company_id::text
  FROM compliance.company_organization_mapping m
 WHERE m.organization_id = $1::uuid
   AND m.status = 'active'
   AND (m.revoked_at IS NULL OR m.revoked_at > now())
 LIMIT 1
```

**Function `get_accounting_tenant`** (line 57-73): Unchanged signature; relies on updated `resolve_accounting_company`.

### 5.2 `backend/application/deal_application_service.py`

**Function `_resolve_organization_id`** (line 1033-1057): Replace `OrganizationProfileTable` lookup by `company_id` as PK with mapping table query:
```sql
SELECT m.organization_id::text
  FROM compliance.company_organization_mapping m
 WHERE m.company_id = $1::uuid
   AND m.status = 'active'
   AND (m.revoked_at IS NULL OR m.revoked_at > now())
 LIMIT 1
```
Return `m.organization_id` (NOT `company_id`).

### 5.3 Accounting services and repositories

Any service that reads `accounting.document_intake` by `company_id` should receive `company_id` from the resolved tenant mapping, not from caller input. All 15 routes listed in section 1.6 already receive `tenant.company_id` from `get_accounting_tenant` — unchanged.

### 5.4 Document intake and processing services

`backend/api/routes/processing.py` and `backend/api/routes/uploads.py` use `tenant.company_id` from `get_accounting_tenant` — unchanged if `resolve_accounting_company` returns correct value.

### 5.5 API schemas and endpoints

No schema changes required. `TenantContext` already carries `organization_id`. `AccountingTenant` already carries `company_id`.

### 5.6 Existing tests and fixtures

- `backend/tests/unit/api/test_accounting_tenant_p0.py` — DB-free tests using fakes; need new test for mapping-table-based resolution
- `backend/tests/integration/test_deal_documents_tenant_e2e.py` — needs mapping fixture
- `backend/tests/integration/test_org_company_mapping_report.py` — already tests mapping report; extend for new table
- `backend/tests/unit/api/test_stage3_findings_reconciliation.py` — verifies router dependencies; unchanged

---

## 6. Migration 065 proposal (design only, not executed)

**Revision:** `065_create_company_organization_mapping`  
**Down revision:** `064_bootstrap_knowledge_revisions`  
**Branch:** single linear chain

### Upgrade operations
1. `CREATE SCHEMA IF NOT EXISTS compliance` (idempotent, no-op if exists)
2. `CREATE TABLE compliance.company_organization_mapping (...)` with all columns, PK, FKs, CHECK constraints
3. `CREATE INDEX idx_mapping_org_active` (partial, status='active')
4. `CREATE INDEX idx_mapping_company_active` (partial, status='active')

### Downgrade operations
1. `DROP TABLE compliance.company_organization_mapping` (no data loss — table is empty by design; if rows exist, downgrade is blocked by owner decision)
2. Optionally `DROP SCHEMA compliance IF EXISTS` — NOT recommended; other streams may use it

### Existing-data handling
- **No rows inserted.** Empty table.
- No `INSERT` of `(1d51315b..., c5b3428e...)` or any other pair.
- No data migration.

### Explicit statement
No existing company/organization pair will be inserted automatically. Owner must manually insert mapping rows via authorized admin API or direct SQL after migration.

---

## 7. Regression test matrix

| # | Test | Level | Expected result |
|---|---|---|---|
| 1 | Active mapping permits authorized access | Unit | `resolve_accounting_company(org_id)` returns company_id |
| 2 | Missing mapping fails closed | Unit | `resolve_accounting_company(org_id)` returns `None` → HTTP 403 |
| 3 | Revoked mapping fails closed | Unit | `resolve_accounting_company(org_id)` returns `None` (status='revoked') |
| 4 | Tenant A cannot access Tenant B's company | Integration | Mapping org_A → company_X; request with org_B → 403 |
| 5 | Tenant A cannot read Tenant B's accounting documents | Integration | Document with company_X; request with org_B → 403/404 |
| 6 | Caller-supplied company ID cannot override tenant | API | `POST /ledger/post` with foreign company_id → 403 `TENANT_COMPANY_MISMATCH` |
| 7 | Membership revocation blocks access | Integration | `organization_members.status='revoked'` → 403 `NO_ACTIVE_ORGANIZATION_MEMBERSHIP` |
| 8 | Mapping revocation blocks subsequent access | Integration | Mapping status='revoked' → 403 `ACCOUNTING_TENANT_UNMAPPED` |
| 9 | Duplicate mapping creation rejected | Unit | Second INSERT same (org, company) → unique violation |
| 10 | Concurrent mapping creation preserves uniqueness | Integration | Two concurrent inserts same pair → one succeeds, one fails |
| 11 | Mapping changes do not transfer historical records | Integration | Historical `document_intake.company_id` unchanged after mapping update |
| 12 | Gate D remains fail-closed | Unit | `_resolve_organization_id(unknown_company)` → None → ValidationError |
| 13 | Existing unmapped records remain inaccessible | Integration | Company without mapping → all accounting routes → 403 |

---

## 8. Rollback and operational safety

### Code rollback sequence
1. Revert `tenant_accounting.py` to use old JOIN (broken — but pre-incident behavior)
2. Revert `deal_application_service.py` `_resolve_organization_id` to old PK lookup
3. Deploy old code version
4. **Note:** Old code will fail with `ACCOUNTING_TENANT_UNMAPPED` for all tenants until mapping is created — this is expected and safe (fail-closed)

### Migration downgrade behavior
- `DROP TABLE compliance.company_organization_mapping` — safe if table is empty
- If rows exist: downgrade blocked; owner must decide whether to archive or delete mapping data first
- Downgrade does NOT affect `public.companies` or `compliance.organization_profiles`

### Behavior if mappings already exist
- Downgrade fails or requires manual data decision (delete mapping rows first)
- Upgrade is idempotent (`CREATE TABLE IF NOT EXISTS` pattern via inspector check)

### Audit-log preservation
- `created_by`, `revoked_by`, `revoked_at` columns preserve audit trail
- No deletion of mapping rows — soft delete via `status='revoked'` + `revoked_at`

### Deployment ordering
1. Deploy migration 065 (creates empty mapping table)
2. Owner manually inserts mapping rows via admin API or SQL
3. Deploy application code that queries mapping table
4. Old code (pre-mapping) continues to fail closed — no regression risk

### Compatibility with old application versions
- Old code uses broken JOIN → all tenants get `ACCOUNTING_TENANT_UNMAPPED` → fail-closed
- No data corruption — old code never writes to mapping table
- Safe to run old and new code side-by-side during rollout

### Rollback after mappings created
- Safe if mappings are soft-deleted (status='revoked') rather than hard-deleted
- Hard deletion of mapping rows would break accounting queries that reference `company_id` from resolved mapping
- **Never delete or rewrite existing accounting or compliance records** during rollback

---

## 9. Verdict

**DESIGN REQUIRES OWNER DECISION**

### Verified facts
1. Two distinct business entities with different UUIDs — must remain distinct (owner decision)
2. Current JOIN `op.organization_id = c.id` fails — verified via read-only DB inspection
3. 15 routes depend on the broken mapping — verified via code search
4. No FK links companies ↔ organization_profiles — verified via PostgreSQL catalogs
5. `import_from_companies.py` assumes UUID equality — verified via file read; now rejected
6. Migration 044 backfill assumes UUID equality — verified via file read

### Recommendations
1. **Create `compliance.company_organization_mapping` table** (migration 065) — empty, no auto-insert
2. **Update `resolve_accounting_company()`** to query mapping table instead of JOIN
3. **Update `_resolve_organization_id()`** to query mapping table instead of PK lookup
4. **Owner must manually create mapping** for `(c5b3428e... → 1d51315b...)` or any other pair

### Unresolved owner decisions
1. **Cardinality:** Can one tenant own multiple companies? Can one company belong to multiple tenants? (Mapping table supports all, but business rule must be established)
2. **Mapping creation authority:** Which role can create mappings? (Recommended: `accounting_admin` or `owner`)
3. **Historical re-attribution:** When mapping changes, should historical `document_intake` rows be updated? (Recommended: no — historical preservation)
4. **Existing pair mapping:** Should `(c5b3428e... → 1d51315b...)` be inserted? (Recommended: yes, if owner determines they should be linked for this deployment)

### Assumptions (clearly marked)
- Mapping table supports 1:1 as the initial cardinality; owner can relax later
- `status='active'` is the only state that permits accounting access
- `revoked_at` is checked against `now()` for time-based revocation

**Await explicit owner authorization before implementation.** No files edited, no SQL executed, no migrations run.