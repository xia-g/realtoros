"""Unit tests — SlaDeadline spec (plan §10.2 mandatory set, freeze I19/T3).

The full §10.2 matrix: exclusive next-day UTC boundary, inclusive breach,
leap day, UTC-midnight DATE, naive rejection, DST absence, reminder offset.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from backend.services.automation.domain.primitives import UtcValidationError
from backend.services.automation.sla.deadline import (
    RuntimeSlaDeadlineAdapter,
    SlaDeadline,
)


def _utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


class TestNextDayBoundary:
    def test_next_day_start_utc(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        assert d.next_day_start_utc() == datetime(2026, 8, 6, 0, 0, 0, tzinfo=timezone.utc)

    def test_end_of_day_utc(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        assert d.end_of_day_utc() == datetime(2026, 8, 5, 23, 59, 59, 999999, tzinfo=timezone.utc)

    def test_leap_day(self) -> None:
        d = SlaDeadline(date(2028, 2, 29))
        assert d.next_day_start_utc() == datetime(2028, 3, 1, 0, 0, 0, tzinfo=timezone.utc)

    def test_utc_midnight_date(self) -> None:
        d = SlaDeadline(date(2026, 1, 1))
        assert d.next_day_start_utc() == datetime(2026, 1, 2, 0, 0, 0, tzinfo=timezone.utc)

    def test_month_rollover(self) -> None:
        # 2026-01-31 → 2026-02-01 (month rollover, non-leap).
        assert SlaDeadline(date(2026, 1, 31)).next_day_start_utc() == datetime(
            2026, 2, 1, 0, 0, 0, tzinfo=timezone.utc
        )

    def test_year_rollover(self) -> None:
        # 2026-12-31 → 2027-01-01 (year rollover).
        assert SlaDeadline(date(2026, 12, 31)).next_day_start_utc() == datetime(
            2027, 1, 1, 0, 0, 0, tzinfo=timezone.utc
        )

    def test_date_conversion_deterministic(self) -> None:
        # Pure function of the DATE: same input → identical instants, no clock.
        a = SlaDeadline(date(2026, 8, 7))
        b = SlaDeadline(date(2026, 8, 7))
        assert a.next_day_start_utc() == b.next_day_start_utc()
        assert a.next_day_start_utc() == datetime(2026, 8, 8, 0, 0, 0, tzinfo=timezone.utc)
        # Conversion happens ONLY at the adapter boundary (T2) — the value
        # object never mutates the input date.
        due = date(2026, 8, 7)
        SlaDeadline(due).next_day_start_utc()
        assert due == date(2026, 8, 7)


class TestBreachSemantics:
    def test_not_breached_at_end_of_due_day(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        assert d.is_breached(_utc("2026-08-05T23:59:59.999999Z")) is False

    def test_not_breached_one_second_before_boundary(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        assert d.is_breached(_utc("2026-08-05T23:59:59Z")) is False

    def test_not_breached_one_microsecond_before_boundary(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        boundary = d.next_day_start_utc()
        assert d.is_breached(boundary - timedelta(microseconds=1)) is False

    def test_breached_at_next_day_midnight(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        assert d.is_breached(_utc("2026-08-06T00:00:00.000000Z")) is True

    def test_breached_exactly_at_boundary_inclusive(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        assert d.is_breached(d.next_day_start_utc()) is True

    def test_not_breached_before_due_day(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        assert d.is_breached(_utc("2026-08-04T00:00:00Z")) is False

    def test_deadline_today_not_overdue_until_next_day_utc(self) -> None:
        # Deadline == today: NOT overdue for the whole UTC day; overdue at the
        # next-day 00:00:00Z boundary (I19, task P6a).
        d = SlaDeadline(date(2026, 8, 7))
        assert d.is_breached(_utc("2026-08-07T00:00:00Z")) is False
        assert d.is_breached(_utc("2026-08-07T23:59:59.999999Z")) is False
        assert d.is_breached(_utc("2026-08-08T00:00:00Z")) is True

    def test_org_local_tz_not_applied(self) -> None:
        # T4/plan §10.3: the boundary is a UTC instant. A +03:00 datetime whose
        # LOCAL date is already the next day is still NOT breached until the
        # UTC instant passes the boundary (no org-local "end of day" logic).
        d = SlaDeadline(date(2026, 8, 5))
        local_next_day_evening = datetime(
            2026, 8, 6, 2, 30, 0, tzinfo=timezone(timedelta(hours=3))
        )  # == 2026-08-05T23:30Z → still before 2026-08-06T00:00Z
        assert d.is_breached(local_next_day_evening) is False

    def test_naive_input_rejected(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        with pytest.raises(UtcValidationError):
            d.is_breached(datetime(2026, 8, 6, 0, 0, 0))  # naive

    def test_aware_non_utc_normalized(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        # 2026-08-06 03:00 +03 == 2026-08-06 00:00 UTC → breached
        aware = datetime(2026, 8, 6, 3, 0, 0, tzinfo=timezone(timedelta(hours=3)))
        assert d.is_breached(aware) is True


class TestReminderOffset:
    def test_reminder_offset_24h(self) -> None:
        d = SlaDeadline(date(2026, 8, 10))
        send_at = d.reminder_send_at(timedelta(hours=24))
        assert send_at == datetime(2026, 8, 10, 0, 0, 0, tzinfo=timezone.utc)

    def test_reminder_offset_rejects_non_positive(self) -> None:
        d = SlaDeadline(date(2026, 8, 10))
        with pytest.raises(ValueError):
            d.reminder_send_at(timedelta(0))
        with pytest.raises(ValueError):
            d.reminder_send_at(timedelta(hours=-1))


class TestDstAbsence:
    def test_no_tz_logic_utc_only(self) -> None:
        # T4: DST does not exist — the boundary never shifts by an hour.
        d = SlaDeadline(date(2026, 3, 29))  # EU DST switch date
        assert d.next_day_start_utc() == datetime(2026, 3, 30, 0, 0, 0, tzinfo=timezone.utc)
        assert d.next_day_start_utc().utcoffset() == timedelta(0)


class FixedClock:
    """I18: time source returning a fixed UTC-aware timestamp."""

    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


class TestRuntimeSlaDeadlineAdapter:
    def test_deadline_wraps_date(self) -> None:
        adapter = RuntimeSlaDeadlineAdapter(clock=FixedClock(_utc("2026-08-07T12:00:00Z")))
        d = adapter.deadline(date(2026, 8, 5))
        assert isinstance(d, SlaDeadline)
        assert d.next_day_start_utc() == datetime(2026, 8, 6, 0, 0, 0, tzinfo=timezone.utc)

    def test_now_from_injected_clock(self) -> None:
        now = _utc("2026-08-07T12:00:00Z")
        adapter = RuntimeSlaDeadlineAdapter(clock=FixedClock(now))
        assert adapter.now() == now

    def test_scan_flow_through_adapter(self) -> None:
        # The scan's exact flow: deadline(..).is_breached(adapter.now()).
        adapter = RuntimeSlaDeadlineAdapter(clock=FixedClock(_utc("2026-08-07T23:59:59Z")))
        assert adapter.deadline(date(2026, 8, 7)).is_breached(adapter.now()) is False
        adapter2 = RuntimeSlaDeadlineAdapter(clock=FixedClock(_utc("2026-08-08T00:00:00Z")))
        assert adapter2.deadline(date(2026, 8, 7)).is_breached(adapter2.now()) is True
