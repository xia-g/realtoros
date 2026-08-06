"""Lifecycle state enums for Automation aggregates.

Values match the frozen DDL (VARCHAR + CHECK, freeze §4) and the implementation
state machines (plan §5.1–§5.6). Stored as plain strings — these enums are the
application-level contract.

Lifecycle state sets:
- task             — automation_tasks.status (freeze §4.1, plan §5.1)
- assignment       — embedded assignment state (freeze §4.1 assigned_*, plan §5.2)
- reminder         — automation_reminders.status (freeze §4.2, plan §5.3)
- escalation       — automation_escalations.status (freeze §4.3, plan §5.4)
- schedule         — automation_schedules (freeze §4.6, plan §5.5)
- execution_attempt — automation_job_executions.status (freeze §4.4, plan §5.6)
- dead_letter      — automation_dead_letters.status (freeze §4.5)
"""

from __future__ import annotations

from enum import StrEnum


class TaskStatus(StrEnum):
    """automation_tasks.status (freeze §4.1, plan §5.1)."""

    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


#: Terminal task states (freeze §4.1): COMPLETED / FAILED / EXPIRED / CANCELLED
TASK_TERMINAL_STATES: frozenset[TaskStatus] = frozenset(
    {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.EXPIRED, TaskStatus.CANCELLED}
)


class AssignmentSource(StrEnum):
    """Origin of an assignment decision (plan §2 AssignmentDecision.source)."""

    MEMBERSHIP = "MEMBERSHIP"
    DEAL_SCOPED = "DEAL_SCOPED"
    ROLE_POOL = "ROLE_POOL"
    EXPLICIT = "EXPLICIT"
    SYSTEM = "SYSTEM"


class AssignmentState(StrEnum):
    """Embedded assignment state on automation_tasks (plan §5.2)."""

    UNASSIGNED = "UNASSIGNED"
    ASSIGNED = "ASSIGNED"
    REASSIGNED = "REASSIGNED"


class AssignmentStrategy(StrEnum):
    """``automation.assignment-strategy`` flag values (plan §15).

    - ``DEAL_SCOPED`` (default, safe): approved restricted fallback —
      explicit assignee → deal creator (``deals.created_by`` + active
      membership validation) → role-pool first candidate → leave unassigned
      with a stable reason. Capability-absent membership (G0-B) is tolerated.
    - ``MEMBERSHIP``: full membership-backed chain via the OM reader
      (G6-gated) — the provider's complete chain (explicit → deal → role
      pool → system decision); the SYSTEM fallback is never an assignee
      (I28/ADR-054 §2.9) and maps to a stable unassigned outcome.

    Env flag: ``AUTOMATION_ASSIGNMENT_STRATEGY`` (config.py). Rollback =
    revert the env value to ``deal_scoped`` — no schema changes.
    """

    DEAL_SCOPED = "deal_scoped"
    MEMBERSHIP = "membership"


class ReminderStatus(StrEnum):
    """automation_reminders.status (freeze §4.2, plan §5.3)."""

    PENDING = "PENDING"
    SENT = "SENT"
    CANCELLED = "CANCELLED"


#: Terminal reminder states: SENT / CANCELLED
REMINDER_TERMINAL_STATES: frozenset[ReminderStatus] = frozenset(
    {ReminderStatus.SENT, ReminderStatus.CANCELLED}
)


class EscalationStatus(StrEnum):
    """automation_escalations.status (freeze §4.3, plan §5.4)."""

    TRIGGERED = "TRIGGERED"
    RESOLVED = "RESOLVED"
    DISMISSED = "DISMISSED"


#: Terminal escalation states: RESOLVED / DISMISSED
ESCALATION_TERMINAL_STATES: frozenset[EscalationStatus] = frozenset(
    {EscalationStatus.RESOLVED, EscalationStatus.DISMISSED}
)


class ScheduleType(StrEnum):
    """automation_schedules.schedule_type (freeze §4.6)."""

    CRON = "CRON"
    INTERVAL = "INTERVAL"
    ONCE = "ONCE"


class ScheduleStatus(StrEnum):
    """automation_schedules lifecycle (plan §5.5)."""

    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    INACTIVE = "INACTIVE"


class ExecutionAttemptStatus(StrEnum):
    """automation_job_executions.status (freeze §4.4, plan §5.6)."""

    RETRYING = "RETRYING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"


#: Terminal execution states: SUCCESS / FAILED
EXECUTION_TERMINAL_STATES: frozenset[ExecutionAttemptStatus] = frozenset(
    {ExecutionAttemptStatus.SUCCESS, ExecutionAttemptStatus.FAILED}
)


class DeadLetterStatus(StrEnum):
    """automation_dead_letters.status (freeze §4.5)."""

    PENDING_REVIEW = "PENDING_REVIEW"
    RESOLVED = "RESOLVED"
    IGNORED = "IGNORED"


#: Terminal dead-letter states: RESOLVED / IGNORED
DEAD_LETTER_TERMINAL_STATES: frozenset[DeadLetterStatus] = frozenset(
    {DeadLetterStatus.RESOLVED, DeadLetterStatus.IGNORED}
)


class TaskPriority(StrEnum):
    """Task priority levels (freeze §5.1 inbound table: NORMAL/HIGH/MEDIUM)."""

    LOW = "LOW"
    NORMAL = "NORMAL"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
