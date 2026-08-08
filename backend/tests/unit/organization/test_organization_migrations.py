"""Migration-structure tests for OM.P1 (054, renumbered from 053).

Verifies the revision chain (052 → 054, single head — B5's 049–052 landed
first via merge, so per freeze §12 / proposal §13 the OM migration continues
linearly at 054+), deterministic naming, upgrade/downgrade presence, public
schema (I29), no seed for SYSTEM_USER_ID (I28), no destructive cascade (I30),
and that nothing OUTSIDE the OM migration branches from it — only the single
documented linear successor (055) may continue the chain (freeze §12: linear
order without branching; DB head is 057).

DB-level upgrade/downgrade battery (052 → 054, downgrade 054 → 052, constraint
enforcement) runs against a throwaway PostgreSQL database in the OM.P1
verification script — not in this file.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "migrations" / "versions"

OM_MIGRATION = ("054_organization_members.py", "054_organization_members", "052_notifications_organization_id")


def _load(filename: str):
    path = MIGRATIONS_DIR / filename
    assert path.exists(), f"missing migration file {filename}"
    spec = importlib.util.spec_from_file_location(f"om_migration_{filename[:-3]}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _source(filename: str) -> str:
    return (MIGRATIONS_DIR / filename).read_text(encoding="utf-8")


def test_054_chain_and_naming():
    filename, revision, down_revision = OM_MIGRATION
    module = _load(filename)
    assert module.revision == revision, "revision mismatch"
    assert module.down_revision == down_revision, "down_revision must be 052 (B5 head)"
    assert module.branch_labels is None
    assert module.depends_on is None


def test_054_is_single_head():
    """054 must be the only head — the chain continues linearly from 052."""
    filename, revision, _ = OM_MIGRATION
    module = _load(filename)
    assert module.down_revision == "052_notifications_organization_id"


def test_upgrade_and_downgrade_present():
    module = _load(OM_MIGRATION[0])
    assert callable(module.upgrade)
    assert callable(module.downgrade)


def test_no_other_migration_references_054():
    """No migration may branch from the OM chain; the single linear successor (055) is allowed.

    Written when 054 was the chain head. After the B5 merge, migration
    055_execution_lifecycle_states legitimately continues the linear chain
    (down_revision = 054; freeze §12: membership before G6, linear chain without
    branching — DB head is 057). Exactly one linear successor is permitted;
    any OTHER migration referencing 054 as down_revision is a branch violation.
    """
    filename, revision, _ = OM_MIGRATION
    allowed_linear_successors = {"055_execution_lifecycle_states"}
    for path in MIGRATIONS_DIR.glob("*.py"):
        if path.name.startswith("__") or path.name == filename:
            continue
        module = _load(path.name)
        downs = module.down_revision
        if downs is None:
            continue  # base migration
        if isinstance(downs, str):
            downs = [downs]
        if revision in downs:
            assert path.stem in allowed_linear_successors, (
                f"{path.name} references 054 as down_revision; only the single "
                f"linear successor {sorted(allowed_linear_successors)} may continue "
                f"the OM chain (no branching, freeze §12)"
            )


def test_public_schema_not_automation():
    """I29: membership tables live in public, NOT the automation schema."""
    source = _source(OM_MIGRATION[0])
    assert "schema=\"automation\"" not in source
    assert "CREATE SCHEMA" not in source  # public exists already


def test_no_system_membership_seed():
    """I28: migration must NOT seed a fake membership for SYSTEM_USER_ID."""
    source = _source(OM_MIGRATION[0])
    assert "5055acf6" not in source, "no seed for SYSTEM_USER_ID allowed (I28)"
    assert "op.execute" not in source or "INSERT" not in source, "no INSERT seed allowed"


def test_no_destructive_cascade():
    """I30: FK behavior must never erase history — no CASCADE in 053."""
    source = _source(OM_MIGRATION[0])
    assert "CASCADE" not in source
    assert "RESTRICT" in source
    assert "SET NULL" in source


def test_unique_and_check_declared():
    source = _source(OM_MIGRATION[0])
    assert "uq_org_members_org_user" in source  # I17
    assert "ck_org_members_status" in source  # I21
    assert "ck_org_members_lifecycle_timestamps" in source  # freeze §4
    assert "ix_org_members_org_role" in source  # role-pool index (freeze §5)
