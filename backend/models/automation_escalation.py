"""AutomationEscalation — ``automation.automation_escalations`` (freeze §4.3, plan §4.1/§5.4).

Write ownership: EscalationService (S4) — trigger, resolve, dismiss.
TRIGGERED → RESOLVED / DISMISSED (terminal), CAS transitions (I23). Org
snapshot (I17/O1), job_key UNIQUE (ID5), TIMESTAMPTZ (I18), SET NULL FKs.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.models.base import Base, TimestampMixin, UUIDMixin


class AutomationEscalation(UUIDMixin, TimestampMixin, Base):
    """Automation escalation aggregate (freeze §4.3, plan §4.1)."""

    __tablename__ = "automation_escalations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('TRIGGERED', 'RESOLVED', 'DISMISSED')",
            name="ck_automation_escalations_status",
        ),
        CheckConstraint("level >= 1", name="ck_automation_escalations_level"),
        Index("ix_automation_escalations_deal_id_status", "deal_id", "status"),
        Index("ix_automation_escalations_organization_id_status", "organization_id", "status"),
        {"schema": "automation"},
    )

    # Org scope — snapshot of deals.organization_id at creation (I17/O1)
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    deal_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("app.deals.deal_id", ondelete="SET NULL"), nullable=True
    )
    sla_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("app.deal_slas.id", ondelete="SET NULL"), nullable=True
    )
    escalated_to_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    # Escalation level (1 = first level, policy registry S7)
    level: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    # Deterministic idempotency key (ID1): escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}
    job_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="TRIGGERED")
    triggered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
