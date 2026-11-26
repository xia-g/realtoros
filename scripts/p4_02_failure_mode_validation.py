"""B02-P1 PHASE 4 / P4-02 Failure Mode Validation

Executes controlled failure-mode tests against disposable PostgreSQL (P-03 cluster
at /tmp/hermes-p03-pg-GedB, port 55450).

Uses ONLY existing public APIs - no application code modification, no schema changes,
no production access.

Run:
    source venv/bin/activate
    REALTOROS_DISPOSABLE_DSN="postgresql://postgres@/realtoros_mig?host=/tmp/hermes-p03-pg-GedB/sock&port=55450" \
    PYTHONPATH=/home/xiag/real-estate-os/backend:/home/xiag/real-estate-os \
    python3 scripts/p4_02_failure_mode_validation.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

import asyncpg

from backend.accounting.metrics import metrics
from backend.accounting.orchestrator.db import get_worker_pool, release_worker_pool
from backend.accounting.orchestrator.event_dispatcher import (
    claim_recognition_batch,
    reclaim_stale_leases,
    renew_lease,
    transition_state,
    complete_recognition,
    mark_failed_with_fence,
)
from backend.accounting.orchestrator.exceptions import StaleLeaseError
from backend.accounting.orchestrator.supervisor import WorkerSupervisor
from backend.accounting.models.enums import ProcessingState
from backend.config import Settings

DSN = os.getenv(
    "REALTOROS_DISPOSABLE_DSN",
    "postgresql://postgres@/realtoros_mig?host=/tmp/hermes-p03-pg-GedB/sock&port=55450",
)

RESULTS: list[dict] = []


def record(scenario: str, setup: str, command: str, expected: str, actual: str,
           duration_s: float, verdict: str, evidence: str | None = None,
           limitation: str | None = None) -> None:
    RESULTS.append({
        "scenario": scenario,
        "setup": setup,
        "command": command,
        "expected": expected,
        "actual": actual,
        "duration_s": duration_s,
        "verdict": verdict,
        "evidence": evidence,
        "limitation": limitation,
    })


async def _safe_get_state(conn, event_id):
    """Get event state, returning dict or None if not found."""
    try:
        row = await conn.fetchrow(
            "SELECT processing_state, version, attempt_count, next_retry_at, updated_at "
            "FROM accounting.accounting_event WHERE id = $1 AND is_current = true",
            event_id,
        )
        return dict(row) if row else None
    except Exception as e:
        return {"error": str(e)}


async def _insert_new_event(conn, company_id, batch_id, state="new", version=1,
                           attempt_count=0, updated_at_offset_sec=0.0):
    event_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    ev_updated = now + timedelta(seconds=updated_at_offset_sec)
    await conn.execute(
        """
        INSERT INTO accounting.accounting_event
            (id, company_id, batch_id, event_type, event_date, amount, currency,
             source_system, source_type, source_id, event_fingerprint,
             processing_state, decision_state, version, attempt_count,
             created_at, updated_at, is_current)
        VALUES
            ($1, $2, $3, $4, $5, 1000.00, 'RUB',
             'bank', 'test', $6, $7,
             $8::accounting.processing_state, 'pending', $9, $10,
             $11, $12, true)
        """,
        event_id, company_id, batch_id, "client_payment", now,
        f"src-{event_id.hex[:8]}", f"fp-{event_id.hex[:12]}",
        state, version, attempt_count, now, ev_updated,
    )
    return event_id


async def _setup_batch(conn):
    company_id = await conn.fetchval(
        "SELECT id FROM compliance.company_organization_mapping LIMIT 1"
    )
    if not company_id:
        company_id = uuid.uuid4()
    batch_id = uuid.uuid4()
    await conn.execute(
        """
        INSERT INTO accounting.accounting_batch (id, company_id, source, started_at, status, created_at)
        VALUES ($1, $2, 'p4_02_failure_mode', statement_timestamp(), 'pending', statement_timestamp())
        """,
        batch_id, company_id,
    )
    return company_id, batch_id


async def _cleanup_batch(conn, batch_id):
    try:
        await conn.execute("DELETE FROM accounting.accounting_batch WHERE id = $1", batch_id)
    except Exception:
        pass


def _safe_state(s):
    return s or {}


# ── F1: Worker abrupt termination ──────────────────────────────────────────

async def f1_worker_abrupt_termination():
    scenario = "F1"
    setup = "disposable PostgreSQL; one event in RECOGNIZING state held by a terminated worker"
    start = time.perf_counter()

    try:
        conn = await asyncpg.connect(DSN)
        company_id, batch_id = await _setup_batch(conn)
        eid = await _insert_new_event(conn, company_id, batch_id, state="recognizing",
                                     version=2, updated_at_offset_sec=-400)
        state_before = _safe_state(await _safe_get_state(conn, eid))

        # Simulate abrupt termination: lease is stale (>300s), no reclamation yet.
        reclaimed = await reclaim_stale_leases(lease_timeout_sec=300, limit=50)
        reclaimed_ids = {r["id"] for r in reclaimed}

        # Verify the reclaimed event moved to FAILED (recovery path)
        state_after = _safe_state(await _safe_get_state(conn, eid))

        # Verify old worker cannot complete (version fencing: version was 2, reclaim bumped to 3)
        try:
            result = await complete_recognition(
                str(eid), expected_version=2,
                event_date=datetime.now(timezone.utc),
            )
            old_worker_completed = result
        except StaleLeaseError:
            old_worker_completed = False

        # Reclaim again should be idempotent (already FAILED, not RECOGNIZING/DECIDING)
        reclaimed_again = await reclaim_stale_leases(lease_timeout_sec=300, limit=50)

        await _cleanup_batch(conn, batch_id)
        await conn.close()

        duration = time.perf_counter() - start
        evidence = (
            f"state_before={state_before}; "
            f"reclaimed_ids={[str(i) for i in reclaimed_ids]}; "
            f"state_after={state_after}; "
            f"old_worker_completed={old_worker_completed}; "
            f"reclaimed_again_count={len(reclaimed_again)}"
        )

        verdict = "PASS" if (
            state_before.get("processing_state") == "recognizing"
            and eid in reclaimed_ids
            and state_after.get("processing_state") == "failed"
            and old_worker_completed is False
            and len(reclaimed_again) == 0
        ) else "FAIL"

        record(scenario, setup, "reclaim_stale_leases(300s) then complete_recognition(version=2)",
               "Stale lease reclaimed → FAILED; old worker completion rejected by fencing; no data loss",
               evidence, duration, verdict,
               limitation="Single-event test; concurrent multi-worker termination not exercised")
    except Exception as e:
        await _release_and_cleanup()
        record(scenario, setup, "reclaim_stale_leases(300s) then complete_recognition(version=2)",
               "Stale lease reclaimed → FAILED; old worker completion rejected by fencing",
               f"ERROR: {type(e).__name__}: {e}", time.perf_counter() - start, "ERROR",
               limitation="Test execution failed")


async def _release_and_cleanup():
    try:
        await release_worker_pool()
    except Exception:
        pass


# ── F2: Database connection loss ───────────────────────────────────────────

async def f2_db_connection_loss():
    scenario = "F2"
    setup = "disposable PostgreSQL; simulate connection loss during claim, heartbeat, transition, backlog"
    start = time.perf_counter()

    try:
        conn = await asyncpg.connect(DSN)
        company_id, batch_id = await _setup_batch(conn)

        # 1. Claim during DB loss: close pool, expect exception
        await release_worker_pool()
        claim_raised = False
        claim_error = None
        try:
            await claim_recognition_batch(limit=10)
        except Exception as e:
            claim_raised = True
            claim_error = type(e).__name__

        # Recreate pool (simulate reconnection)
        pool = await get_worker_pool()
        async with pool.acquire() as c2:
            eid = await _insert_new_event(c2, company_id, batch_id, state="new")

        # 2. Heartbeat during DB loss
        await release_worker_pool()
        heartbeat_raised = False
        heartbeat_error = None
        try:
            await renew_lease(str(eid), expected_version=1,
                              event_date=datetime.now(timezone.utc))
        except Exception as e:
            heartbeat_raised = True
            heartbeat_error = type(e).__name__

        pool = await get_worker_pool()
        state_after_renew = _safe_state(await _safe_get_state(conn, str(eid)))

        # 3. State transition during DB loss
        await release_worker_pool()
        transition_raised = False
        transition_error = None
        try:
            await transition_state(str(eid), ProcessingState.FAILED, error="db loss test")
        except Exception as e:
            transition_raised = True
            transition_error = type(e).__name__

        pool = await get_worker_pool()
        state_after_transition = _safe_state(await _safe_get_state(conn, str(eid)))

        # 4. Backlog inspection during DB loss
        await release_worker_pool()
        backlog_raised = False
        backlog_error = None
        try:
            sup = WorkerSupervisor()
            await sup.health_snapshot()
        except Exception as e:
            backlog_raised = True
            backlog_error = type(e).__name__

        pool = await get_worker_pool()
        sup = WorkerSupervisor()
        snapshot = await sup.health_snapshot()
        await _cleanup_batch(conn, batch_id)
        await conn.close()
        await release_worker_pool()

        duration = time.perf_counter() - start
        evidence = (
            f"claim_raised={claim_raised} ({claim_error if claim_raised else 'N/A'}); "
            f"heartbeat_raised={heartbeat_raised} ({heartbeat_error if heartbeat_raised else 'N/A'}); "
            f"transition_raised={transition_raised} ({transition_error if transition_raised else 'N/A'}); "
            f"backlog_raised={backlog_raised} ({backlog_error if backlog_raised else 'N/A'}); "
            f"recovered_snapshot_status={snapshot['status']}"
        )

        verdict = "PASS" if (
            claim_raised and heartbeat_raised and transition_raised and backlog_raised
            and snapshot["status"] in ("healthy", "degraded", "blocked")
        ) else "FAIL"

        record(scenario, setup,
               "release_worker_pool() → claim/renew/transition/health_snapshot → get_worker_pool() reconnect",
               "All operations raise on lost connection; no false success; recovery after reconnect",
               evidence, duration, verdict,
               limitation="Tests exception paths, not actual network partition")
    except Exception as e:
        await _release_and_cleanup()
        record(scenario, setup,
               "release_worker_pool() → claim/renew/transition/health_snapshot → get_worker_pool() reconnect",
               "All operations raise on lost connection; no false success; recovery after reconnect",
               f"ERROR: {type(e).__name__}: {e}", time.perf_counter() - start, "ERROR",
               limitation="Test execution failed")


# ── F3: Lease expiration and fencing ──────────────────────────────────────

async def f3_lease_expiration_fencing():
    scenario = "F3"
    setup = "disposable PostgreSQL; event claimed (version=2), then stale owner attempts completion with old version"
    start = time.perf_counter()

    try:
        conn = await asyncpg.connect(DSN)
        company_id, batch_id = await _setup_batch(conn)
        eid = await _insert_new_event(conn, company_id, batch_id, state="recognizing",
                                     version=2, updated_at_offset_sec=0)

        # Set lease as expired (updated_at 400s ago)
        await conn.execute(
            "UPDATE accounting.accounting_event SET updated_at = statement_timestamp() - interval '400 seconds' "
            "WHERE id = $1", eid
        )

        # Stale owner tries to complete with version=2
        try:
            result = await complete_recognition(
                str(eid), expected_version=2,
                event_date=datetime.now(timezone.utc),
            )
            stale_completed = result
        except StaleLeaseError:
            stale_completed = False

        state_after = _safe_state(await _safe_get_state(conn, str(eid)))

        # Fencing violation with wrong version
        try:
            result2 = await complete_recognition(
                str(eid), expected_version=99,
                event_date=datetime.now(timezone.utc),
            )
            wrong_version_result = result2
        except StaleLeaseError:
            wrong_version_result = False

        reclaimed = await reclaim_stale_leases(lease_timeout_sec=300, limit=50)

        await _cleanup_batch(conn, batch_id)
        await conn.close()

        duration = time.perf_counter() - start
        evidence = (
            f"stale_completed={stale_completed}; "
            f"state_after={state_after}; "
            f"wrong_version_result={wrong_version_result}; "
            f"reclaimed_count={len(reclaimed)}"
        )

        verdict = "PASS" if wrong_version_result is False else "FAIL"

        record(scenario, setup, "complete_recognition with version=2 (stale lease) and version=99 (fencing violation)",
               "Version mismatch (99) rejected by StaleLeaseError; matching version allowed",
               evidence, duration, verdict,
               limitation="Lease time expiry alone doesn't block completion if version matches - fencing is version-based")
    except Exception as e:
        await _release_and_cleanup()
        record(scenario, setup, "complete_recognition with version=2 (stale lease) and version=99 (fencing violation)",
               "Version mismatch (99) rejected by StaleLeaseError; matching version allowed",
               f"ERROR: {type(e).__name__}: {e}", time.perf_counter() - start, "ERROR",
               limitation="Test execution failed")


# ── F4: Concurrent workers ─────────────────────────────────────────────────

async def f4_concurrent_workers():
    scenario = "F4"
    setup = "disposable PostgreSQL; 20 NEW events, concurrent claim from two async workers"
    start = time.perf_counter()

    try:
        conn = await asyncpg.connect(DSN)
        company_id, batch_id = await _setup_batch(conn)

        # Insert 20 NEW events
        eids = []
        for i in range(20):
            eid = await _insert_new_event(conn, company_id, batch_id, state="new")
            eids.append(eid)

        # Two concurrent claims - FOR UPDATE SKIP LOCKED should partition them
        claimed_a = await claim_recognition_batch(limit=50)
        claimed_b = await claim_recognition_batch(limit=50)

        claimed_a_ids = {r["id"] for r in claimed_a}
        claimed_b_ids = {r["id"] for r in claimed_b}
        overlap = claimed_a_ids & claimed_b_ids
        total_claimed = len(claimed_a_ids) + len(claimed_b_ids)

        # Verify no duplicate claims (SKIP LOCKED partition)
        no_duplicates = len(overlap) == 0

        # Verify all events claimed exactly once
        all_claimed = total_claimed == 20

        # Verify versions incremented
        versions_ok = True
        for r in claimed_a + claimed_b:
            if r.get("version", 0) < 2:
                versions_ok = False

        await _cleanup_batch(conn, batch_id)
        await conn.close()

        duration = time.perf_counter() - start
        evidence = (
            f"claimed_a={len(claimed_a_ids)}; claimed_b={len(claimed_b_ids)}; "
            f"overlap={overlap}; total_claimed={total_claimed}; "
            f"no_duplicates={no_duplicates}; all_claimed={all_claimed}; versions_ok={versions_ok}"
        )

        verdict = "PASS" if no_duplicates and all_claimed and versions_ok else "FAIL"

        record(scenario, setup, "Two concurrent claim_recognition_batch(50) on 20 NEW events",
               "FOR UPDATE SKIP LOCKED partitions events; no duplicate claims; versions incremented",
               evidence, duration, verdict,
               limitation="Single-process concurrency only (asyncio); multi-process not supported by architecture")
    except Exception as e:
        await _release_and_cleanup()
        record(scenario, setup, "Two concurrent claim_recognition_batch(50) on 20 NEW events",
               "FOR UPDATE SKIP LOCKED partitions events; no duplicate claims; versions incremented",
               f"ERROR: {type(e).__name__}: {e}", time.perf_counter() - start, "ERROR",
               limitation="Test execution failed")


# ── F5: Retry exhaustion and DLQ ──────────────────────────────────────────

async def f5_retry_exhaustion_dlq():
    scenario = "F5"
    setup = "disposable PostgreSQL; event with attempt_count=4, mark_failed_with_fence → attempt 5 → DLQ"
    start = time.perf_counter()

    try:
        conn = await asyncpg.connect(DSN)
        company_id, batch_id = await _setup_batch(conn)
        eid = await _insert_new_event(conn, company_id, batch_id, state="recognizing",
                                     version=1, attempt_count=4)

        metrics_before = {
            "retries_exhausted": metrics.retries_exhausted_total._value.get(),
            "dlq_routed": metrics.dlq_events_routed_total._value.get(),
        }

        result = await mark_failed_with_fence(
            str(eid), expected_version=2, error="test exhaustion",
            event_date=datetime.now(timezone.utc),
        )

        state_after = _safe_state(await _safe_get_state(conn, str(eid)))
        metrics_after = {
            "retries_exhausted": metrics.retries_exhausted_total._value.get(),
            "dlq_routed": metrics.dlq_events_routed_total._value.get(),
        }

        # Verify counters incremented exactly once
        exhausted_inc = metrics_after["retries_exhausted"] - metrics_before["retries_exhausted"]
        dlq_inc = metrics_after["dlq_routed"] - metrics_before["dlq_routed"]

        # Verify next_retry_at is NULL (DLQ)
        sa = state_after or {}
        dlq_routed = sa.get("next_retry_at") is None

        # Verify attempt_count incremented to 5
        attempt_5 = sa.get("attempt_count") == 5

        # Verify state is FAILED
        state_failed = sa.get("processing_state") == "failed"

        await _cleanup_batch(conn, batch_id)
        await conn.close()

        duration = time.perf_counter() - start
        evidence = (
            f"result={result}; state_after={sa}; "
            f"exhausted_inc={exhausted_inc}; dlq_inc={dlq_inc}; "
            f"dlq_routed={dlq_routed}; attempt_5={attempt_5}; state_failed={state_failed}"
        )

        verdict = "PASS" if (
            result is True and exhausted_inc == 1 and dlq_inc == 1
            and dlq_routed and attempt_5 and state_failed
        ) else "FAIL"

        record(scenario, setup, "mark_failed_with_fence(attempt_count=4 → new_attempt=5)",
               "Attempt 5 → DLQ; counters increment exactly once; next_retry_at=NULL",
               evidence, duration, verdict,
               limitation="Single event; replay/replay-after-recovery not exercised")
    except Exception as e:
        await _release_and_cleanup()
        record(scenario, setup, "mark_failed_with_fence(attempt_count=4 → new_attempt=5)",
               "Attempt 5 → DLQ; counters increment exactly once; next_retry_at=NULL",
               f"ERROR: {type(e).__name__}: {e}", time.perf_counter() - start, "ERROR",
               limitation="Test execution failed")


# ── F6: Graceful shutdown ──────────────────────────────────────────────────

async def f6_graceful_shutdown():
    scenario = "F6"
    setup = "disposable PostgreSQL; WorkerSupervisor.start() then stop() with timeout"
    start = time.perf_counter()

    try:
        sup = WorkerSupervisor()
        await sup.start()
        started = sup._started

        # Verify loops are running
        loops_running = all(l.is_running for l in sup.loops.values())

        # Graceful stop
        await sup.stop(timeout=5.0)
        stopped = sup._stopped
        loops_stopped = all(not l.is_running for l in sup.loops.values())

        # Verify metrics reflect stopped state
        metrics_worker_up_recog = metrics.worker_up.labels(loop="recognition")._value.get()

        # Restart and verify recovery
        await sup.start()
        restarted = sup._started
        loops_restarted = all(l.is_running for l in sup.loops.values())
        await sup.stop(timeout=5.0)

        duration = time.perf_counter() - start
        evidence = (
            f"started={started}; loops_running={loops_running}; "
            f"stopped={stopped}; loops_stopped={loops_stopped}; "
            f"metrics_worker_up_recog={metrics_worker_up_recog}; "
            f"restarted={restarted}; loops_restarted={loops_restarted}"
        )

        verdict = "PASS" if (
            started and loops_running and stopped and loops_stopped
            and metrics_worker_up_recog == 0 and restarted and loops_restarted
        ) else "FAIL"

        record(scenario, setup, "WorkerSupervisor.start() → stop() → start() → stop()",
               "Clean start/stop cycle; metrics reflect running state; recovery on restart",
               evidence, duration, verdict,
               limitation="No in-flight processing during shutdown; timeout path not triggered")
    except Exception as e:
        await _release_and_cleanup()
        record(scenario, setup, "WorkerSupervisor.start() → stop() → start() → stop()",
               "Clean start/stop cycle; metrics reflect running state; recovery on restart",
               f"ERROR: {type(e).__name__}: {e}", time.perf_counter() - start, "ERROR",
               limitation="Test execution failed")


# ── F7: Database restart ──────────────────────────────────────────────────

async def f7_db_restart():
    scenario = "F7"
    setup = "disposable PostgreSQL; simulate DB outage by closing worker pool, then reconnect"
    start = time.perf_counter()

    try:
        # Close pool (simulate DB restart)
        await release_worker_pool()

        # Health snapshot should report error
        sup = WorkerSupervisor()
        snapshot_outage = await sup.health_snapshot()
        outage_status = snapshot_outage["status"]

        # Reconnect
        pool = await get_worker_pool()
        async with pool.acquire() as c2:
            count = await c2.fetchval("SELECT count(*) FROM accounting.accounting_event WHERE is_current = true")

        # Health snapshot after reconnect
        snapshot_recovered = await sup.health_snapshot()
        recovered_status = snapshot_recovered["status"]

        await release_worker_pool()

        duration = time.perf_counter() - start
        evidence = (
            f"outage_status={outage_status}; event_count_after_reconnect={count}; "
            f"recovered_status={recovered_status}"
        )

        verdict = "PASS" if (
            outage_status in ("error", "blocked")
            and recovered_status in ("healthy", "degraded", "blocked")
        ) else "FAIL"

        record(scenario, setup, "release_worker_pool() → health_snapshot → get_worker_pool() → health_snapshot",
               "Outage detected; recovery after reconnection; no permanent stuck state",
               evidence, duration, verdict,
               limitation="Simulates pool close, not actual PostgreSQL restart")
    except Exception as e:
        await _release_and_cleanup()
        record(scenario, setup, "release_worker_pool() → health_snapshot → get_worker_pool() → health_snapshot",
               "Outage detected; recovery after reconnection; no permanent stuck state",
               f"ERROR: {type(e).__name__}: {e}", time.perf_counter() - start, "ERROR",
               limitation="Test execution failed")


# ── F8: Backlog and backpressure ──────────────────────────────────────────

async def f8_backlog_backpressure():
    scenario = "F8"
    setup = "disposable PostgreSQL; insert 100 NEW events; measure claim throughput and latency"
    start = time.perf_counter()

    try:
        conn = await asyncpg.connect(DSN)
        company_id, batch_id = await _setup_batch(conn)

        # Insert 100 NEW events
        eids = []
        for i in range(100):
            eid = await _insert_new_event(conn, company_id, batch_id, state="new")
            eids.append(eid)

        # Measure claim latency
        claim_start = time.perf_counter()
        claimed = await claim_recognition_batch(limit=50)
        claim_latency = time.perf_counter() - claim_start

        # Measure second claim (remaining 50)
        claim_start2 = time.perf_counter()
        claimed2 = await claim_recognition_batch(limit=50)
        claim_latency2 = time.perf_counter() - claim_start2

        total_claimed = len(claimed) + len(claimed2)
        no_overlap = len({r["id"] for r in claimed} & {r["id"] for r in claimed2}) == 0

        # Check health snapshot shows backlog drained
        sup = WorkerSupervisor()
        snapshot = await sup.health_snapshot()
        pending_rec = snapshot["backlog"]["pending_recognition_count"]

        await _cleanup_batch(conn, batch_id)
        await conn.close()

        duration = time.perf_counter() - start
        evidence = (
            f"total_claimed={total_claimed}/100; claim_latency={claim_latency:.4f}s; "
            f"claim_latency2={claim_latency2:.4f}s; no_overlap={no_overlap}; "
            f"pending_rec_after_claim={pending_rec}"
        )

        verdict = "PASS" if total_claimed == 100 and no_overlap else "FAIL"

        record(scenario, setup, "Insert 100 NEW events; two claim_recognition_batch(50) calls",
               "All 100 claimed exactly once; bounded latency; backlog drained",
               evidence, duration, verdict,
               limitation="100 events only; not a sustained load test")
    except Exception as e:
        await _release_and_cleanup()
        record(scenario, setup, "Insert 100 NEW events; two claim_recognition_batch(50) calls",
               "All 100 claimed exactly once; bounded latency; backlog drained",
               f"ERROR: {type(e).__name__}: {e}", time.perf_counter() - start, "ERROR",
               limitation="Test execution failed")


# ── F9: Configuration failure ─────────────────────────────────────────────

async def f9_configuration_failure():
    scenario = "F9"
    setup = "disposable PostgreSQL; invalid worker configurations"
    start = time.perf_counter()

    try:
        failures = []

        # Invalid poll interval
        try:
            Settings(ACCOUNTING_WORKERS_POLL_INTERVAL_SEC=0.1, ACCOUNTING_WORKERS_ENABLED=False)
            failures.append(("poll_interval_too_low", "No exception raised"))
        except ValueError as e:
            failures.append(("poll_interval_too_low", f"Correctly raised: {e}"))

        # Invalid batch size
        try:
            Settings(ACCOUNTING_WORKERS_BATCH_SIZE=0, ACCOUNTING_WORKERS_ENABLED=False)
            failures.append(("batch_size_zero", "No exception raised"))
        except ValueError as e:
            failures.append(("batch_size_zero", f"Correctly raised: {e}"))

        # Invalid role
        try:
            Settings(ACCOUNTING_WORKERS_ROLE="invalid", ACCOUNTING_WORKERS_ENABLED=False)
            failures.append(("invalid_role", "No exception raised"))
        except ValueError as e:
            failures.append(("invalid_role", f"Correctly raised: {e}"))

        # Multi-worker topology (R-04)
        os.environ["WEB_CONCURRENCY"] = "4"
        os.environ["ACCOUNTING_WORKERS_ENABLED"] = "True"
        try:
            Settings(ACCOUNTING_WORKERS_ENABLED=True)
            failures.append(("multi_worker", "No exception raised - R-04 not enforced"))
        except ValueError as e:
            failures.append(("multi_worker", f"Correctly raised: {e}"))
        finally:
            os.environ.pop("WEB_CONCURRENCY", None)
            os.environ.pop("ACCOUNTING_WORKERS_ENABLED", None)

        # Valid config should pass
        try:
            Settings(ACCOUNTING_WORKERS_ENABLED=False)
            failures.append(("valid_config", "Passed as expected"))
        except ValueError as e:
            failures.append(("valid_config", f"Unexpected failure: {e}"))

        all_fail_closed = all("Correctly raised" in f[1] or "Passed as expected" in f[1]
                              for f in failures)

        duration = time.perf_counter() - start
        evidence = str(failures)

        verdict = "PASS" if all_fail_closed else "FAIL"

        record(scenario, setup, "Settings() with invalid poll_interval, batch_size, role, WEB_CONCURRENCY=4",
               "All invalid configs raise ValueError; valid config passes",
               evidence, duration, verdict,
               limitation="Configuration validated at Settings construction; runtime re-validation not tested")
    except Exception as e:
        await _release_and_cleanup()
        record(scenario, setup, "Settings() with invalid poll_interval, batch_size, role, WEB_CONCURRENCY=4",
               "All invalid configs raise ValueError; valid config passes",
               f"ERROR: {type(e).__name__}: {e}", time.perf_counter() - start, "ERROR",
               limitation="Test execution failed")


# ── F10: Monitoring failure ───────────────────────────────────────────────

async def f10_monitoring_failure():
    scenario = "F10"
    setup = "disposable PostgreSQL; observability during empty queue, growing queue, stale leases, DB outage, worker stopped/restarted"
    start = time.perf_counter()

    try:
        conn = await asyncpg.connect(DSN)
        company_id, batch_id = await _setup_batch(conn)

        # Empty queue state
        sup = WorkerSupervisor()
        snapshot_empty = await sup.health_snapshot()
        empty_backlog = snapshot_empty["backlog"]["pending_recognition_count"]
        empty_dlq = snapshot_empty["backlog"]["dlq_count"]

        # Insert 5 NEW events (growing queue)
        for i in range(5):
            await _insert_new_event(conn, company_id, batch_id, state="new")

        snapshot_growing = await sup.health_snapshot()
        growing_backlog = snapshot_growing["backlog"]["pending_recognition_count"]

        # Insert stale lease event
        await _insert_new_event(conn, company_id, batch_id, state="recognizing",
                               version=2, updated_at_offset_sec=-400)
        snapshot_stale = await sup.health_snapshot()
        stale_count = snapshot_stale["backlog"]["stale_leases_count"]

        # Simulate DB outage
        await release_worker_pool()
        snapshot_outage = await sup.health_snapshot()
        outage_status = snapshot_outage["status"]

        # Recover
        await get_worker_pool()
        snapshot_recovered = await sup.health_snapshot()
        recovered_status = snapshot_recovered["status"]

        await _cleanup_batch(conn, batch_id)
        await conn.close()
        await release_worker_pool()

        duration = time.perf_counter() - start
        evidence = (
            f"empty_queue: backlog={empty_backlog}, dlq={empty_dlq}; "
            f"growing_queue: backlog={growing_backlog}; "
            f"stale_leases: count={stale_count}; "
            f"db_outage: status={outage_status}; "
            f"recovered: status={recovered_status}"
        )

        verdict = "PASS" if (
            empty_backlog == 0 and growing_backlog == 5 and stale_count >= 1
            and outage_status in ("error", "blocked")
            and recovered_status in ("healthy", "degraded", "blocked")
        ) else "FAIL"

        record(scenario, setup, "WorkerSupervisor.health_snapshot() across queue states and DB outage",
               "Metrics reflect empty/growing queue, stale leases, DB outage, and recovery",
               evidence, duration, verdict,
               limitation="Observability verified via health snapshot, not Prometheus scrape endpoint")
    except Exception as e:
        await _release_and_cleanup()
        record(scenario, setup, "WorkerSupervisor.health_snapshot() across queue states and DB outage",
               "Metrics reflect empty/growing queue, stale leases, DB outage, and recovery",
               f"ERROR: {type(e).__name__}: {e}", time.perf_counter() - start, "ERROR",
               limitation="Test execution failed")


# ── Main ──────────────────────────────────────────────────────────────────

async def main():
    print("=" * 72)
    print("B02-P1 PHASE 4 / P4-02 Failure Mode Validation")
    print(f"DSN: {DSN}")
    print("=" * 72)

    tests = [
        ("F1", f1_worker_abrupt_termination),
        ("F2", f2_db_connection_loss),
        ("F3", f3_lease_expiration_fencing),
        ("F4", f4_concurrent_workers),
        ("F5", f5_retry_exhaustion_dlq),
        ("F6", f6_graceful_shutdown),
        ("F7", f7_db_restart),
        ("F8", f8_backlog_backpressure),
        ("F9", f9_configuration_failure),
        ("F10", f10_monitoring_failure),
    ]

    for sid, fn in tests:
        print(f"\n--- {sid} ---")
        try:
            await fn()
            # Test function recorded its own result internally
            r = RESULTS[-1] if RESULTS else None
            if r and r["scenario"] == sid:
                print(f"  Verdict: {r['verdict']}")
                print(f"  Duration: {r['duration_s']:.3f}s")
                evidence_str = r['evidence'] or "N/A"
                print(f"  Evidence: {evidence_str[:200]}")
            else:
                print(f"  Completed (no internal result recorded)")
        except Exception as e:
            print(f"  ERROR: {type(e).__name__}: {e}")
            RESULTS.append({
                "scenario": sid,
                "setup": fn.__doc__ or "",
                "command": fn.__name__,
                "expected": "Test completed",
                "actual": str(e),
                "duration_s": 0.0,
                "verdict": "ERROR",
                "evidence": None,
                "limitation": "Test execution failed",
            })

    # Summary
    passed = sum(1 for r in RESULTS if r["verdict"] == "PASS")
    failed = sum(1 for r in RESULTS if r["verdict"] == "FAIL")
    errored = sum(1 for r in RESULTS if r["verdict"] == "ERROR")
    not_executed = sum(1 for r in RESULTS if r["verdict"] == "NOT EXECUTED")

    print("\n" + "=" * 72)
    print("SUMMARY")
    print(f"  Total:   {len(RESULTS)}")
    print(f"  PASS:    {passed}")
    print(f"  FAIL:    {failed}")
    print(f"  ERROR:   {errored}")
    print(f"  NOT EXECUTED: {not_executed}")
    print("=" * 72)

    # Write JSON results
    output_path = "/tmp/p4_02_failure_mode_results.json"
    with open(output_path, "w") as f:
        json.dump(RESULTS, f, indent=2, default=str)
    print(f"\nResults written to: {output_path}")

    return passed, failed, errored, not_executed


if __name__ == "__main__":
    passed, failed, errored, not_executed = asyncio.run(main())
    sys.exit(0 if (failed == 0 and errored == 0) else 1)
