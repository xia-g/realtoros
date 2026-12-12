"""API keys for agents and integrations — issue, list and revoke.

Endpoints (all admin-only, tenant-scoped):
  POST   /api-keys            — create a key; the secret is returned exactly once
  GET    /api-keys            — list key metadata (never the secret or its hash)
  DELETE /api-keys/{key_id}   — revoke (soft: ``revoked_at``), idempotent

Callers authenticate with ``X-API-Key: <secret>``; the middleware in
:mod:`backend.core.middleware.api_key` resolves the key through
``app.authenticate_api_key`` and continues with a short-lived internal JWT, so
the rest of the API needs no special casing. A key acts as its owning user and
stops working as soon as that user loses the membership, the key expires or it
is revoked.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import (
    TenantContext,
    get_session,
    get_verified_tenant_context,
)
from backend.core.auth.api_keys import generate_api_key, hash_api_key

router = APIRouter(prefix="/api-keys", tags=["API Keys"])

ADMIN_ROLE = "admin"


class APIKeyCreate(BaseModel):
    """Body of ``POST /api-keys``."""

    name: str = Field(..., min_length=1, max_length=100)
    user_id: UUID | None = Field(
        default=None,
        description="User the key acts as; defaults to the caller",
    )
    expires_at: datetime | None = Field(
        default=None,
        description="Absolute expiry (UTC); omitted means no expiry",
    )
    scopes: list[str] = Field(
        default_factory=list,
        description="Informational scopes recorded with the key",
        max_length=32,
    )


def _require_admin(tenant: TenantContext) -> None:
    if (tenant.role_code or "").strip().lower() != ADMIN_ROLE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "API_KEY_ADMIN_REQUIRED",
                    "message": "Only an admin can manage API keys."},
        )


def _serialize(row: Any) -> dict[str, Any]:
    return {
        "key_id": str(row["key_id"]),
        "name": row["name"],
        "key_prefix": row["key_prefix"],
        "user_id": str(row["user_id"]),
        "scopes": list(row["scopes"] or []),
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        "expires_at": row["expires_at"].isoformat() if row["expires_at"] else None,
        "revoked_at": row["revoked_at"].isoformat() if row["revoked_at"] else None,
        "last_used_at": row["last_used_at"].isoformat() if row["last_used_at"] else None,
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_api_key(
    payload: APIKeyCreate,
    response: Response,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Create a key and return its secret once; only the hash is stored."""
    _require_admin(tenant)
    if tenant.tenant_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "API_KEY_TENANT_UNRESOLVED",
                    "message": "The token carries no tenant."},
        )

    target_user_id = payload.user_id or tenant.user_id
    if payload.expires_at is not None:
        expires_at = payload.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "API_KEY_EXPIRY_IN_PAST",
                        "message": "expires_at must be in the future."},
            )
    else:
        expires_at = None

    membership = await session.execute(
        text(
            "SELECT tenant_id FROM app.login_membership(:u) WHERE tenant_id = :t LIMIT 1"
        ),
        {"u": str(target_user_id), "t": str(tenant.tenant_id)},
    )
    if membership.first() is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "API_KEY_MEMBERSHIP_NOT_FOUND",
                    "message": "The user has no active membership in this tenant."},
        )

    secret_value, key_prefix = generate_api_key()
    row = (
        await session.execute(
            text(
                """
                INSERT INTO public.api_keys
                    (tenant_id, user_id, name, key_prefix, key_hash,
                     scopes, expires_at, created_by)
                VALUES
                    (:tenant_id, :user_id, :name, :key_prefix, :key_hash,
                     :scopes, :expires_at, :created_by)
                RETURNING key_id, name, key_prefix, user_id, scopes,
                          created_at, expires_at, revoked_at, last_used_at
                """
            ),
            {
                "tenant_id": str(tenant.tenant_id),
                "user_id": str(target_user_id),
                "name": payload.name.strip(),
                "key_prefix": key_prefix,
                "key_hash": hash_api_key(secret_value),
                "scopes": payload.scopes,
                "expires_at": expires_at,
                "created_by": str(tenant.user_id),
            },
        )
    ).mappings().one()

    response.headers["Cache-Control"] = "no-store"
    return {"api_key": _serialize(row), "key": secret_value}


@router.get("")
async def list_api_keys(
    tenant: TenantContext = Depends(get_verified_tenant_context),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """List key metadata for the current tenant; secrets and hashes never leave the DB."""
    _require_admin(tenant)
    rows = (
        await session.execute(
            text(
                """
                SELECT key_id, name, key_prefix, user_id, scopes,
                       created_at, expires_at, revoked_at, last_used_at
                FROM public.api_keys
                WHERE tenant_id = :tenant_id
                ORDER BY created_at DESC
                """
            ),
            {"tenant_id": str(tenant.tenant_id)},
        )
    ).mappings().all()
    return {"items": [_serialize(row) for row in rows]}


@router.delete("/{key_id}")
async def revoke_api_key(
    key_id: UUID,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Revoke a key (soft delete). Revoking an already revoked key is a no-op."""
    _require_admin(tenant)
    row = (
        await session.execute(
            text(
                """
                UPDATE public.api_keys
                   SET revoked_at = COALESCE(revoked_at, now())
                 WHERE key_id = :key_id AND tenant_id = :tenant_id
                RETURNING key_id, revoked_at
                """
            ),
            {"key_id": str(key_id), "tenant_id": str(tenant.tenant_id)},
        )
    ).mappings().first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "API_KEY_NOT_FOUND", "message": "No such API key."},
        )
    return {"key_id": str(row["key_id"]),
            "revoked_at": row["revoked_at"].isoformat() if row["revoked_at"] else None}
