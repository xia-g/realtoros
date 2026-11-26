"""ADR-042 Phase 3 — Add lifecycle_stage CHECK constraint and NOT NULL.

Migration 042b: adds ck_deal_lifecycle_stage CHECK + NOT NULL on deals.lifecycle_stage.

Canonical lifecycle_stage values (ADR-042):
  deal_candidate → document_review → ready_for_accounting → completed

Migration remediation (epic3-stream-a-lifecycle-hardening):
`deals.lifecycle_stage` is declared in the ORM model but was never created by any
migration (it exists on production out-of-band, varchar(50) NOT NULL DEFAULT
'deal_candidate'). Fresh databases therefore failed here with "column
lifecycle_stage does not exist". This upgrade now creates the column (matching
the production-proven definition) when it is missing — a safe no-op on databases
that already have it.

Pre-migration audit (confirmed before applying):
  - 2 active deals, both with canonical lifecycle_stage values
  - 0 NULL lifecycle_stage rows
  - Only ck_deal_status CHECK currently active on deals

Upgrade:
  0. Create lifecycle_stage column if missing (production-matching DDL)
  1. Backfill any NULL lifecycle_stage values (safe — none found)
  2. Add CHECK constraint ck_deal_lifecycle_stage
  3. Set NOT NULL on lifecycle_stage column

Downgrade:
  1. Drop NOT NULL
  2. Drop CHECK constraint
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "042b_add_lifecycle_stage_check"
down_revision: Union[str, Sequence[str], None] = "042a_drop_001_check_constraint"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 0. Create the column if missing (production-proven DDL — the column was
    #    never created by any migration; it exists out-of-band on production).
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("deals", schema="public")}
    if "lifecycle_stage" not in columns:
        op.add_column(
            "deals",
            sa.Column(
                "lifecycle_stage",
                sa.String(50),
                nullable=False,
                server_default="deal_candidate",
            ),
        )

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
