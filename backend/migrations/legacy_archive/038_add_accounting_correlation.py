"""Add deal_id, source_event_id, source_type to accounting_documents and journal_entries.

BRIDGE-1: Established deal → accounting correlation.
Allows traceability from deal events to accounting documents and journal entries.

Tables:
  - accounting_documents: add deal_id, source_event_id, source_type
  - journal_entries: add source_event_id, source_type
"""

from collections.abc import Sequence
from alembic import op
import sqlalchemy as sa

revision: str = "038_add_accounting_correlation"
down_revision: str | None = "037_add_property_cadastral_number"


def upgrade() -> None:
    # Migration remediation (epic3-stream-a-lifecycle-hardening):
    # 038 targets the legacy out-of-band accounting tables (public.accounting_documents,
    # public.journal_entries) which NO migration creates — they predate the
    # accounting v4 schema (026) and exist only on deployments that carried the
    # legacy schema. Fresh databases have neither table, so the unguarded
    # add_column calls made this fork branch un-appliable everywhere (it was
    # never successfully run on any environment; production lacks
    # accounting_documents entirely and journal_entries lacks these columns).
    # Guard with existence checks: on environments that have the legacy tables
    # the behaviour is unchanged; elsewhere the columns are simply not needed.
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # ── accounting_documents (managed by accounting_binding) ─────────
    if inspector.has_table("accounting_documents", schema="public"):
        existing = {c["name"] for c in inspector.get_columns("accounting_documents", schema="public")}
        if "deal_id" not in existing:
            op.add_column(
                "accounting_documents",
                sa.Column("deal_id", sa.String(36), nullable=True, index=True),
            )
        if "source_event_id" not in existing:
            op.add_column(
                "accounting_documents",
                sa.Column("source_event_id", sa.String(36), nullable=True, index=True),
            )
        if "source_type" not in existing:
            op.add_column(
                "accounting_documents",
                sa.Column("source_type", sa.String(64), nullable=True, index=True),
            )

    # ── journal_entries (managed by accounting_binding) ──────────
    if inspector.has_table("journal_entries", schema="public"):
        existing = {c["name"] for c in inspector.get_columns("journal_entries", schema="public")}
        if "source_event_id" not in existing:
            op.add_column(
                "journal_entries",
                sa.Column("source_event_id", sa.String(36), nullable=True, index=True),
            )
        if "source_type" not in existing:
            op.add_column(
                "journal_entries",
                sa.Column("source_type", sa.String(64), nullable=True, index=True),
            )


def downgrade() -> None:
    op.drop_column("accounting_documents", "deal_id")
    op.drop_column("accounting_documents", "source_event_id")
    op.drop_column("accounting_documents", "source_type")
    op.drop_column("journal_entries", "source_event_id")
    op.drop_column("journal_entries", "source_type")
