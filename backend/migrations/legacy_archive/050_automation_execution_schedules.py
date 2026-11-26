"""B5 P1 — automation_job_executions + automation_schedules (freeze §4.4/§4.6, plan §6 050).

Revision ID: 050_automation_execution_schedules
Revises: 049_automation_schema_core_tables
Create Date: 2026-08-05

Creates:
  - automation.automation_job_executions (freeze §4.4, plan §4.1) — AutomationExecutionService S6
  - automation.automation_schedules      (freeze §4.6, plan §4.1) — ScheduleService S5

Executions: UNIQUE(job_key, attempt) (ID2) — idempotency of attempts; claim
lease fields (claimed_by VARCHAR(64)/claimed_at/claim_expires_at/next_attempt_at)
are the durable claiming protocol (plan §7.2, additive refinement of freeze §4.4);
organization_id NULL (O6 — org-scoped when the job is org-scoped).
Schedules: system-wide (O6 — NO organization_id), schedule_key UNIQUE,
schedule_type CHECK ('CRON','INTERVAL','ONCE'), heartbeat last_run_at (I21b).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "050_automation_execution_schedules"
down_revision: Union[str, Sequence[str], None] = "049_automation_schema_core_tables"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ------------------------------------------------------------------ #
    # automation_job_executions — freeze §4.4 / plan §7.2                #
    # ------------------------------------------------------------------ #
    op.create_table(
        "automation_job_executions",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("job_key", sa.String(512), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("job_type", sa.String(50), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'RETRYING'")),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_by", sa.String(64), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("error_type", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "status IN ('RETRYING', 'SUCCESS', 'FAILED')",
            name="ck_automation_job_executions_status",
        ),
        sa.CheckConstraint("attempt >= 1", name="ck_automation_job_executions_attempt"),
        sa.UniqueConstraint("job_key", "attempt", name="uq_automation_job_executions_job_key_attempt"),
        schema="automation",
    )
    op.create_index(
        "ix_automation_job_executions_job_key_attempt", "automation_job_executions",
        ["job_key", sa.text("attempt DESC")], schema="automation",
    )
    op.create_index(
        "ix_automation_job_executions_status_failed", "automation_job_executions", ["status"],
        schema="automation", postgresql_where=sa.text("status = 'FAILED'"),
    )
    op.create_index(
        "ix_automation_job_executions_next_attempt_at_retrying", "automation_job_executions", ["next_attempt_at"],
        schema="automation", postgresql_where=sa.text("status = 'RETRYING'"),
    )
    # Org-scoped inspection (I28): org filter on executions is a first-class query path.
    op.create_index("ix_automation_job_executions_organization_id", "automation_job_executions", ["organization_id"], schema="automation")

    # ------------------------------------------------------------------ #
    # automation_schedules — freeze §4.6 (system-wide, no org)           #
    # ------------------------------------------------------------------ #
    op.create_table(
        "automation_schedules",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("schedule_key", sa.String(128), nullable=False),
        sa.Column("schedule_type", sa.String(20), nullable=False),
        sa.Column("cron_expression", sa.String(100), nullable=True),
        sa.Column("interval_seconds", sa.Integer(), nullable=True),
        sa.Column("handler", sa.String(100), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "schedule_type IN ('CRON', 'INTERVAL', 'ONCE')",
            name="ck_automation_schedules_schedule_type",
        ),
        sa.UniqueConstraint("schedule_key", name="uq_automation_schedules_schedule_key"),
        schema="automation",
    )
    op.create_index(
        "ix_automation_schedules_next_run_at_active", "automation_schedules", ["next_run_at"],
        schema="automation", postgresql_where=sa.text("is_active"),
    )


def downgrade() -> None:
    op.drop_table("automation_schedules", schema="automation")
    op.drop_table("automation_job_executions", schema="automation")
