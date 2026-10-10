"""Focused tests for the MCP deal governance tools.

These tests exercise the five recovered tools in
``mcp/server/tools/deal_tools.py``:

    check_deal_completeness, validate_document_package, check_deal_status,
    get_next_actions, check_deal_risks

Safety / isolation
------------------
All database access here is **read-only** (SELECT via the tools' own
ComplianceService reads, plus one SELECT to pick a real deal). No rows are
inserted, updated or deleted, and no schema is created. The effective DSN is
the repository's configured database; because there is no proven isolated test
cluster available, these tests deliberately avoid any mutating operation.

They are skipped automatically if the database is unreachable, so the suite
stays green in environments without a database (e.g. pure CI lint runs).
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

BAD_IDENTIFIERS = ["not-a-uuid", "", None, "12345", "00000000-0000-0000-0000-00000000000Z"]
NONEXISTENT = "00000000-0000-0000-0000-000000000001"
ID_TOOLS = (
    "check_deal_completeness",
    "check_deal_status",
    "check_deal_risks",
    "get_next_actions",
)


def _prepare_path() -> None:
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


def _load_tools():
    _prepare_path()
    from mcp.server.tools import deal_tools

    return deal_tools


def _db_reachable() -> bool:
    """Probe the database with a single connection; never mutates."""
    import asyncio

    _prepare_path()
    try:
        from backend.database import async_session_factory, engine
        from sqlalchemy import text

        async def _probe():
            async with async_session_factory() as s:
                await s.execute(text("SELECT 1"))
            await engine.dispose()

        asyncio.run(_probe())
        return True
    except Exception:
        return False


DB_REACHABLE = _db_reachable()


def _pick_real_deal_id() -> str | None:
    import asyncio

    try:
        from backend.database import async_session_factory, engine
        from sqlalchemy import text

        async def _pick():
            async with async_session_factory() as s:
                row = (
                    await s.execute(
                        text("SELECT id FROM deals ORDER BY created_at DESC LIMIT 1")
                    )
                ).mappings().first()
            await engine.dispose()
            return str(row["id"]) if row else None

        return asyncio.run(_pick())
    except Exception:
        return None


@unittest.skipUnless(DB_REACHABLE, "database not reachable")
class TestDealToolIdentifierValidation(unittest.TestCase):
    """Malformed / empty / null identifiers must be rejected cleanly."""

    def setUp(self) -> None:
        self.tools = _load_tools()

    def test_bad_identifiers_rejected(self) -> None:
        for name in ID_TOOLS:
            fn = getattr(self.tools, name)
            for bad in BAD_IDENTIFIERS:
                with self.subTest(tool=name, identifier=bad):
                    out = json.loads(fn(bad))
                    self.assertEqual(out.get("error"), "Invalid deal_id format")

    def test_nonexistent_deal_reported(self) -> None:
        for name in ID_TOOLS:
            fn = getattr(self.tools, name)
            with self.subTest(tool=name):
                out = json.loads(fn(NONEXISTENT))
                self.assertEqual(out.get("error"), "Deal not found")


@unittest.skipUnless(DB_REACHABLE, "database not reachable")
class TestDealToolRealDeal(unittest.TestCase):
    """Read-only assertions against a real persisted deal."""

    def setUp(self) -> None:
        self.tools = _load_tools()
        self.deal_id = _pick_real_deal_id()
        if not self.deal_id:
            self.skipTest("no persisted deals available")

    def test_completeness_schema(self) -> None:
        out = json.loads(self.tools.check_deal_completeness(self.deal_id))
        self.assertIn("compliance_score", out)
        self.assertIn("missing_items", out)
        self.assertIn("stage_summary", out)
        self.assertIsInstance(out["missing_items"], list)

    def test_status_has_compliance_and_risk(self) -> None:
        out = json.loads(self.tools.check_deal_status(self.deal_id))
        self.assertIn("compliance", out)
        self.assertIn("risk", out)
        self.assertIn("level", out["risk"])

    def test_risks_level_is_valid(self) -> None:
        out = json.loads(self.tools.check_deal_risks(self.deal_id))
        self.assertIn(out.get("risk_level"), ("LOW", "MEDIUM", "HIGH", "CRITICAL"))
        self.assertEqual(out.get("deal_id"), self.deal_id)

    def test_next_actions_list(self) -> None:
        out = json.loads(self.tools.get_next_actions(self.deal_id))
        self.assertIsInstance(out.get("next_actions"), list)

    def test_repeated_sequential_calls_are_stable(self) -> None:
        """Each call spins its own event loop; 10 calls must all succeed."""
        score = 0
        for _ in range(10):
            out = json.loads(self.tools.check_deal_completeness(self.deal_id))
            if "compliance_score" in out:
                score += 1
        self.assertEqual(score, 10)


@unittest.skipUnless(DB_REACHABLE, "database not reachable")
class TestValidateDocumentPackage(unittest.TestCase):
    """validate_document_package against the real document_requirements table."""

    def setUp(self) -> None:
        self.tools = _load_tools()

    def test_incomplete_package(self) -> None:
        out = json.loads(self.tools.validate_document_package("purchase", []))
        self.assertEqual(out.get("completeness"), 0)
        self.assertTrue(out.get("missing_required"))

    def test_complete_package(self) -> None:
        out = json.loads(
            self.tools.validate_document_package(
                "purchase",
                ["dkp", "acceptance_act", "egrn_extract", "payment_order"],
            )
        )
        self.assertEqual(out.get("completeness"), 100)
        self.assertEqual(out.get("missing_required"), [])

    def test_unknown_deal_type_errors(self) -> None:
        out = json.loads(self.tools.validate_document_package("NOPE_NOT_A_TYPE", []))
        self.assertIn("error", out)


if __name__ == "__main__":
    unittest.main()
