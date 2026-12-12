"""Agent API keys — non-human credentials for agents and integrations.

An agent (MCP client, a script, an n8n flow) previously had to log in as a human:
there was no way to issue a key that is not somebody's password. This router owns
that surface:

  GET    /settings/agent-keys              — list the keys of the tenant (no secrets)
  POST   /settings/agent-keys              — create a key; the plaintext is returned once
  POST   /settings/agent-keys/{id}/revoke  — revoke a key

Only the sha256 of a token is stored (``public.agent_api_keys``), so the plaintext
cannot be recovered: a lost key is rotated, not revealed. Reading is allowed to
admins and managers, writing only to admins.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import TenantContext, get_session, get_verified_tenant_context

router = APIRouter(prefix="/agent-keys", tags=["Agent API keys"])

READ_ROLES = frozenset({"admin", "manager"})
WRITE_ROLES = frozenset({"admin"})

#: Prefix on every issued token, so a leaked string is recognisable.
TOKEN_PREFIX = "rag_"  # realtoros agent

#: Scopes an operator can grant. Kept explicit: an unknown scope is a typo, not a feature.
KNOWN_SCOPES = frozenset({"deals:read", "deals:write", "documents:read", "documents:write", "projects:read", "admin"})


class KeyCreate(BaseModel):
    """Body of ``POST /settings/agent-keys``."""

    label: str = Field(..., min_length=1, max_length=120, description="Who uses the key")
    scopes: list[str] = Field(default_factory=list, description="Subset of the known scopes")


def _require_role(tenant: TenantContext, allowed: frozenset[str], action: str) -> None:
    if (tenant.role_code or "").strip().lower() not in allowed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"AGENT_KEYS_{action}_FORBIDDEN")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "key_id": str(row["key_id"]),
        "label": row["label"],
        "token_prefix": row["token_prefix"],
        "scopes": list(row["scopes"] or []),
        "is_active": row["is_active"],
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        "created_by": str(row["created_by"]) if row["created_by"] else None,
        "last_used_at": row["last_used_at"].isoformat() if row["last_used_at"] else None,
        "revoked_at": row["revoked_at"].isoformat() if row["revoked_at"] else None,
    }


@router.get("")
async def list_agent_keys(
    tenant: TenantContext = Depends(get_verified_tenant_context),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _require_role(tenant, READ_ROLES, "READ")
    rows = (
        await session.execute(
            text(
                """
                SELECT key_id, label, token_prefix, scopes, is_active,
                       created_at, created_by, last_used_at, revoked_at
                  FROM public.agent_api_keys
                 WHERE tenant_id = :tid
                 ORDER BY created_at DESC
                """
            ),
            {"tid": tenant.tenant_id},
        )
    ).mappings().all()
    return {"items": [_row_to_dict(row) for row in rows], "known_scopes": sorted(KNOWN_SCOPES)}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_agent_key(
    body: KeyCreate,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _require_role(tenant, WRITE_ROLES, "WRITE")

    unknown = sorted(set(body.scopes) - KNOWN_SCOPES)
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"UNKNOWN_SCOPES: {', '.join(unknown)}",
        )

    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    prefix = token[:12]
    row = (
        await session.execute(
            text(
                """
                INSERT INTO public.agent_api_keys (tenant_id, label, token_prefix, token_hash, scopes, created_by)
                VALUES (:tid, :label, :prefix, :hash, :scopes, :uid)
                RETURNING key_id, label, token_prefix, scopes, is_active, created_at, created_by,
                          last_used_at, revoked_at
                """
            ),
            {
                "tid": tenant.tenant_id,
                "label": body.label.strip(),
                "prefix": prefix,
                "hash": _hash(token),
                "scopes": body.scopes,
                "uid": tenant.user_id,
            },
        )
    ).mappings().one()
    await session.commit()

    return {
        "key": _row_to_dict(row),
        #: The only time the plaintext exists: show it, copy it, then it is gone.
        "token": token,
        "warning": "Сохраните ключ сейчас: в базе хранится только его хэш, повторно показать нельзя.",
    }


@router.post("/{key_id}/revoke")
async def revoke_agent_key(
    key_id: str,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _require_role(tenant, WRITE_ROLES, "WRITE")
    result = await session.execute(
        text(
            """
            UPDATE public.agent_api_keys
               SET is_active = false, revoked_at = :now
             WHERE key_id = :kid AND tenant_id = :tid AND revoked_at IS NULL
            """
        ),
        {"kid": key_id, "tid": tenant.tenant_id, "now": datetime.now(timezone.utc)},
    )
    await session.commit()
    if result.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="AGENT_KEY_NOT_FOUND")
    return {"status": "revoked", "key_id": key_id}
