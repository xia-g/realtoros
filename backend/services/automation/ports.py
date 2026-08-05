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
# Organization membership (ADR-054 §9.1 — cross-branch contract, 740335c)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MemberRef:
    """Reference to an organization member (ADR-054 §9.1)."""

    user_id: UUID
    role_key: str
    status: str = "active"


@dataclass(frozen=True, slots=True)
class Membership:
    """Full membership record (ADR-054 §9.1)."""

    organization_id: UUID
    user_id: UUID
    role_key: str
    status: str = "active"
    version: int = 1


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """Result of ``validate_member`` (ADR-054 §9.1)."""

    is_member: bool
    is_active: bool
    role_ok: bool
    reasons: tuple[str, ...] = ()


@runtime_checkable
class OrganizationMembershipReader(Protocol):
    """Read-only membership port (ADR-054 §9.1).

    Org-scoped by construction — results are ALWAYS filtered by the org_id
    argument; cross-org queries are impossible by design. No cache in v1.
    Called inside the assignment transaction (same session, read-your-writes).

    G0-B: when the membership capability is not live, every method raises
    ``MembershipCapabilityUnavailable`` — the caller (AssignmentService) falls
    back to deal-scoped resolution + audit + metric ``automation_assignment_fallback``.
    """

    async def is_active_member(self, organization_id: UUID, user_id: UUID) -> bool:
        """True if user is an active member of org."""
        ...

    async def get_membership(
        self, organization_id: UUID, user_id: UUID
    ) -> Membership | None:
        """Full membership for (org, user), or None."""
        ...

    async def list_active_members(
        self,
        organization_id: UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[MemberRef]:
        """Active members of org (B4 pagination, sorted by joined_at, id)."""
        ...

    async def list_members_by_role(
        self,
        organization_id: UUID,
        role_key: str,
        *,
        statuses: tuple[str, ...] = ("active",),
    ) -> list[MemberRef]:
        """Members of org with the given role key."""
        ...

    async def validate_member(
        self,
        organization_id: UUID,
        user_id: UUID,
        role_keys: set[str] | None = None,
    ) -> ValidationResult:
        """Membership + activity + role validation for (org, user)."""
        ...


# ---------------------------------------------------------------------------
# Assignment (plan §2, variant C v1)
# ---------------------------------------------------------------------------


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


@runtime_checkable
class RolePoolResolver(Protocol):
    """Org-scoped role pool (ADR-054 §9.2, plan §2)."""

    async def resolve_candidates(
        self,
        organization_id: UUID,
        role_key: str,
        *,
        exclude_user_ids: set[UUID] | None = None,
    ) -> list[MemberRef]:
        """Active members of org with role; empty list → caller falls back to system."""
        ...

    async def validate_role_eligibility(
        self,
        organization_id: UUID,
        user_id: UUID,
        role_key: str,
    ) -> bool:
        """True if user is an active org member with the role (explicit assignee check)."""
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
    """

    user_id: UUID
    notification_type: str
    title: str
    body: str | None = None
    payload: dict | None = None
    organization_id: UUID | None = None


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
