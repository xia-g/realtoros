"""NotificationDeliveryAttempt — ``notification_delivery_attempts``
(B5 ND2, migration 057, architecture decision B).

One row per delivery attempt of a ``notifications`` request (nd1-delivery-
audit.md §3/§4): the parent stays the durable request + minimal delivery
status; the high-churn claim/attempt state lives HERE so parent rows are
not bloated by provider metadata and write contention never competes with
legacy writers / E11 read-back.

Write ownership: the Notification delivery runtime (ND2+ Notification-
DeliveryService / repository) — NOT automation aggregate code (N1), NOT
legacy writers. The gateway (N1 writer) creates only the parent request.

Claiming protocol (mirror of 055 ``automation_job_executions``):
- ``claim_token`` uuid4 + partial UNIQUE (NULLs never conflict) — the lease
  proof a worker must present on every acknowledge CAS.
- ``claimed_by`` / ``claimed_at`` / ``claim_expires_at`` — durable lease;
  recovery re-claims expired leases (status CLAIMED/SENDING, lease <= now).
- ``UNIQUE(notification_id, attempt_number)`` — the idempotent-claim
  backstop (a concurrent worker computing the same attempt_number loses
  the INSERT, mirror UNIQUE(job_key, attempt) ID2).

Lifecycle: CLAIMED (claim) → SENDING (provider call started, ND3) →
SENT / DELIVERED / RETRYABLE_FAILED / PERMANENTLY_FAILED (ack), CANCELLED.
Attempt-level statuses are UPPERCASE; the parent's delivery statuses are
lowercase legacy-compatible values (``pending``/``sent``/``delivered``/
``retryable_failed``/``permanently_failed``/``cancelled``).

organization_id is a NULLABLE snapshot mirror of the parent (org-scoped
scans, I28); legacy non-org rows are never claimed by the worker.
TIMESTAMPTZ everywhere (I18, UTC).
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.schema import UniqueConstraint

from backend.models.base import Base, UUIDMixin

#: Statuses that hold an ACTIVE claim (recovery scan + ack CAS targets).
ACTIVE_CLAIM_STATUSES: tuple[str, ...] = ("CLAIMED", "SENDING")

#: Canonical attempt statuses (ND1 §4.1 — documented, NO CHECK on purpose).
ATTEMPT_STATUSES: tuple[str, ...] = (
    "CLAIMED",
    "SENDING",
    "SENT",
    "DELIVERED",
    "RETRYABLE_FAILED",
    "PERMANENTLY_FAILED",
    "CANCELLED",
)


class NotificationDeliveryAttempt(UUIDMixin, Base):
    """One delivery attempt of a notification request (ND1 decision B)."""

    __tablename__ = "notification_delivery_attempts"
    __table_args__ = (
        # Idempotent-claim backstop (ND1 §3.3 #3): a concurrent worker that
        # computed the same attempt_number loses the INSERT.
        UniqueConstraint(
            "notification_id",
            "attempt_number",
            name="uq_notification_delivery_attempts_notification_attempt",
        ),
        # uuid4 claim tokens are statistically unique; NULLs never conflict
        # (PG and SQLite both allow multiple NULLs in UNIQUE).
        UniqueConstraint("claim_token", name="uq_notification_delivery_attempts_claim_token"),
        Index("ix_notification_delivery_attempts_notification_id", "notification_id"),
        # Org-scoped scans (I28): org → status order.
        Index("ix_notification_delivery_attempts_org_status", "organization_id", "status"),
        # Recovery scan: expired CLAIMED/SENDING leases (055 mirror).
        Index(
            "ix_notification_delivery_attempts_claim_expires_at",
            "claim_expires_at",
            postgresql_where=text("status IN ('CLAIMED', 'SENDING')"),
        ),
    )

    # FK → parent request; cascade-deletes the attempt ledger with the request.
    notification_id: Mapped[UUID] = mapped_column(
        ForeignKey("notifications.id", ondelete="CASCADE"), nullable=False
    )
    # Org snapshot mirror of the parent (ND1 §4.1) — org-scoped scans (I28);
    # legacy non-org rows are never claimed by the worker.
    organization_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    # 1-based attempt number; UNIQUE(notification_id, attempt_number).
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    # Attempt lifecycle (ND1 §4.1): CLAIMED/SENDING/SENT/DELIVERED/
    # RETRYABLE_FAILED/PERMANENTLY_FAILED/CANCELLED — documented, NO CHECK.
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    # Durable lease (055 pattern): uuid4 token = lease proof for acks.
    claim_token: Mapped[str | None] = mapped_column(String(36), nullable=True)
    claimed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Provider metadata (safe fields only — never raw destinations/bodies).
    provider_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Sanitized failure mirror (ND1 §8.3 vocabulary, sanitize_error_summary).
    failure_classification: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Lifecycle timestamps (I18 UTC).
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # I4 traceability snapshot (copied from the parent at claim time).
    causation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
