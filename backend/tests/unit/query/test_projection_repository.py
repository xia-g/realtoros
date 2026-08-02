"""D1.3 — Unit-тесты ProjectionRepository (read-only).

Покрывает: search() = COUNT + SELECT (B4-пагинация {items,total,limit,offset}),
фильтры/поиск/сортировку через D1.2 спецификации, whitelist-поля (422 на
неизвестное поле/сортировку), батч-догрузку 1:N агрегатов (участники,
checkpoints, SLA) без N+1, read-only (I15: нет commit/flush/add).

JOIN-аудит: только разрешённые JOIN (D1.1 §3.3); запрещённые таблицы
(graph_nodes, graph_edges, event_outbox) отсутствуют в SQL.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from backend.application.query.errors import QueryValidationError
from backend.application.query.models import (
    EntityType,
    Filter,
    FilterOperator,
    FilterSet,
    PageSpec,
    SearchRequest,
    SortDirection,
    SortSpec,
)
from backend.application.query.projection_repository import (
    DealProjectionRepository,
    DocumentProjectionRepository,
    OrganizationProjectionRepository,
    ProjectionRepository,
    WorkflowProjectionRepository,
)

_FORBIDDEN = ("graph_nodes", "graph_edges", "event_outbox")


def _sql(stmt) -> str:
    return str(
        stmt.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


def _session_with(*execute_results) -> AsyncMock:
    """AsyncMock-сессия с последовательными результатами session.execute."""
    session = AsyncMock()
    session.execute = AsyncMock(side_effect=list(execute_results))
    return session


def _count_result(total: int) -> MagicMock:
    result = MagicMock()
    result.scalar_one.return_value = total
    return result


def _rows_result(*rows) -> MagicMock:
    result = MagicMock()
    result.all.return_value = list(rows)
    return result


# ═══════════════════════════════════════════════════════════════════
# Общий контракт search()
# ═══════════════════════════════════════════════════════════════════


class TestSearchContract:
    @pytest.mark.asyncio
    async def test_search_returns_b4_result(self):
        session = _session_with(_count_result(2), _rows_result())
        repo = OrganizationProjectionRepository(session)
        result = await repo.search(SearchRequest())
        assert result.total == 2
        assert result.limit == 20
        assert result.offset == 0
        assert result.items == []

    @pytest.mark.asyncio
    async def test_search_count_then_select_order(self):
        """COUNT выполняется до SELECT; оба запроса — SELECT (read-only I15)."""
        session = _session_with(_count_result(1), _rows_result())
        repo = OrganizationProjectionRepository(session)
        await repo.search(SearchRequest())

        assert session.execute.await_count == 2
        count_sql = _sql(session.execute.call_args_list[0].args[0]).lower()
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert count_sql.strip().startswith("select count")
        assert select_sql.strip().upper().startswith("SELECT")

    @pytest.mark.asyncio
    async def test_search_is_read_only_no_commit(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = OrganizationProjectionRepository(session)
        await repo.search(SearchRequest())
        session.commit.assert_not_awaited()
        session.flush.assert_not_awaited()
        session.add.assert_not_called()

    @pytest.mark.asyncio
    async def test_search_pagination_limit_offset(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = OrganizationProjectionRepository(session)
        await repo.search(SearchRequest(page=PageSpec(limit=5, offset=10)))
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "LIMIT 5" in select_sql
        assert "OFFSET 10" in select_sql

    @pytest.mark.asyncio
    async def test_search_default_sort_id_tiebreak(self):
        """Детерминизм P8: default created_at DESC + id ASC tie-break."""
        session = _session_with(_count_result(0), _rows_result())
        repo = OrganizationProjectionRepository(session)
        await repo.search(SearchRequest())
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "ORDER BY compliance.organization_profiles.created_at DESC" in select_sql
        assert "compliance.organization_profiles.organization_id ASC" in select_sql

    @pytest.mark.asyncio
    async def test_search_custom_sort_whitelist(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = OrganizationProjectionRepository(session)
        await repo.search(
            SearchRequest(sort=SortSpec(field="name", direction=SortDirection.ASC))
        )
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "ORDER BY compliance.organization_profiles.name ASC" in select_sql

    @pytest.mark.asyncio
    async def test_search_unknown_sort_raises_422(self):
        session = _session_with(_count_result(0))
        repo = OrganizationProjectionRepository(session)
        with pytest.raises(QueryValidationError) as exc:
            await repo.search(SearchRequest(sort=SortSpec(field="zzz")))
        assert exc.value.status_code == 422

    @pytest.mark.asyncio
    async def test_search_unknown_filter_field_raises_422(self):
        session = _session_with(_count_result(0))
        repo = OrganizationProjectionRepository(session)
        with pytest.raises(QueryValidationError) as exc:
            await repo.search(
                SearchRequest(
                    filters=FilterSet(
                        (Filter("zzz", FilterOperator.EQ, "x"),)
                    )
                )
            )
        assert exc.value.status_code == 422
        assert "zzz" in exc.value.details["field"]

    @pytest.mark.asyncio
    async def test_entity_type_is_projection_repository(self):
        for repo_cls, et in [
            (DealProjectionRepository, EntityType.DEAL),
            (DocumentProjectionRepository, EntityType.DOCUMENT),
            (OrganizationProjectionRepository, EntityType.ORGANIZATION),
            (WorkflowProjectionRepository, EntityType.WORKFLOW),
        ]:
            assert repo_cls.projection.entity_type is et
            assert issubclass(repo_cls, ProjectionRepository)


# ═══════════════════════════════════════════════════════════════════
# Deal — фильтры, поиск, participants
# ═══════════════════════════════════════════════════════════════════


class TestDealProjectionRepository:
    @pytest.mark.asyncio
    async def test_status_filter(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = DealProjectionRepository(session)
        await repo.search(
            SearchRequest(filters=FilterSet((Filter("status", FilterOperator.EQ, "verification"),)))
        )
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "deals.status = 'verification'" in select_sql

    @pytest.mark.asyncio
    async def test_org_scope_filter_in(self):
        org_id = uuid4()
        session = _session_with(_count_result(0), _rows_result())
        repo = DealProjectionRepository(session)
        await repo.search(
            SearchRequest(
                filters=FilterSet(
                    (Filter("organization_id", FilterOperator.IN, [org_id]),)
                )
            )
        )
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "deals.organization_id IN" in select_sql

    @pytest.mark.asyncio
    async def test_text_search_q(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = DealProjectionRepository(session)
        await repo.search(SearchRequest(q="иванов"))
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        # OR по title/description/source (B4 SearchSpec) + участники (EXISTS)
        assert "ILIKE" in select_sql
        assert "deal_participants" in select_sql

    @pytest.mark.asyncio
    async def test_participants_batch_load(self):
        deal_id = uuid4()
        row = SimpleNamespace(
            id=deal_id,
            title="Deal",
            description=None,
            status="initiated",
            lifecycle_stage="deal_candidate",
            deal_type="purchase",
            price=1000,
            price_currency="RUB",
            source="other",
            organization_id=None,
            organization_name=None,
            property_address=None,
            created_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
            updated_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
        )
        participant = SimpleNamespace(
            deal_id=deal_id, full_name="Иванов Иван", role="buyer"
        )
        session = _session_with(
            _count_result(1),
            _rows_result(row),
            _rows_result(participant),
        )
        repo = DealProjectionRepository(session)
        result = await repo.search(SearchRequest())

        assert len(result.items) == 1
        assert result.items[0].data["participants"] == [
            {"full_name": "Иванов Иван", "role": "buyer"}
        ]
        # Ровно 3 execute: COUNT + SELECT + один батч participants (не N+1)
        assert session.execute.await_count == 3

    @pytest.mark.asyncio
    async def test_forbidden_joins_absent(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = DealProjectionRepository(session)
        await repo.search(SearchRequest())
        for i in range(2):
            sql = _sql(session.execute.call_args_list[i].args[0])
            for table in _FORBIDDEN:
                assert table not in sql


# ═══════════════════════════════════════════════════════════════════
# Document — profile JSONB-фильтры, JOIN documents
# ═══════════════════════════════════════════════════════════════════


class TestDocumentProjectionRepository:
    @pytest.mark.asyncio
    async def test_contract_number_filter_profile_jsonb(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = DocumentProjectionRepository(session)
        await repo.search(
            SearchRequest(
                filters=FilterSet(
                    (Filter("contract_number", FilterOperator.ILIKE, "2182"),)
                )
            )
        )
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "document_intake.profile" in select_sql
        assert "contract_number" in select_sql
        assert "ILIKE" in select_sql

    @pytest.mark.asyncio
    async def test_status_filter(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = DocumentProjectionRepository(session)
        await repo.search(
            SearchRequest(filters=FilterSet((Filter("status", FilterOperator.EQ, "READY"),)))
        )
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "document_intake.status = 'READY'" in select_sql

    @pytest.mark.asyncio
    async def test_documents_join_present(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = DocumentProjectionRepository(session)
        await repo.search(SearchRequest())
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "LEFT OUTER JOIN documents" in select_sql
        for table in _FORBIDDEN:
            assert table not in select_sql

    @pytest.mark.asyncio
    async def test_to_item_via_search(self):
        doc_id = uuid4()
        row = SimpleNamespace(
            document_id=str(doc_id),
            organization_id=str(uuid4()),
            status="READY",
            original_filename="dogovor.pdf",
            promoted_deal_id=None,
            created_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
            updated_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
            document_type="contract",
            deal_id=None,
            file_name="dogovor.pdf",
            file_size=42,
        )
        session = _session_with(_count_result(1), _rows_result(row))
        repo = DocumentProjectionRepository(session)
        result = await repo.search(SearchRequest())
        assert result.items[0].entity_type is EntityType.DOCUMENT
        assert result.items[0].entity_id == str(doc_id)
        assert result.items[0].data["file_size"] == 42
        # 2 execute: COUNT + SELECT (1:1 JOIN, enrich не нужен)
        assert session.execute.await_count == 2


# ═══════════════════════════════════════════════════════════════════
# Organization — фильтры, поиск
# ═══════════════════════════════════════════════════════════════════


class TestOrganizationProjectionRepository:
    @pytest.mark.asyncio
    async def test_name_ilike_filter(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = OrganizationProjectionRepository(session)
        await repo.search(
            SearchRequest(filters=FilterSet((Filter("name", FilterOperator.ILIKE, "риэлт"),)))
        )
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "name ILIKE" in select_sql

    @pytest.mark.asyncio
    async def test_inn_eq_filter(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = OrganizationProjectionRepository(session)
        await repo.search(
            SearchRequest(filters=FilterSet((Filter("inn", FilterOperator.EQ, "7701234567"),)))
        )
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "inn = '7701234567'" in select_sql

    @pytest.mark.asyncio
    async def test_date_range_gte_lte(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = OrganizationProjectionRepository(session)
        await repo.search(
            SearchRequest(
                filters=FilterSet(
                    (
                        Filter("created_at", FilterOperator.GTE, datetime(2026, 1, 1)),
                        Filter("created_at", FilterOperator.LTE, datetime(2026, 12, 31)),
                    )
                )
            )
        )
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "created_at >= " in select_sql
        assert "created_at <= " in select_sql

    @pytest.mark.asyncio
    async def test_archived_hidden_by_default(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = OrganizationProjectionRepository(session)
        await repo.search(SearchRequest())
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "archived_at IS NULL" in select_sql


# ═══════════════════════════════════════════════════════════════════
# Workflow — checkpoints/SLA батч, org-scope, due_date sort
# ═══════════════════════════════════════════════════════════════════


class TestWorkflowProjectionRepository:
    def _wf_row(self):
        return SimpleNamespace(
            workflow_id=uuid4(),
            deal_id=uuid4(),
            workflow_type="SALE_APARTMENT",
            stage="SIGNING",
            status="active",
            started_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
            completed_at=None,
            created_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
            deal_title="Квартира",
            organization_id=uuid4(),
        )

    @pytest.mark.asyncio
    async def test_checkpoints_sla_batch_load(self):
        row = self._wf_row()
        cp = SimpleNamespace(deal_id=row.deal_id, total=3, completed=1)
        sla = SimpleNamespace(deal_id=row.deal_id, due_date=date(2026, 9, 1), status="active")
        session = _session_with(
            _count_result(1),
            _rows_result(row),
            _rows_result(cp),
            _rows_result(sla),
        )
        repo = WorkflowProjectionRepository(session)
        result = await repo.search(SearchRequest())

        assert result.items[0].data["checkpoints"] == {"total": 3, "completed": 1}
        assert result.items[0].data["sla"] == {"due_date": "2026-09-01", "status": "active"}
        # COUNT + SELECT + checkpoints + SLA = 4 execute (не N+1)
        assert session.execute.await_count == 4

    @pytest.mark.asyncio
    async def test_org_scope_via_deals_join(self):
        org_id = uuid4()
        session = _session_with(_count_result(0), _rows_result())
        repo = WorkflowProjectionRepository(session)
        await repo.search(
            SearchRequest(
                filters=FilterSet(
                    (Filter("organization_id", FilterOperator.IN, [org_id]),)
                )
            )
        )
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "deals.organization_id IN" in select_sql

    @pytest.mark.asyncio
    async def test_stage_filter(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = WorkflowProjectionRepository(session)
        await repo.search(
            SearchRequest(filters=FilterSet((Filter("stage", FilterOperator.EQ, "SIGNING"),)))
        )
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "deal_workflows.current_stage = 'SIGNING'" in select_sql

    @pytest.mark.asyncio
    async def test_due_date_sort(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = WorkflowProjectionRepository(session)
        await repo.search(SearchRequest(sort=SortSpec(field="due_date")))
        select_sql = _sql(session.execute.call_args_list[1].args[0])
        assert "deal_slas" in select_sql  # scalar-подзапрос MIN(due_date)
        assert "ORDER BY" in select_sql

    @pytest.mark.asyncio
    async def test_forbidden_joins_absent(self):
        session = _session_with(_count_result(0), _rows_result())
        repo = WorkflowProjectionRepository(session)
        await repo.search(SearchRequest())
        for i in range(2):
            sql = _sql(session.execute.call_args_list[i].args[0])
            for table in _FORBIDDEN:
                assert table not in sql
