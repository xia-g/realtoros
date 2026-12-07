"""The HTTP settings path must fail closed, never fall back to registry defaults.

WI-2 acceptance: a runtime role without the privilege on ``public.system_settings``
gets a visible error from the API; the CLI helper is the only caller allowed to
degrade to defaults.
"""

from __future__ import annotations

import pytest

from backend.core.settings import store


class _DeniedSession:
    """Stand-in for an AsyncSession whose role has no SELECT on the settings table."""

    def __init__(self, message: str = "permission denied for table system_settings") -> None:
        self.message = message

    async def execute(self, *args, **kwargs):
        raise PermissionError(self.message)


async def test_get_effective_settings_raises_on_permission_error():
    with pytest.raises(PermissionError, match="system_settings"):
        await store.get_effective_settings(_DeniedSession(), use_cache=False)


async def test_get_effective_settings_does_not_cache_a_denied_read():
    session = _DeniedSession()
    with pytest.raises(PermissionError):
        await store.get_effective_settings(session, tenant_id=None, use_cache=True)
    # The failed read must not populate the cache: the next call asks the database again.
    with pytest.raises(PermissionError):
        await store.get_effective_settings(session, tenant_id=None, use_cache=True)
