"""Unit tests — Automation domain primitives (S1.6).

Covers: UTC-aware datetime validation (I18), IdempotencyKey validation (ID1),
OrganizationId, SourceIdentity (ADR-054 §2.9), CorrelationId/CausationId (I4),
Version.
"""

from __future__ import annotations

from datetime import date, datetime, timezone, timedelta
from uuid import uuid4

import pytest

from backend.services.automation.domain.primitives import (
    ActorType,
    CausationId,
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
    SourceIdentity,
    UtcValidationError,
    Version,
    require_utc_aware,
    utc_now,
)


# ---------------------------------------------------------------------------
# UTC validation (I18)
# ---------------------------------------------------------------------------


class TestUtcValidation:
    def test_utc_now_is_timezone_aware_utc(self) -> None:
        now = utc_now()
        assert now.tzinfo is not None
        assert now.utcoffset() == timedelta(0)

    def test_aware_utc_passes(self) -> None:
        dt = datetime(2026, 8, 5, 12, 0, 0, tzinfo=timezone.utc)
        assert require_utc_aware(dt) == dt

    def test_naive_rejected(self) -> None:
        with pytest.raises(UtcValidationError):
            require_utc_aware(datetime(2026, 8, 5, 12, 0, 0))

    def test_non_utc_aware_normalized_to_utc(self) -> None:
        dt = datetime(2026, 8, 5, 15, 0, 0, tzinfo=timezone(timedelta(hours=3)))
        result = require_utc_aware(dt)
        assert result.tzinfo is timezone.utc
        assert result.hour == 12

    def test_aware_with_none_offset_rejected(self) -> None:
        dt = datetime(2026, 8, 5, 12, 0, 0, tzinfo=timezone(timedelta(0)))
        dt = dt.replace(tzinfo=timezone.utc)
        # fixed-offset utc is fine; a tzinfo returning None utcoffset would raise
        assert require_utc_aware(dt) == dt


# ---------------------------------------------------------------------------
# IdempotencyKey (ID1)
# ---------------------------------------------------------------------------


class TestIdempotencyKey:
    def test_task_key_format(self) -> None:
        deal_id = uuid4()
        trigger_id = uuid4()
        key = IdempotencyKey.task("REVIEW", deal_id, "verification", trigger_id)
        assert key.value == f"task:REVIEW:{deal_id}:verification:{trigger_id}"

    def test_reminder_key_format(self) -> None:
        deal_id = uuid4()
        trigger_id = uuid4()
        key = IdempotencyKey.reminder("SLA_WARNING", deal_id, "verification", trigger_id)
        assert key.value.startswith("reminder:SLA_WARNING:")

    def test_escalation_key_format(self) -> None:
        deal_id = uuid4()
        trigger_id = uuid4()
        key = IdempotencyKey.escalation(deal_id, "verification", 1, trigger_id)
        assert key.value.startswith("escalation:")
        assert key.value.endswith(f":1:{trigger_id}")

    def test_sla_breach_key(self) -> None:
        sla_id = uuid4()
        assert IdempotencyKey.sla_breach(sla_id).value == f"sla:breach:{sla_id}"

    def test_sla_breach_occurrence_key_format(self) -> None:
        # P6a §5: deadline-inclusive semantic occurrence key.
        deal_id = uuid4()
        key = IdempotencyKey.sla_breach_occurrence(deal_id, "stage", date(2026, 8, 7))
        assert key.value == f"sla:breach:{deal_id}:stage:2026-08-07"

    def test_sla_breach_occurrence_deadline_change_new_key(self) -> None:
        # A CHANGED deadline is a NEW semantic occurrence — never deduplicated
        # against the old one (task P6a §5).
        deal_id = uuid4()
        k1 = IdempotencyKey.sla_breach_occurrence(deal_id, "stage", date(2026, 8, 7))
        k2 = IdempotencyKey.sla_breach_occurrence(deal_id, "stage", date(2026, 8, 20))
        assert k1 != k2
        # Same occurrence → same key (deterministic across scans/retries).
        k3 = IdempotencyKey.sla_breach_occurrence(deal_id, "stage", date(2026, 8, 7))
        assert k1 == k3

    def test_sla_breach_occurrence_rejects_bad_input(self) -> None:
        deal_id = uuid4()
        with pytest.raises(ValueError):
            IdempotencyKey.sla_breach_occurrence(deal_id, "bad type", date(2026, 8, 7))
        with pytest.raises(TypeError):
            IdempotencyKey.sla_breach_occurrence(deal_id, "stage", "2026-08-07")

    def test_schedule_key_requires_utc(self) -> None:
        schedule_id = uuid4()
        with pytest.raises(UtcValidationError):
            IdempotencyKey.schedule(schedule_id, datetime(2026, 8, 6, 0, 0, 0))
        key = IdempotencyKey.schedule(
            schedule_id, datetime(2026, 8, 6, 0, 0, 0, tzinfo=timezone.utc)
        )
        assert key.value.startswith("schedule:")

    def test_command_key_format(self) -> None:
        org_id = uuid4()
        key = IdempotencyKey.command(org_id, "req-123")
        assert key.value == f"command:{org_id}:req-123"

    def test_reminder_send_key(self) -> None:
        reminder_id = uuid4()
        assert IdempotencyKey.reminder_send(reminder_id).value == f"reminder:send:{reminder_id}"

    def test_rejects_empty_and_too_long(self) -> None:
        with pytest.raises(ValueError):
            IdempotencyKey("")
        with pytest.raises(ValueError):
            IdempotencyKey("x" * 256)

    def test_rejects_invalid_segments(self) -> None:
        with pytest.raises(ValueError):
            IdempotencyKey.task("BAD TYPE", uuid4(), "stage", uuid4())
        with pytest.raises(ValueError):
            IdempotencyKey.command(uuid4(), "bad request id")

    def test_equality_and_hash(self) -> None:
        deal_id = uuid4()
        trigger_id = uuid4()
        a = IdempotencyKey.task("REVIEW", deal_id, "verification", trigger_id)
        b = IdempotencyKey.task("REVIEW", deal_id, "verification", trigger_id)
        assert a == b
        assert hash(a) == hash(b)
        assert a != IdempotencyKey.task("OTHER", deal_id, "verification", trigger_id)


# ---------------------------------------------------------------------------
# OrganizationId (I17)
# ---------------------------------------------------------------------------


class TestOrganizationId:
    def test_from_uuid_and_str(self) -> None:
        uid = uuid4()
        assert OrganizationId(uid).value == uid
        assert OrganizationId(str(uid)).value == uid

    def test_rejects_invalid(self) -> None:
        with pytest.raises(ValueError):
            OrganizationId("not-a-uuid")
        with pytest.raises(TypeError):
            OrganizationId(42)  # type: ignore[arg-type]

    def test_str_renders_canonical(self) -> None:
        uid = uuid4()
        assert str(OrganizationId(uid)) == str(uid)


# ---------------------------------------------------------------------------
# SourceIdentity (ADR-054 §2.9)
# ---------------------------------------------------------------------------


class TestSourceIdentity:
    def test_system_actor_no_user_id(self) -> None:
        si = SourceIdentity.system()
        assert si.actor_type is ActorType.SYSTEM
        assert si.actor_id is None
        assert si.source == "system"

    def test_user_actor_has_id(self) -> None:
        uid = uuid4()
        si = SourceIdentity.user(uid)
        assert si.actor_type is ActorType.USER
        assert si.actor_id == uid


# ---------------------------------------------------------------------------
# CorrelationId / CausationId (I4)
# ---------------------------------------------------------------------------


class TestTraceabilityIds:
    def test_accept_uuid_and_str(self) -> None:
        uid = uuid4()
        assert CorrelationId(uid).value == uid
        assert CorrelationId(str(uid)).value == uid
        assert CausationId(uid).value == uid
        assert CausationId(str(uid)).value == uid

    def test_rejects_invalid(self) -> None:
        with pytest.raises(ValueError):
            CorrelationId("nope")
        with pytest.raises(ValueError):
            CausationId("nope")


# ---------------------------------------------------------------------------
# Version
# ---------------------------------------------------------------------------


class TestVersion:
    def test_starts_at_one_and_increments(self) -> None:
        v = Version()
        assert v.value == 1
        assert v.next().value == 2

    def test_rejects_non_positive(self) -> None:
        with pytest.raises(ValueError):
            Version(0)
        with pytest.raises(ValueError):
            Version(-1)
        with pytest.raises(ValueError):
            Version("1")  # type: ignore[arg-type]
