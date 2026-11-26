"""AutomationDeadLetter — ``automation.automation_dead_letters`` (freeze §4.5, plan §4.1).

Write ownership: AutomationRecoveryService (S8) — create (R2) and resolve
RETRY/IGNORE (R4). UNIQUE(job_key) — one DLQ row per job_key (ID7). CAS resolve
(PENDING_REVIEW → RESOLVED/IGNORED). Retention: resolve/ignore + 30 days (S7 policy).

organization_id is NULLABLE (O6): org-preserving — org-scoped jobs carry their
org snapshot into the DLQ row; system jobs stay NULL.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.models.base import Base, TimestampMixin, UUIDMixin


class AutomationDeadLetter(UUIDMixin, TimestampMixin, Base):
    """Dead-letter row for manual recovery (freeze §4.5, plan §4.1)."""

    __tablename__ = "automation_dead_letters"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING_REVIEW', 'RESOLVED', 'IGNORED')",
            name="ck_automation_dead_letters_status",
        ),
        CheckConstraint("max_attempts >= 1", name="ck_automation_dead_letters_max_attempts"),
        Index(
            "ix_automation_dead_letters_status_pending_review",
            "status",
            postgresql_where=text("status = 'PENDING_REVIEW'"),
        ),
        Index("ix_automation_dead_letters_organization_id", "organization_id"),
        {"schema": "automation"},
    )

    # O6: org-preserving — NULL for system (org-less) jobs.
    organization_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    # One DLQ row per job_key (ID7); references the aggregate, NO FK.
    job_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    job_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="PENDING_REVIEW"
    )
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="3")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
