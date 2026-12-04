# Migration Remediation — Forked History 038/046, Single Head 048

> **Historical record.** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

**Date:** 2026-08-05
**Status:** Verified & committed
**Branch:** `epic3-stream-a-lifecycle-hardening`
**Scope:** `backend/migrations/env.py`, revisions 038, 040, 042b, 044, 046, 047, 048
**Head:** `048_create_document_intake_table` (single head)

---

## 1. Executive Summary

The migration chain had **forked history** with two heads (`038_add_accounting_correlation`
and `046_add_graph_edge_constraints`), plus several migrations that referenced
**out-of-band schema objects** no migration ever created. As a result `alembic upgrade head`
failed on fresh databases, on the production deploy path, and even on environments that
had the out-of-band tables. The fork is now resolved with a merge revision (047) and a
canonical guarantee migration at head (048). All four upgrade paths re-verified on a
throwaway cluster (port 5433) — **PASS**. Production database untouched (still at 042b).

---

## 2. Root Cause

### 2.1 Forked history (two heads)
Two feature streams independently wrote `down_revision = "037_add_property_cadastral_number"`:

| Chain | Introduced by | Revisions |
|-------|---------------|-----------|
| A (accounting) | `ef271c6 feat(accounting): implement accounting event integration` | 038 |
| B (b-wave / ADR-042 / ADR-052) | `02f961d` et al. | 039 → 040 → 041 → 042a → 042b → 043 → 044 → 045 → 046 |

Both chains were merged into `epic3-stream-a-lifecycle-hardening` → `alembic heads` = 2 →
`alembic upgrade head` raised *Multiple head revisions are present*.

### 2.2 Out-of-band schema (no migration ever created the objects)
- `public.document_intake` — created historically by raw SQL on production; **040** adds a
  column to it, **044** joins it in a backfill. Fresh DBs: `relation "document_intake" does not exist`.
- `accounting.document_intake` — production-only table; **044** backfill joins it.
- `public.accounting_documents`, `public.journal_entries` (legacy accounting) — targets of
  **038**; absent on production itself and on fresh DBs.
- `deals.lifecycle_stage` — exists on production out-of-band as `varchar(50) NOT NULL DEFAULT
  'deal_candidate'`, referenced by **042b**. Fresh DBs: `column "lifecycle_stage" does not exist`.

### 2.3 env.py autocommit leak (broken migration atomicity)
The version-table guard (`VARCHAR(32)` → `VARCHAR(64)` widening) originally ran with
`isolation_level="AUTOCOMMIT"` **on the migration connection itself**. Autocommit leaked into
Alembic's migration transaction: after a failed run, partially-applied DDL persisted while
`alembic_version` stayed at the old revision (reproduced: `deals.organization_id` present,
version at 043).

### 2.4 046 driver incompatibility (asyncpg)
046 issued 6 `UPDATE`s in a single `op.execute()` string → asyncpg:
`cannot insert multiple commands into a prepared statement`.

### 2.5 044 backfill type mismatch (latent, never executed)
`JOIN ... ON promoted_deal_id = deals.id` compared `uuid` to `text` — PostgreSQL has no
implicit `uuid = text` operator. Never surfaced before because 044 had never run anywhere
(production was at 042b).

---

## 3. History Graph

### Before (forked, 2 heads)

```
                                ┌─ 038_add_accounting_correlation (head A)
037_add_property_cadastral_number┤
                                └─ 039 → 040 → 041 → 042a → 042b → 043 → 044 → 045
                                                                                  └─ 046 (head B)
```

### After (single head)

```
                                ┌─ 038_add_accounting_correlation ─┐
037_add_property_cadastral_number┤                                 ├─ 047_merge_038_046 → 048 (head)
                                └─ 039 → … → 046 ─────────────────┘
```

---

## 4. Fixes Applied

| File | Fix | Revision ID | Behavior |
|------|-----|-------------|----------|
| `env.py` | Version-table guard moved to its **own connection** (`ensure_version_table`, AUTOCOMMIT isolated from the migration transaction) | — | Migration atomicity restored: failed runs roll back fully |
| `038` | `add_column` guarded on table existence (`accounting_documents`, `journal_entries`) | unchanged | No-op on envs without legacy tables; unchanged where they exist |
| `040` | Creates base `public.document_intake` (pre-040 schema, production-proven DDL) when missing | unchanged | Fresh DBs pass; no-op on prod |
| `042b` | Creates `deals.lifecycle_stage` (production-proven `varchar(50) NOT NULL DEFAULT 'deal_candidate'`) when missing | unchanged | Fresh DBs pass; no-op on prod |
| `044` | Column guard + backfill **only if both** `public.document_intake` and `accounting.document_intake` exist; JOIN cast `promoted_deal_id::text = deals.id::text` | unchanged | Fresh DBs skip backfill (no data); prod path unchanged |
| `046` | 6 `UPDATE`s split into separate `op.execute()` calls | unchanged | asyncpg-compatible; zero semantic change |
| `047` | **Merge revision** (`down_revision = (038, 046)`) | new | Converges both chains; `upgrade head` works |
| `048` | **Idempotent guarantee at head**: `CREATE TABLE IF NOT EXISTS public.document_intake` (full canonical I3 schema incl. `promoted_deal_id`) + `CREATE INDEX IF NOT EXISTS idx_document_intake_promoted_deal` | new | Covers paths that skip branch B (038→head never runs 040/044's effects) |

**Guards are existence-checked, not `IF NOT EXISTS`-blind:** each migration inspects the
connection (`sa.inspect(bind)`) before DDL, so already-applied databases and databases with
out-of-band tables behave exactly as before the remediation.

---

## 5. Irreversible Assumptions (documented for future maintainers)

1. **048's downgrade is `pass`** — `document_intake` predates alembic-managed history on every
   existing environment; dropping it would destroy out-of-band data. Do not "fix" the downgrade.
2. **038 is a no-op on fresh databases** — legacy `accounting_documents` / `journal_entries`
   tables exist only on deployments that carried the legacy accounting schema. Columns are
   added only where the tables exist.
3. **044's backfill runs only when both document_intake tables exist** — fresh databases have
   no data to backfill; the backfill is a data migration for existing deployments only.
4. **`deals.lifecycle_stage` canonical definition is `varchar(50) NOT NULL DEFAULT 'deal_candidate'`**
   — production-proven (mirrored from `information_schema`), not guessed from the ORM model.
5. **`document_intake` canonical identity is I3**: `document_id` PK, `promoted_deal_id UUID`
   nullable, `organization_id TEXT`, lifecycle + file metadata + `metadata`/`profile` JSONB.
   The 048 DDL is the single source of truth for fresh databases.
6. **Version table is VARCHAR(64)** — ensured by env.py guard; never encode revision IDs
   longer than 64 chars without revisiting this.
7. **Revision IDs 038–048 are frozen** — never renumber; the merge (047) and downstream
   revisions reference them by exact string.

---

## 6. Verification (all PASS)

### 6.1 Upgrade paths — private throwaway cluster `127.0.0.1:5433` (fresh DB per path)

| Path | Route | Result |
|------|-------|--------|
| 1. empty → head | 001…037 → 039 → 040…046 → 047 → 048 | **PASS** |
| 2. 038 → head | 038 → 039…046 → 047 → 048 | **PASS** |
| 3. 046 → head | 046 → 038 → 047 → 048 | **PASS** |
| 4. 042b → head | 042b → 043 → 044 → 045 → 046 → 038 → 047 → 048 | **PASS** |

Post-condition on every path: `alembic_version = 048_create_document_intake_table`;
`public.document_intake` exists with full canonical column set and
`idx_document_intake_promoted_deal` partial index.

### 6.2 `alembic heads`
Exactly **1**: `048_create_document_intake_table (head)`.

### 6.3 Production smoke (read-only; production DB **untouched**, still at 042b)
- `GET /api/v1/deals` → **200** (real data).
- Knowledge endpoints (`/knowledge/search`, `/relations`, `/timeline/{type}/{id}`,
  `/explain`, `/provenance/{entity_id}`) → **405/404** on the *deployed* server (started
  2026-07-30, predates the D2.x knowledge query router). Recorded as fact — requires app
  redeploy, not a migration issue. Full table: `delegation` smoke record 2026-08-05.

### 6.4 Regression
- Unit `backend/tests/unit/knowledge/` + `backend/tests/unit/query/`: **332 passed**
- Integration `test_knowledge_api_integration.py`: **17 passed**
- Integration `test_knowledge_timeline_api.py`: **6 passed**

---

## 7. Operational Steps (deploying to production)

```bash
# 1. Sanity check — single head, no stray state
alembic heads                      # expect exactly: 048_create_document_intake_table (head)
alembic current                    # expect: 042b_add_lifecycle_stage_check (or whatever prod is on)

# 2. Backup (mandatory before schema migration)
pg_dump -h 127.0.0.1 -p 5432 -U realtoros -d realtoros -Fc -f /backup/realtoros_pre_048_$(date +%F).dump

# 3. Upgrade (deploy path = Path 4 above)
alembic upgrade head

# 4. Post-checks
alembic current                    # expect 048_create_document_intake_table
# document_intake table intact (production data preserved — CREATE IF NOT EXISTS is a no-op)
psql -h 127.0.0.1 -p 5432 -U realtoros -d realtoros \
  -c "SELECT count(*) FROM public.document_intake;"   # row count unchanged

# 5. Rollback considerations
# Schema downgrade back to 042b is possible via alembic downgrade 042b_add_lifecycle_stage_check,
# but 048's downgrade intentionally keeps document_intake (out-of-band data predates alembic).
```

### Re-run safety
All guards are idempotent/existence-checked; re-running `alembic upgrade head` on an
already-048 database is a no-op.

---

## 8. Test Cluster Notes (throwaway, port 5433)

- Data dir: `~/pgtest`, owned by `xiag`, role `realtoros` (superuser, for untrusted
  `vector`/`pg_trgm` extensions), DBs `rt_path1..4` per upgrade path.
- Per-path reset = `DROP DATABASE` + `CREATE DATABASE` + pre-create extensions.
- ini overrides: `/tmp/alembic_rt_path{1..4}.ini` (URL → `127.0.0.1:5433/rt_pathN`).
- **Do not reuse leftover DBs from earlier sessions as "verified" evidence** — a DB left
  mid-chain (e.g. at 039) silently skips later revisions and produces false PASS claims.
