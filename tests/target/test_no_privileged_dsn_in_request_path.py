"""P0.6-F gate — the request path must not open its own database connections.

Two defects already shipped here, both invisible to tests that assert only on
RLS:

1. ``backend/config.py`` had a hard-coded privileged ``DATABASE_SYNC_URL``, so
   clients/properties ran outside RLS on a superuser role.
2. clients/properties filtered objects only by id, so a privileged connection
   turned the routes into a cross-tenant IDOR.

This module pins both invariants. Connection strings and privately created
engines inside ``backend/api`` / ``backend/application`` are failures, not
style issues: they silently defeat every RLS policy.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterator

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCANNED_PACKAGES = ("backend/api", "backend/application")

_FORBIDDEN = (
    re.compile(r"postgresql(\+\w+)?://"),
    re.compile(r"\bcreate_async_engine\s*\("),
    re.compile(r"\bcreate_engine\s*\("),
)


def _python_files() -> Iterator[Path]:
    for package in _SCANNED_PACKAGES:
        base = _REPO_ROOT / package
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            yield path


def test_request_path_has_no_connection_strings_or_private_engines() -> None:
    offenders: list[str] = []
    for path in _python_files():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            for pattern in _FORBIDDEN:
                if pattern.search(line):
                    rel = path.relative_to(_REPO_ROOT)
                    offenders.append(f"{rel}:{lineno}: {stripped}")
                    break
    assert not offenders, (
        "request-path code must use the shared session factory from "
        "settings.DATABASE_URL; found:\n" + "\n".join(offenders)
    )


def test_sync_dsn_inherits_the_async_role(monkeypatch: pytest.MonkeyPatch) -> None:
    """``DATABASE_SYNC_URL`` must not fall back to a privileged role.

    The sync DSN is what psycopg2-based routes use. When it is left at a
    hard-coded superuser value those routes bypass RLS entirely.
    """
    from backend.config import Settings

    monkeypatch.delenv("DATABASE_SYNC_URL", raising=False)
    monkeypatch.setenv(
        "DATABASE_URL",
        os.environ.get("DATABASE_URL", "postgresql+asyncpg://app_role:pw@db:5432/app"),
    )
    settings = Settings()
    async_dsn = str(settings.DATABASE_URL)
    assert settings.DATABASE_SYNC_URL, "sync DSN must be populated"
    async_role = async_dsn.split("://", 1)[1].split(":", 1)[0]
    sync_role = str(settings.DATABASE_SYNC_URL).split("://", 1)[1].split(":", 1)[0]
    assert sync_role == async_role, (
        f"sync DSN runs as {sync_role!r} while the app role is {async_role!r}"
    )
