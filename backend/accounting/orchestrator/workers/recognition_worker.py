"""Recognition worker — builds snapshots for NEW events."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from backend.accounting.metrics.collector import metrics
from backend.accounting.models.enums import ProcessingState
from backend.accounting.orchestrator.event_dispatcher import (
    complete_recognition,
    mark_failed,
    mark_failed_with_fence,
    transition_state,
)
from backend.accounting.orchestrator.exceptions import StaleLeaseError
from backend.accounting.orchestrator.lease import LeaseHeartbeat
from backend.accounting.recognition.snapshot_builder import build_snapshot

logger = logging.getLogger("accounting.worker.recognition")


async def process(
    event_id: str,
    expected_version: int | None = None,
    event_date: datetime | None = None,
) -> bool:
    """Process a single event: build recognition snapshot.

    Guarded by LeaseHeartbeat and version fencing when expected_version is provided.
    Stateless, one event per call. Safe to retry.
    """
    start = datetime.now(timezone.utc)
    if expected_version is not None:
        try:
            async with LeaseHeartbeat(event_id, expected_version, event_date):
                snapshot = await build_snapshot(event_id)
                logger.info(
                    "snapshot_built",
                    extra={"event_id": event_id, "snapshot_version": snapshot["snapshot_version"]},
                )
                await complete_recognition(event_id, expected_version, event_date)
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()
            metrics.record("event_processing_seconds", elapsed, tags={"stage": "recognition"})
            metrics.events_processed_total.labels(stage="recognition").inc()
            return True
        except StaleLeaseError as e:
            logger.warning("recognition_stale_lease", extra={"event_id": event_id, "error": str(e)})
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()
            metrics.record("event_processing_seconds", elapsed, tags={"stage": "recognition_stale"})
            metrics.events_failed_total.labels(stage="recognition", reason="stale_lease").inc()
            metrics.fencing_mismatches_total.labels(operation="worker_complete").inc()
            return False
        except Exception as e:
            logger.error("recognition_failed", extra={"event_id": event_id, "error": str(e)})
            await mark_failed_with_fence(event_id, expected_version, str(e), event_date)
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()
            metrics.record("event_processing_seconds", elapsed, tags={"stage": "recognition_failed"})
            metrics.events_failed_total.labels(stage="recognition", reason="other").inc()
            return False
    else:
        try:
            snapshot = await build_snapshot(event_id)
            logger.info(
                "snapshot_built",
                extra={"event_id": event_id, "snapshot_version": snapshot["snapshot_version"]},
            )
            await transition_state(event_id, ProcessingState.READY_FOR_DECISION)
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()
            metrics.record("event_processing_seconds", elapsed, tags={"stage": "recognition"})
            metrics.events_processed_total.labels(stage="recognition").inc()
            return True
        except Exception as e:
            logger.error("recognition_failed", extra={"event_id": event_id, "error": str(e)})
            await mark_failed(event_id, str(e))
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()
            metrics.record("event_processing_seconds", elapsed, tags={"stage": "recognition_failed"})
            metrics.events_failed_total.labels(stage="recognition", reason="other").inc()
            return False
