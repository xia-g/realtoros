"""P0/D6: Document intake dual-write and tenant isolation end-to-end integration tests.

Tests against disposable PostgreSQL:
  1. Successful dual-write to both intake tables in ONE transaction.
  2. Independent SaaS organization_id and accounting company_id UUIDs.
  3. Public INSERT failure triggers atomic rollback (no accounting row).
  4. Accounting INSERT failure triggers atomic rollback (no public row).
  5. Atomic rollback on shared psycopg2 connection.
  6. Missing tenant mapping fails closed (HTTP 403 ACCOUNTING_TENANT_UNMAPPED).
  7. Revoked mapping fails closed (HTTP 403 ACCOUNTING_TENANT_UNMAPPED).
  8. Multiple active mappings: resolves default, allows company_id hint, fails closed with 400 when ambiguous.
  9. Cross-company access denial (HTTP 403 TENANT_COMPANY_MISMATCH).
  10. Tenant-isolated document listing (no cross-tenant leakage).
  11. Document lifecycle status, transition, and repo get() calls scoped to tenant.
  12. S3 key partitioning and logging consistency with SaaS organization_id.
  13. API backwards compatibility with Form("organization_id").
"""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timezone

import asyncpg
import httpx
import psycopg2
import pytest
from fastapi import FastAPI

from backend.api.dependencies import TenantContext, get_active_tenant_context
from backend.api.routes.documents import router as documents_router
from backend.config import settings

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN")
pytestmark = pytest.mark.skip(
    reason=(
        "Legacy document intake/lifecycle API contract (public.document_intake, "
        "accounting.document_intake, unauthenticated upload, pipeline_stage) is "
        "superseded by the canonical app.documents implementation (P0.6-M5). "
        "Canonical coverage: backend/tests/integration/test_m5_document_upload_promote.py"
    )
)


def _clean_dsn() -> str:
    assert DSN
    return DSN.replace("postgresql+asyncpg://", "postgresql://")


async def _pg_connect() -> asyncpg.Connection:
    return await asyncpg.connect(_clean_dsn())


# ── DB Seeding Helpers ───────────────────────────────────────────────────


async def _seed_test_org(conn: asyncpg.Connection, org_id: uuid.UUID) -> None:
    await conn.execute(
        """
        INSERT INTO compliance.organization_profiles
        (organization_id, name, entity_type, inn, tax_regime, has_employees, has_vat,
         region_code, region_system, reporting_period, settings, version, status,
         created_at, updated_at)
        VALUES ($1, 'Test Tenant Org', 'legal', $2, 'osn', false, false, '', 'okato', 'yearly',
                '{}'::jsonb, 1, 'active', now(), now())
        ON CONFLICT (organization_id) DO NOTHING
        """,
        org_id,
        uuid.uuid4().hex[:10],
    )


async def _seed_test_company(conn: asyncpg.Connection, comp_id: uuid.UUID) -> None:
    await conn.execute(
        """
        INSERT INTO public.companies (id, name, created_at, updated_at)
        VALUES ($1, 'Test Accounting Company', now(), now())
        ON CONFLICT (id) DO NOTHING
        """,
        comp_id,
    )


async def _seed_test_mapping(
    conn: asyncpg.Connection,
    org_id: uuid.UUID,
    comp_id: uuid.UUID,
    *,
    is_default: bool = False,
    status: str = "active",
) -> uuid.UUID:
    mapping_id = uuid.uuid4()
    revoked_at = datetime.now(timezone.utc) if status == "revoked" else None
    revoked_by = "test_admin" if status == "revoked" else None
    reason = "Test revocation" if status == "revoked" else None

    await conn.execute(
        """
        INSERT INTO compliance.company_organization_mapping
        (id, organization_id, company_id, is_default, status,
         revocation_reason, created_at, updated_at, created_by, revoked_by, revoked_at)
        VALUES ($1, $2, $3, $4, $5, $6, now(), now(), 'test_admin', $7, $8)
        """,
        mapping_id,
        org_id,
        comp_id,
        is_default,
        status,
        reason,
        revoked_by,
        revoked_at,
    )
    return mapping_id


# ── Fixtures & Test Client ────────────────────────────────────────────────


@pytest.fixture(autouse=True)
async def _configure_runtime_dsn(monkeypatch):
    plain = _clean_dsn()
    monkeypatch.setattr(settings, "DATABASE_SYNC_URL", plain)
    from backend.accounting.db import pool as pool_mod
    from backend.accounting.db import settings as db_settings

    monkeypatch.setattr(db_settings, "DATABASE_URL", plain)
    await pool_mod.release_pool()
    yield
    await pool_mod.release_pool()


def _make_app(tenant_context: TenantContext | None = None) -> FastAPI:
    app = FastAPI()
    app.include_router(documents_router, prefix="/api/v1/documents")

    if tenant_context is not None:
        async def _override_tenant():
            return tenant_context

        app.dependency_overrides[get_active_tenant_context] = _override_tenant

    return app


# ── Test Suite ────────────────────────────────────────────────────────────


class TestDocumentDualWriteE2E:
    @pytest.mark.asyncio
    async def test_1_successful_dual_write_and_2_independent_uuids(self):
        """Scenario 1 & 2: Successful dual-write with distinct organization and company UUIDs."""
        conn = await _pg_connect()
        try:
            org_id = uuid.uuid4()
            comp_id = uuid.uuid4()
            assert org_id != comp_id, "UUIDs must be independent"

            await _seed_test_org(conn, org_id)
            await _seed_test_company(conn, comp_id)
            await _seed_test_mapping(conn, org_id, comp_id, is_default=True)

            tenant_ctx = TenantContext(
                user_id=uuid.uuid4(),
                organization_id=org_id,
                role_code="admin",
                membership_id=uuid.uuid4(),
            )
            app = _make_app(tenant_ctx)

            file_content = b"%PDF-1.4 sample contract document content for testing"
            expected_hash = hashlib.sha256(file_content).hexdigest()

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.post(
                    "/api/v1/documents/upload",
                    files={"file": ("contract.pdf", file_content, "application/pdf")},
                )
            assert resp.status_code == 200, resp.text
            data = resp.json()
            doc_id = data["document_id"]
            assert data["organization_id"] == str(org_id)
            assert data["status"] == "UPLOADED"

            # Verify public.document_intake row
            pub_row = await conn.fetchrow(
                "SELECT * FROM public.document_intake WHERE document_id = $1", doc_id
            )
            assert pub_row is not None
            assert str(pub_row["organization_id"]) == str(org_id)
            assert pub_row["checksum"] == expected_hash
            assert pub_row["original_filename"] == "contract.pdf"

            # Verify accounting.document_intake row
            acc_row = await conn.fetchrow(
                "SELECT * FROM accounting.document_intake WHERE id = $1", uuid.UUID(doc_id)
            )
            assert acc_row is not None
            assert str(acc_row["company_id"]) == str(comp_id)
            assert acc_row["file_hash"] == expected_hash
            assert acc_row["file_name"] == "contract.pdf"
            assert acc_row["status"] == "pending"

            # Explicitly assert independent UUIDs across both tables
            assert str(pub_row["organization_id"]) != str(acc_row["company_id"])
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_3_public_insert_failure_causes_zero_writes(self, monkeypatch):
        """Scenario 3: A failure during public INSERT aborts before accounting INSERT."""
        conn = await _pg_connect()
        try:
            org_id = uuid.uuid4()
            comp_id = uuid.uuid4()
            await _seed_test_org(conn, org_id)
            await _seed_test_company(conn, comp_id)
            await _seed_test_mapping(conn, org_id, comp_id, is_default=True)

            tenant_ctx = TenantContext(
                user_id=uuid.uuid4(),
                organization_id=org_id,
                role_code="admin",
                membership_id=uuid.uuid4(),
            )
            app = _make_app(tenant_ctx)

            # Mock DocumentRepository.save to simulate a database failure
            from backend.services.document_lifecycle import DocumentRepository

            def _failing_save(self, doc, conn=None):
                raise psycopg2.DatabaseError("Simulated public INSERT crash")

            monkeypatch.setattr(DocumentRepository, "save", _failing_save)

            file_content = b"crash public content"
            checksum = hashlib.sha256(file_content).hexdigest()

            with pytest.raises(psycopg2.DatabaseError):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test"
                ) as client:
                    await client.post(
                        "/api/v1/documents/upload",
                        files={"file": ("crash.pdf", file_content, "application/pdf")},
                    )

            # Verify neither table has any record for this checksum
            pub_count = await conn.fetchval(
                "SELECT count(*) FROM public.document_intake WHERE checksum = $1", checksum
            )
            acc_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.document_intake WHERE file_hash = $1", checksum
            )
            assert pub_count == 0
            assert acc_count == 0
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_4_accounting_insert_failure_and_5_atomic_rollback(self, monkeypatch):
        """Scenario 4 & 5: Failure during accounting INSERT atomically rolls back public INSERT."""
        conn = await _pg_connect()
        try:
            org_id = uuid.uuid4()
            comp_id = uuid.uuid4()
            await _seed_test_org(conn, org_id)
            await _seed_test_company(conn, comp_id)
            await _seed_test_mapping(conn, org_id, comp_id, is_default=True)

            tenant_ctx = TenantContext(
                user_id=uuid.uuid4(),
                organization_id=org_id,
                role_code="admin",
                membership_id=uuid.uuid4(),
            )
            app = _make_app(tenant_ctx)

            from backend.services.document_lifecycle import DocumentRepository

            orig_connect = DocumentRepository._connect

            def _patched_connect(self):
                real_conn = orig_connect(self)

                class ConnProxy:
                    def __init__(self, c):
                        self._c = c

                    def __getattr__(self, name):
                        return getattr(self._c, name)

                    def cursor(self, *a, **kw):
                        cur = self._c.cursor(*a, **kw)

                        class CurProxy:
                            def __init__(self, c):
                                self._cur = c

                            def __getattr__(self, name):
                                return getattr(self._cur, name)

                            def __enter__(self):
                                self._cur.__enter__()
                                return self

                            def __exit__(self, *args):
                                return self._cur.__exit__(*args)

                            def execute(self, sql, params=None):
                                if "accounting.document_intake" in str(sql):
                                    raise psycopg2.IntegrityError(
                                        "Simulated accounting INSERT failure"
                                    )
                                return self._cur.execute(sql, params)

                        return CurProxy(cur)

                return ConnProxy(real_conn)

            monkeypatch.setattr(DocumentRepository, "_connect", _patched_connect)

            file_content = b"atomic rollback content test"
            checksum = hashlib.sha256(file_content).hexdigest()

            with pytest.raises(psycopg2.IntegrityError):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test"
                ) as client:
                    await client.post(
                        "/api/v1/documents/upload",
                        files={"file": ("rollback.pdf", file_content, "application/pdf")},
                    )

            # Crucial verification of atomic rollback: public.document_intake was
            # inserted first, but rolled back when accounting insert failed.
            pub_count = await conn.fetchval(
                "SELECT count(*) FROM public.document_intake WHERE checksum = $1", checksum
            )
            acc_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.document_intake WHERE file_hash = $1", checksum
            )
            assert pub_count == 0, "Public row must be rolled back"
            assert acc_count == 0, "Accounting row must not exist"
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_6_missing_tenant_mapping_fails_closed(self):
        """Scenario 6: Unmapped organization fails closed with HTTP 403."""
        conn = await _pg_connect()
        try:
            unmapped_org_id = uuid.uuid4()
            await _seed_test_org(conn, unmapped_org_id)
            # Deliberately seed NO mapping in compliance.company_organization_mapping

            tenant_ctx = TenantContext(
                user_id=uuid.uuid4(),
                organization_id=unmapped_org_id,
                role_code="admin",
                membership_id=uuid.uuid4(),
            )
            app = _make_app(tenant_ctx)

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.post(
                    "/api/v1/documents/upload",
                    files={"file": ("test.pdf", b"content", "application/pdf")},
                )
            assert resp.status_code == 403
            assert resp.json()["detail"] == "ACCOUNTING_TENANT_UNMAPPED"
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_7_revoked_tenant_mapping_fails_closed(self):
        """Scenario 7: Revoked mapping fails closed with HTTP 403."""
        conn = await _pg_connect()
        try:
            org_id = uuid.uuid4()
            comp_id = uuid.uuid4()
            await _seed_test_org(conn, org_id)
            await _seed_test_company(conn, comp_id)
            await _seed_test_mapping(conn, org_id, comp_id, is_default=False, status="revoked")

            tenant_ctx = TenantContext(
                user_id=uuid.uuid4(),
                organization_id=org_id,
                role_code="admin",
                membership_id=uuid.uuid4(),
            )
            app = _make_app(tenant_ctx)

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.post(
                    "/api/v1/documents/upload",
                    files={"file": ("test.pdf", b"content", "application/pdf")},
                )
            assert resp.status_code == 403
            assert resp.json()["detail"] == "ACCOUNTING_TENANT_UNMAPPED"
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_8_multiple_mappings_default_resolution_and_hint(self):
        """Scenario 8: Multiple mappings resolves default or respects valid company_id hint."""
        conn = await _pg_connect()
        try:
            org_id = uuid.uuid4()
            comp_default = uuid.uuid4()
            comp_secondary = uuid.uuid4()

            await _seed_test_org(conn, org_id)
            await _seed_test_company(conn, comp_default)
            await _seed_test_company(conn, comp_secondary)

            await _seed_test_mapping(conn, org_id, comp_default, is_default=True)
            await _seed_test_mapping(conn, org_id, comp_secondary, is_default=False)

            tenant_ctx = TenantContext(
                user_id=uuid.uuid4(),
                organization_id=org_id,
                role_code="admin",
                membership_id=uuid.uuid4(),
            )
            app = _make_app(tenant_ctx)

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. Upload without hint -> resolves default company
                resp1 = await client.post(
                    "/api/v1/documents/upload",
                    files={"file": ("doc1.pdf", b"content 1", "application/pdf")},
                )
                assert resp1.status_code == 200
                doc1_id = resp1.json()["document_id"]
                row1 = await conn.fetchrow(
                    "SELECT company_id FROM accounting.document_intake WHERE id = $1",
                    uuid.UUID(doc1_id),
                )
                assert str(row1["company_id"]) == str(comp_default)

                # 2. Upload with explicit company_id hint -> selects secondary company
                resp2 = await client.post(
                    "/api/v1/documents/upload",
                    files={"file": ("doc2.pdf", b"content 2", "application/pdf")},
                    data={"company_id": str(comp_secondary)},
                )
                assert resp2.status_code == 200
                doc2_id = resp2.json()["document_id"]
                row2 = await conn.fetchrow(
                    "SELECT company_id FROM accounting.document_intake WHERE id = $1",
                    uuid.UUID(doc2_id),
                )
                assert str(row2["company_id"]) == str(comp_secondary)
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_9_cross_company_access_denial(self):
        """Scenario 9: Supplying a foreign company_id hint is rejected with HTTP 403."""
        conn = await _pg_connect()
        try:
            org_id = uuid.uuid4()
            comp_own = uuid.uuid4()
            comp_foreign = uuid.uuid4()

            await _seed_test_org(conn, org_id)
            await _seed_test_company(conn, comp_own)
            await _seed_test_company(conn, comp_foreign)
            await _seed_test_mapping(conn, org_id, comp_own, is_default=True)
            # comp_foreign is NOT mapped to org_id

            tenant_ctx = TenantContext(
                user_id=uuid.uuid4(),
                organization_id=org_id,
                role_code="admin",
                membership_id=uuid.uuid4(),
            )
            app = _make_app(tenant_ctx)

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.post(
                    "/api/v1/documents/upload",
                    files={"file": ("test.pdf", b"content", "application/pdf")},
                    data={"company_id": str(comp_foreign)},
                )
            assert resp.status_code == 403
            assert resp.json()["detail"] == "TENANT_COMPANY_MISMATCH"
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_10_tenant_isolated_document_listing(self):
        """Scenario 10: GET /documents/list strictly isolates documents by tenant."""
        conn = await _pg_connect()
        try:
            org_a = uuid.uuid4()
            comp_a = uuid.uuid4()
            org_b = uuid.uuid4()
            comp_b = uuid.uuid4()

            await _seed_test_org(conn, org_a)
            await _seed_test_company(conn, comp_a)
            await _seed_test_mapping(conn, org_a, comp_a, is_default=True)

            await _seed_test_org(conn, org_b)
            await _seed_test_company(conn, comp_b)
            await _seed_test_mapping(conn, org_b, comp_b, is_default=True)

            app_a = _make_app(
                TenantContext(
                    user_id=uuid.uuid4(),
                    organization_id=org_a,
                    role_code="admin",
                    membership_id=uuid.uuid4(),
                )
            )
            app_b = _make_app(
                TenantContext(
                    user_id=uuid.uuid4(),
                    organization_id=org_b,
                    role_code="admin",
                    membership_id=uuid.uuid4(),
                )
            )

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_a), base_url="http://test"
            ) as client_a, httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_b), base_url="http://test"
            ) as client_b:
                # Upload doc for Tenant A
                resp_a = await client_a.post(
                    "/api/v1/documents/upload",
                    files={"file": ("doc_a.pdf", b"content A", "application/pdf")},
                )
                doc_a_id = resp_a.json()["document_id"]

                # Upload doc for Tenant B
                resp_b = await client_b.post(
                    "/api/v1/documents/upload",
                    files={"file": ("doc_b.pdf", b"content B", "application/pdf")},
                )
                doc_b_id = resp_b.json()["document_id"]

                # Tenant A lists documents → sees only doc_a
                list_a = (await client_a.get("/api/v1/documents/list")).json()["documents"]
                ids_a = {d["document_id"] for d in list_a}
                assert doc_a_id in ids_a
                assert doc_b_id not in ids_a

                # Tenant B lists documents → sees only doc_b
                list_b = (await client_b.get("/api/v1/documents/list")).json()["documents"]
                ids_b = {d["document_id"] for d in list_b}
                assert doc_b_id in ids_b
                assert doc_a_id not in ids_b
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_11_status_transition_and_get_document_tenant_enforcement(self):
        """Scenario 11: GET /status, POST /transition, and GET /{doc_id} enforce tenant ownership."""
        conn = await _pg_connect()
        try:
            org_a = uuid.uuid4()
            comp_a = uuid.uuid4()
            org_b = uuid.uuid4()
            comp_b = uuid.uuid4()

            await _seed_test_org(conn, org_a)
            await _seed_test_company(conn, comp_a)
            await _seed_test_mapping(conn, org_a, comp_a, is_default=True)

            await _seed_test_org(conn, org_b)
            await _seed_test_company(conn, comp_b)
            await _seed_test_mapping(conn, org_b, comp_b, is_default=True)

            app_a = _make_app(
                TenantContext(
                    user_id=uuid.uuid4(),
                    organization_id=org_a,
                    role_code="admin",
                    membership_id=uuid.uuid4(),
                )
            )
            app_b = _make_app(
                TenantContext(
                    user_id=uuid.uuid4(),
                    organization_id=org_b,
                    role_code="admin",
                    membership_id=uuid.uuid4(),
                )
            )

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_a), base_url="http://test"
            ) as client_a, httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_b), base_url="http://test"
            ) as client_b:
                # Upload as Tenant A
                upload_resp = await client_a.post(
                    "/api/v1/documents/upload",
                    files={"file": ("contract.pdf", b"contract body", "application/pdf")},
                )
                doc_id = upload_resp.json()["document_id"]

                # Tenant A can read details
                get_resp = await client_a.get(f"/api/v1/documents/{doc_id}")
                assert get_resp.status_code == 200
                assert get_resp.json()["document_id"] == doc_id

                # Tenant B is denied reading Tenant A's document (404)
                get_b_resp = await client_b.get(f"/api/v1/documents/{doc_id}")
                assert get_b_resp.status_code == 404

                # Tenant A can check status
                status_resp = await client_a.get(f"/api/v1/documents/{doc_id}/status")
                assert status_resp.status_code == 200
                assert status_resp.json()["status"] == "UPLOADED"

                # Tenant B cannot check status of Tenant A's document
                status_b = await client_b.get(f"/api/v1/documents/{doc_id}/status")
                assert status_b.status_code == 404

                # Tenant A can transition status
                trans_resp = await client_a.post(
                    f"/api/v1/documents/{doc_id}/transition",
                    json={"target_status": "VALIDATED", "pipeline_stage": "validation"},
                )
                assert trans_resp.status_code == 200
                assert trans_resp.json()["status"] == "VALIDATED"

                # Tenant B cannot transition Tenant A's document
                trans_b = await client_b.post(
                    f"/api/v1/documents/{doc_id}/transition",
                    json={"target_status": "ACCEPTED"},
                )
                assert trans_b.status_code == 404
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_12_s3_key_partitioning_uses_saas_organization_id(self, monkeypatch):
        """Scenario 12: S3 object key is partitioned by SaaS organization_id, NOT company_id."""
        conn = await _pg_connect()
        try:
            org_id = uuid.uuid4()
            comp_id = uuid.uuid4()
            await _seed_test_org(conn, org_id)
            await _seed_test_company(conn, comp_id)
            await _seed_test_mapping(conn, org_id, comp_id, is_default=True)

            tenant_ctx = TenantContext(
                user_id=uuid.uuid4(),
                organization_id=org_id,
                role_code="admin",
                membership_id=uuid.uuid4(),
            )
            app = _make_app(tenant_ctx)

            # Enable S3 writes for this test
            monkeypatch.setattr(settings, "STORAGE_BACKEND", "s3")
            monkeypatch.setattr(settings, "STORAGE_S3_WRITES_ENABLED", True)
            monkeypatch.setattr(settings, "STORAGE_S3_BUCKET", "test-bucket")

            # Mock storage adapter
            captured_keys = []

            class _FakeAdapter:
                async def put(self, ref, content, tenant_id):
                    captured_keys.append((ref.key, tenant_id))
                    return ref

            from backend.infrastructure.storage import service as storage_service

            monkeypatch.setattr(storage_service, "build_storage_adapter", lambda s: _FakeAdapter())

            file_content = b"s3 partitioned content"
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.post(
                    "/api/v1/documents/upload",
                    files={"file": ("s3_doc.pdf", file_content, "application/pdf")},
                )
            assert resp.status_code == 200
            doc_id = resp.json()["document_id"]

            assert len(captured_keys) == 1
            key, passed_tenant = captured_keys[0]

            # Key MUST contain SaaS organization_id, NOT accounting company_id
            expected_prefix = f"organizations/{org_id}/documents/{doc_id}/original"
            assert key == expected_prefix
            assert str(comp_id) not in key
            assert passed_tenant == str(org_id)
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_13_api_compatibility_with_organization_id_form_field(self):
        """Scenario 13: Passing own organization_id in Form succeeds; foreign org fails closed."""
        conn = await _pg_connect()
        try:
            org_id = uuid.uuid4()
            comp_id = uuid.uuid4()
            foreign_org = uuid.uuid4()

            await _seed_test_org(conn, org_id)
            await _seed_test_company(conn, comp_id)
            await _seed_test_mapping(conn, org_id, comp_id, is_default=True)

            tenant_ctx = TenantContext(
                user_id=uuid.uuid4(),
                organization_id=org_id,
                role_code="admin",
                membership_id=uuid.uuid4(),
            )
            app = _make_app(tenant_ctx)

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. Matching own organization_id succeeds
                resp_ok = await client.post(
                    "/api/v1/documents/upload",
                    files={"file": ("test.pdf", b"content", "application/pdf")},
                    data={"organization_id": str(org_id)},
                )
                assert resp_ok.status_code == 200

                # 2. Foreign organization_id is rejected with HTTP 403
                resp_foreign = await client.post(
                    "/api/v1/documents/upload",
                    files={"file": ("test.pdf", b"content", "application/pdf")},
                    data={"organization_id": str(foreign_org)},
                )
                assert resp_foreign.status_code == 403
                assert resp_foreign.json()["detail"] == "TENANT_ORGANIZATION_MISMATCH"

                # 3. Malformed organization_id is rejected with HTTP 400
                resp_malformed = await client.post(
                    "/api/v1/documents/upload",
                    files={"file": ("test.pdf", b"content", "application/pdf")},
                    data={"organization_id": "not-a-uuid"},
                )
                assert resp_malformed.status_code == 400
                assert resp_malformed.json()["detail"] == "INVALID_ORGANIZATION_ID"
        finally:
            await conn.close()
