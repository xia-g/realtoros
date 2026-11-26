"""AutomationTask — ``automation.automation_tasks`` (freeze §4.1, plan §4.1/§5.1).

Write ownership: TaskOrchestrator (S1) for status/lifecycle columns;
AssignmentService (S2) for the embedded assignment columns (assigned_to /
assigned_role / assigned_by / assigned_at / reassigned_from). Everything else
is forbidden to write this table (freeze §3.1).

Persistence-foundation slice (S1/P1): the model mirrors migration 049 exactly —
org snapshot (I17/O1), job_key UNIQUE (ID5), VARCHAR + CHECK (D5), TIMESTAMPTZ
(I18), SET NULL FKs (audit history is never cascade-deleted). Optimistic
concurrency is CAS (``UPDATE … WHERE status = :prev``, I23) — no version column
in v1 (freeze §4.1).
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.models.base import Base, TimestampMixin, UUIDMixin


class AutomationTask(UUIDMixin, TimestampMixin, Base):
    """Automation task aggregate (freeze §4.1, plan §4.1)."""

    __tablename__ = "automation_tasks"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'IN_PROGRESS', 'COMPLETED', 'FAILED', 'EXPIRED', 'CANCELLED')",
            name="ck_automation_tasks_status",
        ),
        CheckConstraint(
            "task_type IN ('REVIEW', 'ADVANCE_READY', 'ESCALATION', 'COMPLIANCE_REVIEW')",
            name="ck_automation_tasks_task_type",
        ),
        CheckConstraint(
            "priority IN ('LOW', 'NORMAL', 'MEDIUM', 'HIGH')",
            name="ck_automation_tasks_priority",
        ),
        Index("ix_automation_tasks_organization_id_status", "organization_id", "status"),
        Index("ix_automation_tasks_assigned_to_status", "assigned_to", "status"),
        Index("ix_automation_tasks_deal_id", "deal_id"),
        Index(
            "ix_automation_tasks_due_date_pending",
            "due_date",
            postgresql_where=text("status = 'PENDING'"),
        ),
        Index(
            "ix_automation_tasks_status_pending",
            "status",
            postgresql_where=text("status = 'PENDING'"),
        ),
        {"schema": "automation"},
    )

    # Org scope — snapshot of deals.organization_id at creation (I17/O1), NOT a join.
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    deal_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("app.deals.deal_id", ondelete="SET NULL"), nullable=True
    )
    task_type: Mapped[str] = mapped_column(String(50), nullable=False)
    # Deterministic idempotency key (ID1): task:{task_type}:{deal_id}:{stage}:{trigger_event_id}
    job_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    priority: Mapped[str] = mapped_column(String(20), nullable=False, server_default="NORMAL")
    # Lifecycle: PENDING → IN_PROGRESS → COMPLETED/FAILED; PENDING → EXPIRED/CANCELLED
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="PENDING")
    due_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Embedded assignment state (S2 owns these columns, freeze §3 S2 / plan §5.2)
    assigned_to: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    assigned_role: Mapped[str | None] = mapped_column(String(50), nullable=True)
    assigned_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reassigned_from: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)

    # Terminal lifecycle timestamps
    completed_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Trigger trace — cross-context UUID, deliberately WITHOUT FK (ADR-043 §7.2)
    trigger_event_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    trigger_event_type: Mapped[str] = mapped_column(String(100), nullable=False)
