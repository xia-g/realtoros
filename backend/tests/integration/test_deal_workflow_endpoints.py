"""R-01: Workflow endpoint registration checks (DB-free).

These tests pin the production router surface that the Document->Deal pilot
chain depends on: the ``/checkpoint`` and ``/check_overdue`` endpoints must be
declared on the deal-workflow router so the single-active-path consumers can
reach the emission path.

The import chain (``deal_workflow`` -> ``backend.api.dependencies`` ->
``auth_mcp`` -> ``jose``) requires the production interpreter's dependencies.
Where those are unavailable the module skips instead of erroring.
"""

from __future__ import annotations

import os
import sys

import pytest

_REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
_BACKEND = os.path.join(_REPO, "backend")
for _p in (_REPO, _BACKEND):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# Router import requires python-jose; skip cleanly if the env lacks it.
pytest.importorskip("jose")

from backend.api.routes.deal_workflow import router  # noqa: E402


def _declared(routes):
    return {
        (tuple(sorted(getattr(r, "methods", []) or [])), r.path)
        for r in routes
    }


def test_deal_workflow_router_prefix():
    assert router.prefix == "/deals/{deal_id}/workflow"


def test_checkpoint_endpoint_declared():
    assert (
        ("GET",),
        "/deals/{deal_id}/workflow/checkpoint",
    ) in _declared(router.routes)


def test_check_overdue_endpoint_declared():
    assert (
        ("POST",),
        "/deals/{deal_id}/workflow/check_overdue",
    ) in _declared(router.routes)


def test_start_endpoint_exposed_via_separate_adapter():
    """The pilot ``/start`` route is exposed by the minimal adapter module."""
    from backend.api.routes.deal_workflow_start import router as start_router

    declared = _declared(start_router.routes)
    assert any(path.endswith("/workflow/start") for _m, path in declared)
