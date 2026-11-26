"""B5 S6 — automation_job_executions lifecycle states + durable claiming columns.

Revision ID: 055_execution_lifecycle_states
Revises: 054_organization_members
Create Date: 2026-08-06

Why this migration exists (proven schema insufficiency, plan §7.2 / S6 part 1):
- The frozen 3-state CHECK ``status IN ('RETRYING','SUCCESS','FAILED')`` (050)
  CANNOT store the execution lifecycle required by the durable claiming protocol:
  PENDING (created, awaiting due time), CLAIMED (lease held), RUNNING (handler
  executing), SUCCEEDED, RETRYABLE_FAILED (backoff scheduled), PERMANENTLY_FAILED
  (poison, max attempts), ABANDONED (recovered/expired claim), DEAD_LETTERED
  (moved to DLQ). Repository-only code cannot widen a CHECK constraint — schema
  change is mandatory.
- ``claim_token VARCHAR(36) NULL`` + UNIQUE — the claiming protocol mints a
  statistically-unique uuid4 claim token per claim (S6 part 1: claim_due_work);
  no column existed for it.
- ``work_id VARCHAR(128) NULL`` — materializes the ExecutionWork descriptor's
  work_id (the aggregate the work refers to) on the execution row; job_key stays
  the idempotency key (freeze ID1) and is NOT a reliable work-id carrier.
- Partial-index repoint: the old predicates reference states that no longer
  exist (``status='RETRYING'`` / ``status='FAILED'``). The due-lookup index now
  serves the claimable scan (PENDING/RETRYABLE_FAILED by next_attempt_at); the
  expired-claim index serves recovery (CLAIMED/RUNNING by claim_expires_at).

Mapping to the target execution model (plan §7.2 / S6 descriptor):
- execution_key = job_key#attempt (derived, no column — UNIQUE(job_key, attempt)
  already identifies an execution), idempotency_key = job_key (ID1).
- scheduled_for / retry_at = next_attempt_at (one due column, two roles).
- failure_classification / error_summary = error_type / error_message.
- attempt_number = attempt, org = organization_id (O6: NULL for system jobs).

Linear chain only (048 → … → 054 → 055, single head). No inspector guards:
the table is created earlier in this same linear chain (050), so partial
application is impossible on a linear upgrade. Downgrade reverses exactly.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "055_execution_lifecycle_states"
down_revision: Union[str, Sequence[str], None] = "054_organization_members"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: New execution lifecycle (S6 part 1): claimable → claimed → running →
#: succeeded / retryable_failed / permanently_failed / abandoned / dead_lettered.
#: Single-line literal so models/migrations CHECK agreement tests (D5) match verbatim.
EXECUTION_STATUS_CHECK = "status IN ('PENDING', 'CLAIMED', 'RUNNING', 'SUCCEEDED', 'RETRYABLE_FAILED', 'PERMANENTLY_FAILED', 'ABANDONED', 'DEAD_LETTERED')"


def upgrade() -> None:
    # Widen the status CHECK (the 3-state set cannot express the lifecycle).
    op.drop_constraint(
        "ck_automation_job_executions_status",
        "automation_job_executions",
        schema="automation",
        type_="check",
    )
    op.create_check_constraint(
        "ck_automation_job_executions_status",
        "automation_job_executions",
        EXECUTION_STATUS_CHECK,
        schema="automation",
    )
    # New rows are PENDING (awaiting their due time), not RETRYING.
    op.alter_column(
        "automation_job_executions",
        "status",
        server_default=sa.text("'PENDING'"),
        schema="automation",
        existing_type=sa.String(20),
        existing_nullable=False,
    )

    # Durable claiming columns (plan §7.2, S6 part 1).
    op.add_column(
        "automation_job_executions",
        sa.Column("work_id", sa.String(128), nullable=True),
        schema="automation",
    )
    op.add_column(
        "automation_job_executions",
        sa.Column("claim_token", sa.String(36), nullable=True),
        schema="automation",
    )
    # uuid4 tokens are statistically unique; the constraint makes it explicit
    # (NULLs never conflict — PG and SQLite both allow multiple NULLs in UNIQUE).
    op.create_unique_constraint(
        "uq_automation_job_executions_claim_token",
        "automation_job_executions",
        ["claim_token"],
        schema="automation",
    )

    # Repoint partial indexes to the new states (old predicates are dead).
    op.drop_index(
        "ix_automation_job_executions_status_failed",
        table_name="automation_job_executions",
        schema="automation",
    )
    op.drop_index(
        "ix_automation_job_executions_next_attempt_at_retrying",
        table_name="automation_job_executions",
        schema="automation",
    )
    # Due lookup for the claimable scan (claim_due_work): eligible by due time.
    op.create_index(
        "ix_automation_job_executions_claimable_due",
        "automation_job_executions",
        ["next_attempt_at"],
        schema="automation",
        postgresql_where=sa.text("status IN ('PENDING', 'RETRYABLE_FAILED')"),
    )
    # Expired-claim lookup (recovery / observability).
    op.create_index(
        "ix_automation_job_executions_claim_expires_at",
        "automation_job_executions",
        ["claim_expires_at"],
        schema="automation",
        postgresql_where=sa.text("status IN ('CLAIMED', 'RUNNING')"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_automation_job_executions_claim_expires_at",
        table_name="automation_job_executions",
        schema="automation",
    )
    op.drop_index(
        "ix_automation_job_executions_claimable_due",
        table_name="automation_job_executions",
        schema="automation",
    )
    op.create_index(
        "ix_automation_job_executions_next_attempt_at_retrying",
        "automation_job_executions",
        ["next_attempt_at"],
        schema="automation",
        postgresql_where=sa.text("status = 'RETRYING'"),
    )
    op.create_index(
        "ix_automation_job_executions_status_failed",
        "automation_job_executions",
        ["status"],
        schema="automation",
        postgresql_where=sa.text("status = 'FAILED'"),
    )

    op.drop_constraint(
        "uq_automation_job_executions_claim_token",
        "automation_job_executions",
        schema="automation",
        type_="unique",
    )
    op.drop_column("automation_job_executions", "claim_token", schema="automation")
    op.drop_column("automation_job_executions", "work_id", schema="automation")

    op.alter_column(
        "automation_job_executions",
        "status",
        server_default=sa.text("'RETRYING'"),
        schema="automation",
        existing_type=sa.String(20),
        existing_nullable=False,
    )
    op.drop_constraint(
        "ck_automation_job_executions_status",
        "automation_job_executions",
        schema="automation",
        type_="check",
    )
    op.create_check_constraint(
        "ck_automation_job_executions_status",
        "automation_job_executions",
        "status IN ('RETRYING', 'SUCCESS', 'FAILED')",
        schema="automation",
    )
