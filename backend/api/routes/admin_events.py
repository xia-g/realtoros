"""Stream D Phase 3: DLQ admin API for event_outbox.

Endpoints:
  GET  /admin/events/dead          — list dead-letter events
  POST /admin/events/{event_id}/retry — reset dead/failed event to pending
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException

from backend.config import settings
from backend.repositories.outbox_repository import OutboxRepository

router = APIRouter(prefix="/admin/events", tags=["Admin Events"])


def _get_repo() -> OutboxRepository:
    """Create an OutboxRepository from application settings."""
    return OutboxRepository(dsn=settings.DATABASE_SYNC_URL)


@router.get("/dead")
async def list_dead_events(limit: int = 100):
    """Stream D Phase 3: list events in dead-letter queue.

    Args:
        limit: Max number of events to return (default 100, max 500).

    Returns:
        List of dead events with id, event_type, aggregate_type,
        aggregate_id, created_at, attempts, last_error.
    """
    if limit < 1:
        limit = 1
    if limit > 500:
        limit = 500

    repo = _get_repo()
    try:
        rows = repo.fetch_dead(limit=limit)
        # Sanitize: strip payload (can be large) for list view
        return {
            "status": "ok",
            "count": len(rows),
            "events": [
                {
                    "id": str(r["id"]),
                    "event_type": r["event_type"],
                    "aggregate_type": r["aggregate_type"],
                    "aggregate_id": r["aggregate_id"],
                    "created_at": str(r["created_at"]) if r["created_at"] else None,
                    "attempts": r["attempts"],
                    "last_error": r["last_error"],
                    "status": r["status"],
                }
                for r in rows
            ],
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/{event_id}/retry")
async def retry_event(event_id: str):
    """Stream D Phase 3: reset a dead or failed event back to pending.

    The event will be picked up by the publisher on the next poll cycle.

    Args:
        event_id: UUID of the event to retry.

    Returns:
        Confirmation with the event_id.
    """
    # Validate UUID format early
    try:
        parsed_id = UUID(event_id)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid event_id format: {event_id}. Must be a valid UUID.",
        )

    repo = _get_repo()
    try:
        repo.retry(parsed_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "status": "ok",
        "event_id": str(parsed_id),
        "action": "retry",
        "message": "Event reset to pending. Will be picked up on next poll cycle.",
    }
