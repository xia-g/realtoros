"""B5 P1 — automation_dead_letters (freeze §4.5, plan §6 051).

Revision ID: 051_automation_dead_letters
Revises: 050_automation_execution_schedules
Create Date: 2026-08-05

Creates:
  - automation.automation_dead_letters (freeze §4.5, plan §4.1) — AutomationRecoveryService S8

UNIQUE(job_key) — one DLQ row per job_key (ID7). Lifecycle PENDING_REVIEW →
RESOLVED/IGNORED (CAS). organization_id NULL (O6 — org-preserving: org-scoped
jobs carry their org snapshot into the DLQ row; system jobs stay NULL).
Retention: resolve/ignore + 30 days (S7 policy, v2 archival job).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "051_automation_dead_letters"
down_revision: Union[str, Sequence[str], None] = "050_automation_execution_schedules"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "automation_dead_letters",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("job_key", sa.String(512), nullable=False),
        sa.Column("job_type", sa.String(50), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'PENDING_REVIEW'")),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_error_type", sa.String(100), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.Uuid(), nullable=True),
        sa.Column("resolution_notes", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "status IN ('PENDING_REVIEW', 'RESOLVED', 'IGNORED')",
            name="ck_automation_dead_letters_status",
        ),
        sa.CheckConstraint("max_attempts >= 1", name="ck_automation_dead_letters_max_attempts"),
        sa.UniqueConstraint("job_key", name="uq_automation_dead_letters_job_key"),
        sa.ForeignKeyConstraint(["resolved_by"], ["users.id"], name="fk_automation_dead_letters_resolved_by", ondelete="SET NULL"),
        schema="automation",
    )
    op.create_index(
        "ix_automation_dead_letters_status_pending_review", "automation_dead_letters", ["status"],
        schema="automation", postgresql_where=sa.text("status = 'PENDING_REVIEW'"),
    )
    # Org-scoped inspection (I28): DLQ org filter is a first-class query path.
    op.create_index("ix_automation_dead_letters_organization_id", "automation_dead_letters", ["organization_id"], schema="automation")


def downgrade() -> None:
    op.drop_table("automation_dead_letters", schema="automation")
