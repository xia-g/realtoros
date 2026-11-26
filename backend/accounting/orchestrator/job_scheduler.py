"""Job scheduler — polls for events that need processing and dispatches them.

Provides batch polling and worker dispatch entry points:
- poll_recognition: atomically claims NEW events and runs recognition_worker
- poll_decision: atomically claims READY_FOR_DECISION events and runs decision_worker
- poll_retry: atomically claims eligible FAILED events and resets them to NEW
- poll_stale_leases: atomically reclaims expired worker leases and moves them to FAILED

Callable functions only. Background loops and supervisor belong to Phase 2C.
"""

from __future__ import annotations

import logging

from backend.accounting.orchestrator.event_dispatcher import (
    claim_decision_batch,
    claim_recognition_batch,
    claim_retry_batch,
    reclaim_stale_leases,
)
from backend.accounting.orchestrator.workers import decision_worker, recognition_worker

logger = logging.getLogger("accounting.orchestrator.scheduler")


async def poll_recognition(limit: int = 50) -> list[dict]:
    """Poll and atomically claim NEW events, dispatching each to recognition worker."""
    events = await claim_recognition_batch(limit=limit)
    for event in events:
        try:
            await recognition_worker.process(
                event["id"],
                expected_version=event["version"],
                event_date=event.get("event_date"),
            )
        except Exception as e:
            logger.error("dispatch_recognition_error", extra={"event_id": event["id"], "error": str(e)})
    return events


async def poll_decision(limit: int = 50) -> list[dict]:
    """Poll and atomically claim READY_FOR_DECISION events, dispatching each to decision worker."""
    events = await claim_decision_batch(limit=limit)
    for event in events:
        try:
            await decision_worker.process(
                event["id"],
                expected_version=event["version"],
                event_date=event.get("event_date"),
            )
        except Exception as e:
            logger.error("dispatch_decision_error", extra={"event_id": event["id"], "error": str(e)})
    return events


async def poll_retry(limit: int = 50) -> list[dict]:
    """Poll and atomically claim FAILED events past retry time, resetting them to NEW."""
    events = await claim_retry_batch(limit=limit)
    for event in events:
        # Retry events are reset to NEW, no worker processing needed here
        pass
    return events


async def poll_stale_leases(lease_timeout_sec: int = 300, limit: int = 50) -> list[dict]:
    """Poll and atomically reclaim expired worker leases (>300s), transitioning them to FAILED."""
    events = await reclaim_stale_leases(lease_timeout_sec=lease_timeout_sec, limit=limit)
    return events
