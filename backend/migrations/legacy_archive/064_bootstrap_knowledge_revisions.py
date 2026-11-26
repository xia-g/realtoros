"""bootstrap public.knowledge_revisions

The table was created out-of-band historically (no migration ever created it),
while 061 adds a UNIQUE constraint on it. 061 now skips when the table is absent;
this revision creates it for clean installs and verifies an existing table
instead of silently accepting a different structure.

Contract (verified against the production catalog 2026-10-21 and the writer in
``backend/infrastructure/knowledge_persistence/postgresql_knowledge_revision_writer.py``).

Revision ID: 064_bootstrap_knowledge_revisions
Revises: 063_create_accounting_document_intake
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "064_bootstrap_knowledge_revisions"
down_revision = "063_create_accounting_document_intake"
branch_labels = None
depends_on = None

CONSTRAINT = "uq_knowledge_revisions_source_document_revision_number"

# column -> (data_type, is_nullable)
EXPECTED_COLUMNS = {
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

CREATE_TABLE = """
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
"""

INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_kr_source_doc ON public.knowledge_revisions (source_document_id)",
    "CREATE INDEX IF NOT EXISTS idx_kr_created_at ON public.knowledge_revisions (created_at)",
)

ENSURE_CONSTRAINT = f"""
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = '{CONSTRAINT}'
          AND conrelid = 'public.knowledge_revisions'::regclass
    ) THEN
        ALTER TABLE public.knowledge_revisions
        ADD CONSTRAINT {CONSTRAINT} UNIQUE (source_document_id, revision_number);
    END IF;
END $$;
"""


def _verify_existing_table(bind) -> None:
    rows = bind.execute(
        sa.text(
            """
            SELECT column_name, data_type, is_nullable
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'knowledge_revisions'
            """
        )
    ).all()
    actual = {name: (dtype, nullable == "YES") for name, dtype, nullable in rows}

    missing = sorted(set(EXPECTED_COLUMNS) - set(actual))
    if missing:
        raise RuntimeError(
            "knowledge_revisions is missing columns required by the application: "
            f"{missing}"
        )
    mismatched = {
        column: {"expected": expected, "actual": actual[column]}
        for column, expected in EXPECTED_COLUMNS.items()
        if actual[column] != expected
    }
    if mismatched:
        raise RuntimeError(
            "knowledge_revisions has an incompatible structure (type/nullability): "
            f"{mismatched}"
        )


def upgrade() -> None:
    bind = op.get_bind()
    exists = bind.execute(
        sa.text("SELECT to_regclass('public.knowledge_revisions') IS NOT NULL")
    ).scalar()

    if exists:
        # An existing table is verified, never altered: type or nullability
        # differences mean a real data decision, not something to paper over.
        _verify_existing_table(bind)
    else:
        op.execute(CREATE_TABLE)

    for statement in INDEXES:
        op.execute(statement)

    # Fresh installs reach here with no constraint (061 skipped); existing
    # databases already have it, so this is a no-op for them.
    op.execute(ENSURE_CONSTRAINT)


def downgrade() -> None:
    """No-op by contract.

    The table holds knowledge revisions that other revisions (061) only
    constrain; dropping it would destroy data and is not something a schema
    rollback should decide. Mirrors 062/063, which also never delete data.
    """
