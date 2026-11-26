"""B2 Phase 1B — Add organization_id FK to deals table.

Revision ID: 044_add_organization_id_to_deals
Revises: 043_compliance_org_profiles
Create Date: 2026-07-30

Adds:
  - deals.organization_id UUID FK → compliance.organization_profiles(organization_id)
  - Backfill: set organization_id for deals created from document_intake
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "044_add_organization_id_to_deals"
down_revision: Union[str, Sequence[str], None] = "043_compliance_org_profiles"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # 1. Add organization_id column (nullable FK).
    #    Guarded: pre-atomicity env.py runs (autocommit leak) could leave a
    #    half-applied 044 with the column present but no version stamp; a
    #    retry must not fail with "column already exists".
    columns = {c["name"] for c in inspector.get_columns("deals", schema="public")}
    if "organization_id" not in columns:
        op.add_column(
            "deals",
            sa.Column(
                "organization_id",
                sa.Uuid(),
                sa.ForeignKey(
                    "compliance.organization_profiles.organization_id",
                    ondelete="SET NULL",
                ),
                nullable=True,
            ),
            schema=None,  # public.deals
        )

    # 2. Backfill: set organization_id from document_intake → accounting.document_intake.company_id
    #    (Migration remediation: promoted_deal_id is UUID; cast to text for the
    #    JOIN against deals.id::text — PostgreSQL has no implicit uuid = text operator.)
    #    The backfill is a DATA migration for existing deployments: both
    #    document_intake tables exist only on databases that carry the
    #    out-of-band schema (production). Fresh databases skip it — there is
    #    no data to backfill. (accounting.document_intake is itself an
    #    out-of-band production table, never created by any migration.)
    if inspector.has_table("document_intake", schema="public") and inspector.has_table(
        "document_intake", schema="accounting"
    ):
        op.execute(
            sa.text(
                """
                WITH backfill AS (
                    SELECT
                        d.id AS deal_id,
                        a.company_id AS org_id
                    FROM public.deals d
                    JOIN public.document_intake di ON di.promoted_deal_id::text = d.id::text
                    JOIN accounting.document_intake a ON a.id::text = di.document_id
                    WHERE d.organization_id IS NULL
                      AND a.company_id IS NOT NULL
                      AND EXISTS (
                          SELECT 1 FROM compliance.organization_profiles op
                          WHERE op.organization_id = a.company_id
                      )
                )
                UPDATE public.deals d
                SET organization_id = bf.org_id
                FROM backfill bf
                WHERE d.id = bf.deal_id
                """
            )
        )


def downgrade() -> None:
    op.drop_column("deals", "organization_id")
