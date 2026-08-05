"""ADR-042 Phase 1 — Drop legacy valid_deal_status CHECK (migration 001), re-assert ck_deal_status (migration 024).

Migration 001 created CHECK `valid_deal_status` with 7 old values:
  negotiation, contract_signing, deposit, legal_check, payment, closed, cancelled

Migration 024 attempted to add CHECK `ck_deal_status` with 7 new values:
  initiated, verification, mortgage, registration, closing, completed, cancelled

Both constraints are simultaneously active because they have different names.
Only 'cancelled' is in both sets — almost all status values fail at least one CHECK.

This migration:
  1. Drops the legacy `valid_deal_status` CHECK (001)
  2. Re-asserts `ck_deal_status` (024) — idempotent, safe if already present

Pre-migration audit (run before applying):
  SELECT status, COUNT(*) FROM deals
  WHERE status NOT IN ('initiated', 'verification', 'mortgage', 'registration',
                        'closing', 'completed', 'cancelled')
  GROUP BY status;
  Expected: 0 rows.

One-way: dropping `valid_deal_status` is irreversible without restoring from backup.
"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "042a_drop_001_check_constraint"
down_revision: Union[str, Sequence[str], None] = "041_alter_property_type"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Drop the legacy CHECK from migration 001
    op.execute("ALTER TABLE deals DROP CONSTRAINT IF EXISTS valid_deal_status")

    # 2. Re-assert ck_deal_status from migration 024 (idempotent)
    op.execute("""
    DO $$ BEGIN
        ALTER TABLE deals ADD CONSTRAINT ck_deal_status
            CHECK (status IN ('initiated', 'verification', 'mortgage',
                              'registration', 'closing', 'completed', 'cancelled'));
    EXCEPTION WHEN duplicate_object THEN NULL;
    END $$;
    """)


def downgrade() -> None:
    # Drop ck_deal_status
    op.execute("ALTER TABLE deals DROP CONSTRAINT IF EXISTS ck_deal_status")

    # Restore legacy valid_deal_status from migration 001
    op.execute(
        "ALTER TABLE deals "
        "ADD CONSTRAINT valid_deal_status "
        "CHECK (status IN ('negotiation', 'contract_signing', 'deposit', "
        "'legal_check', 'payment', 'closed', 'cancelled'))"
    )
