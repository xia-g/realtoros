#!/usr/bin/env python3
"""Maintained entrypoint for the RealEstateOS MCP server.

Usage:
    .venv/bin/python run_mcp.py [transport]

Transport defaults to "stdio". Override with the ``MCP_TRANSPORT``
environment variable or by passing a transport name as the first argument
(``stdio``, ``http``, ``sse``, ``streamable-http``).
"""

from __future__ import annotations

import os
import sys
import sysconfig
from pathlib import Path
from typing import NoReturn


def _fail(message: str) -> NoReturn:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def _reorder_path(repo_root: Path, site_packages: str) -> None:
    """Ensure the installed MCP SDK is resolved before the local package.

    The repository contains a top-level ``mcp/`` directory.  Because
    ``sys.path[0]`` is the script directory when this file is executed, the
    local ``mcp`` package would otherwise shadow the installed ``mcp`` SDK.

    ``repo_root/backend`` is also placed on the path: several backend modules
    use legacy bare imports (``compliance.*``, ``application.*``,
    ``infrastructure.*``) that only resolve with the ``backend`` directory
    itself on ``sys.path`` — the same convention the pytest harness uses
    (``PYTHONPATH=repo:repo/backend``).  Without it the ``knowledge_revision``
    tool fails with ``ModuleNotFoundError: No module named 'compliance'``.
    """
    backend_dir = str(repo_root / "backend")
    filtered = [
        entry
        for entry in sys.path
        if entry not in ("", str(repo_root), backend_dir, site_packages)
    ]
    sys.path[:] = [site_packages, str(repo_root), backend_dir, *filtered]


def main() -> None:
    repo_root = Path(__file__).resolve().parent
    venv_dir = repo_root / ".venv"

    if not venv_dir.is_dir():
        _fail(f"virtual environment not found at {venv_dir}")

    site_packages = sysconfig.get_paths()["purelib"]
    if not Path(site_packages).is_dir():
        _fail(f"site-packages directory not found: {site_packages}")

    _reorder_path(repo_root, site_packages)

    try:
        import mcp  # noqa: F401  (imported to ensure the SDK is resolvable)
        import mcp.server as mcp_server
    except ImportError as exc:
        _fail(f"failed to import the installed MCP SDK: {exc}")

    local_server = repo_root / "mcp" / "server"
    if not local_server.is_dir():
        _fail(f"local MCP server directory not found: {local_server}")

    local_server_str = str(local_server)
    if local_server_str not in mcp_server.__path__:
        mcp_server.__path__.append(local_server_str)

    try:
        import mcp.server.main as main_module
    except Exception as exc:  # noqa: BLE001 - surface a clear diagnostic
        _fail(f"failed to import mcp.server.main: {exc}")

    transport = os.environ.get("MCP_TRANSPORT") or (
        sys.argv[1] if len(sys.argv) > 1 else "stdio"
    )

    try:
        main_module.mcp.run(transport=transport)  # type: ignore[arg-type]
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()