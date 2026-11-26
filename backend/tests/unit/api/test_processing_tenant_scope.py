"""Processing-route tenant isolation (P0 audit findings).

`POST /pipelines/start/{document_id}` resolves the document through
`DocumentRepository.get(document_id)` with **no tenant predicate and no tenant
dependency** — any authenticated user can start another tenant's pipeline, and
the resulting `document.ready` event carries the *document's* organization.
These tests pin the fail-closed contract at the boundary the whole codebase
already uses: `DocumentRepository.get(document_id, organization_id=...)`.
"""

from __future__ import annotations

import asyncio
import inspect
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3].parent
LIFECYCLE = REPO / "backend/services/document_lifecycle.py"
PROCESSING = REPO / "backend/api/routes/processing.py"


def _source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestDocumentRepositoryTenantPredicate:
    def test_get_accepts_mandatory_organization_scope(self):
        src = _source(LIFECYCLE)
        start = src.index("def get(self, document_id")
        body = src[start : src.index("def ", start + 10)]
        assert "organization_id" in body, (
            "DocumentRepository.get must accept an organization_id scope"
        )
        assert "WHERE document_id = %s AND organization_id = %s" in body, (
            "the SELECT must filter by tenant, not by id alone"
        )

    def test_get_without_tenant_fails_closed(self):
        src = _source(LIFECYCLE)
        start = src.index("def get(self, document_id")
        body = src[start : src.index("def ", start + 10)]
        # keyword-only required argument + explicit fail-closed guard
        assert "*, organization_id: str" in body.split(")", 1)[0] + ")"
        assert 'raise ValueError("organization_id is required' in body


class TestProcessingRouteAuthorization:
    def test_pipeline_start_carries_tenant_scope(self):
        src = _source(PROCESSING)
        start = src.index('async def start_pipeline(')
        body = src[start : src.index("\n@router", start)]
        assert "organization_id" in body, (
            "start_pipeline must resolve the tenant before touching the document"
        )
        assert 'doc_repo.get(document_id, organization_id=' in body, (
            "document lookup must be tenant-scoped"
        )

    def test_document_ready_event_uses_scoped_document_tenant(self):
        src = _source(PROCESSING)
        assert 'getattr(doc, "organization_id", "") or ""' in src, (
            "producer tenant must come from the (tenant-scoped) document row"
        )

class TestPipelineStatusRetryScope:
    def test_status_and_retry_verify_document_tenant(self):
        src = _source(PROCESSING)
        for handler in ("async def get_pipeline_status(", "async def retry_pipeline("):
            start = src.index(handler)
            body = src[start : start + 1200]
            assert "Depends(get_accounting_tenant)" in body, f"{handler} must require a tenant"
            assert "organization_id=tenant.company_id" in body, (
                f"{handler} must verify the pipeline's document belongs to the caller"
            )
            assert "404" in body, "denial must be indistinguishable from absence"
