"""AutomationSchedule — ``automation.automation_schedules`` (freeze §4.6, plan §4.1/§5.5).

Write ownership: ScheduleService (S5) — source of truth for periodic schedules
(I21); APScheduler in-memory jobstore is execution only, never truth. Restore
from this table at startup (I21a); heartbeat = last_run_at (I21b).

System-wide by design (O6): NO organization_id. ACTIVE ↔ PAUSED/INACTIVE via
is_active (CAS, not terminal — reactivation allowed). schedule_key UNIQUE.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from backend.models.base import Base, TimestampMixin, UUIDMixin


class AutomationSchedule(UUIDMixin, TimestampMixin, Base):
    """Periodic schedule definition (freeze §4.6, plan §4.1)."""

    __tablename__ = "automation_schedules"
    __table_args__ = (
        CheckConstraint(
            "schedule_type IN ('CRON', 'INTERVAL', 'ONCE')",
            name="ck_automation_schedules_schedule_type",
        ),
        Index(
            "ix_automation_schedules_next_run_at_active",
            "next_run_at",
            postgresql_where=text("is_active"),
        ),
        {"schema": "automation"},
    )

    # System schedules: NO organization_id (O6).
    schedule_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    schedule_type: Mapped[str] = mapped_column(String(20), nullable=False)
    cron_expression: Mapped[str | None] = mapped_column(String(100), nullable=True)
    interval_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    handler: Mapped[str] = mapped_column(String(100), nullable=False)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Heartbeat (I21b): updated every tick; staleness > 120 s → critical alert.
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
