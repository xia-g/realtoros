"""Tenant usability — the one server-side source of truth (P0-C1).

Every authenticated entry point (login, HTTP dependency chain, MCP dispatch)
asks this module whether a tenant may be used, so an operator changing
``public.tenants.status`` revokes access immediately instead of waiting for a
JWT to expire. The read goes through ``app.login_tenant_status(uuid)`` — the
P0B SECURITY DEFINER function owned by the narrow ``*_tenant_status_definer``
role (BYPASSRLS, SELECT on ``public.tenants`` only). That is what makes the
check work in the pre-auth login path and on the NOBYPASSRLS runtime role
alike; the runtime never gets a wider grant.

Rules (Owner decision Q-9/W-1, 2026-12-02):

- Only ``ACTIVE`` grants access. ``ONBOARDING`` and any unknown value are
  refused — the check is fail-closed, not fail-open.
- A tenant row that disappeared reads as inactive: no existence hint leaks, the
  caller sees the same ``TENANT_INACTIVE`` answer.
- A status read that errors is *not* treated as active: the caller converts
  :class:`TenantStatusUnavailableError` into ``503``.
"""

from __future__ import annotations

from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import text

ACTIVE_TENANT_STATUS = "ACTIVE"
TENANT_INACTIVE_CODE = "TENANT_INACTIVE"
TENANT_INACTIVE_MESSAGE = "Tenant is not active"
TENANT_STATUS_UNAVAILABLE_CODE = "TENANT_STATUS_UNAVAILABLE"
TENANT_STATUS_UNAVAILABLE_MESSAGE = "Tenant status could not be verified"

#: The status is resolved in SQL, never with a dynamically named object. Each
#: driver has its own placeholder style — asyncpg never expands ``:name``.
_STATUS_SQL = "SELECT app.login_tenant_status(:tid)"
_STATUS_SQL_ASYNCPG = "SELECT app.login_tenant_status($1)"


class TenantInactiveError(Exception):
    """The tenant exists but is not usable for business traffic."""

    code = TENANT_INACTIVE_CODE

    def __init__(self, tenant_id: UUID, status: str | None) -> None:
        self.tenant_id = tenant_id
        self.status = status
        super().__init__(f"tenant {tenant_id} is not active (status={status!r})")


class TenantStatusUnavailableError(Exception):
    """The status could not be read; callers must fail closed with 503."""

    code = TENANT_STATUS_UNAVAILABLE_CODE

    def __init__(self, tenant_id: UUID) -> None:
        self.tenant_id = tenant_id
        super().__init__(f"tenant status unavailable for {tenant_id}")


class _AsyncpgConnection(Protocol):
    async def fetchval(self, query: str, *args: Any) -> Any: ...


def assert_tenant_active(status: str | None, *, tenant_id: UUID) -> None:
    """The single rule: only an ``ACTIVE`` tenant is usable."""
    if status != ACTIVE_TENANT_STATUS:
        raise TenantInactiveError(tenant_id, status)


async def read_tenant_status(session: Any, tenant_id: UUID) -> str | None:
    """Read the status through a SQLAlchemy ``AsyncSession``."""
    try:
        result = await session.execute(text(_STATUS_SQL), {"tid": str(tenant_id)})
        return result.scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001 - any read error is fail-closed
        raise TenantStatusUnavailableError(tenant_id) from exc


async def read_tenant_status_asyncpg(conn: _AsyncpgConnection, tenant_id: UUID) -> str | None:
    """Read the status through a raw asyncpg connection (login path)."""
    try:
        return await conn.fetchval(_STATUS_SQL_ASYNCPG, tenant_id)
    except Exception as exc:  # noqa: BLE001 - any read error is fail-closed
        raise TenantStatusUnavailableError(tenant_id) from exc


async def ensure_tenant_active(session: Any, tenant_id: UUID | None) -> None:
    """Assert the tenant is ``ACTIVE``; a missing claim is left to the caller.

    ``tenant_id is None`` means the token carries no ``tid``; tenant-scoped
    handlers already fail closed through ``require_tenant_id``, and there is no
    tenant whose status could be revoked.
    """
    if tenant_id is None:
        return
    assert_tenant_active(await read_tenant_status(session, tenant_id), tenant_id=tenant_id)


async def ensure_tenant_active_asyncpg(conn: _AsyncpgConnection, tenant_id: UUID | None) -> None:
    """``ensure_tenant_active`` for the raw asyncpg login connection."""
    if tenant_id is None:
        return
    assert_tenant_active(
        await read_tenant_status_asyncpg(conn, tenant_id), tenant_id=tenant_id
    )
