"""WI-2 matrix and the 096 grant file must state one contract for revisions.

``public.knowledge_revisions`` is append-only: runtime may read and append, and
must never hold UPDATE/DELETE. The matrix in ``init_runtime_privileges`` and
``096_knowledge_revisions_runtime_grants.sql`` are two files describing the same
rule, so this test reads both and fails when they drift apart.
"""
from __future__ import annotations

import re
from pathlib import Path

from backend.scripts.init_runtime_privileges import (
    FORBIDDEN_TABLE_PRIVS,
    NARROW_TABLE_PRIVS,
    forbidden_checks,
    required_checks,
)

GRANT_FILE = (
    Path(__file__).resolve().parents[3]
    / "migrations"
    / "ddl"
    / "096_knowledge_revisions_runtime_grants.sql"
)
TABLE = "public.knowledge_revisions"


def _sql() -> str:
    return GRANT_FILE.read_text(encoding="utf-8")


def test_grant_file_grants_exactly_the_matrix_set() -> None:
    match = re.search(
        rf"GRANT\s+([A-Z, ]+?)\s+ON\s+{re.escape(TABLE)}\s+TO",
        _sql(),
        re.IGNORECASE,
    )
    assert match, f"no GRANT on {TABLE} in {GRANT_FILE.name}"
    granted = {part.strip().upper() for part in match.group(1).split(",") if part.strip()}
    assert granted == set(NARROW_TABLE_PRIVS[("public", "knowledge_revisions")])


def test_grant_file_revokes_every_forbidden_privilege() -> None:
    match = re.search(
        rf"REVOKE\s+([A-Z, ]+?)\s+ON\s+{re.escape(TABLE)}\s+FROM",
        _sql(),
        re.IGNORECASE,
    )
    assert match, f"no REVOKE on {TABLE} in {GRANT_FILE.name}"
    revoked = {part.strip().upper() for part in match.group(1).split(",") if part.strip()}
    assert set(FORBIDDEN_TABLE_PRIVS[("public", "knowledge_revisions")]) <= revoked


def test_matrix_narrows_both_revision_tables() -> None:
    assert NARROW_TABLE_PRIVS[("public", "knowledge_revisions")] == ("SELECT", "INSERT")
    assert NARROW_TABLE_PRIVS[("app", "knowledge_revisions")] == ("SELECT", "INSERT")


def test_required_checks_cover_revision_reads_and_appends() -> None:
    checks = set(required_checks())
    assert ("table", TABLE, "SELECT") in checks
    assert ("table", TABLE, "INSERT") in checks


def test_forbidden_checks_cover_every_mutating_privilege() -> None:
    forbidden = {priv for kind, obj, priv in forbidden_checks() if obj == TABLE and kind == "table"}
    assert {"UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"} <= forbidden
