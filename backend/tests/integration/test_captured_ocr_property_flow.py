"""Real-OCR output → property confirmation → deal (disposable PostgreSQL).

The OCR payload here has the shape a live OCRNode 1.1.0 run (Tesseract, CPU)
returns for a ДКП, but the document itself is synthetic — no real personal data:
`data/ocr_dkp_synthetic.json`. That keeps the
regression deterministic while staying faithful to what the provider really
returns — notably `entities.addresses == []` and `overall_confidence == 0.59`,
i.e. no object identity.

Contract under test:

1. recognition completes and persists classification/confidence;
2. no address ⇒ promote refuses `PROPERTY_UNRESOLVED` and writes nothing;
3. the operator confirms the object (`POST /upload/job/{id}/property`);
4. promote then creates the deal with a real `property_id`;
5. repeat promote is idempotent, cross-tenant access is refused without mutation.
"""

from __future__ import annotations

import io
import json
import os
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from backend.tests.integration.fixtures_builder import build_tenant
from backend.tests.integration.ocr_stub import StubOCRServer

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN")
CAPTURED = Path(__file__).parent / "data" / "ocr_dkp_synthetic.json"
pytestmark = pytest.mark.skipif(not DSN, reason="REALTOROS_DISPOSABLE_DSN not set")


def _plain_dsn() -> str:
    assert DSN
    return DSN.replace("+asyncpg", "")


def _engine():
    return create_async_engine(DSN, poolclass=sa.pool.NullPool)


@pytest.fixture
async def db():
    engine = _engine()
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
                "VALUES (CAST(:i AS uuid), 'purchase', 'dkp', 'ДКП')"
            ),
            {"i": str(uuid.uuid4())},
        )
        a = await build_tenant(conn, deal_title="Captured OCR A")
        b = await build_tenant(conn, deal_title="Captured OCR B")
    yield {"a": a, "b": b}
    await engine.dispose()


@pytest.fixture
def stub():
    server = StubOCRServer.from_captured(CAPTURED).start()
    yield server
    server.stop()


@pytest.fixture
async def app_env(stub, monkeypatch):
    from backend.accounting.db import pool as pool_mod
    from backend.accounting.db import settings as db_settings
    from backend.api.routes import uploads

    monkeypatch.setattr(uploads, "OCR_NODE_URL", stub.base_url)
    monkeypatch.setattr(db_settings, "DATABASE_URL", _plain_dsn())
    if pool_mod._pool is not None and not pool_mod._pool._closed:
        await pool_mod._pool.close()
    pool_mod._pool = None
    yield
    try:
        if pool_mod._pool is not None and not pool_mod._pool._closed:
            await pool_mod._pool.close()
    except RuntimeError:
        pass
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


async def _upload(record: dict) -> str:
    from backend.api.routes.uploads import upload_document

    file = UploadFile(filename="dkp.pdf", file=io.BytesIO(b"%PDF-1.7 real dkp"))
    result = await upload_document(file=file, company_id=None, tenant=_tenant(record))
    return result["job_id"]


async def _poll(job: str, company: str):
    from backend.api.routes.uploads import get_upload_job

    return await get_upload_job(job, request=None, company_id=company)


async def _confirm(job: str, company: str, **payload):
    from backend.api.routes.uploads import PropertyConfirmation, confirm_job_property

    return await confirm_job_property(
        job_id=job, payload=PropertyConfirmation(**payload), company_id=company
    )


async def _promote(job: str, record: dict):
    from backend.application.deal_application_service import DealApplicationService

    engine = _engine()
    try:
        async with engine.connect() as conn:
            async with AsyncSession(conn) as session:
                result = await DealApplicationService(session).promote_to_deal(
                    job, company_id=record["company_id"], system_user_id=record["user_id"]
                )
                await session.commit()
                return result
    finally:
        await engine.dispose()


async def _counts(job: str) -> dict:
    engine = _engine()
    try:
        async with engine.connect() as conn:
            return {
                "deals": (await conn.execute(sa.text("SELECT count(*) FROM public.deals"))).scalar(),
                "properties": (
                    await conn.execute(sa.text("SELECT count(*) FROM public.properties"))
                ).scalar(),
                "profile": (
                    await conn.execute(
                        sa.text("SELECT profile FROM public.document_intake WHERE document_id = :i"),
                        {"i": job},
                    )
                ).scalar(),
            }
    finally:
        await engine.dispose()


class TestCapturedRealOcrFlow:
    async def test_no_address_blocks_promotion(self, db, app_env, stub):
        from backend.core.exceptions import ValidationError

        job = await _upload(db["a"])
        outcome = await _poll(job, db["a"]["company_id"])
        assert outcome["status"] in {"completed", "need_review"}

        before = await _counts(job)
        with pytest.raises(ValidationError) as exc:
            await _promote(job, db["a"])
        assert "PROPERTY_UNRESOLVED" in str(exc.value)

        after = await _counts(job)
        assert after["deals"] == before["deals"], "refusal must not create a deal"
        assert after["properties"] == before["properties"], "refusal must not create a property"

    async def test_confirmation_enables_promotion(self, db, app_env, stub):
        job = await _upload(db["a"])
        await _poll(job, db["a"]["company_id"])

        confirmed = await _confirm(
            job,
            db["a"]["company_id"],
            address="Санкт-Петербург, Петроградская наб., д. 18, корп. 3, лит. В, пом. 20-Н",
            property_type="commercial",
        )
        assert confirmed["promotable"] is True

        result = await _promote(job, db["a"])
        counts = await _counts(job)
        assert counts["deals"] == 3, "two fixture deals + the promoted one"
        assert counts["properties"] == 3

        engine = _engine()
        try:
            async with engine.connect() as conn:
                row = (
                    await conn.execute(
                        sa.text(
                            "SELECT property_id, organization_id FROM public.deals "
                            "WHERE id = CAST(:d AS uuid)"
                        ),
                        {"d": result.deal_id},
                    )
                ).mappings().one()
                prop = (
                    await conn.execute(
                        sa.text("SELECT address FROM public.properties WHERE id = :p"),
                        {"p": str(row["property_id"])},
                    )
                ).scalar()
        finally:
            await engine.dispose()

        assert row["property_id"] is not None
        assert str(row["organization_id"]) == db["a"]["company_id"]
        assert "Петроградская" in prop

    async def test_confirmation_is_idempotent_and_keeps_cadastral(self, db, app_env, stub):
        job = await _upload(db["a"])
        await _poll(job, db["a"]["company_id"])

        first = await _confirm(job, db["a"]["company_id"], address="Ленинградская обл., г. Пушкин")
        second = await _confirm(
            job,
            db["a"]["company_id"],
            address="Ленинградская обл., г. Пушкин",
            cadastral_number="78:31:0001234:5678",
        )
        assert second["property"]["address"] == first["property"]["address"]
        assert second["property"]["cadastral_number"] == "78:31:0001234:5678"

    async def test_empty_or_invalid_address_is_refused(self, db, app_env, stub):
        job = await _upload(db["a"])
        await _poll(job, db["a"]["company_id"])

        with pytest.raises(HTTPException) as empty:
            await _confirm(job, db["a"]["company_id"], address="   ")
        assert empty.value.status_code == 422

        with pytest.raises(HTTPException) as short:
            await _confirm(job, db["a"]["company_id"], address="дом")
        assert short.value.status_code == 422

        counts = await _counts(job)
        assert counts["profile"] in (None, {}) or "property" not in json.dumps(counts["profile"])

    async def test_cross_tenant_confirmation_and_promotion_are_refused(self, db, app_env, stub):
        from backend.core.exceptions import NotFoundError

        job = await _upload(db["a"])
        await _poll(job, db["a"]["company_id"])

        with pytest.raises(HTTPException) as foreign:
            await _confirm(job, db["b"]["company_id"], address="Чужой адрес, д. 1")
        assert foreign.value.status_code == 404

        before = await _counts(job)
        with pytest.raises(NotFoundError):
            await _promote(job, db["b"])
        after = await _counts(job)
        assert after["deals"] == before["deals"]
        assert after["properties"] == before["properties"]

    async def test_repeat_promote_returns_same_deal(self, db, app_env, stub):
        job = await _upload(db["a"])
        await _poll(job, db["a"]["company_id"])
        await _confirm(job, db["a"]["company_id"], address="Санкт-Петербург, Невский пр., д. 1")

        first = await _promote(job, db["a"])
        second = await _promote(job, db["a"])
        counts = await _counts(job)

        assert second.deal_id == first.deal_id
        assert second.status == "existing"
        assert counts["deals"] == 3
