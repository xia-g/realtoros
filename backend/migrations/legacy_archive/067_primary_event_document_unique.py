"""Add partial unique index on accounting.event_document(document_id) for primary role.

Anchors document-level deduplication for the Accounting Event Bridge.
Because accounting.accounting_event is partitioned by RANGE (event_date),
PostgreSQL strictly forbids global unique constraints across partitions
without event_date in the unique key.

Enforcing the partial unique index on the unpartitioned accounting.event_document
table guarantees at the database engine level that an intake document can
never be attached as the 'primary' document to more than one accounting event.

Revision ID: 067_primary_event_document_unique
Revises: 066_mapping_fk_restrict
Create Date: 2026-11-12
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "067_primary_event_document_unique"
down_revision: Union[str, Sequence[str], None] = "066_mapping_fk_restrict"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX_NAME = "uq_ed_primary_doc"
TABLE_NAME = "accounting.event_document"


def upgrade() -> None:
    op.execute(
        sa.text(
            f"""
            CREATE UNIQUE INDEX IF NOT EXISTS {INDEX_NAME}
                ON {TABLE_NAME} (document_id)
             WHERE role = 'primary'
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text(f"DROP INDEX IF EXISTS accounting.{INDEX_NAME}"))
