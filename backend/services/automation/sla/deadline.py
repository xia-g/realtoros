"""SLA deadline adapter — SlaDeadline value object + adapter Protocol (spec-only).

Freeze I19/T3 + plan §10.1:
- Canonical SLA deadline = ``deal_slas.due_date`` (DATE, owned by SLAService).
- Anchor = **exclusive next-day UTC boundary**:
  ``next_day_start_utc(d) = datetime.combine(d + timedelta(days=1), time.min, tzinfo=utc)``
  — preferred over ``23:59:59.999999`` (no fractional-second ambiguity, matches
  the existing ``due_date < date.today()`` breach semantics).
- Breach: ``now_utc >= next_day_start_utc(due_date)`` (inclusive boundary).
- Warning reminder: ``send_at = next_day_start_utc(due_date) − warning_offset``.
- Naive datetime input → error (I18 test guard).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Protocol

from backend.services.automation.domain.primitives import require_utc_aware
from backend.services.automation.ports import Clock, UTCClock


@dataclass(frozen=True, slots=True)
class SlaDeadline:
    """Execution instants derived from a DATE-granularity SLA deadline (I19).

    All instants are timezone-aware UTC. No org-local tz in v1 (T4).
    """

    due_date: date

    def next_day_start_utc(self) -> datetime:
        """Exclusive boundary: first instant of the day AFTER due_date (00:00:00Z)."""
        return datetime.combine(
            self.due_date + timedelta(days=1),
            time.min,
            tzinfo=timezone.utc,
        )

    def end_of_day_utc(self) -> datetime:
        """I19-compatible 'end of UTC day' = next_day_start − 1 microsecond."""
        return self.next_day_start_utc() - timedelta(microseconds=1)

    def is_breached(self, now: datetime) -> bool:
        """Breach semantics: ``now >= next_day_start_utc`` (inclusive, plan §10.2)."""
        now_utc = require_utc_aware(now, what="now")
        return now_utc >= self.next_day_start_utc()

    def reminder_send_at(self, warning_offset: timedelta) -> datetime:
        """``send_at = next_day_start_utc − warning_offset`` (T3/I19)."""
        if warning_offset.total_seconds() <= 0:
            raise ValueError("warning_offset must be a positive timedelta")
        return self.next_day_start_utc() - warning_offset


class SlaDeadlineAdapter(Protocol):
    """Converts a DATE deadline into execution instants (spec; impl in S6).

    Implementations read ``deal_slas.due_date`` through the SLAService public
    read contract (I24 — Automation never writes deal_slas). ``now()`` is the
    injected Clock (T5) and MUST return timezone-aware UTC.
    """

    def deadline(self, due_date: date) -> SlaDeadline:
        """Wrap a DATE deadline into an execution-instant value object."""
        ...

    def now(self) -> datetime:
        """Current UTC time — timezone-aware (I18)."""
        ...


class RuntimeSlaDeadlineAdapter:
    """Production ``SlaDeadlineAdapter`` — clock-injectable, UTC-only (T4/T5).

    The ONE runtime implementation of the I19 boundary consumed by the SLA
    overdue scan and tests: wraps a DATE deadline into ``SlaDeadline`` and
    sources ``now`` from an injected ``Clock`` (default ``UTCClock``). No
    org-local timezone in v1 — org-local "end of business day" is the future
    org-local path (plan §10.3) and would be computed HERE, never in services.
    """

    def __init__(self, clock: Clock | None = None) -> None:
        self._clock = clock or UTCClock()

    def deadline(self, due_date: date) -> SlaDeadline:
        return SlaDeadline(due_date)

    def now(self) -> datetime:
        return self._clock.now()
