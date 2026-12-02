"""Organization dashboard — consolidated overview of deals, clients, tasks, documents.

Plan P-1 (`docs/agents/board/PLAN_P1.0.md`): one tenant-scoped aggregate over the
canonical ``app.*`` schema so the operator's first screen shows the real state of
the organization instead of the link grid on ``frontend/app/page.tsx``.

Visibility follows the caller's organization role: ``admin``, ``manager`` and
``viewer`` see organization-wide figures, an ``agent`` sees only the rows they
own (deals with ``lead_agent_id``, clients with ``assigned_agent_id``, tasks with
``assignee_user_id``, SLAs of their deals, documents they created or attached to
their deals). Any other code falls back to the narrow scope. The answer reports
which scope was applied so the screen never presents an agent's own numbers as
the organization's.

The money block is intentionally reported as unavailable: postings live in the
separate ``accounting.*`` schema, which the canonical bootstrap does not create
and the repository cannot reproduce (see INVENTORY_A: 33 of 41 tables missing
from ``backend/accounting/ddl/accounting_full_schema.sql``). It is a temporary
placeholder until the money schema is settled; deal value from ``app.deals`` is
real and is reported separately.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from backend.platform.database.asyncpg_pool import (
    acquire_connection as _acquire_connection,
    release_connection as _release_connection,
)

from backend.domains.deal.models import CLOSED_DEAL_STAGES, DEAL_STAGES
from backend.config import settings
from backend.api.dependencies import (
    get_current_user_or_403,
    get_verified_tenant_context,
    require_tenant_id,
    TenantContext,
)
from backend.platform.database.tenant_binding import (
    ActorContext,
    bind_asyncpg_connection,
    clear_asyncpg_connection,
)

router = APIRouter(tags=["dashboard"])

#: Single source of truth for the database DSN.
DSN = settings.DATABASE_SYNC_URL

OPEN_STAGES = tuple(s for s in DEAL_STAGES if s not in CLOSED_DEAL_STAGES)
CLOSED_STAGES = CLOSED_DEAL_STAGES
CANCELLED_STAGES = ("CANCELLED", "ARCHIVED")
AWAITING_REVIEW_STATES = ("UPLOADED", "VALIDATED", "ACCEPTED", "PROCESSING")

#: Roles that see organization-wide figures. An agent sees only owned rows; a
#: code outside this set falls back to the narrow scope (fail-closed).
ORG_WIDE_VISIBILITY_ROLES: frozenset[str] = frozenset({"admin", "manager", "viewer"})


def _build_actor_context(tenant: TenantContext, user_id: str | None = None) -> ActorContext:
    from uuid import UUID

    return ActorContext(
        tenant_id=require_tenant_id(tenant),
        user_id=UUID(user_id) if user_id else tenant.user_id,
        actor_type="USER",
    )


@router.get("/overview")
async def dashboard_overview(
    days: int = Query(30, ge=1, le=365, description="window for 'new' counters"),
    tenant: TenantContext = Depends(get_verified_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
) -> dict[str, Any]:
    """Consolidated tenant overview: deals, clients, tasks, SLA, documents."""
    actor = _build_actor_context(tenant, user_id)
    tenant_id = str(actor.tenant_id)
    owner_id: str | None = (
        None if tenant.role_code in ORG_WIDE_VISIBILITY_ROLES else str(actor.user_id)
    )

    conn = await _acquire_connection()
    try:
        async with conn.transaction():
            await bind_asyncpg_connection(conn, actor)

            # Outcome is not the same as stage: ARCHIVED hides whether the deal
            # closed or was cancelled. The closing date set on COMPLETED carries
            # the result, so an archived row is won only when it has one
            # (P45-IR-05).
            stage_rows = await conn.fetch(
                "SELECT deal_stage, "
                "CASE "
                "  WHEN deal_stage = 'COMPLETED' THEN 'WON' "
                "  WHEN deal_stage = 'CANCELLED' THEN 'LOST' "
                "  WHEN deal_stage = 'ARCHIVED' AND actual_closing_date IS NOT NULL THEN 'WON' "
                "  WHEN deal_stage = 'ARCHIVED' THEN 'LOST' "
                "END AS outcome, "
                "COUNT(*) AS cnt, "
                "COALESCE(SUM(transaction_price), 0) AS amount "
                "FROM app.deals WHERE tenant_id = $1 AND deleted_at IS NULL "
                "AND ($2::uuid IS NULL OR lead_agent_id = $2) "
                "GROUP BY deal_stage, outcome ORDER BY deal_stage",
                tenant_id, owner_id,
            )
            client_row = await conn.fetchrow(
                "SELECT COUNT(*) AS total, "
                "COUNT(*) FILTER (WHERE created_at >= now() - make_interval(days => $2)) "
                "AS new_in_period "
                "FROM app.clients WHERE tenant_id = $1 AND deleted_at IS NULL "
                "AND ($3::uuid IS NULL OR assigned_agent_id = $3)",
                tenant_id, days, owner_id,
            )
            task_row = await conn.fetchrow(
                "SELECT "
                "COUNT(*) FILTER (WHERE status IN ('OPEN', 'IN_PROGRESS')) AS open, "
                "COUNT(*) FILTER (WHERE status IN ('OPEN', 'IN_PROGRESS') "
                "                 AND due_date < now()) AS overdue "
                "FROM app.tasks WHERE tenant_id = $1 AND deleted_at IS NULL "
                "AND ($2::uuid IS NULL OR assignee_user_id = $2)",
                tenant_id, owner_id,
            )
            sla_row = await conn.fetchrow(
                "SELECT "
                "COUNT(*) FILTER (WHERE status = 'breached' OR "
                "                 (breached_at IS NOT NULL AND completed_at IS NULL)) AS breached, "
                "COUNT(*) FILTER (WHERE completed_at IS NULL AND due_date < CURRENT_DATE) "
                "AS overdue "
                "FROM app.deal_slas s "
                "JOIN app.deals d ON d.deal_id = s.deal_id "
                "  AND d.tenant_id = s.tenant_id AND d.deleted_at IS NULL "
                "WHERE s.tenant_id = $1 "
                "AND ($2::uuid IS NULL OR d.lead_agent_id = $2)",
                tenant_id, owner_id,
            )
            doc_row = await conn.fetchrow(
                "SELECT COUNT(*) AS total, "
                "COUNT(*) FILTER (WHERE lifecycle_state = ANY($2::text[])) AS awaiting_review "
                "FROM app.documents WHERE tenant_id = $1 AND deleted_at IS NULL "
                "AND ($3::uuid IS NULL OR created_by = $3 OR deal_id IN ("
                "  SELECT deal_id FROM app.deals "
                "  WHERE tenant_id = $1 AND deleted_at IS NULL AND lead_agent_id = $3))",
                tenant_id, list(AWAITING_REVIEW_STATES), owner_id,
            )
    finally:
        await clear_asyncpg_connection(conn)
        await _release_connection(conn)

    by_stage = [
        {
            "stage": r["deal_stage"],
            "count": r["cnt"],
            "amount": float(r["amount"] or 0),
        }
        for r in stage_rows
    ]
    open_deals = [s for s in by_stage if s["stage"] in OPEN_STAGES]
    won_deals = [
        {"stage": r["deal_stage"], "count": r["cnt"], "amount": float(r["amount"] or 0)}
        for r in stage_rows
        if r["outcome"] == "WON"
    ]
    lost_deals = [
        {"stage": r["deal_stage"], "count": r["cnt"], "amount": float(r["amount"] or 0)}
        for r in stage_rows
        if r["outcome"] == "LOST"
    ]

    deal_value = sum(s["amount"] for s in by_stage)

    return {
        "tenant_id": tenant_id,
        "window_days": days,
        "scope": {
            "visibility": "organization" if owner_id is None else "own",
            "role": tenant.role_code,
        },
        "deals": {
            "by_stage": by_stage,
            "open": {
                "count": sum(s["count"] for s in open_deals),
                "amount": sum(s["amount"] for s in open_deals),
            },
            "won": {
                "count": sum(s["count"] for s in won_deals),
                "amount": sum(s["amount"] for s in won_deals),
            },
            "lost": {
                "count": sum(s["count"] for s in lost_deals),
                "amount": sum(s["amount"] for s in lost_deals),
            },
            "total_value": deal_value,
        },
        "clients": {
            "total": client_row["total"],
            "new_in_period": client_row["new_in_period"],
        },
        "tasks": {
            "open": task_row["open"],
            "overdue": task_row["overdue"],
        },
        "sla": {
            "breached": sla_row["breached"],
            "overdue": sla_row["overdue"],
        },
        "documents": {
            "total": doc_row["total"],
            "awaiting_review": doc_row["awaiting_review"],
        },
        "money": {
            "available": False,
            "reason": (
                "accounting.* schema is not part of the canonical bootstrap and "
                "cannot be reproduced from the repository; postings are not included"
            ),
            "deal_value_from_app_deals": deal_value,
        },
    }
