"""D1.3 — Unit-тесты read projections (проекции read-side).

Покрывает: базовые SELECT'ы с разрешёнными JOIN (D1.1 §3.3), whitelist-поля
(resolver → 422 на неизвестное поле), сериализацию агрегатов в SearchItem,
default-спецификации (NotDeleted / NotArchived).

JOIN-аудит: в скомпилированном SQL разрешённые таблицы присутствуют,
запрещённые (graph_nodes, graph_edges, event_outbox) — отсутствуют.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from backend.application.query.errors import QueryValidationError
from backend.application.query.models import EntityType, SearchRequest
from backend.application.query.projections import (
    DealProjection,
    DocumentProjection,
    OrganizationProjection,
    Projection,
    WorkflowProjection,
    document_intake,
)

_FORBIDDEN = ("graph_nodes", "graph_edges", "event_outbox")


def _sql(stmt) -> str:
    """Скомпилировать SELECT в PostgreSQL-диалект с подстановкой значений."""
    return str(
        stmt.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


class TestDealProjection:
    def test_entity_type(self):
        assert DealProjection.entity_type is EntityType.DEAL

    def test_is_projection(self):
        assert issubclass(DealProjection, Projection)

    def test_base_stmt_allowed_joins(self):
        sql = _sql(DealProjection.base_stmt())
        # Разрешённые JOIN (D1.1 §3.3): properties + compliance.organization_profiles
        assert "LEFT OUTER JOIN app.properties" in sql
        assert "compliance.organization_profiles" in sql

    def test_base_stmt_forbidden_joins_absent(self):
        sql = _sql(DealProjection.base_stmt())
        for table in _FORBIDDEN:
            assert table not in sql

    def test_default_specs_not_deleted(self):
        specs = DealProjection.default_specs()
        assert len(specs) == 1
        sql = _sql(specs[0].apply(DealProjection.base_stmt()))
        assert "deals.deleted_at IS NULL" in sql

    def test_search_fields(self):
        assert DealProjection.search_fields == ("title", "description", "source")

    def test_sort_contract_whitelist(self):
        allowed = DealProjection.sort_contract.allowed_fields
        assert {"created_at", "updated_at", "price", "status"} <= allowed

    def test_resolver_known_fields(self):
        assert DealProjection.resolver("status") is not None
        assert DealProjection.resolver("organization_id") is not None

    def test_resolver_unknown_field_raises_422(self):
        with pytest.raises(QueryValidationError) as exc:
            DealProjection.resolver("nope")
        assert exc.value.status_code == 422
        assert exc.value.details["field"] == "nope"

    def test_to_item_aggregate(self):
        deal_id = uuid4()
        row = SimpleNamespace(
            id=deal_id,
            title="Квартира на Ленина",
            description="2-комнатная",
            status="verification",
            lifecycle_stage="document_review",
            deal_type="purchase",
            price=5000000,
            price_currency="RUB",
            source="import",
            organization_id=uuid4(),
            organization_name="ООО РИЭЛТ",
            property_address="ул. Ленина, 1",
            created_at=datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc),
            updated_at=datetime(2026, 8, 2, 12, 0, tzinfo=timezone.utc),
        )
        item = DealProjection.to_item(row)
        assert item.entity_type is EntityType.DEAL
        assert item.entity_id == str(deal_id)
        assert item.title == "Квартира на Ленина"
        assert item.data["organization_name"] == "ООО РИЭЛТ"
        assert item.data["property_address"] == "ул. Ленина, 1"
        assert item.data["participants"] == []

    def test_extra_specs_participant_search(self):
        request = SearchRequest(q="Иванов")
        specs = DealProjection.extra_specs(request)
        assert len(specs) == 1
        sql = _sql(specs[0].apply(DealProjection.base_stmt()))
        assert "deal_participants" in sql
        assert "clients" in sql
        assert "full_name" in sql

    def test_extra_specs_empty_q_no_spec(self):
        assert DealProjection.extra_specs(SearchRequest(q="  ")) == []


class TestDocumentProjection:
    def test_entity_type(self):
        assert DocumentProjection.entity_type is EntityType.DOCUMENT

    def test_base_stmt_reads_canonical_intake(self):
        sql = _sql(DocumentProjection.base_stmt())
        assert "document_intake" in sql
        assert "document_id" in sql

    def test_base_stmt_allowed_documents_join(self):
        sql = _sql(DocumentProjection.base_stmt())
        # Разрешённый JOIN (D1.1 §3.3): document_intake ↔ documents по identity
        assert "LEFT OUTER JOIN documents" in sql

    def test_base_stmt_forbidden_joins_absent(self):
        sql = _sql(DocumentProjection.base_stmt())
        for table in _FORBIDDEN:
            assert table not in sql

    def test_default_specs_empty(self):
        # document_intake не имеет deleted_at — обязательных фильтров нет
        assert DocumentProjection.default_specs() == ()

    def test_resolver_profile_jsonb_fields(self):
        # contract_number/buyer_name/seller_name — из profile JSONB (frozen document.ready)
        sql = _sql(
            DocumentProjection.resolver("contract_number") == "2182-НШИИ"
        )
        assert "profile" in sql
        assert "contract_number" in sql

    def test_resolver_unknown_field_raises_422(self):
        with pytest.raises(QueryValidationError):
            DocumentProjection.resolver("bad_field")

    def test_to_item_aggregate(self):
        doc_id = uuid4()
        deal_id = uuid4()
        row = SimpleNamespace(
            document_id=str(doc_id),
            organization_id=str(uuid4()),
            status="READY",
            original_filename="dogovor.pdf",
            promoted_deal_id=deal_id,
            created_at=datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc),
            updated_at=datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc),
            document_type="contract",
            deal_id=deal_id,
            file_name="dogovor.pdf",
            file_size=1024,
        )
        item = DocumentProjection.to_item(row)
        assert item.entity_type is EntityType.DOCUMENT
        assert item.entity_id == str(doc_id)
        assert item.data["document_type"] == "contract"
        assert item.data["deal_id"] == str(deal_id)
        assert item.data["promoted_deal_id"] == str(deal_id)

    def test_table_schema_public(self):
        assert document_intake.schema == "public"
        assert document_intake.name == "document_intake"


class TestOrganizationProjection:
    def test_entity_type(self):
        assert OrganizationProjection.entity_type is EntityType.ORGANIZATION

    def test_base_stmt_forbidden_joins_absent(self):
        sql = _sql(OrganizationProjection.base_stmt())
        assert "compliance.organization_profiles" in sql
        for table in _FORBIDDEN:
            assert table not in sql

    def test_default_specs_not_archived(self):
        specs = OrganizationProjection.default_specs()
        assert len(specs) == 1
        sql = _sql(specs[0].apply(OrganizationProjection.base_stmt()))
        assert "archived_at IS NULL" in sql

    def test_search_fields(self):
        assert OrganizationProjection.search_fields == ("name", "inn")

    def test_to_item_aggregate(self):
        org_id = uuid4()
        row = SimpleNamespace(
            organization_id=org_id,
            name="ООО РИЭЛТ",
            entity_type="legal",
            inn="7701234567",
            tax_regime="osn",
            has_employees=True,
            has_vat=True,
            region_code="77",
            region_system="okato",
            reporting_period="yearly",
            status="active",
            version=1,
            source="manual",
            created_at=datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc),
            updated_at=datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc),
            archived_at=None,
        )
        item = OrganizationProjection.to_item(row)
        assert item.entity_type is EntityType.ORGANIZATION
        assert item.entity_id == str(org_id)
        assert item.data["inn"] == "7701234567"
        assert item.data["archived_at"] is None


class TestWorkflowProjection:
    def test_entity_type(self):
        assert WorkflowProjection.entity_type is EntityType.WORKFLOW

    def test_base_stmt_allowed_deals_join(self):
        sql = _sql(WorkflowProjection.base_stmt())
        assert "deal_workflows" in sql
        assert "LEFT OUTER JOIN app.deals" in sql

    def test_base_stmt_forbidden_joins_absent(self):
        sql = _sql(WorkflowProjection.base_stmt())
        for table in _FORBIDDEN:
            assert table not in sql

    def test_base_stmt_no_checkpoint_row_multiply(self):
        # checkpoints/slas НЕ в основном SELECT (1:N умножил бы COUNT)
        sql = _sql(WorkflowProjection.base_stmt())
        assert "deal_checkpoints" not in sql.split("FROM")[1]
        assert "deal_slas" not in sql.split("FROM")[1]

    def test_default_specs_not_deleted(self):
        specs = WorkflowProjection.default_specs()
        assert len(specs) == 1
        sql = _sql(specs[0].apply(WorkflowProjection.base_stmt()))
        assert "deal_workflows.deleted_at IS NULL" in sql

    def test_sort_contract_includes_due_date(self):
        assert "due_date" in WorkflowProjection.sort_contract.allowed_fields
        assert "stage" in WorkflowProjection.sort_contract.allowed_fields

    def test_due_date_sort_subquery(self):
        # resolve через scalar-подзапрос MIN(due_date) — без JOIN к deal_slas
        stmt = WorkflowProjection.base_stmt().order_by(
            WorkflowProjection.resolver("due_date")
        )
        sql = _sql(stmt)
        assert "app.deal_slas" in sql
        assert "min(app.deal_slas.due_date)" in sql
        # Scalar subquery, not a join on the projection.
        assert "JOIN app.deal_slas" not in sql

    def test_to_item_aggregate(self):
        wf_id = uuid4()
        deal_id = uuid4()
        row = SimpleNamespace(
            workflow_id=wf_id,
            deal_id=deal_id,
            workflow_type="SALE_APARTMENT",
            stage="SIGNING",
            status="active",
            started_at=datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc),
            completed_at=None,
            created_at=datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc),
            deal_title="Квартира на Ленина",
            organization_id=uuid4(),
        )
        item = WorkflowProjection.to_item(row)
        assert item.entity_type is EntityType.WORKFLOW
        assert item.entity_id == str(wf_id)
        assert item.data["stage"] == "SIGNING"
        assert item.data["checkpoints"] == {"total": 0, "completed": 0}
        assert item.data["sla"] is None


class TestSerialization:
    def test_date_iso(self):
        from backend.application.query.projections import _iso

        assert _iso(datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc)) == "2026-08-01T12:00:00+00:00"
        assert _iso(date(2026, 8, 1)) == "2026-08-01"
        assert _iso(None) is None
