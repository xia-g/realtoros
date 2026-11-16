"""Lease heartbeat context manager for accounting workers."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from backend.accounting.metrics import metrics
from backend.accounting.orchestrator.event_dispatcher import renew_lease
from backend.accounting.orchestrator.exceptions import StaleLeaseError

logger = logging.getLogger("accounting.orchestrator.lease")


class LeaseHeartbeat:
    """Coupled heartbeat task that extends event lease up to a bounded maximum duration.

    Timing semantics (Phase 2C - P3-01):
    - Initial claim grants 300s lease at T=0.
    - Heartbeat extends lease (+300s) every interval_sec (60s).
    - Up to max_renewals (15) renewals allowed. The 15th renewal at T=900s extends lease to T=1200s (20 min).
    - Worker task cancellation triggers at T=960s (16 min) when the 16th interval check detects max_renewals reached.
    - Reclamation by stale lease reclaimer is eligible only after T=1200s (20 min).
    - A 240s safety margin (T=960s -> T=1200s) allows task cancellation cleanup before reclaimer intervention.
    """

    def __init__(
        self,
        event_id: str,
        expected_version: int,
        event_date: datetime | None = None,
        interval_sec: float = 60.0,
        lease_duration_sec: int = 300,
        max_renewals: int = 15,  # 15 renewals; worker cancelled at T=960s; reclaimer eligible after T=1200s
        stage: str = "recognition",
    ) -> None:
        self.event_id = event_id
        self.expected_version = expected_version
        self.event_date = event_date
        self.interval_sec = interval_sec
        self.lease_duration_sec = lease_duration_sec
        self.max_renewals = max_renewals
        self.stage = stage if stage in ("recognition", "decision") else "recognition"
        self._renewals_count = 0
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self.processing_task: asyncio.Task | None = None
        self.error: Exception | None = None

    async def __aenter__(self) -> LeaseHeartbeat:
        self.processing_task = asyncio.current_task()
        self._task = asyncio.create_task(self._heartbeat_loop())
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        self._stop_event.set()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.debug("heartbeat_task_error_on_exit", extra={"error": str(e)})

        # If a heartbeat error occurred and processing task didn't already raise a non-cancellation error, raise the error
        if self.error and (exc_type is None or issubclass(exc_type, asyncio.CancelledError)):
            raise self.error

    async def _heartbeat_loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=self.interval_sec)
                    break
                except asyncio.TimeoutError:
                    pass

                if self._renewals_count >= self.max_renewals:
                    metrics.heartbeat_cancellations_total.labels(stage=self.stage).inc()
                    logger.error(
                        "lease_max_renewals_exceeded",
                        extra={
                            "event_id": self.event_id,
                            "renewals": self._renewals_count,
                            "max_renewals": self.max_renewals,
                        },
                    )
                    self.error = StaleLeaseError(
                        f"Event {self.event_id} exceeded maximum lease duration ({self.max_renewals} renewals)"
                    )
                    if self.processing_task and not self.processing_task.done():
                        self.processing_task.cancel()
                    break

                try:
                    success = await renew_lease(
                        self.event_id,
                        self.expected_version,
                        self.event_date,
                        self.lease_duration_sec,
                    )
                    if not success:
                        logger.warning(
                            "lease_renewal_rejected",
                            extra={
                                "event_id": self.event_id,
                                "expected_version": self.expected_version,
                            },
                        )
                        self.error = StaleLeaseError(f"Lease renewal rejected for event {self.event_id}")
                        if self.processing_task and not self.processing_task.done():
                            self.processing_task.cancel()
                        break
                    self._renewals_count += 1
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    metrics.lease_renewal_failures_total.labels(reason="database_error").inc()
                    logger.error("lease_heartbeat_error", extra={"event_id": self.event_id, "error": str(e)})
        except asyncio.CancelledError:
            raise
