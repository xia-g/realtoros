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
    # 1. Add organization_id column (nullable FK)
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
    op.execute(
        sa.text(
            """
            WITH backfill AS (
                SELECT
                    d.id AS deal_id,
                    a.company_id AS org_id
                FROM public.deals d
                JOIN public.document_intake di ON di.promoted_deal_id = d.id::text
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
