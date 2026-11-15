"""Decision worker — executes Rule Engine on ready events."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from backend.accounting.metrics.collector import metrics
from backend.accounting.models.enums import ProcessingState
from backend.accounting.orchestrator.db import get_worker_pool
from backend.accounting.orchestrator.event_dispatcher import (
    mark_failed,
    mark_failed_with_fence,
    transition_state,
)
from backend.accounting.orchestrator.exceptions import StaleLeaseError
from backend.accounting.orchestrator.lease import LeaseHeartbeat
from backend.accounting.replay.service import recalculate

logger = logging.getLogger("accounting.worker.decision")


async def process(
    event_id: str,
    expected_version: int | None = None,
    event_date: datetime | None = None,
) -> bool:
    """Process a single event: run Rule Engine and create decision.

    Guarded by LeaseHeartbeat and version fencing when expected_version is provided.
    Uses ReplayService.recalculate() internally.
    Stateless, one event per call. Safe to retry.
    """
    start = datetime.now(timezone.utc)
    pool = await get_worker_pool()
    if expected_version is not None:
        try:
            async with LeaseHeartbeat(event_id, expected_version, event_date):
                result = await recalculate(
                    event_id,
                    expected_version=expected_version,
                    pool=pool,
                )
                logger.info(
                    "decision_created",
                    extra={
                        "event_id": event_id,
                        "decision_id": result.new_decision_id,
                        "included": result.new_included,
                        "ruleset": result.new_ruleset_version,
                        "diff_count": len(result.diff),
                    },
                )
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()
            metrics.record("decision_duration_seconds", elapsed)
            metrics.events_processed_total.labels(stage="decision").inc()
            return True
        except StaleLeaseError as e:
            logger.warning("decision_stale_lease", extra={"event_id": event_id, "error": str(e)})
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()
            metrics.record("decision_duration_seconds", elapsed, tags={"status": "stale"})
            metrics.events_failed_total.labels(stage="decision", reason="stale_lease").inc()
            metrics.fencing_mismatches_total.labels(operation="recalculate_step9").inc()
            return False
        except Exception as e:
            logger.error("decision_failed", extra={"event_id": event_id, "error": str(e)})
            await mark_failed_with_fence(event_id, expected_version, str(e), event_date)
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()
            metrics.record("decision_duration_seconds", elapsed, tags={"status": "failed"})
            metrics.events_failed_total.labels(stage="decision", reason="other").inc()
            return False
    else:
        try:
            result = await recalculate(event_id, pool=pool)
            logger.info(
                "decision_created",
                extra={
                    "event_id": event_id,
                    "decision_id": result.new_decision_id,
                    "included": result.new_included,
                    "ruleset": result.new_ruleset_version,
                    "diff_count": len(result.diff),
                },
            )
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()
            metrics.record("decision_duration_seconds", elapsed)
            metrics.events_processed_total.labels(stage="decision").inc()
            return True
        except Exception as e:
            logger.error("decision_failed", extra={"event_id": event_id, "error": str(e)})
            await mark_failed(event_id, str(e))
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()
            metrics.record("decision_duration_seconds", elapsed, tags={"status": "failed"})
            metrics.events_failed_total.labels(stage="decision", reason="other").inc()
            return False
