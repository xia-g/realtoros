"""B5 P1 — notifications.organization_id additive column (freeze §4.7/N2, plan §6 052).

Revision ID: 052_notifications_organization_id
Revises: 051_automation_dead_letters
Create Date: 2026-08-05

Additive (M7/N2): `notifications.organization_id UUID NULL` + index + FK →
compliance.organization_profiles.organization_id ON DELETE SET NULL. Old rows
stay NULL (backfill from payload JSONB is an optional data-quality step).
Existing notification writers are untouched.

Idempotent (remediation pattern 044/048): column/index/FK creation guarded by
inspector checks — safe to re-run on partially-applied databases.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "052_notifications_organization_id"
down_revision: Union[str, Sequence[str], None] = "051_automation_dead_letters"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_names(bind) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns("notifications")}


def _index_names(bind) -> set[str]:
    return {i["name"] for i in sa.inspect(bind).get_indexes("notifications")}


def _fk_names(bind) -> set[str]:
    return {fk["name"] for fk in sa.inspect(bind).get_foreign_keys("notifications")}


def upgrade() -> None:
    bind = op.get_bind()

    if "organization_id" not in _column_names(bind):
        op.add_column(
            "notifications",
            sa.Column("organization_id", sa.Uuid(), nullable=True),
        )

    if "ix_notifications_organization_id" not in _index_names(bind):
        op.create_index("ix_notifications_organization_id", "notifications", ["organization_id"])

    if "fk_notifications_organization_id" not in _fk_names(bind):
        op.create_foreign_key(
            "fk_notifications_organization_id",
            "notifications",
            "organization_profiles",
            ["organization_id"],
            ["organization_id"],
            referent_schema="compliance",
            ondelete="SET NULL",
        )


def downgrade() -> None:
    bind = op.get_bind()

    if "fk_notifications_organization_id" in _fk_names(bind):
        op.drop_constraint("fk_notifications_organization_id", "notifications", type_="foreignkey")

    if "ix_notifications_organization_id" in _index_names(bind):
        op.drop_index("ix_notifications_organization_id", table_name="notifications")

    if "organization_id" in _column_names(bind):
        op.drop_column("notifications", "organization_id")
