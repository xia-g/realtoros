"""Configurable platform settings backed by the canonical ``public.system_settings``.

Everything an operator may tune without a deploy — retention periods, SLA
windows, limits, regional defaults — lives here as a typed registry entry and
is stored in the database, not in code.
"""

from __future__ import annotations

from backend.core.settings.registry import (
    REGISTRY,
    SettingSpec,
    SettingValueError,
    UnknownSettingError,
    coerce_value,
    get_spec,
)
from backend.core.settings.store import (
    describe_settings,
    invalidate_settings_cache,
    get_effective_settings,
    get_setting,
    load_effective_settings_sync,
    set_settings,
)

__all__ = [
    "REGISTRY",
    "SettingSpec",
    "SettingValueError",
    "UnknownSettingError",
    "coerce_value",
    "get_spec",
    "describe_settings",
    "get_effective_settings",
    "get_setting",
    "invalidate_settings_cache",
    "load_effective_settings_sync",
    "set_settings",
]
