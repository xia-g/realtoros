# CCP-000 — Alembic Baseline Migration Fix (bootstrap reproducibility)

> **Historical record.** Any `alembic upgrade head` step below is historical or verification context, not a supported install step — see `backend/migrations/README`.

**Proposer:** Opus 5.5 (orchestrator), follow-up to work item `p0-6-c-c1` verification
**Target artifact:** `backend/migrations/versions/001_canonical_schema_baseline.py`
**Baseline:** commit `1ca792b`, branch `p0-6-full-state-sync`
**Status:** PROPOSED — NOT APPLIED. Separate authorization from CCP-001: approving CCP-001 does NOT approve this.
**Constraint:** documentation/proposal only; no migration, DDL or DB changes applied.

---

## Problem 1 — Absolute-path fallback (prod hardcode)

Current code (upgrade path):

```python
ddl_path = os.path.join(os.path.dirname(__file__), '..', 'ddl', 'canonical_schema_bootstrap.sql')
if not os.path.exists(ddl_path):
    ddl_path = '/home/xiag/real-estate-os/backend/migrations/ddl/canonical_schema_bootstrap.sql'
```

On any machine other than the production server, the repo-relative file always exists, so the fallback is dead code — but when it triggers (file moved/renamed), it silently reads the **production server's** DDL, which may be at a different revision than the commit being migrated. Same defect class as the MCP server hardcode fixed earlier (`mcp/server/tools/project_memory_tools.py`).

**Fix (relative to the migration file, repo-only):**

```python
from pathlib import Path

_DDL = Path(__file__).resolve().parents[2] / 'ddl' / 'canonical_schema_bootstrap.sql'
if not _DL.exists():
    raise RuntimeError(f'canonical bootstrap DDL not found: {_DDL}')
ddl_path = str(_DDL)
```

Fail-loud, no host fallback. `parents[2]`: versions/ → migrations/ → ddl/.

## Problem 2 — asyncpg multi-command execution

`upgrade()` runs the whole 2404-line file in one `op.get_bind().execute(sa.text(ddl_sql))`. Under asyncpg (the driver configured by `DATABASE_URL=postgresql+asyncpg://…`), a single prepared statement cannot carry multiple SQL commands — this fails with:

```
asyncpg.exceptions ... cannot insert multiple commands into a prepared statement
```

Verified during deployment: `alembic upgrade head` fails on exactly this. The psql path (`psql -f bootstrap.sql`) works because psql sends statements individually.

**Fix options (owner picks):**

- **(A) Statement-splitting executor (recommended).** Split the file on statement boundaries respecting `$$`-quoted function bodies and `DO $$ … $$` blocks, execute one statement per `exec_driver_sql` call. Deterministic, no new dependency, works on asyncpg and psycopg2. Must treat `--` comments and dollar-quoting correctly (splitter ~30 lines, unit-testable).
- **(B) psycopg2 in migrations env.** Force the alembic env to a `postgresql+psycopg2://` engine (psycopg2 sends multi-statement strings natively) while the app keeps asyncpg. Simplest change, one extra driver dependency in requirements.

Recommendation: **(A)** — keeps one driver, and the splitter is reusable for the `app.clear_session()`-style maintenance scripts; **(B)** is acceptable if the owner prefers minimal diff.

## Pre-apply validation

```bash
# 1. Clean-room: fresh DB, no manual psql
dropdb --if-exists realtoros_clean && createdb realtoros_clean
# 2. Alembic path must reproduce the schema:
ALEMBIC_DATABASE_URL=…/realtoros_clean alembic upgrade head   # must exit 0
# 3. Parity with psql bootstrap (same commit):
pg_dump -s realtoros_clean > /tmp/clean.sql
diff <(grep -E '^CREATE (TABLE|INDEX|TRIGGER|POLICY)' /tmp/clean.sql | sort) \
     <(grep -E '^CREATE (TABLE|INDEX|TRIGGER|POLICY)' backend/migrations/ddl/canonical_schema_bootstrap.sql | sort)
# 4. Idempotency: alembic upgrade head twice → second run is a no-op (stamp only)
```

Parity obligation: the CREATE-object sets from alembic path and from direct psql bootstrap must be identical (this is the ADR-P0.6-C-001 reproducibility proof).

## Rollback
Single-file change; `git checkout -- backend/migrations/versions/001_canonical_schema_baseline.py` restores it. No DB state is involved (migration is DDL-execution only, stamp unaffected until `upgrade head` completes).

## Authorization
Separate from CCP-001. This proposal touches **migration code only**, not canonical DDL and not live DB structures.
