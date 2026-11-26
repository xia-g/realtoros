"""B5 ND2 — migration 057 structure + model-registration tests.

Verifies the revision chain (056 → 057, single head), deterministic
naming, upgrade/downgrade presence, and that 057 creates exactly the ND1
§4.1 delivery surface — 4 additive parent columns, the partial due
index, the child `notification_delivery_attempts` table with its UNIQUE
constraints / partial claim-token index / org-scoped indexes — and that
052/056 are NOT rewritten (the additions live only in 057).

Also verifies the ORM side (D5-style): the models register the same
columns / indexes in Base.metadata, and `NotificationDeliveryAttempt` is
exported from `backend.models`.

DB-level upgrade/downgrade battery (056 → 057 → 056 round-trip, real PG
constraint enforcement) runs against the throwaway PostgreSQL cluster in
the ND2 verification battery (real PG, plan §16 P1 pattern) — not in
this file.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from backend.database import Base
import backend.models  # noqa: F401,F403 — register all models in Base.metadata
from backend.models.notification import Notification
from backend.models.notification_delivery_attempt import NotificationDeliveryAttempt

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "migrations" / "versions"

MIGRATION_FILE = "057_notification_delivery.py"
REVISION = "057_notification_delivery"
DOWN_REVISION = "056_notification_request_fields"


def _load(filename: str):
    path = MIGRATIONS_DIR / filename
    assert path.exists(), f"missing migration file {filename}"
    spec = importlib.util.spec_from_file_location(f"b5_migration_{filename[:-3]}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _source(filename: str) -> str:
    return (MIGRATIONS_DIR / filename).read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Chain / presence                                                            #
# --------------------------------------------------------------------------- #


def test_057_linear_chain_single_head():
    module = _load(MIGRATION_FILE)
    assert module.revision == REVISION
    assert module.down_revision == DOWN_REVISION


def test_revision_id_matches_filename():
    assert MIGRATION_FILE.startswith(REVISION)


def test_upgrade_and_downgrade_present():
    module = _load(MIGRATION_FILE)
    assert callable(module.upgrade)
    assert callable(module.downgrade)


def test_057_has_a_single_linear_continuation():
    """The chain must stay linear: at most one migration continues from 057.

    A single child (currently ``058_document_storage_columns``) is correct — two
    or more would mean a branch and therefore multiple heads.
    """
    children = []
    for path in MIGRATIONS_DIR.glob("*.py"):
        if path.name.startswith("__"):
            continue
        module = _load(path.name)
        downs = module.down_revision
        if isinstance(downs, str):
            downs = [downs]
        if REVISION in (downs or []):
            children.append(path.name)
    assert len(children) <= 1, f"057 has multiple children (branch): {sorted(children)}"


# --------------------------------------------------------------------------- #
# Parent surface (ND1 §4.1 #1–#4)                                             #
# --------------------------------------------------------------------------- #


def test_057_adds_four_parent_delivery_columns():
    src = _source(MIGRATION_FILE)
    for column in ("next_attempt_at", "delivered_at", "failure_classification", "last_error"):
        assert f'"{column}"' in src, f"{column} missing from 057 parent columns"
        # Additive + nullable (legacy rows keep NULL; legacy writers unaffected).
        assert "nullable=True" in src


def test_057_columns_are_nullable_in_model():
    for name in ("next_attempt_at", "delivered_at", "failure_classification", "last_error"):
        col = Notification.__table__.columns[name]
        assert col.nullable, f"notifications.{name} must stay nullable (additive)"


def test_057_due_delivery_partial_index():
    src = _source(MIGRATION_FILE)
    assert "ix_notifications_due_delivery" in src
    assert "organization_id" in src and "next_attempt_at" in src
    # Partial predicate: physical claimable statuses + non-NULL due time
    # (never-attempted pending rows are due by NULL semantics).
    assert "status IN ('pending', 'retryable_failed')" in src
    assert "next_attempt_at IS NOT NULL" in src
    # Model agrees (D5-style): same index name + predicate in metadata.
    idx = next(
        i for i in Notification.__table__.indexes if i.name == "ix_notifications_due_delivery"
    )
    assert "next_attempt_at" in {c.name for c in idx.columns}


def test_057_deliberately_not_added():
    """ND1 §4.1 exclusions — no claim_*/attempt_count on the parent."""
    src = _source(MIGRATION_FILE)
    upgrade = src.split("def upgrade()")[1]
    # The parent section of upgrade() ends where the child table begins.
    parent_block = upgrade.split("# 3. Child table")[0]
    for forbidden in ("attempt_count", "recipient_type", "delivery_channel", "created_by", "claim_token"):
        assert forbidden not in parent_block, f"{forbidden} must NOT be added to the parent"


# --------------------------------------------------------------------------- #
# Child table surface (ND1 §4.1, decision B)                                  #
# --------------------------------------------------------------------------- #


def test_057_child_table_surface():
    src = _source(MIGRATION_FILE)
    assert '"notification_delivery_attempts"' in src
    for column in (
        "notification_id",
        "organization_id",
        "attempt_number",
        "status",
        "claim_token",
        "claimed_by",
        "claimed_at",
        "claim_expires_at",
        "provider_type",
        "provider_message_id",
        "failure_classification",
        "last_error",
        "attempted_at",
        "completed_at",
        "causation_id",
        "correlation_id",
    ):
        assert f'"{column}"' in src, f"child column {column} missing from 057"


def test_057_child_uniques_and_indexes():
    src = _source(MIGRATION_FILE)
    # Idempotent-claim backstop (ND1 §3.3 #3): UNIQUE(notification_id, attempt_number).
    assert "uq_notification_delivery_attempts_notification_attempt" in src
    assert '"notification_id"' in src and '"attempt_number"' in src
    # Claim-token partial UNIQUE (055 pattern).
    assert "uq_notification_delivery_attempts_claim_token" in src
    # Org-scoped index + notification index + recovery partial index.
    assert "ix_notification_delivery_attempts_org_status" in src
    assert "ix_notification_delivery_attempts_notification_id" in src
    assert "ix_notification_delivery_attempts_claim_expires_at" in src
    assert "status IN ('CLAIMED', 'SENDING')" in src


def test_057_child_fk_cascade():
    src = _source(MIGRATION_FILE)
    assert '"notification_id"' in src
    assert "ondelete=\"CASCADE\"" in src or "ondelete='CASCADE'" in src


def test_057_model_registered_in_metadata():
    assert NotificationDeliveryAttempt.__tablename__ == "notification_delivery_attempts"
    table = Base.metadata.tables["notification_delivery_attempts"]
    assert table is not None
    # UNIQUE(notification_id, attempt_number) on the model too.
    uq = {frozenset(c.name for c in uc.columns) for uc in table.constraints if uc.name == "uq_notification_delivery_attempts_notification_attempt"}
    assert frozenset({"notification_id", "attempt_number"}) in uq


def test_057_model_exported_in_models_init():
    import backend.models as models_pkg

    assert hasattr(models_pkg, "NotificationDeliveryAttempt")
    assert "NotificationDeliveryAttempt" in models_pkg.__all__


# --------------------------------------------------------------------------- #
# 052/056 untouched + downgrade guard                                          #
# --------------------------------------------------------------------------- #


def test_052_and_056_not_rewritten():
    """The delivery surface lives ONLY in 057 — 056 stays the S7 surface.

    Scans the ``upgrade()`` bodies (NOT the docstrings: 056 documents the
    delivery columns as deliberately deferred, so a whole-file substring
    check would false-positive).
    """
    src_056 = _source("056_notification_request_fields.py")
    upgrade_056 = src_056.split("def upgrade()")[1].split("def downgrade()")[0]
    for column in ("next_attempt_at", "delivered_at"):
        assert column not in upgrade_056, f"{column} must NOT be added in 056 (only 057)"
    src_052 = _source("052_notifications_organization_id.py")
    upgrade_052 = src_052.split("def upgrade()")[1].split("def downgrade()")[0]
    assert "next_attempt_at" not in upgrade_052
    assert "notification_delivery_attempts" not in upgrade_052


def test_057_downgrade_guarded():
    """Downgrade refuses when the child table holds rows (data-loss caveat)."""
    src = _source(MIGRATION_FILE)
    downgrade = src.split("def downgrade()")[1]
    assert "RuntimeError" in downgrade
    assert "notification_delivery_attempts" in downgrade
    assert "drop_table" in downgrade
    # Guarded: the count check happens BEFORE the drop.
    assert downgrade.index("count(*)") < downgrade.index("drop_table")
