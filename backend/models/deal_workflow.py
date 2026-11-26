"""Deal Workflow — управляемый жизненный цикл сделки.

Per ADR-042, Deal uses a two-tier lifecycle model:
  - deals.status (legal/transactional): initiated → verification → mortgage → registration → closing → completed
  - deals.lifecycle_stage (product/business): deal_candidate → document_review → ready_for_accounting → completed

DealWorkflow.current_stage maps to deals.status clusters:
  LEAD, PROPERTY_SELECTION, NEGOTIATION → initiated
  ADVANCE_PAYMENT, DOCUMENT_COLLECTION      → verification
  BANK_APPROVAL                             → mortgage
  SIGNING                                   → registration
  REGISTRATION, TRANSFER                    → closing
  CLOSED                                    → completed
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql.sqltypes import UUID

from backend.models.base import Base, TimestampMixin, UUIDMixin


class DealWorkflow(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "deal_workflows"

    deal_id: Mapped[UUID] = mapped_column(ForeignKey("app.deals.deal_id", ondelete="CASCADE"), nullable=False, index=True)
    workflow_type: Mapped[str] = mapped_column(String(50), nullable=False, default="SALE_APARTMENT")
    playbook_id: Mapped[UUID | None] = mapped_column(
    UUID(),
    ForeignKey("deal_playbooks.id", ondelete="SET NULL"),
    nullable=True,
)
    current_stage: Mapped[str] = mapped_column(String(50), nullable=False, default="LEAD")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    deal: Mapped["Deal"] = relationship("Deal", back_populates="workflows")  # noqa: F821
    transitions: Mapped[list["DealStageTransition"]] = relationship("DealStageTransition", back_populates="workflow", cascade="all, delete-orphan")  # noqa: F821


class DealStageTransition(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "deal_stage_transitions"

    workflow_id: Mapped[UUID] = mapped_column(ForeignKey("deal_workflows.id", ondelete="CASCADE"), nullable=False, index=True)
    from_stage: Mapped[str] = mapped_column(String(50), nullable=False)
    to_stage: Mapped[str] = mapped_column(String(50), nullable=False)
    transitioned_by: Mapped[UUID] = mapped_column(ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    conditions_met: Mapped[bool] = mapped_column(default=True, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    workflow: Mapped["DealWorkflow"] = relationship("DealWorkflow", back_populates="transitions")  # noqa: F821