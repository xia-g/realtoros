"""FastAPI dependency providing a per-request PostgreSQL Unit of Work.

One session / one transaction per request, bound to the authenticated tenant
context from ``get_tenant_context``. The UoW is closed (and its tenant session
context cleared) in the dependency's ``finally`` block, so this holds for
successful responses and for exceptions alike.
"""
from __future__ import annotations

from fastapi import Depends
from typing import AsyncIterator

from backend.platform.database.postgres_uow import PostgresUnitOfWork
from backend.platform.session.context import TenantContext
from backend.platform.session.dependencies import get_tenant_context


def build_unit_of_work(ctx: TenantContext, session=None) -> PostgresUnitOfWork:
    """Construct a UoW bound to the authenticated actor.

    Actor type is propagated verbatim from the verified JWT claims. Passing the
    wrong actor type here silently degrades ``created_by``/``posted_by`` and the
    audit trail to NULL, so it is never defaulted for USER requests.
    """
    return PostgresUnitOfWork(
        session_factory=None,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        actor_type=ctx.actor_type,
        service_id=ctx.service_id or "api_runtime",
    )


async def get_unit_of_work(
    ctx: TenantContext = Depends(get_tenant_context),
) -> AsyncIterator[PostgresUnitOfWork]:
    """Yield an entered Unit of Work for the duration of one request."""
    uow = build_unit_of_work(ctx)
    async with uow:
        try:
            yield uow
        except Exception:
            # __aexit__ performs rollback + app.clear_session() + close().
            raise
