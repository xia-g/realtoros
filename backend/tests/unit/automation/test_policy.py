"""Unit tests — AutomationPolicyService v1 registry (freeze §3 S7, §5.1).

Trigger→action mapping is the single source of truth for inbound events;
document.ready is explicitly deferred (v1.5+, freeze §5.1).
"""

from __future__ import annotations

from backend.services.automation.policy import (
    POLICY_REGISTRY,
    TriggerAction,
    policy_for,
)


class TestPolicyRegistry:
    def test_all_v1_inbound_triggers_registered(self) -> None:
        v1_triggers = {
            "deal.status_changed",
            "checkpoint.completed",
            "sla.warning",
            "sla.breached",
            "compliance.check_failed",
            "entity.review_needed",
        }
        registered = {t for t, p in POLICY_REGISTRY.items() if p.v1}
        assert v1_triggers <= registered

    def test_deal_status_changed_creates_review_task(self) -> None:
        p = policy_for("deal.status_changed")
        assert p is not None
        assert p.task_type == "REVIEW"
        assert TriggerAction.CREATE_TASK in p.actions
        assert p.priority == "NORMAL"

    def test_checkpoint_completed_is_read_only_hint(self) -> None:
        p = policy_for("checkpoint.completed")
        assert p is not None
        assert TriggerAction.ADVANCE_READY_HINT in p.actions
        assert p.task_type is None  # hint only, no task creation (W2)

    def test_sla_warning_schedules_reminder(self) -> None:
        p = policy_for("sla.warning")
        assert p is not None
        assert TriggerAction.SCHEDULE_REMINDER in p.actions
        assert p.reminder_type == "SLA_WARNING"

    def test_sla_breached_expires_and_escalates(self) -> None:
        p = policy_for("sla.breached")
        assert p is not None
        assert TriggerAction.EXPIRE_SOURCE_TASK in p.actions
        assert TriggerAction.TRIGGER_ESCALATION in p.actions
        assert TriggerAction.CREATE_TASK in p.actions
        assert p.task_type == "ESCALATION"
        assert p.escalation_level == 1
        assert p.priority == "HIGH"

    def test_compliance_check_failed_high_priority(self) -> None:
        p = policy_for("compliance.check_failed")
        assert p is not None
        assert p.task_type == "COMPLIANCE_REVIEW"
        assert p.priority == "HIGH"

    def test_entity_review_needed_medium_priority(self) -> None:
        p = policy_for("entity.review_needed")
        assert p is not None
        assert p.task_type == "REVIEW"
        assert p.priority == "MEDIUM"

    def test_document_ready_deferred(self) -> None:
        p = policy_for("document.ready")
        assert p is not None
        assert p.v1 is False
        assert p.actions == ()

    def test_unknown_trigger_returns_none(self) -> None:
        assert policy_for("no.such.event") is None
