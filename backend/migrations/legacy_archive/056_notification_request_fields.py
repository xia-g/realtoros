"""B5 S7 — notifications notification-request fields (additive, N1–N4).

Revision ID: 056_notification_request_fields
Revises: 055_execution_lifecycle_states
Create Date: 2026-08-07

Why this migration exists (S7a audit, docs/epics/program-b/b5-business-automation/
s7-notification.md §3/§4 — decision D2): the frozen ``NotificationRequest`` DTO
(ports.py, plan §14 N1–N4) carries provenance/dedup/traceability fields that the
``notifications`` table cannot store yet. The automation notification-request
writer (N1) persists the request row in the SAME transaction as the reminder
send / escalation trigger, so the table needs:

- 10 additive NULLABLE columns: ``dedup_key`` (N4), ``source_aggregate_type`` /
  ``source_aggregate_id`` (provenance), ``deal_id`` / ``task_id`` / ``workflow_id``
  (source refs; ``workflow_id`` reserved — freeze W1, always NULL in v1),
  ``template_key`` (delivery hint), ``causation_id`` / ``correlation_id`` (I4),
  ``requested_at`` (I18, UTC). Legacy writers (3 consumers + NotificationService)
  only write the pre-056 columns — additive NULLABLE does not break them.
- partial UNIQUE index ``uq_notifications_dedup_key ON notifications(dedup_key)
  WHERE dedup_key IS NOT NULL`` — the final dedup backstop (N4): a repeated
  command cannot create a duplicate request row. Legacy rows are NULL → untouched.
- composite index ``ix_notifications_organization_status
  (organization_id, status)`` — org-scoped delivery scan (org → status order).
- drop NOT NULL on ``user_id`` — ``escalated_to_user_id=None`` (escalation without
  a resolved recipient, N3) must be persistable; legacy writers always pass a
  user_id → unaffected.

Deliberately NOT added (S7 §3.3, deferred to the delivery contract B5.6+):
``recipient_type``, ``next_attempt_at``, ``failure_classification``,
``created_by``, status CHECK.

Compatibility: 052 is NOT rewritten — its org column/index/FK stay as applied.
Downgrade (056 → 055) drops the added surface and reverts ``user_id`` NOT NULL
GUARDED: it refuses when NULL rows exist (documented data-loss caveat, S7 §4.2).

Idempotent (remediation pattern 044/048/052): column/index creation is guarded
by inspector checks — safe to re-run on partially-applied databases.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "056_notification_request_fields"
down_revision: Union[str, Sequence[str], None] = "055_execution_lifecycle_states"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: The 10 additive notification-request columns (S7 D2, §4.1) — name → type.
#: All NULLABLE; ``requested_at`` is TIMESTAMPTZ (I18, UTC).
NOTIFICATION_REQUEST_COLUMNS: dict[str, sa.types.TypeEngine] = {
    "dedup_key": sa.String(255),
    "source_aggregate_type": sa.String(50),
    "source_aggregate_id": sa.Uuid(),
    "deal_id": sa.Uuid(),
    "task_id": sa.Uuid(),
    "workflow_id": sa.Uuid(),
    "template_key": sa.String(100),
    "causation_id": sa.String(255),
    "correlation_id": sa.String(255),
    "requested_at": sa.DateTime(timezone=True),
}

PARTIAL_UNIQUE_INDEX = "uq_notifications_dedup_key"
COMPOSITE_INDEX = "ix_notifications_organization_status"


def _column_names(bind) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns("notifications")}


def _column_nullable(bind) -> dict[str, bool]:
    return {c["name"]: c["nullable"] for c in sa.inspect(bind).get_columns("notifications")}


def _index_names(bind) -> set[str]:
    return {i["name"] for i in sa.inspect(bind).get_indexes("notifications")}


def upgrade() -> None:
    bind = op.get_bind()
    existing = _column_names(bind)

    # 1. Additive notification-request columns (all NULLABLE).
    for name, col_type in NOTIFICATION_REQUEST_COLUMNS.items():
        if name not in existing:
            op.add_column("notifications", sa.Column(name, col_type, nullable=True))

    # 2. Partial UNIQUE dedup backstop (N4) — only non-NULL keys participate,
    #    so legacy rows (dedup_key IS NULL) are untouched.
    if PARTIAL_UNIQUE_INDEX not in _index_names(bind):
        op.create_index(
            PARTIAL_UNIQUE_INDEX,
            "notifications",
            ["dedup_key"],
            unique=True,
            postgresql_where=sa.text("dedup_key IS NOT NULL"),
        )

    # 3. Composite (organization_id, status) — org-scoped delivery scan.
    if COMPOSITE_INDEX not in _index_names(bind):
        op.create_index(
            COMPOSITE_INDEX,
            "notifications",
            ["organization_id", "status"],
        )

    # 4. user_id → nullable (N3: escalation without a resolved recipient persists
    #    with user_id NULL). Legacy writers always pass a user_id — unaffected.
    if _column_nullable(bind).get("user_id") is False:
        op.alter_column(
            "notifications",
            "user_id",
            existing_type=sa.Uuid(),
            nullable=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    indexes = _index_names(bind)
    columns = _column_names(bind)

    # Revert user_id NOT NULL — GUARDED (S7 §4.2): refuse when NULL rows exist
    # rather than silently dropping data (documented data-loss caveat).
    if _column_nullable(bind).get("user_id") is True:
        null_rows = bind.execute(
            sa.text("SELECT count(*) FROM notifications WHERE user_id IS NULL")
        ).scalar_one()
        if null_rows > 0:
            raise RuntimeError(
                "Cannot downgrade 056 → 055: notifications.user_id has "
                f"{null_rows} NULL row(s); backfill or delete them first "
                "(S7 §4.2 documented data-loss caveat)."
            )
        op.alter_column(
            "notifications",
            "user_id",
            existing_type=sa.Uuid(),
            nullable=False,
        )

    if PARTIAL_UNIQUE_INDEX in indexes:
        op.drop_index(PARTIAL_UNIQUE_INDEX, table_name="notifications")

    if COMPOSITE_INDEX in indexes:
        op.drop_index(COMPOSITE_INDEX, table_name="notifications")

    for name in NOTIFICATION_REQUEST_COLUMNS:
        if name in columns:
            op.drop_column("notifications", name)
