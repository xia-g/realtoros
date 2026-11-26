"""Upload → OCR → intake lifecycle on disposable PostgreSQL.

Real components: FastAPI route functions (`upload_document`, `get_upload_job`),
the accounting pool, the intake UPDATE transition, the Domain Pipeline and the
semantic/role classifiers that run inside the poll handler.

Stub component: OCRNode. `ocr_stub.StubOCRServer` answers over real HTTP on the
application's normal `OCR_NODE_URL` seam. It emulates the provider API only —
the real PaddleOCR engine is NOT exercised.

Requires REALTOROS_DISPOSABLE_DSN (unix-socket disposable cluster) with the
schema produced by `alembic upgrade head`.
"""

from __future__ import annotations

import io
import os
import uuid

import pytest
import sqlalchemy as sa
from fastapi import UploadFile
from sqlalchemy.ext.asyncio import create_async_engine

from backend.tests.integration.fixtures_builder import build_tenant
from backend.tests.integration.ocr_stub import StubOCRServer

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="REALTOROS_DISPOSABLE_DSN not set")


def _plain_dsn() -> str:
    assert DSN
    return DSN.replace("+asyncpg", "")


@pytest.fixture
async def db():
    engine = create_async_engine(DSN, poolclass=sa.pool.NullPool)
    async with engine.begin() as conn:
        await conn.execute(
            sa.text(
                "TRUNCATE accounting.document_intake, public.deals, public.documents, "
                "public.deal_document_packages, public.document_requirements, "
                "public.document_intake, public.properties, public.companies, "
                "public.users, public.roles, compliance.organization_profiles CASCADE"
            )
        )
        await conn.execute(
            sa.text(
                "INSERT INTO public.document_requirements (id, deal_type, document_type, label) "
                "VALUES (CAST(:i AS uuid), 'purchase', 'dkp', 'Договор купли-продажи')"
            ),
            {"i": str(uuid.uuid4())},
        )
        a = await build_tenant(conn, deal_title="Deal OCR")
        b = await build_tenant(conn, deal_title="Deal OCR B")
    yield {"a": a, "b": b}
    await engine.dispose()


@pytest.fixture
def stub():
    server = StubOCRServer().start()
    yield server
    server.stop()


@pytest.fixture
async def app_env(stub, monkeypatch):
    """Wire the application to the stub OCRNode and the disposable database.

    The accounting pool is a process-wide singleton bound to one event loop, so
    it must be dropped between tests (pytest-asyncio gives each test its own).
    """
    from backend.accounting.db import pool as pool_mod
    from backend.accounting.db import settings as db_settings
    from backend.api.routes import uploads

    monkeypatch.setattr(uploads, "OCR_NODE_URL", stub.base_url)
    monkeypatch.setattr(db_settings, "DATABASE_URL", _plain_dsn())

    if pool_mod._pool is not None and not pool_mod._pool._closed:
        await pool_mod._pool.close()
    pool_mod._pool = None
    yield
    if pool_mod._pool is not None and not pool_mod._pool._closed:
        await pool_mod._pool.close()
    pool_mod._pool = None


def _tenant(record: dict):
    from backend.api.tenant_accounting import AccountingTenant

    return AccountingTenant(
        user_id=record["user_id"],
        organization_id=uuid.UUID(record["company_id"]),
        company_id=record["company_id"],
        role_code="admin",
        membership_id=uuid.uuid4(),
    )


async def _upload(record: dict, name: str = "contract.pdf") -> dict:
    from backend.api.routes.uploads import upload_document

    file = UploadFile(filename=name, file=io.BytesIO(b"%PDF-1.7 contract"))
    return await upload_document(file=file, company_id=None, tenant=_tenant(record))


async def _row(record: dict, job_id: str) -> dict | None:
    engine = create_async_engine(DSN, poolclass=sa.pool.NullPool)
    try:
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    sa.text(
                        "SELECT id, company_id, status, classification, confidence, "
                        "       file_hash, file_name, final_type "
                        "FROM accounting.document_intake WHERE id = :i"
                    ),
                    {"i": job_id},
                )
            ).mappings().first()
            return dict(row) if row else None
    finally:
        await engine.dispose()


class TestUploadLifecycle:
    async def test_upload_creates_pending_row_for_tenant(self, db, app_env, stub):
        stub.completed()
        result = await _upload(db["a"])

        assert result["status"] == "pending"
        row = await _row(db["a"], result["job_id"])
        assert row is not None
        assert str(row["company_id"]) == db["a"]["company_id"], "tenant must be the server-side one"
        assert row["status"] == "pending"
        assert row["file_name"] == "contract.pdf"

    async def test_poll_completes_document_via_stub_ocr(self, db, app_env, stub):
        from backend.api.routes.uploads import get_upload_job

        stub.completed()
        uploaded = await _upload(db["a"])
        outcome = await get_upload_job(uploaded["job_id"], request=None, company_id=db["a"]["company_id"])

        assert outcome["status"] == "completed"
        row = await _row(db["a"], uploaded["job_id"])
        assert row["status"] == "completed"
        assert row["classification"] and row["classification"] != "unknown"
        assert row["file_name"] == "contract.pdf", "polling must not rewrite identity fields"
        assert row["file_hash"], "upload-time checksum must survive polling"

    async def test_ocr_failure_never_marks_document_completed(self, db, app_env, stub):
        from backend.api.routes.uploads import get_upload_job

        stub.completed()
        uploaded = await _upload(db["a"])
        stub.failed("engine crashed")  # provider failure after upload
        outcome = await get_upload_job(uploaded["job_id"], request=None, company_id=db["a"]["company_id"])

        assert outcome["status"] == "failed"
        row = await _row(db["a"], uploaded["job_id"])
        assert row["status"] == "pending", "a failed OCR must not leave a promotable status"

    async def test_cross_tenant_poll_is_denied(self, db, app_env, stub):
        from fastapi import HTTPException

        from backend.api.routes.uploads import get_upload_job

        stub.completed()
        uploaded = await _upload(db["a"])
        with pytest.raises(HTTPException) as exc:
            await get_upload_job(uploaded["job_id"], request=None, company_id=db["b"]["company_id"])
        assert exc.value.status_code == 404

    async def test_poll_links_public_intake_with_profile(self, db, app_env, stub):
        from backend.api.routes.uploads import get_upload_job

        stub.completed()
        uploaded = await _upload(db["a"])
        await get_upload_job(uploaded["job_id"], request=None, company_id=db["a"]["company_id"])

        engine = create_async_engine(DSN, poolclass=sa.pool.NullPool)
        try:
            async with engine.connect() as conn:
                row = (
                    await conn.execute(
                        sa.text(
                            "SELECT document_id, organization_id, status, profile, checksum "
                            "FROM public.document_intake WHERE document_id = :i"
                        ),
                        {"i": uploaded["job_id"]},
                    )
                ).mappings().first()
        finally:
            await engine.dispose()

        assert row is not None, "OCR completion must create the public lifecycle record"
        assert str(row["organization_id"]) == db["a"]["company_id"]
        assert row["status"] == "completed"
        assert (row["profile"] or {}).get("profile", {}).get("sections", {}).get("property")

    async def test_promote_succeeds_after_ocr(self, db, app_env, stub):
        from backend.api.routes.uploads import get_upload_job
        from backend.application.deal_application_service import DealApplicationService
        from sqlalchemy.ext.asyncio import AsyncSession

        stub.completed()
        uploaded = await _upload(db["a"])
        await get_upload_job(uploaded["job_id"], request=None, company_id=db["a"]["company_id"])

        engine = create_async_engine(DSN, poolclass=sa.pool.NullPool)
        try:
            async with engine.connect() as conn:
                async with AsyncSession(conn) as session:
                    result = await DealApplicationService(session).promote_to_deal(
                        uploaded["job_id"],
                        company_id=db["a"]["company_id"],
                        system_user_id=db["a"]["user_id"],
                    )
                    await session.commit()

                row = (
                    await conn.execute(
                        sa.text(
                            "SELECT property_id, organization_id FROM public.deals "
                            "WHERE id = CAST(:d AS uuid)"
                        ),
                        {"d": result.deal_id},
                    )
                ).mappings().one()
                linked = (
                    await conn.execute(
                        sa.text(
                            "SELECT promoted_deal_id FROM public.document_intake "
                            "WHERE document_id = :i"
                        ),
                        {"i": uploaded["job_id"]},
                    )
                ).scalar()
        finally:
            await engine.dispose()

        assert row["property_id"] is not None, "promote must attach the resolved property"
        assert str(row["organization_id"]) == db["a"]["company_id"]
        assert str(linked) == result.deal_id

    async def test_repeat_promote_returns_same_deal(self, db, app_env, stub):
        from backend.api.routes.uploads import get_upload_job
        from backend.application.deal_application_service import DealApplicationService
        from sqlalchemy.ext.asyncio import AsyncSession

        stub.completed()
        uploaded = await _upload(db["a"])
        await get_upload_job(uploaded["job_id"], request=None, company_id=db["a"]["company_id"])

        engine = create_async_engine(DSN, poolclass=sa.pool.NullPool)
        try:
            async with engine.connect() as conn:
                async with AsyncSession(conn) as session:
                    first = await DealApplicationService(session).promote_to_deal(
                        uploaded["job_id"], company_id=db["a"]["company_id"],
                        system_user_id=db["a"]["user_id"],
                    )
                    await session.commit()
                deals_after_first = (
                    await conn.execute(sa.text("SELECT count(*) FROM public.deals"))
                ).scalar()

                async with AsyncSession(conn) as session:
                    second = await DealApplicationService(session).promote_to_deal(
                        uploaded["job_id"], company_id=db["a"]["company_id"],
                        system_user_id=db["a"]["user_id"],
                    )
                    await session.commit()
                deals_after_second = (
                    await conn.execute(sa.text("SELECT count(*) FROM public.deals"))
                ).scalar()
        finally:
            await engine.dispose()

        assert second.deal_id == first.deal_id
        assert second.status == "existing"
        assert deals_after_second == deals_after_first, "re-promotion must not duplicate deals"

    async def test_cross_tenant_promote_is_refused_without_mutation(self, db, app_env, stub):
        from backend.api.routes.uploads import get_upload_job
        from backend.application.deal_application_service import DealApplicationService
        from backend.core.exceptions import NotFoundError
        from sqlalchemy.ext.asyncio import AsyncSession

        stub.completed()
        uploaded = await _upload(db["a"])
        await get_upload_job(uploaded["job_id"], request=None, company_id=db["a"]["company_id"])

        engine = create_async_engine(DSN, poolclass=sa.pool.NullPool)
        try:
            async with engine.connect() as conn:
                before = (await conn.execute(sa.text("SELECT count(*) FROM public.deals"))).scalar()
                async with AsyncSession(conn) as session:
                    with pytest.raises(NotFoundError):
                        await DealApplicationService(session).promote_to_deal(
                            uploaded["job_id"], company_id=db["b"]["company_id"],
                            system_user_id=db["b"]["user_id"],
                        )
                    await session.rollback()
                after = (await conn.execute(sa.text("SELECT count(*) FROM public.deals"))).scalar()
                linked = (
                    await conn.execute(
                        sa.text("SELECT promoted_deal_id FROM public.document_intake WHERE document_id = :i"),
                        {"i": uploaded["job_id"]},
                    )
                ).scalar()
        finally:
            await engine.dispose()

        assert after == before, "cross-tenant promotion must not create deals"
        assert linked is None, "cross-tenant promotion must not link the document"

    async def test_failed_ocr_leaves_no_lifecycle_record(self, db, app_env, stub):
        from backend.api.routes.uploads import get_upload_job

        stub.completed()
        uploaded = await _upload(db["a"])
        stub.failed("engine crashed")
        await get_upload_job(uploaded["job_id"], request=None, company_id=db["a"]["company_id"])

        engine = create_async_engine(DSN, poolclass=sa.pool.NullPool)
        try:
            async with engine.connect() as conn:
                public_rows = (
                    await conn.execute(
                        sa.text("SELECT count(*) FROM public.document_intake WHERE document_id = :i"),
                        {"i": uploaded["job_id"]},
                    )
                ).scalar()
        finally:
            await engine.dispose()

        assert public_rows == 0, "a failed OCR must not create a promotable lifecycle record"
