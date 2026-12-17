"""P0.6-M5 — canonical Document Upload / Promote to Deal integration tests.

Runs against a disposable PostgreSQL instance carrying the canonical
Package C bootstrap (``app.documents`` / ``app.document_versions`` with FORCE
RLS). The application queries run through a NON-superuser role so PostgreSQL
RLS is genuinely exercised, not just the application-level tenant predicates.

Coverage:
  * upload success + metadata persistence + binary/storage consistency
  * invalid file rejection (empty, oversize, extension, MIME mismatch, content)
  * tenant-scoped retrieval and cross-tenant denial (application + RLS)
  * RLS write isolation (cannot insert another tenant's document row)
  * promotion success, idempotency, foreign/unknown deal, archived refusal
  * audit record + outbox event emission
  * HTTP contract: 201 upload, 200 list/detail, 403 unauthenticated,
    404 cross-tenant, 409 already-linked
"""

from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.api.dependencies import TenantContext, get_active_tenant_context, get_current_user_or_403, get_session
from backend.api.routes.documents import get_document_service, router as documents_router
from backend.application.document_service import DocumentService
from backend.config import settings as app_settings
from backend.core.error_handlers import register_error_handlers
from backend.core.exceptions import ConflictError, NotFoundError, ValidationError
from backend.platform.database.tenant_binding import ActorContext, bind_sqlalchemy_session

DSN = os.environ.get("REALTOROS_DISPOSABLE_DSN", "").strip()
pytestmark = pytest.mark.skipif(
    not DSN, reason="REALTOROS_DISPOSABLE_DSN is not set (disposable PostgreSQL required)"
)

APP_ROLE = "m5_rls_user"
PDF = b"%PDF-1.7\n% test document\n" + b"x" * 64


def _guard() -> None:
    host = (parse_qs(urlparse(DSN).query).get("host") or [""])[0]
    assert host.startswith("/tmp/hermes-pg-"), f"not a temp socket: {host!r}"
    assert os.environ.get("REALTOROS_DISPOSABLE_DATA_DIR", "").startswith("/tmp/hermes-pg-")


def _dsn_as(user: str) -> str:
    """Return the disposable DSN with a different login role."""
    return DSN.replace("://postgres", f"://{user}", 1)


@pytest.fixture(scope="module")
def storage_root(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("m5-storage")
    return root


@pytest.fixture(scope="module")
def app_settings_obj(storage_root: Path):
    return app_settings.model_copy(update={"DOCUMENT_STORAGE_ROOT": str(storage_root)})


@pytest.fixture(scope="module")
async def admin_engine():
    _guard()
    engine = create_async_engine(DSN, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="module")
async def app_engine():
    engine = create_async_engine(_dsn_as(APP_ROLE), poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="module")
async def tenants(admin_engine):
    async with admin_engine.begin() as conn:
        await conn.execute(
            sa.text(
                "TRUNCATE app.documents, app.document_versions, app.deals, "
                "app.properties, app.clients, public.users, public.tenants, "
                "outbox.outbox_events, outbox.aggregate_sequences, "
                "audit.audit_records CASCADE"
            )
        )
        await conn.execute(
            sa.text(
                f"""
                DO $$
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                        CREATE ROLE {APP_ROLE} LOGIN NOSUPERUSER NOBYPASSRLS;
                    END IF;
                END $$;
                """
            )
        )
        for schema in ("app", "public", "outbox", "audit"):
            await conn.execute(sa.text(f"GRANT USAGE ON SCHEMA {schema} TO {APP_ROLE}"))
            await conn.execute(
                sa.text(
                    f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {schema} TO {APP_ROLE}"
                )
            )
            await conn.execute(
                sa.text(
                    f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {schema} TO {APP_ROLE}"
                )
            )

        async def build(label: str):
            tenant_id = str(uuid.uuid4())
            user_id = str(uuid.uuid4())
            # app.deals/app.properties carry audit triggers that require an
            # actor context (app.current_user_id / current_actor_type).
            await conn.execute(
                sa.text(
                    "SELECT app.bind_session(CAST(:t AS uuid), CAST(:u AS uuid), "
                    "'USER', NULL)"
                ),
                {"t": tenant_id, "u": user_id},
            )
            await conn.execute(
                sa.text(
                    "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
                    "VALUES (CAST(:t AS uuid), :n, 'AGENCY', 'ACTIVE')"
                ),
                {"t": tenant_id, "n": f"Tenant {label}"},
            )
            await conn.execute(
                sa.text(
                    "INSERT INTO public.users (user_id, email, first_name, last_name) "
                    "VALUES (CAST(:u AS uuid), :e, :f, :l)"
                ),
                {
                    "u": user_id,
                    "e": f"m5-{label}-{uuid.uuid4().hex[:8]}@example.test",
                    "f": label,
                    "l": "Tester",
                },
            )
            property_id = str(uuid.uuid4())
            await conn.execute(
                sa.text(
                    "INSERT INTO app.properties "
                    "(property_id, tenant_id, property_type, address_raw, "
                    " address_parsed, total_area) "
                    "VALUES (CAST(:p AS uuid), CAST(:t AS uuid), 'APARTMENT', :a, "
                    "'{}'::jsonb, 55.5)"
                ),
                {"p": property_id, "t": tenant_id, "a": f"Test address {label}"},
            )
            deal_id = str(uuid.uuid4())
            await conn.execute(
                sa.text(
                    "INSERT INTO app.deals "
                    "(deal_id, tenant_id, deal_number, property_id, lead_agent_id, transaction_price) "
                    "VALUES (CAST(:d AS uuid), CAST(:t AS uuid), :num, CAST(:p AS uuid), "
                    "        CAST(:u AS uuid), 5000000.00)"
                ),
                {
                    "d": deal_id,
                    "t": tenant_id,
                    "num": f"D-M5-{label}",
                    "p": property_id,
                    "u": user_id,
                },
            )
            deal_id_2 = str(uuid.uuid4())
            await conn.execute(
                sa.text(
                    "INSERT INTO app.deals "
                    "(deal_id, tenant_id, deal_number, property_id, lead_agent_id, transaction_price) "
                    "VALUES (CAST(:d AS uuid), CAST(:t AS uuid), :num, CAST(:p AS uuid), "
                    "        CAST(:u AS uuid), 7500000.00)"
                ),
                {
                    "d": deal_id_2,
                    "t": tenant_id,
                    "num": f"D-M5-{label}-ALT",
                    "p": property_id,
                    "u": user_id,
                },
            )
            return {
                "label": label,
                "tenant_id": tenant_id,
                "user_id": user_id,
                "property_id": property_id,
                "deal_id": deal_id,
                "deal_id_2": deal_id_2,
            }

        a = await build("A")
        b = await build("B")
    return {"a": a, "b": b}


async def _bound_session(engine, tenant_id: str, user_id: str):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    session = maker()
    await bind_sqlalchemy_session(
        session,
        ActorContext(tenant_id=uuid.UUID(tenant_id), user_id=uuid.UUID(user_id), actor_type="USER"),
    )
    return session


# ══════════════════════════════════════════════════════════════════════
# Service-level tests (RLS enforced through the non-superuser role)
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_upload_success_persists_metadata_and_binary(app_engine, tenants, app_settings_obj, storage_root):
    a = tenants["a"]
    session = await _bound_session(app_engine, a["tenant_id"], a["user_id"])
    try:
        service = DocumentService(session, settings_obj=app_settings_obj)
        result = await service.upload_document(
            tenant_id=uuid.UUID(a["tenant_id"]),
            user_id=uuid.UUID(a["user_id"]),
            content=PDF,
            filename="contract.pdf",
            content_type="application/pdf",
            document_type="contract",
            title="ДКП тест",
            deal_id=a["deal_id"],
        )
        await session.commit()
    finally:
        await session.close()

    assert result["document_id"]
    assert result["tenant_id"] == a["tenant_id"]
    assert result["deal_id"] == a["deal_id"]
    assert result["lifecycle_state"] == "UPLOADED"
    assert result["file"]["file_name"] == "contract.pdf"
    assert result["file"]["mime_type"] == "application/pdf"
    assert result["file"]["file_size_bytes"] == len(PDF)
    assert result["file"]["sha256_hash"] == hashlib.sha256(PDF).hexdigest()

    stored = Path(result["file"]["storage_path"])
    assert stored.is_file(), "binary must exist on disk"
    assert stored.read_bytes() == PDF
    assert str(stored).startswith(str(storage_root))
    assert a["tenant_id"] in str(stored)


@pytest.mark.asyncio
async def test_upload_emits_outbox_and_audit_records(app_engine, admin_engine, tenants, app_settings_obj):
    a = tenants["a"]
    session = await _bound_session(app_engine, a["tenant_id"], a["user_id"])
    try:
        service = DocumentService(session, settings_obj=app_settings_obj)
        doc = await service.upload_document(
            tenant_id=uuid.UUID(a["tenant_id"]),
            user_id=uuid.UUID(a["user_id"]),
            content=PDF,
            filename="audit.pdf",
            content_type="application/pdf",
            document_type="contract",
        )
        await session.commit()
    finally:
        await session.close()

    async with admin_engine.connect() as conn:
        events = (
            await conn.execute(
                sa.text(
                    "SELECT event_type FROM outbox.outbox_events "
                    "WHERE aggregate_id = CAST(:d AS uuid)"
                ),
                {"d": doc["document_id"]},
            )
        ).scalars().all()
        audits = await conn.scalar(
            sa.text(
                "SELECT count(*) FROM audit.audit_records "
                "WHERE entity_id = CAST(:d AS uuid)"
            ),
            {"d": doc["document_id"]},
        )

    assert "DOCUMENT_UPLOADED" in events
    assert (audits or 0) >= 1, "app.documents audit trigger must record the insert"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "filename,content,content_type,expected_code",
    [
        ("notes.exe", b"MZ\x90\x00", "application/octet-stream", "UNSUPPORTED_FILE_EXTENSION"),
        ("empty.pdf", b"", "application/pdf", "EMPTY_FILE"),
        ("fake.pdf", b"not a pdf at all", "application/pdf", "FILE_CONTENT_MISMATCH"),
        ("doc.pdf", PDF, "image/png", "MIME_EXTENSION_MISMATCH"),
    ],
)
async def test_upload_rejects_invalid_files(
    app_engine, tenants, app_settings_obj, filename, content, content_type, expected_code
):
    a = tenants["a"]
    session = await _bound_session(app_engine, a["tenant_id"], a["user_id"])
    try:
        service = DocumentService(session, settings_obj=app_settings_obj)
        with pytest.raises(ValidationError) as exc:
            await service.upload_document(
                tenant_id=uuid.UUID(a["tenant_id"]),
                user_id=uuid.UUID(a["user_id"]),
                content=content,
                filename=filename,
                content_type=content_type,
                document_type="contract",
            )
        assert exc.value.details.get("code") == expected_code
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_upload_rejects_oversize(app_engine, tenants, app_settings_obj):
    from backend.application.document_service import MAX_UPLOAD_BYTES

    a = tenants["a"]
    oversize = b"%PDF-" + b"x" * MAX_UPLOAD_BYTES
    session = await _bound_session(app_engine, a["tenant_id"], a["user_id"])
    try:
        service = DocumentService(session, settings_obj=app_settings_obj)
        with pytest.raises(ValidationError) as exc:
            await service.upload_document(
                tenant_id=uuid.UUID(a["tenant_id"]),
                user_id=uuid.UUID(a["user_id"]),
                content=oversize,
                filename="big.pdf",
                content_type="application/pdf",
                document_type="contract",
            )
        assert exc.value.details.get("code") == "FILE_TOO_LARGE"
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_upload_compensates_file_when_metadata_write_fails(
    app_engine, tenants, app_settings_obj, storage_root, monkeypatch
):
    a = tenants["a"]
    before = {p for p in storage_root.rglob("*") if p.is_file()}
    session = await _bound_session(app_engine, a["tenant_id"], a["user_id"])
    try:
        service = DocumentService(session, settings_obj=app_settings_obj)

        async def boom(*args, **kwargs):
            raise RuntimeError("simulated metadata failure")

        monkeypatch.setattr(service, "_insert_version", boom)
        with pytest.raises(RuntimeError):
            await service.upload_document(
                tenant_id=uuid.UUID(a["tenant_id"]),
                user_id=uuid.UUID(a["user_id"]),
                content=PDF,
                filename="orphan.pdf",
                content_type="application/pdf",
                document_type="contract",
            )
    finally:
        await session.rollback()
        await session.close()

    after = {p for p in storage_root.rglob("*") if p.is_file()}
    assert after == before, "failed metadata write must not leave an orphan binary"


@pytest.mark.asyncio
async def test_tenant_scoped_retrieval_and_cross_tenant_denial(app_engine, tenants, app_settings_obj):
    a, b = tenants["a"], tenants["b"]
    session_a = await _bound_session(app_engine, a["tenant_id"], a["user_id"])
    try:
        service = DocumentService(session_a, settings_obj=app_settings_obj)
        doc = await service.upload_document(
            tenant_id=uuid.UUID(a["tenant_id"]),
            user_id=uuid.UUID(a["user_id"]),
            content=PDF,
            filename="tenant-a.pdf",
            content_type="application/pdf",
            document_type="contract",
        )
        listed = await service.list_documents(tenant_id=uuid.UUID(a["tenant_id"]))
        await session_a.commit()
    finally:
        await session_a.close()

    assert doc["document_id"] in [d["document_id"] for d in listed["items"]]

    session_b = await _bound_session(app_engine, b["tenant_id"], b["user_id"])
    try:
        service_b = DocumentService(session_b, settings_obj=app_settings_obj)
        with pytest.raises(NotFoundError):
            await service_b.get_document(
                tenant_id=uuid.UUID(b["tenant_id"]), document_id=doc["document_id"]
            )
        listed_b = await service_b.list_documents(tenant_id=uuid.UUID(b["tenant_id"]))
        assert doc["document_id"] not in [d["document_id"] for d in listed_b["items"]]
    finally:
        await session_b.close()


@pytest.mark.asyncio
async def test_rls_blocks_cross_tenant_insert(app_engine, tenants):
    """FORCE RLS must reject a row for another tenant even without app predicates."""
    a, b = tenants["a"], tenants["b"]
    session = await _bound_session(app_engine, b["tenant_id"], b["user_id"])
    try:
        with pytest.raises(Exception) as exc:
            await session.execute(
                sa.text(
                    "INSERT INTO app.documents (document_id, tenant_id, document_type, title) "
                    "VALUES (gen_random_uuid(), CAST(:t AS uuid), 'contract', 'cross tenant')"
                ),
                {"t": a["tenant_id"]},
            )
            await session.flush()
        assert "row-level security" in str(exc.value).lower() or "policy" in str(exc.value).lower()
    finally:
        await session.rollback()
        await session.close()


@pytest.mark.asyncio
async def test_promote_success_idempotent_and_outbox(app_engine, admin_engine, tenants, app_settings_obj):
    a = tenants["a"]
    session = await _bound_session(app_engine, a["tenant_id"], a["user_id"])
    try:
        service = DocumentService(session, settings_obj=app_settings_obj)
        doc = await service.upload_document(
            tenant_id=uuid.UUID(a["tenant_id"]),
            user_id=uuid.UUID(a["user_id"]),
            content=PDF,
            filename="promote.pdf",
            content_type="application/pdf",
            document_type="contract",
        )
        first = await service.promote_to_deal(
            tenant_id=uuid.UUID(a["tenant_id"]),
            user_id=uuid.UUID(a["user_id"]),
            document_id=doc["document_id"],
            deal_id=a["deal_id"],
        )
        second = await service.promote_to_deal(
            tenant_id=uuid.UUID(a["tenant_id"]),
            user_id=uuid.UUID(a["user_id"]),
            document_id=doc["document_id"],
            deal_id=a["deal_id"],
        )
        await session.commit()
    finally:
        await session.close()

    assert first["status"] == "promoted"
    assert first["deal_id"] == a["deal_id"]
    assert second["status"] == "already_promoted"

    async with admin_engine.connect() as conn:
        deal_id = await conn.scalar(
            sa.text("SELECT deal_id FROM app.documents WHERE document_id = CAST(:d AS uuid)"),
            {"d": doc["document_id"]},
        )
        events = (
            await conn.execute(
                sa.text(
                    "SELECT event_type FROM outbox.outbox_events WHERE aggregate_id = CAST(:d AS uuid)"
                ),
                {"d": doc["document_id"]},
            )
        ).scalars().all()
    assert str(deal_id) == a["deal_id"]
    assert "DOCUMENT_PROMOTED_TO_DEAL" in events


@pytest.mark.asyncio
async def test_promote_rejects_foreign_deal_and_relink(app_engine, tenants, app_settings_obj):
    a, b = tenants["a"], tenants["b"]
    session = await _bound_session(app_engine, a["tenant_id"], a["user_id"])
    try:
        service = DocumentService(session, settings_obj=app_settings_obj)
        doc = await service.upload_document(
            tenant_id=uuid.UUID(a["tenant_id"]),
            user_id=uuid.UUID(a["user_id"]),
            content=PDF,
            filename="foreign.pdf",
            content_type="application/pdf",
            document_type="contract",
        )
        # Cross-tenant deal id resolves as 404, never as a leak.
        with pytest.raises(NotFoundError):
            await service.promote_to_deal(
                tenant_id=uuid.UUID(a["tenant_id"]),
                user_id=uuid.UUID(a["user_id"]),
                document_id=doc["document_id"],
                deal_id=b["deal_id"],
            )

        await service.promote_to_deal(
            tenant_id=uuid.UUID(a["tenant_id"]),
            user_id=uuid.UUID(a["user_id"]),
            document_id=doc["document_id"],
            deal_id=a["deal_id"],
        )
        await session.flush()

        with pytest.raises(ConflictError):
            await service.promote_to_deal(
                tenant_id=uuid.UUID(a["tenant_id"]),
                user_id=uuid.UUID(a["user_id"]),
                document_id=doc["document_id"],
                deal_id=a["deal_id_2"],
            )
        await session.rollback()
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_promote_rejects_archived_document(app_engine, admin_engine, tenants, app_settings_obj):
    a = tenants["a"]
    session = await _bound_session(app_engine, a["tenant_id"], a["user_id"])
    try:
        service = DocumentService(session, settings_obj=app_settings_obj)
        doc = await service.upload_document(
            tenant_id=uuid.UUID(a["tenant_id"]),
            user_id=uuid.UUID(a["user_id"]),
            content=PDF,
            filename="archived.pdf",
            content_type="application/pdf",
            document_type="contract",
        )
        await session.commit()
    finally:
        await session.close()

    async with admin_engine.begin() as conn:
        await conn.execute(
            sa.text(
                "SELECT app.bind_session(CAST(:t AS uuid), CAST(:u AS uuid), 'USER', NULL)"
            ),
            {"t": a["tenant_id"], "u": a["user_id"]},
        )
        await conn.execute(
            sa.text(
                "UPDATE app.documents SET lifecycle_state = 'ARCHIVED' "
                "WHERE document_id = CAST(:d AS uuid)"
            ),
            {"d": doc["document_id"]},
        )

    session = await _bound_session(app_engine, a["tenant_id"], a["user_id"])
    try:
        service = DocumentService(session, settings_obj=app_settings_obj)
        with pytest.raises(ConflictError):
            await service.promote_to_deal(
                tenant_id=uuid.UUID(a["tenant_id"]),
                user_id=uuid.UUID(a["user_id"]),
                document_id=doc["document_id"],
                deal_id=a["deal_id"],
            )
    finally:
        await session.rollback()
        await session.close()


# ══════════════════════════════════════════════════════════════════════
# HTTP contract tests (route layer, dependency overrides, no lifespan)
# ══════════════════════════════════════════════════════════════════════

from backend.api.routes.documents import get_bound_document_session  # noqa: E402


def _client(app_engine, tenants, app_settings_obj):
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(documents_router, prefix="/api/v1/documents")

    a = tenants["a"]
    tenant_ctx = TenantContext(
        user_id=uuid.UUID(a["user_id"]),
        organization_id=uuid.UUID(a["tenant_id"]),
        role_code="owner",
        membership_id=uuid.uuid4(),
    )

    async def _bound():
        from backend.platform.database.tenant_binding import (
            bind_sqlalchemy_session,
            clear_sqlalchemy_session,
        )

        maker = async_sessionmaker(app_engine, expire_on_commit=False)
        session = maker()
        await bind_sqlalchemy_session(
            session,
            ActorContext(
                tenant_id=tenant_ctx.organization_id,
                user_id=tenant_ctx.user_id,
                actor_type="USER",
            ),
        )
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await clear_sqlalchemy_session(session)
            await session.close()

    app.dependency_overrides[get_bound_document_session] = _bound
    app.dependency_overrides[get_active_tenant_context] = lambda: tenant_ctx
    app.dependency_overrides[get_current_user_or_403] = lambda: str(tenant_ctx.user_id)
    return TestClient(app)


def test_http_unauthenticated_returns_403():
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(documents_router, prefix="/api/v1/documents")
    client = TestClient(app)
    assert client.get("/api/v1/documents").status_code == 403
    assert (
        client.post(
            "/api/v1/documents/upload",
            files={"file": ("c.pdf", PDF, "application/pdf")},
        ).status_code
        == 403
    )


def test_http_upload_list_detail_promote(app_engine, tenants, app_settings_obj):
    client = _client(app_engine, tenants, app_settings_obj)
    a = tenants["a"]

    up = client.post(
        "/api/v1/documents/upload",
        files={"file": ("http.pdf", PDF, "application/pdf")},
        data={"document_type": "contract", "title": "HTTP upload"},
    )
    assert up.status_code == 201, up.text
    doc = up.json()
    assert doc["document_id"] and doc["lifecycle_state"] == "UPLOADED"

    listing = client.get("/api/v1/documents")
    assert listing.status_code == 200
    assert any(item["document_id"] == doc["document_id"] for item in listing.json()["items"])

    detail = client.get(f"/api/v1/documents/{doc['document_id']}")
    assert detail.status_code == 200
    assert detail.json()["file"]["sha256_hash"] == hashlib.sha256(PDF).hexdigest()

    promoted = client.post(
        f"/api/v1/documents/{doc['document_id']}/promote-to-deal",
        json={"deal_id": a["deal_id"]},
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["status"] == "promoted"

    again = client.post(
        f"/api/v1/documents/{doc['document_id']}/promote-to-deal",
        json={"deal_id": a["deal_id"]},
    )
    assert again.status_code == 200
    assert again.json()["status"] == "already_promoted"


def test_http_invalid_upload_returns_422(app_engine, tenants, app_settings_obj):
    client = _client(app_engine, tenants, app_settings_obj)
    bad = client.post(
        "/api/v1/documents/upload",
        files={"file": ("notes.txt", b"plain text", "text/plain")},
        data={"document_type": "contract"},
    )
    assert bad.status_code == 422, bad.text


def test_http_promote_cross_tenant_deal_returns_404(app_engine, tenants, app_settings_obj):
    client = _client(app_engine, tenants, app_settings_obj)
    b = tenants["b"]
    up = client.post(
        "/api/v1/documents/upload",
        files={"file": ("tenant.pdf", PDF, "application/pdf")},
        data={"document_type": "contract"},
    )
    assert up.status_code == 201
    doc_id = up.json()["document_id"]

    resp = client.post(
        f"/api/v1/documents/{doc_id}/promote-to-deal", json={"deal_id": b["deal_id"]}
    )
    assert resp.status_code == 404, resp.text
