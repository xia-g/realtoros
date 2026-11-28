"""Deal SLA — операционные дедлайны сделки."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID
from sqlalchemy import CheckConstraint, Date, DateTime, Float, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from backend.models.base import Base, TimestampMixin, UUIDMixin

class DealSLA(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "deal_slas"

    tenant_id = mapped_column(
        ForeignKey("public.tenants.tenant_id"), nullable=False, index=True
    )
    deal_id = mapped_column(ForeignKey("app.deals.deal_id", ondelete="CASCADE"), nullable=False, index=True)
    stage_key = mapped_column(String(50), nullable=False, index=True)
    sla_type = mapped_column(String(30), nullable=False, default="stage")
    due_date = mapped_column(Date, nullable=False)
    progress: Mapped[float | None] = mapped_column(Float, nullable=True, default=0.0)
    completed_at = mapped_column(DateTime(timezone=True), nullable=True)
    breached_at = mapped_column(DateTime(timezone=True), nullable=True)
    warned_at = mapped_column(DateTime(timezone=True), nullable=True)
    status = mapped_column(String(20), nullable=False, default="pending")
    notes = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'active', 'warning', 'breached', 'completed')",
            name="ck_sla_status",
        ),
        UniqueConstraint("deal_id", "stage_key", name="uq_deal_slas_deal_stage"),
        {"schema": "app"},
    )
