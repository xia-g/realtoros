"""Application import smoke test — OM.P3 wiring does not break the app (task §12).

Imports the FastAPI entry point (``backend.main``) which builds the full app:
this proves the new OM.P3 read-port wiring (composition root factory) and the
role-pool module introduce NO import-time dependency cycles and NO startup
regression. ``compliance`` is a top-level package under ``backend/``, so the
backend dir is added to ``sys.path`` (same as the runtime invocation from the
backend working directory).
"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = str(Path(__file__).resolve().parents[3])


def _ensure_paths() -> None:
    repo_root = str(Path(__file__).resolve().parents[3])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    if BACKEND_DIR not in sys.path:
        sys.path.insert(0, BACKEND_DIR)


def test_app_imports_with_om_p3_wiring():
    _ensure_paths()
    import backend.main  # noqa: F401 — builds `app = create_app()`

    assert hasattr(backend.main, "app") or hasattr(backend.main, "create_app")


def test_composition_root_returns_frozen_ports():
    """build_membership_read_ports satisfies the B5 re-exported protocols."""
    _ensure_paths()
    from backend.services.automation.ports import (
        OrganizationMembershipReader,
        RolePoolResolver,
    )

    class _DummySession:  # factory only binds the session — no queries here
        def __init__(self):
            self._bind = None

    from backend.infrastructure.organization import build_membership_read_ports

    reader, role_pool = build_membership_read_ports(_DummySession())
    assert isinstance(reader, OrganizationMembershipReader)
    assert isinstance(role_pool, RolePoolResolver)
    # stateless resolver — same reader instance, no hidden state
    assert role_pool._reader is reader  # type: ignore[attr-defined]
