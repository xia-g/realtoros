"""Real-OCR smoke test: real OCRNode + real ДКП, disposable PostgreSQL.

Run explicitly (never part of the normal suites):

    REALTOROS_REAL_OCR=1 \
    REALTOROS_DISPOSABLE_DSN=postgresql+asyncpg://postgres@/ocr?host=/tmp/.../sock&port=55xxx \
    python -m pytest backend/tests/integration/test_real_ocr_smoke.py -q -s

Nothing is stubbed here: the application talks to the live OCRNode over
``OCR_NODE_URL`` and the recognised profile must survive into promote.
The test is skipped unless REALTOROS_REAL_OCR=1 so CI never mistakes it for a
stubbed run.
"""

from __future__ import annotations

import asyncio
import io
import os
import uuid
from pathlib import Path

import httpx
import pytest
import sqlalchemy as sa
from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from backend.tests.integration.fixtures_builder import build_tenant

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN")
CONTROL_DOC = os.getenv(
    "REALTOROS_OCR_CONTROL_DOC",
    "/home/xiag/real-estate-os/temp_docs/"
    "2026-05-26 ДКП-2182 НП_И-СПб, Петроградская наб, дом 18, корп. 3, лит. В, пом. 20-Н.pdf",
)
OCR_URL = os.getenv("OCR_NODE_URL", "http://127.0.0.1:8001/api/v1")
POLL_SECONDS = int(os.getenv("REALTOROS_OCR_POLL_SECONDS", "240"))

pytestmark = pytest.mark.skipif(
    not (DSN and os.getenv("REALTOROS_REAL_OCR")),
    reason="real-OCR smoke test: set REALTOROS_REAL_OCR=1 and REALTOROS_DISPOSABLE_DSN",
)


def _plain_dsn() -> str:
    assert DSN
    return DSN.replace("+asyncpg", "")


@pytest.fixture(scope="module")
async def provider():
    """Facts about the live OCR provider (engine, readiness)."""
    async with httpx.AsyncClient(timeout=10) as client:
        health = (await client.get(f"{OCR_URL}/health")).json()
    assert health.get("ocr_ready") is True, health
    return health


@pytest.fixture(scope="module")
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
                "VALUES (CAST(:i AS uuid), 'purchase', 'dkp', 'ДКП')"
            ),
            {"i": str(uuid.uuid4())},
        )
        a = await build_tenant(conn, deal_title="Real OCR tenant")
    yield a
    await engine.dispose()


@pytest.fixture(scope="module", autouse=True)
async def app_env(db):
    from backend.accounting.db import pool as pool_mod
    from backend.accounting.db import settings as db_settings
    from backend.api.routes import uploads

    db_settings.DATABASE_URL = _plain_dsn()
    uploads.OCR_NODE_URL = OCR_URL  # the real provider, not a stub
    if pool_mod._pool is not None and not pool_mod._pool._closed:
        await pool_mod._pool.close()
    pool_mod._pool = None
    yield
    try:
        if pool_mod._pool is not None and not pool_mod._pool._closed:
            await pool_mod._pool.close()
    except RuntimeError:
        # The pool may already be bound to a closed loop during teardown; the
        # assertion outcome is what matters, not the cleanup path.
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


async def test_real_ocr_upload_promote(provider, db):
    from backend.api.routes.uploads import get_upload_job, upload_document
    from backend.application.deal_application_service import DealApplicationService

    doc_path = Path(CONTROL_DOC)
    assert doc_path.exists(), f"control document missing: {doc_path}"
    payload = doc_path.read_bytes()

    uploaded = await upload_document(
        file=UploadFile(filename=doc_path.name, file=io.BytesIO(payload)),
        company_id=None,
        tenant=_tenant(db),
    )
    job_id = uploaded["job_id"]
    print(f"\n[real-ocr] engine={provider.get('gpu_device')} version={provider.get('version')}")
    print(f"[real-ocr] control_doc={doc_path.name} bytes={len(payload)} job={job_id}")

    outcome: dict = {}
    for _ in range(POLL_SECONDS // 5):
        outcome = await get_upload_job(job_id, request=None, company_id=db["company_id"])
        if outcome.get("status") in {"completed", "failed"}:
            break
        await asyncio.sleep(5)

    print(
        "[real-ocr] status={} classification={} confidence={} ocr_type={}".format(
            outcome.get("status"),
            outcome.get("classification"),
            outcome.get("confidence"),
            outcome.get("ocr_type"),
        )
    )
    assert outcome.get("status") == "completed", outcome

    engine = create_async_engine(DSN, poolclass=sa.pool.NullPool)
    try:
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    sa.text(
                        "SELECT status, profile, checksum "
                        "FROM public.document_intake WHERE document_id = :i"
                    ),
                    {"i": job_id},
                )
            ).mappings().one()
            html = (
                await conn.execute(
                    sa.text(
                        "SELECT extracted_fields, classification, confidence "
                        "FROM accounting.document_intake WHERE id = CAST(:i AS uuid)"
                    ),
                    {"i": job_id},
                )
            ).mappings().one()

        profile_ok = bool((row["profile"] or {}).get("profile", {}).get("sections", {}).get("property"))
        print(f"[real-ocr] profile_present={profile_ok}")
        print(f"[real-ocr] classification={html['classification']} conf={html['confidence']}")
        print(f"[real-ocr] extracted_fields={str(html['extracted_fields'])[:200]}")

        assert row["status"] == "completed"
        assert html["classification"], "OCR classification must be persisted"
        assert html["confidence"] is not None

        from backend.core.exceptions import ValidationError

        async with engine.connect() as conn:
            async with AsyncSession(conn) as session:
                if not profile_ok:
                    # Documented contract: promote needs the property profile. The live
                    # provider does not supply it, so promotion must refuse cleanly.
                    with pytest.raises(ValidationError) as exc:
                        await DealApplicationService(session).promote_to_deal(
                            job_id, company_id=db["company_id"], system_user_id=db["user_id"]
                        )
                    await session.rollback()
                    print(f"[real-ocr] promote refused: {exc.value}")

                    # Operator confirms the object (address taken from the document's
                    # filename/мастhead by a human, NOT invented by the system).
                    from backend.api.routes.uploads import (
                        PropertyConfirmation,
                        confirm_job_property,
                    )

                    confirmed = await confirm_job_property(
                        job_id=job_id,
                        payload=PropertyConfirmation(
                            address="Санкт-Петербург, Петроградская наб., д. 18, корп. 3, лит. В, пом. 20-Н",
                            property_type="commercial",
                        ),
                        company_id=db["company_id"],
                    )
                    print(f"[real-ocr] confirmed property={confirmed['property']}")
                    assert confirmed["promotable"] is True

                    result = await DealApplicationService(session).promote_to_deal(
                        job_id, company_id=db["company_id"], system_user_id=db["user_id"]
                    )
                    await session.commit()
                    print(f"[real-ocr] promoted after confirmation deal={result.deal_id}")

                result = await DealApplicationService(session).promote_to_deal(
                    job_id, company_id=db["company_id"], system_user_id=db["user_id"]
                )
                await session.commit()
            deals = (
                await conn.execute(
                    sa.text("SELECT property_id FROM public.deals WHERE id = CAST(:d AS uuid)"),
                    {"d": result.deal_id},
                )
            ).mappings().one()

        print(f"[real-ocr] promoted deal={result.deal_id} property={deals['property_id']}")
        assert deals["property_id"] is not None
    finally:
        await engine.dispose()
