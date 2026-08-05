"""pytest configuration for compliance tests.

Configures asyncio mode and test discovery.
"""

from __future__ import annotations

import pytest


# ── asyncio mode ─────────────────────────────────────────────────
# Enable async test functions without @pytest.mark.asyncio
# Works with pytest-asyncio >= 0.17

pytest_plugins = ("pytest_asyncio",)


def pytest_configure(config):
    """Register custom markers and enable asyncio auto-mode."""
    config.addinivalue_line(
        "markers",
        "asyncio: mark test as async (auto-detected via filename pattern)",
    )
    config.option.asyncio_mode = "auto"
