"""B3 Phase 3 — Add progress, breached_at, warned_at, status check to deal_slas.

Revision ID: 045_add_sla_progress_and_breach
Revises: 044_add_organization_id_to_deals
Create Date: 2026-07-31
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "045_add_sla_progress_and_breach"
down_revision: Union[str, Sequence[str], None] = "044_add_organization_id_to_deals"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add progress column (0-100 tracking)
    op.add_column(
        "deal_slas",
        sa.Column("progress", sa.Float(), nullable=True, server_default="0"),
    )

    # 2. Add breached_at column
    op.add_column(
        "deal_slas",
        sa.Column("breached_at", sa.DateTime(timezone=True), nullable=True),
    )

    # 3. Add warned_at column
    op.add_column(
        "deal_slas",
        sa.Column("warned_at", sa.DateTime(timezone=True), nullable=True),
    )

    # 4. Drop any existing check constraint on status (to replace)
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'ck_sla_status'
                      AND conrelid = 'deal_slas'::regclass
                ) THEN
                    ALTER TABLE deal_slas DROP CONSTRAINT ck_sla_status;
                END IF;
            END $$;
            """
        )
    )

    # 5. Create new check constraint with complete status set
    op.create_check_constraint(
        constraint_name="ck_sla_status",
        table_name="deal_slas",
        condition="status IN ('pending', 'active', 'warning', 'breached', 'completed')",
    )


def downgrade() -> None:
    # Drop new constraint
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'ck_sla_status'
                      AND conrelid = 'deal_slas'::regclass
                ) THEN
                    ALTER TABLE deal_slas DROP CONSTRAINT ck_sla_status;
                END IF;
            END $$;
            """
        )
    )

    # Create old constraint
    op.create_check_constraint(
        constraint_name="ck_sla_status",
        table_name="deal_slas",
        condition="status IN ('pending', 'active', 'completed')",
    )

    # Drop added columns
    op.drop_column("deal_slas", "warned_at")
    op.drop_column("deal_slas", "breached_at")
    op.drop_column("deal_slas", "progress")
