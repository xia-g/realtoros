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
    """Idempotent execution attempt (freeze §4.4, plan §4.1).

    Lifecycle (S6 part 1, migration 055): PENDING (created, awaiting due time)
    → CLAIMED (lease held by a worker) → RUNNING (handler executing) →
    SUCCEEDED / RETRYABLE_FAILED (backoff scheduled) / PERMANENTLY_FAILED
    (poison, max attempts) / ABANDONED (expired claim, recovery) /
    DEAD_LETTERED (moved to DLQ). CAS transitions in the same tx as the side
    effect (I22/ID2/ID3, plan §7.2 — no lost-ack window).
    """

    __tablename__ = "automation_job_executions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'CLAIMED', 'RUNNING', 'SUCCEEDED', "
            "'RETRYABLE_FAILED', 'PERMANENTLY_FAILED', 'ABANDONED', 'DEAD_LETTERED')",
            name="ck_automation_job_executions_status",
        ),
        CheckConstraint("attempt >= 1", name="ck_automation_job_executions_attempt"),
        UniqueConstraint(
            "job_key", "attempt", name="uq_automation_job_executions_job_key_attempt"
        ),
        # uuid4 claim tokens are statistically unique; NULLs never conflict.
        UniqueConstraint(
            "claim_token", name="uq_automation_job_executions_claim_token"
        ),
        Index("ix_automation_job_executions_job_key_attempt", "job_key", desc("attempt")),
        Index(
            "ix_automation_job_executions_claimable_due",
            "next_attempt_at",
            postgresql_where=text("status IN ('PENDING', 'RETRYABLE_FAILED')"),
        ),
        Index(
            "ix_automation_job_executions_claim_expires_at",
            "claim_expires_at",
            postgresql_where=text("status IN ('CLAIMED', 'RUNNING')"),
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
    # Work identity (S6 descriptor): the aggregate the work refers to (reminder_id,
    # escalation_id, …). job_key is the idempotency key, NOT the work reference.
    work_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="PENDING")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Backoff scheduling (R1: 1 min → 5 min → 15 min); eligible scan uses this.
    # Roles: scheduled_for (initial due) and retry_at (after a retryable failure).
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Durable row-claim lease (plan §7.2): 'worker:<host>:<pid>' (uuid4 for rolling deploys).
    claimed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Statistically-unique claim token (uuid4) minted by the claiming protocol (055).
    claim_token: Mapped[str | None] = mapped_column(String(36), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
