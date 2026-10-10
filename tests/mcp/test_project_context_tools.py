"""Focused tests for the MCP project-memory context tools.

Covers:
1. ``domain_context`` resolves domains that have a documentation directory
   (``crm``) using the canonical docs on disk.
2. ``domain_context('accounting')`` remains intact (curated doc set + auto-scans).
3. Unknown domains return an explicit error rather than fabricated content.
4. ``project_context`` does not recurse (regression guard for the earlier
   self-call defect).

These tests read from the repository's ``docs/`` tree only — no database, no
network. They follow the path-preparation convention used by
``test_deal_tools_import.py``.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _prepare_path() -> None:
    """Reorder sys.path and inject the local server directory into mcp.server."""
    import sys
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


class TestDomainContext(unittest.TestCase):
    def setUp(self) -> None:
        _prepare_path()
        from mcp.server.tools import project_tools

        self.project_tools = project_tools

    def test_crm_domain_resolves_canonical_doc(self) -> None:
        """crm has docs/crm/crm_service_layer.md — must resolve, not error."""
        result = json.loads(self.project_tools.domain_context("crm"))
        self.assertNotIn("error", result, f"crm should resolve: {result}")
        self.assertIn("crm/crm_service_layer.md", result)
        self.assertTrue(result["crm/crm_service_layer.md"].strip())

    def test_accounting_domain_unchanged(self) -> None:
        result = json.loads(self.project_tools.domain_context("accounting"))
        self.assertNotIn("error", result)
        # curated doc must be present
        self.assertIn("accounting/architecture.md", result)
        # auto-scanned subdir doc must be present
        self.assertIn("accounting/validation/e2e.md", result)

    def test_unknown_domain_returns_explicit_error(self) -> None:
        for domain in ("deal", "knowledge", "auth", "definitely_not_a_domain"):
            result = json.loads(self.project_tools.domain_context(domain))
            self.assertIn("error", result, f"{domain} must error")
            self.assertIn("Unknown domain", result["error"])

    def test_unknown_domain_does_not_fall_back_to_accounting(self) -> None:
        """An unknown domain must never silently return accounting content."""
        result = json.loads(self.project_tools.domain_context("knowledge"))
        self.assertNotIn("accounting/architecture.md", result)


class TestProjectContextRegression(unittest.TestCase):
    def setUp(self) -> None:
        _prepare_path()
        from mcp.server.tools import project_tools

        self.project_tools = project_tools

    def test_project_context_does_not_recurse(self) -> None:
        """Regression guard: project_context must return a dict, not recurse."""
        raw = self.project_tools.project_context()
        parsed = json.loads(raw)
        for key in ("vision", "architecture", "entities", "roadmap", "status", "rules", "skills"):
            self.assertIn(key, parsed)


if __name__ == "__main__":
    unittest.main()
