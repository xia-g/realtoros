"""069_canary_event_columns: Add canary_batch_id and is_synthetic to accounting_event.

Adds two nullable columns for canary isolation:
- canary_batch_id: UUID, nullable — exact batch identifier for canary-scoped processing
- is_synthetic: BOOLEAN, nullable, default false — synthetic event marker

Because accounting.accounting_event is partitioned by RANGE (event_date), columns
must be added to the parent table and will automatically propagate to existing
and future partitions.

New partitions created by create_monthly_partition() will inherit the columns.
"""

from alembic import op
import sqlalchemy as sa

revision: str = "069_canary_event_columns"
down_revision: str | None = "068_backfill_company_tax_regimes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add canary_batch_id and is_synthetic to parent table
    # These will propagate to all existing partitions automatically
    op.execute("""
    ALTER TABLE accounting.accounting_event
    ADD COLUMN IF NOT EXISTS canary_batch_id UUID NULL,
    ADD COLUMN IF NOT EXISTS is_synthetic BOOLEAN NOT NULL DEFAULT false;
    """)

    # Add partial index for canary-scoped claim isolation
    # Only applies to synthetic events, so overhead is minimal
    op.execute("""
    DO $$ BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_indexes
            WHERE indexname = 'idx_event_canary_batch'
        ) THEN
            CREATE INDEX idx_event_canary_batch
                ON accounting.accounting_event (canary_batch_id)
            WHERE is_synthetic = true AND canary_batch_id IS NOT NULL;
        END IF;
    END $$;
    """)

    # Add partial index for normal worker to efficiently exclude synthetic events
    op.execute("""
    DO $$ BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_indexes
            WHERE indexname = 'idx_event_normal_claim'
        ) THEN
            CREATE INDEX idx_event_normal_claim
                ON accounting.accounting_event (processing_state, created_at)
            WHERE is_synthetic = false OR is_synthetic IS NULL;
        END IF;
    END $$;
    """)


def downgrade() -> None:
    # Drop indexes first
    op.execute("DROP INDEX IF EXISTS accounting.idx_event_normal_claim;")
    op.execute("DROP INDEX IF EXISTS accounting.idx_event_canary_batch;")

    # Remove columns from parent table (cascades to partitions)
    op.execute("""
    ALTER TABLE accounting.accounting_event
    DROP COLUMN IF EXISTS is_synthetic,
    DROP COLUMN IF EXISTS canary_batch_id;
    """)
