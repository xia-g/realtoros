"""User activity API on top of ``audit.access_log``.

* ``POST /activity/events`` — the web panel reports screen transitions and
  in-page actions; channel bridges (telegram, email, MCP, workers) report their
  own events through the same contract with their channel name.
* ``GET /activity`` — admin/manager read of the trail with keyset pagination.

Reads go through the runtime session, so RLS and the tenant grant apply; the
channel/event names are validated against the table CHECKs before the write.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import TenantContext, get_session, get_verified_tenant_context
from backend.core.audit.access_log import record_access

# The prefix comes from include_router(..., prefix="/activity"); repeating it here
# produced /api/v1/activity/activity/events, which the panel never called.
router = APIRouter(tags=["Activity"])

READ_ROLES = frozenset({"admin", "manager"})

MAX_BATCH = 50
MAX_DETAIL_KEYS = 30


class ActivityEvent(BaseModel):
    """One client-side event."""

    event_type: str = Field(min_length=1, max_length=64)
    channel: Literal["web", "telegram", "email", "mcp"] = "web"
    path: str | None = Field(default=None, max_length=2048)
    entity_type: str | None = Field(default=None, max_length=64)
    entity_id: uuid.UUID | None = None
    outcome: Literal["ok", "denied", "error"] = "ok"
    detail: dict[str, Any] | None = None
    occurred_at: datetime | None = None


class ActivityBatch(BaseModel):
    """Batch body; the panel queues navigation events and sends them in groups."""

    events: list[ActivityEvent] = Field(min_length=1, max_length=MAX_BATCH)


def _require_role(tenant: TenantContext, allowed: frozenset[str]) -> None:
    if (tenant.role_code or "").strip().lower() not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="ACTIVITY_READ_FORBIDDEN"
        )


def _record(event: ActivityEvent, tenant: TenantContext) -> None:
    detail = None
    if event.detail:
        detail = {str(k)[:64]: v for k, v in list(event.detail.items())[:MAX_DETAIL_KEYS]}
    record_access(
        channel=event.channel,
        event_type=event.event_type,
        actor_type="USER",
        actor_user_id=tenant.user_id,
        tenant_id=tenant.tenant_id,
        path=event.path,
        entity_type=event.entity_type,
        entity_id=event.entity_id,
        outcome=event.outcome,
        detail=detail,
    )


@router.post("/events", status_code=status.HTTP_202_ACCEPTED)
async def record_events(
    batch: ActivityBatch,
    tenant: TenantContext = Depends(get_verified_tenant_context),
) -> dict[str, Any]:
    """Queue client-reported events. Returns 202: the write is asynchronous."""

    for event in batch.events:
        _record(event, tenant)
    return {"accepted": len(batch.events)}


@router.get("")
async def list_activity(
    tenant: TenantContext = Depends(get_verified_tenant_context),
    session: AsyncSession = Depends(get_session),
    channel: str | None = Query(default=None, max_length=16),
    event_type: str | None = Query(default=None, max_length=64),
    actor_user_id: uuid.UUID | None = Query(default=None),
    entity_type: str | None = Query(default=None, max_length=64),
    entity_id: uuid.UUID | None = Query(default=None),
    outcome: str | None = Query(default=None, max_length=16),
    since_hours: int = Query(default=24, ge=1, le=24 * 365),
    before: datetime | None = Query(default=None, description="Keyset cursor: occurred_at"),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    """One tenant's trail, newest first, keyset-paginated on ``occurred_at``."""

    _require_role(tenant, READ_ROLES)

    clauses = ["tenant_id = CAST(:tenant_id AS uuid)", "occurred_at >= :since"]
    params: dict[str, Any] = {
        "tenant_id": str(tenant.tenant_id),
        "since": datetime.now(timezone.utc) - timedelta(hours=since_hours),
        "limit": limit,
    }
    for column, value in (
        ("channel", channel),
        ("event_type", event_type),
        ("outcome", outcome),
        ("entity_type", entity_type),
    ):
        if value:
            clauses.append(f"{column} = :{column}")
            params[column] = value
    for column, value in (("actor_user_id", actor_user_id), ("entity_id", entity_id)):
        if value is not None:
            clauses.append(f"{column} = CAST(:{column} AS uuid)")
            params[column] = str(value)
    if before is not None:
        clauses.append("occurred_at < :before")
        params["before"] = before

    rows = (
        await session.execute(
            text(
                "SELECT access_id::text AS id, occurred_at, actor_user_id::text AS actor_user_id,"
                " actor_type, channel, event_type, http_method, path, http_status,"
                " duration_ms, entity_type, entity_id::text AS entity_id, outcome, detail,"
                " request_id"
                "  FROM audit.access_log"
                f" WHERE {' AND '.join(clauses)}"
                " ORDER BY occurred_at DESC, access_id DESC LIMIT :limit"
            ),
            params,
        )
    ).mappings().all()

    items = [dict(row) for row in rows]
    for item in items:
        if isinstance(item.get("occurred_at"), datetime):
            item["occurred_at"] = item["occurred_at"].isoformat()
    return {
        "items": items,
        "next_before": items[-1]["occurred_at"] if len(items) == limit else None,
    }
