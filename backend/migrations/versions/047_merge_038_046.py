"""merge 038+046

Migration remediation (epic3-stream-a-lifecycle-hardening):
Resolves the forked history — branch A (038_add_accounting_correlation)
and branch B (039→046) both descend from 037_add_property_cadastral_number.
This merge revision makes the two heads converge so `alembic upgrade head`
works on fresh and existing databases.

Revision ID: 047_merge_038_046
Revises: 038_add_accounting_correlation, 046_add_graph_edge_constraints
Create Date: 2026-08-05 16:08:14.658453
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "047_merge_038_046"
down_revision: Union[str, Sequence[str], None] = (
    "038_add_accounting_correlation",
    "046_add_graph_edge_constraints",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
