"""070_event_identity_reservation

Creates accounting.event_identity_reservation — a non-partitioned table that
atomically reserves logical event identities across all event partitions.

Rationale:
- accounting.accounting_event is PARTITIONED BY RANGE(event_date)
- PostgreSQL does NOT support global unique constraints on partitioned tables
  unless the constraint includes ALL partition key columns
- event_fingerprint (the logical identity key) is NOT part of the partition key
- Therefore a plain UNIQUE index on fingerprint cannot enforce global uniqueness
- SELECT-before-INSERT is racy and NOT atomic

Design:
- Non-partitioned reservation table with UNIQUE (event_fingerprint, scope)
- Atomic INSERT ... ON CONFLICT DO NOTHING provides exactly-once reservation
- Reservation is the admission mechanism: claim functions verify a reservation
  exists before processing an event
- Scope distinguishes normal events (scope='normal') from canary events
  (scope='canary:<batch_id>'), preventing cross-batch contamination
- On transaction rollback, reservation is automatically undone
- On duplicate delivery, ON CONFLICT DO NOTHING returns no row → idempotent
- Conflicting payloads with same fingerprint are rejected (identity wins over
  payload differences — caller must use different fingerprint for different data)
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "070_event_identity_reservation"
down_revision: str | None = "069_canary_event_columns"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "event_identity_reservation",
        sa.Column(
            "reservation_id",
            sa.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column(
            "event_fingerprint",
            sa.String(length=64),
            nullable=False,
        ),
        sa.Column(
            "scope",
            sa.String(length=128),
            nullable=False,
        ),
        sa.Column(
            "event_id",
            sa.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column(
            "reserved_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "is_current",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.PrimaryKeyConstraint(
            "reservation_id",
            name="pk_event_identity_reservation",
        ),
        sa.UniqueConstraint(
            "event_fingerprint",
            "scope",
            name="uq_event_identity_reservation_fingerprint_scope",
        ),
        schema="accounting",
    )

    op.create_index(
        "idx_event_identity_reservation_fingerprint",
        "event_identity_reservation",
        ["event_fingerprint"],
        unique=False,
        schema="accounting",
    )

    op.create_index(
        "idx_event_identity_reservation_scope",
        "event_identity_reservation",
        ["scope"],
        unique=False,
        schema="accounting",
    )


def downgrade() -> None:
    op.drop_index(
        "idx_event_identity_reservation_scope",
        table_name="event_identity_reservation",
        schema="accounting",
    )
    op.drop_index(
        "idx_event_identity_reservation_fingerprint",
        table_name="event_identity_reservation",
        schema="accounting",
    )
    op.drop_table("event_identity_reservation", schema="accounting")
