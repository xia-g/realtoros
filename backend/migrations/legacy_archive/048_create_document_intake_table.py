"""Create public.document_intake table (canonical I3 schema).

Migration remediation (epic3-stream-a-lifecycle-hardening):
`public.document_intake` was historically created out-of-band (raw SQL on the
production database) — no migration ever created it. Migration 040 (which adds
promoted_deal_id) and 044 (which joins the table in a backfill) therefore fail
on fresh databases.

This migration is the idempotent guarantee at head:
- CREATE TABLE IF NOT EXISTS — no-op where the table already exists
  (production, and any database that reached 040 after the 040 fix).
- Also (re)creates the promoted_deal_id partial index IF NOT EXISTS — required
  on the 038→head and 046→head upgrade paths where migration 040 never runs.

Canonical identity (I3): document_id (PK), organization_id, lifecycle fields
(status/pipeline_stage), file metadata, metadata/profile JSONB, timestamps.
DDL mirrors the production-proven table (verified against information_schema
on the production database, 2026-08-05).

Revision ID: 048_create_document_intake_table
Revises: 047_merge_038_046
Create Date: 2026-08-05
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "048_create_document_intake_table"
down_revision: Union[str, Sequence[str], None] = "047_merge_038_046"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_DOCUMENT_INTAKE_DDL = """
CREATE TABLE IF NOT EXISTS public.document_intake (
    document_id       TEXT NOT NULL PRIMARY KEY,
    organization_id   TEXT NOT NULL DEFAULT '',
    uploaded_by       TEXT NOT NULL DEFAULT '',
    uploaded_at       TIMESTAMP NOT NULL DEFAULT now(),
    status            TEXT NOT NULL DEFAULT 'UPLOADED',
    pipeline_stage    TEXT NOT NULL DEFAULT '',
    storage_uri       TEXT NOT NULL DEFAULT '',
    mime_type         TEXT NOT NULL DEFAULT '',
    page_count        INTEGER NOT NULL DEFAULT 0,
    size_bytes        BIGINT NOT NULL DEFAULT 0,
    checksum          TEXT NOT NULL DEFAULT '',
    original_filename TEXT NOT NULL DEFAULT '',
    metadata          JSONB NOT NULL DEFAULT '{}'::jsonb,
    profile           JSONB NOT NULL DEFAULT '{}'::jsonb,
    promoted_deal_id  UUID,
    created_at        TIMESTAMP NOT NULL DEFAULT now(),
    updated_at        TIMESTAMP NOT NULL DEFAULT now()
)
"""


def upgrade() -> None:
    op.execute(sa.text(_DOCUMENT_INTAKE_DDL))
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS idx_document_intake_promoted_deal "
            "ON public.document_intake (promoted_deal_id) "
            "WHERE promoted_deal_id IS NOT NULL"
        )
    )


def downgrade() -> None:
    # The table predates alembic-managed history on every existing environment;
    # dropping it here would destroy out-of-band data. Keep it.
    pass
