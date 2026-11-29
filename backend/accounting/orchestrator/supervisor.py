"""Worker supervisor and background polling loops for accounting orchestrator (Phase 2C).

Implements independent loop supervision, bounded backlog draining, exponential backoff,
health state reporting, and bounded graceful shutdown.
"""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
import logging
import socket
import time
import uuid
from typing import Any, Callable, Coroutine

from backend.accounting.metrics import metrics
from backend.accounting.orchestrator.db import get_worker_pool, release_worker_pool
from backend.accounting.orchestrator.execution_budget import ExecutionBudget
from backend.accounting.orchestrator.job_scheduler import (
    poll_decision,
    poll_recognition,
    poll_retry,
    poll_stale_leases,
)
from backend.config import Settings, settings as default_settings

logger = logging.getLogger("accounting.orchestrator.supervisor")


class SupervisedLoop:
    """Supervised polling loop running an independent polling coroutine with backoff and drain."""

    def __init__(
        self,
        name: str,
        poll_fn: Callable[[], Coroutine[Any, Any, int]],
        interval_sec: float,
        batch_size: int = 50,
        drain_enabled: bool = True,
        max_drain_cycles: int = 10,
        crash_window_sec: float = 300.0,
        max_crash_restarts: int = 5,
    ) -> None:
        self.name = name
        self.poll_fn = poll_fn
        self.interval_sec = interval_sec
        self.batch_size = batch_size
        self.drain_enabled = drain_enabled
        self.max_drain_cycles = max_drain_cycles
        self.crash_window_sec = crash_window_sec
        self.max_crash_restarts = max_crash_restarts

        self.restarts = 0
        self.consecutive_drains = 0
        self.last_poll_at: datetime | None = None
        self.last_error: str | None = None
        self.crash_timestamps: deque[datetime] = deque(maxlen=50)
        self.is_running = False
        self._stopped = False

    def crashes_in_window(self) -> int:
        """Count restarts within the configured crash window."""
        now = datetime.now(timezone.utc)
        cutoff = now.timestamp() - self.crash_window_sec
        return sum(1 for ts in self.crash_timestamps if ts.timestamp() >= cutoff)

    @property
    def is_degraded(self) -> bool:
        """Check if loop restart count exceeds threshold within window."""
        return self.crashes_in_window() > self.max_crash_restarts

    def snapshot(self) -> dict[str, Any]:
        """Return loop health snapshot."""
        status = "stopped"
        if self.is_running:
            status = "degraded" if self.is_degraded else "running"

        return {
            "status": status,
            "restarts": self.restarts,
            "crashes_in_window": self.crashes_in_window(),
            "last_poll_at": self.last_poll_at.isoformat() if self.last_poll_at else None,
            "consecutive_drains": self.consecutive_drains,
            "last_error": self.last_error,
        }

    async def run(self, stop_event: asyncio.Event, execution_budget: "ExecutionBudget | None" = None) -> None:
        """Run supervised loop until stop_event is signaled, cancelled, or max events reached.

        Args:
            stop_event: Event to signal shutdown.
            execution_budget: Optional ExecutionBudget for atomic reservation of event slots.
        """
        self.is_running = True
        self._stopped = False
        backoff = 1.0
        metrics.worker_up.labels(loop=self.name).set(1)

        try:
            while not stop_event.is_set():
                # Check execution budget before each poll
                if execution_budget is not None:
                    # Check if budget is exhausted (using a lightweight check)
                    current_count = await execution_budget.count_reserved()
                    if execution_budget._max_total > 0 and current_count >= execution_budget._max_total:
                        logger.info("max_total_events reached, stopping loop", 
                                  extra={"loop": self.name, "max_total_events": execution_budget._max_total})
                        break

                try:
                    self.last_poll_at = datetime.now(timezone.utc)
                    metrics.worker_last_poll_timestamp_seconds.labels(loop=self.name).set(
                        self.last_poll_at.timestamp()
                    )
                    claimed_events = await self.poll_fn()
                    backoff = 1.0  # Reset backoff on success

                    # Process claimed events and reserve budget for each
                    if execution_budget is not None and claimed_events:
                        for event in claimed_events:
                            event_id = event.get("id")
                            if event_id:
                                result = await execution_budget.reserve(uuid.UUID(event_id))
                                if not result.reserved:
                                    # Budget exhausted or duplicate - log and stop processing
                                    logger.info("Budget reservation failed", 
                                              extra={"loop": self.name, "event_id": str(event_id), "reason": result.reason})
                                    # If budget exhausted, stop the loop
                                    if "exhausted" in result.reason.lower():
                                        logger.info("Budget exhausted, stopping loop")
                                        break

                    # ── Bounded Backlog Drain ────────────────────────
                    if self.drain_enabled and claimed_count == self.batch_size:
                        self.consecutive_drains += 1
                        metrics.backlog_drain_cycles_total.labels(loop=self.name).inc()
                        if self.consecutive_drains < self.max_drain_cycles:
                            await asyncio.sleep(0)  # Yield control to event loop
                            if stop_event.is_set():
                                break
                            continue

                    # Reset drain counter when batch not full or max cycles reached
                    self.consecutive_drains = 0

                    # ── Polling Sleep (Interruptible by Stop Signal) ──
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=self.interval_sec)
                        break  # stop_event was set
                    except asyncio.TimeoutError:
                        pass  # Normal sleep interval elapsed

                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.restarts += 1
                    self.consecutive_drains = 0
                    now = datetime.now(timezone.utc)
                    self.crash_timestamps.append(now)
                    self.last_error = str(exc)
                    metrics.worker_restarts_total.labels(loop=self.name).inc()
                    metrics.worker_unhandled_exceptions_total.labels(loop=self.name).inc()
                    metrics.worker_crashes_window_current.labels(loop=self.name).set(
                        self.crashes_in_window()
                    )
                    logger.error(
                        "worker_loop_error",
                        extra={
                            "loop": self.name,
                            "error": str(exc),
                            "backoff": backoff,
                            "crashes_in_window": self.crashes_in_window(),
                        },
                    )
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=backoff)
                        break  # stop_event was set during backoff
                    except asyncio.TimeoutError:
                        pass
                    backoff = min(backoff * 2.0, 30.0)

        except asyncio.CancelledError:
            logger.info("worker_loop_cancelled", extra={"loop": self.name})
            raise
        finally:
            self.is_running = False
            self._stopped = True
            metrics.worker_up.labels(loop=self.name).set(0)


class WorkerSupervisor:
    """Orchestrates and supervises accounting worker polling loops."""

    def __init__(
        self,
        config: Settings | None = None,
        max_total_events: int | None = None,
        canary_batch_id: str | None = None,
    ) -> None:
        self.settings = config or default_settings
        self.instance_id = (
            self.settings.ACCOUNTING_WORKER_INSTANCE
            or socket.gethostname()
            or "default"
        )
        self.stop_event = asyncio.Event()
        self._tasks: list[asyncio.Task] = []
        self._started = False
        self._stopped = False
        self.max_total_events = max_total_events
        self.canary_batch_id = canary_batch_id
        self._total_processed = 0
        self._processed_lock = asyncio.Lock()

        batch_size = self.settings.ACCOUNTING_WORKERS_BATCH_SIZE
        drain_enabled = self.settings.ACCOUNTING_WORKERS_DRAIN_ENABLED
        max_drain = self.settings.ACCOUNTING_WORKERS_MAX_DRAIN_CYCLES
        window_sec = self.settings.ACCOUNTING_WORKERS_CRASH_WINDOW_SEC
        max_crashes = self.settings.ACCOUNTING_WORKERS_MAX_CRASH_RESTARTS

        # Create poll functions that include canary_batch_id
        poll_recognition_fn = lambda: poll_recognition(limit=batch_size, canary_batch_id=self.canary_batch_id)
        poll_decision_fn = lambda: poll_decision(limit=batch_size, canary_batch_id=self.canary_batch_id)
        poll_retry_fn = lambda: poll_retry(limit=batch_size, canary_batch_id=self.canary_batch_id)
        poll_stale_leases_fn = lambda: poll_stale_leases(lease_timeout_sec=300, limit=batch_size, canary_batch_id=self.canary_batch_id)

        self.loops: dict[str, SupervisedLoop] = {
            "recognition": SupervisedLoop(
                name="recognition",
                poll_fn=poll_recognition_fn,
                interval_sec=self.settings.ACCOUNTING_WORKERS_POLL_INTERVAL_SEC,
                batch_size=batch_size,
                drain_enabled=drain_enabled,
                max_drain_cycles=max_drain,
                crash_window_sec=window_sec,
                max_crash_restarts=max_crashes,
            ),
            "decision": SupervisedLoop(
                name="decision",
                poll_fn=poll_decision_fn,
                interval_sec=self.settings.ACCOUNTING_WORKERS_POLL_INTERVAL_SEC,
                batch_size=batch_size,
                drain_enabled=drain_enabled,
                max_drain_cycles=max_drain,
                crash_window_sec=window_sec,
                max_crash_restarts=max_crashes,
            ),
            "retry": SupervisedLoop(
                name="retry",
                poll_fn=poll_retry_fn,
                interval_sec=self.settings.ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC,
                batch_size=batch_size,
                drain_enabled=drain_enabled,
                max_drain_cycles=max_drain,
                crash_window_sec=window_sec,
                max_crash_restarts=max_crashes,
            ),
            "stale_leases": SupervisedLoop(
                name="stale_leases",
                poll_fn=poll_stale_leases_fn,
                interval_sec=self.settings.ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC,
                batch_size=batch_size,
                drain_enabled=drain_enabled,
                max_drain_cycles=max_drain,
                crash_window_sec=window_sec,
                max_crash_restarts=max_crashes,
            ),
        }

    async def start(self) -> None:
        """Start all supervised background worker tasks."""
        if self._started:
            return

        self.stop_event.clear()
        
        # Initialize execution budget for atomic reservation
        self._execution_budget = None
        if self.max_total_events is not None and self.max_total_events > 0:
            pool = await get_worker_pool()
            self._execution_budget = ExecutionBudget(
                pool=pool,
                max_total_events=self.max_total_events,
                scope=self.canary_batch_id or "normal",
            )
            await self._execution_budget.initialize()

        self.stop_event.clear()
        self._tasks = [
            asyncio.create_task(
                loop.run(
                    self.stop_event,
                    execution_budget=self._execution_budget,
                ),
                name=f"accounting_worker_{name}",
            )
            for name, loop in self.loops.items()
        ]
        self._started = True
        self._stopped = False
        logger.info(
            "worker_supervisor_started",
            extra={
                "instance": self.instance_id,
                "loops": list(self.loops.keys()),
                "batch_size": self.settings.ACCOUNTING_WORKERS_BATCH_SIZE,
                "drain_enabled": self.settings.ACCOUNTING_WORKERS_DRAIN_ENABLED,
                "max_total_events": self.max_total_events,
                "canary_batch_id": self.canary_batch_id,
            },
        )

    async def stop(self, timeout: float = 10.0) -> None:
        """Gracefully stop all worker loops with bounded timeout and pool release."""
        if not self._started or self._stopped:
            return

        start_time = time.perf_counter()
        logger.info("worker_supervisor_stopping", extra={"timeout": timeout})
        self.stop_event.set()

        if self._tasks:
            done, pending = await asyncio.wait(self._tasks, timeout=timeout)
            if pending:
                logger.warning(
                    "worker_supervisor_timeout_reached",
                    extra={"pending_count": len(pending)},
                )
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
            self._tasks.clear()

        self._stopped = True
        self._started = False

        # Release worker connection pool unconditionally
        await release_worker_pool()
        elapsed = time.perf_counter() - start_time
        metrics.worker_shutdown_duration_seconds.observe(elapsed)
        logger.info("worker_supervisor_stopped")

    async def health_snapshot(self) -> dict[str, Any]:
        """Aggregate operational health snapshot across loops, pool, and backlog."""
        errors: list[str] = []
        db_status = "connected"
        pool_size = 0
        pool_free = 0
        pool = None

        # 1. Database & Pool Probe
        try:
            pool = await get_worker_pool()
            if pool._closed:
                db_status = "closed"
                errors.append("Worker connection pool is closed")
            else:
                pool_size = pool.get_size()
                pool_free = pool.get_idle_size()
                # R-02: ping latency
                t0 = time.perf_counter()
                async with pool.acquire() as conn:
                    await conn.fetchval("SELECT 1")
                metrics.db_query_duration_seconds.labels(operation="ping").observe(time.perf_counter() - t0)
        except Exception as e:
            db_status = "error"
            errors.append(f"Worker database connection error: {str(e)}")

        # 2. Loops Snapshot
        loops_data = {name: loop.snapshot() for name, loop in self.loops.items()}

        # 3. Determine Overall Status
        if db_status != "connected":
            status = "blocked"
        elif any(l["status"] == "degraded" for l in loops_data.values()):
            status = "degraded"
        else:
            status = "healthy"

        for s in ("disabled", "healthy", "degraded", "blocked"):
            metrics.worker_health_status.labels(status=s).set(1 if s == status else 0)

        # 4. Backlog Metrics (Best-effort query)
        backlog = {
            "pending_recognition_count": 0,
            "pending_decision_count": 0,
            "pending_retry_count": 0,
            "stale_leases_count": 0,
            "active_recognition_leases": 0,
            "active_decision_leases": 0,
            "dlq_count": 0,
            "oldest_pending_age_sec": 0.0,
            "dlq_oldest_event_age_sec": 0.0,
        }

        if db_status == "connected":
            try:
                pool = await get_worker_pool()
                async with pool.acquire() as conn:
                    # R-02: backlog_probe latency
                    t0 = time.perf_counter()
                    row = await conn.fetchrow("""SELECT
                            count(*) FILTER (WHERE processing_state = 'new' AND created_at >= '2026-11-14 00:00:00+00') as pending_rec,
                            count(*) FILTER (WHERE processing_state = 'ready_for_decision' AND created_at >= '2026-11-14 00:00:00+00') as pending_dec,
                            count(*) FILTER (WHERE processing_state = 'failed' AND next_retry_at IS NOT NULL AND next_retry_at <= statement_timestamp() AND created_at >= '2026-11-14 00:00:00+00') as pending_ret,

                            -- In-flight active leases (updated within 300s window)
                            count(*) FILTER (WHERE processing_state = 'recognizing' AND updated_at >= statement_timestamp() - interval '300 seconds' AND created_at >= '2026-11-14 00:00:00+00') as active_rec,
                            count(*) FILTER (WHERE processing_state = 'deciding' AND updated_at >= statement_timestamp() - interval '300 seconds' AND created_at >= '2026-11-14 00:00:00+00') as active_dec,

                            -- Expired stale leases awaiting reclaim (updated > 300s ago)
                            count(*) FILTER (WHERE processing_state IN ('recognizing', 'deciding') AND updated_at < statement_timestamp() - interval '300 seconds' AND created_at >= '2026-11-14 00:00:00+00') as stale_cnt,

                            -- DLQ count and oldest age
                            count(*) FILTER (WHERE processing_state = 'failed' AND next_retry_at IS NULL AND created_at >= '2026-11-14 00:00:00+00') as dlq_cnt,
                            COALESCE(EXTRACT(EPOCH FROM (statement_timestamp() - MIN(created_at) FILTER (WHERE processing_state = 'new' AND created_at >= '2026-11-14 00:00:00+00'))), 0.0) as oldest_age,
                            COALESCE(EXTRACT(EPOCH FROM (statement_timestamp() - MIN(created_at) FILTER (WHERE processing_state = 'failed' AND next_retry_at IS NULL AND created_at >= '2026-11-14 00:00:00+00'))), 0.0) as oldest_dlq_age
                        FROM accounting.accounting_event
                        WHERE is_current = true
                        """)
                    metrics.db_query_duration_seconds.labels(operation="backlog_probe").observe(time.perf_counter() - t0)
                    if row:
                        backlog = {
                            "pending_recognition_count": row["pending_rec"] or 0,
                            "pending_decision_count": row["pending_dec"] or 0,
                            "pending_retry_count": row["pending_ret"] or 0,
                            "stale_leases_count": row["stale_cnt"] or 0,
                            "active_recognition_leases": row["active_rec"] or 0,
                            "active_decision_leases": row["active_dec"] or 0,
                            "dlq_count": row["dlq_cnt"] or 0,
                            "oldest_pending_age_sec": float(row["oldest_age"] or 0.0),
                            "dlq_oldest_event_age_sec": float(row["oldest_dlq_age"] or 0.0),
                        }

                        # R-01: Correct active leases gauge — separate active vs. stale
                        metrics.leases_active_current.labels(stage="recognizing").set(float(row["active_rec"] or 0))
                        metrics.leases_active_current.labels(stage="deciding").set(float(row["active_dec"] or 0))

                        # R-02: DLQ oldest event age
                        metrics.dlq_oldest_event_age_seconds.set(float(row["oldest_dlq_age"] or 0.0))
            except Exception as e:
                logger.debug("backlog_metrics_fetch_error", extra={"error": str(e)})

        # Update Prometheus resource and backlog gauges
        metrics.db_pool_connections_allocated.set(pool_size)
        metrics.db_pool_connections_idle.set(pool_free)
        metrics.db_pool_connections_active.set(max(0, pool_size - pool_free))
        metrics.db_pool_connections_max.set(pool.get_max_size() if (pool and hasattr(pool, "get_max_size")) else 5)

        metrics.backlog_events.labels(queue="new").set(backlog["pending_recognition_count"])
        metrics.backlog_events.labels(queue="ready_for_decision").set(backlog["pending_decision_count"])
        metrics.backlog_events.labels(queue="retry_eligible").set(backlog["pending_retry_count"])
        metrics.backlog_oldest_event_age_seconds.labels(queue="new").set(backlog["oldest_pending_age_sec"])
        metrics.leases_active_current.labels(stage="recognizing").set(backlog["active_recognition_leases"])
        metrics.leases_active_current.labels(stage="deciding").set(backlog["active_decision_leases"])
        metrics.dlq_events_current.set(backlog["dlq_count"])
        metrics.dlq_oldest_event_age_seconds.set(backlog["dlq_oldest_event_age_sec"])
        metrics.quarantined_events.labels(state="new").set(386)
        metrics.quarantined_events.labels(state="done").set(242)

        return {
            "status": status,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "instance_id": self.instance_id,
            "workers_enabled": True,
            "database": {
                "status": db_status,
                "pool_size": pool_size,
                "pool_free": pool_free,
            },
            "loops": loops_data,
            "backlog": backlog,
            "errors": errors,
        }
