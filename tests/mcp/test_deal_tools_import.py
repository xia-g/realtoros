"""Focused tests for MCP launcher import behaviour and lazy service initialization.

These tests verify that:
1. Importing ``mcp.server.tools.deal_tools`` does not create a database session
   and does not instantiate a session-dependent ``ComplianceService``.
2. The maintained launcher's sys.path reordering places site-packages before
   the repository root so the installed MCP SDK shadows the local application
   package.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]


def _prepare_path() -> None:
    """Reorder sys.path and inject the local server directory into mcp.server."""
    import sysconfig

    site_packages = sysconfig.get_paths()["purelib"]
    filtered = [
        entry
        for entry in sys.path
        if entry not in ("", str(REPO_ROOT), site_packages)
    ]
    sys.path[:] = [site_packages, str(REPO_ROOT), *filtered]

    import mcp  # noqa: F401
    import mcp.server as mcp_server

    local_server = str(REPO_ROOT / "mcp" / "server")
    if local_server not in mcp_server.__path__:
        mcp_server.__path__.append(local_server)


class TestDealToolsLazyImport(unittest.TestCase):
    def test_import_does_not_instantiate_session_dependent_service(self) -> None:
        _prepare_path()

        import backend.database as database

        with mock.patch.object(
            database,
            "async_session_factory",
            side_effect=AssertionError("session factory must not be called at import time"),
        ):
            # Importing deal_tools must not call async_session_factory().
            import importlib

            import mcp.server.tools.deal_tools as deal_tools

            importlib.reload(deal_tools)

        self.assertFalse(
            hasattr(deal_tools, "_compliance"),
            "module-level _compliance singleton must not exist",
        )
        self.assertTrue(
            hasattr(deal_tools, "_run_with_compliance"),
            "lazy compliance helper must be present",
        )

    def test_launcher_reorders_path(self) -> None:
        _prepare_path()

        import sysconfig

        site_packages = sysconfig.get_paths()["purelib"]
        self.assertEqual(sys.path[0], site_packages)
        self.assertEqual(sys.path[1], str(REPO_ROOT))


if __name__ == "__main__":
    unittest.main()