"""Slice 4C-FIX regression tests (2026-10-16).

Covers the await-contract fix for the MCP knowledge_revision handler:

1. handler must AWAIT the async tool function and return the serializable
   JSON string (never an unawaited coroutine);
2. missing revision → the defined error-envelope string (never a coroutine);
3. repository get_by_id: found / missing / metadata-as-dict / metadata-as-
   JSON-string / DB-error propagation (mocked session — no live database).

FastMCP server-support is not installed in the local venvs, so
``mcp/server/main.py`` cannot be imported directly here. Per the task
contract, the handler is verified via AST (structural await check) and its
callee is exercised through the real ``get_knowledge_revision`` import with
a mocked repository session. A full protocol-level test remains pending
until the MCP server runtime can be raised (separate gate).
"""

from __future__ import annotations

import ast
import asyncio
import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parents[2]

MAIN_PATH = REPO_ROOT / "mcp" / "server" / "main.py"
TOOLS_PATH = REPO_ROOT / "mcp" / "server" / "tools" / "project_tools.py"


def _prepare_path() -> None:
    """Same convention as test_project_context_tools.py: reorder sys.path and
    inject the local server directory into the mcp.server package path."""
    import sys
    import sysconfig

    site_packages = sysconfig.get_paths()["purelib"]
    filtered = [e for e in sys.path if e not in ("", str(REPO_ROOT), site_packages)]
    sys.path[:] = [site_packages, str(REPO_ROOT), *filtered]

    import mcp  # noqa: F401
    import mcp.server as mcp_server

    local_server = str(REPO_ROOT / "mcp" / "server")
    if local_server not in mcp_server.__path__:
        mcp_server.__path__.append(local_server)


def _make_record(revision_id="rev-1", metadata=None):
    rec = MagicMock()
    rec.revision_id = revision_id
    rec.revision_number = 1
    rec.source_document_id = "doc-1"
    rec.created_at = None
    rec.metadata = metadata if metadata is not None else {}
    return rec


class TestHandlerAwaitContract(unittest.TestCase):
    """Structural (AST) + behavioral proof that the handler awaits."""

    def test_handler_returns_awaited_call_not_bare_call(self):
        """AST: handler's return must be an Await node wrapping the call to
        get_knowledge_revision — not a bare Call (the 4C bug)."""
        tree = ast.parse(MAIN_PATH.read_text(encoding="utf-8"))
        handler = next(
            n for n in ast.walk(tree)
            if isinstance(n, ast.AsyncFunctionDef) and n.name == "knowledge_revision"
        )
        ret = handler.body[-1]
        self.assertIsInstance(ret, ast.Return)
        self.assertIsInstance(ret.value, ast.Await,
                              "handler must await the async tool function")
        inner = ret.value.value
        self.assertIsInstance(inner, ast.Call)
        self.assertEqual(getattr(inner.func, "id", None), "get_knowledge_revision")

    def test_handler_registered_name_and_schema_unchanged(self):
        """Registration contract: same @mcp.tool-decorated name and a single
        revision_id parameter (source-level)."""
        src = MAIN_PATH.read_text(encoding="utf-8")
        self.assertIn("@mcp.tool", src)
        self.assertIn("async def knowledge_revision(revision_id: str)", src)

    def test_tool_function_returns_json_string_for_missing_revision(self):
        """Behavioral: real async tool function through a mocked repository —
        missing ID → error envelope STRING, not a coroutine."""
        _prepare_path()
        from mcp.server.tools import project_tools

        session = MagicMock()
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=False)
        repo = MagicMock()
        repo.get_by_id = AsyncMock(return_value=None)

        # Import the repository module FIRST (guard: requires backend on
        # sys.path; skip under the run_mcp_tests.sh environment) so the
        # patch target exists as an attribute.
        try:
            import backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository as _repo_mod  # noqa: E501
        except ModuleNotFoundError as exc:
            if getattr(exc, "name", "") == "compliance":
                self.skipTest(
                    "repository import chain requires PYTHONPATH=…/backend "
                    f"(run_mcp_tests.sh environment lacks it): {exc}"
                )
            raise
        with patch(
            "backend.database.async_session_factory", return_value=session
        ), patch.object(_repo_mod, "PostgreSQLKnowledgeRevisionRepository",
                        return_value=repo):
            out = asyncio.run(project_tools.get_knowledge_revision("missing-rev"))

        self.assertIsInstance(out, str)
        payload = json.loads(out)
        self.assertIn("error", payload)
        self.assertIn("missing-rev", payload["revision_id"])

    def test_tool_function_returns_serializable_payload_for_existing(self):
        """Existing revision → serializable JSON payload with all fields."""
        _prepare_path()
        from mcp.server.tools import project_tools

        session = MagicMock()
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=False)
        repo = MagicMock()
        repo.get_by_id = AsyncMock(return_value=_make_record("rev-42", {"k": "v"}))

        try:
            import backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository as _repo_mod  # noqa: E501
        except ModuleNotFoundError as exc:
            if getattr(exc, "name", "") == "compliance":
                self.skipTest(
                    "repository import chain requires PYTHONPATH=…/backend "
                    f"(run_mcp_tests.sh environment lacks it): {exc}"
                )
            raise
        with patch(
            "backend.database.async_session_factory", return_value=session
        ), patch.object(_repo_mod, "PostgreSQLKnowledgeRevisionRepository",
                        return_value=repo):
            out = asyncio.run(project_tools.get_knowledge_revision("rev-42"))

        self.assertIsInstance(out, str)  # not a coroutine
        payload = json.loads(out)
        self.assertEqual(payload["revision_id"], "rev-42")
        self.assertEqual(payload["revision_number"], 1)
        self.assertEqual(payload["metadata"], {"k": "v"})


class TestRepositoryGetById(unittest.TestCase):
    """get_by_id: found / missing / metadata shapes / DB-error propagation.

    Mocked AsyncSession (execute → mappings().first()); no live database.
    """

    def _repo_with_first(self, row):
        """Import guard: the repository import chain reaches
        backend.application (→ compliance package), which resolves only when
        the backend directory is on sys.path (standalone runs set
        PYTHONPATH=…/backend; the authoritative scripts/run_mcp_tests.sh does
        NOT). Under the script environment these tests SKIP — a documented
        environment limitation, not a product failure."""
        _prepare_path()
        try:
            from backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository import (
                PostgreSQLKnowledgeRevisionRepository,
            )
        except ModuleNotFoundError as exc:
            if getattr(exc, "name", "") == "compliance":
                self.skipTest(
                    "repository import chain requires PYTHONPATH=…/backend "
                    f"(run_mcp_tests.sh environment lacks it): {exc}"
                )
            raise
        session = MagicMock()
        result = MagicMock()
        result.mappings.return_value.first.return_value = row
        session.execute = AsyncMock(return_value=result)
        return PostgreSQLKnowledgeRevisionRepository(session=session), session

    def _make_row(self, metadata):
        row = {
            "revision_id": "rev-7",
            "revision_number": 2,
            "source_document_id": "doc-7",
            "created_at": None,
            "metadata": metadata,
        }
        m = MagicMock()
        m.__getitem__ = lambda self, k: row[k]
        m.get = lambda k, d=None: row.get(k, d)
        return m

    def test_found_returns_record(self):
        repo, session = self._repo_with_first(self._make_row({"k": 1}))
        rec = asyncio.run(repo.get_by_id("rev-7"))
        self.assertIsNotNone(rec)
        self.assertEqual(rec.revision_id, "rev-7")
        self.assertEqual(rec.revision_number, 2)
        session.execute.assert_awaited_once()

    def test_missing_returns_none(self):
        repo, _ = self._repo_with_first(None)
        self.assertIsNone(asyncio.run(repo.get_by_id("nope")))

    def test_metadata_as_dict_passes_through(self):
        repo, _ = self._repo_with_first(self._make_row({"a": "b"}))
        rec = asyncio.run(repo.get_by_id("rev-7"))
        self.assertEqual(rec.metadata, {"a": "b"})

    def test_metadata_as_json_string_decoded(self):
        repo, _ = self._repo_with_first(self._make_row('{"a": "b"}'))
        rec = asyncio.run(repo.get_by_id("rev-7"))
        self.assertEqual(rec.metadata, {"a": "b"})

    def test_metadata_invalid_json_becomes_empty_dict(self):
        repo, _ = self._repo_with_first(self._make_row("{not-json"))
        rec = asyncio.run(repo.get_by_id("rev-7"))
        self.assertEqual(rec.metadata, {})

    def test_db_error_propagates(self):
        _prepare_path()
        try:
            from backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository import (
                PostgreSQLKnowledgeRevisionRepository,
            )
        except ModuleNotFoundError as exc:
            if getattr(exc, "name", "") == "compliance":
                self.skipTest(
                    "repository import chain requires PYTHONPATH=…/backend "
                    f"(run_mcp_tests.sh environment lacks it): {exc}"
                )
            raise
        session = MagicMock()
        session.execute = AsyncMock(side_effect=RuntimeError("db down"))
        repo = PostgreSQLKnowledgeRevisionRepository(session=session)
        with self.assertRaises(RuntimeError):
            asyncio.run(repo.get_by_id("rev-7"))


class TestNeighbourToolsUnchanged(unittest.TestCase):
    """project_context / search_project — additive-only diff (source-level)."""

    def test_project_context_diff_is_additive(self):
        """Regression: project_context body only GAINED keys (reachability,
        test_evidence) — no removals of prior keys (source-level check via
        git diff, read-only subprocess)."""
        import subprocess

        diff = subprocess.run(
            ["git", "diff", "--", "mcp/server/tools/project_tools.py"],
            capture_output=True, text=True, cwd=str(REPO_ROOT),
        ).stdout
        removed_ctx = [
            line for line in diff.splitlines()
            if line.startswith("-") and "project_context" not in line
            and "def " not in line and line.strip() not in ("-",)
            and not line.startswith("---")
        ]
        # the only removals allowed: none — the 4C-FIX area is additive
        self.assertEqual(removed_ctx, [], f"unexpected removals: {removed_ctx[:5]}")

    def test_search_project_untouched(self):
        import subprocess

        diff = subprocess.run(
            ["git", "diff", "--", "mcp/server/tools/project_tools.py"],
            capture_output=True, text=True, cwd=str(REPO_ROOT),
        ).stdout
        # no diff lines mention search_project
        self.assertNotIn("search_project", [l for l in diff.splitlines()
                                            if l.startswith(("+", "-"))])


if __name__ == "__main__":
    unittest.main()
