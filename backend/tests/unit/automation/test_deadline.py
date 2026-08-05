"""Unit tests — SlaDeadline spec (plan §10.2 mandatory set, freeze I19/T3).

The full §10.2 matrix: exclusive next-day UTC boundary, inclusive breach,
leap day, UTC-midnight DATE, naive rejection, DST absence, reminder offset.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from backend.services.automation.domain.primitives import UtcValidationError
from backend.services.automation.sla.deadline import SlaDeadline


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


class TestBreachSemantics:
    def test_not_breached_at_end_of_due_day(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        assert d.is_breached(_utc("2026-08-05T23:59:59.999999Z")) is False

    def test_breached_at_next_day_midnight(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        assert d.is_breached(_utc("2026-08-06T00:00:00.000000Z")) is True

    def test_breached_exactly_at_boundary_inclusive(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        assert d.is_breached(d.next_day_start_utc()) is True

    def test_not_breached_before_due_day(self) -> None:
        d = SlaDeadline(date(2026, 8, 5))
        assert d.is_breached(_utc("2026-08-04T00:00:00Z")) is False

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
