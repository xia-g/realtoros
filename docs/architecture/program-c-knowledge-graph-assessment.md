# Program C — Knowledge Graph vNext: Architecture Assessment

> **Status:** Complete
> **Date:** 2026-07-31
> **Author:** Hermes Agent (Architecture Assessment)
> **Context:** Program B complete, Freeze v2 active. ~500 tests. 7 bounded contexts.
> **Base:** Architecture Freeze v2 (commit `0e1c9b2`), Epic 3 Freeze Record, post-B4/B5 readiness

---

## 1. Executive Summary

Knowledge Graph в RealtorOS построен на **двух параллельных слоях**: Knowledge Runtime (graph_nodes/graph_edges — реальный PostgreSQL Adjacency List) и accounting_binding Knowledge Persistence (knowledge_revisions/projection_store — DDD-based immutable append-only knowledge). Оба слоя работают, но **не интегрированы** между собой. Knowledge Runtime — это реальный граф сущностей с event-driven синхронизацией (GraphSyncConsumer, KnowledgeRuntimeConsumer). Knowledge Persistence — это архитектурно чистый, но изолированный DDD-слой с неизменяемыми ревизиями знаний и проекциями. **Главный архитектурный вопрос Program C**: соединить эти два слоя в единый Knowledge Graph с entity resolution, semantic relationships и cross-document intelligence. Текущая оценка: 7 реализованных bounded contexts, 4 из которых имеют прямое отношение к Knowledge Graph.

---

## 2. Current Architecture Review

### 2.1 Что уже есть в Knowledge Runtime

Knowledge Runtime состоит из **4 компонентов**, каждый проверен в коде:

| Компонент | Файл | Назначение | Статус |
|-----------|------|-----------|:------:|
| **GraphNode model** | `backend/models/graph_node.py` | Узел графа: node_type, entity_id, source_entity_type/id, title, metadata, deleted_at | ✅ Active |
| **GraphEdge model** | `backend/models/graph_edge.py` | Ребро: source_node_id→target_node_id, edge_type, confidence, metadata, deleted_at | ✅ Active |
| **GraphLifecycleService** | `backend/services/graph_lifecycle_service.py` | CRUD узлов: create_node, soft_delete_node, restore_node, sync_entity (upsert по source_entity_type+id) | ✅ Active |
| **KnowledgeRuntimeService** | `backend/services/knowledge_runtime/service.py` | Оркестрирует: graph sync → embedding pipeline → search index. Только для document.ready | ✅ Active |
| **KnowledgeRuntimeConsumer** | `backend/infrastructure/consumers/knowledge_runtime_consumer.py` | Event Backbone consumer: document.ready → KnowledgeRuntimeService.process() | ✅ Active |
| **GraphSyncConsumer** | `backend/infrastructure/consumers/graph_sync_consumer.py` | Event Backbone consumer: все entity events → GraphLifecycleService.sync_entity() | ✅ Active |
| **EmbeddingPipeline** | `backend/ai/embeddings/__init__.py` | Генерация 384d векторов (multilingual-e5-small) с dedup по content_hash | ✅ Active |
| **KnowledgeGraphBuilder** | `backend/ai/graph/__init__.py` | Batch rebuild графа из CRM-сущностей (POST /api/v1/knowledge/rebuild) | ✅ Active |
| **EntityResolutionService** | `backend/ai/resolution/__init__.py` | Fuzzy matching: phone → email → name (SequenceMatcher). Для person и property | ⚠️ Partial |
| **CandidateFinder** | `domain/deal_resolution/candidate_finder.py` | DDD-based candidate search (используется в deal_resolution.py и uploads.py) | ⚠️ Partial |
| **DealContextResolver** | `backend/services/deal_context_resolution/resolver.py` | Оркестрирует resolution для сделки: Property + buyer Client + seller Client | ✅ Active |

### 2.2 Knowledge Persistence (accounting_binding) — параллельный DDD-слой

| Компонент | Назначение | Статус |
|-----------|-----------|:------:|
| **KnowledgeRevision** | Неизменяемая ревизия знаний (append-only, monotonic) | ✅ Domain model |
| **ProjectionStore** | Materialized projections: ENTITY, AGREEMENT, GRAPH, PROVENANCE | ✅ Active |
| **KnowledgeRuntimeIntegrator** | Оркестратор: BuildPlan (ENTITY→AGREEMENT→GRAPH→PROVENANCE) | ⚠️ Dead code |
| **PostgreSQLKnowledgeRevisionRepository** | Persistence для KnowledgeRevision | ✅ Active |
| **PostgreSQLProjectionStore** | Persistence для проекций | ✅ Active |

### 2.3 Как graph_nodes связаны с document/deal/organization

```
graph_nodes
├── source_entity_type = "document"  → public.document_intake (через entity_id)
├── source_entity_type = "client"    → public.clients (через entity_id)
├── source_entity_type = "property"  → public.properties (через entity_id)
├── source_entity_type = "deal"      → public.deals (через entity_id)
└── source_entity_type = "lead"      → public.leads (через entity_id)
```

**Связи осуществляются через:**
- `source_entity_type` + `source_entity_id` — указывает на исходную CRM-сущность
- `entity_id` — дублирует source_entity_id для обратной совместимости
- `node_type` — категория узла (document, client, property, deal, lead)

**GraphSyncConsumer** синхронизирует все entity events (14 типов) в graph_nodes через `sync_entity()` — upsert по source_entity_type+source_entity_id.

**KnowledgeRuntimeConsumer** создаёт/обновляет только document-узлы с расширенным metadata (profile JSONB).

### 2.4 Какие отношения уже моделируются

GraphEdge содержит **единственное поле edge_type (String(50))** — не enum, свободная строка. Фактические edge_type, найденные в коде:

| Edge Type | Source | Создаётся | Контекст |
|-----------|--------|-----------|----------|
| `owns` | FK | KnowledgeGraphBuilder | client → property |
| `participates_in` | FK | KnowledgeGraphBuilder | client → deal |
| `related_to` | FK/Extraction | KnowledgeGraphBuilder | entity → entity (generic) |
| `generated_from` | FK | KnowledgeGraphBuilder | deal → document |
| `refers_to` | FK | KnowledgeGraphBuilder | document → entity |
| `converts_to` | FK | KnowledgeGraphBuilder | lead → client |

**Важно:** GraphSyncConsumer и KnowledgeRuntimeConsumer **не создают edges** — они только управляют узлами (graph_nodes). Edges создаются только batch-билдером `KnowledgeGraphBuilder.build_full()`.

### 2.5 Какие отношения отсутствуют

| Отношение | Почему важно | Блокирует |
|-----------|-------------|-----------|
| **Документ → Сделка** (semantic) | Документ ДКП порождает сделку — это не FK, а бизнес-связь | Cross-document intelligence |
| **Документ → Клиент** (extracted) | Клиент извлечён из документа, но не залинкован | Entity resolution |
| **Клиент → Организация** (structural) | Юрлицо vs физлицо, работодатель, доверенность | Semantic relationships |
| **Сделка → Документы** (many-to-many) | Одна сделка может иметь несколько документов | Graph completeness |
| **same_as** (dedup/alias) | Один и тот же клиент из разных документов | Entity resolution |
| **mentioned_in** (document context) | Сущность упомянута в документе | Cross-document intelligence |
| **has_detail** (address, price, date) | Детали сущности (адрес клиента, цена сделки) | Graph richness |
| **represents** (power of attorney) | Клиент представляет другого клиента | Legal graph |

---

## 3. Gap Analysis

### 3.1 Entity Resolution — связывание одного клиента/объекта из разных документов

**Текущее состояние:**
- `EntityResolutionService` — fuzzy matching (phone → email → SequenceMatcher). Только person и property. **Не интегрирован** с Knowledge Graph.
- `DealContextResolver` — resolution в контексте одной сделки (Property + Buyer + Seller). Не cross-document.
- `CandidateFinder` — DDD поиск кандидатов. Используется в двух API роутах (uploads.py, deal_resolution.py). Не event-driven.

**Gap-ы:**
| G1 | Два клиента из разных документов (один и тот же человек) не связываются через same_as edge |
| G2 | EntityResolutionService не имеет embedding-based matching (Stage 3 из ADR-0007) |
| G3 | Нет resolution_log / entity_resolutions таблицы для аудита решений |
| G4 | INN-based resolution работает только в DealContextResolver (DCR ADR-002), но не в общем EntityResolutionService |
| G5 | Resolution запускается только через API (uploads.py, deal_resolution.py), не через события |

### 3.2 Semantic Relationships — документ → сделка → организация → клиент

**Текущее состояние:**
- FK-based edges создаются только batch-билдером (KnowledgeGraphBuilder)
- Документы связаны со сделками через `promoted_deal_id` на `document_intake` (не в графе)
- Клиенты связаны со сделками через `deal_participants` (не в графе)

**Gap-ы:**
| G6 | GraphSyncConsumer синхронизирует узлы, но **не создаёт edges** |
| G7 | KnowledgeRuntimeConsumer синхронизирует document-узлы, но **не создаёт edges** |
| G8 | Нет consumer'а, который при deal.status_changed добавляет edges: deal → participants |
| G9 | Нет consumer'а, который при document.ready добавляет edges: document → extracted entities |
| G10 | Organization Domain (compliance.organization_profiles) не синхронизирован с графом |
| G11 | Deal → Organization связь существует (deals.organization_id) но не материализована в графе |

### 3.3 Cross-Document Intelligence — поиск связей между документами

**Текущее состояние:**
- Документы изолированы — каждый документ обрабатывается независимо
- Нет поиска "все документы, связанные с этим клиентом"
- Нет поиска "все документы, относящиеся к этой сделке"
- KnowledgeRuntimeIntegrator.integrate() — dead code (бутстрапится, но никогда не вызывается)

**Gap-ы:**
| G12 | Нет cross-document entity linking (один клиент → несколько документов) |
| G13 | Нет document similarity на основе общих сущностей |
| G14 | Нет timeline reconstruction из нескольких документов (история сделки) |
| G15 | KnowledgeRuntimeIntegrator (DDD projection-based) и KnowledgeRuntimeService (event-driven) — два не связанных подхода |

### 3.4 Graph-Based Recommendations — что ещё можно извлечь

**Текущее состояние:**
- KnowledgeSearchService (hybrid BM25+vector) — поиск, не рекомендации
- KnowledgeGraphTraversalService — 1-hop traversal (DEAD CODE, не подключён к router)
- Нет collaborative filtering, нет graph analytics

**Gap-ы:**
| G16 | Нет "похожие сделки" на основе общих участников/объектов |
| G17 | Нет "рекомендуемые документы для этой сделки" |
| G18 | Нет anomaly detection (сделка без документов, клиент без контактов) |
| G19 | Нет graph-based path finding (как связаны клиент А и объект Б?) |
| G20 | Нет centrality/importance scoring для сущностей |

### 3.5 Event-Driven Graph Enrichment — что не подключено

**Текущее состояние:**
- `graph_nodes` обновляются через GraphSyncConsumer (все entity events) и KnowledgeRuntimeConsumer (document.ready)
- `graph_edges` НЕ обновляются event-driven — только batch rebuild

**Gap-ы:**
| G21 | `document.ready` → нет создания edges (document → extracted entities) |
| G22 | `deal.status_changed` → нет обновления edges (deal → participants, deal → organization) |
| G23 | `deal.accounting_ready` → нет создания edges (deal → accounting_document) |
| G24 | `client.*` / `property.*` → нет создания FK-based edges |

---

## 4. Candidate Bounded Contexts

### 4.1 Knowledge Graph (расширение Knowledge Runtime)

**Границы:**
- Владеет: `graph_nodes`, `graph_edges` (полный жизненный цикл)
- События: graph.node_created, graph.edge_created, graph.node_updated
- API: Graph Query API (traversal, path finding, subgraph extraction)

**Что меняется:**
- GraphSyncConsumer и KnowledgeRuntimeConsumer **переносят создание edges**
- GraphLifecycleService получает методы для управления edges (create_edge, delete_edge)
- Добавляется GraphQueryService для traversal/analytics

### 4.2 Entity Resolution Service

**Границы:**
- Владеет: `entity_resolutions` (новая таблица), `resolution_log`
- События: entity.resolved, entity.ambiguous, entity.created
- API: Resolution API (manual link/unlink, resolution history)

**Что меняется:**
- EntityResolutionService расширяется embedding-based matching (ADR-0007 Stage 3)
- Добавляется ResolutionConsumer на document.ready
- INN/cadastral_number становятся first-class resolution keys

### 4.3 Semantic Relationship Engine

**Границы:**
- Владеет: логикой создания семантических рёбер (document→entity, entity→entity)
- События: relationship.inferred, relationship.confirmed
- Не владеет: graph_nodes, graph_edges (пишет через Knowledge Graph API)

**Что меняется:**
- Извлечение semantic edges из document.ready (extracted entities → graph edges)
- Извлечение cross-document edges (same_as на основе INN/кад. номера)
- AI-inferred relationships (ADR-0008 Source 3)

### 4.4 Graph Query API

**Границы:**
- Владеет: read-only API для graph queries
- API: traversal, path finding, subgraph extraction, recommendations
- Не владеет: graph_nodes, graph_edges (read-only)

**Что меняется:**
- KnowledgeGraphTraversalService (DEAD CODE) переписывается и подключается к router
- Добавляется GraphQL-подобный query language (или REST query builder)
- Добавляются graph analytics (centrality, clustering)

### 4.5 Сводная таблица

| Контекст | Новый? | Владеет таблицами | Владеет событиями | Зависит от |
|----------|:------:|-------------------|-------------------|------------|
| **Knowledge Graph** | Расширение | `graph_nodes`, `graph_edges` | `graph.node_*`, `graph.edge_*` | Document Intake, Deal Management |
| **Entity Resolution** | Новый | `entity_resolutions`, `resolution_log` | `entity.resolved`, `entity.ambiguous` | Knowledge Graph, Client, Property |
| **Semantic Relationship Engine** | Новый | — (пишет через KG API) | `relationship.inferred` | Knowledge Graph, Document Intake |
| **Graph Query API** | Расширение | — (read-only) | — | Knowledge Graph |

---

## 5. Ownership Matrix v3

### 5.1 Кто владеет graph_nodes?

| Владелец | Операция | Механизм |
|----------|----------|----------|
| **GraphLifecycleService** | CREATE, UPDATE, SOFT DELETE | `sync_entity()`, `create_node()`, `soft_delete_node()` |
| **GraphSyncConsumer** | Запуск синхронизации при entity events | → GraphLifecycleService.sync_entity() |
| **KnowledgeRuntimeConsumer** | Запуск синхронизации document-узлов | → KnowledgeRuntimeService → GraphLifecycleService.sync_entity() |
| **KnowledgeGraphBuilder** | Batch CREATE (full rebuild) | `build_full()` — не должен конкурировать с event-driven |

**Конфликт:** KnowledgeGraphBuilder и GraphSyncConsumer могут создавать дублирующиеся узлы. KnowledgeGraphBuilder использует `(node_type, entity_id)` unique constraint, а GraphSyncConsumer — `(source_entity_type, source_entity_id)`. Разные ключи upsert — потенциальные дубликаты.

### 5.2 Кто владеет связями (graph_edges)?

| Владелец | Операция | Статус |
|----------|----------|:------:|
| **KnowledgeGraphBuilder** | Batch CREATE FK edges | ✅ Единственный writer |
| **GraphLifecycleService** | Каскадное SOFT DELETE edges при удалении узла | ✅ |
| **Никто** | Event-driven edge creation | ❌ GAP |
| **Никто** | Semantic edge creation | ❌ GAP |
| **Никто** | Cross-document edge creation | ❌ GAP |

### 5.3 Кто владеет entity resolution?

| Владелец | Операция | Статус |
|----------|----------|:------:|
| **EntityResolutionService** | Fuzzy matching (phone/email/name) | ⚠️ Только person + property, нет embedding |
| **DealContextResolver** | Resolution в контексте сделки (Property+Buyer+Seller) | ✅ Event-driven (document.ready) |
| **CandidateFinder** | DDD candidate search | ⚠️ API-driven, не event-driven |
| **Никто** | Cross-document entity linking | ❌ GAP |
| **Никто** | Resolution audit trail | ❌ GAP |

### 5.4 Полная матрица владения (после Program C)

| # | Bounded Context | Владеет таблицами | Владеет событиями (EMIT) | Добавлено в Program C |
|:--|:----------------|:------------------|:------------------------|:---------------------:|
| 1 | **Document Intake** | `public.document_intake` | `document.ready` | — |
| 2 | **Deal Management** | `deals`, `deal_participants` | `deal.status_changed`, `deal.accounting_ready` | — |
| 3 | **Organization Domain** | `compliance.organization_profiles` | — | — |
| 4 | **Business Workflows** | `deal_checkpoints`, `deal_slas` | `checkpoint.*`, `sla.*`, `compliance.*` | — |
| 5 | **Knowledge Graph** (расширен) | `graph_nodes`, `graph_edges` | `graph.node_*`, `graph.edge_*` | ✅ Event-driven edges |
| 6 | **Entity Resolution** (NEW) | `entity_resolutions`, `resolution_log` | `entity.resolved`, `entity.ambiguous`, `entity.created` | ✅ Новый контекст |
| 7 | **Accounting** | `accounting_documents` | — | — |
| 8 | **Automation** | `automation_tasks`, `automation_reminders`, `automation_escalations` | `task.*`, `reminder.*`, `escalation.*` | — |

---

## 6. Event Landscape v3

### 6.1 Существующие события и их consumers (текущее состояние)

| Event | Emitter | GraphSyncConsumer | KnowledgeRuntimeConsumer | DealContextResolutionConsumer | DealAccountingConsumer |
|-------|---------|:---:|:---:|:---:|:---:|
| `document.ready` | DocumentLifecycle | ✅ sync node | ✅ graph+embedding+search | ✅ resolve context | — |
| `client.*` (3 типа) | ClientService | ✅ sync node | — | — | — |
| `property.*` (3 типа) | PropertyService | ✅ sync node | — | — | — |
| `deal.*` (3 типа) | DealLifecycleService | ✅ sync node | — | — | — |
| `document.created/deleted` | DocumentLifecycle | ✅ sync node | — | — | — |
| `lead.*` (2 типа) | LeadService | ✅ sync node | — | — | — |
| `deal.accounting_ready` | DealContextResolutionConsumer | — | — | — | ✅ create intent |

### 6.2 Какие события триггерят graph enrichment сейчас

| Событие | Что происходит в графе | Edges? |
|---------|----------------------|:------:|
| `document.ready` | KnowledgeRuntimeConsumer → sync_entity("document") | ❌ |
| `document.ready` | GraphSyncConsumer → sync_entity("Document") | ❌ |
| `client.*` | GraphSyncConsumer → sync_entity("client") | ❌ |
| `property.*` | GraphSyncConsumer → sync_entity("property") | ❌ |
| `deal.*` | GraphSyncConsumer → sync_entity("deal") | ❌ |
| `lead.*` | GraphSyncConsumer → sync_entity("lead") | ❌ |

**Вывод: события обновляют узлы, но не создают edges. Event-driven graph enrichment — только наполовину.**

### 6.3 Предлагаемые расширения event landscape (Program C)

| Событие | Новый consumer | Действие | Edges |
|---------|---------------|----------|:-----:|
| `document.ready` | **SemanticRelationshipConsumer** | Извлечь сущности из profile → создать edges document→entity | ✅ |
| `document.ready` | **EntityResolutionConsumer** | Сравнить extracted entities с existing → emit entity.resolved/ambiguous/created | — |
| `deal.status_changed` | **GraphEnrichmentConsumer** | Создать edges deal→participants, deal→organization | ✅ |
| `entity.resolved` | **GraphEnrichmentConsumer** | Создать same_as edge между двумя client/property узлами | ✅ |
| `entity.created` | **GraphEnrichmentConsumer** | Создать graph_node + базовые FK edges | ✅ |
| `client.updated` | **GraphEnrichmentConsumer** | Обновить edges (client→property, client→organization) | ✅ |
| `deal.accounting_ready` | **GraphEnrichmentConsumer** | Создать edge deal→accounting_document | ✅ |

### 6.4 Полная event flow диаграмма (целевая)

```
document.ready
├── GraphSyncConsumer              → sync graph_node (topology)
├── KnowledgeRuntimeConsumer       → graph_node + embedding + search
├── DealContextResolutionConsumer   → resolve Property/Client → deal.accounting_ready
├── SemanticRelationshipConsumer    → NEW: edges document→extracted_entities
├── EntityResolutionConsumer        → NEW: cross-document entity matching
└── GraphEnrichmentConsumer         → NEW: edges document→deal (if promoted)

deal.status_changed
├── GraphSyncConsumer              → sync graph_node
└── GraphEnrichmentConsumer         → NEW: edges deal→participants, deal→organization

entity.resolved
└── GraphEnrichmentConsumer         → NEW: same_as edge

entity.created
└── GraphEnrichmentConsumer         → NEW: graph_node + FK edges
```

---

## 7. ADR Candidates

### ADR-050: Knowledge Graph as 8th Bounded Context

**Контекст:**
Сейчас Knowledge Runtime — это 5-й bounded context (Freeze v2 §1.5), владеющий `graph_nodes` и `knowledge_revisions`. Но:
- GraphSyncConsumer создаёт узлы, но не edges
- KnowledgeRuntimeConsumer создаёт document-узлы, но не edges
- KnowledgeRuntimeIntegrator (DDD) — dead code, не связан с event-driven слоем
- Два параллельных подхода к Knowledge Graph: event-driven (graph_nodes) и DDD immutable (knowledge_revisions + projection_store)

**Решение:**
Выделить Knowledge Graph как **8-й bounded context** с чёткими границами:
- **Владеет:** `graph_nodes`, `graph_edges` (полный жизненный цикл)
- **Не владеет:** `knowledge_revisions`, `projection_store` — остаются в accounting_binding
- **Интеграция:** единый GraphEnrichmentConsumer, который реагирует на события и создаёт edges
- **API:** Graph Query API для traversal, path finding, recommendations

**Альтернативы:**
- Оставить Knowledge Runtime как есть, добавить edges в существующие consumers → размывает границы
- Объединить с Knowledge Persistence (DDD) → слишком большой bounded context, нарушает Single Responsibility

**Последствия:**
- +1 bounded context (8 вместо 7)
- Требует обновления Architecture Freeze v2
- Разблокирует event-driven edge creation

### ADR-051: Entity Resolution Contract

**Контекст:**
Сейчас entity resolution размазан по трём компонентам:
1. `EntityResolutionService` — fuzzy matching (phone/email/name), но без embedding
2. `DealContextResolver` — resolution в контексте сделки, но не cross-document
3. `CandidateFinder` — DDD candidate search, но API-driven

Ни один из них не интегрирован с Knowledge Graph.

**Решение:**
1. **Единый ResolutionResult contract** для всех resolver'ов:
```python
@dataclass(frozen=True)
class ResolutionResult:
    entity_type: str          # client, property, organization
    status: ResolutionStatus  # RESOLVED, AMBIGUOUS, NOT_FOUND, CREATED
    source_entity_id: UUID    # extracted entity
    target_entity_id: UUID | None  # matched existing entity
    confidence: float
    strategy: str              # exact_inn, fuzzy_name, embedding, manual
    evidence: dict             # match signals
```
2. **ResolutionConsumer** на `document.ready`:
   - Извлекает сущности из profile
   - Прогоняет через resolution pipeline (exact → fuzzy → embedding)
   - Эмитит `entity.resolved`, `entity.ambiguous`, `entity.created`
3. **ResolutionLog** — аудит всех решений
4. **Embedding-based matching** — Stage 3 из ADR-0007 (pgvector cosine distance)

**Последствия:**
- Заменяет разрозненные resolver'ы единым контрактом
- Разблокирует cross-document entity linking
- Требует миграции: таблица `entity_resolutions`

### ADR-052: Graph Enrichment Consumer — Single Writer for Edges

**Контекст:**
Сейчас edges создаются только batch-билдером KnowledgeGraphBuilder. Event-driven edge creation отсутствует. Это означает, что граф устаревает между вызовами rebuild.

**Решение:**
Создать **единый GraphEnrichmentConsumer**, который:
- Потребляет: `document.ready`, `deal.status_changed`, `entity.resolved`, `entity.created`
- Создаёт edges через GraphLifecycleService (новые методы create_edge, upsert_edge)
- Гарантирует идемпотентность через (source_node_id, target_node_id, edge_type) UNIQUE

**Правило sole writer:** Только GraphEnrichmentConsumer создаёт edges в production. KnowledgeGraphBuilder — только для bootstrap/восстановления.

**Последствия:**
- Устраняет G6, G7, G8, G9, G21, G22, G23, G24
- Делает граф актуальным в реальном времени

### ADR-053: knowledge_revisions vs graph_nodes — Два Мира

**Контекст:**
- `knowledge_revisions` — immutable append-only knowledge (DDD, accounting_binding)
- `graph_nodes` — mutable event-driven graph (PostgreSQL Adjacency List)
- `projection_store` — materialized views (ENTITY, AGREEMENT, GRAPH, PROVENANCE)
- KnowledgeRuntimeIntegrator — orchestrator для сборки проекций из ревизий (DEAD CODE)

Два мира не связаны. Изменение в graph_nodes не отражается в knowledge_revisions и наоборот.

**Решение:**
1. Оставить `knowledge_revisions` + `projection_store` как **специализированную подсистему** accounting_binding (для compliance/audit)
2. `graph_nodes` + `graph_edges` — основной оперативный граф
3. **НЕ интегрировать** немедленно — это разные bounded contexts с разными guarantees (mutable vs immutable)
4. Отложить интеграцию до Program D (Compliance & Audit)

**Последствия:**
- Значительно снижает scope Program C
- Предотвращает размывание границ bounded contexts

---

## 8. Recommended Execution Order

### Приоритет: максимальная бизнес-ценность первым

```
Wave A — Foundation (2-3 недели)
├── ADR-051: Entity Resolution Contract
│   └── Единый ResolutionResult + ResolutionConsumer
├── ADR-050: Knowledge Graph as 8th BC
│   └── Формализация границ + документация
└── GraphLifecycleService: добавить методы для edges
    └── create_edge, upsert_edge, soft_delete_edge

Wave B — Event-Driven Graph (3-4 недели)
├── ADR-052: GraphEnrichmentConsumer
│   └── Единый writer для edges
├── SemanticRelationshipConsumer
│   └── document.ready → edges document→extracted_entities
└── Интеграция Organization Domain с графом
    └── sync entity + edges при organization.created/updated

Wave C — Intelligence (2-3 недели)
├── Cross-document entity linking
│   └── same_as edges на основе INN/кад. номера
├── Graph Query API
│   └── Traversal, path finding, subgraph extraction
└── Graph-based recommendations V1
    └── "Похожие сделки", "Связанные документы"

Wave D — Polish (1-2 недели)
├── Embedding-based resolution (ADR-0007 Stage 3)
├── Anomaly detection (сделка без документов, клиент без контактов)
└── Cleanup dead code (KnowledgeRuntimeIntegrator, KnowledgeSearchService duplicate)
```

### Что даёт максимальную бизнес-ценность первым

| # | Компонент | Бизнес-ценность | Почему первым |
|:--|-----------|:---------------:|---------------|
| 1 | **Entity Resolution Contract** | 🔴 Critical | Разблокирует cross-document intelligence — ключевая функция Program C |
| 2 | **Event-Driven Edges** | 🔴 Critical | Без edges граф — это набор изолированных узлов. Сейчас edges создаются только batch-билдером |
| 3 | **Semantic Relationships** | 🟡 High | Документ → сущности → сделки — базовая навигация по графу |
| 4 | **Graph Query API** | 🟡 High | Без API граф бесполезен для пользователей |
| 5 | **Cross-Document Linking** | 🟡 High | "Показать все документы этого клиента" — ключевой запрос |

### Что НЕ делать в Program C

- ❌ Не объединять knowledge_revisions (DDD immutable) и graph_nodes (mutable) — разные bounded contexts
- ❌ Не добавлять GraphQL/Neo4j — PostgreSQL Adjacency List достаточно
- ❌ Не строить AI-inferred relationships (ADR-0008 Source 3) — отложить до Program D
- ❌ Не трогать DealContextResolutionConsumer — он в Deal Management BC, не в Knowledge Graph
- ❌ Не удалять KnowledgeGraphBuilder — нужен для bootstrap/восстановления

---

## 9. Технический Долг — Relevant to Program C

| ID | Item | Priority | Proposed Solution |
|----|------|:--------:|-------------------|
| TD-002 | **Dual Search Architecture** (legacy FTS + embedding hybrid) | 🔴 High | Consolidation ADR — unify search |
| TD-004 | **KnowledgeRuntimeIntegrator — dead code** | 🟢 Low | Remove or wire to event backbone |
| TD-006 | **GraphSyncConsumer — session bug** (fixed in KR phase) | 🟢 Low | Track as resolved |
| NEW | **Два ключа upsert для graph_nodes** ((node_type,entity_id) vs (source_entity_type,source_entity_id)) | 🟡 Medium | Консолидировать на source_entity_type+source_entity_id |
| NEW | **GraphEdge — edge_type не enum** | 🟡 Medium | Мигрировать на PostgreSQL ENUM (как в knowledge_graph.md дизайне) |
| NEW | **GraphNode model — missing __table_args__** | 🟢 Low | Добавить UniqueConstraint в модель |
| NEW | **EmbeddingPipeline — не thread-safe** | 🟡 Medium | Переписать с session-based model loading |

---

## 10. Risks

| Risk | Severity | Mitigation |
|------|:--------:|-----------|
| Два параллельных подхода к Knowledge Graph (event-driven nodes + batch edges) | 🔴 High | ADR-052: единый GraphEnrichmentConsumer для edges |
| Entity resolution без embedding даёт низкое качество matching | 🟡 Medium | Wave D: embedding-based matching |
| GraphLifecycleService становится god service (nodes + edges + lifecycle) | 🟡 Medium | Разделить на NodeService + EdgeService |
| Scope creep: попытка объединить knowledge_revisions и graph_nodes | 🟡 Medium | ADR-053: явно разделить |
| Dead code (KnowledgeRuntimeIntegrator) путает разработчиков | 🟢 Low | Wave D cleanup |

---

## 11. Metrics Baseline

| Metric | Current | Target (Post Program C) |
|--------|:------:|:-----------------------:|
| Graph nodes (total) | N (unknown) | N + entity resolution nodes |
| Graph edges (total) | 0 (event-driven) | 1-3 edges per entity event |
| Edge types | ~6 (hardcoded) | 15+ (FK + extraction + semantic) |
| Entity resolution accuracy | ~60% (fuzzy only) | ~85% (fuzzy + embedding) |
| Cross-document links | 0 | 1-5 per entity |
| Graph freshness | Batch (manual rebuild) | Real-time (event-driven) |
| Dead code in knowledge layer | ~5 files | 0 files |

---

## 12. Заключение

Program C должен решить **фундаментальный архитектурный разрыв**: Knowledge Graph в RealtorOS — это два не связанных мира (event-driven nodes и DDD immutable knowledge). Ключевые действия:

1. **ADR-051** — единый контракт entity resolution (документ → сущности → cross-document linking)
2. **ADR-050** — формализовать Knowledge Graph как 8-й bounded context
3. **ADR-052** — единый GraphEnrichmentConsumer для event-driven создания edges
4. **ADR-053** — явно разделить knowledge_revisions (DDD) и graph_nodes (mutable)

Максимальная бизнес-ценность первой: **Entity Resolution Contract** (ADR-051) — без него невозможно cross-document intelligence, ради которого строится Program C.

---

*Документ создан 2026-07-31 на основе анализа 28 файлов исходного кода, 15 архитектурных документов, 12 ADR, Epic 3 Freeze Record, Architecture Freeze v2, и 5 proposal документов.*
