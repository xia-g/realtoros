# Program C Wave D — Knowledge Query API (D1/D2/D3)

> **Status:** Complete
> **Date:** 2026-08-01
> **Author:** Hermes Agent (Program C Wave D)
> **Base:** Wave C (commit `5a406a8` — cross-document intelligence + traversal + incremental projection)
> **Freeze:** Architecture Freeze v2 active

---

## 1. Executive Summary

Wave D закрывает consumable-слой Program C: стабильный **Knowledge Query API** поверх живого графа (graph_nodes/graph_edges), читаемый и аудируемый:

- **D1. Entity detail** — сущность с confidence (max инцидентных рёбер) и полной provenance (strategy / source_event / source_document_id / evidence из metadata рёбер).
- **D2. Search** — пагинированный поиск по графу с фильтрами (entity_type, min_confidence, org scope, date_from/date_to) и сортировками (relevance / created_at / title), формат пагинации B4 `{items, total, limit, offset}`.
- **D3. Explain** — «почему две сущности связаны»: кратчайший путь + confidence и provenance каждого ребра пути, overall_confidence = min по рёбрам.
- **B2 / ADR-005 org boundary** — строгая multi-tenant граница проброшена во все query-пути: `organization_id` query-параметр → scope set → фильтрация по `meta.organization_id` узла. Узел без `organization_id` в meta при активном scope **невидим**.
- **Попутно (backfill на Wave C routes)** — пагинация `offset/limit/total` добавлена в существующие роуты C1 (`/related`) и C3 (`/traverse/neighbors`, `/traverse/paths`), чтобы весь consumable API графа был единообразным.

Все сервисы следуют инвариантам Freeze v2: read-only (Q5), immutable результаты (Q8), детерминизм (P8), sole writer для рёбер остаётся KnowledgeEdgeWriter (ADR-052).

---

## 2. D1 — Entity Detail

**Файл:** `backend/services/knowledge/knowledge_query.py` → `KnowledgeQueryService.get_entity()`
**Роут:** `GET /api/v1/knowledge/entities/{entity_id}`
**Тесты:** `test_knowledge_query.py::TestGetEntity` (8), `test_knowledge_query_api.py::TestEntityDetailAPI` (5)

### 2.1 Назначение

Единая точка получения сущности графа с оценкой достоверности и происхождением связей — закрывает consumable-пробел между traversal (C3, структурный) и entity resolution (Wave B, запись).

### 2.2 Контракт ответа

```json
{
  "node_id": "…", "entity_type": "client", "entity_id": "…", "title": "…",
  "confidence": 0.95,
  "edge_count": 3,
  "created_at": "2026-08-01T10:00:00+00:00",
  "provenance": [
    {"edge_type": "BELONGS_TO", "confidence": 0.95, "strategy": "enrich_belongs_to",
     "source_event": "deal.created", "source_document_id": "…", "evidence": {"…": "…"}}
  ]
}
```

### 2.3 Ключевые решения

- **Confidence = max инцидентных рёбер.** Рёбра сущности собираются по обоим направлениям (source/target), confidence — максимум по ним; **изолированный узел → 1.0** (`DEFAULT_CONFIDENCE`). Логика: отсутствие связей — не повод считать сущность недостоверной, это отсутствие доказательств «за» и «против» (согласовано с таксономией ADR-051).
- **Provenance — по одному `EdgeProvenance` на ребро** (frozen dataclass, Q8): `edge_type`, `confidence`, `strategy`, `source_event`, `source_document_id`, `evidence` — читается из `edge.meta`, куда provenance кладёт KnowledgeEdgeWriter / RelationshipEnrichmentService (ADR-052 §2.3). Аудит: видно кто, когда, почему создал связь.
- **Disambiguation** — `entity_type` уточняет поиск узла (сначала `source_entity_type+source_entity_id` — узлы GraphSyncConsumer, затем `node_type+entity_id` — узлы KnowledgeGraphBuilder); без типа — первый активный узел с данным entity_id.
- **NotFound** — роут отвечает 404 (HTTPException), если сущность отсутствует в графе **или скрыта org-scope** (см. §5).
- **Read-only (Q5)** — только SELECT по graph_nodes/graph_edges.

---

## 3. D2 — Search

**Файл:** `backend/services/knowledge/knowledge_query.py` → `KnowledgeQueryService.search()`
**Роут:** `GET /api/v1/knowledge/search`
**Тесты:** `test_knowledge_query.py::TestSearch` (11), `test_knowledge_query_api.py::TestSearchAPI` (5)

### 3.1 Назначение

Поиск по сущностям графа с фильтрами — замена/дополнение старого `POST /knowledge/search` (векторный) текстовым ILIKE-поиском по live-графу без внешних зависимостей.

### 3.2 Параметры

| Параметр | Тип | Что делает |
|----------|-----|-----------|
| `q` | str | Free-text: `title ILIKE %q%` (пустой q → все узлы) |
| `type` | str | Фильтр по `node_type` |
| `min_confidence` | float [0,1] | EXISTS-подзапрос: есть ли инцидентное ребро с `confidence >= min` |
| `organization_id` | str (CSV UUID) | Org scope (ADR-005/B2, §5) — JSONB-фильтр по `meta.organization_id` |
| `date_from` / `date_to` | ISO date | Границы `created_at` |
| `limit` / `offset` | int | Пагинация (B4) |
| `sort` | str | `relevance` (default: префикс title первым, затем created_at desc) / `created_at` / `title` |

### 3.3 Контракт ответа

```json
{
  "items": [{"node_id": "…", "entity_type": "client", "entity_id": "…",
             "title": "…", "confidence": 0.95, "created_at": "…"}],
  "total": 42, "limit": 20, "offset": 0
}
```

### 3.4 Ключевые решения

- **Формат пагинации B4** — `{items, total, limit, offset}`: total — полное число совпадений до среза, единый контракт с остальным API (B4 Phase 3/4).
- **confidence в hit** — max инцидентных рёбер (как D1); изолированный узел → 1.0.
- **min_confidence через EXISTS** — не JOIN: не раздувает строки (узел с N рёбрами не дублируется), сохраняет total корректным.
- **Org scope — JSONB-фильтр** в самом SQL (`meta["organization_id"].astext.in_(scope)`): не пост-фильтр, а часть запроса (детерминизм + правильный total).
- **Детерминизм (P8)** — при `sort=relevance` одинаковый порядок: префиксные совпадения первыми, затем `created_at DESC, node_id` (ти-брейк).
- **Read-only (Q5)** — только SELECT.

---

## 4. D3 — Explain

**Файл:** `backend/services/knowledge/knowledge_query.py` → `KnowledgeQueryService.explain()`
**Роут:** `GET /api/v1/knowledge/explain`
**Тесты:** `test_knowledge_query.py::TestExplain` (6), `test_knowledge_query_api.py::TestExplainAPI` (3)

### 4.1 Назначение

«Почему связаны A и B» — человекочитаемое объяснение связи через кратчайший путь с достоверностью каждого шага. Отвечает на бизнес-вопрос «на чём основана эта связь?» (auditability, ADR-052 §2.3).

### 4.2 Контракт ответа

```json
{
  "source": "…", "target": "…", "length": 2,
  "overall_confidence": 0.85,
  "path": {"node_ids": ["…","…"], "entity_ids": ["…","…"], "edge_types": ["BELONGS_TO","REFERENCES"]},
  "edges": [{"source_node_id": "…", "target_node_id": "…", "edge_type": "BELONGS_TO",
             "confidence": 0.95, "provenance": {"strategy": "enrich_belongs_to", "…": "…"}}],
  "nodes": [{"node_id": "…", "entity_type": "…", "entity_id": "…", "title": "…"}]
}
```

### 4.3 Ключевые решения

- **Путь** — кратчайший путь через `GraphTraversalService.paths()` (C3, BFS, cycle-safe, MAX_TRAVERSAL_DEPTH=6); рёбра пути перечитываются и дополняются confidence + provenance из `edge.meta`.
- **overall_confidence = min по рёбрам пути** — консервативная оценка: цепь достоверна настолько, насколько достоверно самое слабое звено.
- **Нет пути / нет узла → 404** — роут отвечает `HTTPException(404, "No path between entities (or entity missing from graph)")`; сервис возвращает `None`.
- **same node** — source == target → путь длины 0, confidence 1.0 (детерминированный крайний случай).
- **Org scope пробрасывается в traversal** — пути строятся только через видимые узлы (§5); невидимый source/target → 404.
- **Read-only (Q5)** — только SELECT.

---

## 5. Org Boundary (B2 / ADR-005) — сквозной scope

**Файл:** `backend/services/knowledge/graph_traversal.py` (изменён), `backend/services/knowledge/knowledge_query.py` (новый)

### 5.1 Механика

1. Роуты парсят `organization_id` (CSV UUID) через `_parse_org_scope()` → `set[UUID] | None`; невалидный UUID → 422.
2. Scope передаётся в сервисы (`organization_ids`), которые применяют его на каждом чтении узла.
3. `GraphTraversalService._org_visible(node, org_ids)`: scope пуст/None → всё видимо; иначе узел виден **только** если `meta.organization_id ∈ scope`; **узел без `organization_id` в meta при активном scope невидим** (строгая граница B2 — «нет org → нет доступа», а не «доступно всем»).

### 5.2 Где применяется

| Слой | Место | Поведение |
|------|-------|-----------|
| C3 traversal | `_find_node`, `_get_node_by_id` во всех 4 методах (neighbors/paths/impact/dependency) | узлы вне scope исключаются из обхода — пути не «протекают» через чужие организации |
| D1 | `get_entity` | невидимая сущность → None → 404 |
| D2 | `search` | JSONB-фильтр в SQL (total корректен) |
| D3 | `explain` | scope пробрасывается в traversal |

### 5.3 Связь с ADR-005

Прямая реализация multi-tenant isolation ADR-005 для read-путей графа: граница — `meta.organization_id` узла (то же поле, что пишет GraphLifecycleService/EntityResolvedConsumer при создании узла). Wave D ничего не пишет — только фильтрует чтение (Q5).

---

## 6. API Routes

**Файл:** `backend/api/routes/knowledge.py` (prefix `/knowledge`, mounted в `/api/v1`)

### 6.1 Новые (Wave D)

| Route | Параметры | Сервис | Описание |
|-------|-----------|--------|----------|
| `GET /knowledge/entities/{entity_id}` | `entity_type`, `organization_id` | D1 KnowledgeQueryService | Детали сущности: confidence + provenance; 404 если нет/скрыт |
| `GET /knowledge/search` | `q`, `type`, `min_confidence`, `organization_id`, `date_from`, `date_to`, `limit`, `offset`, `sort` | D2 KnowledgeQueryService | Пагинированный поиск, формат B4 `{items,total,limit,offset}` |
| `GET /knowledge/explain` | `source`, `target`, `max_depth`, `source_type`, `target_type`, `organization_id` | D3 KnowledgeQueryService | Кратчайший путь + confidence/provenance рёбер; 404 если пути нет |

### 6.2 Изменённые (backfill пагинации + org scope на Wave C routes)

| Route | Что добавлено |
|-------|---------------|
| `GET /knowledge/related` | `offset`; ответ + `{total, limit, offset}` (C1 списки срезаются после полного вычисления) |
| `GET /knowledge/traverse/neighbors` | `offset`, `organization_id`; ответ + `{total, limit, offset}` |
| `GET /knowledge/traverse/paths` | `offset`, `organization_id`; ответ + `{total, limit, offset}` |

Все роуты — read-only (Q5), `get_session` dependency, lazy import сервисов (паттерн Wave C).

---

## 7. Тесты

```bash
cd /home/xiag/real-estate-os && PYTHONPATH=.:backend .venv/bin/pytest \
  backend/tests/unit/services/test_knowledge_query.py \
  backend/tests/unit/services/test_knowledge_query_api.py -q
```

**Итого: 54 новых теста (Wave D).** Все зелёные.

### 7.1 `test_knowledge_query.py` — 35 тестов (service, mock session)

| Класс | Кол-во | Покрывает |
|-------|:---:|-----------|
| `TestGetEntity` | 8 | D1: confidence = max рёбер, изолированный узел → 1.0, not found, type disambiguation + fallback, org-scope (видим/скрыт/чужой org) |
| `TestSearch` | 11 | D2: базовый, пустой результат, type/min_confidence/date/org фильтры, пагинация, сортировки (relevance prefix, created_at, title), read-only, isolated hit confidence |
| `TestExplain` | 6 | D3: путь найден, нет пути, source/target отсутствуют, org-scope проброс, same node |
| `TestImmutability` | 4 | Q8: frozen `EntityDetail` / `SearchPage` / `ExplainResult` / `EdgeProvenance` |
| `TestOrgVisibility` | 6 | B2: `_org_visible` — нет scope → видно, нет org в meta → невидимо, в scope/вне scope, невалидный UUID, JSONB-фильтр |

### 7.2 `test_knowledge_query_api.py` — 19 тестов (TestClient + dependency_overrides)

| Класс | Кол-во | Покрывает |
|-------|:---:|-----------|
| `TestEntityDetailAPI` | 5 | D1: 200, 404, проброс org-scope и entity_type, невалидный org scope → 422 |
| `TestSearchAPI` | 5 | D2: 200, проброс фильтров, невалидные sort / limit / min_confidence → 422 |
| `TestRelatedPaginationAPI` | 2 | C1 backfill: пагинация related documents и related deals |
| `TestTraversePaginationAPI` | 4 | C3 backfill: пагинация neighbors/paths, проброс org-scope, валидация 422 |
| `TestExplainAPI` | 3 | D3: 200, 404 нет пути, обязательные параметры |

### 7.3 Полный прогон

```
$ PYTHONPATH=.:backend .venv/bin/pytest backend/tests/unit/services/ -q
325 passed, 92 failed   # 92 — pre-existing падения НЕ Wave D (см. ниже)
```

Wave C + Wave D в `backend/tests/unit/services/` (5 целевых файлов): **105 passed** (Wave C: 15+17+19=51, Wave D: 35+19=54).

> ⚠️ 92 pre-existing падения в `backend/tests/unit/services/` (test_knowledge_memory_service, test_lead_service, test_system_job_service, test_task_service, test_deal_service, test_client_service, test_detector и др.) — падают и на HEAD `5a406a8`, вне scope Wave D (зафиксировано ещё в Wave C doc, §7).

---

## 8. Связь с ADR-051 / ADR-052 / Wave B

- **ADR-051 (entity resolution contract)** — identity сущностей по `entity_type+entity_id`; confidence таксономия (EXACT/HIGH/MEDIUM) задаёт шкалу, по которой интерпретируются числа в D1/D3 (`confidence_level` не дублируется — API отдаёт raw float + provenance).
- **ADR-052 (single edge writer)** — KnowledgeQueryService **только читает** рёбра; provenance в ответах — это metadata, записанная KnowledgeEdgeWriter/RelationshipEnrichment (Wave B/C). Никаких записей (Q5).
- **Wave B (B2 org boundary)** — строгая граница видимости по `meta.organization_id` (ADR-005): без org в meta узел невидим при активном scope. Wave D распространяет B2-семантику на все query-пути (D1/D2/D3 + C1/C3 routes).

---

## 9. Что не делалось (scope guard)

- ❌ Wave B/C файлы не тронуты: `cross_document_intelligence.py`, `relationship_enrichment.py`, `knowledge_edge_writer.py`, `entity_resolved_consumer.py`, миграции, ADR-051/052 тексты.
- ❌ Нет записи в граф — сервис строго read-only (Q5); enrichment через Event Backbone остаётся кандидатом (Wave C scope guard).
- ❌ Нет embedding-based / векторного поиска в D2 — только детерминированный ILIKE по live-графу (векторный поиск остаётся в `POST /knowledge/search` через KnowledgeSearchService).
- ❌ Нет миграций БД — Wave D не меняет схему.
- ❌ `KnowledgeRuntimeIntegrator` (dead code) не удалялся — вне scope.
