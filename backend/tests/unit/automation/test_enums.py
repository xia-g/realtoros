"""Unit tests — Automation domain enums (S1.6).

Every enum value is validated against the frozen DDL/state machines
(freeze §4, plan §5.1–§5.6): values are plain strings (VARCHAR + CHECK),
terminal-state sets are exact.
"""

from __future__ import annotations

import pytest

from backend.services.automation.domain.enums import (
    DEAD_LETTER_TERMINAL_STATES,
    ESCALATION_TERMINAL_STATES,
    EXECUTION_ACTIVE_CLAIM_STATES,
    EXECUTION_CLAIMABLE_STATES,
    EXECUTION_TERMINAL_STATES,
    REMINDER_TERMINAL_STATES,
    TASK_TERMINAL_STATES,
    AssignmentSource,
    AssignmentState,
    DeadLetterStatus,
    EscalationStatus,
    ExecutionAttemptStatus,
    ReminderStatus,
    ScheduleStatus,
    ScheduleType,
    TaskPriority,
    TaskStatus,
)


class TestTaskStatus:
    def test_values_match_freeze_41(self) -> None:
        assert {s.value for s in TaskStatus} == {
            "PENDING",
            "IN_PROGRESS",
            "COMPLETED",
            "FAILED",
            "EXPIRED",
            "CANCELLED",
        }

    def test_terminal_states_exact(self) -> None:
        assert TASK_TERMINAL_STATES == frozenset(
            {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.EXPIRED, TaskStatus.CANCELLED}
        )

    def test_rejects_unknown_value(self) -> None:
        with pytest.raises(ValueError):
            TaskStatus("BOGUS")


class TestReminderStatus:
    def test_values_match_freeze_42(self) -> None:
        assert {s.value for s in ReminderStatus} == {"PENDING", "SENT", "CANCELLED"}
        assert REMINDER_TERMINAL_STATES == frozenset({ReminderStatus.SENT, ReminderStatus.CANCELLED})


class TestEscalationStatus:
    def test_values_match_freeze_43(self) -> None:
        assert {s.value for s in EscalationStatus} == {"TRIGGERED", "RESOLVED", "DISMISSED"}
        assert ESCALATION_TERMINAL_STATES == frozenset(
            {EscalationStatus.RESOLVED, EscalationStatus.DISMISSED}
        )


class TestExecutionAttemptStatus:
    def test_values_match_freeze_44_and_s6(self) -> None:
        # Freeze §4.4 lifecycle (RETRYING → SUCCESS/FAILED) refined by S6 part 1
        # (migration 055): PENDING → CLAIMED → RUNNING → SUCCEEDED /
        # RETRYABLE_FAILED / PERMANENTLY_FAILED / ABANDONED / DEAD_LETTERED.
        assert {s.value for s in ExecutionAttemptStatus} == {
            "PENDING",
            "CLAIMED",
            "RUNNING",
            "SUCCEEDED",
            "RETRYABLE_FAILED",
            "PERMANENTLY_FAILED",
            "ABANDONED",
            "DEAD_LETTERED",
        }

    def test_terminal_states_exact(self) -> None:
        assert EXECUTION_TERMINAL_STATES == frozenset(
            {
                ExecutionAttemptStatus.SUCCEEDED,
                ExecutionAttemptStatus.PERMANENTLY_FAILED,
                ExecutionAttemptStatus.ABANDONED,
                ExecutionAttemptStatus.DEAD_LETTERED,
            }
        )

    def test_claimable_and_active_claim_sets(self) -> None:
        assert EXECUTION_CLAIMABLE_STATES == frozenset(
            {ExecutionAttemptStatus.PENDING, ExecutionAttemptStatus.RETRYABLE_FAILED}
        )
        assert EXECUTION_ACTIVE_CLAIM_STATES == frozenset(
            {ExecutionAttemptStatus.CLAIMED, ExecutionAttemptStatus.RUNNING}
        )


class TestDeadLetterStatus:
    def test_values_match_freeze_45(self) -> None:
        assert {s.value for s in DeadLetterStatus} == {"PENDING_REVIEW", "RESOLVED", "IGNORED"}
        assert DEAD_LETTER_TERMINAL_STATES == frozenset(
            {DeadLetterStatus.RESOLVED, DeadLetterStatus.IGNORED}
        )


class TestSchedule:
    def test_types_match_freeze_46(self) -> None:
        assert {s.value for s in ScheduleType} == {"CRON", "INTERVAL", "ONCE"}

    def test_status_matches_plan_55(self) -> None:
        assert {s.value for s in ScheduleStatus} == {"ACTIVE", "PAUSED", "INACTIVE"}


class TestAssignment:
    def test_sources_match_plan_2(self) -> None:
        assert {s.value for s in AssignmentSource} == {
            "MEMBERSHIP",
            "DEAL_SCOPED",
            "ROLE_POOL",
            "EXPLICIT",
            "SYSTEM",
        }

    def test_assignment_states_match_plan_52(self) -> None:
        assert {s.value for s in AssignmentState} == {"UNASSIGNED", "ASSIGNED", "REASSIGNED"}


class TestTaskPriority:
    def test_priorities_cover_freeze_levels(self) -> None:
        assert {"NORMAL", "HIGH", "MEDIUM"} <= {p.value for p in TaskPriority}


class TestEnumsArePlainStrings:
    @pytest.mark.parametrize(
        "enum_cls",
        [
            TaskStatus,
            ReminderStatus,
            EscalationStatus,
            ExecutionAttemptStatus,
            DeadLetterStatus,
            ScheduleType,
            ScheduleStatus,
            AssignmentSource,
            AssignmentState,
            TaskPriority,
        ],
    )
    def test_values_are_str_instances(self, enum_cls) -> None:
        for member in enum_cls:
            assert isinstance(member.value, str)
            assert member == member.value  # StrEnum equality with plain str
