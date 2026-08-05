"""D2.2 — Knowledge Query Model: unit tests.

Проверяются (D2.2 contract):
- валидация: пустой subject/query, жёсткие границы depth/limit/page,
  cursor vs page-based пагинация, временной диапазон, organization scope,
  неподдерживаемые типы;
- immutability (frozen dataclasses);
- serialization round-trip (to_dict / from_dict);
- детерминированная сортировка + tie-breaker (P8);
- partial-result metadata;
- отсутствие зависимостей от routers/repositories (source-level audit).
"""

from __future__ import annotations

import ast
import inspect
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import pytest

from backend.application.knowledge import (
    ConfidenceThreshold,
    EntityReference,
    ExplainabilityQuery,
    ExplanationResult,
    KNOWN_EDGE_TYPES,
    KnowledgeCursor,
    KnowledgeQueryValidationError,
    KnowledgeSearchQuery,
    KnowledgeSearchResult,
    KnowledgeSubject,
    PartialResultMetadata,
    ProvenanceQuery,
    ProvenanceResult,
    RelationQuery,
    RelationResult,
    SortOrder,
    SourceReference,
    SubjectType,
    TemporalRange,
    TimelineQuery,
    TimelineResult,
    TraversalLimit,
    validate_query_object,
    with_tie_breaker,
)

ORG_ID = uuid4()
ENTITY_ID = uuid4()


def make_subject(subject_type: SubjectType = SubjectType.DEAL) -> KnowledgeSubject:
    return KnowledgeSubject(entity_id=ENTITY_ID, subject_type=subject_type)


# ═══════════════════════════════════════════════════════════════════
# SubjectType / SortOrder
# ═══════════════════════════════════════════════════════════════════


class TestSubjectType:
    def test_all_five_types(self) -> None:
        assert set(SubjectType) == {
            SubjectType.DEAL,
            SubjectType.DOCUMENT,
            SubjectType.ORGANIZATION,
            SubjectType.WORKFLOW,
            SubjectType.ENTITY,
        }

    def test_values(self) -> None:
        assert SubjectType.DEAL.value == "deal"
        assert SubjectType.DOCUMENT.value == "document"
        assert SubjectType.ORGANIZATION.value == "organization"
        assert SubjectType.WORKFLOW.value == "workflow"
        assert SubjectType.ENTITY.value == "entity"

    def test_unsupported_value_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            KnowledgeSubject(entity_id=ENTITY_ID, subject_type="taxpayer")


class TestSortOrder:
    def test_values(self) -> None:
        assert SortOrder.ASC.value == "asc"
        assert SortOrder.DESC.value == "desc"


# ═══════════════════════════════════════════════════════════════════
# Value Objects
# ═══════════════════════════════════════════════════════════════════


class TestKnowledgeSubject:
    def test_default_resolved_identity(self) -> None:
        subject = KnowledgeSubject(entity_id=ENTITY_ID, subject_type=SubjectType.DEAL)
        assert subject.resolved_identity == str(ENTITY_ID)

    def test_coerces_str_uuid_and_type(self) -> None:
        subject = KnowledgeSubject(entity_id=str(ENTITY_ID), subject_type="deal")
        assert subject.entity_id == ENTITY_ID
        assert subject.subject_type is SubjectType.DEAL

    def test_empty_entity_id_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            KnowledgeSubject(entity_id=None, subject_type=SubjectType.DEAL)  # type: ignore[arg-type]

    def test_invalid_uuid_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            KnowledgeSubject(entity_id="not-a-uuid", subject_type=SubjectType.DEAL)

    def test_round_trip(self) -> None:
        subject = KnowledgeSubject(
            entity_id=ENTITY_ID, subject_type=SubjectType.ORGANIZATION, resolved_identity="ООО Ромашка"
        )
        restored = KnowledgeSubject.from_dict(subject.to_dict())
        assert restored == subject

    def test_frozen(self) -> None:
        subject = make_subject()
        with pytest.raises(Exception):
            subject.entity_id = uuid4()  # type: ignore[misc]


class TestEntityReference:
    def test_round_trip(self) -> None:
        ref = EntityReference(entity_id=ENTITY_ID, subject_type=SubjectType.WORKFLOW)
        assert EntityReference.from_dict(ref.to_dict()) == ref

    def test_empty_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            EntityReference(entity_id=None, subject_type=SubjectType.DEAL)  # type: ignore[arg-type]

    def test_frozen(self) -> None:
        ref = EntityReference(entity_id=ENTITY_ID, subject_type=SubjectType.DEAL)
        with pytest.raises(Exception):
            ref.resolved_identity = "hack"  # type: ignore[misc]


class TestSourceReference:
    def test_round_trip(self) -> None:
        ref = SourceReference(
            source_document_id=uuid4(), source_event_id=uuid4(), source_name="ДКП от 01.08"
        )
        assert SourceReference.from_dict(ref.to_dict()) == ref

    def test_coerces_str_uuid(self) -> None:
        doc_id = uuid4()
        ref = SourceReference(source_document_id=str(doc_id))
        assert ref.source_document_id == doc_id

    def test_all_none_ok(self) -> None:
        assert SourceReference().to_dict() == {
            "source_document_id": None,
            "source_event_id": None,
            "source_name": None,
        }


class TestTemporalRange:
    def test_valid_range(self) -> None:
        rng = TemporalRange(start=datetime(2026, 1, 1), end=datetime(2026, 12, 31))
        assert rng.start == datetime(2026, 1, 1)

    def test_start_after_end_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            TemporalRange(start=datetime(2026, 6, 1), end=datetime(2026, 1, 1))

    def test_iso_strings_coerced(self) -> None:
        rng = TemporalRange(start="2026-01-01T00:00:00", end="2026-12-31T00:00:00")
        assert rng.start == datetime(2026, 1, 1)

    def test_round_trip(self) -> None:
        rng = TemporalRange(start=datetime(2026, 1, 1), end=datetime(2026, 12, 31), inclusive_end=False)
        assert TemporalRange.from_dict(rng.to_dict()) == rng

    def test_open_range_allowed(self) -> None:
        assert TemporalRange(start=datetime(2026, 1, 1)).end is None


class TestTraversalLimit:
    def test_bounds(self) -> None:
        assert TraversalLimit(max_depth=6).max_depth == 6
        assert TraversalLimit(max_depth=0, default_depth=0).max_depth == 0

    @pytest.mark.parametrize("max_depth", [-1, 7, 100])
    def test_out_of_bounds_rejected(self, max_depth: int) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            TraversalLimit(max_depth=max_depth)

    def test_default_depth_must_not_exceed_max(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            TraversalLimit(max_depth=2, default_depth=3)

    def test_round_trip(self) -> None:
        limit = TraversalLimit(max_depth=4, default_depth=2)
        assert TraversalLimit.from_dict(limit.to_dict()) == limit


class TestKnowledgeCursor:
    def test_unique_ids_by_default(self) -> None:
        assert KnowledgeCursor().cursor_id != KnowledgeCursor().cursor_id

    def test_round_trip(self) -> None:
        cursor = KnowledgeCursor(page_token="read-state-42")
        restored = KnowledgeCursor.from_dict(cursor.to_dict())
        assert restored == cursor
        assert restored.page_token == "read-state-42"

    def test_empty_page_token_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            KnowledgeCursor(page_token="   ")


class TestConfidenceThreshold:
    def test_bounds(self) -> None:
        assert ConfidenceThreshold(min_confidence=0.0).min_confidence == 0.0
        assert ConfidenceThreshold(min_confidence=1.0).min_confidence == 1.0

    @pytest.mark.parametrize("value", [-0.1, 1.5, "high"])
    def test_out_of_bounds_rejected(self, value) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            ConfidenceThreshold(min_confidence=value)  # type: ignore[arg-type]

    def test_round_trip(self) -> None:
        threshold = ConfidenceThreshold(min_confidence=0.8)
        assert ConfidenceThreshold.from_dict(threshold.to_dict()) == threshold


# ═══════════════════════════════════════════════════════════════════
# Determinism: стабильная сортировка + tie-breaker (P8)
# ═══════════════════════════════════════════════════════════════════


class TestTieBreaker:
    def test_tie_breaker_appended(self) -> None:
        sort = with_tie_breaker([("relevance", SortOrder.DESC)])
        assert sort == (("relevance", SortOrder.DESC), ("entity_id", SortOrder.ASC))

    def test_not_duplicated_when_present(self) -> None:
        sort = with_tie_breaker([("entity_id", SortOrder.DESC)])
        assert sort == (("entity_id", SortOrder.DESC),)

    def test_stable_order_preserved(self) -> None:
        sort = with_tie_breaker(
            [("confidence", SortOrder.DESC), ("created_at", SortOrder.ASC)]
        )
        assert sort == (
            ("confidence", SortOrder.DESC),
            ("created_at", SortOrder.ASC),
            ("entity_id", SortOrder.ASC),
        )


# ═══════════════════════════════════════════════════════════════════
# KnowledgeSearchQuery
# ═══════════════════════════════════════════════════════════════════


class TestKnowledgeSearchQuery:
    def test_valid(self) -> None:
        query = KnowledgeSearchQuery(
            subject=make_subject(), query="иванов", organization_id=ORG_ID, correlation_id="c1"
        )
        assert query.query == "иванов"
        assert query.page == 1
        assert query.page_size == 20
        assert query.organization_id == ORG_ID

    def test_empty_query_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            KnowledgeSearchQuery(subject=make_subject(), query="", organization_id=ORG_ID)

    def test_whitespace_query_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            KnowledgeSearchQuery(subject=make_subject(), query="   ", organization_id=ORG_ID)

    def test_empty_subject_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            KnowledgeSearchQuery(subject=None, query="иванов", organization_id=ORG_ID)  # type: ignore[arg-type]

    def test_organization_scope_required(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError, match="organization"):
            KnowledgeSearchQuery(subject=make_subject(), query="иванов", organization_id=None)  # type: ignore[arg-type]

    def test_query_stripped(self) -> None:
        query = KnowledgeSearchQuery(
            subject=make_subject(), query="  иванов  ", organization_id=ORG_ID, correlation_id="c1"
        )
        assert query.query == "иванов"

    def test_page_bounds(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            KnowledgeSearchQuery(subject=make_subject(), query="x", organization_id=ORG_ID, page=0)
        with pytest.raises(KnowledgeQueryValidationError):
            KnowledgeSearchQuery(subject=make_subject(), query="x", organization_id=ORG_ID, page=1001)

    def test_page_size_bounds(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            KnowledgeSearchQuery(subject=make_subject(), query="x", organization_id=ORG_ID, page_size=0)
        with pytest.raises(KnowledgeQueryValidationError):
            KnowledgeSearchQuery(subject=make_subject(), query="x", organization_id=ORG_ID, page_size=101)

    def test_cursor_incompatible_with_page(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError, match="cursor"):
            KnowledgeSearchQuery(
                subject=make_subject(),
                query="x",
                organization_id=ORG_ID,
                cursor=KnowledgeCursor(),
                page=2,
            )

    def test_cursor_incompatible_with_page_size(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError, match="cursor"):
            KnowledgeSearchQuery(
                subject=make_subject(),
                query="x",
                organization_id=ORG_ID,
                cursor=KnowledgeCursor(),
                page_size=50,
            )

    def test_cursor_alone_allowed(self) -> None:
        cursor = KnowledgeCursor(page_token="pos:42")
        query = KnowledgeSearchQuery(
            subject=make_subject(), query="x", organization_id=ORG_ID, cursor=cursor, correlation_id="c2"
        )
        assert query.cursor == cursor
        assert query.page is None
        assert query.page_size is None

    def test_sort_normalized_with_tie_breaker(self) -> None:
        query = KnowledgeSearchQuery(
            subject=make_subject(),
            query="x",
            organization_id=ORG_ID,
            sort=[("relevance", "desc")],
            correlation_id="c3",
        )
        assert query.sort == (("relevance", SortOrder.DESC), ("entity_id", SortOrder.ASC))

    def test_sort_dict_form_supported(self) -> None:
        query = KnowledgeSearchQuery(
            subject=make_subject(),
            query="x",
            organization_id=ORG_ID,
            sort={"confidence": "asc"},
            correlation_id="c4",
        )
        assert query.sort == (("confidence", SortOrder.ASC), ("entity_id", SortOrder.ASC))

    def test_unsupported_sort_direction_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError, match="unsupported sort.direction"):
            KnowledgeSearchQuery(
                subject=make_subject(), query="x", organization_id=ORG_ID, sort=[("relevance", "up")]  # type: ignore[list-item]
            )

    def test_round_trip(self) -> None:
        query = KnowledgeSearchQuery(
            subject=make_subject(),
            query="иванов",
            organization_id=ORG_ID,
            filters={"status": "active"},
            sort=[("relevance", SortOrder.DESC)],
            correlation_id="c5",
        )
        restored = KnowledgeSearchQuery.from_dict(query.to_dict())
        assert restored == query

    def test_round_trip_with_cursor(self) -> None:
        query = KnowledgeSearchQuery(
            subject=make_subject(),
            query="x",
            organization_id=ORG_ID,
            cursor=KnowledgeCursor(page_token="pos:7"),
            correlation_id="c6",
        )
        restored = KnowledgeSearchQuery.from_dict(query.to_dict())
        assert restored == query
        assert restored.cursor is not None
        assert restored.cursor.page_token == "pos:7"

    def test_frozen(self) -> None:
        query = KnowledgeSearchQuery(
            subject=make_subject(), query="x", organization_id=ORG_ID, correlation_id="c7"
        )
        with pytest.raises(Exception):
            query.query = "hacked"  # type: ignore[misc]


# ═══════════════════════════════════════════════════════════════════
# RelationQuery
# ═══════════════════════════════════════════════════════════════════


class TestRelationQuery:
    def test_valid(self) -> None:
        query = RelationQuery(
            source=make_subject(),
            target=KnowledgeSubject(entity_id=uuid4(), subject_type=SubjectType.DOCUMENT),
            organization_id=ORG_ID,
            depth=2,
            edge_types=["SAME_AS", "references"],
            confidence=0.6,
            limit=50,
        )
        assert query.edge_types == ("SAME_AS", "REFERENCES")
        assert query.confidence == ConfidenceThreshold(min_confidence=0.6)

    def test_empty_source_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            RelationQuery(source=None, organization_id=ORG_ID)  # type: ignore[arg-type]

    def test_organization_scope_required(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError, match="organization"):
            RelationQuery(source=make_subject(), organization_id=None)  # type: ignore[arg-type]

    @pytest.mark.parametrize("depth", [-1, 7, 10])
    def test_depth_out_of_bounds_rejected(self, depth: int) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            RelationQuery(source=make_subject(), organization_id=ORG_ID, depth=depth)

    def test_depth_zero_allowed(self) -> None:
        assert RelationQuery(source=make_subject(), organization_id=ORG_ID, depth=0).depth == 0

    def test_unsupported_edge_type_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError, match="unsupported edge_type"):
            RelationQuery(source=make_subject(), organization_id=ORG_ID, edge_types=["OWNS"])

    def test_empty_edge_type_string_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            RelationQuery(source=make_subject(), organization_id=ORG_ID, edge_types=[""])

    def test_known_edge_types_accepted(self) -> None:
        query = RelationQuery(source=make_subject(), organization_id=ORG_ID, edge_types=list(KNOWN_EDGE_TYPES))
        assert set(query.edge_types) == KNOWN_EDGE_TYPES

    def test_confidence_float_coerced(self) -> None:
        query = RelationQuery(source=make_subject(), organization_id=ORG_ID, confidence=0.9)
        assert query.confidence == ConfidenceThreshold(min_confidence=0.9)

    @pytest.mark.parametrize("confidence", [-0.5, 1.5])
    def test_confidence_out_of_bounds_rejected(self, confidence: float) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            RelationQuery(source=make_subject(), organization_id=ORG_ID, confidence=confidence)

    @pytest.mark.parametrize("limit", [0, 1001])
    def test_limit_bounds_rejected(self, limit: int) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            RelationQuery(source=make_subject(), organization_id=ORG_ID, limit=limit)

    def test_round_trip(self) -> None:
        query = RelationQuery(
            source=make_subject(),
            organization_id=ORG_ID,
            depth=3,
            edge_types=["BELONGS_TO"],
            confidence=ConfidenceThreshold(min_confidence=0.4),
            limit=25,
        )
        restored = RelationQuery.from_dict(query.to_dict())
        assert restored == query


# ═══════════════════════════════════════════════════════════════════
# TimelineQuery
# ═══════════════════════════════════════════════════════════════════


class TestTimelineQuery:
    def test_valid(self) -> None:
        query = TimelineQuery(
            subject=make_subject(),
            organization_id=ORG_ID,
            time_range=TemporalRange(start=datetime(2026, 1, 1)),
            event_types=["deal.status_changed", "checkpoint.completed"],
            correlation_id="t1",
        )
        assert query.event_types == ("deal.status_changed", "checkpoint.completed")

    def test_organization_scope_required(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError, match="organization"):
            TimelineQuery(subject=make_subject(), organization_id=None)  # type: ignore[arg-type]

    def test_invalid_time_range_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            TimelineQuery(
                subject=make_subject(),
                organization_id=ORG_ID,
                time_range=TemporalRange(start=datetime(2026, 6, 1), end=datetime(2026, 1, 1)),
            )

    def test_dict_time_range_coerced(self) -> None:
        query = TimelineQuery(
            subject=make_subject(),
            organization_id=ORG_ID,
            time_range={"start": "2026-01-01T00:00:00"},
            correlation_id="t2",
        )
        assert query.time_range is not None
        assert query.time_range.start == datetime(2026, 1, 1)

    def test_empty_event_type_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            TimelineQuery(subject=make_subject(), organization_id=ORG_ID, event_types=[""])

    def test_limit_bounds_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            TimelineQuery(subject=make_subject(), organization_id=ORG_ID, limit=0)
        with pytest.raises(KnowledgeQueryValidationError):
            TimelineQuery(subject=make_subject(), organization_id=ORG_ID, limit=1001)

    def test_round_trip(self) -> None:
        query = TimelineQuery(
            subject=make_subject(),
            organization_id=ORG_ID,
            time_range={"start": "2026-01-01T00:00:00", "end": "2026-12-31T00:00:00"},
            event_types=["checkpoint.completed"],
            limit=10,
            correlation_id="t3",
        )
        restored = TimelineQuery.from_dict(query.to_dict())
        assert restored == query


# ═══════════════════════════════════════════════════════════════════
# ExplainabilityQuery
# ═══════════════════════════════════════════════════════════════════


class TestExplainabilityQuery:
    def test_valid(self) -> None:
        query = ExplainabilityQuery(
            source=make_subject(),
            target=KnowledgeSubject(entity_id=uuid4(), subject_type=SubjectType.DOCUMENT),
            organization_id=ORG_ID,
            max_depth=4,
            correlation_id="e1",
        )
        assert query.max_depth == 4

    def test_organization_scope_required(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError, match="organization"):
            ExplainabilityQuery(source=make_subject(), organization_id=None)  # type: ignore[arg-type]

    @pytest.mark.parametrize("max_depth", [-1, 7])
    def test_max_depth_bounds_rejected(self, max_depth: int) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            ExplainabilityQuery(source=make_subject(), organization_id=ORG_ID, max_depth=max_depth)

    def test_round_trip(self) -> None:
        query = ExplainabilityQuery(
            source=make_subject(),
            organization_id=ORG_ID,
            target=KnowledgeSubject(entity_id=uuid4(), subject_type=SubjectType.WORKFLOW),
            max_depth=2,
            correlation_id="e2",
        )
        restored = ExplainabilityQuery.from_dict(query.to_dict())
        assert restored == query


# ═══════════════════════════════════════════════════════════════════
# ProvenanceQuery
# ═══════════════════════════════════════════════════════════════════


class TestProvenanceQuery:
    def test_valid(self) -> None:
        query = ProvenanceQuery(entity_id=ENTITY_ID, organization_id=ORG_ID, correlation_id="p1")
        assert query.entity_id == ENTITY_ID

    def test_organization_scope_required(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError, match="organization"):
            ProvenanceQuery(entity_id=ENTITY_ID, organization_id=None)  # type: ignore[arg-type]

    def test_empty_entity_id_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            ProvenanceQuery(entity_id=None, organization_id=ORG_ID)  # type: ignore[arg-type]

    def test_invalid_entity_id_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            ProvenanceQuery(entity_id="nope", organization_id=ORG_ID)

    def test_invalid_time_range_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            ProvenanceQuery(
                entity_id=ENTITY_ID,
                organization_id=ORG_ID,
                time_range=TemporalRange(start=datetime(2026, 6, 1), end=datetime(2026, 1, 1)),
            )

    def test_round_trip(self) -> None:
        query = ProvenanceQuery(
            entity_id=ENTITY_ID,
            organization_id=ORG_ID,
            event_types=["entity.merged"],
            time_range={"start": "2026-01-01T00:00:00"},
            correlation_id="p2",
        )
        restored = ProvenanceQuery.from_dict(query.to_dict())
        assert restored == query


# ═══════════════════════════════════════════════════════════════════
# Response Contracts
# ═══════════════════════════════════════════════════════════════════


class TestPartialResultMetadata:
    def test_valid(self) -> None:
        metadata = PartialResultMetadata(
            total_count=42, correlation_id="m1", page=1, page_size=20, has_more=True,
            deterministic_ordering_key="relevance|entity_id",
        )
        assert metadata.total_count == 42
        assert metadata.has_more is True

    def test_negative_total_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            PartialResultMetadata(total_count=-1, correlation_id="m2")

    def test_page_without_page_size_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            PartialResultMetadata(total_count=1, correlation_id="m3", page=1)

    def test_empty_correlation_id_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            PartialResultMetadata(total_count=1, correlation_id="")

    def test_round_trip(self) -> None:
        metadata = PartialResultMetadata(
            total_count=10,
            correlation_id="m4",
            page=2,
            page_size=5,
            has_more=True,
            knowledge_revision_id=uuid4(),
            occurred_at=datetime(2026, 8, 1, 12, 0, 0),
            deterministic_ordering_key="created_at|entity_id",
        )
        assert PartialResultMetadata.from_dict(metadata.to_dict()) == metadata


class TestKnowledgeSearchResult:
    def test_valid(self) -> None:
        result = KnowledgeSearchResult(
            entity_id=ENTITY_ID,
            subject_type=SubjectType.DEAL,
            resolved_identity=str(ENTITY_ID),
            confidence=0.85,
            relevance_score=0.9,
            source_references=[SourceReference(source_name="ДКП №1")],
            metadata=PartialResultMetadata(total_count=1, correlation_id="r1"),
        )
        assert result.confidence == 0.85
        assert len(result.source_references) == 1

    def test_confidence_bounds_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError):
            KnowledgeSearchResult(
                entity_id=ENTITY_ID,
                subject_type=SubjectType.DEAL,
                resolved_identity=str(ENTITY_ID),
                confidence=1.5,
                relevance_score=0.5,
            )

    def test_round_trip(self) -> None:
        result = KnowledgeSearchResult(
            entity_id=ENTITY_ID,
            subject_type=SubjectType.DEAL,
            resolved_identity=str(ENTITY_ID),
            confidence=0.7,
            relevance_score=0.6,
            source_references=[SourceReference(source_document_id=uuid4())],
            metadata=PartialResultMetadata(total_count=1, correlation_id="r2"),
        )
        assert KnowledgeSearchResult.from_dict(result.to_dict()) == result


class TestRelationResult:
    def test_valid(self) -> None:
        result = RelationResult(
            source=EntityReference(entity_id=uuid4(), subject_type=SubjectType.DEAL),
            target=EntityReference(entity_id=uuid4(), subject_type=SubjectType.DOCUMENT),
            edge_type="REFERENCES",
            confidence=0.75,
        )
        assert result.edge_type == "REFERENCES"

    def test_unsupported_edge_type_rejected(self) -> None:
        with pytest.raises(KnowledgeQueryValidationError, match="unsupported edge_type"):
            RelationResult(
                source=EntityReference(entity_id=uuid4(), subject_type=SubjectType.DEAL),
                target=EntityReference(entity_id=uuid4(), subject_type=SubjectType.DOCUMENT),
                edge_type="OWNS",
                confidence=0.5,
            )

    def test_round_trip(self) -> None:
        result = RelationResult(
            source=EntityReference(entity_id=uuid4(), subject_type=SubjectType.DEAL),
            target=EntityReference(entity_id=uuid4(), subject_type=SubjectType.DOCUMENT),
            edge_type="BELONGS_TO",
            confidence=0.6,
            occurred_at=datetime(2026, 8, 1),
            metadata=PartialResultMetadata(total_count=1, correlation_id="r3"),
        )
        assert RelationResult.from_dict(result.to_dict()) == result


class TestTimelineResult:
    def test_valid(self) -> None:
        result = TimelineResult(
            entity_id=ENTITY_ID,
            subject_type=SubjectType.DEAL,
            resolved_identity=str(ENTITY_ID),
            events=[{"type": "checkpoint.completed", "at": "2026-08-01"}],
            metadata=PartialResultMetadata(total_count=1, correlation_id="r4"),
        )
        assert result.events[0]["type"] == "checkpoint.completed"

    def test_round_trip(self) -> None:
        result = TimelineResult(
            entity_id=ENTITY_ID,
            subject_type=SubjectType.DEAL,
            resolved_identity=str(ENTITY_ID),
            events=[{"type": "deal.status_changed"}],
        )
        assert TimelineResult.from_dict(result.to_dict()) == result


class TestExplanationResult:
    def test_valid(self) -> None:
        result = ExplanationResult(
            source=EntityReference(entity_id=uuid4(), subject_type=SubjectType.DEAL),
            target=EntityReference(entity_id=uuid4(), subject_type=SubjectType.DOCUMENT),
            reasoning_steps=[{"step": "SAME_AS via INN"}],
            confidence=0.9,
        )
        assert len(result.reasoning_steps) == 1

    def test_round_trip(self) -> None:
        result = ExplanationResult(
            source=EntityReference(entity_id=uuid4(), subject_type=SubjectType.DEAL),
            confidence=0.5,
        )
        assert ExplanationResult.from_dict(result.to_dict()) == result


class TestProvenanceResult:
    def test_valid(self) -> None:
        result = ProvenanceResult(
            entity_id=ENTITY_ID,
            events=[{"event_id": "e1", "source": "document_intake"}],
            metadata=PartialResultMetadata(total_count=1, correlation_id="r5"),
        )
        assert result.events[0]["source"] == "document_intake"

    def test_round_trip(self) -> None:
        result = ProvenanceResult(entity_id=ENTITY_ID, events=[{"event_id": "e1"}])
        assert ProvenanceResult.from_dict(result.to_dict()) == result


# ═══════════════════════════════════════════════════════════════════
# Model contract: no SQL / traversal / resolution / routers / repos
# ═══════════════════════════════════════════════════════════════════


class TestModelBoundaries:
    def test_validate_query_object(self) -> None:
        assert validate_query_object(
            KnowledgeSearchQuery(subject=make_subject(), query="x", organization_id=ORG_ID, correlation_id="v1")
        )
        assert validate_query_object(
            RelationQuery(source=make_subject(), organization_id=ORG_ID)
        )
        assert validate_query_object(
            TimelineQuery(subject=make_subject(), organization_id=ORG_ID, correlation_id="v2")
        )
        assert validate_query_object(
            ExplainabilityQuery(source=make_subject(), organization_id=ORG_ID, correlation_id="v3")
        )
        assert validate_query_object(
            ProvenanceQuery(entity_id=ENTITY_ID, organization_id=ORG_ID, correlation_id="v4")
        )
        assert not validate_query_object(object())
        assert not validate_query_object({"query": "x"})

    def test_no_sql_traversal_resolution_imports(self) -> None:
        """Модель не импортирует SQL/граф/resolution/роутеры/репозитории.

        Source-level аудит: парсим AST модуля query.py и убеждаемся, что
        внешние импорты — только ``backend.application.knowledge.errors``
        (AppError-контракт). ``backend.application.__init__`` каскадно тянет
        репозитории при импорте пакета — поэтому проверяем именно AST файла,
        а не sys.modules.
        """
        source = inspect.getsource(KnowledgeSearchQuery)
        module_file = Path(inspect.getfile(KnowledgeSearchQuery))
        tree = ast.parse(module_file.read_text(encoding="utf-8"))

        imported_modules: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported_modules.add(node.module)

        external = {name for name in imported_modules if not name.startswith("backend.application.knowledge")}
        # stdlib only (+ __future__)
        assert external <= {
            "__future__",
            "dataclasses",
            "datetime",
            "enum",
            "typing",
            "uuid",
        }, f"unexpected imports: {external}"

    def test_no_fastapi_http_imports(self) -> None:
        """Нет импортов FastAPI/HTTP/routers — проверка по AST, а не по тексту
        (docstring может упоминать границу, но код не импортирует фреймворк)."""
        module_file = Path(inspect.getfile(KnowledgeSearchQuery))
        tree = ast.parse(module_file.read_text(encoding="utf-8"))

        imported_modules: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported_modules.add(node.module)

        forbidden = {name for name in imported_modules if name.split(".")[0] in {"fastapi", "starlette"}}
        assert not forbidden, f"framework imports: {forbidden}"

    def test_query_objects_have_no_execution_methods(self) -> None:
        """Модель не выполняет SQL/traversal/resolution: только валидация и сериализация."""
        for cls in (
            KnowledgeSearchQuery,
            RelationQuery,
            TimelineQuery,
            ExplainabilityQuery,
            ProvenanceQuery,
        ):
            public_methods = {
                name for name, member in inspect.getmembers(cls)
                if not name.startswith("_") and callable(member)
            }
            assert public_methods <= {"to_dict", "from_dict"}, f"{cls.__name__}: {public_methods}"
