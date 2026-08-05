"""OM.P1 — Create public.organization_members (ADR-054 §5.1, freeze I16–I30).

Revision ID: 054_organization_members
Revises: 052_notifications_organization_id
Create Date: 2026-08-05
Renumbered: 053 -> 054 (B5 merged first — 049-052 in tree, freeze
  §12 / proposal §13: linear order, membership before B5 G6)

Creates (schema public, NOT automation — I29):
  - public.organization_members — canonical user<->org membership (I16)

Invariants: I17 (UNIQUE(organization_id, user_id)), I21 (status CHECK
active/suspended/revoked/archived — invited/reactivate deferred v2),
I18 (TIMESTAMPTZ), I22 (version for optimistic concurrency),
I30 (FK RESTRICT org/user — audit history never cascade-deleted; created_by/
updated_by SET NULL). Lifecycle timestamp consistency CHECK (freeze §4):
each transition timestamp set only by its own transition; archived implies a
prior revoke (freeze §7).

org/user immutability (I19) is enforced at the APPLICATION level (frozen domain
aggregate + state machine has no update path for org/user); freeze I19 states a
SQL trigger is NOT required because the service has no such path.

NO seed (system actor NEVER gets a membership row, I28), NO destructive cascade,
NO metadata JSONB (deferred, proposal §5.1 justification). Additive (I31):
old code never reads this table; downgrade = DROP TABLE (allowed until the
table is activated in production, freeze §12).

Dependencies (exist before 053): public.users (001), compliance.organization_profiles (043).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "054_organization_members"
down_revision: Union[str, Sequence[str], None] = "052_notifications_organization_id"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "organization_members",
        sa.Column(
            "id",
            sa.Uuid(),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role_code", sa.String(50), nullable=False),
        sa.Column(
            "status",
            sa.String(20),
            nullable=False,
            server_default=sa.text("'active'"),
        ),
        sa.Column(
            "joined_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column(
            "source",
            sa.String(50),
            nullable=False,
            server_default=sa.text("'api'"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'suspended', 'revoked', 'archived')",
            name="ck_org_members_status",
        ),
        sa.CheckConstraint(
            "(status = 'active' AND suspended_at IS NULL AND revoked_at IS NULL AND archived_at IS NULL)"
            " OR (status = 'suspended' AND suspended_at IS NOT NULL AND revoked_at IS NULL AND archived_at IS NULL)"
            " OR (status = 'revoked' AND revoked_at IS NOT NULL AND archived_at IS NULL)"
            " OR (status = 'archived' AND archived_at IS NOT NULL AND revoked_at IS NOT NULL)",
            name="ck_org_members_lifecycle_timestamps",
        ),
        sa.UniqueConstraint(
            "organization_id", "user_id", name="uq_org_members_org_user"
        ),
    )

    # FKs — RESTRICT for org/user (I30, history never cascade-deleted);
    # SET NULL for actor provenance (NULL = system actor, I28).
    op.create_foreign_key(
        "fk_org_members_organization_id",
        "organization_members",
        "organization_profiles",
        ["organization_id"],
        ["organization_id"],
        referent_schema="compliance",
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_org_members_user_id",
        "organization_members",
        "users",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_org_members_created_by",
        "organization_members",
        "users",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_org_members_updated_by",
        "organization_members",
        "users",
        ["updated_by"],
        ["id"],
        ondelete="SET NULL",
    )

    # Org-scoped indexes (I23) + role-pool index (freeze §5).
    op.create_index(
        "ix_org_members_org_status",
        "organization_members",
        ["organization_id", "status"],
    )
    op.create_index(
        "ix_org_members_org_role",
        "organization_members",
        ["organization_id", "role_code", "status"],
    )
    op.create_index("ix_org_members_user", "organization_members", ["user_id"])


def downgrade() -> None:
    # I30: reversible until activated in production (freeze §12).
    op.drop_table("organization_members")
