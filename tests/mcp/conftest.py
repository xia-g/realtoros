"""Shared isolation for MCP knowledge-index tests.

Every test gets private documentation/source snapshot paths before any index
is constructed.  Tests are hard-failed if either path resolves to the user's
persistent index, before any indexing can occur.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

PERSISTENT_DOCS = Path.home() / ".local" / "state" / "realtoros" / "mcp-memory" / "index.json"
PERSISTENT_SOURCE = Path.home() / ".local" / "state" / "realtoros" / "mcp-memory" / "source-index.json"


def _check_index_paths() -> None:
    for variable, persistent in (
        ("REALTOROS_MCP_MEMORY_INDEX", PERSISTENT_DOCS),
        ("REALTOROS_MCP_SOURCE_INDEX", PERSISTENT_SOURCE),
    ):
        raw = os.environ.get(variable)
        if raw and Path(raw).expanduser().resolve() == persistent.resolve():
            raise RuntimeError(
                f"refusing to run test with {variable} pointing at persistent user snapshot"
            )


@pytest.fixture
def safe_index_path_guard():
    """Expose the preflight guard for an explicit negative test."""
    return _check_index_paths


@pytest.fixture(autouse=True)
def _isolated_mcp_indexes(tmp_path_factory, monkeypatch):
    state = tmp_path_factory.mktemp("mcp-indexes")
    monkeypatch.setenv("REALTOROS_MCP_MEMORY_INDEX", str(state / "docs-index.json"))
    monkeypatch.setenv("REALTOROS_MCP_SOURCE_INDEX", str(state / "source-index.json"))
    _check_index_paths()

    from mcp.server.memory_index import reset_index_cache
    from mcp.server.source_index import reset_source_index_cache

    reset_index_cache()
    reset_source_index_cache()
    yield
    reset_index_cache()
    reset_source_index_cache()
