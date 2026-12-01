"""Clients API — direct asyncpg with tenant binding, actor attribution, outbox.

OPTION B path: backend.main:app mounts backend.api.router (this module).
All writes persist real rows to app.clients, bind tenant context via
app.bind_session, attribute the authenticated actor, and stage outbox events
atomically with the business write.
"""

from __future__ import annotations

from uuid import UUID, uuid4
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Depends, status
from pydantic import BaseModel, ConfigDict
from backend.platform.database.asyncpg_pool import (
    acquire_connection as _acquire_connection,
    release_connection as _release_connection,
)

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
    stage_outbox_event_asyncpg,
)

router = APIRouter(tags=["clients"])

#: Single source of truth for the database DSN.
DSN = settings.DATABASE_SYNC_URL


# ══════════════════════════════════════════════════════════════════════════════
# Pydantic models
# ══════════════════════════════════════════════════════════════════════════════


class ClientResponse(BaseModel):
    id: str
    full_name: str
    phone: str | None
    email: str | None
    status: str | None
    source: str | None
    notes: str | None
    created_by: str | None
    created_at: str | None
    updated_at: str | None


class ClientCreateRequest(BaseModel):
    first_name: str
    last_name: str
    phone: str
    email: str | None = None


class ClientUpdateRequest(BaseModel):
    phone: str | None = None
    email: str | None = None
    status: str | None = None
    notes: str | None = None


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════


def _build_actor_context(
    tenant: TenantContext,
    user_id: str | None = None,
) -> ActorContext:
    """Build an ActorContext from the authenticated TenantContext.

    Actor type is always USER for authenticated API requests — never defaulted
    to SERVICE — and user_id comes from the verified JWT sub, never from a
    user-supplied request field.
    """
    resolved_user_id = UUID(user_id) if user_id else tenant.user_id
    return ActorContext(
        tenant_id=require_tenant_id(tenant),
        user_id=resolved_user_id,
        actor_type="USER",
    )


def _client_row_to_response(r) -> ClientResponse:
    first = r["first_name"] or ""
    last = r["last_name"] or ""
    return ClientResponse(
        id=str(r["id"]),
        full_name=f"{first} {last}".strip() or r.get("full_name") or "",
        phone=r["phone"],
        email=r["email"],
        status=r["status"],
        source=r["source"],
        notes=None,
        created_by=str(r["created_by"]) if r.get("created_by") else None,
        created_at=r["created_at"].isoformat() if r.get("created_at") else None,
        updated_at=r["updated_at"].isoformat() if r.get("updated_at") else None,
    )


# ══════════════════════════════════════════════════════════════════════════════
# Routes — READ (existing, hardened with tenant binding)
# ══════════════════════════════════════════════════════════════════════════════


@router.get("", response_model=list[ClientResponse])
async def list_clients(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    tenant: TenantContext = Depends(get_verified_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """List clients for the authenticated tenant (RLS enforced server-side)."""
    actor = _build_actor_context(tenant, user_id)
    conn = await _acquire_connection()
    try:
        async with conn.transaction():
            await bind_asyncpg_connection(conn, actor)
            offset = (page - 1) * page_size
            rows = await conn.fetch(
                "SELECT client_id AS id, first_name, last_name, phone, email, "
                "qualification_status AS status, NULL AS source, NULL AS notes, "
                "created_by, created_at, updated_at "
                "FROM app.clients WHERE tenant_id = $3 AND deleted_at IS NULL "
                "ORDER BY created_at DESC LIMIT $1 OFFSET $2",
                page_size, offset, str(actor.tenant_id),
            )
        return [_client_row_to_response(r) for r in rows]
    finally:
        await clear_asyncpg_connection(conn)
        await _release_connection(conn)


@router.get("/{client_id}", response_model=ClientResponse)
async def get_client(
    client_id: UUID,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """Get a single client by ID (tenant-scoped via RLS)."""
    actor = _build_actor_context(tenant, user_id)
    conn = await _acquire_connection()
    try:
        async with conn.transaction():
            await bind_asyncpg_connection(conn, actor)
            r = await conn.fetchrow(
                "SELECT client_id AS id, first_name, last_name, phone, email, "
                "qualification_status AS status, NULL AS source, NULL AS notes, "
                "created_by, created_at, updated_at "
                "FROM app.clients WHERE client_id = $1 AND tenant_id = $2 "
                "AND deleted_at IS NULL",
                str(client_id), str(actor.tenant_id),
            )
        if not r:
            raise HTTPException(status_code=404, detail="Client not found")
        return _client_row_to_response(r)
    finally:
        await clear_asyncpg_connection(conn)
        await _release_connection(conn)


@router.get("/{client_id}/deals")
async def list_client_deals(
    client_id: UUID,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """Deals where the client is a party (app.deal_parties join)."""
    actor = _build_actor_context(tenant, user_id)
    conn = await _acquire_connection()
    try:
        async with conn.transaction():
            await bind_asyncpg_connection(conn, actor)
            rows = await conn.fetch(
                "SELECT d.deal_id, d.deal_number, d.deal_stage, d.transaction_price, "
                "d.created_at, dp.role "
                "FROM app.deal_parties dp "
                "JOIN app.deals d ON d.deal_id = dp.deal_id AND d.deleted_at IS NULL "
                "WHERE dp.client_id = $1 AND dp.tenant_id = $2 "
                "AND d.tenant_id = $2 "
                "ORDER BY d.created_at DESC",
                str(client_id), str(actor.tenant_id),
            )
        return [
            {
                "deal_id": str(r["deal_id"]),
                "deal_number": r["deal_number"],
                "deal_stage": r["deal_stage"],
                "transaction_price": float(r["transaction_price"]) if r["transaction_price"] is not None else None,
                "role": r["role"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            for r in rows
        ]
    finally:
        await clear_asyncpg_connection(conn)
        await _release_connection(conn)


# ══════════════════════════════════════════════════════════════════════════════
# Routes — WRITE (tenant-bound, actor-attributed, outbox-atomic)
# ══════════════════════════════════════════════════════════════════════════════


@router.post("", response_model=ClientResponse, status_code=status.HTTP_201_CREATED)
async def create_client(
    body: ClientCreateRequest,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """Create a client for the authenticated tenant.

    Persists a real row to app.clients, binds the tenant/actor context,
    attributes created_by to the authenticated user, and stages a
    CLIENT_CREATED outbox event atomically in the same transaction.
    """
    actor = _build_actor_context(tenant, user_id)
    client_id = uuid4()
    now = datetime.now(timezone.utc)

    conn = await _acquire_connection()
    try:
        async with conn.transaction():
            await bind_asyncpg_connection(conn, actor)
            await conn.execute(
                """
                INSERT INTO app.clients (
                    client_id, tenant_id, first_name, last_name, phone, email,
                    client_type, qualification_status, created_by, updated_by,
                    created_at, updated_at
                ) VALUES (
                    $1, $2, $3, $4, $5, $6, 'INDIVIDUAL', 'LEAD',
                    $7, $8, $9, $10
                )
                """,
                str(client_id),
                str(actor.tenant_id),
                body.first_name,
                body.last_name,
                body.phone,
                body.email,
                str(actor.user_id),
                str(actor.user_id),
                now,
                now,
            )

            await stage_outbox_event_asyncpg(
                conn,
                aggregate_type="Client",
                aggregate_id=client_id,
                event_type="CLIENT_CREATED",
                payload={
                    "client_id": str(client_id),
                    "tenant_id": str(actor.tenant_id),
                    "first_name": body.first_name,
                    "last_name": body.last_name,
                    "phone": body.phone,
                    "email": body.email,
                },
                tenant_id=actor.tenant_id,
                event_id=uuid4(),
                occurred_at=now,
                causation_id=actor.user_id,
            )

            r = await conn.fetchrow(
                "SELECT client_id AS id, first_name, last_name, phone, email, "
                "qualification_status AS status, NULL AS source, NULL AS notes, "
                "created_by, created_at, updated_at "
                "FROM app.clients WHERE client_id = $1 AND tenant_id = $2",
                str(client_id), str(actor.tenant_id),
            )
        return _client_row_to_response(r)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to create client: {exc}")
    finally:
        await clear_asyncpg_connection(conn)
        await _release_connection(conn)


@router.patch("/{client_id}", response_model=ClientResponse)
async def update_client(
    client_id: UUID,
    body: ClientUpdateRequest,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """Update a client (tenant-scoped via RLS, actor attributed)."""
    actor = _build_actor_context(tenant, user_id)
    now = datetime.now(timezone.utc)

    conn = await _acquire_connection()
    try:
        async with conn.transaction():
            await bind_asyncpg_connection(conn, actor)
            # Verify existence + ownership within tenant scope (RLS enforces).
            existing = await conn.fetchrow(
                "SELECT client_id FROM app.clients WHERE client_id = $1 "
                "AND tenant_id = $2 AND deleted_at IS NULL",
                str(client_id), str(actor.tenant_id),
            )
            if not existing:
                raise HTTPException(status_code=404, detail="Client not found")

            set_clauses = []
            params = [str(client_id)]
            idx = 2
            updatable = {
                "phone": body.phone,
                "email": body.email,
                "status": body.status,
            }
            col_map = {
                "phone": "phone",
                "email": "email",
                "status": "qualification_status",
            }
            for field, col in col_map.items():
                if updatable[field] is not None:
                    set_clauses.append(f"{col} = ${idx}")
                    params.append(updatable[field])
                    idx += 1

            if not set_clauses:
                raise HTTPException(status_code=400, detail="No fields to update")

            set_clauses.append("updated_by = $%d" % idx)
            params.append(str(actor.user_id))
            idx += 1
            set_clauses.append("updated_at = clock_timestamp()")

            upd_q = (
                "UPDATE app.clients SET " + ", ".join(set_clauses) +
                f" WHERE client_id = $1 AND tenant_id = ${idx} AND deleted_at IS NULL"
            )
            params.append(str(actor.tenant_id))
            await conn.execute(upd_q, *params)

            await stage_outbox_event_asyncpg(
                conn,
                aggregate_type="Client",
                aggregate_id=client_id,
                event_type="CLIENT_UPDATED",
                payload={
                    "client_id": str(client_id),
                    "tenant_id": str(actor.tenant_id),
                    "updated_fields": {
                        k: v for k, v in {
                            "phone": body.phone,
                            "email": body.email,
                            "status": body.status,
                        }.items() if v is not None
                    },
                },
                tenant_id=actor.tenant_id,
                event_id=uuid4(),
                occurred_at=now,
                causation_id=actor.user_id,
            )

            r = await conn.fetchrow(
                "SELECT client_id AS id, first_name, last_name, phone, email, "
                "qualification_status AS status, NULL AS source, "
                "created_by, created_at, updated_at "
                "FROM app.clients WHERE client_id = $1 AND tenant_id = $2",
                str(client_id), str(actor.tenant_id),
            )
            if not r:
                raise HTTPException(status_code=404, detail="Client not found")
            return _client_row_to_response(r)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to update client: {exc}")
    finally:
        await clear_asyncpg_connection(conn)
        await _release_connection(conn)


@router.delete("/{client_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_client(
    client_id: UUID,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """Soft-delete a client (tenant-scoped via RLS, actor attributed)."""
    actor = _build_actor_context(tenant, user_id)
    now = datetime.now(timezone.utc)

    conn = await _acquire_connection()
    try:
        async with conn.transaction():
            await bind_asyncpg_connection(conn, actor)
            existing = await conn.fetchrow(
                "SELECT client_id FROM app.clients WHERE client_id = $1 "
                "AND tenant_id = $2 AND deleted_at IS NULL",
                str(client_id), str(actor.tenant_id),
            )
            if not existing:
                raise HTTPException(status_code=404, detail="Client not found")

            await conn.execute(
                "UPDATE app.clients SET deleted_at = clock_timestamp(), "
                "updated_by = $2, updated_at = clock_timestamp() "
                "WHERE client_id = $1 AND tenant_id = $3 AND deleted_at IS NULL",
                str(client_id), str(actor.user_id), str(actor.tenant_id),
            )

            await stage_outbox_event_asyncpg(
                conn,
                aggregate_type="Client",
                aggregate_id=client_id,
                event_type="CLIENT_DELETED",
                payload={
                    "client_id": str(client_id),
                    "tenant_id": str(actor.tenant_id),
                },
                tenant_id=actor.tenant_id,
                event_id=uuid4(),
                occurred_at=now,
                causation_id=actor.user_id,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to delete client: {exc}")
    finally:
        await clear_asyncpg_connection(conn)
        await _release_connection(conn)
