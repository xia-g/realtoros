"""Add promoted_deal_id column to document_intake for Deal correlation.

Part of Epic 3 Product Layer Alignment:
- Document -> Deal bridge via promoted_deal_id
- Canonical identity: document_intake.document_id -> document_intake.promoted_deal_id -> deals.id

Migration remediation (epic3-stream-a-lifecycle-hardening):
`public.document_intake` was historically created out-of-band (no migration ever
created it), so fresh databases failed here with "relation document_intake does
not exist". This upgrade now creates the base table (canonical I3 schema, as of
the pre-040 state) when it is missing — a safe no-op on databases that already
have the table (e.g. production). The canonical full schema (incl.
promoted_deal_id) is also guaranteed at head by migration 048_create_document_intake_table.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision: str = "040_add_promoted_deal_id"
down_revision: Union[str, Sequence[str], None] = "039"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Base table as it existed before this migration (production-proven DDL,
# verified against public.document_intake on the production database).
_BASE_DOCUMENT_INTAKE_DDL = """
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
    created_at        TIMESTAMP NOT NULL DEFAULT now(),
    updated_at        TIMESTAMP NOT NULL DEFAULT now()
)
"""


def upgrade() -> None:
    # Fresh databases have no document_intake table (it was never created by any
    # migration before this point). Create it first so add_column succeeds.
    bind = op.get_bind()
    if not inspect(bind).has_table("document_intake", schema="public"):
        op.execute(sa.text(_BASE_DOCUMENT_INTAKE_DDL))

    op.add_column(
        "document_intake",
        sa.Column("promoted_deal_id", sa.UUID(), nullable=True),
    )
    op.create_index(
        "idx_document_intake_promoted_deal",
        "document_intake",
        ["promoted_deal_id"],
        postgresql_where=sa.text("promoted_deal_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_document_intake_promoted_deal")
    op.drop_column("document_intake", "promoted_deal_id")
