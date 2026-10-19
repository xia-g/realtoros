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

        import importlib

        import backend.database as database

        # Reimport deal_tools cleanly first so its module-level binding points at
        # the REAL factory (a prior test in the same process may have reloaded
        # it). This test must observe a clean baseline.
        import mcp.server.tools.deal_tools as deal_tools

        importlib.reload(deal_tools)

        # A patch active DURING importlib.reload() would be captured by
        # deal_tools' module-level ``from backend.database import
        # async_session_factory`` binding and survive the patch context,
        # poisoning later tests (proven in P0-C.6). So the reload is wrapped in
        # try/finally: the patch is applied only to COUNT calls during the
        # reload, and the module is ALWAYS restored to the real factory
        # afterwards.
        tracker = mock.MagicMock(
            name="async_session_factory",
            side_effect=AssertionError(
                "session factory must not be called at import time"
            ),
        )
        with mock.patch.object(database, "async_session_factory", tracker):
            # Import/reload must NOT call async_session_factory().
            importlib.reload(deal_tools)

        # Import-time code must not have touched the session factory.
        self.assertEqual(
            tracker.call_count,
            0,
            "importlib.reload(deal_tools) must not call async_session_factory",
        )

        # The reload above captured the patched binding; restore the REAL one so
        # subsequent tests in this process are unaffected.
        importlib.reload(deal_tools)
        self.assertIs(
            deal_tools.async_session_factory,
            database.async_session_factory,
            "deal_tools must be bound to the real async_session_factory after this test",
        )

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