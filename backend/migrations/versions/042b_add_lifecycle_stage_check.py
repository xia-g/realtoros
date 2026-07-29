"""ADR-042 Phase 3 — Add lifecycle_stage CHECK constraint and NOT NULL.

Migration 042b: adds ck_deal_lifecycle_stage CHECK + NOT NULL on deals.lifecycle_stage.

Canonical lifecycle_stage values (ADR-042):
  deal_candidate → document_review → ready_for_accounting → completed

Pre-migration audit (confirmed before applying):
  - 2 active deals, both with canonical lifecycle_stage values
  - 0 NULL lifecycle_stage rows
  - Only ck_deal_status CHECK currently active on deals

Upgrade:
  1. Backfill any NULL lifecycle_stage values (safe — none found)
  2. Add CHECK constraint ck_deal_lifecycle_stage
  3. Set NOT NULL on lifecycle_stage column

Downgrade:
  1. Drop NOT NULL
  2. Drop CHECK constraint
"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "042b_add_lifecycle_stage_check"
down_revision: Union[str, Sequence[str], None] = "042a_drop_001_check_constraint"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Backfill any NULL lifecycle_stage values (safe no-op — audit confirms 0 NULLs)
    op.execute(
        "UPDATE deals SET lifecycle_stage = 'deal_candidate' WHERE lifecycle_stage IS NULL"
    )

    # 2. Add CHECK constraint
    op.execute(
        "ALTER TABLE deals ADD CONSTRAINT ck_deal_lifecycle_stage "
        "CHECK (lifecycle_stage IN ('deal_candidate', 'document_review', "
        "'ready_for_accounting', 'completed'))"
    )

    # 3. Set NOT NULL
    op.execute("ALTER TABLE deals ALTER COLUMN lifecycle_stage SET NOT NULL")


def downgrade() -> None:
    # 1. Drop NOT NULL
    op.execute("ALTER TABLE deals ALTER COLUMN lifecycle_stage DROP NOT NULL")

    # 2. Drop CHECK constraint
    op.execute("ALTER TABLE deals DROP CONSTRAINT IF EXISTS ck_deal_lifecycle_stage")
