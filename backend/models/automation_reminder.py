"""AutomationReminder — ``automation.automation_reminders`` (freeze §4.2, plan §4.1/§5.3).

Write ownership: ReminderService (S3) — schedule, send, acknowledge, cancel.
PENDING → SENT / CANCELLED (terminal), CAS transitions (I23). Org snapshot
(I17/O1), job_key UNIQUE (ID5), TIMESTAMPTZ (I18), SET NULL FKs.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.models.base import Base, TimestampMixin, UUIDMixin


class AutomationReminder(UUIDMixin, TimestampMixin, Base):
    """Automation reminder aggregate (freeze §4.2, plan §4.1)."""

    __tablename__ = "automation_reminders"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'SENT', 'CANCELLED')",
            name="ck_automation_reminders_status",
        ),
        CheckConstraint(
            "reminder_type IN ('SLA_WARNING', 'STAGE_ENTRY')",
            name="ck_automation_reminders_reminder_type",
        ),
        Index(
            "ix_automation_reminders_send_at_pending",
            "send_at",
            postgresql_where=text("status = 'PENDING' AND sent_at IS NULL"),
        ),
        Index("ix_automation_reminders_organization_id_status", "organization_id", "status"),
        {"schema": "automation"},
    )

    # Org scope — snapshot of deals.organization_id at creation (I17/O1)
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    deal_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("app.deals.deal_id", ondelete="SET NULL"), nullable=True
    )
    task_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("automation.automation_tasks.id", ondelete="SET NULL"), nullable=True
    )
    recipient_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    reminder_type: Mapped[str] = mapped_column(String(50), nullable=False)
    # Deterministic idempotency key (ID1): reminder:{reminder_type}:{deal_id}:{stage_key}:{trigger_event_id}
    job_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="PENDING")
    # Moment of send (UTC, T2); send_at = next_day_start_utc(due_date) − offset (I19/T3)
    send_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
