"""R1+R2 regression tests: API MCP bridge import & JSON-RPC handler (2026-10-12).

Covers the confirmed API-side MCP integration defects found in the forensic
audit:
- R1: the bridge imported MCP server tools as top-level ``tools.*`` via a
  ``sys.path`` hack, breaking intra-package relative imports
  (``ImportError: attempted relative import beyond top-level package``) and
  leaving every registry entry ``None``.
- R2: the JSON-RPC handler passed unsupported keyword arguments to stdlib
  ``logging`` (``logger.info("MCP request", method=...)``), so every
  ``tools/call`` raised ``TypeError: Logger._log() got an unexpected keyword
  argument 'method'`` and surfaced as INTERNAL_ERROR.

Isolation: the bridge import test runs in a SUBPROCESS (import side effects
must not pollute the pytest process); JSON-RPC tests mount ONLY the MCP router
on a minimal FastAPI app (never ``backend.main``); auth returns ``None``
without a token (no DB access); the safe tool call reads repo docs only
(``get_project_status`` -> ``docs/project_status.md``). No DB, no service
restart, no production calls.
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# The service venv has the full dependency set (jose, fastapi, httpx); the
# .venv lacks jose, which the auth dependency chain imports.
PYTHON = str(REPO_ROOT / "venv" / "bin" / "python")


def _run_bridge_snippet(code: str, timeout: int = 120) -> subprocess.CompletedProcess:
    """Run a bridge-import snippet in an isolated subprocess (service env)."""
    env_script = (
        "import sys; sys.path[:0] = "
        "['/home/xiag/real-estate-os/backend', '/home/xiag/real-estate-os']\n" + code
    )
    return subprocess.run(
        [PYTHON, "-c", env_script],
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(REPO_ROOT),
    )


class TestR1BridgeImportsSubprocess(unittest.TestCase):
    """R1: bridge imports tools as package members and registers callables.

    Runs in a subprocess to prove the import contract holds from a clean
    interpreter state (no reliance on test-process module cache).
    """

    def test_bridge_import_registers_callable_tools(self) -> None:
        result = _run_bridge_snippet(
            "import json\n"
            "import backend.api.routes.mcp_tools_bridge\n"
            "from backend.api.routes.mcp import get_all_mcp_tools\n"
            "tools = get_all_mcp_tools()\n"
            "names = sorted(n for n, f in tools.items() if callable(f))\n"
            "print('BRIDGE_OK', len(names))\n"
            "print('NAMES', json.dumps(names))\n",
        )
        self.assertEqual(
            result.returncode,
            0,
            f"bridge import failed in subprocess:\n{result.stderr[-2000:]}",
        )
        self.assertIn("BRIDGE_OK", result.stdout)

    def test_no_relative_import_error_in_bridge_import(self) -> None:
        result = _run_bridge_snippet(
            "import backend.api.routes.mcp_tools_bridge\n"
            "print('IMPORTED')\n",
        )
        self.assertNotIn(
            "attempted relative import beyond top-level package",
            result.stderr,
            "R1 regression: the pre-fix ImportError must not reappear",
        )

    def test_project_and_deal_tool_imports_succeed(self) -> None:
        result = _run_bridge_snippet(
            "from mcp.server.tools.project_tools import get_project_status\n"
            "from mcp.server.tools.deal_tools import check_deal_completeness\n"
            "print('TOOLS_OK', callable(get_project_status), callable(check_deal_completeness))\n",
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertIn("TOOLS_OK True True", result.stdout)

    def test_expected_tool_functions_are_not_none(self) -> None:
        result = _run_bridge_snippet(
            "import json\n"
            "import backend.api.routes.mcp_tools_bridge as bridge\n"
            "from backend.api.routes.mcp import get_all_mcp_tools\n"
            "tools = get_all_mcp_tools()\n"
            "contract = list(bridge.PROJECT_TOOL_NAMES) + list(bridge.DEAL_TOOL_NAMES)\n"
            "non_callable = [n for n in contract if not callable(tools.get(n))]\n"
            "print('NON_CALLABLE', json.dumps(non_callable))\n",
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertIn("NON_CALLABLE []", result.stdout)

    def test_bridge_does_not_use_sys_path_hack(self) -> None:
        source = (REPO_ROOT / "backend" / "api" / "routes" / "mcp_tools_bridge.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn(
            "sys.path.insert(0, str(mcp_server_path))",
            source,
            "R1 regression: the sys.path hack must stay removed",
        )
        self.assertNotIn(
            "from tools.project_tools import",
            source,
            "R1 regression: top-level tools.* import must not return",
        )


class TestR1BridgeImportInProcess(unittest.TestCase):
    """In-process structural checks (no import side effects asserted here)."""

    @classmethod
    def setUpClass(cls) -> None:
        # The backend api chain (mcp.py -> dependencies -> auth_mcp) imports
        # ``jose``, which exists only in the service venv (venv/), not in the
        # .venv used by scripts/run_mcp_tests.sh. The subprocess class below
        # runs the same assertions under venv/, so a skip here is honest
        # environment limitation, not a silently untested path.
        try:
            import jose  # noqa: F401
        except ModuleNotFoundError:
            raise unittest.SkipTest(
                "jose not installed in this interpreter (service venv only); "
                "covered by TestR1BridgeImportsSubprocess under venv/"
            )

    def test_bridge_module_contract_constants(self) -> None:
        # Import only the bridge in a controlled way; the pytest process may
        # already hold backend modules, so assert structure, not side effects.
        sys.path.insert(0, str(REPO_ROOT / "backend"))
        try:
            import backend.api.routes.mcp_tools_bridge as bridge
        finally:
            sys.path.remove(str(REPO_ROOT / "backend"))

        self.assertEqual(len(bridge.PROJECT_TOOL_NAMES), 14)
        self.assertEqual(len(bridge.DEAL_TOOL_NAMES), 7)
        self.assertEqual(
            len(set(bridge.PROJECT_TOOL_NAMES) | set(bridge.DEAL_TOOL_NAMES)),
            21,
            "project/deal tool name sets must not overlap",
        )


class TestR2JsonRpcHandler(unittest.TestCase):
    """R2: JSON-RPC handler works with stdlib logging (no logger kwargs)."""

    @classmethod
    def setUpClass(cls) -> None:
        # Same jose constraint as TestR1BridgeImportInProcess: the auth chain
        # needs the service venv. The subprocess class verifies the bridge
        # import contract under venv/; these HTTP-contract tests run only
        # where the full backend dependency set exists.
        try:
            import jose  # noqa: F401
        except ModuleNotFoundError:
            raise unittest.SkipTest(
                "jose not installed in this interpreter (service venv only); "
                "run this class under venv/bin/python -m pytest"
            )
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        sys.path.insert(0, str(REPO_ROOT / "backend"))
        try:
            # Mirror the real registration order (backend/api/router.py):
            # the bridge (which populates MCP_TOOL_REGISTRY) is imported
            # alongside the router; mounting only the router would leave the
            # registry empty and every tool would answer "not implemented".
            from backend.api.routes import mcp_tools_bridge  # noqa: F401
            # R3: import the REAL aggregator — it mounts the MCP router
            # canonically at /api/v1/mcp/* AND the legacy alias at
            # /api/v1/mcp/mcp/*, so these tests assert the true composition
            # (single prefix from router.py, no router self-prefix anymore).
            from backend.api.router import api_router
            # SEC-01F: after B-01A the MCP endpoints require a Bearer token.
            # Mint one with the same settings.SECRET_KEY the app validates
            # against; the auth dependency itself is untouched.
            from backend.api.routes.auth_mcp import create_test_jwt_token
        finally:
            sys.path.remove(str(REPO_ROOT / "backend"))

        app = FastAPI(title="mcp-r2-test")
        app.include_router(api_router)
        token = create_test_jwt_token("test-user-r1r2")
        cls.client = TestClient(app, headers={"Authorization": f"Bearer {token}"})

    def test_tools_list_returns_registry(self) -> None:
        resp = self.client.get("/api/v1/mcp/mcp/tools/list")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIn("tools", body)
        self.assertGreaterEqual(body["total"], 21)
        names = {t["name"] for t in body["tools"]}
        self.assertIn("project_context", names)
        self.assertIn("check_deal_completeness", names)

    def test_tools_call_safe_tool_no_logger_typeerror(self) -> None:
        # get_project_status reads docs/project_status.md — file-only, no DB.
        resp = self.client.post(
            "/api/v1/mcp/mcp/",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "get_project_status",
                "params": {},
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertNotIn(
            "Logger._log() got an unexpected keyword argument",
            json.dumps(body),
            "R2 regression: stdlib logger kwargs TypeError must not reappear",
        )
        self.assertIsNone(
            body.get("error"),
            f"unexpected JSON-RPC error: {str(body.get('error'))[:300]}",
        )
        self.assertEqual(body["jsonrpc"], "2.0")
        self.assertEqual(body["id"], 1)
        # get_project_status returns a JSON string of the status envelope.
        self.assertIsInstance(body["result"], str)

    def test_unknown_method_returns_32601_contract(self) -> None:
        resp = self.client.post(
            "/api/v1/mcp/mcp/",
            json={"jsonrpc": "2.0", "id": 2, "method": "definitely_not_a_tool", "params": {}},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["error"]["code"], -32601)
        self.assertIn("Method not found", body["error"]["message"])

    def test_unimplemented_tool_returns_32601_not_internal_error(self) -> None:
        # A canonical Phase 7 tool with no implementation in the API registry
        # (project_vision is now a real alias of get_vision, so it is no
        # longer a valid "unimplemented" probe).
        resp = self.client.post(
            "/api/v1/mcp/mcp/",
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "get_implementation_status",
                "params": {},
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["error"]["code"], -32601)
        self.assertIn("Tool not implemented", body["error"]["message"])

    def test_invalid_version_returns_32600(self) -> None:
        resp = self.client.post(
            "/api/v1/mcp/mcp/",
            json={"jsonrpc": "1.0", "id": 4, "method": "get_project_status", "params": {}},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["error"]["code"], -32600)

    def test_mcp_health_reports_registry_size(self) -> None:
        resp = self.client.get("/api/v1/mcp/mcp/health")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "healthy")
        self.assertGreaterEqual(body["mcp_tools_count"], 21)


class TestR3RoutePrefixes(unittest.TestCase):
    """R3: canonical single-prefix routes + legacy double-prefix alias.

    Mounts the REAL api_router (backend/api/router.py), which after R3
    registers the MCP router canonically under /api/v1/mcp/* and keeps the
    pre-R3 double-prefixed paths as a temporary alias under /api/v1/mcp/mcp/*.
    """

    @classmethod
    def setUpClass(cls) -> None:
        try:
            import jose  # noqa: F401
        except ModuleNotFoundError:
            raise unittest.SkipTest(
                "jose not installed in this interpreter (service venv only); "
                "run this class under venv/bin/python -m pytest"
            )
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        sys.path.insert(0, str(REPO_ROOT / "backend"))
        try:
            from backend.api.routes import mcp_tools_bridge  # noqa: F401
            from backend.api.router import api_router
            # SEC-01F: B-01A made auth mandatory; mint a local test token.
            from backend.api.routes.auth_mcp import create_test_jwt_token
        finally:
            sys.path.remove(str(REPO_ROOT / "backend"))

        app = FastAPI(title="mcp-r3-test")
        app.include_router(api_router)
        token = create_test_jwt_token("test-user-r3")
        cls.client = TestClient(app, headers={"Authorization": f"Bearer {token}"})

    # ── T1/T2/T3: canonical routes ──────────────────────────────────────

    def test_t1_canonical_post_jsonrpc(self) -> None:
        resp = self.client.post(
            "/api/v1/mcp/",
            json={"jsonrpc": "2.0", "id": 1, "method": "get_project_status", "params": {}},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIsNone(body.get("error"), str(body.get("error"))[:300])
        self.assertIsInstance(body["result"], str)
        self.assertTrue(body["result"], "result must be non-empty")

    def test_t2_canonical_health(self) -> None:
        resp = self.client.get("/api/v1/mcp/health")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "healthy")
        self.assertGreaterEqual(body["mcp_tools_count"], 21)
        self.assertIn("authenticated_user", body)

    def test_t3_canonical_tools_list(self) -> None:
        resp = self.client.get("/api/v1/mcp/tools/list")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        names = {t["name"] for t in body["tools"]}
        self.assertIn("get_project_status", names)
        self.assertIn("check_deal_completeness", names)
        self.assertGreaterEqual(body["total"], 21)

    # ── T4: legacy double-prefixed alias ────────────────────────────────

    def test_t4_legacy_post_and_get(self) -> None:
        post = self.client.post(
            "/api/v1/mcp/mcp/",
            json={"jsonrpc": "2.0", "id": 1, "method": "get_project_status", "params": {}},
        )
        self.assertEqual(post.status_code, 200)
        self.assertIsNone(post.json().get("error"))
        self.assertTrue(post.json()["result"])
        health = self.client.get("/api/v1/mcp/mcp/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "healthy")

    # ── T5: route inventory — canonical present, no duplicates/slashes ──

    def test_t5_openapi_route_inventory(self) -> None:
        from fastapi import FastAPI

        sys.path.insert(0, str(REPO_ROOT / "backend"))
        try:
            from backend.api.router import api_router
        finally:
            sys.path.remove(str(REPO_ROOT / "backend"))

        probe = FastAPI()
        probe.include_router(api_router)
        paths = sorted(probe.openapi()["paths"].keys())

        for canonical in (
            "/api/v1/mcp/",
            "/api/v1/mcp/health",
            "/api/v1/mcp/tools/list",
            "/api/v1/mcp/notifications",
        ):
            self.assertIn(canonical, paths, f"canonical route missing: {canonical}")
        for legacy in (
            "/api/v1/mcp/mcp/",
            "/api/v1/mcp/mcp/health",
            "/api/v1/mcp/mcp/tools/list",
            "/api/v1/mcp/mcp/notifications",
        ):
            self.assertIn(legacy, paths, f"legacy alias missing: {legacy}")
        self.assertEqual(
            [p for p in paths if "//" in p],
            [],
            "no double-slash path variants may exist",
        )
        # No accidental duplicate registrations: FastAPI 0.139 nests included
        # routers (_IncludedRouter), so composed paths exist ONLY in the
        # OpenAPI schema. A true duplicate registration (same path+method
        # mounted twice) yields a repeated generated operation id; distinct
        # mounts (canonical vs legacy) get distinct path-derived ids.
        schema = probe.openapi()["paths"]
        mcp_ops = [
            op.get("operationId")
            for path_str, p in schema.items()
            if path_str.startswith("/api/v1/mcp")
            for op in p.values()
        ]
        self.assertTrue(mcp_ops, "no MCP operations found in schema")
        self.assertEqual(len(mcp_ops), len(set(mcp_ops)), "duplicate MCP operation ids (double registration)")

    # ── T6: R1/R2 bridge contract still holds after R3 edit ─────────────

    def test_t6_r1r2_bridge_contract_intact(self) -> None:
        result = _run_bridge_snippet(
            "import json\n"
            "import backend.api.routes.mcp_tools_bridge as bridge\n"
            "from backend.api.routes.mcp import get_all_mcp_tools\n"
            "tools = get_all_mcp_tools()\n"
            "contract = list(bridge.PROJECT_TOOL_NAMES) + list(bridge.DEAL_TOOL_NAMES)\n"
            "missing = [n for n in contract if not callable(tools.get(n))]\n"
            "print('MISSING', json.dumps(missing))\n",
        )
        self.assertEqual(result.returncode, 0, result.stderr[-1500:])
        self.assertIn("MISSING []", result.stdout)

    # ── T7: notifications registered under both prefixes ────────────────
    # Handler contract note: handle_mcp_notifications returns a Response with
    # an async-generator body (declared media_type text/event-stream). Under
    # TestClient the handler RAISES (the generator is never consumed by the
    # sync Response renderer — a PRE-EXISTING defect, outside R3 scope). The
    # route-registration contract is therefore asserted via OpenAPI/paths,
    # NOT via a 200 response; do not weaken this into an SSE assertion.

    def test_t7_notifications_registered_both_prefixes(self) -> None:
        from fastapi import FastAPI

        sys.path.insert(0, str(REPO_ROOT / "backend"))
        try:
            from backend.api.router import api_router
        finally:
            sys.path.remove(str(REPO_ROOT / "backend"))

        probe = FastAPI()
        probe.include_router(api_router)
        schema = probe.openapi()["paths"]
        # Both prefixes serve the notifications endpoint with identical
        # method sets. (The handler itself has a PRE-EXISTING body defect —
        # async generator passed to a sync Response — outside R3 scope, so
        # the contract is asserted on registration, not on a 200 response.)
        self.assertIn("/api/v1/mcp/notifications", schema)
        self.assertIn("/api/v1/mcp/mcp/notifications", schema)
        self.assertEqual(
            sorted(schema["/api/v1/mcp/notifications"].keys()),
            sorted(schema["/api/v1/mcp/mcp/notifications"].keys()),
            "canonical and legacy notifications must expose identical methods",
        )
        # Same handler identity: identical operation-id stem (FastAPI derives
        # it from the endpoint function name).
        canon_ops = list(schema["/api/v1/mcp/notifications"].values())
        legacy_ops = list(schema["/api/v1/mcp/mcp/notifications"].values())
        self.assertTrue(canon_ops and legacy_ops)
        self.assertEqual(
            canon_ops[0]["operationId"].split("_", 1)[0],
            legacy_ops[0]["operationId"].split("_", 1)[0],
            "canonical and legacy notifications must mount the same endpoint function",
        )


if __name__ == "__main__":
    unittest.main()
