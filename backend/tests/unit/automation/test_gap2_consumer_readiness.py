"""B5 GAP2b — consumer runtime readiness: builder passthrough, routing safety,
startup validation, integration.

Covers ``backend/services/automation/readiness.py`` (GAP2a) + the ``main.py``
policy wiring (GAP2a commit b9f5a20) end-to-end:

A) Builder passthrough (per consumer)
   - the policy handed to a consumer AND its builder carries the CANONICAL
     runtime state: all flags false → the builder receives False everywhere;
     runtime chain on → the builder receives the REAL execution/claiming/
     recovery/notification-requests flags (GAP-2 fix: no silent write-only);
   - partial dependency combinations → exactly the missing envs/codes;
   - the builder/consumer signatures accept the policy inputs;
   - NO direct env/config access inside consumers, adapters or the five
     domain services (AST guard — flag evaluation lives on the composition
     boundary only).

B) Routing safety (fail-closed, M3 single-active-path)
   - sla_breach: legacy default → ready full chain → blocked (flag ON + chain
     missing + queue-only OFF → stays legacy, never silent write-only) →
     explicit queue-only stage → SLA-scan mismatch reported → rollback;
   - compliance_check: legacy default → synchronous CREATE_TASK ready with
     ZERO runtime deps → unsafe downstream state classified (not blocking the
     immediate path) → rollback;
   - checkpoint_reminder: legacy default → ready → execution disabled →
     queue-only/blocked by policy → notification-requests disabled (E13 hard
     edge) → rollback.

C) Startup validation (GAP2a §6/§7 — non-fatal by design)
   - safe defaults pass with an empty report;
   - valid staged configurations (STG-01/STG-02/full) produce info-only
     classifications, never blocked consumers;
   - unsafe flag combinations are classified (execution_without_claiming,
     execution_without_recovery, delivery_without_provider);
   - disabled components never crash startup; the report is deterministic.

D) Integration (file-backed SQLite, real S6 stack — no test doubles inside
   the wiring)
   - consumer ON + complete runtime flags → durable work created by the B5
     adapter EXECUTES through the existing S6 claim→execute path (no
     write-only under a production-ready config);
   - compliance: synchronous task creation, zero deferred work;
   - legacy/B5 coexistence: flag OFF → unchanged legacy notification row, no
     automation rows;
   - NotificationRequest creation unchanged (one org-scoped request, no
     hardcoded recipient); provider delivery remains independent (no
     delivery attempts, request stays pending).

Harness: file-backed SQLite (aiosqlite + NullPool + ATTACH ``automation``) —
same convention as ``test_gap1_runtime_composition.py`` / the S6 delivery
tests. Everything inside the adapter composition is the REAL wiring; only the
BaseConsumer dedup state is stubbed (sync ``is_processed``/``mark_processed``,
as in the S8a–S8c consumer tests).
"""

from __future__ import annotations

import ast
import inspect
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import NullPool

# ---------------------------------------------------------------------------
# SQLite dialect overrides (test harness only)
# ---------------------------------------------------------------------------


@compiles(PG_UUID, "sqlite")
def _pg_uuid_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "VARCHAR(36)"


@compiles(JSONB, "sqlite")
def _jsonb_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "JSON"


from backend.database import Base  # noqa: E402

import backend.models  # noqa: E402,F401,F403 — register all models
from backend.infrastructure.automation.composition import (  # noqa: E402
    build_automation_composition,
)
from backend.infrastructure.consumers.checkpoint_reminder_adapter import (  # noqa: E402
    build_checkpoint_reminder_b5_adapter,
)
from backend.infrastructure.consumers.checkpoint_reminder_consumer import (  # noqa: E402
    CheckpointReminderConsumer,
)
from backend.infrastructure.consumers.compliance_check_adapter import (  # noqa: E402
    build_compliance_check_b5_adapter,
)
from backend.infrastructure.consumers.compliance_check_consumer import (  # noqa: E402
    ComplianceCheckConsumer,
)
from backend.infrastructure.consumers.sla_breach_adapter import (  # noqa: E402
    build_sla_breach_b5_adapter,
)
from backend.infrastructure.consumers.sla_breach_consumer import (  # noqa: E402
    SLABreachConsumer,
)
from backend.models.automation_dead_letter import AutomationDeadLetter  # noqa: E402
from backend.models.automation_escalation import AutomationEscalation  # noqa: E402
from backend.models.automation_job_execution import AutomationJobExecution  # noqa: E402
from backend.models.automation_reminder import AutomationReminder  # noqa: E402
from backend.models.automation_schedule import AutomationSchedule  # noqa: E402
from backend.models.automation_task import AutomationTask  # noqa: E402
from backend.models.notification import Notification  # noqa: E402
from backend.models.notification_delivery_attempt import (  # noqa: E402
    NotificationDeliveryAttempt,
)
from backend.services.automation.execution_service import (  # noqa: E402
    ExecutionRunStatus,
)
from backend.services.automation.observability import AutomationMetrics  # noqa: E402
from backend.services.automation.readiness import (  # noqa: E402
    AutomationRuntimeReadiness,
    ConsumerName,
    ConsumerRoutingMode,
    ConsumerRuntimeReadiness,
    ConsumerRuntimeStatus,
    validate_automation_enablement,
)

# ---------------------------------------------------------------------------
# Canonical settings snapshot (mirrors config.py defaults — 21 flags)
# ---------------------------------------------------------------------------

DEFAULT_SETTINGS: dict[str, bool] = {
    "AUTOMATION_SCHEDULER_ENABLED": False,
    "AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED": False,
    "AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED": True,
    "AUTOMATION_SCHEDULER_DISPATCH_ENABLED": False,
    "AUTOMATION_SCHEDULER_RECOVERY_ENABLED": False,
    "AUTOMATION_EXECUTION_ENABLED": False,
    "AUTOMATION_CLAIMING_ENABLED": False,
    "AUTOMATION_RECOVERY_ENABLED": False,
    "AUTOMATION_NOTIFICATION_REQUESTS_ENABLED": False,
    "AUTOMATION_SLA_SCAN_ENABLED": False,
    "AUTOMATION_CONSUMER_SLA_BREACH_ENABLED": False,
    "AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED": False,
    "AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED": False,
    "NOTIFICATION_DELIVERY_ENABLED": False,
    "NOTIFICATION_DELIVERY_CLAIMING_ENABLED": False,
    "NOTIFICATION_DELIVERY_RECOVERY_ENABLED": False,
    "AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED": False,
}

#: The full-loop runtime chain for sla_breach / checkpoint_reminder (readiness.py
#: ``_FULL_LOOP_CHAIN`` — order matters: it mirrors the missing-tuple order).
FULL_CHAIN: dict[str, bool] = {
    "AUTOMATION_SCHEDULER_ENABLED": True,
    "AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED": True,
    "AUTOMATION_SCHEDULER_DISPATCH_ENABLED": True,
    "AUTOMATION_CLAIMING_ENABLED": True,
    "AUTOMATION_EXECUTION_ENABLED": True,
    "AUTOMATION_SCHEDULER_RECOVERY_ENABLED": True,
    "AUTOMATION_RECOVERY_ENABLED": True,
    "AUTOMATION_NOTIFICATION_REQUESTS_ENABLED": True,
}

FULL_LOOP_ENVS: tuple[str, ...] = (
    "AUTOMATION_SCHEDULER_ENABLED",
    "AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED",
    "AUTOMATION_SCHEDULER_DISPATCH_ENABLED",
    "AUTOMATION_CLAIMING_ENABLED",
    "AUTOMATION_EXECUTION_ENABLED",
    "AUTOMATION_SCHEDULER_RECOVERY_ENABLED",
    "AUTOMATION_RECOVERY_ENABLED",
    "AUTOMATION_NOTIFICATION_REQUESTS_ENABLED",
)

FULL_LOOP_CODES: tuple[str, ...] = (
    "SCHEDULER",
    "LEADER_ELECTION",
    "EXECUTION_DISPATCH",
    "CLAIMING",
    "EXECUTION",
    "RECOVERY_DISPATCH",
    "RECOVERY",
    "NOTIFICATION_REQUESTS",
)


def make_settings(**overrides: bool) -> SimpleNamespace:
    """Duck-typed settings object (the readiness model reads attribute names)."""
    values = dict(DEFAULT_SETTINGS)
    values.update(overrides)
    return SimpleNamespace(**values)


def readiness(**overrides: bool) -> AutomationRuntimeReadiness:
    return AutomationRuntimeReadiness.from_settings(make_settings(**overrides))


def consumer_status(
    consumer: ConsumerName, **overrides: bool
) -> ConsumerRuntimeStatus:
    return readiness(**overrides).consumer_status(consumer)


# ===========================================================================
# A) Builder passthrough — the policy carries the canonical runtime state
# ===========================================================================


class TestBuilderPassthrough:
    """The composition root hands the consumer AND its builder the SAME
    immutable policy; the builder receives the REAL runtime flags."""

    @pytest.mark.parametrize("consumer", list(ConsumerName))
    def test_default_policy_builder_flags_all_false(self, consumer: ConsumerName) -> None:
        """All flags OFF (default deployment) → every builder input is False."""
        policy = readiness().consumer_policy(consumer)
        assert policy.execution_enabled is False
        assert policy.claiming_enabled is False
        assert policy.recovery_enabled is False
        assert policy.notification_requests_enabled is False
        assert policy.effective_b5_enabled is False
        assert policy.status.routing_mode is ConsumerRoutingMode.LEGACY
        assert policy.status.runtime_readiness is None

    def test_ready_policy_carries_real_runtime_flags(self) -> None:
        """Full chain ON + consumer ON → the builder receives the REAL flags
        (GAP-2 fix: no more silent write-only defaults)."""
        policy = readiness(
            **FULL_CHAIN, AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=True
        ).consumer_policy(ConsumerName.SLA_BREACH)
        assert policy.execution_enabled is True
        assert policy.claiming_enabled is True
        assert policy.recovery_enabled is True
        assert policy.notification_requests_enabled is True
        assert policy.effective_b5_enabled is True
        assert policy.status.runtime_readiness is ConsumerRuntimeReadiness.READY

    def test_runtime_flags_are_global_not_consumer_scoped(self) -> None:
        """The builder flags mirror the GLOBAL runtime flags, not the consumer
        routing state — compliance (no runtime deps) still receives them for
        uniform policy wiring."""
        policy = readiness(
            **FULL_CHAIN, AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED=True
        ).consumer_policy(ConsumerName.COMPLIANCE_CHECK)
        assert policy.execution_enabled is True
        assert policy.claiming_enabled is True
        assert policy.recovery_enabled is True
        assert policy.notification_requests_enabled is True
        assert policy.effective_b5_enabled is True  # immediate path — no deps

    @pytest.mark.parametrize(
        ("consumer", "envs", "codes"),
        [
            (ConsumerName.SLA_BREACH, FULL_LOOP_ENVS, FULL_LOOP_CODES),
            (ConsumerName.CHECKPOINT_REMINDER, FULL_LOOP_ENVS, FULL_LOOP_CODES),
        ],
    )
    def test_consumer_flag_alone_blocked_reports_full_missing_chain(
        self, consumer: ConsumerName, envs: tuple[str, ...], codes: tuple[str, ...]
    ) -> None:
        """Flag ON + no chain + queue-only OFF → blocked, fail-closed: the
        consumer stays legacy and the operator sees every missing env/code."""
        status = consumer_status(consumer, **{f"AUTOMATION_CONSUMER_{consumer.value.upper()}_ENABLED": True})
        assert status.routing_mode is ConsumerRoutingMode.BLOCKED
        assert status.runtime_readiness is ConsumerRuntimeReadiness.BLOCKED
        assert status.effective_b5_enabled is False  # never silent write-only
        assert status.missing_dependencies == envs
        assert status.missing_codes == codes

    @pytest.mark.parametrize(
        "consumer",
        [ConsumerName.SLA_BREACH, ConsumerName.CHECKPOINT_REMINDER],
    )
    def test_consumer_flag_alone_queue_only_explicit(
        self, consumer: ConsumerName
    ) -> None:
        """Flag ON + no chain + AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED → the
        explicit write-only observation stage (rollout C8.2 Шаг A) — durable
        work written, execution intentionally off, missing deps reported."""
        status = consumer_status(
            consumer,
            AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED=True,
            **{f"AUTOMATION_CONSUMER_{consumer.value.upper()}_ENABLED": True},
        )
        assert status.routing_mode is ConsumerRoutingMode.B5
        assert status.runtime_readiness is ConsumerRuntimeReadiness.QUEUE_ONLY
        assert status.effective_b5_enabled is True
        assert status.missing_dependencies == FULL_LOOP_ENVS

    def test_partial_chain_only_execution_on(self) -> None:
        """Partial combination: ONLY execution ON → every OTHER chain dep is
        reported missing (execution alone cannot drive the loop)."""
        status = consumer_status(
            ConsumerName.SLA_BREACH,
            AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=True,
            AUTOMATION_EXECUTION_ENABLED=True,
        )
        assert status.routing_mode is ConsumerRoutingMode.BLOCKED
        assert status.effective_b5_enabled is False
        assert status.missing_codes == tuple(
            c for c in FULL_LOOP_CODES if c != "EXECUTION"
        )
        assert status.missing_dependencies == tuple(
            e for e in FULL_LOOP_ENVS if e != "AUTOMATION_EXECUTION_ENABLED"
        )

    def test_partial_chain_requests_only_missing(self) -> None:
        """One missing dep (S7 writer, E4/E9/E13 hard edge) → exactly that env
        and code reported."""
        chain = dict(FULL_CHAIN)
        chain["AUTOMATION_NOTIFICATION_REQUESTS_ENABLED"] = False
        for consumer in (ConsumerName.SLA_BREACH, ConsumerName.CHECKPOINT_REMINDER):
            status = consumer_status(
                consumer,
                **chain,
                **{f"AUTOMATION_CONSUMER_{consumer.value.upper()}_ENABLED": True},
            )
            assert status.missing_dependencies == (
                "AUTOMATION_NOTIFICATION_REQUESTS_ENABLED",
            )
            assert status.missing_codes == ("NOTIFICATION_REQUESTS",)

    def test_builders_accept_the_policy_flags(self) -> None:
        """Every production builder signature accepts the four policy inputs —
        the main.py lambda wiring (b9f5a20) is contract-compatible."""
        for builder in (
            build_sla_breach_b5_adapter,
            build_compliance_check_b5_adapter,
            build_checkpoint_reminder_b5_adapter,
        ):
            params = inspect.signature(builder).parameters
            for flag in (
                "execution_enabled",
                "claiming_enabled",
                "recovery_enabled",
                "notification_requests_enabled",
            ):
                assert flag in params, f"{builder.__name__} missing {flag}"

    def test_consumers_accept_the_policy_inputs(self) -> None:
        """Every consumer constructor accepts b5_enabled + b5_runtime_builder +
        runtime_status (the composition root's three policy-derived inputs)."""
        for cls in (SLABreachConsumer, ComplianceCheckConsumer, CheckpointReminderConsumer):
            params = inspect.signature(cls.__init__).parameters
            for arg in ("b5_enabled", "b5_runtime_builder", "runtime_status"):
                assert arg in params, f"{cls.__name__} missing {arg}"

    # -- no direct env/config access (composition-boundary rule) ---------- #

    def test_no_direct_env_access_in_consumers_adapters_domain_services(self) -> None:
        """AST guard: consumers, adapters and the five domain services never
        read settings/env directly — flag evaluation lives on the composition
        boundary (readiness.py from_settings / main.py policies)."""
        repo_root = Path(__file__).resolve().parents[4]
        files = [
            repo_root / "backend/infrastructure/consumers/sla_breach_consumer.py",
            repo_root / "backend/infrastructure/consumers/sla_breach_adapter.py",
            repo_root / "backend/infrastructure/consumers/compliance_check_consumer.py",
            repo_root / "backend/infrastructure/consumers/compliance_check_adapter.py",
            repo_root / "backend/infrastructure/consumers/checkpoint_reminder_consumer.py",
            repo_root / "backend/infrastructure/consumers/checkpoint_reminder_adapter.py",
            repo_root / "backend/services/automation/task_orchestrator.py",
            repo_root / "backend/services/automation/assignment_service.py",
            repo_root / "backend/services/automation/reminder_service.py",
            repo_root / "backend/services/automation/escalation_service.py",
            repo_root / "backend/services/automation/execution_service.py",
        ]
        for path in files:
            assert path.exists(), f"missing {path}"
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute):
                    # os.environ / os.getenv attribute reads
                    if (
                        isinstance(node.value, ast.Name)
                        and node.value.id == "os"
                        and node.attr in ("environ", "getenv")
                    ):
                        pytest.fail(f"{path.name}:{node.lineno} direct env read")
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    if node.func.id == "getenv":
                        pytest.fail(f"{path.name}:{node.lineno} getenv() call")
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "Settings" or alias.name.startswith("pydantic_settings"):
                            pytest.fail(f"{path.name}:{node.lineno} Settings import")
                if isinstance(node, ast.ImportFrom) and node.module:
                    if node.module == "backend.config" or node.module.startswith("backend.config."):
                        pytest.fail(f"{path.name}:{node.lineno} config import")


# ===========================================================================
# B) Routing safety (fail-closed, M3 single-active-path)
# ===========================================================================


class TestSlaBreachRouting:
    """S8a — sla.breached consumer routing under the readiness policy."""

    def test_legacy_default(self) -> None:
        status = consumer_status(ConsumerName.SLA_BREACH)
        assert status.routing_mode is ConsumerRoutingMode.LEGACY
        assert status.runtime_readiness is None
        assert status.effective_b5_enabled is False
        assert status.missing_dependencies == ()

    def test_ready_when_full_chain(self) -> None:
        status = consumer_status(
            ConsumerName.SLA_BREACH,
            **FULL_CHAIN,
            AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=True,
        )
        assert status.routing_mode is ConsumerRoutingMode.B5
        assert status.runtime_readiness is ConsumerRuntimeReadiness.READY
        assert status.effective_b5_enabled is True
        assert status.missing_dependencies == ()

    def test_flag_on_without_execution_blocked_fail_closed(self) -> None:
        """Flag ON + execution chain missing + queue-only OFF → BLOCKED: the
        consumer STAYS on the legacy path (S8 coexistence/rollback) — never a
        silent write-only B5 path."""
        status = consumer_status(
            ConsumerName.SLA_BREACH, AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=True
        )
        assert status.routing_mode is ConsumerRoutingMode.BLOCKED
        assert status.runtime_readiness is ConsumerRuntimeReadiness.BLOCKED
        assert status.effective_b5_enabled is False

    def test_flag_on_without_execution_queue_only_stage(self) -> None:
        """Flag ON + chain missing + explicit queue-only → B5 QUEUE_ONLY
        observation stage (rollout C8.2 Шаг A): durable work written,
        execution intentionally disabled, observable."""
        status = consumer_status(
            ConsumerName.SLA_BREACH,
            AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=True,
            AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED=True,
        )
        assert status.routing_mode is ConsumerRoutingMode.B5
        assert status.runtime_readiness is ConsumerRuntimeReadiness.QUEUE_ONLY
        assert status.effective_b5_enabled is True

    def test_sla_scan_dependency_mismatch_reported(self) -> None:
        """SLA scan ON without the B5 consumer → the scan events keep flowing
        through the LEGACY consumer path (info classification, never a silent
        breach drop); scan ON + consumer ON + missing chain → blocked, never
        silent write-only."""
        report = readiness(
            AUTOMATION_SLA_SCAN_ENABLED=True,
            **{k: True for k in FULL_CHAIN if k != "AUTOMATION_NOTIFICATION_REQUESTS_ENABLED"},
        ).enablement_report()
        assert any(w.code == "sla_scan_without_b5_consumer" for w in report.warnings)
        scan_warning = next(w for w in report.warnings if w.code == "sla_scan_without_b5_consumer")
        assert scan_warning.severity == "info"
        assert scan_warning.classification == "valid"

        blocked = consumer_status(
            ConsumerName.SLA_BREACH,
            AUTOMATION_SLA_SCAN_ENABLED=True,
            AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=True,
            **{k: True for k in FULL_CHAIN if k != "AUTOMATION_NOTIFICATION_REQUESTS_ENABLED"},
        )
        assert blocked.routing_mode is ConsumerRoutingMode.BLOCKED
        assert blocked.effective_b5_enabled is False

    def test_rollback_to_legacy(self) -> None:
        """Rollback = disable the routing flag → the consumer returns to the
        legacy path (effective B5 off), no schema rollback involved."""
        on = consumer_status(
            ConsumerName.SLA_BREACH,
            **FULL_CHAIN,
            AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=True,
        )
        assert on.routing_mode is ConsumerRoutingMode.B5
        off = consumer_status(
            ConsumerName.SLA_BREACH, **FULL_CHAIN, AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=False
        )
        assert off.routing_mode is ConsumerRoutingMode.LEGACY
        assert off.effective_b5_enabled is False


class TestComplianceCheckRouting:
    """S8b — compliance_check consumer routing (CREATE_TASK-only, no deps)."""

    def test_legacy_default(self) -> None:
        status = consumer_status(ConsumerName.COMPLIANCE_CHECK)
        assert status.routing_mode is ConsumerRoutingMode.LEGACY
        assert status.runtime_readiness is None
        assert status.effective_b5_enabled is False

    def test_ready_with_minimal_deps(self) -> None:
        """The COMPLIANCE_REVIEW task IS the outcome (immediate synchronous
        path) → the consumer flag alone makes it ready: zero runtime deps."""
        status = consumer_status(
            ConsumerName.COMPLIANCE_CHECK,
            AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED=True,
        )
        assert status.routing_mode is ConsumerRoutingMode.B5
        assert status.runtime_readiness is ConsumerRuntimeReadiness.READY
        assert status.effective_b5_enabled is True
        assert status.missing_dependencies == ()
        assert status.missing_codes == ()

    def test_ready_even_with_partial_runtime_stack(self) -> None:
        """A partial/unsafe S6 stack does NOT block the immediate path — the
        task creation never depended on the execution chain."""
        status = consumer_status(
            ConsumerName.COMPLIANCE_CHECK,
            AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED=True,
            AUTOMATION_EXECUTION_ENABLED=True,  # partial stack
            AUTOMATION_CLAIMING_ENABLED=False,
        )
        assert status.routing_mode is ConsumerRoutingMode.B5
        assert status.runtime_readiness is ConsumerRuntimeReadiness.READY
        assert status.effective_b5_enabled is True

    def test_unsafe_downstream_state_classified(self) -> None:
        """Execution ON without claiming is classified as blocked/warning on
        the REPORT (the S5c dispatch loop cannot run) — the classification is
        observable without making startup fail or blocking the immediate
        compliance path."""
        report = readiness(
            AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED=True,
            AUTOMATION_EXECUTION_ENABLED=True,
            AUTOMATION_CLAIMING_ENABLED=False,
        ).enablement_report()
        warning = next(w for w in report.warnings if w.code == "execution_without_claiming")
        assert warning.severity == "warning"
        assert warning.classification == "blocked"
        compliance = next(s for s in report.consumers if s.consumer is ConsumerName.COMPLIANCE_CHECK)
        assert compliance.runtime_readiness is ConsumerRuntimeReadiness.READY

    def test_rollback_to_legacy(self) -> None:
        off = consumer_status(
            ConsumerName.COMPLIANCE_CHECK,
            AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED=False,
            AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED=True,
        )
        assert off.routing_mode is ConsumerRoutingMode.LEGACY
        assert off.effective_b5_enabled is False


class TestCheckpointReminderRouting:
    """S8c — checkpoint_reminder consumer routing (write/execute/notify split)."""

    def test_legacy_default(self) -> None:
        status = consumer_status(ConsumerName.CHECKPOINT_REMINDER)
        assert status.routing_mode is ConsumerRoutingMode.LEGACY
        assert status.runtime_readiness is None
        assert status.effective_b5_enabled is False

    def test_ready_when_full_chain(self) -> None:
        status = consumer_status(
            ConsumerName.CHECKPOINT_REMINDER,
            **FULL_CHAIN,
            AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED=True,
        )
        assert status.routing_mode is ConsumerRoutingMode.B5
        assert status.runtime_readiness is ConsumerRuntimeReadiness.READY
        assert status.effective_b5_enabled is True

    def test_execution_disabled_queue_only_by_policy(self) -> None:
        """Execution chain disabled + explicit queue-only → the reminder is
        still WRITTEN durably (write capability = consumer flag) but execution
        is intentionally off — the explicit observation stage."""
        status = consumer_status(
            ConsumerName.CHECKPOINT_REMINDER,
            AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED=True,
            AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED=True,
        )
        assert status.routing_mode is ConsumerRoutingMode.B5
        assert status.runtime_readiness is ConsumerRuntimeReadiness.QUEUE_ONLY
        assert status.effective_b5_enabled is True
        assert status.missing_codes == FULL_LOOP_CODES

    def test_execution_disabled_blocked_fail_closed(self) -> None:
        status = consumer_status(
            ConsumerName.CHECKPOINT_REMINDER,
            AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED=True,
        )
        assert status.routing_mode is ConsumerRoutingMode.BLOCKED
        assert status.runtime_readiness is ConsumerRuntimeReadiness.BLOCKED
        assert status.effective_b5_enabled is False

    def test_notification_requests_disabled_blocked(self) -> None:
        """E13 hard edge: the reminder send writes a NotificationRequest in the
        same tx — without the S7 writer the full loop cannot run → blocked with
        NOTIFICATION_REQUESTS reported."""
        chain = dict(FULL_CHAIN)
        chain["AUTOMATION_NOTIFICATION_REQUESTS_ENABLED"] = False
        status = consumer_status(
            ConsumerName.CHECKPOINT_REMINDER,
            **chain,
            AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED=True,
        )
        assert status.routing_mode is ConsumerRoutingMode.BLOCKED
        assert status.effective_b5_enabled is False
        assert status.missing_codes == ("NOTIFICATION_REQUESTS",)

    def test_rollback_to_legacy(self) -> None:
        on = consumer_status(
            ConsumerName.CHECKPOINT_REMINDER,
            **FULL_CHAIN,
            AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED=True,
        )
        assert on.routing_mode is ConsumerRoutingMode.B5
        off = consumer_status(
            ConsumerName.CHECKPOINT_REMINDER,
            **FULL_CHAIN,
            AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED=False,
        )
        assert off.routing_mode is ConsumerRoutingMode.LEGACY


# ===========================================================================
# C) Startup validation (GAP2a §6/§7 — non-fatal, deterministic)
# ===========================================================================


class TestStartupValidation:
    def test_safe_defaults_pass(self) -> None:
        """Default deployment (all routing OFF) → empty report, no raise:
        safe disabled defaults NEVER become startup errors."""
        report = validate_automation_enablement(make_settings())
        assert len(report.consumers) == 3
        assert all(
            s.routing_mode is ConsumerRoutingMode.LEGACY for s in report.consumers
        )
        assert report.warnings == ()
        assert report.blocked_consumers == ()
        assert report.queue_only_consumers == ()
        assert report.ready_consumers == ()
        assert report.queue_only_enabled is False

    def test_stg01_scheduler_stack_valid(self) -> None:
        """STG-01 (scheduler stack ON, execution OFF) → info classification
        (valid scheduler-only stage), zero blocked consumers."""
        report = readiness(
            AUTOMATION_SCHEDULER_ENABLED=True,
            AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED=True,
            AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED=True,
        ).enablement_report()
        assert report.blocked_consumers == ()
        warning = next(w for w in report.warnings if w.code == "scheduler_without_execution")
        assert warning.severity == "info"
        assert warning.classification == "valid"

    def test_stg02_requests_writer_valid(self) -> None:
        """STG-02 (S7 writer ON, delivery OFF) → requests accumulate PENDING —
        info classification, never a warning."""
        report = readiness(AUTOMATION_NOTIFICATION_REQUESTS_ENABLED=True).enablement_report()
        warning = next(w for w in report.warnings if w.code == "requests_without_delivery")
        assert warning.severity == "info"
        assert warning.classification == "valid_queue_only"

    def test_full_staged_configuration_passes(self) -> None:
        """STG-01..05 full production-ready config: every consumer with its
        routing flag ON + the full chain → all READY, no warning-severity
        classifications, no blocked consumers."""
        report = readiness(
            **FULL_CHAIN,
            AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=True,
            AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED=True,
            AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED=True,
        ).enablement_report()
        assert report.blocked_consumers == ()
        assert len(report.ready_consumers) == 3
        assert not any(w.severity == "warning" for w in report.warnings)

    def test_unsafe_flag_combinations_reported(self) -> None:
        """Cross-cutting unsafe combinations are classified (blocked / warning)
        — observable, never fatal."""
        report = readiness(
            AUTOMATION_EXECUTION_ENABLED=True,
            AUTOMATION_CLAIMING_ENABLED=False,
            AUTOMATION_RECOVERY_ENABLED=False,
            NOTIFICATION_DELIVERY_ENABLED=True,
        ).enablement_report()
        codes = {w.code: w for w in report.warnings}
        assert codes["execution_without_claiming"].severity == "warning"
        assert codes["execution_without_claiming"].classification == "blocked"
        assert codes["execution_without_recovery"].severity == "warning"
        assert codes["execution_without_recovery"].classification == "warning_degraded"
        assert codes["delivery_without_provider"].severity == "warning"
        assert codes["delivery_without_provider"].classification == "blocked"

    def test_disabled_components_never_crash_startup(self) -> None:
        """No accidental startup crash for disabled components: the validator
        runs, metrics recording tolerates None, and a metrics instance gets
        bounded gauges only (0 legacy / 1 b5 / 2 blocked)."""
        model = readiness()  # all defaults OFF
        assert model.enablement_report()  # no raise
        model.record_startup_metrics(None)  # no-op, no raise

        metrics = AutomationMetrics()
        model.record_startup_metrics(metrics)
        for consumer in ConsumerName:
            assert metrics.gauge(
                f"automation_consumer_routing_mode_{consumer.value}"
            ) == 0.0  # legacy
            assert metrics.counter(
                f"automation_consumer_runtime_blocked_total_{consumer.value}"
            ) == 0
            assert metrics.counter(
                f"automation_consumer_queue_only_total_{consumer.value}"
            ) == 0

    def test_blocked_metrics_recorded(self) -> None:
        """Startup metrics record a blocked consumer (gauge 2 + blocked
        counter) — the observable fail-closed signal."""
        metrics = AutomationMetrics()
        readiness(
            AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=True,  # blocked (no chain)
            AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED=True,
        ).record_startup_metrics(metrics)
        assert metrics.gauge("automation_consumer_routing_mode_sla_breach") == 2.0
        assert metrics.counter("automation_consumer_runtime_blocked_total_sla_breach") == 1
        assert metrics.gauge("automation_consumer_routing_mode_checkpoint_reminder") == 2.0
        assert metrics.counter("automation_consumer_runtime_blocked_total_checkpoint_reminder") == 1
        assert metrics.counter("automation_consumer_queue_only_total_sla_breach") == 0

    def test_queue_only_metrics_recorded(self) -> None:
        """Explicit queue-only (global control ON) → gauge 1 + queue-only
        counter for every full-loop consumer; compliance (no deps) is READY
        (gauge 1, no queue-only counter)."""
        metrics = AutomationMetrics()
        readiness(
            AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=True,
            AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED=True,
            AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED=True,
            AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED=True,
        ).record_startup_metrics(metrics)
        assert metrics.gauge("automation_consumer_routing_mode_sla_breach") == 1.0
        assert metrics.counter("automation_consumer_queue_only_total_sla_breach") == 1
        assert metrics.gauge("automation_consumer_routing_mode_checkpoint_reminder") == 1.0
        assert metrics.counter("automation_consumer_queue_only_total_checkpoint_reminder") == 1
        # compliance: READY — gauge 1 but NOT queue-only (no missing deps).
        assert metrics.gauge("automation_consumer_routing_mode_compliance_check") == 1.0
        assert metrics.counter("automation_consumer_queue_only_total_compliance_check") == 0
        assert metrics.counter("automation_consumer_runtime_blocked_total_compliance_check") == 0

    def test_report_deterministic(self) -> None:
        """Two independent evaluations over the same settings produce identical
        reports AND identical startup metrics (stable bounded output)."""
        kwargs = dict(FULL_CHAIN)
        kwargs.update(
            AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=True,
            AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED=True,
            AUTOMATION_EXECUTION_ENABLED=False,  # partial chain → blocked
        )
        r1 = validate_automation_enablement(make_settings(**kwargs))
        r2 = validate_automation_enablement(make_settings(**kwargs))
        assert r1.consumers == r2.consumers
        assert r1.warnings == r2.warnings
        assert r1.queue_only_enabled == r2.queue_only_enabled

        m1, m2 = AutomationMetrics(), AutomationMetrics()
        readiness(**kwargs).record_startup_metrics(m1)
        readiness(**kwargs).record_startup_metrics(m2)
        assert m1.snapshot() == m2.snapshot()


# ===========================================================================
# D) Integration — consumer ON + full flags → durable work EXECUTES (S6)
# ===========================================================================

E2E_TABLES = [
    Notification.__table__,
    NotificationDeliveryAttempt.__table__,
    AutomationTask.__table__,
    AutomationJobExecution.__table__,
    AutomationDeadLetter.__table__,
    AutomationSchedule.__table__,
    AutomationEscalation.__table__,
    AutomationReminder.__table__,
]

#: Harness DDL — nullable created_at (same convention as test_gap1_runtime_composition).
OUTBOX_DDL = """
CREATE TABLE event_outbox (
    id              VARCHAR(36) NOT NULL UNIQUE,
    event_type      VARCHAR(100) NOT NULL,
    aggregate_type  VARCHAR(50) NOT NULL,
    aggregate_id    VARCHAR(255) NOT NULL,
    payload         TEXT NOT NULL,
    metadata        TEXT NOT NULL,
    created_at      DATETIME,
    published_at    DATETIME,
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
)
"""

DEAL_ID = UUID("11111111-1111-1111-1111-111111111111")
ORG_ID = UUID("33333333-3333-3333-3333-333333333333")
SYSTEM_USER_ID = UUID("5055acf6-e7f2-4b9a-82f7-f19eba6caff6")


@pytest_asyncio.fixture
async def b5_engine(tmp_path):
    automation_db = tmp_path / "gap2b_automation.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/gap2b_main.db", poolclass=NullPool
    )

    @event.listens_for(eng.sync_engine, "connect")
    def _attach_automation(dbapi_conn, _record):  # noqa: ARG001
        dbapi_conn.execute(f"ATTACH DATABASE '{automation_db}' AS automation")

    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=E2E_TABLES))
        await conn.execute(text(OUTBOX_DDL))
    yield eng
    await eng.dispose()


def new_session(eng) -> AsyncSession:
    return AsyncSession(bind=eng, expire_on_commit=False)


def make_event(event_type: str = "sla.breached") -> object:
    from backend.core.integration_event import IntegrationEvent

    payload = {
        "deal_id": str(DEAL_ID),
        "organization_id": str(ORG_ID),
    }
    if event_type == "sla.breached":
        payload.update(
            {
                "sla_id": str(uuid4()),
                "stage_key": "DOCUMENT_COLLECTION",
                "due_date": "2026-07-31",
                "status": "breached",
                "progress": 45.0,
            }
        )
    elif event_type == "compliance.check_failed":
        payload.update(
            {
                "current_status": "DOCUMENT_COLLECTION",
                "target_status": "UNDERWRITING",
                "reasons": ["missing_document"],
            }
        )
    return IntegrationEvent(
        event_id=uuid4(),
        event_type=event_type,
        aggregate_type="Deal",
        aggregate_id=str(DEAL_ID),
        occurred_at=datetime.now(timezone.utc),
        payload=payload,
        metadata={"producer": "test", "correlation_id": "gap2b-test"},
    )


def patch_dedup(consumer) -> tuple:
    return (
        patch.object(consumer._state_repo, "is_processed", return_value=False),
        patch.object(consumer._state_repo, "mark_processed"),
    )


async def count_rows(eng, model) -> int:
    from sqlalchemy import func, select

    async with new_session(eng) as s:
        result = await s.execute(select(func.count()).select_from(model))
        return int(result.scalar_one())


class TestIntegration:
    async def test_sla_breach_full_loop_executes_not_write_only(self, b5_engine) -> None:
        """Consumer ON + complete runtime flags → the B5 adapter persists the
        durable ESCALATION task + attempt AND the existing S6 path EXECUTES it
        (claim → execute → escalation → NotificationRequest). Under a
        production-ready config there is NO write-only mode."""
        # The exact main.py wiring: readiness policy → consumer + builder flags.
        policy = readiness(
            **FULL_CHAIN, AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=True
        ).consumer_policy(ConsumerName.SLA_BREACH)
        assert policy.effective_b5_enabled is True
        assert policy.status.runtime_readiness is ConsumerRuntimeReadiness.READY

        factory = async_sessionmaker(bind=b5_engine, expire_on_commit=False)
        consumer = SLABreachConsumer(
            dsn="postgresql://test:***@localhost/test",
            session_factory=factory,
            b5_enabled=policy.effective_b5_enabled,
            b5_runtime_builder=lambda session: build_sla_breach_b5_adapter(
                session,
                system_user_id=SYSTEM_USER_ID,
                execution_enabled=policy.execution_enabled,
                claiming_enabled=policy.claiming_enabled,
                recovery_enabled=policy.recovery_enabled,
                notification_requests_enabled=policy.notification_requests_enabled,
            ),
            runtime_status=policy.status,
        )

        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            result = await consumer.consume(make_event("sla.breached"))
        assert result.success

        # Durable creation: ESCALATION task + PENDING attempt (1:1).
        async with new_session(b5_engine) as s:
            from sqlalchemy import select

            task = (
                await s.execute(
                    select(AutomationTask).where(AutomationTask.task_type == "ESCALATION")
                )
            ).scalar_one()
            assert task.organization_id == ORG_ID
            assert task.job_key.startswith("task:ESCALATION:")
            attempt = (
                await s.execute(
                    select(AutomationJobExecution).where(
                        AutomationJobExecution.job_key.like("escalation:%")
                    )
                )
            ).scalar_one()
            assert attempt.status == "PENDING"
            assert attempt.organization_id == ORG_ID

        # The existing S6 path (composition execution service) executes it.
        async with new_session(b5_engine) as s:
            composition = build_automation_composition(
                s,
                execution_enabled=True,
                claiming_enabled=True,
                recovery_enabled=True,
                notification_requests_enabled=True,
                system_user_id=SYSTEM_USER_ID,
            )
            now = datetime.now(timezone.utc) + timedelta(minutes=1)
            claims = await composition.execution_service.claim_due(
                10, lease_seconds=300, now=now
            )
            assert len(claims) == 1
            run = await composition.execution_service.execute_claimed_work(claims[0])
            assert run.status == ExecutionRunStatus.SUCCEEDED

        # Terminal state: attempt SUCCEEDED + escalation TRIGGERED + exactly
        # ONE org-scoped NotificationRequest (N4) with NO hardcoded recipient
        # (I28) — and delivery never ran (provider delivery independent).
        async with new_session(b5_engine) as s:
            from sqlalchemy import select

            attempt = (
                await s.execute(
                    select(AutomationJobExecution).where(
                        AutomationJobExecution.job_key.like("escalation:%")
                    )
                )
            ).scalar_one()
            assert attempt.status == "SUCCEEDED"
            escalation = (
                await s.execute(select(AutomationEscalation))
            ).scalar_one()
            assert escalation.status == "TRIGGERED"
            assert escalation.organization_id == ORG_ID
            requests = (await s.execute(select(Notification))).scalars().all()
            assert len(requests) == 1
            request = requests[0]
            assert request.organization_id == ORG_ID
            assert request.user_id is None  # never SYSTEM_USER_ID (I28)
            assert request.status == "pending"  # awaiting delivery (STG-02)
        assert await count_rows(b5_engine, NotificationDeliveryAttempt) == 0

    async def test_sla_breach_rollback_to_legacy_path(self, b5_engine) -> None:
        """Flag OFF (rollback) → the SAME event takes the legacy path: a direct
        notifications row, zero automation rows (M3 single-active-path)."""
        factory = async_sessionmaker(bind=b5_engine, expire_on_commit=False)
        consumer = SLABreachConsumer(
            dsn="postgresql://test:***@localhost/test",
            session_factory=factory,
            b5_enabled=False,  # rollback state
        )
        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            result = await consumer.consume(make_event("sla.breached"))
        assert result.success

        async with new_session(b5_engine) as s:
            from sqlalchemy import select

            notification = (await s.execute(select(Notification))).scalar_one()
            assert notification.notification_type == "sla_breach"
            assert notification.status == "pending"
        assert await count_rows(b5_engine, AutomationTask) == 0
        assert await count_rows(b5_engine, AutomationJobExecution) == 0

    async def test_compliance_synchronous_task_no_deferred_work(self, b5_engine) -> None:
        """Consumer ON (ready — zero runtime deps) → the COMPLIANCE_REVIEW task
        IS the outcome: created synchronously, NO deferred S6 work, NO
        notification (CREATE_TASK only)."""
        factory = async_sessionmaker(bind=b5_engine, expire_on_commit=False)
        consumer = ComplianceCheckConsumer(
            dsn="postgresql://test:***@localhost/test",
            session_factory=factory,
            b5_enabled=True,  # policy: ready with the flag alone
            b5_runtime_builder=lambda session: build_compliance_check_b5_adapter(
                session, system_user_id=SYSTEM_USER_ID
            ),
        )
        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            result = await consumer.consume(make_event("compliance.check_failed"))
        assert result.success

        async with new_session(b5_engine) as s:
            from sqlalchemy import select

            task = (
                await s.execute(
                    select(AutomationTask).where(
                        AutomationTask.task_type == "COMPLIANCE_REVIEW"
                    )
                )
            ).scalar_one()
            assert task.organization_id == ORG_ID
            assert task.job_key.startswith("task:COMPLIANCE_REVIEW:")
        assert await count_rows(b5_engine, AutomationJobExecution) == 0
        assert await count_rows(b5_engine, Notification) == 0
        assert await count_rows(b5_engine, AutomationEscalation) == 0
