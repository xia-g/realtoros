"""Owner decision 2026-12-07: the runtime only reads the SLA scan system row.

``automation.automation_schedules`` is a system table (not tenant-scoped). The
runtime role gets ``USAGE`` on the schema and ``SELECT`` on that one table;
creating or flipping the canonical row is the admin-executor's job
(``python -m backend.scripts.apply_sla_scan_schedule``). The startup lifespan
therefore *reads* (``verify_sla_scan_schedule``) and never writes.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace

from backend.scripts.init_runtime_privileges import (
    ALWAYS_REVOKED,
    EXTRA_SCHEMA_USAGE,
    EXTRA_TABLE_PRIVS,
    FORBIDDEN_TABLE_PRIVS,
    SCHEMAS,
    forbidden_checks,
    required_checks,
)
from backend.services.automation.repositories import ScheduleRecord
from backend.services.automation.system_schedules import (
    SLA_SCAN_SCHEDULE_KEY,
    SlaScanRuntimeFlags,
    verify_sla_scan_schedule,
)

FULL_FLAGS = SlaScanRuntimeFlags(
    scheduler_enabled=True,
    leader_election_enabled=True,
    reconciliation_enabled=True,
    claiming_enabled=True,
    execution_enabled=True,
    recovery_enabled=True,
    sla_scan_enabled=True,
    sla_breach_consumer_enabled=True,
)


class _ReadOnlyRepo:
    """Fake port: only ``get_by_key`` exists, so a write would AttributeError."""

    def __init__(self, record: ScheduleRecord | None) -> None:
        self._record = record
        self.calls: list[str] = []

    async def get_by_key(self, schedule_key: str) -> ScheduleRecord | None:
        self.calls.append(f"get_by_key:{schedule_key}")
        return self._record


def _record(is_active: bool) -> ScheduleRecord:
    return ScheduleRecord(
        schedule_key=SLA_SCAN_SCHEDULE_KEY,
        schedule_type="INTERVAL",
        handler="sla_overdue_scan",
        interval_seconds=900,
        is_active=is_active,
    )


def _verify(record: ScheduleRecord | None, flags: SlaScanRuntimeFlags = FULL_FLAGS):
    repo = _ReadOnlyRepo(record)
    state = asyncio.run(verify_sla_scan_schedule(repo, flags=flags))
    return repo, state


def test_missing_row_asks_for_the_admin_executor() -> None:
    repo, state = _verify(None)
    assert state.exists is False
    assert state.desired_active is True
    assert state.admin_action_required is True
    # read path only: one SELECT, nothing else
    assert repo.calls == [f"get_by_key:{SLA_SCAN_SCHEDULE_KEY}"]


def test_matching_row_needs_no_admin_action() -> None:
    _, state = _verify(_record(is_active=True))
    assert state.exists is True
    assert state.is_active is True
    assert state.admin_action_required is False


def test_row_active_without_the_matrix_asks_for_admin_action() -> None:
    flags = replace(FULL_FLAGS, claiming_enabled=False)
    _, state = _verify(_record(is_active=True), flags=flags)
    assert state.desired_active is False
    assert state.blocked is True
    assert "AUTOMATION_CLAIMING_ENABLED" in state.missing_dependencies
    assert state.admin_action_required is True


def test_inactive_row_with_full_matrix_asks_for_activation() -> None:
    _, state = _verify(_record(is_active=False))
    assert state.desired_active is True
    assert state.is_active is False
    assert state.admin_action_required is True


def test_automation_is_read_only_in_the_privilege_matrix() -> None:
    assert "automation" not in SCHEMAS  # never derived as a tenant schema
    assert EXTRA_SCHEMA_USAGE == ("automation",)
    assert EXTRA_TABLE_PRIVS == {("automation", "automation_schedules"): ("SELECT",)}
    assert set(FORBIDDEN_TABLE_PRIVS[("automation", "automation_schedules")]) == set(
        ALWAYS_REVOKED
    ) | {"INSERT", "UPDATE", "DELETE"}


def test_automation_checks_are_part_of_the_runtime_contract() -> None:
    required = set(required_checks())
    assert ("schema", "automation", "USAGE") in required
    assert ("table", "automation.automation_schedules", "SELECT") in required

    forbidden = set(forbidden_checks())
    for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
        assert ("table", "automation.automation_schedules", privilege) in forbidden


def test_startup_lifespan_verifies_and_never_bootstraps() -> None:
    from pathlib import Path

    source = (Path(__file__).resolve().parents[4] / "backend" / "main.py").read_text()
    assert "sla_scan.verify()" in source
    assert "sla_scan.bootstrap()" not in source
