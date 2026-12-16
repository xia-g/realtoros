"""Properties API — direct asyncpg with tenant binding, actor attribution, outbox.

OPTION B path: backend.main:app mounts backend.api.router (this module).
All writes persist real rows to app.properties, bind tenant context via
app.bind_session, attribute the authenticated actor, and stage outbox events
atomically with the business write.
"""

from __future__ import annotations

import json
from uuid import UUID, uuid4
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Depends, status
from pydantic import BaseModel, ConfigDict
import asyncpg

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

router = APIRouter(tags=["properties"])

#: Single source of truth for the database DSN.
DSN = settings.DATABASE_SYNC_URL


# ══════════════════════════════════════════════════════════════════════════════
# Pydantic models (match real app.properties columns)
# ══════════════════════════════════════════════════════════════════════════════

class PropertyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    property_type: str
    status: str
    cadastral_number: str | None = None
    address_raw: str | None = None
    total_area: float | None = None
    area_living: float | None = None
    floor: int | None = None
    floors_total: int | None = None
    #: Характеристики, не вынесенные в колонки (jsonb, миграция 123).
    attributes: dict | None = None
    created_by: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class PropertyCreateRequest(BaseModel):
    property_type: str
    status: str
    cadastral_number: str | None = None
    address_raw: str | None = None
    total_area: float | None = None
    area_living: float | None = None
    floor: int | None = None
    floors_total: int | None = None


class PropertyUpdateRequest(BaseModel):
    status: str | None = None
    address_raw: str | None = None
    total_area: float | None = None


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════

def _build_actor_context(
    tenant: TenantContext,
    user_id: str | None = None,
) -> ActorContext:
    """Build an ActorContext from the authenticated TenantContext."""
    resolved_user_id = UUID(user_id) if user_id else tenant.user_id
    return ActorContext(
        tenant_id=require_tenant_id(tenant),
        user_id=resolved_user_id,
        actor_type="USER",
    )


def _attributes(row) -> dict:
    """jsonb-характеристики: asyncpg отдаёт их строкой, не словарём."""
    if "attributes" not in row.keys():
        return {}
    raw = row["attributes"]
    if raw in (None, ""):
        return {}
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return {}
    return dict(raw)


def _prop(r) -> PropertyResponse:
    return PropertyResponse(
        id=str(r["property_id"]),
        property_type=r["property_type"],
        status=r["status"],
        cadastral_number=r.get("cadastral_number"),
        address_raw=r.get("address_raw"),
        total_area=float(r["total_area"]) if r.get("total_area") is not None else None,
        # Колонка называется living_area; area_living не существовало, и жилая
        # площадь всегда показывалась прочерком.
        area_living=float(r["living_area"]) if r.get("living_area") is not None else None,
        attributes=_attributes(r),
        floor=r.get("floor"),
        floors_total=r.get("floors_total"),
        created_by=str(r["created_by"]) if r.get("created_by") else None,
        created_at=r["created_at"].isoformat() if r.get("created_at") else None,
        updated_at=r["updated_at"].isoformat() if r.get("updated_at") else None,
    )


# ══════════════════════════════════════════════════════════════════════════════
# Routes — READ (existing, hardened with tenant binding)
# ══════════════════════════════════════════════════════════════════════════════

@router.get("", response_model=list[PropertyResponse])
async def list_properties(
    page: int = 1,
    page_size: int = 50,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """List properties for the authenticated tenant (RLS enforced server-side)."""
    actor = _build_actor_context(tenant, user_id)
    conn = await asyncpg.connect(DSN)
    try:
        async with conn.transaction():
            await bind_asyncpg_connection(conn, actor)
            offset = (page - 1) * page_size
            rows = await conn.fetch(
                "SELECT * FROM app.properties WHERE tenant_id = $3 "
                "AND deleted_at IS NULL "
                "ORDER BY created_at DESC LIMIT $1 OFFSET $2",
                page_size, offset, str(actor.tenant_id),
            )
        return [_prop(r) for r in rows]
    finally:
        await clear_asyncpg_connection(conn)
        await conn.close()


@router.get("/search", response_model=list[PropertyResponse])
async def search_properties(
    q: str = Query(..., min_length=1),
    tenant: TenantContext = Depends(get_verified_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """Search properties for the authenticated tenant."""
    actor = _build_actor_context(tenant, user_id)
    conn = await asyncpg.connect(DSN)
    try:
        async with conn.transaction():
            await bind_asyncpg_connection(conn, actor)
            rows = await conn.fetch(
                "SELECT * FROM app.properties WHERE tenant_id = $2 "
                "AND deleted_at IS NULL AND "
                "(cadastral_number ILIKE $1 OR address_raw ILIKE $1) LIMIT 20",
                f"%{q}%", str(actor.tenant_id),
            )
        return [_prop(r) for r in rows]
    finally:
        await clear_asyncpg_connection(conn)
        await conn.close()


@router.get("/{property_id}", response_model=PropertyResponse)
async def get_property(
    property_id: UUID,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """Get a single property by ID (tenant-scoped via RLS)."""
    actor = _build_actor_context(tenant, user_id)
    conn = await asyncpg.connect(DSN)
    try:
        async with conn.transaction():
            await bind_asyncpg_connection(conn, actor)
            r = await conn.fetchrow(
                "SELECT * FROM app.properties WHERE property_id = $1 "
                "AND tenant_id = $2 AND deleted_at IS NULL",
                str(property_id), str(actor.tenant_id),
            )
        if not r:
            raise HTTPException(status_code=404, detail="Property not found")
        return _prop(r)
    finally:
        await clear_asyncpg_connection(conn)
        await conn.close()


# ══════════════════════════════════════════════════════════════════════════════
# Routes — WRITE (tenant-bound, actor-attributed, outbox-atomic)
# ══════════════════════════════════════════════════════════════════════════════

@router.post("", response_model=PropertyResponse, status_code=status.HTTP_201_CREATED)
async def create_property(
    body: PropertyCreateRequest,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """Create a property for the authenticated tenant.

    Persists a real row to app.properties, binds tenant/actor context,
    attributes created_by/updated_by to the authenticated user, and stages a
    PROPERTY_CREATED outbox event atomically in the same transaction.
    """
    actor = _build_actor_context(tenant, user_id)
    property_id = uuid4()
    now = datetime.now(timezone.utc)

    conn = await asyncpg.connect(DSN)
    try:
        async with conn.transaction():
            await bind_asyncpg_connection(conn, actor)
            await conn.execute(
                """
                INSERT INTO app.properties (
                    property_id, tenant_id, property_type, status,
                    cadastral_number, address_raw, address_parsed,
                    total_area, living_area, kitchen_area, floor, floors_total,
                    build_year, created_by, updated_by
                ) VALUES (
                    $1, $2, $3, $4,
                    $5, $6, '{}'::jsonb,
                    $7, $8, NULL, $9, $10,
                    NULL, $11, $12
                )
                """,
                str(property_id),
                str(actor.tenant_id),
                body.property_type,
                body.status,
                body.cadastral_number or "unspecified",
                body.address_raw or "unspecified",
                body.total_area,
                body.area_living,
                body.floor,
                body.floors_total,
                str(actor.user_id),
                str(actor.user_id),
            )

            await stage_outbox_event_asyncpg(
                conn,
                aggregate_type="Property",
                aggregate_id=property_id,
                event_type="PROPERTY_CREATED",
                payload={
                    "property_id": str(property_id),
                    "tenant_id": str(actor.tenant_id),
                    "address": body.address_raw,
                    "property_type": body.property_type,
                    "status": body.status,
                },
                tenant_id=actor.tenant_id,
                event_id=uuid4(),
                occurred_at=now,
                causation_id=actor.user_id,
            )

            r = await conn.fetchrow(
                "SELECT * FROM app.properties WHERE property_id = $1 "
                "AND tenant_id = $2 AND deleted_at IS NULL",
                str(property_id), str(actor.tenant_id),
            )
            if not r:
                raise HTTPException(status_code=404, detail="Property not found")
            return _prop(r)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to create property: {exc}")
    finally:
        await clear_asyncpg_connection(conn)
        await conn.close()


@router.patch("/{property_id}", response_model=PropertyResponse)
async def update_property(
    property_id: UUID,
    body: PropertyUpdateRequest,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """Update a property (tenant-scoped via RLS, actor attributed)."""
    actor = _build_actor_context(tenant, user_id)
    now = datetime.now(timezone.utc)

    conn = await asyncpg.connect(DSN)
    try:
        async with conn.transaction():
            await bind_asyncpg_connection(conn, actor)
            existing = await conn.fetchrow(
                "SELECT property_id FROM app.properties WHERE property_id = $1 "
                "AND tenant_id = $2 AND deleted_at IS NULL",
                str(property_id), str(actor.tenant_id),
            )
            if not existing:
                raise HTTPException(status_code=404, detail="Property not found")

            set_clauses = []
            params = [str(property_id)]
            idx = 2
            updatable = {
                "status": body.status,
                "address_raw": body.address_raw,
                "total_area": body.total_area,
            }
            col_map = {
                "status": "status",
                "address_raw": "address_raw",
                "total_area": "total_area",
            }
            for field, col in col_map.items():
                if updatable[field] is not None:
                    set_clauses.append(f"{col} = ${idx}")
                    params.append(updatable[field])
                    idx += 1

            if not set_clauses:
                raise HTTPException(status_code=400, detail="No fields to update")

            set_clauses.append(f"updated_by = ${idx}")
            params.append(str(actor.user_id))
            idx += 1
            set_clauses.append("updated_at = clock_timestamp()")

            upd_q = (
                "UPDATE app.properties SET " + ", ".join(set_clauses) +
                f" WHERE property_id = $1 AND tenant_id = ${idx} AND deleted_at IS NULL"
            )
            params.append(str(actor.tenant_id))
            await conn.execute(upd_q, *params)

            await stage_outbox_event_asyncpg(
                conn,
                aggregate_type="Property",
                aggregate_id=property_id,
                event_type="PROPERTY_UPDATED",
                payload={
                    "property_id": str(property_id),
                    "tenant_id": str(actor.tenant_id),
                    "updated_fields": {
                        k: v for k, v in updatable.items() if v is not None
                    },
                },
                tenant_id=actor.tenant_id,
                event_id=uuid4(),
                occurred_at=now,
                causation_id=actor.user_id,
            )

            r = await conn.fetchrow(
                "SELECT * FROM app.properties WHERE property_id = $1 "
                "AND tenant_id = $2 AND deleted_at IS NULL",
                str(property_id), str(actor.tenant_id),
            )
            if not r:
                raise HTTPException(status_code=404, detail="Property not found")
            return _prop(r)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to update property: {exc}")
    finally:
        await clear_asyncpg_connection(conn)
        await conn.close()


@router.delete("/{property_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_property(
    property_id: UUID,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """Soft-delete a property (tenant-scoped via RLS, actor attributed)."""
    actor = _build_actor_context(tenant, user_id)

    conn = await asyncpg.connect(DSN)
    try:
        async with conn.transaction():
            await bind_asyncpg_connection(conn, actor)
            existing = await conn.fetchrow(
                "SELECT property_id FROM app.properties WHERE property_id = $1 "
                "AND tenant_id = $2 AND deleted_at IS NULL",
                str(property_id), str(actor.tenant_id),
            )
            if not existing:
                raise HTTPException(status_code=404, detail="Property not found")

            await conn.execute(
                "UPDATE app.properties SET deleted_at = clock_timestamp(), "
                "updated_by = $2, updated_at = clock_timestamp() "
                "WHERE property_id = $1 AND tenant_id = $3 AND deleted_at IS NULL",
                str(property_id), str(actor.user_id), str(actor.tenant_id),
            )

            await stage_outbox_event_asyncpg(
                conn,
                aggregate_type="Property",
                aggregate_id=property_id,
                event_type="PROPERTY_DELETED",
                payload={
                    "property_id": str(property_id),
                    "tenant_id": str(actor.tenant_id),
                },
                tenant_id=actor.tenant_id,
                event_id=uuid4(),
                causation_id=actor.user_id,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to delete property: {exc}")
    finally:
        await clear_asyncpg_connection(conn)
        await conn.close()
