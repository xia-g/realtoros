---
title: "D2.2 — Knowledge Query Model: Conditions Traceability"
status: Complete
date: 2026-08-04
author: RealtorOS Architecture
version: 0.1.0
context: Program D — D2 Knowledge Intelligence (D2.2 Knowledge Query Model, base HEAD acc1278)
based_on:
  - D2.1 Knowledge Intelligence Proposal (docs/epics/program-d/d2-knowledge-intelligence/proposal.md)
  - Architecture Freeze v4 (docs/architecture/architecture-freeze-v4.md)
  - D1.2 Universal Query Model (backend/application/query/, commit bad45e2)
---

# D2.2 — Knowledge Query Model: Conditions Traceability

> **Модель knowledge-запросов реализована как frozen-dataclass контракты
> в `backend/application/knowledge/query.py`. Таблица ниже связывает каждое
> условие D2.2 с реализацией, тестом и статусом.**

## 1. Артефакты D2.2

| Артефакт | Путь | Статус |
|----------|------|:------:|
| Модель (5 query types + value objects + responses) | `backend/application/knowledge/query.py` | ✅ |
| Ошибки (422, error-контракт B4) | `backend/application/knowledge/errors.py` | ✅ |
| Публичный API пакета | `backend/application/knowledge/__init__.py` | ✅ |
| Unit-тесты | `backend/tests/unit/knowledge/test_query_model.py` | ✅ 110 passed |
| Условия и трассировка | `docs/epics/program-d/d2-knowledge-intelligence/query-model-conditions.md` | ✅ |

> ⚠️ **Миграция пути:** черновик предыдущей делегации находился по
> неверному пути `backend/app/domain/knowledge/query.py` (неудачная попытка
> создания `backend/app/`). Содержимое перенесено в
> `backend/application/knowledge/query.py`; `backend/app/` подлежит удалению
> из рабочего дерева (untracked, в коммит не входит).

## 2. Traceability Table — условия D2.2

| # | Условие (откуда) | Реализация | Тест | Статус |
|---|------------------|------------|------|:------:|
| 1 | 5 query types: KnowledgeSearchQuery, RelationQuery, TimelineQuery, ExplainabilityQuery, ProvenanceQuery (D2.1 §14.1) | `query.py` — 5 `@dataclass(frozen=True)` классов | `TestKnowledgeSearchQuery`, `TestRelationQuery`, `TestTimelineQuery`, `TestExplainabilityQuery`, `TestProvenanceQuery` | ✅ |
| 2 | Value objects: KnowledgeSubject, SubjectType (deal\|document\|organization\|workflow\|entity), EntityReference, SourceReference, TemporalRange, TraversalLimit, KnowledgeCursor, SortOrder, ConfidenceThreshold | `query.py` — 8 value objects + 2 enum'а | `TestKnowledgeSubject`, `TestSubjectType`, `TestEntityReference`, `TestSourceReference`, `TestTemporalRange`, `TestTraversalLimit`, `TestKnowledgeCursor`, `TestConfidenceThreshold`, `TestSortOrder` | ✅ |
| 3 | Response contracts: KnowledgeSearchResult, RelationResult, TimelineResult, ExplanationResult, ProvenanceResult, PartialResultMetadata | `query.py` — 6 frozen-dataclass контрактов | `TestKnowledgeSearchResult`, `TestRelationResult`, `TestTimelineResult`, `TestExplanationResult`, `TestProvenanceResult`, `TestPartialResultMetadata` | ✅ |
| 4 | Пустой subject/query → error | `KnowledgeSearchQuery.__post_init__`, `RelationQuery`, `TimelineQuery`, `ExplainabilityQuery` (subject/source), `ProvenanceQuery` (entity_id) | `test_empty_query_rejected`, `test_whitespace_query_rejected`, `test_empty_subject_rejected`, `test_empty_source_rejected`, `test_empty_entity_id_rejected` | ✅ |
| 5 | depth/result limits — жёсткие границы (traversal ≤ 6, limit ≤ 1000, page ≤ 1000, page_size ≤ 100) | константы `MIN/MAX_TRAVERSAL_DEPTH`, `MIN/MAX_RESULT_LIMIT`, `MIN/MAX_PAGE`, `MIN/MAX_PAGE_SIZE` + валидация в `__post_init__` | `test_depth_out_of_bounds_rejected`, `test_max_depth_bounds_rejected`, `test_limit_bounds_rejected`, `test_page_bounds`, `test_page_size_bounds`, `TestTraversalLimit` | ✅ |
| 6 | cursor несовместим с page-based pagination | `KnowledgeSearchQuery.__post_init__`: cursor XOR (page/page_size) | `test_cursor_incompatible_with_page`, `test_cursor_incompatible_with_page_size`, `test_cursor_alone_allowed` | ✅ |
| 7 | Временной диапазон валидируется (start ≤ end, date→datetime) | `TemporalRange.__post_init__` | `test_start_after_end_rejected`, `test_iso_strings_coerced`, `test_invalid_time_range_rejected` (Timeline/Provenance) | ✅ |
| 8 | Organization scope обязателен (ADR-005, D2.1 §7) | `_require_org_scope()` во всех 5 query types — `organization_id` required | `test_organization_scope_required` × 5 классов | ✅ |
| 9 | Unsupported type → validation error (subject_type, edge_type, sort direction) | `_coerce_enum()` + `KNOWN_EDGE_TYPES` (SAME_AS, BELONGS_TO, REFERENCES, MENTIONED_IN — D2.1 §10.2) | `test_unsupported_value_rejected`, `test_unsupported_edge_type_rejected` (query + result), `test_unsupported_sort_direction_rejected`, `test_empty_edge_type_string_rejected` | ✅ |
| 10 | Immutable (frozen dataclasses) | все классы `@dataclass(frozen=True)` | `test_frozen` (KnowledgeSubject, EntityReference, KnowledgeSearchQuery) | ✅ |
| 11 | Модель НЕ выполняет SQL/traversal/resolution | чистые data-классы: методы только `to_dict`/`from_dict`; нет импортов SQL/графа/resolution | `test_no_sql_traversal_resolution_imports` (AST-аудит), `test_query_objects_have_no_execution_methods` | ✅ |
| 12 | D1 SearchRequest/SearchResult не расширяются (D2.1 §2.3) | отдельный пакет `backend/application/knowledge/`, нет импортов D1-моделей | `test_no_sql_traversal_resolution_imports` (external imports ⊆ stdlib) | ✅ |
| 13 | Нет зависимостей от HTTP/FastAPI | импорты — только stdlib + `backend.application.knowledge.errors` (AppError-контракт) | `test_no_fastapi_http_imports` (AST), `test_no_sql_traversal_resolution_imports` | ✅ |
| 14 | Read-only (I15) — нет write-эффектов | модель не содержит write-методов, не импортирует writer'ов (KnowledgeEdgeWriter остаётся sole writer, I13) | `test_query_objects_have_no_execution_methods` | ✅ |
| 15 | Стабильная сортировка + tie-breaker (P8, D2.1 §8.2) | `with_tie_breaker()` — всегда завершает sort ключом `(entity_id, ASC)`; `KnowledgeSearchQuery` применяет при `deterministic_ordering=True` | `TestTieBreaker` (appended / not duplicated / stable), `test_sort_normalized_with_tie_breaker`, `test_sort_dict_form_supported` | ✅ |
| 16 | Cursor кодирует read-state (не параметры запроса) | `KnowledgeCursor` — `cursor_id` (read-сессия) + `page_token` (непрозрачная позиция); документировано в docstring | `test_unique_ids_by_default`, `test_round_trip`, `test_empty_page_token_rejected` | ✅ |
| 17 | Serialization round-trip | `to_dict()`/`from_dict()` на всех value objects, query types, responses | `test_round_trip` × 15 классов | ✅ |
| 18 | Partial-result metadata (D2.1 §11.2) | `PartialResultMetadata` — total_count, has_more, occurred_at/observed_at, deterministic_ordering_key, provenance_reference | `TestPartialResultMetadata` + `test_round_trip` | ✅ |
| 19 | Ошибки → 422 (error-контракт B4) | `KnowledgeQueryValidationError(AppError)`, код `QUERY_VALIDATION_ERROR` (зарегистрирован в `_http_status` D1.4 → 422) | все валидационные тесты (pytest.raises) | ✅ |

## 3. Реализованные контракты

### 3.1 Query types

| Query | Поля | Валидация |
|-------|------|-----------|
| `KnowledgeSearchQuery` | subject, query, organization_id, filters, sort, cursor/page/page_size, knowledge_revision_id, source_document_id, correlation_id, deterministic_ordering | subject/query непустые; org required; cursor XOR page; page 1..1000; page_size 1..100; sort direction по `SortOrder` + tie-breaker |
| `RelationQuery` | source, organization_id, target, depth, edge_types, confidence, limit, source_reference | source required; org required; depth 0..6; edge_types ∈ KNOWN_EDGE_TYPES; confidence 0..1; limit 1..1000 |
| `TimelineQuery` | subject, organization_id, time_range, event_types, filters, limit, source_document_id, correlation_id | subject required; org required; time_range start ≤ end; event_types непустые; limit 1..1000 |
| `ExplainabilityQuery` | source, organization_id, target, max_depth, source_reference, correlation_id | source required; org required; max_depth 0..6 |
| `ProvenanceQuery` | entity_id, organization_id, event_types, time_range, correlation_id | entity_id required; org required; time_range валиден |

### 3.2 Value objects

| Value object | Поля | Примечание |
|--------------|------|------------|
| `KnowledgeSubject` | entity_id, subject_type, resolved_identity | resolved_identity = read-state из ADR-051, не вычисляется моделью |
| `SubjectType` | deal, document, organization, workflow, entity | включает ENTITY (generic-узел графа) — отличие от D1 EntityType |
| `EntityReference` | entity_id, subject_type, resolved_identity | для response contracts |
| `SourceReference` | source_document_id, source_event_id, source_name | provenance-цепочка |
| `TemporalRange` | start, end, inclusive_start, inclusive_end | start ≤ end; date→datetime |
| `TraversalLimit` | max_depth, default_depth | жёсткие границы 0..6 (согласовано с `GraphTraversalService.MAX_TRAVERSAL_DEPTH`) |
| `KnowledgeCursor` | cursor_id, page_token | кодирует read-state |
| `ConfidenceThreshold` | min_confidence | 0.0..1.0 |
| `SortOrder` | asc, desc | направление сортировки |

## 4. READY / NOT READY — D2.3 Knowledge Read Layer

| Условие для D2.3 | Статус |
|------------------|:------:|
| D2.2 модель knowledge-запросов (5 типов) реализована и протестирована | ✅ READY |
| Контракты ответов (включая partial-result metadata) зафиксированы | ✅ READY |
| Организационный scope (ADR-005) обязателен во всех запросах | ✅ READY |
| Детерминированная сортировка + tie-breaker (P8) доступна как helper | ✅ READY |
| Границы пагинации (cursor/page) определены в модели | ✅ READY |
| Ошибки валидации → 422 (error-контракт B4) | ✅ READY |
| Модель чистая: без SQL/графа/resolution — read layer строится поверх | ✅ READY |

**Вердикт: 🟢 READY для D2.3.**

D2.3 (Knowledge Read Layer) может строить сервисы (`KnowledgeQueryService`
методы, org-visibility фильтры, COUNT+SELECT) поверх `query.py` без изменений
контрактов. Модель намеренно не содержит execution-логики — вся реализация
чтения (SQL/traversal/resolution) принадлежит D2.3, что зафиксировано
тестом `test_query_objects_have_no_execution_methods`.

### Условия, отложенные на D2.3+

| Условие | Куда |
|---------|------|
| Pydantic-схемы API (transport DTO) | D2.5 (routes), по образцу D1.2 `schemas.py` |
| Регистрация новых error-кодов (если понадобятся отдельные) | D2.5; сейчас переиспользуется `QUERY_VALIDATION_ERROR` |
| Реальный поиск/обход/explain | D2.3 (read layer) / D2.5 (APIs) |

## 4a. ADR Assessment (D2.2)

Повторяет выводы D2.1 §15.1–15.2 применительно к реализованной модели:

| ADR | Роль в D2.2 | Изменения |
|-----|-------------|-----------|
| ADR-051 (Entity Resolution) | `KnowledgeSubject.resolved_identity` — read-state, resolution не выполняется моделью | нет — используется as-is |
| ADR-052 (Single Edge Writer) | модель не содержит write-методов, рёбра не создаются (I13) | нет |
| ADR-005 (Multi-org isolation) | `organization_id` required во всех 5 query types | нет |
| ADR-042 (Deal Lifecycle) | Timeline-запросы читают события сделки read-only | нет |

**Новых ADR не требуется:** все изменения аддитивны в рамках замороженных
границ (D2.1 §15.2) — новый bounded context не создаётся, D1-контракты не
модифицируются, существующие сервисы не затрагиваются (модель — чистые
data-классы, не подключена к рантайму).

## 5. Верификация

```bash
cd /home/xiag/real-estate-os
PYTHONPATH=/home/xiag/real-estate-os:/home/xiag/real-estate-os/backend \
  backend/.venv/bin/python -m pytest backend/tests/unit/knowledge/ -q
# 110 passed
```

Совместный прогон с D1.2 (регрессия query-пакета):
```bash
PYTHONPATH=/home/xiag/real-estate-os:/home/xiag/real-estate-os/backend \
  backend/.venv/bin/python -m pytest backend/tests/unit/query/ backend/tests/unit/knowledge/ -q
# 276 passed
```

*Создан 2026-08-04. Base: HEAD `acc1278` (D2.1 proposal). Коммит D2.2:
`feat(program-d): D2.2 — Knowledge Query Model`.*
