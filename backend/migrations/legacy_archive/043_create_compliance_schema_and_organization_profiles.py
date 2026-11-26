"""B2 Phase 1A — Create compliance schema + organization_profiles table.

Revision ID: 043_compliance_org_profiles
Revises: 042b_add_lifecycle_stage_check
Create Date: 2026-07-30

Creates:
  - compliance schema (CREATE SCHEMA IF NOT EXISTS)
  - compliance.organization_profiles table with all domain columns
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "043_compliance_org_profiles"
down_revision: Union[str, Sequence[str], None] = "042b_add_lifecycle_stage_check"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Create compliance schema
    op.execute(sa.text("CREATE SCHEMA IF NOT EXISTS compliance"))

    # 2. Create organization_profiles table
    op.create_table(
        "organization_profiles",
        sa.Column("organization_id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("entity_type", sa.String(20), nullable=False),
        sa.Column("inn", sa.String(12), nullable=False, unique=True),
        sa.Column("tax_regime", sa.String(30), nullable=False),
        sa.Column("has_employees", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("has_vat", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("region_code", sa.String(20), nullable=False, server_default=sa.text("''")),
        sa.Column("region_system", sa.String(20), nullable=False, server_default=sa.text("'okato'")),
        sa.Column("reporting_period", sa.String(20), nullable=False, server_default=sa.text("'yearly'")),
        sa.Column("settings", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'active'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(100), nullable=True),
        sa.Column("updated_by", sa.String(100), nullable=True),
        sa.Column("source", sa.String(50), nullable=True),
        sa.Column("archived_at", sa.DateTime(), nullable=True),
        schema="compliance",
    )


def downgrade() -> None:
    op.drop_table("organization_profiles", schema="compliance")
    # Keep the compliance schema — other streams may use it
