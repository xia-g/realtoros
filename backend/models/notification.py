from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.models.base import UUIDMixin


class Notification(UUIDMixin, Base):
    __tablename__ = "notifications"
    __table_args__ = (
        # S7 N4 (migration 056): final dedup backstop — a repeated command cannot
        # create a duplicate request row. Partial: legacy rows (NULL) untouched.
        Index(
            "uq_notifications_dedup_key",
            "dedup_key",
            unique=True,
            postgresql_where=text("dedup_key IS NOT NULL"),
        ),
        # S7 (056): org-scoped delivery scan (org → status order).
        Index("ix_notifications_organization_status", "organization_id", "status"),
    )

    # Additive nullable org column (B5 M7/N2, migration 052): old rows stay NULL;
    # backfill from payload JSONB is optional (data-quality step, not required).
    organization_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("compliance.organization_profiles.organization_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # S7 (056): nullable — escalation without a resolved recipient persists with
    # user_id NULL (N3); legacy writers always pass a user_id (unaffected).
    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    notification_type: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True, default=None)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    # ── S7 notification-request fields (migration 056, all additive nullable) ──
    # Stable dedup key (N4): reminder:send:{reminder_id} / escalation job_key; a
    # repeated command returns the existing row (partial UNIQUE backstop 056).
    # The production gateway stores the key org-namespaced (org-local scope).
    dedup_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Provenance — the automation aggregate that produced the request.
    source_aggregate_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    source_aggregate_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    # Source refs — deliberately NO FKs (soft-delete targets, W1 reserved).
    deal_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    task_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    workflow_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)  # reserved (W1)
    # Delivery-template selection hint (no registry in v1 — deferred).
    template_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # I4 traceability (correlation spans trigger→action→effect).
    causation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # I18: timezone-aware UTC moment the request was created by the caller.
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
