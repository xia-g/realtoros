"""Platform settings API — every tunable parameter of the installation.

Backed by the canonical tables: ``public.system_settings`` (global values) and
``public.tenant_configurations.settings`` (per-tenant overrides). The typed
registry in :mod:`backend.core.settings.registry` decides which keys exist and
what values are valid — the API never accepts an arbitrary key.

Endpoints:
  GET   /platform/settings           — effective values with metadata and source
  GET   /platform/settings/registry  — the registry itself (types, defaults, ranges)
  PUT   /platform/settings           — admin: update global or tenant-scoped values
  GET   /platform/domains            — domain prefixes derived from the settings
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import (
    TenantContext,
    get_session,
    get_verified_tenant_context,
)
from backend.core.settings import (
    REGISTRY,
    SettingValueError,
    UnknownSettingError,
    describe_settings,
    set_settings,
)
from backend.core.settings.registry import CATEGORIES

router = APIRouter(prefix="/settings", tags=["Platform Settings"])

#: Roles allowed to read settings (writes are admin-only).
SETTINGS_READ_ROLES = frozenset({"admin", "manager"})
SETTINGS_WRITE_ROLES = frozenset({"admin"})


class SettingsUpdate(BaseModel):
    """Body of ``PUT /platform/settings``."""

    scope: str = Field(default="global", pattern="^(global|tenant)$")
    settings: dict[str, Any] = Field(
        ...,
        description="Map of registry key → new value; unknown keys are rejected",
        min_length=1,
    )


def _require_role(tenant: TenantContext, allowed: frozenset[str], action: str) -> None:
    role = (tenant.role_code or "").strip().lower()
    if role not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"SETTINGS_{action}_FORBIDDEN",
        )


def _serialize(item: dict[str, Any]) -> dict[str, Any]:
    if item.get("secret"):
        item = {**item, "value": None, "default": None}
    return item


@router.get("")
async def list_settings(
    tenant: TenantContext = Depends(get_verified_tenant_context),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Effective value of every setting, its default, and where the value came from."""
    _require_role(tenant, SETTINGS_READ_ROLES, "READ")
    items = [_serialize(item) for item in await describe_settings(session, tenant_id=tenant.tenant_id)]
    return {
        "settings": {item["key"]: item["value"] for item in items if not item["secret"]},
        "items": items,
        "categories": {name: list(keys) for name, keys in CATEGORIES.items()},
        "count": len(items),
        "scope": {"tenant_id": str(tenant.tenant_id), "role": tenant.role_code},
    }


@router.get("/registry")
async def settings_registry(
    tenant: TenantContext = Depends(get_verified_tenant_context),
) -> dict[str, Any]:
    """The declarative contract: every key, its type, default, range and category."""
    _require_role(tenant, SETTINGS_READ_ROLES, "READ")
    return {
        "items": [
            {
                "key": spec.key,
                "type": spec.value_type,
                "default": spec.default,
                "category": spec.category,
                "description": spec.description,
                "minimum": spec.minimum,
                "maximum": spec.maximum,
                "tenant_overridable": spec.tenant_overridable,
                "secret": spec.secret,
                "choices": list(spec.choices),
            }
            for spec in REGISTRY.values()
        ],
        "categories": {name: list(keys) for name, keys in CATEGORIES.items()},
        "count": len(REGISTRY),
    }


@router.put("")
async def update_settings(
    payload: SettingsUpdate,
    tenant: TenantContext = Depends(get_verified_tenant_context),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Persist validated values globally or for the caller's tenant (admin only)."""
    _require_role(tenant, SETTINGS_WRITE_ROLES, "WRITE")
    try:
        updated = await set_settings(
            session,
            payload.settings,
            scope=payload.scope,
            tenant_id=tenant.tenant_id,
            updated_by=tenant.user_id,
        )
    except UnknownSettingError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "UNKNOWN_SETTING", "key": str(exc.args[0])},
        ) from exc
    except SettingValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "INVALID_SETTING_VALUE", "message": str(exc)},
        ) from exc
    if any(str(key).startswith("ai.llm.") for key in updated):
        from backend.ai.llm_launcher import llm_launcher
        from backend.ai.task_config import invalidate_task_ai_config
        from backend.core.settings import get_effective_settings

        invalidate_task_ai_config()
        try:
            effective = await get_effective_settings(session, use_cache=False)
            await llm_launcher.apply_settings_change(effective)
        except Exception as exc:  # noqa: BLE001 — settings are saved; report the launch error
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"code": "LLM_RESTART_FAILED", "message": str(exc)},
            ) from exc
    return {"updated": updated, "scope": payload.scope, "count": len(updated)}


@router.get("/domains")
async def domain_configuration(
    tenant: TenantContext = Depends(get_verified_tenant_context),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Domain prefixes and SSL flag, resolved from the settings table."""
    _require_role(tenant, SETTINGS_READ_ROLES, "READ")
    values = {
        item["key"]: item["value"]
        for item in await describe_settings(session, tenant_id=tenant.tenant_id)
    }
    primary = values["domain.primary"]
    scheme = "https" if values["domain.ssl_enabled"] else "http"
    return {
        "primary_domain": primary,
        "ssl_enabled": values["domain.ssl_enabled"],
        "domains": {
            "api": f"{scheme}://{values['domain.api_subdomain']}.{primary}",
            "crm": f"{scheme}://{values['domain.crm_subdomain']}.{primary}",
            "admin": f"{scheme}://{values['domain.admin_subdomain']}.{primary}",
            "executive": f"{scheme}://{values['domain.executive_subdomain']}.{primary}",
            "analytics": f"{scheme}://{values['domain.analytics_subdomain']}.{primary}",
        },
    }
