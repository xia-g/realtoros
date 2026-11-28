"""D1 residuals: mandatory tenant scope for document→deal and projection reads.

DB-free. Proves:
  * a tenant-scoped projection read without organisation scope raises, without
    touching the session;
  * tenant parameters are mandatory (no nullable company_id that would silently
    disable the predicate);
  * SQL carries the tenant predicate and the real key (``id``);
  * the deal-documents routes require authentication before any service call.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.application.document_application_service import (
    DocumentApplicationService,
    ensure_tenant_owned,
)
from backend.services.knowledge_runtime.document_projection_layer import (
    MissingTenantContextError,
    _load_document_from_intake,
)

REPO = Path(__file__).resolve().parents[4]


class TestProjectionTenantScope:
    @pytest.mark.asyncio
    async def test_missing_organization_raises_before_any_io(self):
        # session=None proves the guard fires before the session is used.
        with pytest.raises(MissingTenantContextError):
            await _load_document_from_intake(None, "00000000-0000-0000-0000-000000000001",
                                             organization_id="")

    @pytest.mark.asyncio
    async def test_whitespace_organization_raises(self):
        with pytest.raises(MissingTenantContextError):
            await _load_document_from_intake(None, "00000000-0000-0000-0000-000000000001",
                                             organization_id="   ")

    def test_organization_scope_is_mandatory_keyword(self):
        params = inspect.signature(_load_document_from_intake).parameters
        assert "organization_id" in params
        assert params["organization_id"].default is inspect.Parameter.empty
        assert params["organization_id"].kind is inspect.Parameter.KEYWORD_ONLY
        assert "company_id" not in params, "nullable tenant parameter must be gone"

    def test_sql_filters_by_organization(self):
        src = (REPO / "backend/services/knowledge_runtime/document_projection_layer.py").read_text(
            encoding="utf-8"
        )
        assert "p.organization_id = CAST(:organization_id AS text)" in src
        assert ":company_id IS NULL" not in src


class TestDocumentApplicationServiceTenantScope:
    """Tenant scope is mandatory on the canonical document reads.

    ``company_id`` was the accounting tenant hint used by the legacy
    document_intake queries; the endpoint now reads app.documents, whose only
    tenant key is ``tenant_id`` (bound from the session organisation), so the
    mandatory keyword argument is ``organization_id``.
    """

    def test_get_documents_requires_organization(self):
        params = inspect.signature(DocumentApplicationService.get_documents).parameters
        assert "organization_id" in params
        assert params["organization_id"].default is inspect.Parameter.empty
        assert params["organization_id"].kind is inspect.Parameter.KEYWORD_ONLY
        assert "company_id" not in params

    def test_attach_document_requires_organization(self):
        params = inspect.signature(DocumentApplicationService.attach_document).parameters
        assert "organization_id" in params
        assert params["organization_id"].default is inspect.Parameter.empty
        assert "company_id" not in params

    def test_sql_reads_canonical_tables_with_tenant_predicate(self):
        src = (REPO / "backend/application/document_application_service.py").read_text(
            encoding="utf-8"
        )
        # Canonical document model, not the retired public/accounting tables.
        assert "FROM app.documents d" in src
        assert "FROM app.document_versions dv" in src
        assert "app.deal_document_packages" in src
        assert "app.document_requirements" in src
        assert "public.documents" not in src
        assert "document_intake" not in src
        # Every canonical read is tenant-scoped explicitly.
        assert "AND d.tenant_id = CAST(:organization_id AS uuid)" in src
        assert "AND d.deleted_at IS NULL" in src

    def test_no_nullable_tenant_parameter_left(self):
        src = (REPO / "backend/application/document_application_service.py").read_text(
            encoding="utf-8"
        )
        assert ":company_id IS NULL" not in src
        assert ":organization_id IS NULL" not in src


class TestDealDocumentsRoutesRequireAuth:
    def _paths(self):
        from backend.api.routes.deal_documents import router

        app = FastAPI()
        app.include_router(router)
        # This FastAPI version wraps included routers, so read the router itself.
        paths = sorted({r.path for r in router.routes})
        return TestClient(app), paths

    def test_list_route_denies_anonymous(self):
        client, paths = self._paths()
        url = next(p for p in paths if p.endswith("/documents") and "attach" not in p)
        resp = client.get(url.replace("{deal_id}", "00000000-0000-0000-0000-000000000001"))
        assert resp.status_code in (401, 403), resp.text

    def test_attach_route_denies_anonymous(self):
        client, paths = self._paths()
        url = next(p for p in paths if p.endswith("/attach"))
        resp = client.post(
            url.replace("{deal_id}", "00000000-0000-0000-0000-000000000001"),
            json={"document_id": "00000000-0000-0000-0000-000000000002"},
        )
        assert resp.status_code in (401, 403), resp.text


class TestDealTenantOwnership:
    """Deal ownership is checked before any document read or mutation."""

    OTHER = "11111111-1111-1111-1111-111111111111"
    MINE = "22222222-2222-2222-2222-222222222222"

    def test_same_tenant_allowed(self):
        ensure_tenant_owned(self.MINE, organization_id=self.MINE, ref="deal")

    def test_cross_tenant_denied(self):
        from backend.core.exceptions import NotFoundError

        with pytest.raises(NotFoundError):
            ensure_tenant_owned(self.OTHER, organization_id=self.MINE, ref="deal")

    def test_missing_tenant_denied(self):
        from backend.core.exceptions import NotFoundError

        for value in ("", "   ", None):
            with pytest.raises(NotFoundError):
                ensure_tenant_owned(self.MINE, organization_id=value, ref="deal")

    def test_missing_deal_denied(self):
        from backend.core.exceptions import NotFoundError

        with pytest.raises(NotFoundError):
            ensure_tenant_owned(None, organization_id=self.MINE, ref="deal")

    def test_both_entry_points_enforce_ownership(self):
        src = (REPO / "backend/application/document_application_service.py").read_text(encoding="utf-8")
        assert src.count("ensure_tenant_owned(") >= 2, "both entry points call the shared guard"
        assert (REPO / "backend/application/tenant_scope.py").exists(), "guard lives in one place"
        # Ownership is proven against the canonical table, which carries its
        # own tenant column; the retired public/accounting intake tables are not
        # read at all.
        assert "FROM app.documents d" in src
        assert "AND d.tenant_id = CAST(:organization_id AS uuid)" in src
        assert "document_intake" not in src

    def test_routes_forward_organization(self):
        src = (REPO / "backend/api/routes/deal_documents.py").read_text(encoding="utf-8")
        assert src.count("organization_id=str(tenant.organization_id)") == 2
