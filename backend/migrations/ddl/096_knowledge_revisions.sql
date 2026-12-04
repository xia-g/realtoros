-- 096_knowledge_revisions.sql
--
-- F8 Knowledge Management (PRODUCT_SPECIFICATION.md) — revision store.
--
-- The table existed only as a lazy `CREATE TABLE IF NOT EXISTS` inside the
-- persistence layer (services/accounting_binding, infrastructure/knowledge_persistence)
-- executed by the application role, which fails on a fresh database with
-- "permission denied for schema public". No migration ever created it, and
-- PRODUCT_SPECIFICATION's "Migration 064" does not exist in backend/migrations.
--
-- This migration is the target definition: it is NOT a reconstruction of a
-- historical 064. It fixes four real defects of the lazy DDL:
--
--   * tenant ownership: the lazy table had no tenant column at all; the owning
--     organization travelled inside `metadata->>'organization_id'`, so no RLS
--     policy could be written and a reader that forgot the JSON filter saw every
--     tenant's revisions.
--   * created_at: nullable in the lazy DDL, while every reader sorts by it.
--   * revision numbering: the lazy DDL declared (source_document_id,
--     revision_number) unique but never created the constraint, so concurrent
--     writers could duplicate a revision number for one document.
--   * uniqueness scope: `source_document_id` is NOT a canonical document id.
--     F8 writers pass `public.document_intake.document_id` (TEXT, no tenant
--     column) and pipeline document ids; `app.documents.document_id` (UUID,
--     globally unique PK) is a different id space that F8 never uses.
--     `public.document_intake` is a legacy table outside the canonical
--     bootstrap and its document_id is documented as non-unique
--     (backend/api/mcp_policy.py resolves ownership over every matching row).
--     Global uniqueness of `source_document_id` therefore cannot be assumed,
--     and the business key is tenant-scoped:
--         UNIQUE (tenant_id, source_document_id, revision_number).
--
-- projection_store is deliberately NOT part of this migration: F8 decided to
-- drop it from the MVP target (no writer, one reader). The revision store has
-- no foreign key or query dependency on it.
--
-- Ownership: the table is owned by whichever migration/admin role executes this
-- file. Runtime privileges are NOT granted here; they live in the separate,
-- separately approved file 096_knowledge_revisions_runtime_grants.sql.
--
-- Idempotent: safe to re-run.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/ddl/096_knowledge_revisions.sql

BEGIN;

CREATE TABLE IF NOT EXISTS public.knowledge_revisions (
    revision_id          text        NOT NULL,
    revision_number      integer     NOT NULL,
    tenant_id            uuid        NOT NULL DEFAULT app.require_tenant_id(),
    source_document_id   text        NOT NULL,
    processing_job_id    text,
    created_at           timestamp   NOT NULL DEFAULT (now() AT TIME ZONE 'utc'),
    snapshot_graph       jsonb       NOT NULL DEFAULT '{}'::jsonb,
    snapshot_provenance  jsonb,
    snapshot_explanation jsonb,
    explanation          jsonb,
    metadata             jsonb       NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT pk_knowledge_revisions PRIMARY KEY (revision_id),
    CONSTRAINT uq_knowledge_revisions_tenant_source_revision
        UNIQUE (tenant_id, source_document_id, revision_number),
    CONSTRAINT ck_knowledge_revisions_revision_number
        CHECK (revision_number > 0)
);

-- Upgrade path, part 1: CREATE TABLE IF NOT EXISTS is a no-op on a database
-- where the lazy DDL already created the table, so nothing above guarantees
-- that an existing table matches the target definition. This block verifies the
-- existing columns against the target and applies the constraint that the lazy
-- DDL got wrong (created_at nullable), so that a clean install and an upgrade
-- end up with the same contract. It never guesses: an incompatible column or a
-- NULL created_at stops the migration.
DO $$
DECLARE
    v_expected record;
    v_actual_type text;
    v_actual_nullable text;
    v_nulls bigint;
BEGIN
    FOR v_expected IN
        SELECT * FROM (VALUES
            ('revision_id',          'text',                      false),
            ('revision_number',      'integer',                   false),
            ('tenant_id',            'uuid',                      true),
            ('source_document_id',   'text',                      false),
            ('processing_job_id',    'text',                      true),
            ('created_at',           'timestamp without time zone', false),
            ('snapshot_graph',       'jsonb',                     false),
            ('snapshot_provenance',  'jsonb',                     true),
            ('snapshot_explanation', 'jsonb',                     true),
            ('explanation',          'jsonb',                     true),
            ('metadata',             'jsonb',                     false)
        ) AS t(col, typ, nullable)
    LOOP
        SELECT c.data_type, c.is_nullable
          INTO v_actual_type, v_actual_nullable
          FROM information_schema.columns c
         WHERE c.table_schema = 'public'
           AND c.table_name = 'knowledge_revisions'
           AND c.column_name = v_expected.col;

        IF v_actual_type IS NULL THEN
            -- tenant_id is the one column the lazy DDL never had; the backfill
            -- block below adds it. Missing anything else is a different table.
            IF v_expected.col <> 'tenant_id' THEN
                RAISE EXCEPTION
                    'knowledge_revisions: existing table has no column %; it is not the F8 revision store 096 targets',
                    v_expected.col;
            END IF;
        ELSIF v_actual_type <> v_expected.typ THEN
            RAISE EXCEPTION
                'knowledge_revisions: column % is %, but 096 requires %; refusing to alter an incompatible table',
                v_expected.col, v_actual_type, v_expected.typ;
        END IF;

        -- A column that the target declares NOT NULL must be NOT NULL here too.
        -- With rows present the statement would abort on its own; counting first
        -- turns that into a message naming the column and the row count.
        IF v_expected.col <> 'tenant_id'
           AND NOT v_expected.nullable
           AND v_actual_nullable = 'YES' THEN
            EXECUTE 'SELECT count(*) FROM public.knowledge_revisions WHERE '
                    || quote_ident(v_expected.col) || ' IS NULL'
               INTO v_nulls;
            IF v_nulls > 0 THEN
                RAISE EXCEPTION
                    'knowledge_revisions: % row(s) have NULL %; the 096 contract requires NOT NULL — backfill them before this migration',
                    v_nulls, v_expected.col;
            END IF;
            EXECUTE 'ALTER TABLE public.knowledge_revisions ALTER COLUMN '
                    || quote_ident(v_expected.col) || ' SET NOT NULL';
            RAISE NOTICE 'knowledge_revisions: % tightened to NOT NULL (upgrade parity with a clean install)',
                         v_expected.col;
        END IF;
    END LOOP;

    -- The lazy DDL left created_at without a default as well; without it a
    -- writer that omits the column would now fail instead of getting the
    -- write-side timestamp.
    ALTER TABLE public.knowledge_revisions
        ALTER COLUMN created_at SET DEFAULT (now() AT TIME ZONE 'utc');

    -- The lazy DDL also had no CHECK on the business key. A clean install gets
    -- it from CREATE TABLE; an upgrade has to add it here. NOT VALID + VALIDATE
    -- keeps the lock short, and a legacy row that violates the rule stops the
    -- migration with the count instead of being repaired behind the owner's back.
    IF NOT EXISTS (
        SELECT 1
          FROM pg_constraint
         WHERE conrelid = 'public.knowledge_revisions'::regclass
           AND conname = 'ck_knowledge_revisions_revision_number'
    ) THEN
        EXECUTE 'SELECT count(*) FROM public.knowledge_revisions '
                'WHERE revision_number IS NOT NULL AND revision_number <= 0'
           INTO v_nulls;
        IF v_nulls > 0 THEN
            RAISE EXCEPTION
                'knowledge_revisions: % row(s) have revision_number <= 0; the 096 contract requires revision_number > 0 — fix the data before this migration',
                v_nulls;
        END IF;
        ALTER TABLE public.knowledge_revisions
            ADD CONSTRAINT ck_knowledge_revisions_revision_number
            CHECK (revision_number > 0) NOT VALID;
        RAISE NOTICE 'knowledge_revisions: ck_knowledge_revisions_revision_number added (upgrade parity with a clean install)';
    END IF;

    ALTER TABLE public.knowledge_revisions
        VALIDATE CONSTRAINT ck_knowledge_revisions_revision_number;
END $$;

-- Upgrade path, part 2: the table may already exist with the previous,
-- tenant-less business key, and without the tenant column.
-- The backfill below is deliberately strict: an ambiguous document → tenant
-- mapping stops the migration instead of guessing an owner.
DO $$
DECLARE
    v_missing integer;
    v_ambiguous integer;
    v_dup integer;
BEGIN
    ALTER TABLE public.knowledge_revisions
        ADD COLUMN IF NOT EXISTS tenant_id uuid;

    -- 1. Organization recorded in metadata → tenant of that organization.
    --    app.organizations.organization_id is a PK, so the join yields at most
    --    one tenant per row; a value that matches no organization leaves the row
    --    unowned and is caught in step 4.
    UPDATE public.knowledge_revisions r
       SET tenant_id = o.tenant_id
      FROM app.organizations o
     WHERE r.tenant_id IS NULL
       AND o.organization_id::text = r.metadata->>'organization_id';

    -- 2. Cross-check against the legacy intake table: when the revision's
    --    source_document_id resolves to intake rows, EVERY such row must belong
    --    to the tenant we just backfilled. Duplicated document ids with
    --    different owners (or an unowned intake row) are ambiguous → abort.
    --    public.document_intake is a legacy table (legacy_archive 040), absent
    --    from a fresh canonical database: the check only runs where it exists.
    IF to_regclass('public.document_intake') IS NOT NULL THEN
        SELECT count(*) INTO v_ambiguous
          FROM public.knowledge_revisions r
          JOIN public.document_intake d
            ON d.document_id = r.source_document_id
          LEFT JOIN app.organizations o
            ON o.organization_id::text = d.organization_id
         WHERE r.tenant_id IS NOT NULL
           AND (o.tenant_id IS NULL OR o.tenant_id IS DISTINCT FROM r.tenant_id);

        IF v_ambiguous > 0 THEN
            RAISE EXCEPTION
                'knowledge_revisions: % row(s) disagree with public.document_intake about the owning tenant; resolve the document -> tenant mapping before 096',
                v_ambiguous;
        END IF;
    END IF;

    -- 3. Cross-check against the canonical document registry, for any
    --    source_document_id that happens to be an app.documents UUID.
    SELECT count(*) INTO v_ambiguous
      FROM public.knowledge_revisions r
      JOIN app.documents d
        ON d.document_id::text = r.source_document_id
     WHERE r.tenant_id IS NOT NULL
       AND d.tenant_id IS DISTINCT FROM r.tenant_id;

    IF v_ambiguous > 0 THEN
        RAISE EXCEPTION
            'knowledge_revisions: % row(s) disagree with app.documents about the owning tenant; resolve them before 096',
            v_ambiguous;
    END IF;

    -- 4. Any row still without an owner cannot be isolated, and guessing one is
    --    worse than failing.
    SELECT count(*) INTO v_missing
      FROM public.knowledge_revisions WHERE tenant_id IS NULL;

    IF v_missing > 0 THEN
        RAISE EXCEPTION
            'knowledge_revisions: % row(s) have no tenant (metadata->>''organization_id'' does not match app.organizations); resolve them before 096',
            v_missing;
    END IF;

    -- 5. The new business key is tenant-scoped; duplicates that were legal
    --    under the loose scope (or never enforced at all) must be resolved by
    --    hand, not silently dropped by a unique index build.
    SELECT count(*) INTO v_dup
      FROM (
        SELECT 1
          FROM public.knowledge_revisions
         GROUP BY tenant_id, source_document_id, revision_number
        HAVING count(*) > 1
      ) d;

    IF v_dup > 0 THEN
        RAISE EXCEPTION
            'knowledge_revisions: % duplicate (tenant_id, source_document_id, revision_number) group(s); resolve them before 096',
            v_dup;
    END IF;

    ALTER TABLE public.knowledge_revisions
        ALTER COLUMN tenant_id SET DEFAULT app.require_tenant_id();

    ALTER TABLE public.knowledge_revisions
        ALTER COLUMN tenant_id SET NOT NULL;

    -- Replace the tenant-less business key if a previous revision created it.
    ALTER TABLE public.knowledge_revisions
        DROP CONSTRAINT IF EXISTS uq_knowledge_revisions_source_document_revision_number;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
         WHERE conname = 'uq_knowledge_revisions_tenant_source_revision'
           AND conrelid = 'public.knowledge_revisions'::regclass
    ) THEN
        ALTER TABLE public.knowledge_revisions
            ADD CONSTRAINT uq_knowledge_revisions_tenant_source_revision
            UNIQUE (tenant_id, source_document_id, revision_number);
    END IF;
END $$;

-- Indexes follow the statements the repository actually issues:
--   * get / exists / writer upsert      → PK (revision_id)
--   * next revision number per document → (tenant_id, source_document_id, revision_number)
--   * list_for_entity: entity + org filter, ORDER BY created_at, revision_number
--                                       → (tenant_id, source_document_id, created_at)
--   * tenant-wide timeline              → (tenant_id, created_at DESC)
-- The tenant-less indexes of the first draft are dropped: they duplicate the
-- tenant-prefixed ones for every RLS-scoped read and only add write cost.
DROP INDEX IF EXISTS idx_kr_source_doc;
DROP INDEX IF EXISTS idx_kr_created_at;

CREATE INDEX IF NOT EXISTS idx_kr_tenant_source_doc
    ON public.knowledge_revisions (tenant_id, source_document_id, revision_number);

CREATE INDEX IF NOT EXISTS idx_kr_tenant_source_created
    ON public.knowledge_revisions (tenant_id, source_document_id, created_at);

CREATE INDEX IF NOT EXISTS idx_kr_tenant_created
    ON public.knowledge_revisions (tenant_id, created_at DESC);

ALTER TABLE public.knowledge_revisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.knowledge_revisions FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_hard ON public.knowledge_revisions;
CREATE POLICY tenant_isolation_hard ON public.knowledge_revisions
    USING (tenant_id = app.require_tenant_id())
    WITH CHECK (tenant_id = app.require_tenant_id());

COMMENT ON TABLE public.knowledge_revisions IS
    'F8 knowledge revisions. Tenant-owned: tenant_id is filled from app.current_tenant_id by default and enforced by FORCE RLS; the owning organization stays in metadata->>''organization_id'' (ADR-005).';
COMMENT ON COLUMN public.knowledge_revisions.tenant_id IS
    'Isolation key. DEFAULT app.require_tenant_id() makes an unbound writer fail instead of writing an unowned revision.';
COMMENT ON CONSTRAINT uq_knowledge_revisions_tenant_source_revision ON public.knowledge_revisions IS
    'Revision number is unique per document inside one tenant. source_document_id (public.document_intake.document_id) is not proven globally unique, so tenant_id is part of the key.';

COMMIT;
