"""Focused P0-C.2 slice-2 tests: static, evidence-based router reachability.

Covers ``mcp/server/reachability.py`` — a STATIC registration analysis over the
supported chain ``backend/api/router.py`` -> ``backend/main.py``. It answers
only "does source evidence link this route module to the registration chain?".
It makes NO runtime-availability claim.

States:
  REACHABLE    — evidence links the module's router to a supported registration
                 (via the central router OR a direct ``app.include_router``).
  UNREACHABLE  — the module defines an APIRouter, the supported scope was fully
                 read, and no registration path was found.
  UNKNOWN      — ambiguous/unreadable/unsupported (dynamic or conditional
                 registration, non-router module, missing file).

All fixtures are temporary source files; the two chain files are redirected
through monkeypatch. No database, network, or production service is touched.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_reachability():
    """Import the reachability module (SDK-first path, matching test convention)."""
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

    from mcp.server import reachability

    return reachability


# ─── Test 1: explicit registration in the central chain -> REACHABLE ───────


def test_directly_included_router_is_reachable():
    """A router imported and include_router'd by api/router.py is REACHABLE."""
    rc = _load_reachability()

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "backend" / "api" / "routes").mkdir(parents=True)
        router_file = td / "backend" / "api" / "routes" / "mall.py"
        router_file.write_text("from fastapi import APIRouter\nrouter = APIRouter()\n")
        central = td / "backend" / "api" / "router.py"
        central.write_text(
            "from backend.api.routes.mall import router as mall_router\n"
            "api_router.include_router(mall_router)\n"
        )
        main = td / "backend" / "main.py"
        main.write_text("app.include_router(api_router)\n")

        saved = (rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP)
        rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = td, central, main
        try:
            result = rc.assess_router_reachability(router_file)
            assert result.state == rc.REACHABLE
            assert any("include_router" in e for e in result.evidence)
        finally:
            rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = saved


# ─── Test 2: indirectly included router -> REACHABLE ──────────────────────


def test_indirectly_included_router_is_reachable():
    """A router mounted directly via app.include_router is REACHABLE (health pattern)."""
    rc = _load_reachability()

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "backend" / "api" / "routes").mkdir(parents=True)
        router_file = td / "backend" / "api" / "routes" / "health.py"
        router_file.write_text("from fastapi import APIRouter\nrouter = APIRouter()\n")
        central = td / "backend" / "api" / "router.py"
        central.write_text("api_router = None\n")  # no registration here
        main = td / "backend" / "main.py"
        main.write_text(
            "from backend.api.routes.health import router as health_router\n"
            "app.include_router(api_router)\n"
            "app.include_router(health_router)\n"
        )

        saved = (rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP)
        rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = td, central, main
        try:
            result = rc.assess_router_reachability(router_file)
            assert result.state == rc.REACHABLE
            assert any("main.py" in e for e in result.evidence)
        finally:
            rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = saved


# ─── Test 3: decorator-only route file (no registration) -> NOT REACHABLE ──


def test_router_without_registration_is_not_reachable():
    """A file defining a router but never registered must never be REACHABLE."""
    rc = _load_reachability()

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "backend" / "api" / "routes").mkdir(parents=True)
        router_file = td / "backend" / "api" / "routes" / "orphan.py"
        router_file.write_text("from fastapi import APIRouter\nrouter = APIRouter()\n")
        central = td / "backend" / "api" / "router.py"
        central.write_text("api_router = None\n")
        main = td / "backend" / "main.py"
        main.write_text("app.include_router(api_router)\n")

        saved = (rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP)
        rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = td, central, main
        try:
            result = rc.assess_router_reachability(router_file)
            assert result.state != rc.REACHABLE
        finally:
            rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = saved


# ─── Test 4: conclusive absence in a fully-analysed scope -> UNREACHABLE ───


def test_absent_router_in_fully_analysed_scope_is_unreachable():
    """No registration path in a fully-read, static scope -> UNREACHABLE."""
    rc = _load_reachability()

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "backend" / "api" / "routes").mkdir(parents=True)
        router_file = td / "backend" / "api" / "routes" / "sprintX.py"
        router_file.write_text("from fastapi import APIRouter\nrouter = APIRouter()\n")
        # Central router registers a DIFFERENT module; fully static (no dynamic).
        (td / "backend" / "api" / "routes" / "live.py").write_text(
            "from fastapi import APIRouter\nrouter = APIRouter()\n"
        )
        central = td / "backend" / "api" / "router.py"
        central.write_text(
            "from backend.api.routes.live import router as live_router\n"
            "api_router.include_router(live_router)\n"
        )
        main = td / "backend" / "main.py"
        main.write_text("app.include_router(api_router)\n")

        saved = (rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP)
        rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = td, central, main
        try:
            result = rc.assess_router_reachability(router_file)
            assert result.state == rc.UNREACHABLE
        finally:
            rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = saved


# ─── Test 5: dynamic/conditional registration -> UNKNOWN ──────────────────


def test_dynamic_registration_yields_unknown():
    """An unresolvable include_router (dynamic arg) forces UNKNOWN, not UNREACHABLE."""
    rc = _load_reachability()

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "backend" / "api" / "routes").mkdir(parents=True)
        router_file = td / "backend" / "api" / "routes" / "maybe.py"
        router_file.write_text("from fastapi import APIRouter\nrouter = APIRouter()\n")
        central = td / "backend" / "api" / "router.py"
        # include_router(build_router()) — not a plain Name -> dynamic.
        central.write_text(
            "api_router.include_router(_build())\n"
        )
        main = td / "backend" / "main.py"
        main.write_text("app.include_router(api_router)\n")

        saved = (rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP)
        rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = td, central, main
        try:
            result = rc.assess_router_reachability(router_file)
            assert result.state == rc.UNKNOWN
        finally:
            rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = saved


# ─── Test 6: missing / unreadable registration source -> UNKNOWN ──────────


def test_missing_registration_source_yields_unknown():
    """An unreadable central router yields UNKNOWN, never a negative claim."""
    rc = _load_reachability()

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "backend" / "api" / "routes").mkdir(parents=True)
        router_file = td / "backend" / "api" / "routes" / "x.py"
        router_file.write_text("from fastapi import APIRouter\nrouter = APIRouter()\n")
        central = td / "backend" / "api" / "router.py"  # does not exist
        main = td / "backend" / "main.py"
        main.write_text("app.include_router(api_router)\n")

        saved = (rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP)
        rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = td, central, main
        try:
            result = rc.assess_router_reachability(router_file)
            assert result.state == rc.UNKNOWN
        finally:
            rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = saved


def test_missing_route_module_yields_unknown():
    """A nonexistent route module is UNKNOWN, not fabricating a state."""
    rc = _load_reachability()
    result = rc.assess_router_reachability(REPO_ROOT / "backend" / "nope_xyz.py")
    assert result.state == rc.UNKNOWN


# ─── Test 7: repository-relative evidence, no absolute paths ──────────────


def test_evidence_paths_are_repository_relative():
    """Every evidence string uses repo-relative paths — never absolute."""
    rc = _load_reachability()
    result = rc.assess_router_reachability(
        REPO_ROOT / "backend" / "api" / "routes" / "sla.py"
    )
    assert result.state in {rc.REACHABLE, rc.UNREACHABLE, rc.UNKNOWN}
    for item in result.evidence:
        assert not item.startswith("/")
        assert "/home/" not in item


def test_summary_uses_relative_paths():
    """The project-context summary contains no absolute filesystem paths."""
    rc = _load_reachability()
    summary = rc.router_reachability_summary()
    blob = str(summary)
    assert "/home/" not in blob
    assert set(summary["counts"]) == {"reachable", "unreachable", "unknown"}
    assert "chain" in summary
    for path in summary["chain"]:
        assert not path.startswith("/")


# ─── Test 8: real repo sanity (evidence-based, bounded) ───────────────────


def test_known_registered_router_in_repo_is_reachable():
    """A router known to be registered in the real chain is REACHABLE."""
    rc = _load_reachability()
    result = rc.assess_router_reachability(
        REPO_ROOT / "backend" / "api" / "routes" / "sla.py"
    )
    assert result.state == rc.REACHABLE


def test_known_unregistered_router_in_repo_is_unreachable():
    """sprint8.py defines an APIRouter but is not in the chain -> UNREACHABLE."""
    rc = _load_reachability()
    result = rc.assess_router_reachability(
        REPO_ROOT / "backend" / "api" / "routes" / "sprint8.py"
    )
    assert result.state == rc.UNREACHABLE


def test_directly_mounted_health_router_is_reachable():
    """health.py is mounted via app.include_router directly -> REACHABLE."""
    rc = _load_reachability()
    result = rc.assess_router_reachability(
        REPO_ROOT / "backend" / "api" / "routes" / "health.py"
    )
    assert result.state == rc.REACHABLE
    assert any("main.py" in e for e in result.evidence)


# ─── Test 9: backward compatibility of the project-context response ───────


def test_project_context_keeps_existing_keys_and_adds_reachability():
    """project_context keeps all prior keys and adds 'reachability'."""
    import json
    import sys
    import sysconfig

    site_packages = sysconfig.get_paths()["purelib"]
    filtered = [
        e for e in sys.path if e not in ("", str(REPO_ROOT), site_packages)
    ]
    sys.path[:] = [site_packages, str(REPO_ROOT), *filtered]
    import mcp  # noqa: F401
    import mcp.server as mcp_server

    local_server = str(REPO_ROOT / "mcp" / "server")
    if local_server not in mcp_server.__path__:
        mcp_server.__path__.append(local_server)

    from mcp.server.tools import project_tools

    parsed = json.loads(project_tools.project_context())
    for key in ("vision", "architecture", "entities", "roadmap", "status", "rules", "skills"):
        assert key in parsed
    assert "reachability" in parsed
    assert parsed["reachability"]["state"] in {"REACHABLE", "UNREACHABLE", "UNKNOWN"}


# ══════════════════════════════════════════════════════════════════════════
# P0-C.9 / A1 — RECURSIVE NESTED REGISTRATION
# ══════════════════════════════════════════════════════════════════════════


def _scaffold(root: Path) -> None:
    """Create the minimal backend tree the analyzer expects."""
    (root / "backend" / "api" / "routes").mkdir(parents=True, exist_ok=True)
    (root / "backend" / "sub").mkdir(parents=True, exist_ok=True)


def test_control_nested_registration_is_reachable():
    """A router nested one level deep (imported + include_router'd by another
    route module that IS centrally registered) must be REACHABLE."""
    rc = _load_reachability()

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _scaffold(td)
        # leaf nested router (the control analogue of optimize_routes.py)
        leaf = td / "backend" / "sub" / "leaf_routes.py"
        leaf.write_text("from fastapi import APIRouter\nrouter = APIRouter()\n")
        # middle router imports + registers the leaf
        middle = td / "backend" / "api" / "routes" / "tax.py"
        middle.write_text(
            "from fastapi import APIRouter\n"
            "from backend.sub.leaf_routes import router as leaf_router\n"
            "router = APIRouter(prefix='/tax')\n"
            "router.include_router(leaf_router)\n"
        )
        # central router registers the middle
        central = td / "backend" / "api" / "router.py"
        central.write_text(
            "from backend.api.routes.tax import router as tax_router\n"
            "api_router.include_router(tax_router)\n"
        )
        main = td / "backend" / "main.py"
        main.write_text("app.include_router(api_router)\n")

        saved = (rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP)
        rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = td, central, main
        try:
            result = rc.assess_router_reachability(leaf)
            assert result.state == rc.REACHABLE
            assert any("chain" in e for e in result.evidence)
        finally:
            rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = saved


def test_two_level_nested_registration_is_reachable():
    """A router nested at least two levels deep must be REACHABLE."""
    rc = _load_reachability()

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "backend" / "api" / "routes").mkdir(parents=True)
        (td / "backend" / "a" / "b").mkdir(parents=True)
        leaf = td / "backend" / "a" / "b" / "deep.py"
        leaf.write_text("from fastapi import APIRouter\nrouter = APIRouter()\n")
        mid1 = td / "backend" / "a" / "mid1.py"
        mid1.write_text(
            "from fastapi import APIRouter\n"
            "from backend.a.b.deep import router as deep_router\n"
            "router = APIRouter()\n"
            "router.include_router(deep_router)\n"
        )
        mid2 = td / "backend" / "api" / "routes" / "mid2.py"
        mid2.write_text(
            "from fastapi import APIRouter\n"
            "from backend.a.mid1 import router as mid1_router\n"
            "router = APIRouter()\n"
            "router.include_router(mid1_router)\n"
        )
        central = td / "backend" / "api" / "router.py"
        central.write_text(
            "from backend.api.routes.mid2 import router as mid2_router\n"
            "api_router.include_router(mid2_router)\n"
        )
        main = td / "backend" / "main.py"
        main.write_text("app.include_router(api_router)\n")

        saved = (rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP)
        rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = td, central, main
        try:
            result = rc.assess_router_reachability(leaf)
            assert result.state == rc.REACHABLE
        finally:
            rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = saved


def test_imported_but_unregistered_nested_router_is_not_reachable():
    """A nested router only IMPORTED (never include_router'd) is NOT reachable."""
    rc = _load_reachability()

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _scaffold(td)
        leaf = td / "backend" / "sub" / "leaf_routes.py"
        leaf.write_text("from fastapi import APIRouter\nrouter = APIRouter()\n")
        # middle imports leaf but NEVER calls include_router(leaf_router)
        middle = td / "backend" / "api" / "routes" / "tax.py"
        middle.write_text(
            "from fastapi import APIRouter\n"
            "from backend.sub.leaf_routes import router as leaf_router\n"
            "router = APIRouter(prefix='/tax')\n"
        )
        central = td / "backend" / "api" / "router.py"
        central.write_text(
            "from backend.api.routes.tax import router as tax_router\n"
            "api_router.include_router(tax_router)\n"
        )
        main = td / "backend" / "main.py"
        main.write_text("app.include_router(api_router)\n")

        saved = (rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP)
        rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = td, central, main
        try:
            result = rc.assess_router_reachability(leaf)
            assert result.state != rc.REACHABLE
        finally:
            rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = saved


def test_cyclic_registration_does_not_recurse_forever():
    """A cycle in the registration graph must terminate (no infinite recursion)."""
    rc = _load_reachability()

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "backend" / "api" / "routes").mkdir(parents=True)
        # a.py and b.py import + register each other (a cycle)
        (td / "backend" / "a.py").write_text(
            "from fastapi import APIRouter\n"
            "from backend.b import router as b_router\n"
            "router = APIRouter()\n"
            "router.include_router(b_router)\n"
        )
        (td / "backend" / "b.py").write_text(
            "from fastapi import APIRouter\n"
            "from backend.a import router as a_router\n"
            "router = APIRouter()\n"
            "router.include_router(a_router)\n"
        )
        central = td / "backend" / "api" / "router.py"
        central.write_text(
            "from backend.a import router as a_router\n"
            "api_router.include_router(a_router)\n"
        )
        main = td / "backend" / "main.py"
        main.write_text("app.include_router(api_router)\n")

        saved = (rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP)
        rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = td, central, main
        try:
            # Must return (not hang). Both endpoints of the cycle are reachable
            # from the root through the a->b edge.
            result_b = rc.assess_router_reachability(td / "backend" / "b.py")
            assert result_b.state == rc.REACHABLE
        finally:
            rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = saved


def test_nested_under_dynamic_middle_is_unknown_not_unreachable():
    """If a middle module registers dynamically, a missing leaf is UNKNOWN."""
    rc = _load_reachability()

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _scaffold(td)
        leaf = td / "backend" / "sub" / "leaf_routes.py"
        leaf.write_text("from fastapi import APIRouter\nrouter = APIRouter()\n")
        # middle registers dynamically (unresolvable arg).
        middle = td / "backend" / "api" / "routes" / "tax.py"
        middle.write_text(
            "from fastapi import APIRouter\n"
            "router = APIRouter()\n"
            "router.include_router(_build())\n"
        )
        central = td / "backend" / "api" / "router.py"
        central.write_text(
            "from backend.api.routes.tax import router as tax_router\n"
            "api_router.include_router(tax_router)\n"
        )
        main = td / "backend" / "main.py"
        main.write_text("app.include_router(api_router)\n")

        saved = (rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP)
        rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = td, central, main
        try:
            result = rc.assess_router_reachability(leaf)
            assert result.state == rc.UNKNOWN
        finally:
            rc.ROOT, rc.CENTRAL_ROUTER, rc.APP_BOOTSTRAP = saved


# ─── Real-repo control case (the P0-C.9 A1 bug) ───────────────────────────


def test_real_repo_nested_tax_optimize_router_is_reachable():
    """backend/accounting/tax/optimize_routes.py is nested-registered via
    backend/accounting/tax/api/routes.py -> REACHABLE (was a false negative)."""
    rc = _load_reachability()
    result = rc.assess_router_reachability(
        REPO_ROOT / "backend" / "accounting" / "tax" / "optimize_routes.py"
    )
    assert result.state == rc.REACHABLE
    assert any("chain" in e for e in result.evidence)


def test_real_repo_regression_still_holds():
    """Nested support must not regress flat cases: sla REACHABLE, sprint8 UNREACHABLE."""
    rc = _load_reachability()
    assert rc.assess_router_reachability(
        REPO_ROOT / "backend" / "api" / "routes" / "sla.py"
    ).state == rc.REACHABLE
    assert rc.assess_router_reachability(
        REPO_ROOT / "backend" / "api" / "routes" / "sprint8.py"
    ).state == rc.UNREACHABLE
