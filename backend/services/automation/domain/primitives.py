"""Domain primitives for Automation — value objects + validation.

Stdlib-only. Enforces freeze invariants:
- I18: UTC-only — no naive datetimes in automation code (test guard + validation).
- I4: correlation/causation identity for the event causation chain.
- ID1/I22: deterministic idempotency keys.
- Organization identity snapshot (I17): org-scoped aggregates carry a snapshot of
  deals.organization_id, never a join.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from enum import StrEnum
from uuid import UUID


# ---------------------------------------------------------------------------
# UTC validation (I18)
# ---------------------------------------------------------------------------


class UtcValidationError(ValueError):
    """Raised when a naive datetime (or non-UTC aware) is passed to an automation value."""


def require_utc_aware(value: datetime, *, what: str = "datetime") -> datetime:
    """I18 guard: reject naive datetimes; normalize aware datetimes to UTC.

    Raises:
        UtcValidationError: if ``value`` is naive (tzinfo is None).
        ValueError: if ``value`` carries a fixed non-UTC offset.
    """
    if value.tzinfo is None:
        raise UtcValidationError(f"{what} must be timezone-aware UTC (I18): got naive {value!r}")
    if value.utcoffset() is None:
        raise UtcValidationError(f"{what} must be timezone-aware UTC (I18): got {value!r}")
    # Normalize any aware datetime to UTC (T4: DST does not exist — UTC only).
    return value.astimezone(timezone.utc)


def utc_now() -> datetime:
    """Current time as timezone-aware UTC (T5: Clock source for app comparisons)."""
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Organization identity (I17/O1)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OrganizationId:
    """Snapshot organization identity for automation aggregates (I17/O1).

    Value handling: accepts UUID or its canonical string form; always renders as
    lowercase canonical UUID string. Immutable.
    """

    value: UUID

    def __init__(self, value: UUID | str) -> None:
        if isinstance(value, str):
            value = UUID(value)
        if not isinstance(value, UUID):
            raise TypeError(f"OrganizationId expects UUID or str, got {type(value).__name__}")
        object.__setattr__(self, "value", value)

    def __str__(self) -> str:
        return str(self.value)


# ---------------------------------------------------------------------------
# Idempotency keys (ID1/I22)
# ---------------------------------------------------------------------------

#: Maximum length for a persisted job_key (VARCHAR column, freeze §4 job_key).
JOB_KEY_MAX_LENGTH: int = 255

#: Allowed charset for job_key segments: alnum, digits, ``_``, ``-``.
#: Task types are UPPERCASE (REVIEW, ESCALATION, COMPLIANCE_REVIEW); stage keys
#: may contain hyphens — both are valid segments (plan §8 examples).
_JOB_KEY_SEGMENT_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_-]+$")


def _valid_segment(segment: str) -> bool:
    return bool(_JOB_KEY_SEGMENT_RE.fullmatch(segment))


class IdempotencyKey:
    """Deterministic, validated idempotency key (freeze ID1 / plan §8).

    Frozen key formats (v1):
    - task:        ``task:{task_type}:{deal_id}:{stage}:{trigger_event_id}``
    - reminder:    ``reminder:{reminder_type}:{deal_id}:{stage_key}:{trigger_event_id}``
    - escalation:  ``escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}``
    - sla breach:  ``sla:breach:{sla_id}``
    - schedule:    ``schedule:{schedule_id}:{scheduled_for}``
    - command:     ``command:{org_id}:{request_id}``
    - reminder send: ``reminder:send:{reminder_id}``

    Validation: non-empty, ≤ JOB_KEY_MAX_LENGTH, segments restricted to
    ``[a-z0-9_-]`` (UUIDs/ids are lowercased; user-supplied task_type/stage must
    not contain spaces/colons).
    """

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not isinstance(value, str) or not value:
            raise ValueError("IdempotencyKey must be a non-empty string")
        if len(value) > JOB_KEY_MAX_LENGTH:
            raise ValueError(
                f"IdempotencyKey exceeds {JOB_KEY_MAX_LENGTH} chars: {len(value)}"
            )
        self._value = value

    @property
    def value(self) -> str:
        return self._value

    def __str__(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return f"IdempotencyKey({self._value!r})"

    def __eq__(self, other: object) -> bool:
        if isinstance(other, IdempotencyKey):
            return self._value == other._value
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self._value)

    @classmethod
    def task(
        cls,
        task_type: str,
        deal_id: UUID,
        stage: str,
        trigger_event_id: UUID,
    ) -> "IdempotencyKey":
        if not _valid_segment(task_type) or not _valid_segment(stage):
            raise ValueError(f"Invalid task_type/stage segment: {task_type!r}/{stage!r}")
        return cls(
            f"task:{task_type}:{str(deal_id)}:{stage}:{str(trigger_event_id)}"
        )

    @classmethod
    def reminder(
        cls,
        reminder_type: str,
        deal_id: UUID,
        stage_key: str,
        trigger_event_id: UUID,
    ) -> "IdempotencyKey":
        if not _valid_segment(reminder_type) or not _valid_segment(stage_key):
            raise ValueError(
                f"Invalid reminder_type/stage_key segment: {reminder_type!r}/{stage_key!r}"
            )
        return cls(
            f"reminder:{reminder_type}:{str(deal_id)}:{stage_key}:{str(trigger_event_id)}"
        )

    @classmethod
    def escalation(
        cls,
        deal_id: UUID,
        stage_key: str,
        level: int,
        trigger_event_id: UUID,
    ) -> "IdempotencyKey":
        if not _valid_segment(stage_key):
            raise ValueError(f"Invalid stage_key segment: {stage_key!r}")
        return cls(
            f"escalation:{str(deal_id)}:{stage_key}:{level}:{str(trigger_event_id)}"
        )

    @classmethod
    def sla_breach(cls, sla_id: UUID) -> "IdempotencyKey":
        return cls(f"sla:breach:{str(sla_id)}")

    @classmethod
    def sla_breach_occurrence(
        cls, deal_id: UUID, sla_type: str, deadline: date
    ) -> "IdempotencyKey":
        """Scan-originated SLA breach occurrence key (P6a, deadline-inclusive).

        ``sla:breach:{deal_id}:{sla_type}:{deadline}`` — extends the frozen
        ``sla:breach:`` prefix (``IdempotencyKey.sla_breach``) with the
        occurrence identity. The deadline is part of the key so a CHANGED
        deadline is a NEW semantic occurrence (never deduplicated against the
        old one); ``sla_id`` alone cannot express that (task P6a §5). The
        frozen ``sla:breach:{sla_id}`` key stays as the consumer-level key
        (s8-consumer-audit.md §6).
        """
        if not _valid_segment(sla_type):
            raise ValueError(f"Invalid sla_type segment: {sla_type!r}")
        if not isinstance(deadline, date) or isinstance(deadline, datetime):
            raise TypeError(
                f"sla_breach_occurrence deadline must be a datetime.date, got {type(deadline).__name__}"
            )
        return cls(
            f"sla:breach:{str(deal_id)}:{sla_type}:{deadline.isoformat()}"
        )

    @classmethod
    def schedule(cls, schedule_id: UUID, scheduled_for: datetime) -> "IdempotencyKey":
        scheduled_for = require_utc_aware(scheduled_for, what="scheduled_for")
        return cls(f"schedule:{str(schedule_id)}:{scheduled_for.isoformat()}")

    @classmethod
    def command(cls, org_id: UUID, request_id: str) -> "IdempotencyKey":
        if not _valid_segment(request_id):
            raise ValueError(f"Invalid request_id segment: {request_id!r}")
        return cls(f"command:{str(org_id)}:{request_id}")

    @classmethod
    def reminder_send(cls, reminder_id: UUID) -> "IdempotencyKey":
        return cls(f"reminder:send:{str(reminder_id)}")


# ---------------------------------------------------------------------------
# Traceability identity (I4)
# ---------------------------------------------------------------------------


class ActorType(StrEnum):
    """Actor kind for automation actions (ADR-054 §2.9 system-actor policy)."""

    USER = "user"
    SYSTEM = "system"


@dataclass(frozen=True, slots=True)
class SourceIdentity:
    """Actor identity for an automation action.

    ADR-054 §2.9 system-actor policy: system actions carry ``actor_type=SYSTEM``
    + ``source="system"`` (NOT the SYSTEM_USER_ID user row) — no fake membership.
    SYSTEM_USER_ID (config) is only a fallback *recipient* for notifications,
    never an actor identity. USER actors carry their users.id.
    """

    actor_type: ActorType
    actor_id: UUID | None = None
    source: str = "system"

    @classmethod
    def system(cls) -> "SourceIdentity":
        """System actor — never mapped to a user row (ADR-054 §2.9)."""
        return cls(actor_type=ActorType.SYSTEM, actor_id=None, source="system")

    @classmethod
    def user(cls, actor_id: UUID, source: str = "api") -> "SourceIdentity":
        """Human actor identified by users.id."""
        return cls(actor_type=ActorType.USER, actor_id=actor_id, source=source)


@dataclass(frozen=True, slots=True)
class CorrelationId:
    """Correlation id — spans the whole trigger→action→effect chain (I4).

    Frozen on the inbound trigger event; propagated to every outbound event.
    """

    value: UUID

    def __init__(self, value: UUID | str) -> None:
        if isinstance(value, str):
            value = UUID(value)
        if not isinstance(value, UUID):
            raise TypeError(f"CorrelationId expects UUID or str, got {type(value).__name__}")
        object.__setattr__(self, "value", value)

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True, slots=True)
class CausationId:
    """Causation id — the immediate cause of this action (I4).

    For consumer-triggered jobs this is the inbound ``trigger_event_id``.
    """

    value: UUID

    def __init__(self, value: UUID | str) -> None:
        if isinstance(value, str):
            value = UUID(value)
        if not isinstance(value, UUID):
            raise TypeError(f"CausationId expects UUID or str, got {type(value).__name__}")
        object.__setattr__(self, "value", value)

    def __str__(self) -> str:
        return str(self.value)


# ---------------------------------------------------------------------------
# Version (optimistic concurrency)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Version:
    """Optimistic-concurrency version for aggregates that use one.

    Automation aggregates use CAS (``UPDATE … WHERE status = :prev``, I23) in v1
    and do NOT require a version column (freeze §4.1); this primitive exists for
    the membership/foreign side and future needs. Starts at 1.
    """

    value: int

    def __init__(self, value: int = 1) -> None:
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise ValueError(f"Version must be a positive int, got {value!r}")
        object.__setattr__(self, "value", value)

    def next(self) -> "Version":
        return Version(self.value + 1)

    def __str__(self) -> str:
        return str(self.value)
