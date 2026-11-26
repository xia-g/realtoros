"""D1 disposable-PostgreSQL integration slice.

Exercises the deal-document surface against real SQL: GET documents, attach,
cross-tenant refusal, ownership-before-mutation and promote fail-closed.
Fixtures come from ``fixtures_builder`` (companies → users → properties → deals),
so no FK or CHECK is bypassed.
"""

from __future__ import annotations

import json
import os
import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.tests.integration.fixtures_builder import build_tenant, seed

DSN = os.environ.get("REALTOROS_DISPOSABLE_DSN", "").strip()
pytestmark = pytest.mark.skipif(not DSN, reason="REALTOROS_DISPOSABLE_DSN is not set")

CHECKSUM = "c" * 64


def _guard() -> None:
    from urllib.parse import parse_qs, urlparse

    host = (parse_qs(urlparse(DSN).query).get("host") or [""])[0]
    assert host.startswith("/tmp/hermes-pg-"), f"not a temp socket: {host!r}"
    assert os.environ.get("REALTOROS_DISPOSABLE_DATA_DIR", "").startswith("/tmp/hermes-pg-")


@pytest.fixture(scope="module")
async def tenants():
    _guard()
    engine = create_async_engine(DSN, poolclass=NullPool)
    async with engine.begin() as conn:
        # The disposable DB outlives a single pytest run; start from a clean slate.
        await conn.execute(
            sa.text(
                "TRUNCATE public.deals, public.documents, public.deal_document_packages, "
                "public.document_requirements, public.document_intake, public.properties, "
                "public.companies, public.users, public.roles, "
                "accounting.document_intake, compliance.organization_profiles CASCADE"
            )
        )
        a = await build_tenant(conn, deal_title="Deal A")
        b = await build_tenant(conn, deal_title="Deal B")

        # A promoted intake document for tenant A (both sides, same checksum).
        public_doc = str(uuid.uuid4())
        await seed(
            conn,
            "document_intake",
            pk="document_id",
            document_id=public_doc,
            organization_id=a["company_id"],
            checksum=CHECKSUM,
        )
        # Identity contract: accounting.id == public.document_id for the same file.
        async def _acc(acc_id: str, *, promoted: str | None, confidence: float):
            await conn.execute(
                sa.text(
                    "INSERT INTO accounting.document_intake "
                    "(id, company_id, file_name, file_hash, classification, confidence, promoted_deal_id) "
                    "VALUES (CAST(:i AS uuid), CAST(:o AS uuid), 'contract.pdf', :c, 'contract', "
                    "        :conf, CAST(:d AS uuid))"
                ),
                {
                    "i": acc_id,
                    "o": a["company_id"],
                    "c": CHECKSUM,
                    "conf": confidence,
                    "d": promoted,
                },
            )

        await _acc(public_doc, promoted=a["deal_id"], confidence=0.95)

        # A second document: same tenant, NOT promoted — used by the promote path.
        unpromoted = str(uuid.uuid4())
        # Requirement catalog is reference data (seeded in real deployments).
        await seed(
            conn,
            "document_requirements",
            deal_type="purchase",       # DOC_TO_DEAL_TYPE["contract"]
            document_type="dkp",        # DOC_ROLE_TO_REQ["sale_contract"]
            label="Договор купли-продажи",
            is_required=True,
        )

        await seed(
            conn,
            "document_intake",
            pk="document_id",
            document_id=unpromoted,
            organization_id=a["company_id"],
            uploaded_by=a["user_id"],  # deals.created_by has an FK to users
            checksum=CHECKSUM,  # same file content, same tenant: canonical join matches
            profile=json.dumps({
                "profile": {
                    "sections": {
                        "property": {
                            "address": "г. Москва, ул. Тестовая, д. 1, кв. 5",
                            "property_type": "apartment",
                        },
                        "identification": {"contract_number": "T-1"},
                        "financial_terms": {"total_price": "1000000"},
                    }
                }
            }),
        )
        await _acc(unpromoted, promoted=None, confidence=0.95)
        a["unpromoted_doc_id"] = unpromoted
        a["public_doc_id"] = public_doc
        a["accounting_id"] = public_doc
    yield engine, a, b
    await engine.dispose()


@pytest.fixture
async def session(tenants):
    engine, _, _ = tenants
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s


class TestDealDocuments:
    async def test_same_tenant_reads_promoted_intake_document(self, session, tenants):
        from backend.application.document_application_service import DocumentApplicationService

        _, a, _ = tenants
        docs = await DocumentApplicationService(session).get_documents(
            a["deal_id"], company_id=a["company_id"], organization_id=a["company_id"]
        )
        assert docs, "promoted intake document must appear in the deal list"
        assert any(d.file_name == "contract.pdf" for d in docs)

    async def test_cross_tenant_denied(self, session, tenants):
        from backend.application.document_application_service import DocumentApplicationService
        from backend.core.exceptions import NotFoundError

        _, a, b = tenants
        with pytest.raises(NotFoundError):
            await DocumentApplicationService(session).get_documents(
                a["deal_id"], company_id=b["company_id"], organization_id=b["company_id"]
            )

    async def test_attach_unknown_document_writes_nothing(self, session, tenants):
        from backend.application.document_application_service import DocumentApplicationService
        from backend.core.exceptions import NotFoundError

        _, a, _ = tenants
        before = (await session.execute(sa.text("SELECT count(*) FROM deal_document_packages"))).scalar()

        with pytest.raises(NotFoundError):
            await DocumentApplicationService(session).attach_document(
                a["deal_id"], str(uuid.uuid4()), company_id=a["company_id"], organization_id=a["company_id"]
            )
        await session.rollback()

        after = (await session.execute(sa.text("SELECT count(*) FROM deal_document_packages"))).scalar()
        assert before == after, "refusal must not write a package row"

    async def test_attach_cross_tenant_denied_before_mutation(self, session, tenants):
        from backend.application.document_application_service import DocumentApplicationService
        from backend.core.exceptions import NotFoundError

        _, a, b = tenants
        with pytest.raises(NotFoundError):
            # tenant B attaching tenant A's promoted document to tenant A's deal
            await DocumentApplicationService(session).attach_document(
                a["deal_id"], a["public_doc_id"], company_id=b["company_id"], organization_id=b["company_id"]
            )


class TestPromote:
    async def test_mapped_tenant_promotes_and_creates_deal_with_property(self, session, tenants):
        from backend.application.deal_application_service import DealApplicationService

        _, a, _ = tenants
        before = (await session.execute(sa.text("SELECT count(*) FROM deals"))).scalar()

        result = await DealApplicationService(session).promote_to_deal(
            a["unpromoted_doc_id"], company_id=a["company_id"], system_user_id=a["user_id"]
        )
        await session.commit()

        assert result.deal_id, "promotion must return the created deal"
        after = (await session.execute(sa.text("SELECT count(*) FROM deals"))).scalar()
        assert after == before + 1

        row = (
            await session.execute(
                sa.text(
                    "SELECT property_id, organization_id, created_by FROM deals WHERE id = CAST(:d AS uuid)"
                ),
                {"d": result.deal_id},
            )
        ).mappings().one()
        assert row["property_id"] is not None, "deals.property_id is NOT NULL and must be set"
        assert str(row["organization_id"]) == a["company_id"]

        linked = (
            await session.execute(
                sa.text(
                    "SELECT promoted_deal_id FROM public.document_intake WHERE document_id = :d"
                ),
                {"d": a["unpromoted_doc_id"]},
            )
        ).scalar()
        assert str(linked) == result.deal_id, "the intake row must point at the new deal"

    async def test_second_call_is_idempotent(self, session, tenants):
        from backend.application.deal_application_service import DealApplicationService

        _, a, _ = tenants
        first = await DealApplicationService(session).promote_to_deal(
            a["unpromoted_doc_id"], company_id=a["company_id"], system_user_id=a["user_id"]
        )
        await session.commit()
        count_before = (await session.execute(sa.text("SELECT count(*) FROM deals"))).scalar()

        again = await DealApplicationService(session).promote_to_deal(
            a["unpromoted_doc_id"], company_id=a["company_id"], system_user_id=a["user_id"]
        )
        await session.commit()

        assert again.deal_id == first.deal_id
        count_after = (await session.execute(sa.text("SELECT count(*) FROM deals"))).scalar()
        assert count_after == count_before, "re-promotion must not create a second deal"

    async def test_cross_tenant_promotion_is_refused_without_mutation(self, session, tenants):
        from backend.application.deal_application_service import DealApplicationService
        from backend.core.exceptions import NotFoundError

        _, a, b = tenants
        deals_before = (await session.execute(sa.text("SELECT count(*) FROM deals"))).scalar()
        linked_before = (
            await session.execute(
                sa.text("SELECT promoted_deal_id FROM public.document_intake WHERE document_id = :d"),
                {"d": a["unpromoted_doc_id"]},
            )
        ).scalar()

        with pytest.raises(NotFoundError):
            await DealApplicationService(session).promote_to_deal(
                a["unpromoted_doc_id"], company_id=b["company_id"], system_user_id=b["user_id"]
            )
        await session.rollback()

        deals_after = (await session.execute(sa.text("SELECT count(*) FROM deals"))).scalar()
        assert deals_after == deals_before, "refusal must not create deals"
        linked = (
            await session.execute(
                sa.text("SELECT promoted_deal_id FROM public.document_intake WHERE document_id = :d"),
                {"d": a["unpromoted_doc_id"]},
            )
        ).scalar()
        assert linked == linked_before, "refusal must not re-link the document"

    async def test_unmapped_organization_fails_closed_before_writes(self, session, tenants):
        from backend.application.deal_application_service import DealApplicationService
        from backend.core.exceptions import ValidationError

        _, a, _ = tenants
        unmapped = str(uuid.uuid4())
        deals_before = (await session.execute(sa.text("SELECT count(*) FROM deals"))).scalar()

        with pytest.raises(ValidationError) as exc:
            await DealApplicationService(session).promote_to_deal(
                a["unpromoted_doc_id"], company_id=unmapped, system_user_id=a["user_id"]
            )
        assert "ACCOUNTING_TENANT_UNMAPPED" in str(exc.value)
        await session.rollback()

        deals_after = (await session.execute(sa.text("SELECT count(*) FROM deals"))).scalar()
        assert deals_after == deals_before
