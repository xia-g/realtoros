"""AutomationJobExecution — ``automation.automation_job_executions``
(freeze §4.4, plan §4.1/§5.6/§7).

Write ownership: AutomationExecutionService (S6) — idempotent execution
attempts (I22). UNIQUE(job_key, attempt) (ID2); SUCCESS-check before action
(ID3). Row-claim lease fields (claimed_by / claimed_at / claim_expires_at /
next_attempt_at) are the durable claiming protocol (plan §7.2) — claim + execute
+ finalize in ONE transaction (no lost-ack window).

organization_id is NULLABLE (O6): org-scoped when the job is org-scoped (derived
from job_key context), NULL for system jobs. TIMESTAMPTZ everywhere (I18).
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, Text, desc, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.schema import UniqueConstraint

from backend.models.base import Base, TimestampMixin, UUIDMixin


class AutomationJobExecution(UUIDMixin, TimestampMixin, Base):
    """Idempotent execution attempt (freeze §4.4, plan §4.1)."""

    __tablename__ = "automation_job_executions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('RETRYING', 'SUCCESS', 'FAILED')",
            name="ck_automation_job_executions_status",
        ),
        CheckConstraint("attempt >= 1", name="ck_automation_job_executions_attempt"),
        UniqueConstraint(
            "job_key", "attempt", name="uq_automation_job_executions_job_key_attempt"
        ),
        Index("ix_automation_job_executions_job_key_attempt", "job_key", desc("attempt")),
        Index(
            "ix_automation_job_executions_status_failed",
            "status",
            postgresql_where=text("status = 'FAILED'"),
        ),
        Index(
            "ix_automation_job_executions_next_attempt_at_retrying",
            "next_attempt_at",
            postgresql_where=text("status = 'RETRYING'"),
        ),
        Index("ix_automation_job_executions_organization_id", "organization_id"),
        {"schema": "automation"},
    )

    # O6: NULL when the job is system-wide; org-scoped jobs carry the org snapshot.
    organization_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    # Deterministic idempotency key (ID1) — job_key is a reference to the aggregate, NO FK.
    job_key: Mapped[str] = mapped_column(String(512), nullable=False)
    # Attempt number, starts at 1; UNIQUE(job_key, attempt) (ID2).
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    # Job kind for metrics/observability (plan §17.2 automation_jobs_total{job_type}).
    job_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="RETRYING")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Backoff scheduling (R1: 1 min → 5 min → 15 min); eligible scan uses this.
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Durable row-claim lease (plan §7.2): 'worker:<host>:<pid>' (uuid4 for rolling deploys).
    claimed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
