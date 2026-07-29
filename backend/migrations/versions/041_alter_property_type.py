"""Expand property_type from VARCHAR(20) to VARCHAR(100) and drop CHECK constraint.

Stream 01 P0 fix: OCR may emit concatenated property_type values
(e.g. 'нежилое, этаж № 4, кадастровый номер 78:07:0003009:1342' — 57 chars).
VARCHAR(20) + CHECK constraint causes overflow → consumer dead-letter.
Normalization at the resolver layer provides safety; the CHECK is moved
to application-level validation.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "041_alter_property_type"
down_revision: Union[str, Sequence[str], None] = "040_add_promoted_deal_id"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE properties DROP CONSTRAINT IF EXISTS valid_property_type")
    op.alter_column(
        "properties",
        "property_type",
        type_=sa.VARCHAR(100),
        existing_type=sa.VARCHAR(20),
        nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "properties",
        "property_type",
        type_=sa.VARCHAR(20),
        existing_type=sa.VARCHAR(100),
        nullable=False,
    )
    op.execute(
        "ALTER TABLE properties "
        "ADD CONSTRAINT valid_property_type "
        "CHECK (property_type IN ('apartment', 'house', 'commercial', 'land', 'townhouse', 'penthouse'))"
    )
