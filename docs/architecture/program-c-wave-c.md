# Program C Wave C — Cross-Document Intelligence + Traversal + Incremental Projection

> **Status:** Complete
> **Date:** 2026-08-01
> **Author:** Hermes Agent (Program C Wave C)
> **Base:** Wave B (commit `02f961d` — ADR-051/052, KnowledgeEdgeWriter, EntityResolvedConsumer)
> **Freeze:** Architecture Freeze v2 active

---

## 1. Executive Summary

Wave C реализует «Intelligence»-слой Program C поверх фундамента Wave B:

- **C1. Cross-document intelligence** — поиск связанных документов, дубликатов и связанных сделок по живой БД (read-only).
- **C2. Relationship enrichment** — сервис построения семантических рёбер (BELONGS_TO, SAME_AS, REFERENCES, MENTIONED_IN) через единственный writer (ADR-052) с confidence по ADR-051.
- **C3. Graph traversal** — read-only обход живого графа: neighbors, paths (BFS), impact analysis, dependency traversal.
- **C4. Incremental materialization** — инкрементальная проекция в accounting_binding (digest-aware) + фикс ProjectionDigest (детерминизм вместо `hash()`).

Все сервисы следуют инвариантам Freeze v2: read-only (Q5), immutable результаты (Q8), детерминизм (P8), sole writer для рёбер (ADR-052).

---

## 2. C1 — Cross-Document Intelligence

**Файл:** `backend/services/knowledge/cross_document_intelligence.py`
**Тесты:** `backend/tests/unit/services/test_cross_document_intelligence.py`

### 2.1 Назначение

Закрывает gaps G12–G14 из Program C assessment: связывание документов через общие сущности, поиск дубликатов, реконструкция связей документ → сделка.

### 2.2 Возможности

| Метод | Что делает | Измерения связи |
|-------|-----------|-----------------|
| `related_documents(document_id)` | Документы, связанные через общих участников | client, property, deal, organization |
| `duplicate_documents(document_id)` | Потенциальные дубликаты | file_hash (1.0), title+client (0.85), title+property (0.80) |
| `related_deals(entity_type, entity_id)` | Сделки, связанные с сущностью | client (через deal_participants), property, organization |

### 2.3 Ключевые решения

- **Read-only (Q5)** — сервис только читает `Document`/`Deal`/`DealParticipant`. Рёбра/узлы создаёт только KnowledgeEdgeWriter / GraphLifecycleService (ADR-052).
- **Иммутабельные результаты** — `RelatedDocument`, `DuplicateDocument`, `RelatedDeal` — frozen dataclasses (invariant Q8).
- **Сила связи** — нормированная: 1 измерение = 1.0, 2 = 1.5, 3 = 1.75 (больше общих измерений → сильнее).
- **Детерминизм** — сортировка по `(-shared_dimensions, document_id)`; `dict.fromkeys()` сохраняет порядок измерений.
- **Дедупликация кандидатов** — `seen` set по document_id между стратегиями дубликатов; file_hash дубликаты всегда первыми.

### 2.4 Связь с ADR-051/052

- Идентичность сущностей — по контракту ADR-051 (`entity_type` + `entity_id`).
- Сервис не пишет рёбра — это задача C2/KnowledgeEdgeWriter (ADR-052 sole writer).
- Confidence-уровни дубликатов (1.0 / 0.85 / 0.80) соответствуют таксономии ADR-051 (EXACT / HIGH).

---

## 3. C2 — Relationship Enrichment

**Файл:** `backend/services/knowledge/relationship_enrichment.py`
**Тесты:** `backend/tests/unit/services/test_relationship_enrichment.py`

### 3.1 Назначение

Автоматическое построение семантических рёбер поверх живого графа — закрывает G21–G24 (event-driven edge creation). Каждая связь получает **provenance** (кто, когда, почему создал).

### 3.2 Возможности

| Метод | Ребро | Направление | Default confidence |
|-------|-------|-------------|:---:|
| `enrich_belongs_to` | BELONGS_TO | deal/client → organization | 0.95 (EXACT) |
| `enrich_same_as` | SAME_AS | entity ↔ entity (resolution) | передаётся вызывающим |
| `enrich_references` | REFERENCES | deal → property, document → entity | 0.90 (HIGH) |
| `enrich_mentioned_in` | MENTIONED_IN | entity → document (из document.ready) | 0.90 (HIGH) |
| `enrich_document_entities` | MENTIONED_IN (batch) | все извлечённые сущности → документ | per entity |

### 3.3 Ключевые решения

- **Sole writer (ADR-052)** — все рёбра создаются через `KnowledgeEdgeWriter.create_edge_between_entities()`; сервис сам не делает INSERT в graph_edges.
- **Узлы** — обеспечиваются через `GraphLifecycleService.sync_entity()` (тот же путь, что GraphSyncConsumer/EntityResolvedConsumer) — идемпотентный upsert.
- **Confidence (ADR-051 §2.3)** — `score_confidence()` реализует формулу `1 - Π(1 - w_i)`; `confidence_level()` — дискретную таксономию EXACT/HIGH/MEDIUM/LOW/NONE.
- **Provenance** — в metadata ребра: `strategy`, `evidence`, `source_event`, `source_document_id` (аудируемость, ADR-052 §2.3).
- **Транзакции** — сервис не коммитит сам; вызывающий код (consumer/route) управляет транзакцией, как KnowledgeEdgeWriter.

### 3.4 Связь с ADR-051/052

- Прямая реализация ADR-052 §2.1: KnowledgeEdgeWriter как единственный создатель рёбер.
- SAME_AS — материализация `entity.resolved` (ADR-051, gap G1).
- Confidence formula и taxonomy — точная реализация ADR-051 §2.3.

---

## 4. C3 — Graph Traversal

**Файл:** `backend/services/knowledge/graph_traversal.py`
**Тесты:** `backend/tests/unit/services/test_graph_traversal.py`

### 4.1 Назначение

Read-only обход живого графа (graph_nodes/graph_edges) — закрывает G19 (path finding) и даёт Graph Query API поверх PostgreSQL Adjacency List.

### 4.2 Возможности

| Метод | Что делает | Ограничения |
|-------|-----------|-------------|
| `neighbors(entity_id, depth)` | Соседние сущности (BFS, cycle-safe) | depth ≤ 6, фильтр edge_types |
| `paths(source, target, max_depth)` | Кратчайшие пути (BFS) | ≤ 10 путей |
| `impact_analysis(entity_id, depth)` | Затронутый подграф при изменении | nodes + edges внутри |
| `dependency_traversal(entity_id)` | Зависимые сущности (incoming-рёбра) | рекурсивно по incoming |

### 4.3 Ключевые решения

- **Read-only (Q5)** — только SELECT по graph_nodes/graph_edges.
- **Cycle protection** — visited set по `graph_node.id` (H3 fix: entity_id и graph_node.id — разные пространства UUID).
- **Детерминизм** — сортировка результатов: neighbors по `(depth, node_id)`, paths по `(length, node_ids)`.
- **Разрешение узла** — `_find_node()` ищет по `source_entity_type+source_entity_id` (GraphSyncConsumer узлы), затем по `node_type+entity_id` (KnowledgeGraphBuilder узлы) — совместимость с обоими слоями.
- **Q11** — сервис знает графовую семантику (neighbors/paths), не алгоритмы сами по себе.

### 4.4 Связь с ADR-051/052

- Потребляет граф, который наполняется writer'ами ADR-052 (рёбра) и GraphLifecycleService (узлы).
- entity_id интерпретируется по контракту ADR-051 (CRM-сущность), node_id — внутренний graph node.

---

## 5. C4 — Incremental Projection Materialization + Digest Fix

**Файлы:**
- `services/accounting_binding/application/knowledge_persistence/incremental_materialization.py` (новый)
- `services/accounting_binding/projection/projection_digest.py` (фикс)
- `services/accounting_binding/projection/projection_store.py` (добавлен `put_digest`)

**Тесты:** `services/accounting_binding/tests/knowledge_persistence/test_v2_4_incremental_materialization.py`

### 5.1 Digest Fix (баг)

**Проблема:** `ProjectionDigest.from_revision()` использовал `str(hash(graph))` и `str(hash(meta))`:
- `hash()` нестабилен между процессами (PYTHONHASHSEED рандомизация) → digest «плавает», staleness-проверки ломаются.
- `hash()` падает на dict/list (unhashable) → TypeError на графе/метаданных.

**Решение:**
- `graph_hash = f"{rid}:{rn}"` — детерминированный fingerprint из `(revision_id, revision_number)`. Ревизия иммутабельна → пара (id, number) однозначно идентифицирует состояние.
- `metadata_hash` — через `_stable_serialize()` (json sort_keys, dataclass → asdict), без `hash()`.

### 5.2 Incremental Materialization

**Проблема:** `materialize()` перестраивает все 4 проекции при каждом `integrate()` — дорого и избыточно.

**Решение:** `materialize_incremental(domain_state, registry, store, plan)`:
- Перестраивает только **STALE/MISSING** проекции (digest не совпадает с текущей revision).
- **FRESH** проекции (digest актуален) пропускаются — `skipped_fresh`.
- Уважает BuildPlan: зависимость (ENTITY) перестроена → downstream (AGREEMENT → GRAPH → PROVENANCE) тоже, т.к. digest зависит от revision целиком.
- **Изоляция ошибок** — сломанный builder не роняет остальные проекции (`errors` список).
- **P9** — с пустым store `materialize_incremental()` эквивалентен `materialize()` (полностью перестраиваемо).

### 5.3 Инварианты (Freeze v2, Projection Invariants)

| Инвариант | Как соблюдается |
|-----------|-----------------|
| P1/P2 | Проекция выводится из Domain state (revision) |
| P4 | Store replace-only — `store.put()` только для изменившихся проекций |
| P8 | Детерминизм: digest детерминирован от revision → одинаковое решение skip/rebuild |
| P9 | Полностью перестраиваемо: инкрементальный проход с пустым store == полный |
| P10 | ProjectionVersion = f(knowledge_revision, schema_version) — digest из revision |

---

## 6. API Routes

**Файл:** `backend/api/routes/knowledge.py` (маршруты добавлены в существующий роутер, prefix `/knowledge`)

| Route | Параметры | Сервис |
|-------|-----------|--------|
| `GET /knowledge/related` | `entity_id`, `entity_type` (client/property/organization), `limit` | C1 CrossDocumentIntelligenceService |
| `GET /knowledge/traverse/neighbors` | `entity_id`, `depth`, `entity_type`, `edge_types` | C3 GraphTraversalService |
| `GET /knowledge/traverse/paths` | `source`, `target`, `max_depth` | C3 GraphTraversalService |

Все роуты — read-only, используют `get_session` dependency.

---

## 7. Тесты

```
cd /home/xiag/real-estate-os && PYTHONPATH=.:backend .venv/bin/pytest backend/tests/unit/services/ services/accounting_binding/tests/knowledge_persistence/ -q
```

| Тестовый файл | Кол-во | Покрывает |
|---------------|:---:|-----------|
| `test_cross_document_intelligence.py` | 15 | C1a/b/c: related documents, duplicates, related deals |
| `test_relationship_enrichment.py` | 17 | C2: все enrich_*, score_confidence, confidence_level, provenance |
| `test_graph_traversal.py` | 19 | C3: neighbors, paths, impact_analysis, dependency_traversal, read-only |
| `test_v2_4_incremental_materialization.py` | 11 | C4: digest fix, MISSING/FRESH/STALE, P9, изоляция ошибок |

**Итого: 62 новых теста (C1–C4).** Все зелёные.

> ⚠️ В `backend/tests/unit/services/` есть 92 pre-existing падения в файлах, не относящихся к Wave C (test_knowledge_memory_service, test_lead_service, test_system_job_service, test_task_service, test_deal_service, test_client_service, test_detector и др.) — они падают и на HEAD `02f961d`, вне scope Wave C.

---

## 8. Что не делалось (scope guard)

- ❌ Wave B файлы не тронуты: `ADR-052`, `knowledge_edge_writer.py`, `entity_resolved_consumer.py`, миграция 046.
- ❌ Нет новых consumer'ов (enrichment вызывается через сервис/route, не через Event Backbone) — кандидат на Wave D.
- ❌ Нет embedding-based resolution (ADR-0007 Stage 3) — Wave D.
- ❌ `KnowledgeRuntimeIntegrator` (dead code) не удалён — Wave D cleanup.
- ❌ Нет миграций БД — Wave C не меняет схему.
