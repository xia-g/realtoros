"""add playbook_id FK to public.deal_workflows

Revision ID: 059_add_playbook_id_to_deal_workflow
Revises: 058_document_storage_columns
Create Date: 2026-08-25 22:00:00.000000

"""
from collections.abc import Sequence
from typing import Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "059_add_playbook_id_to_deal_workflow"
down_revision: Union[str, Sequence[str], None] = "058_document_storage_columns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "deal_workflows"
SCHEMA = "public"

def upgrade() -> None:
    bind = op.get_bind()
    existing = {c["name"] for c in sa.inspect(bind).get_columns(TABLE, schema=SCHEMA)}
    if "playbook_id" not in existing:
        op.add_column(
            TABLE,
            sa.Column(
                "playbook_id",
                sa.UUID(),
                sa.ForeignKey("deal_playbooks.id", ondelete="SET NULL"),
                nullable=True,
            ),
            schema=SCHEMA,
        )

def downgrade() -> None:
    bind = op.get_bind()
    existing = {c["name"] for c in sa.inspect(bind).get_columns(TABLE, schema=SCHEMA)}
    if "playbook_id" in existing:
        op.drop_column(TABLE, "playbook_id", schema=SCHEMA)
