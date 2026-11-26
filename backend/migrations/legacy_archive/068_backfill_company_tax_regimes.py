"""Backfill accounting tax regimes and open fiscal periods for objectively derivable companies.

Revision ID: 068_backfill_company_tax_regimes
Revises: 067_primary_event_document_unique
Create Date: 2026-11-14
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "068_backfill_company_tax_regimes"
down_revision: Union[str, Sequence[str], None] = "067_primary_event_document_unique"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Create audit table
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS accounting.migration_068_onboarding_audit (
                company_id UUID NOT NULL,
                action VARCHAR(50) NOT NULL,
                reason TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS idx_m068_audit_company 
                ON accounting.migration_068_onboarding_audit (company_id)
            """
        )
    )

    # 2. Record SKIPPED_ALREADY_CONFIGURED
    op.execute(
        sa.text(
            """
            INSERT INTO accounting.migration_068_onboarding_audit (company_id, action, reason)
            SELECT c.id, 'SKIPPED_ALREADY_CONFIGURED', 'Company already has active tax regime'
            FROM public.companies c
            WHERE EXISTS (
                SELECT 1 FROM accounting.tax_regime tr
                WHERE tr.company_id = c.id AND tr.is_active = true
            )
            AND NOT EXISTS (
                SELECT 1 FROM accounting.migration_068_onboarding_audit a WHERE a.company_id = c.id
            )
            """
        )
    )

    # 3. Record SKIPPED_UNMAPPED
    op.execute(
        sa.text(
            """
            INSERT INTO accounting.migration_068_onboarding_audit (company_id, action, reason)
            SELECT c.id, 'SKIPPED_UNMAPPED', 'Company is not mapped to an active organization profile'
            FROM public.companies c
            WHERE NOT EXISTS (
                SELECT 1 FROM accounting.tax_regime tr
                WHERE tr.company_id = c.id AND tr.is_active = true
            )
            AND NOT EXISTS (
                SELECT 1 FROM compliance.company_organization_mapping m
                WHERE m.company_id = c.id AND m.status = 'active'
            )
            AND NOT EXISTS (
                SELECT 1 FROM accounting.migration_068_onboarding_audit a WHERE a.company_id = c.id
            )
            """
        )
    )

    # 4. Record SKIPPED_CONFLICT
    op.execute(
        sa.text(
            """
            INSERT INTO accounting.migration_068_onboarding_audit (company_id, action, reason)
            SELECT 
                c.id, 
                'SKIPPED_CONFLICT', 
                'Conflicting or invalid tax regime: company=' || COALESCE(c.tax_regime, 'null') || 
                ', profile=' || COALESCE(op.tax_regime, 'null') || 
                ', has_vat=' || COALESCE(op.has_vat::text, 'null')
            FROM public.companies c
            JOIN compliance.company_organization_mapping m ON m.company_id = c.id AND m.status = 'active'
            JOIN compliance.organization_profiles op ON op.organization_id = m.organization_id
            WHERE NOT EXISTS (
                SELECT 1 FROM accounting.tax_regime tr
                WHERE tr.company_id = c.id AND tr.is_active = true
            )
            AND (
                -- conflict between c.tax_regime and op.tax_regime (normalizing osn -> osno)
                (CASE WHEN lower(trim(c.tax_regime)) = 'osn' THEN 'osno' ELSE lower(trim(c.tax_regime)) END) <>
                (CASE WHEN lower(trim(op.tax_regime)) = 'osn' THEN 'osno' ELSE lower(trim(op.tax_regime)) END)
                OR
                -- invalid regime type
                (CASE WHEN lower(trim(op.tax_regime)) = 'osn' THEN 'osno' ELSE lower(trim(op.tax_regime)) END) NOT IN ('usn_income', 'usn_income_expense', 'osno', 'psn')
                OR
                -- invalid VAT state for OSNO
                ((CASE WHEN lower(trim(op.tax_regime)) = 'osn' THEN 'osno' ELSE lower(trim(op.tax_regime)) END) = 'osno' AND op.has_vat = false)
            )
            AND NOT EXISTS (
                SELECT 1 FROM accounting.migration_068_onboarding_audit a WHERE a.company_id = c.id
            )
            """
        )
    )

    # 5. Insert accounting.tax_regime for derivable companies
    op.execute(
        sa.text(
            """
            INSERT INTO accounting.tax_regime (id, company_id, regime_type, valid_from, settings_json, is_active, created_at)
            SELECT 
                gen_random_uuid(),
                c.id,
                (CASE WHEN lower(trim(op.tax_regime)) = 'osn' THEN 'osno' ELSE lower(trim(op.tax_regime)) END)::accounting.tax_regime_type,
                '2026-01-01'::date,
                jsonb_build_object('has_vat', op.has_vat),
                true,
                now()
            FROM public.companies c
            JOIN compliance.company_organization_mapping m ON m.company_id = c.id AND m.status = 'active'
            JOIN compliance.organization_profiles op ON op.organization_id = m.organization_id
            WHERE NOT EXISTS (
                SELECT 1 FROM accounting.tax_regime tr
                WHERE tr.company_id = c.id AND tr.is_active = true
            )
            AND (
                (CASE WHEN lower(trim(c.tax_regime)) = 'osn' THEN 'osno' ELSE lower(trim(c.tax_regime)) END) =
                (CASE WHEN lower(trim(op.tax_regime)) = 'osn' THEN 'osno' ELSE lower(trim(op.tax_regime)) END)
            )
            AND (CASE WHEN lower(trim(op.tax_regime)) = 'osn' THEN 'osno' ELSE lower(trim(op.tax_regime)) END) IN ('usn_income', 'usn_income_expense', 'osno', 'psn')
            AND NOT ((CASE WHEN lower(trim(op.tax_regime)) = 'osn' THEN 'osno' ELSE lower(trim(op.tax_regime)) END) = 'osno' AND op.has_vat = false)
            ON CONFLICT (company_id, valid_from) DO NOTHING
            """
        )
    )

    # 6. Insert accounting.tax_period for backfilled USN/PSN companies (annual: 2026-01-01 to 2026-12-31)
    op.execute(
        sa.text(
            """
            INSERT INTO accounting.tax_period (id, company_id, period_type, date_from, date_to, status, created_at)
            SELECT 
                gen_random_uuid(),
                c.id,
                'year'::accounting.tax_period_type,
                '2026-01-01'::date,
                '2026-12-31'::date,
                'open'::accounting.period_status,
                now()
            FROM public.companies c
            JOIN compliance.company_organization_mapping m ON m.company_id = c.id AND m.status = 'active'
            JOIN compliance.organization_profiles op ON op.organization_id = m.organization_id
            WHERE EXISTS (
                SELECT 1 FROM accounting.tax_regime tr
                WHERE tr.company_id = c.id AND tr.is_active = true AND tr.valid_from = '2026-01-01'
                AND tr.regime_type IN ('usn_income', 'usn_income_expense', 'psn')
            )
            AND NOT EXISTS (
                SELECT 1 FROM accounting.tax_period tp
                WHERE tp.company_id = c.id AND tp.period_type = 'year' AND tp.date_from = '2026-01-01'
            )
            ON CONFLICT (company_id, period_type, date_from) DO NOTHING
            """
        )
    )

    # 7. Insert accounting.tax_period for backfilled OSNO companies (quarter: 2026-10-01 to 2026-12-31 for Q4)
    op.execute(
        sa.text(
            """
            INSERT INTO accounting.tax_period (id, company_id, period_type, date_from, date_to, status, created_at)
            SELECT 
                gen_random_uuid(),
                c.id,
                'quarter'::accounting.tax_period_type,
                '2026-10-01'::date,
                '2026-12-31'::date,
                'open'::accounting.period_status,
                now()
            FROM public.companies c
            JOIN compliance.company_organization_mapping m ON m.company_id = c.id AND m.status = 'active'
            JOIN compliance.organization_profiles op ON op.organization_id = m.organization_id
            WHERE EXISTS (
                SELECT 1 FROM accounting.tax_regime tr
                WHERE tr.company_id = c.id AND tr.is_active = true AND tr.valid_from = '2026-01-01'
                AND tr.regime_type = 'osno'
            )
            AND NOT EXISTS (
                SELECT 1 FROM accounting.tax_period tp
                WHERE tp.company_id = c.id AND tp.period_type = 'quarter' AND tp.date_from = '2026-10-01'
            )
            ON CONFLICT (company_id, period_type, date_from) DO NOTHING
            """
        )
    )

    # 8. Record BACKFILLED in audit
    op.execute(
        sa.text(
            """
            INSERT INTO accounting.migration_068_onboarding_audit (company_id, action, reason)
            SELECT 
                c.id, 
                'BACKFILLED', 
                'Successfully backfilled regime ' || tr.regime_type::text || ' and 2026 fiscal period'
            FROM public.companies c
            JOIN accounting.tax_regime tr ON tr.company_id = c.id AND tr.valid_from = '2026-01-01' AND tr.is_active = true
            JOIN compliance.company_organization_mapping m ON m.company_id = c.id AND m.status = 'active'
            WHERE NOT EXISTS (
                SELECT 1 FROM accounting.migration_068_onboarding_audit a
                WHERE a.company_id = c.id
            )
            """
        )
    )


def downgrade() -> None:
    # Delete only records inserted by this migration (anchored by BACKFILLED in audit)
    op.execute(
        sa.text(
            """
            DELETE FROM accounting.tax_period
            WHERE company_id IN (
                SELECT company_id FROM accounting.migration_068_onboarding_audit WHERE action = 'BACKFILLED'
            )
            AND date_from >= '2026-01-01' AND date_to <= '2026-12-31'
            """
        )
    )
    op.execute(
        sa.text(
            """
            DELETE FROM accounting.tax_regime
            WHERE company_id IN (
                SELECT company_id FROM accounting.migration_068_onboarding_audit WHERE action = 'BACKFILLED'
            )
            AND valid_from = '2026-01-01'
            """
        )
    )
    op.execute(
        sa.text("DROP TABLE IF EXISTS accounting.migration_068_onboarding_audit")
    )
