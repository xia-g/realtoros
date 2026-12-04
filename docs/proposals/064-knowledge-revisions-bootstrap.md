# Proposal: bootstrap `public.knowledge_revisions` (migration 064 + guarded 061)

> **Historical proposal.** The `alembic upgrade head` statement below describes the old migration chain, not a supported install step — see `backend/migrations/README`.

STATUS: **proposal only — nothing applied, no migration created.**
Requires explicit owner approval before implementation (061 is already applied in
production at revision 063).

## Evidence (operator-supplied production catalog, 2026-10-21)

```
revision_id          text                    NOT NULL   PK knowledge_revisions_pkey
revision_number      integer                 NOT NULL
source_document_id   text                    NOT NULL
processing_job_id    text                    NULL
created_at           timestamp without tz    NULL       (no default)
snapshot_graph       jsonb                   NOT NULL   DEFAULT '{}'::jsonb
snapshot_provenance  jsonb                   NULL
snapshot_explanation jsonb                   NULL
explanation          jsonb                   NULL
metadata             jsonb                   NOT NULL   DEFAULT '{}'::jsonb

UNIQUE (source_document_id, revision_number)
  → uq_knowledge_revisions_source_document_revision_number   (added by 061)
INDEX idx_kr_source_doc  (source_document_id)
INDEX idx_kr_created_at  (created_at)
tenant: metadata->>'organization_id'   (no tenant column)
owner: realtoros
```

Verified against code: `postgresql_knowledge_revision_writer.py:89-104` writes
exactly these ten columns; `postgresql_knowledge_revision_repository.py` reads
them and scopes by `metadata->>'organization_id'`.

## Problem

`061` executes `ALTER TABLE knowledge_revisions ADD CONSTRAINT ... UNIQUE (...)`
unconditionally. On a fresh database the table does not exist (no migration
creates it), so `alembic upgrade head` fails at 061 and a clean install is
impossible. Verified on disposable PostgreSQL: the whole migration run rolls back
(all DDL is one transaction); only an empty `alembic_version` remains.

## Part 1 — guarded 061 (changes an applied revision)

```diff
--- a/backend/migrations/versions/061_unique_knowledge_revision_number.py
+++ b/backend/migrations/versions/061_unique_knowledge_revision_number.py
@@ def upgrade() -> None:
-    op.execute("""
-        DO $$
-        BEGIN
-            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = '...') THEN
-                ALTER TABLE knowledge_revisions ADD CONSTRAINT ... UNIQUE (...);
-            END IF;
-        END $$;
-    """)
+    op.execute("""
+        DO $$
+        BEGIN
+            -- Bootstrap guard: a fresh database has no knowledge_revisions yet
+            -- (the table is created out-of-band / by 064). Skip instead of failing.
+            IF to_regclass('public.knowledge_revisions') IS NULL THEN
+                RAISE NOTICE 'knowledge_revisions absent; constraint skipped';
+                RETURN;
+            END IF;
+            IF NOT EXISTS (
+                SELECT 1 FROM pg_constraint
+                 WHERE conname = 'uq_knowledge_revisions_source_document_revision_number'
+            ) THEN
+                ALTER TABLE public.knowledge_revisions
+                  ADD CONSTRAINT uq_knowledge_revisions_source_document_revision_number
+                  UNIQUE (source_document_id, revision_number);
+            END IF;
+        END $$;
+    """)
```

Compatibility: Alembic never re-runs an applied revision, so existing databases
(production at 063) are unaffected. Fresh databases skip the constraint at 061
and receive it from 064. The duplicate pre-check (`RAISE EXCEPTION` on existing
duplicates) is preserved for the case where the table exists.

## Part 2 — new revision 064

`down_revision = "063_create_accounting_document_intake"`, id
`064_bootstrap_knowledge_revisions`.

```python
def upgrade() -> None:
    conn = op.get_bind()
    exists = conn.execute(sa.text(
        "SELECT to_regclass('public.knowledge_revisions') IS NOT NULL"
    )).scalar()

    if not exists:
        op.execute("""
            CREATE TABLE public.knowledge_revisions (
                revision_id          text        NOT NULL,
                revision_number      integer     NOT NULL,
                source_document_id   text        NOT NULL,
                processing_job_id    text,
                created_at           timestamp without time zone,
                snapshot_graph       jsonb       NOT NULL DEFAULT '{}'::jsonb,
                snapshot_provenance  jsonb,
                snapshot_explanation jsonb,
                explanation          jsonb,
                metadata             jsonb       NOT NULL DEFAULT '{}'::jsonb,
                CONSTRAINT knowledge_revisions_pkey PRIMARY KEY (revision_id)
            )
        """)
    else:
        _verify_existing_structure(conn)   # see below

    op.execute("CREATE INDEX IF NOT EXISTS idx_kr_source_doc  ON public.knowledge_revisions (source_document_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_kr_created_at  ON public.knowledge_revisions (created_at)")
    # 061 skips on fresh DBs; ensure the constraint exists in both paths.
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_constraint
                            WHERE conname = 'uq_knowledge_revisions_source_document_revision_number') THEN
                ALTER TABLE public.knowledge_revisions
                  ADD CONSTRAINT uq_knowledge_revisions_source_document_revision_number
                  UNIQUE (source_document_id, revision_number);
            END IF;
        END $$;
    """)
```

`IF NOT EXISTS` does **not** verify an existing table, so structure checks are
explicit:

```python
EXPECTED = {
    "revision_id": ("text", False),
    "revision_number": ("integer", False),
    "source_document_id": ("text", False),
    "processing_job_id": ("text", True),
    "created_at": ("timestamp without time zone", True),
    "snapshot_graph": ("jsonb", False),
    "snapshot_provenance": ("jsonb", True),
    "snapshot_explanation": ("jsonb", True),
    "explanation": ("jsonb", True),
    "metadata": ("jsonb", False),
}

def _verify_existing_structure(conn) -> None:
    rows = conn.execute(sa.text("""
        SELECT column_name, data_type, is_nullable
          FROM information_schema.columns
         WHERE table_schema = 'public' AND table_name = 'knowledge_revisions'
    """)).all()
    actual = {r[0]: (r[1], r[2] == "YES") for r in rows}
    missing = {c: v for c, v in EXPECTED.items() if c not in actual}
    if missing:
        raise RuntimeError(f"knowledge_revisions missing columns: {sorted(missing)}")
    mismatched = {c: (actual[c], v) for c, v in EXPECTED.items() if actual[c] != v}
    if mismatched:
        raise RuntimeError(f"knowledge_revisions type/nullability mismatch: {mismatched}")
```

`downgrade()` is a no-op for data (`DROP TABLE` only if this migration created it —
tracked via a temporary marker table or, simpler, do not drop: data loss risk is
not acceptable for a bootstrap revision).

## Test plan (disposable PostgreSQL only)

| Case | Expectation |
|---|---|
| clean install `upgrade head` from empty DB | success, head = 064, table with 10 columns + PK + UNIQUE + 2 indexes |
| upgrade from `060` → head | success, same structure |
| upgrade from 063 with table already present | success, structure verified, no DDL on the table |
| existing table with a missing column | `RuntimeError`, transaction rolled back |
| existing table with wrong type/nullability | `RuntimeError` |
| re-run `upgrade head` (idempotent) | no-op, exit 0 |
| `downgrade 063` | no data loss |

No `pgcrypto` is required: the primary key is `text`, defaults use `'{}'::jsonb`.

## Approval needed

1. Permission to modify applied revision **061** (guard only; no-op on existing DBs).
2. Permission to create revision **064** and apply it **only** on disposable
   PostgreSQL for verification.
Production remains at 063 until a separate rollout decision.
