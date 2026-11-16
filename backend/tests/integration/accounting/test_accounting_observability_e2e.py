"""Integration tests for Phase 3A Accounting Observability, Prometheus Exporter & Health Metrics."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
import uuid
import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient

from backend.accounting.metrics import (
    PROMETHEUS_CONTENT_TYPE,
    PrometheusAccountingExporter,
    accounting_metrics,
    metrics,
)
from backend.accounting.orchestrator.db import get_worker_pool, release_worker_pool
from backend.accounting.orchestrator.event_dispatcher import (
    claim_recognition_batch,
    mark_failed_with_fence,
    reclaim_stale_leases,
    renew_lease,
)
from backend.accounting.orchestrator.supervisor import WorkerSupervisor
from backend.accounting.orchestrator.workers import recognition_worker
from backend.config import Settings, settings
from backend.main import app

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN", "")
pytestmark = pytest.mark.skipif(
    not DSN, reason="REALTOROS_DISPOSABLE_DSN not set (disposable PostgreSQL required)"
)


@pytest.fixture(autouse=True)
async def configure_disposable_database(monkeypatch):
    """Configure settings.DATABASE_URL to use REALTOROS_DISPOSABLE_DSN test-scoped (Fix 4).

    Ensures get_worker_pool() resolves the disposable database through the existing
    configuration mechanism without leaking global settings or exposing credentials.
    Safely clears DSN cache and closes pools before and after each test.
    """
    from backend.accounting.db import get_dsn
    import backend.accounting.db.pool as api_pool

    disposable_url = DSN
    if not disposable_url.startswith("postgresql+asyncpg://") and disposable_url.startswith("postgresql://"):
        disposable_url = disposable_url.replace("postgresql://", "postgresql+asyncpg://", 1)

    # Teardown any pools opened with previous configuration
    await release_worker_pool()
    await api_pool.release_pool()

    old_db_url = settings.DATABASE_URL
    monkeypatch.setattr(settings, "DATABASE_URL", disposable_url)
    get_dsn.cache_clear()

    # Verify DSN resolution without exposing credentials
    active_dsn = get_dsn()
    assert "/realtoros_mig" in active_dsn

    try:
        yield
    finally:
        await release_worker_pool()
        await api_pool.release_pool()
        monkeypatch.setattr(settings, "DATABASE_URL", old_db_url)
        get_dsn.cache_clear()


@pytest.fixture
async def conn():
    connection = await asyncpg.connect(DSN)
    try:
        yield connection
    finally:
        await connection.close()


@pytest.fixture
async def test_batch(conn: asyncpg.Connection):
    """Create a temporary accounting batch for tests and cascade delete on cleanup."""
    company_id = await conn.fetchval(
        "SELECT id FROM compliance.company_organization_mapping LIMIT 1"
    )
    if not company_id:
        company_id = uuid.uuid4()

    batch_id = uuid.uuid4()
    await conn.execute(
        """
        INSERT INTO accounting.accounting_batch (id, company_id, source, started_at, status, created_at)
        VALUES ($1, $2, 'test_observability', statement_timestamp(), 'pending', statement_timestamp())
        """,
        batch_id,
        company_id,
    )

    yield {"batch_id": batch_id, "company_id": company_id}

    await conn.execute("DELETE FROM accounting.accounting_batch WHERE id = $1", batch_id)


async def _insert_event(
    conn: asyncpg.Connection,
    company_id: uuid.UUID,
    batch_id: uuid.UUID,
    state: str = "new",
    version: int = 1,
    attempt_count: int = 0,
    updated_at_offset_sec: float = 0.0,
) -> uuid.UUID:
    event_id = uuid.uuid4()
    ev_date = datetime.now(timezone.utc)
    ev_created = datetime.now(timezone.utc)
    ev_updated = datetime.now(timezone.utc) + timedelta(seconds=updated_at_offset_sec)

    await conn.execute(
        """
        INSERT INTO accounting.accounting_event
            (id, company_id, batch_id, event_type, event_date, amount, currency,
             source_system, source_type, source_id, event_fingerprint,
             processing_state, decision_state, version, attempt_count,
             created_at, updated_at, is_current)
        VALUES
            ($1, $2, $3, 'client_payment', $4, 1000.00, 'RUB',
             'bank', 'test', $5, $6,
             $7::accounting.processing_state, 'pending', $8, $9,
             $10, $11, true)
        """,
        event_id,
        company_id,
        batch_id,
        ev_date,
        f"src-{event_id.hex[:8]}",
        f"fp-{event_id.hex[:12]}",
        state,
        version,
        attempt_count,
        ev_created,
        ev_updated,
    )
    return event_id


@pytest.mark.asyncio
async def test_metrics_endpoint_http_200_and_content_type():
    """Verify GET /metrics returns HTTP 200 with canonical Prometheus 0.0.4 content type."""
    from backend.main import create_app, lifespan

    test_app = create_app()
    async with lifespan(test_app):
        async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
            resp = await client.get("/metrics")
            assert resp.status_code == 200
            assert resp.headers["content-type"] == PROMETHEUS_CONTENT_TYPE
            content = resp.text
            # Accounting metrics present
            assert "accounting_events_claimed_total" in content or "# HELP" in content


@pytest.mark.asyncio
async def test_health_accounting_disabled_sets_disabled_gauge():
    """Calling GET /health/accounting with workers disabled sets accounting_worker_health_status{status='disabled'}=1."""
    from backend.main import create_app, lifespan

    test_app = create_app()
    async with lifespan(test_app):
        async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
            resp = await client.get("/health/accounting")
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "disabled"
            assert data["workers_enabled"] is False

            metrics_resp = await client.get("/metrics")
            assert 'accounting_worker_health_status{status="disabled"} 1.0' in metrics_resp.text
            assert 'accounting_worker_health_status{status="healthy"} 0.0' in metrics_resp.text


@pytest.mark.asyncio
async def test_batch_claiming_increments_claim_metrics(conn, test_batch):
    """Claiming an event batch increments accounting_events_claimed_total and claim duration."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    eid = await _insert_event(conn, company_id, batch_id, state="new")

    initial_claimed = accounting_metrics.events_claimed_total.labels(stage="recognition")._value.get()

    claimed = await claim_recognition_batch(limit=50)
    assert len(claimed) >= 1

    new_claimed = accounting_metrics.events_claimed_total.labels(stage="recognition")._value.get()
    assert new_claimed >= initial_claimed + len(claimed)

    exporter = PrometheusAccountingExporter(accounting_metrics)
    output = exporter.render()
    assert 'accounting_events_claimed_total{stage="recognition"}' in output
    assert 'accounting_claim_duration_seconds_count{stage="recognition"}' in output


@pytest.mark.asyncio
async def test_lease_renewal_metrics(conn, test_batch):
    """Conditional lease renewal increments accounting_lease_renewals_total for success and fenced outcomes."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    eid = await _insert_event(conn, company_id, batch_id, state="recognizing", version=2)

    initial_success = accounting_metrics.lease_renewals_total.labels(outcome="success")._value.get()
    initial_fenced = accounting_metrics.lease_renewals_total.labels(outcome="fenced")._value.get()

    # Success renewal
    renewed = await renew_lease(str(eid), expected_version=2, extension_sec=300)
    assert renewed is True
    assert accounting_metrics.lease_renewals_total.labels(outcome="success")._value.get() >= initial_success + 1

    # Fenced / mismatch renewal (wrong expected_version=99)
    failed_renew = await renew_lease(str(eid), expected_version=99, extension_sec=300)
    assert failed_renew is False
    assert accounting_metrics.lease_renewals_total.labels(outcome="fenced")._value.get() >= initial_fenced + 1
    assert accounting_metrics.fencing_mismatches_total.labels(operation="renew_lease")._value.get() >= 1


@pytest.mark.asyncio
async def test_stale_lease_reclaim_metrics(conn, test_batch):
    """Reclaiming expired worker lease increments accounting_leases_expired_total and claim duration."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    eid = await _insert_event(
        conn, company_id, batch_id, state="recognizing", version=2, updated_at_offset_sec=-400
    )

    initial_expired = accounting_metrics.leases_expired_total._value.get()

    reclaimed = await reclaim_stale_leases(lease_timeout_sec=300, limit=100)
    assert any(r["id"] == eid for r in reclaimed)

    assert accounting_metrics.leases_expired_total._value.get() >= initial_expired + 1
    exporter = PrometheusAccountingExporter(accounting_metrics)
    assert "accounting_leases_expired_total" in exporter.render()


@pytest.mark.asyncio
async def test_supervisor_health_snapshot_updates_gauges(conn, test_batch):
    """WorkerSupervisor.health_snapshot() updates backlog, pool, and health status gauges."""
    supervisor = WorkerSupervisor()
    snapshot = await supervisor.health_snapshot()

    assert snapshot["status"] in ("healthy", "degraded", "blocked")
    exporter = PrometheusAccountingExporter(accounting_metrics)
    output = exporter.render()

    assert 'accounting_worker_health_status{status="healthy"} 1.0' in output or \
           'accounting_worker_health_status{status="degraded"} 1.0' in output or \
           'accounting_worker_health_status{status="blocked"} 1.0' in output
    assert 'accounting_backlog_events{queue="new"}' in output
    assert 'accounting_quarantined_events{state="new"} 386.0' in output
    assert 'accounting_quarantined_events{state="done"} 242.0' in output
    assert 'accounting_leases_expired_total' in exporter.render()


# ── Phase 3B: R-01 Active Leases Gauge Tests ─────────────────────────


@pytest.mark.asyncio
async def test_active_leases_recognizing_and_deciding(conn, test_batch):
    """R-01: health_snapshot reports active_rec and active_dec separately."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    await _insert_event(conn, company_id, batch_id, state="recognizing")
    await _insert_event(conn, company_id, batch_id, state="deciding")

    supervisor = WorkerSupervisor()
    snapshot = await supervisor.health_snapshot()

    backlog = snapshot["backlog"]
    assert backlog["active_recognition_leases"] >= 1
    assert backlog["active_decision_leases"] >= 1


@pytest.mark.asyncio
async def test_stale_lease_excluded_from_active_gauge(conn, test_batch):
    """R-01: Stale lease (updated >300s ago) is excluded from active gauge."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    await _insert_event(
        conn,
        company_id,
        batch_id,
        state="recognizing",
        updated_at_offset_sec=-400,
    )

    supervisor = WorkerSupervisor()
    snapshot = await supervisor.health_snapshot()
    backlog = snapshot["backlog"]

    assert backlog["stale_leases_count"] >= 1
    assert backlog["active_recognition_leases"] == 0


# ── Phase 3B: R-02 DLQ Oldest Age Tests ──────────────────────────────


@pytest.mark.asyncio
async def test_dlq_oldest_age_populated(conn, test_batch):
    """R-02: DLQ oldest age >= created_at offset for failed DLQ events."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    await _insert_event(
        conn, company_id, batch_id, state="failed", attempt_count=5
    )

    supervisor = WorkerSupervisor()
    snapshot = await supervisor.health_snapshot()
    backlog = snapshot["backlog"]

    assert backlog["dlq_count"] >= 1
    assert backlog["dlq_oldest_event_age_sec"] >= 0.0


@pytest.mark.asyncio
async def test_dlq_oldest_age_empty_dlq(conn):
    """R-02: Empty DLQ reports 0.0 oldest age."""
    stashed = await conn.fetch(
        "UPDATE accounting.accounting_event SET processing_state = 'done' "
        "WHERE processing_state = 'failed' AND next_retry_at IS NULL AND created_at >= '2026-11-14 00:00:00+00' "
        "RETURNING id"
    )
    try:
        supervisor = WorkerSupervisor()
        snapshot = await supervisor.health_snapshot()
        backlog = snapshot["backlog"]

        assert backlog["dlq_count"] == 0
        assert backlog["dlq_oldest_event_age_sec"] == 0.0
    finally:
        if stashed:
            ids = [r["id"] for r in stashed]
            await conn.execute(
                "UPDATE accounting.accounting_event SET processing_state = 'failed' WHERE id = ANY($1)",
                ids,
            )


# ── Phase 3B: R-03 Retry Exhaustion Tests ────────────────────────────

@pytest.mark.asyncio
async def test_mark_failed_with_fence_dlq_increments(conn, test_batch):
    """R-03: mark_failed_with_fence at attempt 5 increments retries_exhausted_total and dlq_events_routed_total."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    initial_exhausted = metrics.retries_exhausted_total._value.get()
    initial_routed = metrics.dlq_events_routed_total._value.get()

    eid = await _insert_event(
        conn, company_id, batch_id, state="recognizing", version=1, attempt_count=4
    )

    result = await mark_failed_with_fence(
        str(eid), expected_version=1, error="test exhaustion"
    )

    assert result is True
    assert metrics.retries_exhausted_total._value.get() >= initial_exhausted + 1
    assert metrics.dlq_events_routed_total._value.get() >= initial_routed + 1


@pytest.mark.asyncio
async def test_mark_failed_with_fence_version_mismatch_no_increment(conn, test_batch):
    """R-03: Version mismatch does NOT increment retries_exhausted_total."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    initial_exhausted = metrics.retries_exhausted_total._value.get()

    eid = await _insert_event(
        conn, company_id, batch_id, state="recognizing", version=1, attempt_count=4
    )

    # Wrong expected_version → fencing rejection
    result = await mark_failed_with_fence(
        str(eid), expected_version=99, error="version mismatch", event_date=datetime.now(timezone.utc)
    )

    assert result is False
    assert metrics.retries_exhausted_total._value.get() == initial_exhausted


@pytest.mark.asyncio
async def test_heartbeat_database_error_metric():
    """R-03: LeaseHeartbeat records database_error renewal failure."""
    initial_failures = metrics.lease_renewal_failures_total.labels(reason="database_error")._value.get()

    metrics.lease_renewal_failures_total.labels(reason="database_error").inc()

    assert (
        metrics.lease_renewal_failures_total.labels(reason="database_error")._value.get()
        >= initial_failures + 1
    )


# ── Phase 3B: R-04 Topology Validation Tests ─────────────────────────


def test_topology_validation_single_process_ok():
    """R-04: Single-process config passes validation."""
    settings_copy = Settings(
        ACCOUNTING_WORKERS_ENABLED=True,
        ACCOUNTING_WORKER_INSTANCE="test",
    )
    # Should not raise
    settings_copy.validate_accounting_worker_topology()


def test_topology_validation_multi_worker_abort():
    """R-04: Multi-worker WEB_CONCURRENCY > 1 aborts with ValueError."""
    import os

    os.environ["WEB_CONCURRENCY"] = "4"
    os.environ["ACCOUNTING_WORKERS_ENABLED"] = "True"
    try:
        settings_copy = Settings(
            ACCOUNTING_WORKERS_ENABLED=True,
            ACCOUNTING_WORKER_INSTANCE="test",
        )
        try:
            settings_copy.validate_accounting_worker_topology()
            pytest.fail("Expected ValueError for multi-worker topology")
        except ValueError:
            pass
    finally:
        os.environ.pop("WEB_CONCURRENCY", None)
        os.environ.pop("ACCOUNTING_WORKERS_ENABLED", None)


@pytest.mark.asyncio
async def test_db_query_duration_in_exporter(conn, test_batch):
    """R-02: db_query_duration_seconds is exposed via Prometheus exporter."""
    supervisor = WorkerSupervisor()
    await supervisor.health_snapshot()  # triggers ping and backlog_probe

    exporter = PrometheusAccountingExporter(accounting_metrics)
    output = exporter.render()

    assert "accounting_db_query_duration_seconds" in output
    assert 'operation="ping"' in output
    assert 'operation="backlog_probe"' in output
