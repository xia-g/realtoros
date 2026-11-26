"""B5 P1 — Create automation schema + core aggregate tables (freeze §4.1–4.3, plan §6 049).

Revision ID: 049_automation_schema_core_tables
Revises: 048_create_document_intake_table
Create Date: 2026-08-05

Creates:
  - schema `automation` (CREATE SCHEMA IF NOT EXISTS)
  - automation.automation_tasks      (freeze §4.1, plan §4.1) — TaskOrchestrator S1 + AssignmentService S2
  - automation.automation_reminders  (freeze §4.2) — ReminderService S3
  - automation.automation_escalations(freeze §4.3) — EscalationService S4

Invariants: I17/O1 (organization_id NOT NULL — snapshot of deals.organization_id),
ID5 (job_key UNIQUE — deterministic idempotency key), I23 (CAS transitions — no
version column in v1), I18 (TIMESTAMPTZ), D5 (VARCHAR + CHECK). FKs are SET NULL
only — audit history is never cascade-deleted. trigger_event_id is a plain UUID
without FK (ADR-043 §7.2 cross-context).

Additive (I31): old code never reads schema `automation`; rollback = downgrade.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "049_automation_schema_core_tables"
down_revision: Union[str, Sequence[str], None] = "048_create_document_intake_table"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("CREATE SCHEMA IF NOT EXISTS automation"))

    # ------------------------------------------------------------------ #
    # automation_tasks — freeze §4.1 (org snapshot, embedded assignment) #
    # ------------------------------------------------------------------ #
    op.create_table(
        "automation_tasks",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("deal_id", sa.Uuid(), nullable=True),
        sa.Column("task_type", sa.String(50), nullable=False),
        sa.Column("job_key", sa.String(512), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("priority", sa.String(20), nullable=False, server_default=sa.text("'NORMAL'")),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assigned_to", sa.Uuid(), nullable=True),
        sa.Column("assigned_role", sa.String(50), nullable=True),
        sa.Column("assigned_by", sa.Uuid(), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reassigned_from", sa.Uuid(), nullable=True),
        sa.Column("completed_by", sa.Uuid(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by", sa.Uuid(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("trigger_event_id", sa.Uuid(), nullable=True),
        sa.Column("trigger_event_type", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "status IN ('PENDING', 'IN_PROGRESS', 'COMPLETED', 'FAILED', 'EXPIRED', 'CANCELLED')",
            name="ck_automation_tasks_status",
        ),
        sa.CheckConstraint(
            "task_type IN ('REVIEW', 'ADVANCE_READY', 'ESCALATION', 'COMPLIANCE_REVIEW')",
            name="ck_automation_tasks_task_type",
        ),
        sa.CheckConstraint(
            "priority IN ('LOW', 'NORMAL', 'MEDIUM', 'HIGH')",
            name="ck_automation_tasks_priority",
        ),
        sa.UniqueConstraint("job_key", name="uq_automation_tasks_job_key"),
        sa.ForeignKeyConstraint(["deal_id"], ["deals.id"], name="fk_automation_tasks_deal_id", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["assigned_to"], ["users.id"], name="fk_automation_tasks_assigned_to", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["assigned_by"], ["users.id"], name="fk_automation_tasks_assigned_by", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["completed_by"], ["users.id"], name="fk_automation_tasks_completed_by", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["cancelled_by"], ["users.id"], name="fk_automation_tasks_cancelled_by", ondelete="SET NULL"),
        schema="automation",
    )
    op.create_index("ix_automation_tasks_organization_id_status", "automation_tasks", ["organization_id", "status"], schema="automation")
    op.create_index("ix_automation_tasks_assigned_to_status", "automation_tasks", ["assigned_to", "status"], schema="automation")
    op.create_index("ix_automation_tasks_deal_id", "automation_tasks", ["deal_id"], schema="automation")
    op.create_index(
        "ix_automation_tasks_due_date_pending", "automation_tasks", ["due_date"],
        schema="automation", postgresql_where=sa.text("status = 'PENDING'"),
    )
    op.create_index(
        "ix_automation_tasks_status_pending", "automation_tasks", ["status"],
        schema="automation", postgresql_where=sa.text("status = 'PENDING'"),
    )

    # ------------------------------------------------------------------ #
    # automation_reminders — freeze §4.2                                 #
    # ------------------------------------------------------------------ #
    op.create_table(
        "automation_reminders",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("deal_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("recipient_user_id", sa.Uuid(), nullable=True),
        sa.Column("reminder_type", sa.String(50), nullable=False),
        sa.Column("job_key", sa.String(512), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("send_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "status IN ('PENDING', 'SENT', 'CANCELLED')",
            name="ck_automation_reminders_status",
        ),
        sa.CheckConstraint(
            "reminder_type IN ('SLA_WARNING', 'STAGE_ENTRY')",
            name="ck_automation_reminders_reminder_type",
        ),
        sa.UniqueConstraint("job_key", name="uq_automation_reminders_job_key"),
        sa.ForeignKeyConstraint(["deal_id"], ["deals.id"], name="fk_automation_reminders_deal_id", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["task_id"], ["automation.automation_tasks.id"], name="fk_automation_reminders_task_id", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["recipient_user_id"], ["users.id"], name="fk_automation_reminders_recipient_user_id", ondelete="SET NULL"),
        schema="automation",
    )
    op.create_index(
        "ix_automation_reminders_send_at_pending", "automation_reminders", ["send_at"],
        schema="automation", postgresql_where=sa.text("status = 'PENDING' AND sent_at IS NULL"),
    )
    op.create_index("ix_automation_reminders_organization_id_status", "automation_reminders", ["organization_id", "status"], schema="automation")

    # ------------------------------------------------------------------ #
    # automation_escalations — freeze §4.3                               #
    # ------------------------------------------------------------------ #
    op.create_table(
        "automation_escalations",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("deal_id", sa.Uuid(), nullable=True),
        sa.Column("sla_id", sa.Uuid(), nullable=True),
        sa.Column("escalated_to_user_id", sa.Uuid(), nullable=True),
        sa.Column("level", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("job_key", sa.String(512), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'TRIGGERED'")),
        sa.Column("triggered_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "status IN ('TRIGGERED', 'RESOLVED', 'DISMISSED')",
            name="ck_automation_escalations_status",
        ),
        sa.CheckConstraint("level >= 1", name="ck_automation_escalations_level"),
        sa.UniqueConstraint("job_key", name="uq_automation_escalations_job_key"),
        sa.ForeignKeyConstraint(["deal_id"], ["deals.id"], name="fk_automation_escalations_deal_id", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["sla_id"], ["deal_slas.id"], name="fk_automation_escalations_sla_id", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["escalated_to_user_id"], ["users.id"], name="fk_automation_escalations_escalated_to_user_id", ondelete="SET NULL"),
        schema="automation",
    )
    op.create_index("ix_automation_escalations_deal_id_status", "automation_escalations", ["deal_id", "status"], schema="automation")
    op.create_index("ix_automation_escalations_organization_id_status", "automation_escalations", ["organization_id", "status"], schema="automation")


def downgrade() -> None:
    # Drop child tables first (reminders reference tasks). The `automation`
    # schema is kept (043 pattern — other streams may use it later).
    op.drop_table("automation_reminders", schema="automation")
    op.drop_table("automation_escalations", schema="automation")
    op.drop_table("automation_tasks", schema="automation")
