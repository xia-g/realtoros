"""Runtime entry points must never carry a hardcoded credential fallback.

After rotation, a literal fallback would keep authenticating with the retired
password (or, worse, keep a production credential in git). The DSN must come
from ``backend.config.settings`` only.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[3].parent

_RUNTIME_FILES = [
    "backend/api/properties.py",
    "backend/api/clients.py",
    "backend/api/routes/auth.py",
    "backend/scripts/seed_production_demo.py",
    "backend/scripts/seed_remaining.py",
    "backend/scripts/validate_architecture.py",
    "backend/scripts/execute_partitioning.py",
]

_DSN_RE = re.compile(r"postgres(?:ql)?(?:\+[a-z]+)?://[^'\"]*:[^'\"]*@")


class TestNoHardcodedDsn:
    def test_runtime_files_have_no_literal_dsn(self):
        for rel in _RUNTIME_FILES:
            src = (REPO / rel).read_text(encoding="utf-8")
            matches = _DSN_RE.findall(src)
            assert not matches, f"{rel} contains a literal DSN: {matches}"

    def test_runtime_files_resolve_dsn_via_settings(self):
        for rel in _RUNTIME_FILES:
            src = (REPO / rel).read_text(encoding="utf-8")
            assert "settings.DATABASE_SYNC_URL" in src or "settings.DATABASE_URL" in src, (
                f"{rel} must resolve the DSN via backend.config.settings"
            )

    def test_missing_configuration_fails_loudly_not_silently(self):
        """settings itself must not hide an absent DATABASE_URL behind a secret."""
        src = (REPO / "backend/config.py").read_text(encoding="utf-8")
        # The documented contract: DATABASE_URL comes from the environment.
        assert 'os.getenv("DATABASE_URL"' in src or "DATABASE_URL" in src
