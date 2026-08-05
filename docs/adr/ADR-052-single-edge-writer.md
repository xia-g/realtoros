---
status: Accepted
date: 2026-08-01
accepted: 2026-08-02
author: Architect (RealtorOS)
context: Program C Wave B — Single Edge Writer
based_on:
  - Architecture Freeze v2 (2026-07-31)
  - ADR-051 (Entity Resolution Contract)
  - ADR-0007 (Entity Resolution Pipeline)
  - Program C Knowledge Graph Assessment (2026-07-31)
supersedes:
  - KnowledgeGraphBuilder as the only edge writer (batch-only)
extends: Architecture Freeze v2 §1.5 (Knowledge Runtime) — adds sole writer for graph_edges
---

# ADR-052: Single Edge Writer — KnowledgeEdgeWriter и Event-Driven Рёбра

---

## 1. Контекст

### 1.1 Текущее состояние графа

Knowledge Runtime (Freeze v2 §1.5) состоит из двух таблиц: `graph_nodes` и `graph_edges`.

- **Узлы** синхронизируются event-driven: `GraphSyncConsumer` (все entity-события) и `KnowledgeRuntimeConsumer` (`document.ready`) вызывают `GraphLifecycleService.sync_entity()` — upsert по `(source_entity_type, source_entity_id)`.
- **Рёбра** создаются ТОЛЬКО batch-билдером `KnowledgeGraphBuilder.build_full()` (POST `/api/v1/knowledge/rebuild`). Ни один consumer не создаёт рёбра.

**Проверка фактического состояния БД (2026-08-01):**

```
Table "public.graph_edges"
  id, source_node_id FK, target_node_id FK, edge_type varchar(50),
  confidence float8 DEFAULT 1.0, metadata jsonb, created_at, deleted_at
Indexes:
  "graph_edges_pkey" PRIMARY KEY (id)
  "ix_graph_edges_edge_type"          btree (edge_type)
  "ix_graph_edges_source_node_id"     btree (source_node_id)
  "ix_graph_edges_target_node_id"     btree (target_node_id)
  "ix_graph_edges_source_type"        btree (source_node_id, edge_type)
  "ix_graph_edges_target_type"        btree (target_node_id, edge_type)

graph_nodes: 9 rows | graph_edges: 0 rows | deleted edges: 0
```

**Найденные проблемы:**

| # | Проблема | Детали |
|---|----------|--------|
| P1 | ❌ **Нет UNIQUE constraint** на `(source_node_id, target_node_id, edge_type)` | `KnowledgeGraphBuilder._upsert_edge()` использует `ON CONFLICT DO NOTHING (index_elements=[...])` — без уникального индекса PostgreSQL выбрасывает ошибку при повторном insert. Идемпотентность декларирована, но не обеспечена на уровне БД |
| P2 | ❌ **Рёбра устаревают между rebuild'ами** | Граф актуален только сразу после `build_full()`; новые сделки/клиенты/документы не получают рёбер |
| P3 | ❌ **Нет единого словаря edge_type** | Свободная строка `varchar(50)`: в коде встречаются `owns`, `participates_in`, `related_to`, `generated_from`, `refers_to`, `converts_to`, `relates_to` — регистр и значения не консистентны, нет CHECK-ограничения |
| P4 | ❌ **Несколько писателей рёбер** | `KnowledgeGraphBuilder` (batch) + потенциальные ad-hoc вставки; нет единственной точки создания |
| P5 | ❌ **`entity.resolved` не материализуется в графе** | ADR-051 определяет событие `entity.resolved`, но нет consumer'а, который создаёт `SAME_AS` ребро между резолвнутыми сущностями (Gap G1 из assessment) |

### 1.2 Почему сейчас

Program C строит Knowledge Graph vNext. ADR-051 (Wave A) зафиксировал контракт Entity Resolution: `entity.resolved` — событие о тождественности двух сущностей. Без единого writer'а рёбер:

- `entity.resolved` не превращается в `SAME_AS` ребро → cross-document linking невозможен (ключевой запрос «показать все документы клиента»)
- Батч-билдер остаётся единственным способом наполнить граф → граф неактуален между rebuild'ами
- Дубликаты рёбер неизбежны (нет уникального ключа)

### 1.3 Что решает ADR-052

ADR-052 определяет:

1. **KnowledgeEdgeWriter** — единственный создатель рёбер в production (sole writer)
2. **Канонический набор edge types** — BELONGS_TO, REFERENCES, SAME_AS, RELATED_TO и др. (CHECK-ограничение)
3. **Контракт `entity.resolved` → SAME_AS edge** — входной поток для writer'а
4. **Идемпотентность** — `ON CONFLICT (source_node_id, target_node_id, edge_type) DO NOTHING` + UNIQUE index
5. **Ownership** — рёбра принадлежат Knowledge Graph context (не Workflow, не Deal Management)
6. **Роль KnowledgeGraphBuilder** — только bootstrap/восстановление, не production-поток

---

## 2. Решение

### 2.1 KnowledgeEdgeWriter — единственный писатель рёбер

Новый сервис `backend/services/knowledge_edge_writer.py`:

```python
class KnowledgeEdgeWriter:
    """Единственный создатель рёбер (graph_edges) в production."""

    def __init__(self, session): ...

    async def create_edge(
        self, *, source_node_id, target_node_id, edge_type,
        confidence=1.0, metadata=None,
    ) -> bool:
        # INSERT ... ON CONFLICT (source_node_id, target_node_id, edge_type)
        # DO NOTHING  → идемпотентно, replay-safe

    async def create_edge_between_entities(
        self, *, source_entity_type, source_entity_id,
        target_entity_type, target_entity_id,
        edge_type, confidence=1.0, metadata=None,
    ) -> bool:
        # 1) найти source/target узлы по (source_entity_type, source_entity_id)
        #    с fallback на (node_type, entity_id) — покрывает узлы от
        #    GraphSyncConsumer и KnowledgeGraphBuilder
        # 2) если узлы не найдены → warning, пропустить (не создавать узел!)
        # 3) create_edge(...)

    async def handle_entity_resolved(self, payload: dict) -> bool:
        # entity.resolved → SAME_AS ребро (см. §2.3)
```

**Правило sole writer:**

| Поток | Кто создаёт рёбра | Статус |
|-------|-------------------|:------:|
| Production (event-driven) | **KnowledgeEdgeWriter** | ✅ Единственный writer |
| Bootstrap / восстановление | KnowledgeGraphBuilder | ⚠️ Только через `build_full()` (rebuild) |
| Каскадное удаление | GraphLifecycleService (soft delete при удалении узла) | ✅ Не создаёт рёбра |
| Все остальные сервисы | ❌ Запрещено | `entity.resolved` consumer — единственный вход |

**Запрет:** ни один сервис (Workflow, Deal, SLA, Compliance) не пишет в `graph_edges` напрямую. Для связей — emit события, consumer создаст ребро.

### 2.2 Канонический набор edge types

`EdgeType` (str enum) — единый словарь, закреплённый CHECK-ограничением `ck_graph_edges_edge_type`:

| EdgeType | Направление | Семантика | Источник |
|----------|-------------|-----------|----------|
| **BELONGS_TO** | entity → entity | Принадлежность (deal → organization, client → organization) | FK/структурные связи |
| **REFERENCES** | entity → entity | Ссылка (deal → property, document → entity) | FK/экстракция |
| **SAME_AS** | entity ↔ entity | Тождественность (resolution) | `entity.resolved` |
| **RELATED_TO** | entity → entity | Общая семантическая связь | Semantic Engine |
| **OWNS** | client → property | Владение | FK |
| **PARTICIPATES_IN** | client → deal | Участие в сделке | FK |
| **GENERATED_FROM** | deal → document | Сделка порождена документом | ДКП/promoted_deal |
| **CONVERTS_TO** | lead → client | Конверсия лида | lead.converted |
| **MENTIONED_IN** | entity → document | Упоминание в документе (extracted) | document.ready |

**Маппинг legacy-значений** (данные, созданные KnowledgeGraphBuilder до ADR-052):

| Legacy (lowercase) | Canonical |
|--------------------|-----------|
| `owns` | `OWNS` |
| `participates_in` | `PARTICIPATES_IN` |
| `refers_to`, `relates_to` | `REFERENCES` |
| `generated_from` | `GENERATED_FROM` |
| `converts_to` | `CONVERTS_TO` |
| `related_to` | `RELATED_TO` |

### 2.3 Контракт `entity.resolved` → SAME_AS edge

Событие `entity.resolved` (ADR-051 §2.5) — payload по контракту `ResolutionResult`:

```json
{
  "event_type": "entity.resolved",
  "aggregate_type": "Client",
  "aggregate_id": "<source_entity_id>",
  "payload": {
    "entity_type": "client",
    "status": "RESOLVED",
    "source_entity_id": "11111111-1111-1111-1111-111111111111",
    "target_entity_id": "22222222-2222-2222-2222-222222222222",
    "confidence": 0.97,
    "strategy": "exact_inn",
    "evidence": {"inn": "770100045451234"}
  }
}
```

**Обработка `EntityResolvedConsumer`:**

```
entity.resolved
├── 1. Извлечь entity_type, source_entity_id, target_entity_id
│      (payload → fallback на aggregate_type/aggregate_id)
├── 2. Обеспечить существование узлов: GraphLifecycleService.sync_entity()
│      для source и target (идемпотентный upsert) — завершает real-time граф
├── 3. KnowledgeEdgeWriter.create_edge_between_entities(
│        source_entity_type=entity_type, source_entity_id=source,
│        target_entity_type=entity_type, target_entity_id=target,
│        edge_type=SAME_AS, confidence=confidence,
│        metadata={strategy, evidence, resolution_status})
└── 4. commit
```

**Правила:**
- Пропуск при отсутствии `target_entity_id` (статус `AMBIGUOUS`/`CREATED` — не создаёт SAME_AS)
- `confidence` берётся из payload (default 1.0)
- `strategy` и `evidence` сохраняются в `metadata` — аудируемость решения
- Повторная доставка (replay) безопасна: BaseConsumer dedup по `event_id` + `ON CONFLICT DO NOTHING`

### 2.4 Идемпотентность

Два уровня защиты:

| Уровень | Механизм | Гарантия |
|---------|----------|----------|
| Delivery | `BaseConsumer` + `consumer_processed_events` (dedup по event_id) | Событие обрабатывается один раз |
| Storage | UNIQUE index `uq_graph_edges_source_target_type` на `(source_node_id, target_node_id, edge_type)` + `ON CONFLICT DO NOTHING` | Ребро физически не может задвоиться |

**Миграция `046_add_graph_edge_constraints`:**
1. Маппинг legacy edge_type → canonical (UPDATE)
2. Дедупликация существующих дублей (DELETE ... USING ...)
3. `CREATE UNIQUE INDEX uq_graph_edges_source_target_type ON graph_edges (source_node_id, target_node_id, edge_type)`
4. `ALTER TABLE graph_edges ADD CONSTRAINT ck_graph_edges_edge_type CHECK (edge_type IN (...))`

### 2.5 Ownership

| Аспект | Значение |
|--------|----------|
| **Владелец** | Knowledge Graph bounded context (Freeze v2 §1.5) |
| **Единственный writer рёбер** | `KnowledgeEdgeWriter` (через `EntityResolvedConsumer` в production) |
| **Единственный writer узлов** | `GraphLifecycleService` (через GraphSyncConsumer / KnowledgeRuntimeConsumer) |
| **Не владеют рёбрами** | Workflow, Deal Management, Automation, SLA, Compliance — могут только эмитить события |
| **Bootstrap** | `KnowledgeGraphBuilder.build_full()` — только ручной rebuild |

---

## 3. Последствия

### 3.1 Positive

✅ **Real-time граф** — `entity.resolved` немедленно материализуется в `SAME_AS` ребро; граф перестаёт зависеть от ручных rebuild'ов (устраняет G1, G6, G7, G21–G24)

✅ **Идемпотентность на уровне БД** — UNIQUE index + `ON CONFLICT DO NOTHING`; replay событий безопасен (устраняет P1)

✅ **Единый словарь edge types** — CHECK-ограничение + `EdgeType` enum; нет разнобоя в регистре/значениях (устраняет P3)

✅ **Чёткий ownership** — единственный writer рёбер; аудит «кто создал ребро» тривиален (устраняет P4)

✅ **Аудит resolution** — `strategy`/`evidence` сохраняются в metadata ребра; видно, почему система связала две сущности

✅ **Починка KnowledgeGraphBuilder** — `ON CONFLICT DO NOTHING` наконец работает (индекс создан); batch-путь не ломается

### 3.2 Negative

❌ **CHECK-ограничение жёсткое** — новый edge_type требует миграции (ALTER CONSTRAINT); нельзя вставить произвольную строку

❌ **Пропуск рёбер при отсутствии узлов** — если source/target узлы не существуют, ребро не создаётся (warning в логах); требуется `entity.created`/`entity.updated` до `entity.resolved`

❌ **Значительная часть связей пока вне потока** — FK-рёбра (OWNS, PARTICIPATES_IN) по-прежнему создаются только batch-билдером; event-driven FK-рёбра — отдельные волны (SemanticRelationshipConsumer и др.)

### 3.3 Влияние на Bounded Contexts

| Bounded Context | Влияние |
|:----------------|:--------|
| **Knowledge Graph** | Владеет рёбрами: `KnowledgeEdgeWriter` + `EntityResolvedConsumer`. Добавлен consumer `entity.resolved` |
| **Entity Resolution** | Эмитит `entity.resolved` → Knowledge Graph материализует SAME_AS. Без изменений в ER-контракте |
| **Deal Management** | Не пишет в граф. Рёбра deal → participants/organization — будущие волны через события |
| **Business Workflows / Automation** | Без изменений. Прямые записи в graph_edges запрещены |
| **Document Intake** | `document.ready` по-прежнему создаёт узлы; semantic edges — будущая волна |

### 3.4 Совместимость

| Слой | Статус | Примечание |
|:-----|:-------|:-----------|
| **API** | ✅ Совместимо | Новый consumer; endpoints не меняются |
| **Event Backbone** | ✅ Совместимо | `entity.resolved` добавляется в реестр consumer'ов; `EVENT_TYPES` не расширяется (graph_sync не подписывается) |
| **Database** | ⚠️ Аддитивная миграция | UNIQUE index + CHECK constraint; legacy edge_type маппятся |
| **KnowledgeGraphBuilder** | ⚠️ Обновлён | Эмитит canonical edge types (EdgeType enum) |
| **GraphLifecycleService** | ✅ Совместимо | Каскадный soft delete рёбер не меняется |

---

## 4. Статус

**Accepted** — принято 2026-08-02 (Program C, Wave B review). Реализация: `KnowledgeEdgeWriter` + `EntityResolvedConsumer` + миграция 046; I13 verified (Architecture Freeze v3 §4).

---

## 5. Связь с другими ADR

| ADR | Отношение |
|:----|:----------|
| ADR-051 | Потребляет `entity.resolved`; материализует ResolutionResult в SAME_AS ребро |
| ADR-001 | Event Backbone — регистрация consumer'а на `entity.resolved` |
| ADR-0007 | Entity Resolution Pipeline — источник `entity.resolved` |
| ADR-050 (планируется) | Knowledge Graph как bounded context — владелец graph_edges |
| ADR-030 | Append-only Event Log — `metadata.evidence` аудируем через событие |
| ADR-005 | Multi-org изоляция — рёбра в рамках organization_id (через узлы) |

---

## Appendix A: Сравнение «до» и «после»

| Аспект | До ADR-052 | После ADR-052 |
|:-------|:-----------|:--------------|
| **Кто создаёт рёбра** | Только KnowledgeGraphBuilder (batch) | KnowledgeEdgeWriter (event-driven) + builder (bootstrap) |
| **Уникальность** | Нет constraint; ON CONFLICT сломан | UNIQUE `(source_node_id, target_node_id, edge_type)` |
| **edge_type** | Свободная строка (7 разрозненных значений) | Enum + CHECK (9 канонических типов) |
| **entity.resolved** | Не обрабатывается | → SAME_AS ребро с strategy/evidence в metadata |
| **Актуальность графа** | Только после rebuild | Реальное время (для resolution-событий) |
| **Писатели** | Множественные (неявно) | Один (sole writer) |

## Appendix B: Основание

| Документ | Роль |
|----------|------|
| `docs/architecture/program-c-knowledge-graph-assessment.md` | Gap-анализ G1, G6–G9, G21–G24; ADR-052 candidate |
| `docs/adr/ADR-051-entity-resolution-contract.md` | Контракт `entity.resolved`, ResolutionResult payload |
| `docs/architecture/architecture-freeze-v2.md` | Freeze v2 §1.5 — Knowledge Runtime ownership |
| `docs/adr/0007-entity-resolution.md` | Pipeline resolution — источник событий |
| `backend/ai/graph/__init__.py` | KnowledgeGraphBuilder — текущий batch-путь |
| `backend/infrastructure/consumers/graph_sync_consumer.py` | Существующий node-sync consumer |
| `backend/models/graph_edge.py` | GraphEdge ORM модель |
| `backend/migrations/versions/005_add_knowledge_foundation.py` | Создание graph_edges (без unique constraint) |
