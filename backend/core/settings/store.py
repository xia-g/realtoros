"""Read and write platform settings in the canonical settings tables.

Storage layout (canonical DDL, no schema changes):
  * ``public.system_settings`` — global ``setting_key`` → ``setting_value`` JSONB.
  * ``public.tenant_configurations.settings`` — optional per-tenant overrides
    for the keys declared ``tenant_overridable`` in the registry.

Resolution order for one key: registry default → global row → tenant override.
Values are validated against :mod:`backend.core.settings.registry` on read
(invalid stored values fall back to the default and are logged) and on write
(invalid input raises before anything is persisted).
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Mapping
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.settings.registry import (
    REGISTRY,
    SettingSpec,
    SettingValueError,
    coerce_mapping,
    get_spec,
)

logger = logging.getLogger(__name__)

#: Seconds an in-process snapshot of the settings is reused.
CACHE_TTL_SECONDS = 60.0

_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def invalidate_settings_cache(tenant_id: UUID | str | None = None) -> None:
    """Drop cached snapshots (all of them, or one tenant's)."""
    if tenant_id is None:
        _cache.clear()
    else:
        _cache.pop(_cache_key(tenant_id), None)


def _cache_key(tenant_id: UUID | str | None) -> str:
    return "" if tenant_id is None else str(tenant_id)


def _defaults() -> dict[str, Any]:
    return {key: spec.default for key, spec in REGISTRY.items()}


async def _fetch_global(session: AsyncSession) -> dict[str, Any]:
    rows = (
        await session.execute(
            text("SELECT setting_key, setting_value FROM public.system_settings")
        )
    ).all()
    return {row[0]: row[1] for row in rows}


async def _fetch_tenant(session: AsyncSession, tenant_id: UUID | str) -> dict[str, Any]:
    row = (
        await session.execute(
            text(
                "SELECT settings FROM public.tenant_configurations "
                "WHERE tenant_id = CAST(:tenant_id AS uuid)"
            ),
            {"tenant_id": str(tenant_id)},
        )
    ).first()
    if row is None or row[0] is None:
        return {}
    value = row[0]
    if isinstance(value, str):  # driver returned raw JSON text
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            logger.warning("tenant_configurations.settings is not valid JSON; ignored")
            return {}
    return value if isinstance(value, dict) else {}


def _apply(
    target: dict[str, Any],
    raw_values: Mapping[str, Any],
    *,
    source: str,
    tenant_scope: bool,
) -> None:
    for key, raw in raw_values.items():
        spec: SettingSpec | None = REGISTRY.get(key)
        if spec is None:
            logger.warning("unknown setting %r in %s; ignored", key, source)
            continue
        if tenant_scope and not spec.tenant_overridable:
            logger.warning("setting %r is not tenant-overridable; ignored", key)
            continue
        try:
            target[key] = spec.coerce(raw)
        except SettingValueError as exc:
            logger.warning("invalid stored value for %r in %s: %s", key, source, exc)


async def get_effective_settings(
    session: AsyncSession,
    *,
    tenant_id: UUID | str | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Resolve every registry key: default → global row → tenant override."""
    key = _cache_key(tenant_id)
    if use_cache:
        cached = _cache.get(key)
        if cached is not None and cached[0] > time.monotonic():
            return dict(cached[1])

    values = _defaults()
    _apply(values, await _fetch_global(session), source="system_settings", tenant_scope=False)
    if tenant_id is not None:
        _apply(
            values,
            await _fetch_tenant(session, tenant_id),
            source="tenant_configurations",
            tenant_scope=True,
        )

    if use_cache:
        _cache[key] = (time.monotonic() + CACHE_TTL_SECONDS, dict(values))
    return values


async def get_setting(
    session: AsyncSession,
    key: str,
    *,
    tenant_id: UUID | str | None = None,
    use_cache: bool = True,
) -> Any:
    """Effective value of one setting; raises ``UnknownSettingError`` for typos."""
    get_spec(key)
    values = await get_effective_settings(
        session, tenant_id=tenant_id, use_cache=use_cache
    )
    return values[key]


async def describe_settings(
    session: AsyncSession,
    *,
    tenant_id: UUID | str | None = None,
) -> list[dict[str, Any]]:
    """Every registry key with its effective value and where that value came from."""
    global_values = await _fetch_global(session)
    tenant_values = await _fetch_tenant(session, tenant_id) if tenant_id is not None else {}

    effective = _defaults()
    _apply(effective, global_values, source="system_settings", tenant_scope=False)
    if tenant_id is not None:
        _apply(
            effective,
            tenant_values,
            source="tenant_configurations",
            tenant_scope=True,
        )

    described: list[dict[str, Any]] = []
    for key, spec in REGISTRY.items():
        if key in tenant_values and spec.tenant_overridable:
            source = "tenant"
        elif key in global_values:
            source = "global"
        else:
            source = "default"
        described.append(
            {
                "key": key,
                "value": effective[key],
                "default": spec.default,
                "source": source,
                "type": spec.value_type,
                "category": spec.category,
                "description": spec.description,
                "minimum": spec.minimum,
                "maximum": spec.maximum,
                "tenant_overridable": spec.tenant_overridable,
                "secret": spec.secret,
            }
        )
    return described


async def set_settings(
    session: AsyncSession,
    values: Mapping[str, Any],
    *,
    scope: str = "global",
    tenant_id: UUID | str | None = None,
    updated_by: UUID | str | None = None,
) -> dict[str, Any]:
    """Validate and persist ``values``; returns the coerced mapping.

    ``scope="global"`` writes ``public.system_settings``; ``scope="tenant"``
    merges into ``public.tenant_configurations.settings`` for ``tenant_id``.
    The caller owns the transaction (``commit``/``rollback``).
    """
    if scope not in {"global", "tenant"}:
        raise SettingValueError(f"unknown scope {scope!r}; expected 'global' or 'tenant'")
    if not values:
        raise SettingValueError("no settings supplied")

    coerced = coerce_mapping(values)

    if scope == "tenant":
        if tenant_id is None:
            raise SettingValueError("tenant_id is required for tenant-scoped settings")
        not_overridable = sorted(
            key for key in coerced if not get_spec(key).tenant_overridable
        )
        if not_overridable:
            raise SettingValueError(
                "settings are global-only and cannot be overridden per tenant: "
                + ", ".join(not_overridable)
            )
        await session.execute(
            text(
                "INSERT INTO public.tenant_configurations AS tc "
                "(tenant_id, settings) "
                "VALUES (CAST(:tenant_id AS uuid), CAST(:payload AS jsonb)) "
                "ON CONFLICT (tenant_id) DO UPDATE "
                "SET settings = tc.settings || EXCLUDED.settings, "
                "    updated_at = clock_timestamp()"
            ),
            {
                "tenant_id": str(tenant_id),
                "payload": json.dumps(coerced, ensure_ascii=False),
            },
        )
        await session.flush()
        invalidate_settings_cache(tenant_id)
        return coerced

    for key, value in coerced.items():
        await session.execute(
            text(
                "INSERT INTO public.system_settings AS ss "
                "(setting_key, setting_value, description, updated_by, updated_at) "
                "VALUES (:key, CAST(:value AS jsonb), :description, "
                "        CAST(:updated_by AS uuid), clock_timestamp()) "
                "ON CONFLICT (setting_key) DO UPDATE "
                "SET setting_value = EXCLUDED.setting_value, "
                "    description = EXCLUDED.description, "
                "    updated_by = EXCLUDED.updated_by, "
                "    updated_at = clock_timestamp()"
            ),
            {
                "key": key,
                "value": json.dumps(value, ensure_ascii=False),
                "description": get_spec(key).description,
                "updated_by": None if updated_by is None else str(updated_by),
            },
        )
    await session.flush()
    invalidate_settings_cache()
    return coerced


def load_effective_settings_sync(
    dsn: str,
    *,
    tenant_id: UUID | str | None = None,
) -> dict[str, Any]:
    """Synchronous snapshot for CLI entry points (no async session available).

    Falls back to registry defaults when the database or the settings table is
    unreachable — a maintenance CLI must never fail because of a missing row.
    """
    from sqlalchemy import create_engine

    values = _defaults()
    try:
        engine = create_engine(dsn, future=True)
        try:
            with engine.connect() as conn:
                rows = conn.execute(
                    text("SELECT setting_key, setting_value FROM public.system_settings")
                ).all()
                _apply(
                    values,
                    {row[0]: row[1] for row in rows},
                    source="system_settings",
                    tenant_scope=False,
                )
                if tenant_id is not None:
                    row = conn.execute(
                        text(
                            "SELECT settings FROM public.tenant_configurations "
                            "WHERE tenant_id = CAST(:tenant_id AS uuid)"
                        ),
                        {"tenant_id": str(tenant_id)},
                    ).first()
                    if row is not None and isinstance(row[0], dict):
                        _apply(
                            values,
                            row[0],
                            source="tenant_configurations",
                            tenant_scope=True,
                        )
        finally:
            engine.dispose()
    except Exception as exc:  # noqa: BLE001 - CLI must degrade, not crash
        logger.warning("settings unavailable from database (%s); using defaults", exc)
    return values
