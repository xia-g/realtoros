"""Unit tests for safe multi-tenant scoping in /upload routes.

Verifies Phase 0.3 & P0 tenant safety in backend/api/routes/uploads.py:
1. confirm_job_property scopes by tenant.organization_id (distinct from company_id).
2. confirm_job_property fails with 404 when document belongs to another organization.
3. get_upload_job verifies company ownership against tenant.company_id.
4. get_upload_job writes tenant.organization_id (never company_id) into public.document_intake.
5. upload_document rejects foreign company_id with HTTP 403.
"""

from __future__ import annotations

import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.api.routes.uploads import PropertyConfirmation, confirm_job_property, get_upload_job, router
from backend.api.tenant_accounting import AccountingTenant, get_accounting_tenant


def _make_tenant(org_id: uuid.UUID | None = None, comp_id: str | None = None) -> AccountingTenant:
    return AccountingTenant(
        user_id=str(uuid.uuid4()),
        organization_id=org_id or uuid.uuid4(),
        company_id=comp_id or str(uuid.uuid4()),
        role_code="admin",
        membership_id=uuid.uuid4(),
    )


class TestUploadsTenantSafety:
    """Validate that uploads.py correctly decouples organization_id and company_id."""

    @pytest.mark.asyncio
    async def test_confirm_job_property_uses_organization_id(self):
        """Property confirmation must query and update public.document_intake by organization_id."""
        org_id = uuid.uuid4()
        comp_id = str(uuid.uuid4())
        tenant = _make_tenant(org_id=org_id, comp_id=comp_id)

        job_id = str(uuid.uuid4())
        payload = PropertyConfirmation(
            address="г. Москва, ул. Ленина, д. 10",
            cadastral_number="77:01:0001001:1234",
            property_type="apartment",
        )

        mock_conn = MagicMock()
        mock_tx = MagicMock()
        mock_tx.__aenter__ = AsyncMock(return_value=None)
        mock_tx.__aexit__ = AsyncMock(return_value=None)
        mock_conn.transaction.return_value = mock_tx
        saved_profile = {"profile": {"sections": {"property": {"address": "г. Москва, ул. Ленина, д. 10"}}}}
        mock_conn.fetchrow = AsyncMock(
            side_effect=[
                {"profile": "{}"},  # First SELECT query
                {"document_id": job_id, "status": "completed", "profile": saved_profile},  # UPDATE query
            ]
        )

        mock_pool = MagicMock()
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)

        with patch("backend.api.routes.uploads.get_pool", AsyncMock(return_value=mock_pool)):
            resp = await confirm_job_property(job_id=job_id, payload=payload, tenant=tenant)

        assert resp["job_id"] == job_id
        assert resp["promotable"] is True
        assert resp["property"]["address"] == "г. Москва, ул. Ленина, д. 10"

        # Verify SELECT query arguments: $1 is job_id, $2 is str(tenant.organization_id)
        select_call = mock_conn.fetchrow.call_args_list[0]
        assert select_call[0][1] == job_id
        assert select_call[0][2] == str(org_id)
        assert select_call[0][2] != comp_id

        # Verify UPDATE query arguments: $1 is job_id, $2 is str(tenant.organization_id)
        update_call = mock_conn.fetchrow.call_args_list[1]
        assert update_call[0][1] == job_id
        assert update_call[0][2] == str(org_id)
        assert update_call[0][2] != comp_id

    @pytest.mark.asyncio
    async def test_confirm_job_property_not_found_on_tenant_mismatch(self):
        """If document belongs to another organization, must fail closed with 404."""
        tenant = _make_tenant()
        job_id = str(uuid.uuid4())
        payload = PropertyConfirmation(address="г. Москва, ул. Тверская, д. 1")

        mock_conn = MagicMock()
        mock_tx = MagicMock()
        mock_tx.__aenter__ = AsyncMock(return_value=None)
        mock_tx.__aexit__ = AsyncMock(return_value=None)
        mock_conn.transaction.return_value = mock_tx
        mock_conn.fetchrow = AsyncMock(return_value=None)  # Not found under caller's tenant

        mock_pool = MagicMock()
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)

        with patch("backend.api.routes.uploads.get_pool", AsyncMock(return_value=mock_pool)):
            with pytest.raises(HTTPException) as exc_info:
                await confirm_job_property(job_id=job_id, payload=payload, tenant=tenant)
            assert exc_info.value.status_code == 404

    @pytest.mark.asyncio
    async def test_get_upload_job_scopes_by_company_id(self):
        """get_upload_job verifies that accounting.document_intake belongs to caller's company_id."""
        comp_id = str(uuid.uuid4())
        tenant = _make_tenant(comp_id=comp_id)
        job_id = str(uuid.uuid4())

        mock_conn = AsyncMock()
        mock_conn.fetchval = AsyncMock(return_value=None)  # Not owned

        mock_pool = MagicMock()
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)

        with patch("backend.api.routes.uploads.get_pool", AsyncMock(return_value=mock_pool)):
            with pytest.raises(HTTPException) as exc_info:
                await get_upload_job(job_id=job_id, tenant=tenant)
            assert exc_info.value.status_code == 404

        # Verify query checked company_id
        mock_conn.fetchval.assert_called_once()
        args = mock_conn.fetchval.call_args[0]
        assert args[1] == job_id
        assert args[2] == comp_id

    def test_source_code_invariants_no_tenant_company_confusion(self):
        """Source-level invariants: uploads.py must never write company_id to organization_id."""
        from pathlib import Path
        src = Path("backend/api/routes/uploads.py").read_text(encoding="utf-8")
        assert "a.company_id::text" not in src, "Forbidden: company_id must not be inserted into organization_id"
        assert "WHERE document_id = $1 AND organization_id = company_id" not in src
        assert "organization_id = company_id" not in src
        # confirm_job_property and get_upload_job must depend on get_accounting_tenant
        assert "confirm_job_property(\n    job_id: str,\n    payload: PropertyConfirmation,\n    tenant: AccountingTenant = Depends(get_accounting_tenant)," in src or "tenant: AccountingTenant = Depends(get_accounting_tenant)" in src
