"""Local LLM server control API (admin panel).

The server is launched by the backend from the ``ai.llm.*`` settings; these
routes expose its state and let an admin start, stop or restart it without
touching systemd.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from backend.ai.llm_launcher import llm_launcher
from backend.api.dependencies import TenantContext, get_verified_tenant_context

router = APIRouter(prefix="/llm", tags=["Platform LLM"])

READ_ROLES = frozenset({"admin", "manager"})
WRITE_ROLES = frozenset({"admin"})


def _require_role(tenant: TenantContext, allowed: frozenset[str], action: str) -> None:
    role = (tenant.role_code or "").strip().lower()
    if role not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"LLM_{action}_FORBIDDEN",
        )


@router.get("/status")
async def llm_status(
    tenant: TenantContext = Depends(get_verified_tenant_context),
) -> dict[str, Any]:
    _require_role(tenant, READ_ROLES, "READ")
    return llm_launcher.status()


@router.post("/start")
async def llm_start(
    tenant: TenantContext = Depends(get_verified_tenant_context),
) -> dict[str, Any]:
    _require_role(tenant, WRITE_ROLES, "CONTROL")
    return await llm_launcher.ensure_started()


@router.post("/stop")
async def llm_stop(
    tenant: TenantContext = Depends(get_verified_tenant_context),
) -> dict[str, Any]:
    _require_role(tenant, WRITE_ROLES, "CONTROL")
    current = llm_launcher.status()
    if current["state"] == "external" and not current["owned"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="LLM_EXTERNAL_NOT_OWNED: server was not started by the backend",
        )
    return await llm_launcher.stop()


@router.post("/restart")
async def llm_restart(
    tenant: TenantContext = Depends(get_verified_tenant_context),
) -> dict[str, Any]:
    _require_role(tenant, WRITE_ROLES, "CONTROL")
    return await llm_launcher.restart()
