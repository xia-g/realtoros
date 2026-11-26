"""Concurrency and transaction-safety for the intake → promote path.

Every test runs against disposable PostgreSQL with the real route/service code.
No schema changes are introduced: the properties under test are the existing
primary key on `public.document_intake(document_id)` and the transaction that
wraps the OCR-completion UPDATE + public upsert.
"""

from __future__ import annotations

import asyncio
import io
import os
import uuid

import pytest
import sqlalchemy as sa
from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from backend.tests.integration.fixtures_builder import build_tenant
from backend.tests.integration.ocr_stub import StubOCRServer

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN")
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
        a = await build_tenant(conn, deal_title="Concurrency A")
        b = await build_tenant(conn, deal_title="Concurrency B")
    yield {"a": a, "b": b}
    await engine.dispose()


@pytest.fixture
def stub():
    server = StubOCRServer().start()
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


async def _upload(record: dict, name: str = "contract.pdf") -> str:
    from backend.api.routes.uploads import upload_document

    file = UploadFile(filename=name, file=io.BytesIO(b"%PDF-1.7 contract"))
    result = await upload_document(file=file, company_id=None, tenant=_tenant(record))
    return result["job_id"]


async def _poll(job_id: str, company_id: str):
    from backend.api.routes.uploads import get_upload_job

    return await get_upload_job(job_id, request=None, company_id=company_id)


async def _state(job_id: str) -> dict:
    engine = _engine()
    try:
        async with engine.connect() as conn:
            acc = (
                await conn.execute(
                    sa.text(
                        "SELECT status, classification, promoted_deal_id "
                        "FROM accounting.document_intake WHERE id = :i"
                    ),
                    {"i": job_id},
                )
            ).mappings().first()
            pub = (
                await conn.execute(
                    sa.text(
                        "SELECT document_id, organization_id, status, pipeline_stage, profile, "
                        "       promoted_deal_id, checksum, original_filename "
                        "FROM public.document_intake WHERE document_id = :i"
                    ),
                    {"i": job_id},
                )
            ).mappings().first()
            deals = (await conn.execute(sa.text("SELECT count(*) FROM public.deals"))).scalar()
            return {"acc": dict(acc) if acc else None, "pub": dict(pub) if pub else None, "deals": deals}
    finally:
        await engine.dispose()


class TestConcurrentPoll:
    async def test_two_concurrent_polls_yield_one_lifecycle_record(self, db, app_env, stub):
        stub.completed()
        job = await _upload(db["a"])
        before = (await _state(job))["deals"]

        results = await asyncio.gather(
            _poll(job, db["a"]["company_id"]),
            _poll(job, db["a"]["company_id"]),
            return_exceptions=True,
        )
        assert all(not isinstance(r, Exception) for r in results), results

        state = await _state(job)
        assert state["acc"]["status"] == "completed"
        assert state["pub"] is not None
        assert state["deals"] == before, "polling must never create deals"
        assert state["pub"]["checksum"] == state["pub"]["checksum"].strip()


class TestConcurrentPromote:
    async def test_two_concurrent_promotes_create_one_deal(self, db, app_env, stub):
        from backend.application.deal_application_service import DealApplicationService

        stub.completed()
        job = await _upload(db["a"])
        await _poll(job, db["a"]["company_id"])

        async def promote():
            engine = _engine()
            try:
                async with engine.connect() as conn:
                    async with AsyncSession(conn) as session:
                        result = await DealApplicationService(session).promote_to_deal(
                            job,
                            company_id=db["a"]["company_id"],
                            system_user_id=db["a"]["user_id"],
                        )
                        await session.commit()
                        return result.deal_id
            finally:
                await engine.dispose()

        before = (await _state(job))["deals"]
        outcomes = await asyncio.gather(promote(), promote(), return_exceptions=True)
        state = await _state(job)

        ok = [o for o in outcomes if not isinstance(o, Exception)]
        assert ok, outcomes
        assert state["deals"] == before + 1, (
            f"exactly one new deal expected, got {state['deals'] - before} ({outcomes})"
        )
        assert len(set(ok)) == 1, "both callers must see the same deal"


class TestTransactionSafety:
    async def test_public_upsert_failure_rolls_back_accounting(self, db, app_env, stub):
        stub.completed()
        job = await _upload(db["a"])

        engine = _engine()
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    sa.text(
                        """
                        CREATE OR REPLACE FUNCTION public._fail_public_intake() RETURNS trigger AS $$
                        BEGIN RAISE EXCEPTION 'public upsert blocked (test)'; END;
                        $$ LANGUAGE plpgsql
                        """
                    )
                )
                await conn.execute(
                    sa.text(
                        "CREATE TRIGGER _fail_public_intake BEFORE INSERT ON public.document_intake "
                        "FOR EACH ROW EXECUTE FUNCTION public._fail_public_intake()"
                    )
                )

            result = await _poll(job, db["a"]["company_id"])
            assert result.get("status") == "error", result

            state = await _state(job)
            assert state["pub"] is None, "no public row may survive a failed transaction"
            assert state["acc"]["status"] == "pending", "accounting UPDATE must roll back"
        finally:
            async with engine.begin() as conn:
                await conn.execute(sa.text("DROP TRIGGER IF EXISTS _fail_public_intake ON public.document_intake"))
                await conn.execute(sa.text("DROP FUNCTION IF EXISTS public._fail_public_intake()"))
            await engine.dispose()

    async def test_existing_document_id_of_another_tenant_keeps_its_identity(self, db, app_env, stub):
        stub.completed()
        job = await _upload(db["a"])

        engine = _engine()
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    sa.text(
                        "INSERT INTO public.document_intake "
                        "(document_id, organization_id, uploaded_by, uploaded_at, status, pipeline_stage, "
                        " storage_uri, mime_type, page_count, size_bytes, checksum, original_filename, "
                        " metadata, profile, created_at, updated_at) "
                        "VALUES (:i, :o, 'b-user', now(), 'pending', 'uploaded', '', 'application/pdf', 0, 0, "
                        "        'b-checksum', 'b-file.pdf', '{}'::jsonb, '{}'::jsonb, now(), now())"
                    ),
                    {"i": job, "o": db["b"]["company_id"]},
                )
        finally:
            await engine.dispose()

        await _poll(job, db["a"]["company_id"])
        state = await _state(job)

        # The pre-existing row belongs to tenant B: identity and tenant are untouched.
        assert str(state["pub"]["organization_id"]) == db["b"]["company_id"]
        assert state["pub"]["original_filename"] == "b-file.pdf"
        assert state["pub"]["checksum"] == "b-checksum"
        assert state["acc"]["status"] == "completed", "tenant A's own intake still completes"

    async def test_status_pipeline_profile_and_deal_are_consistent(self, db, app_env, stub):
        from backend.application.deal_application_service import DealApplicationService

        stub.completed()
        job = await _upload(db["a"])
        await _poll(job, db["a"]["company_id"])

        engine = _engine()
        try:
            async with engine.connect() as conn:
                async with AsyncSession(conn) as session:
                    result = await DealApplicationService(session).promote_to_deal(
                        job, company_id=db["a"]["company_id"], system_user_id=db["a"]["user_id"]
                    )
                    await session.commit()
        finally:
            await engine.dispose()

        state = await _state(job)
        assert state["acc"]["status"] == "completed"
        assert state["pub"]["status"] == "completed"
        assert state["pub"]["pipeline_stage"] == "ocr_completed"
        assert state["pub"]["profile"]["profile"]["sections"]["property"]["address"]
        assert str(state["pub"]["promoted_deal_id"]) == result.deal_id
        assert str(state["acc"]["promoted_deal_id"]) == result.deal_id

    async def test_repeat_ocr_without_profile_keeps_existing_profile(self, db, app_env, stub):
        stub.completed()
        job = await _upload(db["a"])
        await _poll(job, db["a"]["company_id"])
        before = (await _state(job))["pub"]["profile"]
        assert before["profile"]["sections"]["property"]["address"]

        stub.completed(include_profile=False)  # provider returns no profile this time
        await _poll(job, db["a"]["company_id"])
        after = (await _state(job))["pub"]["profile"]

        assert after == before, "an empty profile must never erase a stored one"
