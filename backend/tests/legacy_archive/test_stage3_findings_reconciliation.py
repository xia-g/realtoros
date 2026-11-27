"""Stage 3 findings: HIGH-01 (deal req/timeline), MED-01 (intake rows), MED-02 (mark-ready).

DB-free: dependency wiring, mandatory tenant parameters and SQL shape.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[4]


def _src(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


class TestHigh01RequirementsTimeline:
    def test_routes_require_tenant(self):
        src = _src("backend/api/routes/promote_to_deal.py")
        for handler in ("get_deal_requirements", "get_deal_timeline"):
            start = src.index(f"async def {handler}(")
            head = src[start : start + 400]
            assert "Depends(get_accounting_tenant)" in head, handler

    def test_routes_forward_organization(self):
        src = _src("backend/api/routes/promote_to_deal.py")
        assert src.count("organization_id=str(tenant.organization_id)") >= 2

    def test_service_requires_organization(self):
        from backend.application.deal_application_service import DealApplicationService

        for method in (DealApplicationService.get_requirements, DealApplicationService.get_timeline):
            params = inspect.signature(method).parameters
            assert "organization_id" in params, method.__name__
            assert params["organization_id"].default is inspect.Parameter.empty
            assert params["organization_id"].kind is inspect.Parameter.KEYWORD_ONLY

    def test_service_checks_ownership_before_query(self):
        src = _src("backend/application/deal_application_service.py")
        for method in ("async def get_requirements(", "async def get_timeline("):
            body = src[src.index(method) : src.index(method) + 700]
            assert "ensure_tenant_owned(" in body, method
            assert body.index("ensure_tenant_owned(") < body.index("self._session.execute("), method


class TestMed01IntakeRows:
    def test_intake_rows_come_from_intake_result(self):
        src = _src("backend/application/document_application_service.py")
        assert "intake_rows = intake_result.mappings().all()" in src
        assert "intake_rows = result.mappings().all()" not in src

    def test_no_nonexistent_document_id_column(self):
        """accounting.document_intake has `id`; `document_id` does not exist there."""
        src = _src("backend/application/document_application_service.py")
        assert "COALESCE(file_name, id::text) AS title" in src, "accounting block keeps file_name; PK is id"
        block = src[src.index("FROM accounting.document_intake") :][:900]
        assert "AND id::text NOT IN (" in block


class TestMed02MarkReady:
    def test_endpoint_requires_tenant_and_session(self):
        src = _src("backend/api/routes/documents.py")
        start = src.index("async def mark_document_ready_endpoint(")
        head = src[start : start + 400]
        assert "Depends(get_accounting_tenant)" in head
        assert "Depends(get_session)" in head

    def test_ownership_proven_before_mutation(self):
        src = _src("backend/api/routes/documents.py")
        body = src[src.index("async def mark_document_ready_endpoint(") :][:2200]
        own = body.index("FROM public.document_intake")
        get_doc = body.index("repo.get(document_id)")
        mutate = body.index("mark_document_ready(doc")
        assert own < get_doc < mutate, "ownership must be established first"
        assert "organization_id = :org" in body

    def test_no_unscoped_event_possible(self):
        """The producer derives tenant from the document row, never from the caller."""
        src = _src("backend/api/routes/documents.py")
        assert '"organization_id": str(getattr(doc, "organization_id", "") or "")' in src
