"""AutomationPolicyService v1 — code-level policy registry (freeze §3 S7).

The single place mapping inbound trigger events → task/reminder/escalation
actions (plan §20.1 S1: policy registry v1, no DB table in v1). Priorities and
deadline anchors live here; retention/archive policy is v2.

Inbound triggers (freeze §5.1, v1):
- deal.status_changed       → REVIEW task
- checkpoint.completed      → ADVANCE_READY hint (read-only via WorkflowGateway, W2)
- sla.warning               → SLA-warning reminder (send_at = next_day_start − offset)
- sla.breached              → expire source task + escalation level 1 + ESCALATION task (HIGH)
- compliance.check_failed   → COMPLIANCE_REVIEW task (HIGH)
- entity.review_needed      → REVIEW task (MEDIUM)
- document.ready            → deferred (v1.5+, no DCR status in payload — freeze §5.1)

Stdlib-only.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class TriggerAction(StrEnum):
    """Action kinds produced by an inbound trigger (freeze §5.1)."""

    CREATE_TASK = "create_task"
    SCHEDULE_REMINDER = "schedule_reminder"
    TRIGGER_ESCALATION = "trigger_escalation"
    EXPIRE_SOURCE_TASK = "expire_source_task"
    ADVANCE_READY_HINT = "advance_ready_hint"  # read-only hint, W2


@dataclass(frozen=True, slots=True)
class TriggerPolicy:
    """Policy for one inbound trigger event type (freeze §5.1 row)."""

    trigger_event_type: str
    task_type: str | None = None
    actions: tuple[TriggerAction, ...] = ()
    priority: str = "NORMAL"
    reminder_type: str | None = None
    escalation_level: int | None = None
    v1: bool = True  # False → deferred trigger (e.g. document.ready → v1.5+)


#: Canonical policy registry — single source of trigger→action mapping (S7).
POLICY_REGISTRY: dict[str, TriggerPolicy] = {
    "deal.status_changed": TriggerPolicy(
        trigger_event_type="deal.status_changed",
        task_type="REVIEW",
        actions=(TriggerAction.CREATE_TASK,),
        priority="NORMAL",
    ),
    "checkpoint.completed": TriggerPolicy(
        trigger_event_type="checkpoint.completed",
        actions=(TriggerAction.ADVANCE_READY_HINT,),
        priority="NORMAL",
    ),
    "sla.warning": TriggerPolicy(
        trigger_event_type="sla.warning",
        actions=(TriggerAction.SCHEDULE_REMINDER,),
        priority="NORMAL",
        reminder_type="SLA_WARNING",
    ),
    "sla.breached": TriggerPolicy(
        trigger_event_type="sla.breached",
        task_type="ESCALATION",
        actions=(
            TriggerAction.EXPIRE_SOURCE_TASK,
            TriggerAction.TRIGGER_ESCALATION,
            TriggerAction.CREATE_TASK,
        ),
        priority="HIGH",
        escalation_level=1,
    ),
    "compliance.check_failed": TriggerPolicy(
        trigger_event_type="compliance.check_failed",
        task_type="COMPLIANCE_REVIEW",
        actions=(TriggerAction.CREATE_TASK,),
        priority="HIGH",
    ),
    "entity.review_needed": TriggerPolicy(
        trigger_event_type="entity.review_needed",
        task_type="REVIEW",
        actions=(TriggerAction.CREATE_TASK,),
        priority="MEDIUM",
    ),
    "document.ready": TriggerPolicy(
        trigger_event_type="document.ready",
        actions=(),
        priority="NORMAL",
        v1=False,  # deferred: payload lacks DCR status (freeze §5.1, v1.5+)
    ),
}


def policy_for(trigger_event_type: str) -> TriggerPolicy | None:
    """Return the policy for an inbound trigger event type, or None."""
    return POLICY_REGISTRY.get(trigger_event_type)
