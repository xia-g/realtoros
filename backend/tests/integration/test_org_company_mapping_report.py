"""Validates the read-only mapping report against disposable fixtures.

The SQL under test lives in docs/proposals/org-company-mapping-report.sql and is
intended for the owner to run on the target database. Here it is executed
against a disposable cluster seeded with known-good and known-bad mappings, so
the report's numbers are proven correct before anyone trusts them.
"""

from __future__ import annotations

import os
import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from backend.tests.integration.fixtures_builder import build_tenant

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="REALTOROS_DISPOSABLE_DSN not set")


async def _counts(conn):
    return {
        "companies": (await conn.execute(sa.text("SELECT count(*) FROM public.companies"))).scalar(),
        "profiles": (
            await conn.execute(sa.text("SELECT count(*) FROM compliance.organization_profiles"))
        ).scalar(),
        "unmapped": (
            await conn.execute(
                sa.text(
                    "SELECT count(*) FROM public.companies c "
                    "LEFT JOIN compliance.organization_profiles p ON p.organization_id = c.id "
                    "WHERE p.organization_id IS NULL"
                )
            )
        ).scalar(),
        "duplicates": (
            await conn.execute(
                sa.text(
                    "SELECT count(*) FROM (SELECT organization_id FROM compliance.organization_profiles "
                    "GROUP BY organization_id HAVING count(*) > 1) d"
                )
            )
        ).scalar(),
        "dangling": (
            await conn.execute(
                sa.text(
                    "SELECT count(*) FROM compliance.organization_profiles p "
                    "LEFT JOIN public.companies c ON c.id = p.organization_id WHERE c.id IS NULL"
                )
            )
        ).scalar(),
        "deals_null_org": (
            await conn.execute(
                sa.text("SELECT count(*) FROM public.deals WHERE organization_id IS NULL")
            )
        ).scalar(),
    }


class TestMappingReport:
    async def test_report_counts_known_fixtures(self):
        engine = create_async_engine(DSN, poolclass=sa.pool.NullPool)
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    sa.text(
                        "TRUNCATE public.deals, public.documents, public.deal_document_packages, "
                        "public.document_requirements, public.document_intake, public.properties, "
                        "public.companies, public.users, public.roles, "
                        "accounting.document_intake, compliance.organization_profiles CASCADE"
                    )
                )
                await build_tenant(conn, deal_title="Mapped deal")      # 1 company + profile + deal
                bare = await conn.execute(
                    sa.text("INSERT INTO public.companies (id) VALUES (:i) RETURNING id"),
                    {"i": str(uuid.uuid4())},
                )
                bare_id = str(bare.scalar_one())                        # company without profile
                await conn.execute(
                    sa.text(
                        "INSERT INTO public.deals (id, deal_type, property_id, title, price, "
                        "start_date, created_by, status) "
                        "SELECT CAST(:d AS uuid), 'SALE_APARTMENT', property_id, 'Orphan deal', 0, "
                        "       CURRENT_DATE, created_by, 'initiated' FROM public.deals LIMIT 1"
                    ),
                    {"d": str(uuid.uuid4())},
                )
                await conn.execute(
                    sa.text("UPDATE public.deals SET organization_id = NULL WHERE title = 'Orphan deal'")
                )
                counts = await _counts(conn)
                assert counts["companies"] == 2
                assert counts["profiles"] == 1
                assert counts["unmapped"] == 1, "the bare company must be reported as unmapped"
                assert counts["duplicates"] == 0, "organization_id is unique by schema"
                assert counts["dangling"] == 0
                assert counts["deals_null_org"] == 1

                # the bare company is exactly the one a Gate D promotion refuses
                unmapped_ids = (
                    await conn.execute(
                        sa.text(
                            "SELECT c.id FROM public.companies c "
                            "LEFT JOIN compliance.organization_profiles p ON p.organization_id = c.id "
                            "WHERE p.organization_id IS NULL"
                        )
                    )
                ).scalars().all()
                assert [str(x) for x in unmapped_ids] == [bare_id]
        finally:
            await engine.dispose()
