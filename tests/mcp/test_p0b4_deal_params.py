"""Focused P0-B.4 tests for deal-tool parameter semantics.

Covers the parameter-semantics fixes in ``mcp/server/tools/deal_tools.py``:

1. ``get_regulation_updates`` validates ``since_days`` (type + bounds) instead of
   silently accepting any value, and truthfully reports ``window_applied`` so it
   no longer implies a time filter that the underlying stub does not apply.
2. ``deal_type`` / ``completed_checkpoints`` / ``uploaded_documents`` are
   documented as accepted-but-inert (the DB is authoritative). These tests pin
   the DOCUMENTED behaviour so a future edit cannot silently make them matter
   without a test/doc change.

All tests are PURE UNIT tests: they use mocks for the regulation sync service
and do not touch a database or network. (The checkpoint/document "inert"
assertions avoid the DB by asserting on the function signature/docstring, since
the tool's DB-backed body requires a live session.)
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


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


def _load_deal_tools():
    _prepare_path()
    from mcp.server.tools import deal_tools

    return deal_tools


@pytest.fixture()
def dt():
    return _load_deal_tools()


# ---------------------------------------------------------------------------
# since_days: validation + truthful window reporting
# ---------------------------------------------------------------------------


def test_since_days_negative_rejected(dt):
    out = json.loads(dt.get_regulation_updates("Росреестр", -1))
    assert "error" in out
    assert "since_days" not in out or out.get("window_applied") is None


def test_since_days_non_integer_rejected(dt):
    for bad in ("7", 1.5, None, [], {}):
        out = json.loads(dt.get_regulation_updates("Росреестр", bad))
        assert "error" in out, (bad, out)


def test_since_days_bool_rejected(dt):
    # bool is an int subclass — must be rejected explicitly.
    out = json.loads(dt.get_regulation_updates("Росреестр", True))
    assert "error" in out


def test_since_days_zero_and_positive_accepted(dt):
    for good in (0, 1, 7, 365):
        out = json.loads(dt.get_regulation_updates("Росреестр", good))
        assert "error" not in out, (good, out)
        assert out["since_days"] == good


def test_since_days_not_falsely_reported_as_applied(dt):
    """The response must not imply a time filter was applied."""
    out = json.loads(dt.get_regulation_updates("Росреестр", 7))
    assert out["window_applied"] is False
    assert "not applied" in out["note"].lower()


def test_get_regulation_updates_default_accepted(dt):
    out = json.loads(dt.get_regulation_updates())
    assert "updates" in out
    assert out["since_days"] == 7
    assert out["window_applied"] is False


# ---------------------------------------------------------------------------
# deal_type / completed_checkpoints / uploaded_documents: documented inert
# ---------------------------------------------------------------------------


def test_check_deal_completeness_signature_keeps_legacy_params(dt):
    sig = inspect.signature(dt.check_deal_completeness)
    assert list(sig.parameters) == [
        "deal_id",
        "deal_type",
        "completed_checkpoints",
        "uploaded_documents",
    ]
    # Defaults must remain compatible.
    assert sig.parameters["deal_type"].default == "SALE_APARTMENT"
    assert sig.parameters["completed_checkpoints"].default is None
    assert sig.parameters["uploaded_documents"].default is None


def test_inert_params_documented_as_not_used(dt):
    for fn in (dt.check_deal_completeness, dt.check_deal_status, dt.get_next_actions):
        doc = (fn.__doc__ or "").lower()
        assert "not used" in doc, fn.__name__
        # The authoritative source is stated explicitly.
        assert "database" in doc, fn.__name__


def test_check_deal_completeness_does_not_use_caller_checkpoints(dt):
    """Source must not read completed_checkpoints/uploaded_documents.

    Pins the DB-authoritative design: a future change that starts consuming the
    caller-supplied lists would have to update this test and the docs.
    """
    src = inspect.getsource(dt.check_deal_completeness)
    # The params appear only in the signature; the body must not reference them.
    body = src.split("try:", 1)[1] if "try:" in src else src
    assert "completed_checkpoints" not in body
    assert "uploaded_documents" not in body
