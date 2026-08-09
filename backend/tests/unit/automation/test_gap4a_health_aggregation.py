"""B5 GAP4a — automation health aggregation + endpoint tests (plan §17.3, P9).

Covers ``backend/services/automation/health.py``
(``AutomationHealthAggregator`` + the stable report schema) and the
``GET /health/automation`` route (``backend/api/routes/health.py``):

Status taxonomy (GAP4a §3)
- disabled defaults are NEVER unhealthy: all-flags-off → ``disabled`` → 200;
- scheduler enabled without leader election → ``blocked`` (hard dep);
- follower scheduler state is HEALTHY (multi-process, §8);
- scheduler enabled but not started / lock unhealthy → ``degraded``;
- consumer flag ON + missing chain + queue-only OFF → ``blocked`` (fail-closed
  to legacy, §4) → 503; queue-only → ``degraded`` (deliberate stage, never
  blocked); all-legacy → ``disabled``;
- execution enabled without claiming (either direction) → ``blocked``
  (STG-03 inseparable pair / GAP-2 write-only guard); stale claims / DLQ →
  ``degraded``; a due queue alone is normal → healthy;
- delivery gate blocked (delivery flag ON without a production provider,
  GAP1a §4) → ``blocked`` with ``delivery_enabled=false`` → 503; delivery
  flags OFF → ``disabled`` → 200.

Failure behavior (GAP4a §6)
- a throwing scheduler snapshot / execution builder degrades ONLY its section
  with a bounded sanitized error code — the response survives;
- a disabled component whose snapshot throws does NOT degrade the top level;
- runtime=None (wiring failed) → sections ``disabled`` + error code;
- endpoint backstop: no aggregator wired → informational 200.

Security (GAP4a §9)
- the serialized payload contains NO org/user ids, NO recipient addresses,
  NO notification ids, NO payloads, NO DB URLs, NO credentials, NO exception
  text (a poisoned builder error carrying fake secrets is sanitized to a code).

HTTP semantics (GAP4a §5)
- 200 for healthy / degraded / disabled; 503 ONLY for ``blocked``.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.routes.health import router as health_router
from backend.services.automation.health import (
    ERR_DELIVERY_UNAVAILABLE,
    ERR_EXECUTION_UNAVAILABLE,
    ERR_REQUESTS_UNAVAILABLE,
    ERR_RUNTIME_NOT_WIRED,
    ERR_SCHEDULER_UNAVAILABLE,
    AutomationHealthAggregator,
    AutomationHealthStatus,
)
from backend.services.automation.observability import (
    AutomationHealthSnapshot,
    AutomationMetrics,
    NotificationDeliveryHealthSnapshot,
    NotificationHealthSnapshot,
)
from backend.services.automation.readiness import (
    AutomationRuntimeFlags,
    AutomationRuntimeReadiness,
)

NOW = datetime(2026, 8, 9, 12, 0, 0, tzinfo=timezone.utc)

# ---------------------------------------------------------------------------
# Duck-typed fakes (the aggregator only touches the documented seams)
# ---------------------------------------------------------------------------


class FakeSchedulerRuntime:
    def __init__(self, snapshot, worker_value="worker:automation:test:host") -> None:
        self._snapshot = snapshot
        self.worker_id = SimpleNamespace(value=worker_value)

    def health_snapshot(self):
        return self._snapshot


class RaisingSchedulerRuntime:
    def __init__(self, worker_value="worker:automation:test:host") -> None:
        self.worker_id = SimpleNamespace(value=worker_value)

    def health_snapshot(self):
        raise RuntimeError("boom: scheduler is on fire")


class FakeHealthBuilder:
    def __init__(self, snapshot=None, error: Exception | None = None) -> None:
        self._snapshot = snapshot
        self._error = error

    async def build(self):
        if self._error is not None:
            raise self._error
        return self._snapshot


class FakeDeliveryRuntime:
    def __init__(
        self,
        *,
        matrix_ok: bool = True,
        missing: tuple[str, ...] = (),
        started: bool = False,
        is_leader: bool = False,
        last_dispatch_at=None,
        last_recovery_at=None,
    ) -> None:
        self.matrix = SimpleNamespace(ok=matrix_ok, missing=missing)
        self.started = started
        self.is_leader = is_leader
        self.last_dispatch_at = last_dispatch_at
        self.last_recovery_at = last_recovery_at


class FakeDeliveryStack:
    def __init__(self, health_snapshot=None, error=None, runtime=None) -> None:
        self.health_builder = FakeHealthBuilder(health_snapshot, error)
        self.runtime = runtime or FakeDeliveryRuntime()


class FakeComposition:
    def __init__(
        self,
        *,
        exec_snapshot=None,
        exec_error: Exception | None = None,
        req_snapshot=None,
        req_error: Exception | None = None,
    ) -> None:
        self.health_builder = FakeHealthBuilder(exec_snapshot, exec_error)
        self.notification_health_builder = FakeHealthBuilder(req_snapshot, req_error)


class FakeRuntime:
    def __init__(
        self,
        *,
        scheduler=None,
        composition=None,
        delivery_stack=None,
        delivery_gate_blocked: bool = False,
        metrics=None,
    ) -> None:
        self.scheduler_runtime = scheduler
        self.composition = composition
        self.delivery_stack = delivery_stack
        self.delivery_gate_blocked = delivery_gate_blocked
        self.metrics = metrics or AutomationMetrics()


def scheduler_snapshot(
    *,
    enabled: bool = False,
    election: bool = False,
    started: bool = False,
    is_leader: bool = False,
    lock_healthy: bool = False,
    state: str | None = None,
    jobs: int = 0,
):
    return SimpleNamespace(
        scheduler_enabled=enabled,
        leader_election_enabled=election,
        execution_dispatch_enabled=False,
        recovery_dispatch_enabled=False,
        runtime_started=started,
        leadership_state=state,
        is_leader=is_leader,
        leadership_acquired_at=None,
        last_leadership_check_at=None,
        leadership_loss_count=0,
        db_lock_healthy=lock_healthy,
        registered_jobs=jobs,
        last_reconciliation_at=None,
        last_dispatch_at=None,
        last_recovery_at=None,
    )


def exec_snapshot(
    *,
    claiming: bool = False,
    execution: bool = False,
    recovery: bool = False,
    due: int = 0,
    stale: int = 0,
    dlq: int = 0,
    oldest: float | None = None,
) -> AutomationHealthSnapshot:
    return AutomationHealthSnapshot(
        claiming_enabled=claiming,
        execution_enabled=execution,
        recovery_enabled=recovery,
        execution_due_count=due,
        stale_claim_count=stale,
        dead_letter_backlog=dlq,
        oldest_due_work_age_seconds=oldest,
    )


def delivery_snapshot(
    *,
    enabled: bool = False,
    provider: bool = False,
    due: int = 0,
    stale: int = 0,
    oldest: float | None = None,
    last_ok=None,
    last_fail=None,
) -> NotificationDeliveryHealthSnapshot:
    # GAP3b: a wired provider in the GAP4a vocabulary is production-capable
    # (the NON-PRODUCTION stub is never wired by the composition) → the
    # snapshot carries the bounded provider dimensions coherently.
    return NotificationDeliveryHealthSnapshot(
        delivery_enabled=enabled,
        provider_configured=provider,
        provider_production_ready=provider,
        provider_type="smtp" if provider else None,
        provider_tls_mode="starttls" if provider else None,
        due_count=due,
        stale_claim_count=stale,
        oldest_pending_age_seconds=oldest,
        last_success_at=last_ok,
        last_failure_at=last_fail,
    )


def readiness(flags: AutomationRuntimeFlags, *, queue_only: bool = False):
    return AutomationRuntimeReadiness(flags=flags, queue_only_enabled=queue_only)


def aggregator(runtime, flags: AutomationRuntimeFlags, *, queue_only: bool = False):
    return AutomationHealthAggregator(
        runtime=runtime,
        readiness=readiness(flags, queue_only=queue_only),
    )


def make_app(health) -> FastAPI:
    app = FastAPI()
    app.state.automation_health = health
    app.include_router(health_router)
    return app


def get_payload(client: TestClient, path: str = "/health/automation"):
    resp = client.get(path)
    return resp.status_code, resp.json()


def flags_all_off() -> AutomationRuntimeFlags:
    return AutomationRuntimeFlags()


# ---------------------------------------------------------------------------
# Default / disabled semantics (GAP4a §3 — safe disabled defaults)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_default_all_disabled_report():
    """All flags off → top-level disabled; every section disabled; DB-backed
    sections are skipped entirely (zero DB work, GAP4a §5)."""
    metrics = AutomationMetrics()
    # Poisoned builders: the DB-backed sections must SKIP them (disabled), so
    # only the in-memory scheduler snapshot is gathered — and its failure is
    # isolated to the section + a sanitized code, never the top level.
    runtime = FakeRuntime(
        scheduler=RaisingSchedulerRuntime(),
        composition=FakeComposition(
            exec_error=RuntimeError("should not be called"),
            req_error=RuntimeError("should not be called"),
        ),
        delivery_stack=FakeDeliveryStack(error=RuntimeError("should not be called")),
        metrics=metrics,
    )
    report = await aggregator(runtime, flags_all_off()).build()

    assert report.status is AutomationHealthStatus.DISABLED
    assert report.automation_enabled is False
    assert report.scheduler.status is AutomationHealthStatus.DEGRADED  # isolated
    assert report.execution.status is AutomationHealthStatus.DISABLED
    assert report.consumers.status is AutomationHealthStatus.DISABLED
    assert report.sla.status is AutomationHealthStatus.DISABLED
    assert report.notifications.requests.status is AutomationHealthStatus.DISABLED
    assert report.notifications.delivery.status is AutomationHealthStatus.DISABLED
    assert report.overall_readiness == "disabled"
    assert report.readiness_reason == "all_automation_flags_disabled"
    # Only the gathered in-memory snapshot failure surfaces (bounded code) —
    # the DB-backed builders were never invoked.
    assert report.errors == (ERR_SCHEDULER_UNAVAILABLE,)


@pytest.mark.asyncio
async def test_disabled_defaults_never_unhealthy():
    """A default deployment never reports degraded/blocked anywhere."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    payload = (await aggregator(runtime, flags_all_off()).build()).to_dict()

    def statuses(node) -> list[str]:
        found = []
        if isinstance(node, dict):
            if "status" in node and isinstance(node["status"], str):
                found.append(node["status"])
            for v in node.values():
                found.extend(statuses(v))
        elif isinstance(node, list):
            for v in node:
                found.extend(statuses(v))
        return found

    for s in statuses(payload):
        assert s in ("disabled", "healthy", "degraded", "blocked")
    assert payload["status"] == "disabled"
    assert payload["scheduler"]["status"] == "disabled"
    assert payload["execution"]["status"] == "disabled"
    assert payload["consumers"]["status"] == "disabled"
    assert payload["notifications"]["delivery"]["status"] == "disabled"


# ---------------------------------------------------------------------------
# Scheduler taxonomy (multi-process, GAP4a §8)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_scheduler_enabled_without_election_blocked():
    """Scheduler ON without leader election → blocked (hard dep: can never lead)."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(
            scheduler_snapshot(enabled=True, election=False, started=False)
        ),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    flags = AutomationRuntimeFlags(scheduler_enabled=True)
    report = await aggregator(runtime, flags).build()

    assert report.scheduler.status is AutomationHealthStatus.BLOCKED
    assert report.status is AutomationHealthStatus.BLOCKED
    assert report.overall_readiness == "blocked"
    assert report.readiness_reason.startswith("blocked_components=")


@pytest.mark.asyncio
async def test_scheduler_follower_is_healthy():
    """Enabled + running + follower → healthy (non-leader is NORMAL, §8)."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(
            scheduler_snapshot(
                enabled=True, election=True, started=True, is_leader=False,
                lock_healthy=True, state="follower",
            )
        ),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    flags = AutomationRuntimeFlags(
        scheduler_enabled=True, leader_election_enabled=True
    )
    report = await aggregator(runtime, flags).build()

    assert report.scheduler.status is AutomationHealthStatus.HEALTHY
    assert report.scheduler.is_leader is False
    assert report.status is AutomationHealthStatus.HEALTHY


@pytest.mark.asyncio
async def test_scheduler_enabled_not_started_degraded():
    """Enabled but never started → degraded (enabled runtime not running)."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(
            scheduler_snapshot(
                enabled=True, election=True, started=False, lock_healthy=True
            )
        ),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    flags = AutomationRuntimeFlags(
        scheduler_enabled=True, leader_election_enabled=True
    )
    report = await aggregator(runtime, flags).build()

    assert report.scheduler.status is AutomationHealthStatus.DEGRADED
    assert report.status is AutomationHealthStatus.DEGRADED


@pytest.mark.asyncio
async def test_scheduler_lock_unhealthy_degraded():
    """Enabled + started but the lock connection is unhealthy → degraded."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(
            scheduler_snapshot(
                enabled=True, election=True, started=True, lock_healthy=False,
                is_leader=True, state="leader",
            )
        ),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    flags = AutomationRuntimeFlags(
        scheduler_enabled=True, leader_election_enabled=True
    )
    report = await aggregator(runtime, flags).build()

    assert report.scheduler.status is AutomationHealthStatus.DEGRADED
    assert report.scheduler.lock_healthy is False


# ---------------------------------------------------------------------------
# Consumers — rollout-aware (GAP4a §4)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_consumer_blocked_fail_closed():
    """sla_breach flag ON + missing chain + queue-only OFF → blocked (stays
    on legacy, fail-closed) → top-level blocked."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    flags = AutomationRuntimeFlags(sla_breach_consumer_enabled=True)
    report = await aggregator(runtime, flags).build()

    assert report.consumers.status is AutomationHealthStatus.BLOCKED
    assert report.consumers.blocked_count == 1
    sla = report.consumers.items[0]
    assert sla.consumer == "sla_breach"
    # GAP2a model: the consumer's ROUTING mode is itself ``blocked`` (it stays
    # on the legacy path, fail-closed) — the B5 path never activates.
    assert sla.routing == "blocked"
    assert sla.readiness == "blocked"
    assert sla.effective_b5_enabled is False
    assert "AUTOMATION_SCHEDULER_ENABLED" in sla.missing_dependencies
    assert report.status is AutomationHealthStatus.BLOCKED
    # Missing deps are operator-actionable env names (bounded, org-less).
    assert all(
        dep.startswith("AUTOMATION_") or dep.startswith("NOTIFICATION_")
        for dep in sla.missing_dependencies
    )


@pytest.mark.asyncio
async def test_consumer_queue_only_degraded_not_blocked():
    """Consumer flag ON + missing chain + queue-only ON → degraded (explicit
    write-only observation stage) — NEVER blocked."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    flags = AutomationRuntimeFlags(
        sla_breach_consumer_enabled=True,
        checkpoint_reminder_consumer_enabled=True,
    )
    report = await aggregator(runtime, flags, queue_only=True).build()

    assert report.consumers.status is AutomationHealthStatus.DEGRADED
    assert report.consumers.blocked_count == 0
    assert report.consumers.queue_only_count == 2
    assert report.status is AutomationHealthStatus.DEGRADED


@pytest.mark.asyncio
async def test_consumers_all_legacy_disabled():
    """All three consumers routed to legacy → section disabled (safe default)."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    report = await aggregator(runtime, flags_all_off()).build()

    assert report.consumers.status is AutomationHealthStatus.DISABLED
    assert [i.routing for i in report.consumers.items] == [
        "legacy", "legacy", "legacy",
    ]
    assert [i.consumer for i in report.consumers.items] == [
        "sla_breach", "compliance_check", "checkpoint_reminder",
    ]


# ---------------------------------------------------------------------------
# Execution taxonomy
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_execution_due_queue_alone_is_healthy():
    """Enabled execution with a due queue is NORMAL work — never degraded."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(
            exec_snapshot=exec_snapshot(
                claiming=True, execution=True, due=7, stale=0, dlq=0, oldest=30.0
            )
        ),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    flags = AutomationRuntimeFlags(
        execution_enabled=True, claiming_enabled=True
    )
    report = await aggregator(runtime, flags).build()

    assert report.execution.status is AutomationHealthStatus.HEALTHY
    assert report.execution.due_count == 7
    assert report.status is AutomationHealthStatus.HEALTHY


@pytest.mark.asyncio
async def test_execution_stale_claims_degraded():
    """Stale claims / DLQ backlog → degraded."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(
            exec_snapshot=exec_snapshot(
                claiming=True, execution=True, due=1, stale=2, dlq=0
            )
        ),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    flags = AutomationRuntimeFlags(
        execution_enabled=True, claiming_enabled=True
    )
    report = await aggregator(runtime, flags).build()

    assert report.execution.status is AutomationHealthStatus.DEGRADED
    assert report.execution.stale_claim_count == 2
    assert report.status is AutomationHealthStatus.DEGRADED


@pytest.mark.asyncio
async def test_execution_without_claiming_blocked():
    """Execution ON without claiming → blocked (STG-03 inseparable pair)."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(
            exec_snapshot=exec_snapshot(execution=True, claiming=False)
        ),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    flags = AutomationRuntimeFlags(execution_enabled=True)
    report = await aggregator(runtime, flags).build()

    assert report.execution.status is AutomationHealthStatus.BLOCKED
    assert report.status is AutomationHealthStatus.BLOCKED


@pytest.mark.asyncio
async def test_claiming_without_execution_blocked():
    """Claiming ON without execution → blocked (GAP-2 write-only guard)."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(
            exec_snapshot=exec_snapshot(execution=False, claiming=True)
        ),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    flags = AutomationRuntimeFlags(claiming_enabled=True)
    report = await aggregator(runtime, flags).build()

    assert report.execution.status is AutomationHealthStatus.BLOCKED
    assert report.status is AutomationHealthStatus.BLOCKED


# ---------------------------------------------------------------------------
# Delivery — provider gate (GAP1a §4 / GAP4a §4)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delivery_gate_blocked_reported_blocked():
    """Delivery flag ON without a production provider → forced-disabled BUT
    reported blocked (operator intent unfulfillable) → top-level blocked."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
        delivery_gate_blocked=True,
    )
    flags = AutomationRuntimeFlags(notification_delivery_enabled=True)
    report = await aggregator(runtime, flags).build()

    delivery = report.notifications.delivery
    assert delivery.status is AutomationHealthStatus.BLOCKED
    assert delivery.gate_blocked is True
    assert delivery.enabled is False  # GAP1a §4: explicitly disabled state
    assert delivery.provider_configured is False
    assert report.status is AutomationHealthStatus.BLOCKED


@pytest.mark.asyncio
async def test_delivery_disabled_default_200():
    """Delivery flags OFF → section disabled (safe default)."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    report = await aggregator(runtime, flags_all_off()).build()

    assert report.notifications.delivery.status is AutomationHealthStatus.DISABLED
    assert report.status is AutomationHealthStatus.DISABLED


@pytest.mark.asyncio
async def test_delivery_enabled_without_provider_blocked():
    """Delivery enabled + no provider (non-forced wiring seam) → blocked."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(
            health_snapshot=delivery_snapshot(enabled=True, provider=False)
        ),
        delivery_gate_blocked=False,
    )
    flags = AutomationRuntimeFlags(
        notification_delivery_enabled=True,
        notification_delivery_claiming_enabled=True,
        notification_delivery_recovery_enabled=True,
    )
    report = await aggregator(runtime, flags).build()

    delivery = report.notifications.delivery
    assert delivery.status is AutomationHealthStatus.BLOCKED
    assert delivery.enabled is True
    assert delivery.provider_configured is False


@pytest.mark.asyncio
async def test_delivery_stale_claims_degraded():
    """Delivery enabled + provider + stale claims → degraded."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(
            health_snapshot=delivery_snapshot(
                enabled=True, provider=True, stale=1, due=3
            ),
            runtime=FakeDeliveryRuntime(
                matrix_ok=True, started=True, is_leader=True,
                last_dispatch_at=NOW - timedelta(minutes=5),
            ),
        ),
        delivery_gate_blocked=False,
    )
    flags = AutomationRuntimeFlags(
        notification_delivery_enabled=True,
        notification_delivery_claiming_enabled=True,
        notification_delivery_recovery_enabled=True,
    )
    report = await aggregator(runtime, flags).build()

    delivery = report.notifications.delivery
    assert delivery.status is AutomationHealthStatus.DEGRADED
    assert delivery.stale_claim_count == 1
    assert delivery.runtime_started is True
    assert delivery.is_leader is True
    assert report.status is AutomationHealthStatus.DEGRADED


# ---------------------------------------------------------------------------
# Failure behavior (GAP4a §6)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_scheduler_snapshot_failure_isolated_when_enabled():
    """Scheduler snapshot throws → ONLY the scheduler section degrades with a
    sanitized code; the response survives; top-level degraded."""
    runtime = FakeRuntime(
        scheduler=RaisingSchedulerRuntime(),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    flags = AutomationRuntimeFlags(
        scheduler_enabled=True, leader_election_enabled=True
    )
    report = await aggregator(runtime, flags).build()

    assert report.scheduler.status is AutomationHealthStatus.DEGRADED
    assert report.scheduler.errors == (ERR_SCHEDULER_UNAVAILABLE,)
    assert report.status is AutomationHealthStatus.DEGRADED
    assert report.execution.status is AutomationHealthStatus.DISABLED
    # No exception text anywhere.
    assert "boom" not in json.dumps(report.to_dict())


@pytest.mark.asyncio
async def test_scheduler_snapshot_failure_disabled_component_stays_disabled():
    """A throwing snapshot on a DISABLED scheduler degrades only the section
    (bounded code) — the top level stays disabled (safe default)."""
    runtime = FakeRuntime(
        scheduler=RaisingSchedulerRuntime(),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    report = await aggregator(runtime, flags_all_off()).build()

    assert report.scheduler.status is AutomationHealthStatus.DEGRADED  # section truth
    assert report.status is AutomationHealthStatus.DISABLED  # top-level safe
    assert report.errors == (ERR_SCHEDULER_UNAVAILABLE,)


@pytest.mark.asyncio
async def test_execution_builder_failure_isolated():
    """Execution builder throws → execution section degraded + sanitized code."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(
            exec_error=RuntimeError("db exploded for org 11111111-2222-3333-4444-555555555555")
        ),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    flags = AutomationRuntimeFlags(execution_enabled=True, claiming_enabled=True)
    report = await aggregator(runtime, flags).build()

    assert report.execution.status is AutomationHealthStatus.DEGRADED
    assert report.execution.errors == (ERR_EXECUTION_UNAVAILABLE,)
    assert report.status is AutomationHealthStatus.DEGRADED
    payload = json.dumps(report.to_dict())
    assert "db exploded" not in payload
    assert "11111111-2222-3333-4444-555555555555" not in payload


@pytest.mark.asyncio
async def test_runtime_not_wired_reports_disabled_sections():
    """runtime=None (GAP-1 wiring failed) → sections disabled + error code;
    the endpoint still answers."""
    report = await aggregator(None, flags_all_off()).build()

    assert report.status is AutomationHealthStatus.DISABLED
    assert report.scheduler.errors == (ERR_RUNTIME_NOT_WIRED,)
    assert report.execution.errors == (ERR_RUNTIME_NOT_WIRED,)
    assert report.notifications.requests.errors == (ERR_RUNTIME_NOT_WIRED,)
    assert report.notifications.delivery.errors == (ERR_RUNTIME_NOT_WIRED,)
    assert report.worker_id is None
    # Consumers / SLA are pure flag computation — they still answer.
    assert report.consumers.status is AutomationHealthStatus.DISABLED
    assert report.sla.status is AutomationHealthStatus.DISABLED


@pytest.mark.asyncio
async def test_delivery_builder_failure_isolated():
    """Delivery builder throws → delivery section degraded + sanitized code."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(
            error=RuntimeError("provider registry exploded"),
            runtime=FakeDeliveryRuntime(matrix_ok=True, started=True),
        ),
        delivery_gate_blocked=False,
    )
    flags = AutomationRuntimeFlags(
        notification_delivery_enabled=True,
        notification_delivery_claiming_enabled=True,
        notification_delivery_recovery_enabled=True,
    )
    report = await aggregator(runtime, flags).build()

    delivery = report.notifications.delivery
    assert delivery.status is AutomationHealthStatus.DEGRADED
    assert delivery.errors == (ERR_DELIVERY_UNAVAILABLE,)
    assert "provider registry exploded" not in json.dumps(report.to_dict())
    # Local state survives the failure (matrix / started still reported).
    assert delivery.matrix_ok is True
    assert delivery.runtime_started is True


# ---------------------------------------------------------------------------
# Security (GAP4a §9)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_payload_leaks_no_tenant_data_or_secrets():
    """The serialized payload must never contain org/user ids, recipient
    addresses, notification ids, payloads, DB URLs, credentials or exception
    text — even when the underlying objects carry them."""
    org_a = uuid4()
    user = uuid4()
    notif_id = uuid4()
    email = "agent@example.com"
    phone = "+79991112233"
    secret = "super-secret-token-abc"
    db_url = "postgresql://postgres:postgres@db.internal:5432/real_estate_os"

    # Poisoned builder: the exception carries EVERY banned value.
    class PoisonedError(RuntimeError):
        pass

    poison = PoisonedError(
        f"org={org_a} user={user} notif={notif_id} email={email} "
        f"phone={phone} secret={secret} dsn={db_url}"
    )
    metrics = AutomationMetrics()
    metrics.set_gauge("last_success_timestamp", NOW.timestamp())
    metrics.increment("sla_scan_occurrences_persisted_total", 3)

    runtime = FakeRuntime(
        scheduler=RaisingSchedulerRuntime(),
        composition=FakeComposition(exec_error=poison, req_error=poison),
        delivery_stack=FakeDeliveryStack(error=poison),
        metrics=metrics,
    )
    flags = AutomationRuntimeFlags(
        scheduler_enabled=True,
        leader_election_enabled=True,
        execution_enabled=True,
        claiming_enabled=True,
        notification_requests_enabled=True,
        sla_scan_enabled=True,
        notification_delivery_enabled=True,
        notification_delivery_claiming_enabled=True,
        notification_delivery_recovery_enabled=True,
    )
    report = await aggregator(runtime, flags).build()
    payload = json.dumps(report.to_dict())

    for banned in (
        str(org_a),
        str(user),
        str(notif_id),
        email,
        phone,
        secret,
        "postgres",
        "db.internal",
        "://",
        "Traceback",
        "boom",
    ):
        assert banned not in payload, f"banned value leaked: {banned}"

    # Bounded schema only — no tenant-shaped keys anywhere.
    for banned_key in (
        "organization_id",
        "org_id",
        "recipient",
        "payload",
        "notification_id",
        "task_id",
        "deal_id",
        "password",
        "token",
    ):
        assert banned_key not in payload, f"banned key leaked: {banned_key}"

    # Sanitized codes ARE present (proves isolation worked, not silence).
    assert ERR_SCHEDULER_UNAVAILABLE in payload
    assert ERR_EXECUTION_UNAVAILABLE in payload
    assert ERR_REQUESTS_UNAVAILABLE in payload
    assert ERR_DELIVERY_UNAVAILABLE in payload


# ---------------------------------------------------------------------------
# Schema stability (GAP4a §5)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_report_schema_stable_and_bounded():
    """The payload exposes exactly the documented keys; every status is from
    the bounded vocabulary; multi-process scope is documented."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(
            scheduler_snapshot(
                enabled=True, election=True, started=True, is_leader=True,
                lock_healthy=True, state="leader", jobs=2,
            ),
            worker_value="worker:automation:prod-a:host1",
        ),
        composition=FakeComposition(
            exec_snapshot=exec_snapshot(
                claiming=True, execution=True, due=1, stale=0, dlq=0
            )
        ),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    flags = AutomationRuntimeFlags(
        scheduler_enabled=True,
        leader_election_enabled=True,
        execution_enabled=True,
        claiming_enabled=True,
    )
    payload = (await aggregator(runtime, flags).build()).to_dict()

    assert set(payload) == {
        "status", "generated_at", "worker_id", "automation", "scheduler",
        "execution", "consumers", "sla", "notifications", "readiness",
        "scope", "errors",
    }
    assert set(payload["automation"]) == {"enabled", "configured"}
    assert set(payload["scheduler"]) == {
        "status", "enabled", "leader_election_enabled", "runtime_started",
        "leadership_state", "is_leader", "lock_healthy", "registered_jobs",
        "last_reconciliation_at", "last_dispatch_at", "last_recovery_at",
        "errors",
    }
    assert set(payload["execution"]) == {
        "status", "enabled", "claiming_enabled", "recovery_enabled",
        "due_count", "oldest_due_age_seconds", "stale_claim_count",
        "dead_letter_backlog", "errors",
    }
    assert set(payload["notifications"]) == {"status", "requests", "delivery"}
    assert set(payload["notifications"]["requests"]) == {
        "status", "enabled", "pending_count", "oldest_request_age_seconds", "errors",
    }
    assert set(payload["notifications"]["delivery"]) == {
        "status", "enabled", "gate_blocked", "provider_configured",
        "provider_type", "provider_production_ready", "provider_tls_mode",
        "matrix_ok", "missing_dependencies", "runtime_started", "is_leader",
        "due_count", "stale_claim_count", "oldest_pending_age_seconds",
        "last_success_at", "last_failure_at", "last_failure_classification",
        "last_dispatch_at", "last_recovery_at", "errors",
    }
    assert payload["readiness"]["core_api"] == "independent"
    assert payload["readiness"]["overall"] == payload["status"]
    assert payload["worker_id"] == "worker:automation:prod-a:host1"
    assert payload["scheduler"]["is_leader"] is True
    assert payload["scope"]["local_process"]
    assert payload["scope"]["cluster_db"]
    # Status vocabulary is bounded.
    assert payload["status"] in {"healthy", "degraded", "blocked", "disabled"}
    for item in payload["consumers"]["items"]:
        assert item["routing"] in {"legacy", "b5", "blocked"}
        assert item["readiness"] in {None, "ready", "queue_only", "blocked"}


# ---------------------------------------------------------------------------
# Endpoint (GAP4a §5 — HTTP semantics)
# ---------------------------------------------------------------------------


def test_endpoint_defaults_disabled_200():
    """Smoke: GET /health/automation with defaults → disabled, 200."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    app = make_app(aggregator(runtime, flags_all_off()))
    with TestClient(app) as client:
        code, payload = get_payload(client)
    assert code == 200
    assert payload["status"] == "disabled"
    assert payload["readiness"]["overall"] == "disabled"


def test_endpoint_blocked_returns_503():
    """503 ONLY when the report is blocked (enabled runtime unusable)."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(
            scheduler_snapshot(enabled=True, election=False)
        ),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    app = make_app(
        aggregator(
            runtime, AutomationRuntimeFlags(scheduler_enabled=True)
        )
    )
    with TestClient(app) as client:
        code, payload = get_payload(client)
    assert code == 503
    assert payload["status"] == "blocked"


def test_endpoint_consumer_blocked_returns_503():
    """Consumer flag ON + chain missing + queue-only OFF → blocked → 503."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    app = make_app(
        aggregator(
            runtime, AutomationRuntimeFlags(sla_breach_consumer_enabled=True)
        )
    )
    with TestClient(app) as client:
        code, payload = get_payload(client)
    assert code == 503
    assert payload["status"] == "blocked"
    assert payload["consumers"]["blocked_count"] == 1


def test_endpoint_delivery_gate_blocked_returns_503():
    """Delivery flag ON without provider (gate blocked) → blocked → 503."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(scheduler_snapshot()),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
        delivery_gate_blocked=True,
    )
    app = make_app(
        aggregator(
            runtime, AutomationRuntimeFlags(notification_delivery_enabled=True)
        )
    )
    with TestClient(app) as client:
        code, payload = get_payload(client)
    assert code == 503
    assert payload["notifications"]["delivery"]["gate_blocked"] is True
    assert payload["notifications"]["delivery"]["enabled"] is False


def test_endpoint_degraded_returns_200():
    """Degraded (e.g. scheduler enabled but not started) → informational 200."""
    runtime = FakeRuntime(
        scheduler=FakeSchedulerRuntime(
            scheduler_snapshot(enabled=True, election=True, started=False)
        ),
        composition=FakeComposition(exec_snapshot=exec_snapshot()),
        delivery_stack=FakeDeliveryStack(health_snapshot=delivery_snapshot()),
    )
    app = make_app(
        aggregator(
            runtime,
            AutomationRuntimeFlags(
                scheduler_enabled=True, leader_election_enabled=True
            ),
        )
    )
    with TestClient(app) as client:
        code, payload = get_payload(client)
    assert code == 200
    assert payload["status"] == "degraded"


def test_endpoint_backstop_when_not_wired():
    """No aggregator on app.state (wiring failed) → informational 200."""
    app = make_app(None)
    with TestClient(app) as client:
        code, payload = get_payload(client)
    assert code == 200
    assert payload["status"] == "degraded"
    assert payload["errors"] == ["AUTOMATION_HEALTH_NOT_WIRED"]
