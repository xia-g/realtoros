"""Automation integration ports — Protocols + frozen DTOs (stdlib-only, plan §2).

Domain/application code depends on these ports, NEVER on foreign repositories:
- OrganizationMembershipReader — ADR-054 §9.1 contract (cross-branch dependency
  `740335c`; Automation does NOT import membership persistence, only this port).
- AssignmentCandidateProvider — plan §2 variant C (deal-scoped v1 provider).
- RolePoolResolver — ADR-054 §9.2.
- WorkflowGateway — only the read-only queries/commands allowed by freeze
  (W2 ADVANCE_READY hint, W4 required_roles); NO workflow writes (I24).
- NotificationGateway — command (notification-request row, N1), NOT delivery.
- SLADeadlineReader — read-only deal_slas.due_date access via SLAService public
  read contract (I24).
- AuditWriter — audit sink (plan §11.2: structlog event + metric; no table).
- Clock — timezone-aware UTC (I18/T5).

G0-B contract: every membership-dependent operation returns/raises an explicit
``MembershipCapabilityUnavailable`` result when the capability is not live —
membership is NEVER inferred (task S1.0 requirement).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Protocol, runtime_checkable
from uuid import UUID

from backend.services.automation.domain.enums import AssignmentSource, TaskPriority
from backend.services.automation.domain.primitives import require_utc_aware

# ---------------------------------------------------------------------------
# Clock (I18/T5)
# ---------------------------------------------------------------------------


@runtime_checkable
class Clock(Protocol):
    """Time source — MUST return timezone-aware UTC (I18, T5)."""

    def now(self) -> datetime:
        """Current UTC time."""
        ...


class UTCClock:
    """Production clock: ``datetime.now(timezone.utc)``."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Organization membership (ADR-054 §9.1/§9.2 — canonical OM ports)
#
# Single source of truth: the Organization Domain owns these contracts
# (backend/services/organization/ports.py, freeze I27). Automation consumes the
# interface ONLY — never membership persistence. Signatures are the frozen B5 S1
# contract (role_key naming); changing them requires an ADR (freeze §16).
# ---------------------------------------------------------------------------

from backend.services.organization.ports import (
    MemberRef,
    Membership,
    OrganizationMembershipReader,
    RolePoolResolver,
    ValidationResult,
)


# ---------------------------------------------------------------------------
# Assignment (plan §2, variant C v1)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DealRef:
    """Read-only deal snapshot for assignment resolution (plan §2 variant C).

    ``organization_id`` is the deal's organization as stamped by
    ``app.organizations.organization_id`` (resolved through the deal's
    ``tenant_id``; canonical ``app.deals`` has no ``organization_id`` column).
    It is NULL only when the tenant has no active organization yet.
    ``created_by`` mirrors ``deals.created_by`` (nullable in the canonical
    schema). The provider VALIDATES the org snapshot against the context org —
    a tenant id is never substituted for an organization id, and org is never
    inferred through nullable joins without validation (I17).
    """

    deal_id: UUID
    organization_id: UUID | None
    created_by: UUID | None


@runtime_checkable
class DealGateway(Protocol):
    """Read-only deal access for assignment (I24 — sanctioned read path).

    Returns the deal's org snapshot + creator. ``None`` = unknown deal id
    (no existence hint beyond the caller's own id — I28 semantics). The caller
    (AssignmentCandidateProvider) compares the snapshot org with the context
    org; a mismatch raises ``SourceOrganizationMismatch``, an org-less deal
    raises ``SourceOrganizationMissing`` — never silent inference.
    """

    async def get_deal(self, deal_id: UUID) -> DealRef | None:
        """Return the deal snapshot, or None for an unknown deal id."""
        ...


@dataclass(frozen=True, slots=True)
class TaskAssignmentContext:
    """Input for assignment resolution (plan §2)."""

    task_type: str
    deal_id: UUID
    organization_id: UUID
    stage_key: str | None = None
    priority: TaskPriority = TaskPriority.NORMAL
    required_role: str | None = None
    explicit_assignee_id: UUID | None = None
    trigger_event_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class AssignmentDecision:
    """Assignment outcome with provenance (plan §2)."""

    assignee_user_id: UUID | None
    source: AssignmentSource
    reassigned_from: UUID | None = None
    reason: str | None = None


@runtime_checkable
class AssignmentCandidateProvider(Protocol):
    """Resolves the assignee for a task (read-only, inside assignment tx).

    v1 default: DealScopedAssignmentProvider (deals.created_by NOT NULL, E9);
    after ADR-054 (G6): OrganizationMembershipProvider — swapped without caller
    changes. Empty candidates → role-pool fallback → system user + audit.
    """

    async def resolve(self, context: TaskAssignmentContext) -> AssignmentDecision:
        """Return the assignment decision for the task context."""
        ...


#: Reserved v2 spec (plan §2): least-loaded assignment is deferred — interface
#: intentionally NOT implemented in v1. v2 will add UserAvailabilityReader with
#: `open_tasks_count(organization_id, role_key, from_ts, to_ts) -> dict[UUID, int]`.


# ---------------------------------------------------------------------------
# Workflow gateway (freeze W2/W4/I24 — read-only, no writes)
# ---------------------------------------------------------------------------


@runtime_checkable
class WorkflowGateway(Protocol):
    """Read-only queries into Workflow Engine territory (I24).

    Only the queries explicitly allowed by the freeze:
    - W2: ADVANCE_READY hint — completeness of required checkpoints via the
      CheckpointService public read contract (progress is NEVER computed here).
    - W4: required_roles from playbook_definitions (R/O) — for assignment only.
    No commands: Automation never writes deal/workflow/sla/checkpoint tables (W1).
    """

    async def is_stage_complete(self, deal_id: UUID, stage_key: str) -> bool:
        """W2 read-only hint: are all required checkpoints for the stage complete?"""
        ...

    async def required_roles(self, stage_key: str) -> tuple[str, ...]:
        """W4 read-only: required roles for the stage (assignment only)."""
        ...


# ---------------------------------------------------------------------------
# Notification gateway (N1 — command, NOT delivery)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NotificationRequest:
    """Notification-request row to create (N1/N2).

    Automation creates the row in the SAME transaction as its action; delivery
    channels (email/push/webhook) are a contract OUTSIDE Automation (B5.6+).

    Stable boundary DTO (plan §14, N1–N4) — the S3 ReminderService builds it
    with full provenance:

    - ``organization_id`` — org is ALWAYS present for automation-originated
      requests (I5/I17); no org-less automation notification.
    - ``user_id`` — the RESOLVED recipient at creation time (N3: resolution
      happens in S2/at scheduling, never at delivery; role-pool is only an
      intermediate step and is never stored as the final recipient). There is
      NO hardcoded recipient here — the caller passes the resolved user or
      None when no recipient exists (no system-user inference in S3).
    - ``source_aggregate_type`` / ``source_aggregate_id`` — the automation
      aggregate that produced the request (e.g. ``reminder`` + reminder id).
    - ``deal_id`` / ``task_id`` / ``workflow_id`` — source references;
      ``workflow_id`` is reserved (freeze W1: automation has no workflow
      linkage in v1 — always None).
    - ``template_key`` — delivery-template selection hint.
    - ``dedup_key`` — stable dedup key (N4): ``reminder:send:{reminder_id}``
      etc.; a repeated command does NOT create a duplicate request.
    - ``causation_id`` / ``correlation_id`` — I4 traceability (correlation
      spans the trigger→action→effect chain).
    - ``requested_at`` — timezone-aware UTC (I18).

    Additive evolution only (B5 S3): existing fields unchanged; new fields are
    optional and keyword-constructed.
    """

    notification_type: str
    organization_id: UUID | None = None
    user_id: UUID | None = None
    title: str | None = None
    body: str | None = None
    payload: dict | None = None
    source_aggregate_type: str | None = None
    source_aggregate_id: UUID | None = None
    deal_id: UUID | None = None
    task_id: UUID | None = None
    workflow_id: UUID | None = None
    template_key: str | None = None
    dedup_key: str | None = None
    causation_id: str | None = None
    correlation_id: str | None = None
    requested_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.requested_at is not None:
            object.__setattr__(
                self, "requested_at", require_utc_aware(self.requested_at, what="requested_at")
            )


@runtime_checkable
class NotificationGateway(Protocol):
    """Command-only notification port (N1).

    Creates a notification request row; returns the new notification id.
    Does NOT deliver, does NOT own channels, does NOT read delivery status
    (feedback read-back stays on the existing notifications API, E11).
    """

    async def create_request(self, request: NotificationRequest) -> UUID:
        """Persist a notification request row (same tx as the caller's action)."""
        ...


@runtime_checkable
class NotificationRequestReader(Protocol):
    """Read-only notification-request observability reads (S7c, org-less, I28).

    The write path stays on ``NotificationGateway`` (command-only,
    ``create_request``). This reader exists for the health snapshot ONLY
    (plan §17.3 extension): org-less aggregates — counts and the oldest
    pending timestamp, NEVER rows and NEVER org-scoped reads, so no tenant
    data leaves the repository (I28). The future delivery worker's scan
    (org-scoped, status-filtered) is the delivery contract (B5.6+, D3) and
    is deliberately NOT part of this port — Automation does not own delivery.
    """

    async def count_pending(self) -> int:
        """Org-less count of requests awaiting delivery (status ``pending``)."""
        ...

    async def oldest_pending_requested_at(self) -> datetime | None:
        """Org-less oldest pending request ``requested_at`` (None when empty).

        Automation-originated rows carry ``requested_at`` (I18, migration
        056); legacy rows have NULL and are invisible to the age gauge.
        """
        ...


# ---------------------------------------------------------------------------
# SLA deadline read (I24/I19)
# ---------------------------------------------------------------------------


@runtime_checkable
class SLADeadlineReader(Protocol):
    """Read-only access to the canonical SLA deadline source (I19/I24).

    Reads ``deal_slas.due_date`` (DATE, owned by SLAService) through the public
    read contract. Automation never writes deal_slas (W1).
    """

    async def get_due_date(self, deal_id: UUID) -> date | None:
        """Return the active SLA due_date (DATE) for the deal, or None."""
        ...


# ---------------------------------------------------------------------------
# Audit writer (plan §11.2)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """Audit record emitted by automation actions (no dedicated table).

    Plan §11.2: audit = structlog event + metric (e.g. ``automation_skip_no_org``,
    ``automation_assignment_fallback``, ``role_pool_unscoped``).
    """

    event_name: str
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    deal_id: UUID | None = None
    organization_id: UUID | None = None
    trigger_event_id: UUID | None = None
    details: dict | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "occurred_at", require_utc_aware(self.occurred_at, what="occurred_at"))


@runtime_checkable
class AuditWriter(Protocol):
    """Audit sink — write a structured audit entry."""

    async def write(self, entry: AuditEntry) -> None:
        """Emit an audit entry (structlog + metric)."""
        ...
