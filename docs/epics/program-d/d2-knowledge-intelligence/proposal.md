---
title: "D2.1 — Knowledge Intelligence Proposal"
status: Draft
date: 2026-08-03
author: RealtorOS Architecture
version: 0.1.0
context: Program D — D2 Knowledge Intelligence (builds on D1 Query Contracts)
based_on:
  - Architecture Freeze v4 (2026-08-02, base 688eb68 / HEAD 2ca0bb8)
  - D1 Search Platform (universal search, read-only query layer)
  - ADR-051 (Entity Resolution Contract)
  - ADR-052 (Single Edge Writer)
  - Knowledge Runtime (graph_nodes, graph_edges, knowledge_revisions)
  - Program C Wave D (Knowledge Query API)
---

# D2.1 — Knowledge Intelligence Proposal

> **Knowledge Runtime становится пользовательским read-only capability поверх D1 Query Contracts.**

## 1. Задача — код не писать

Создать `docs/epics/program-d/d2-knowledge-intelligence/proposal.md`:

### Scope
- Knowledge Search
- Cross-document relations
- Entity Timeline / Deal Timeline / Organization Timeline
- Explainability API
- Provenance API

### Зафиксировать (12 пунктов)
1. Граница D1 Search vs D2 Knowledge Search
2. Разрешённые источники чтения (graph_nodes, graph_edges, knowledge_revisions, projection_store, canonical document_intake)
3. Роль Knowledge Graph, projections, canonical data
4. Identity resolution перед graph traversal (ADR-051)
5. Query contracts и response models
6. Organization visibility (B2/ADR-005)
7. Pagination + deterministic ordering (P8)
8. Provenance + explainability обязательны в результате
9. Ограничения graph traversal (depth, cycles)
10. Latency, degradation, partial-result contracts
11. Запрет write-effects из query layer (I15)
12. Критерии требующие новый ADR

### Decomposition D2.2–D2.n
- D2.2 Knowledge Query Model
- D2.3 Knowledge Read Layer
- D2.4 Timelines & Issues
- D2.5 Explainability/Provenance APIs
- D2.6 Интеграционная верификация

### Ограничения
- I1–I15
- KnowledgeEdgeWriter — sole writer (I13)
- Entity Resolution по ADR-051 (I14)
- D2 не создаёт bounded context без ADR
- Routers без graph/SQL/ranking logic

### Результат
proposal.md + ADR assessment + READY/NOT READY

---

## 2. Граница D1 Search vs D2 Knowledge Search

### 2.1 D1 Search (Universal Search Platform)

**Что ищет:** Структурные сущности по их полям
- Deal: title, description, status, stage, участники, price
- Organization: название, ИНН, OGRN, статус, tax regime  
- Document: contract_number, buyer/seller, profile, статус
- Workflow: stage, checkpoint, SLA due/status

**Метод поиска:** Детерминированный структурный поиск
- ILIKE по whitelist-полям
- Фильтрация по статусу, дате, организации
- Сортировка по заданным полям + tie-break по id
- B4-пагинация `{items, total, limit, offset}`

**Контракт:** `SearchRequest` / `SearchResult` (единый для всех сущностей)

### 2.2 D2 Knowledge Search (Graph Intelligence)

**Что ищет:** Знания в графе связей
- Entity relations: SAME_AS, BELONGS_TO, REFERENCES, MENTIONED_IN
- Cross-document intelligence: дубликаты, связанные документы, сделки
- Semantic relationships: similarity, context, temporal patterns
- Knowledge patterns: entity clusters, document chains, deal flows

**Метод поиска:** Глубокий графовый анализ
- Vector similarity embeddings (multilingual-e5-small, 384d)
- Graph traversal (BFS, cycle-safe, depth ≤ 6)
- Confidence scoring (EXACT/HIGH/MEDIUM/LOW/NONE по ADR-051)
- Path analysis, shortest routes, neighborhood exploration

**Контракт:** `KnowledgeSearchRequest` / `KnowledgeSearchResult` (с графовой структурой)

### 2.3 Чёткая граница

| Аспект | D1 Search | D2 Knowledge Search |
|--------|-----------|---------------------|
| **Источник данных** | Структурные таблицы (deals, organizations, documents, workflows) | Knowledge Graph (graph_nodes, graph_edges, knowledge_revisions) |
| **Тип поиска** | Структурный (ILIKE + фильтры) | Семантический (векторы + граф) |
| **Результат** | Список сущностей с дискриминатором | Граф связей с confidence/provenance |
| **Сложность** | O(1) - O(n) линейный поиск | O(n^d) - графовый обход с ограничением depth |
| **Использование AI** | Нет (rule-based) | Vector embeddings, similarity matching |
| **Write-side** | Чисто read-only (I15) | Чисто read-only (I15) |

---

## 3. Разрешённые источники чтения

### 3.1 Primary Sources (Read-Only)

| Источник | Таблица | Статус | Роль в D2 |
|----------|---------|--------|-----------|
| **graph_nodes** | `graph_nodes` | Canonical (I13) | Entity representations with metadata |
| **graph_edges** | `graph_edges` | Canonical (I13) | Relationships between entities |
| **knowledge_revisions** | `knowledge_revisions` | Read-only projection | Historical knowledge states |
| **projection_store** | `knowledge.projection_store` | Read-only projection | Pre-computed aggregates for performance |
| **document_intake** | `public.document_intake` | Canonical (I3) | Document identity and extracted fields |

### 3.2 Secondary Sources (Read-Only)

| Источник | Таблица | Статус | Роль в D2 |
|----------|---------|--------|-----------|
| **deals** | `deals` | Read-only projection | Deal context for entity relationships |
| **deal_participants** | `deal_participants` | Read-only projection | Participant relationships |
| **compliance.organization_profiles** | `compliance.organization_profiles` | Read-only projection | Organization metadata |
| **deal_checkpoints** | `deal_checkpoints` | Read-only projection | Workflow timeline data |
| **deal_slas** | `deal_slas` | Read-only projection | SLA tracking data |

### 3.3 Read-Only Constraints

1. **Никаких записей из query-слоя** (I15)
   - D2 не вызывает `INSERT/UPDATE/DELETE` в любые таблицы
   - Все данные должны существовать до запроса
   - Query layer — только `SELECT` запросы

2. **Чтение через существующие сервисы**
   - `KnowledgeQueryService` для entity details
   - `GraphTraversalService` для traversal operations
   - `CrossDocumentIntelligenceService` для cross-doc relations

3. **Ограниченные JOIN**
   - Только по существующим FK/identity
   - Запрещены обходные пути к write-side
   - Никаких новых материализованных представлений

---

## 4. Роль Knowledge Graph, projections, canonical data

### 4.1 Knowledge Graph как источник истины

**Knowledge Graph** — центральный источник знаний:
- **graph_nodes**: Entity representations (Client, Property, Deal, Organization, Document)
- **graph_edges**: Relationships (SAME_AS, BELONGS_TO, REFERENCES, MENTIONED_IN)
- **Metadata**: Confidence scores, provenance, timestamps, organization_id

**Роль в D2:**
- Источник для всех knowledge intelligence operations
- Основа для cross-document relations analysis
- Source for entity timeline construction
- Foundation for explainability and provenance

### 4.2 Projections как оптимизация

**knowledge.projection_store** — read-only оптимизация:
- Pre-computed entity aggregates
- Cached relationship counts
- Indexes for fast similarity search
- Materialized views for common queries

**Ограничения:**
- Только чтение (I15)
- Обновляются только через KnowledgeEdgeWriter
- Не нарушают canonical source integrity

### 4.3 Canonical Data как основа

**Canonical sources** — единственные источники истины:
- `public.document_intake` — document identity (I3)
- `deals` — deal status/stage (I1/I2)
- `graph_nodes` — entity representations (I13)
- `graph_edges` — relationships (I13)

**D2 не создаёт новые канонические данные:**
- Все данные должны существовать до запроса
- Query layer не генерирует новые сущности
- Knowledge Search — только анализ существующих данных

---

## 5. Identity resolution перед graph traversal (ADR-051)

### 5.1 Entity Resolution Integration

**Entity Resolution Service** — gateway к graph traversal:
- Identity rules per entity type (Client, Property, Organization, Deal)
- Confidence taxonomy (EXACT/HIGH/MEDIUM/LOW/NONE)
- Merge policy with conflict resolution
- Audit trail for all resolution decisions

**Process flow:**
1. **Input**: Entity identification (document extraction, user input)
2. **Resolution**: Apply ADR-051 rules to find canonical entity
3. **Graph Update**: KnowledgeEdgeWriter creates SAME_AS edges
4. **Traversal**: Use resolved entity ID for graph operations

### 5.2 Resolution-Graph Integration

| Компонент | Роль | Взаимодействие с графом |
|----------|------|----------------------|
| **EntityResolutionService** | Решения о тождественности | Не пишет в graph_edges напрямую |
| **KnowledgeEdgeWriter** | Материализация SAME_AS | Создаёт edges на основе resolution decisions |
| **GraphLifecycleService** | Управление узлами | Синхронизирует entity representations |
| **GraphTraversalService** | Обход графа | Использует разрешённые entity IDs |

### 5.3 Identity-Aware Traversal

**Traversal с учётом identity:**
- Все traversal операции начинаются с разрешённых entity IDs
- SAME_AS edges позволяют перемещаться между дубликатами
- Confidence scores определяют надёжность связей
- Organization visibility применяется на уровне entity

**Пример:**
```
Client A (extracted from document) 
→ Entity Resolution → Client B (canonical, EXACT match)
→ Graph Traversal → Properties owned by Client B
→ Cross-document → Related documents mentioning Client B
```

---

## 6. Query contracts и response models

### 6.1 Knowledge Query API Contracts

**Prefix:** `/api/v1/knowledge` (read-only, I15)

| Route | Параметры | Сервис | Ответ |
|-------|-----------|--------|-------|
| `GET /knowledge/entities/{entity_id}` | `entity_type`, `organization_id` | `KnowledgeQueryService.get_entity` | EntityDetail + confidence + provenance |
| `GET /knowledge/search` | `q`, `type`, `min_confidence`, `organization_id`, `date_from`, `date_to`, `limit`, `offset`, `sort` | `KnowledgeQueryService.search` | B4-paginated results with graph structure |
| `GET /knowledge/explain` | `source`, `target`, `max_depth`, `source_type`, `target_type`, `organization_id` | `KnowledgeQueryService.explain` | Shortest path + confidence/provenance |
| `GET /knowledge/related` | `entity_id`, `entity_type`, `limit`, `offset` | `CrossDocumentIntelligenceService` | Related documents + duplicates |
| `GET /knowledge/traverse/neighbors` | `entity_id`, `depth`, `entity_type`, `edge_types`, `limit`, `offset`, `organization_id` | `GraphTraversalService.neighbors` | Neighbors with metadata |
| `GET /knowledge/traverse/paths` | `source`, `target`, `max_depth`, `source_type`, `target_type`, `limit`, `offset`, `organization_id` | `GraphTraversalService.paths` | Path arrays with confidence |

### 6.2 Response Models

#### EntityDetail Response
```python
@dataclass(frozen=True)
class EntityDetail:
    entity_id: UUID
    entity_type: EntityType
    confidence: float  # max incident edge confidence
    metadata: dict
    provenance: List[EdgeProvenance]
    related_documents: List[DocumentSummary]
    timeline_events: List[TimelineEvent]
```

#### KnowledgeSearchResult Response
```python
@dataclass(frozen=True)
class KnowledgeSearchResult:
    items: List[KnowledgeSearchItem]
    total: int
    limit: int
    offset: int
    query_metadata: QueryMetadata  # execution time, confidence distribution
```

#### ExplainResult Response
```python
@dataclass(frozen=True)
class ExplainResult:
    source_entity: EntityReference
    target_entity: EntityReference
    path: List[Edge]
    overall_confidence: float
    explanation: str  # human-readable path explanation
    alternative_paths: List[AlternativePath]
```

### 6.3 Query Model Extensions

**KnowledgeSearchRequest** (extends D1 SearchRequest):
```python
@dataclass(frozen=True)
class KnowledgeSearchRequest:
    q: str | None = None
    filters: FilterSet = field(default_factory=FilterSet)
    sort: SortSpec | None = None
    page: PageSpec = field(default_factory=PageSpec)
    entity_type: EntityType | None = None
    min_confidence: float | None = None  # 0.0-1.0
    date_from: datetime | None = None
    date_to: datetime | None = None
    include_relations: bool = False
    max_depth: int = 3  # for relation expansion
```

---

## 7. Organization visibility (B2/ADR-005)

### 7.1 Org Scope Integration

**Organization visibility boundary** — строгая изоляция:
- Query routes parse `organization_id` (CSV UUID) → `set[UUID] | None`
- Nodes without `organization_id` in meta are invisible when scope is active
- Graph traversal excludes nodes outside scope
- Cross-organization access requires explicit permission

### 7.2 Visibility Implementation

| Компонент | Visibility Logic | Implementation |
|----------|-----------------|----------------|
| **GraphTraversalService** | `_org_visible(node, org_ids)` | Scope filtering at traversal level |
| **KnowledgeQueryService** | Org scope in WHERE clauses | JSONB filter on `meta.organization_id` |
| **CrossDocumentIntelligence** | Document-level org filtering | Join with organization-aware queries |
| **Timeline Queries** | Event-level org filtering | Filter by `organization_id` in events |

### 7.3 Edge Cases

**"No org → no access" principle:**
- Node without `organization_id` + active scope → invisible
- Document without `organization_id` → not searchable
- Cross-organization relationships → filtered out

**Exception handling:**
- Invalid UUID → 422 error
- Empty scope → all visible (no org filter)
- Mixed scope (some orgs, some none) → only org-specific nodes visible

---

## 8. Pagination + deterministic ordering (P8)

### 8.1 B4 Pagination Standard

**Unified pagination format:** `{items, total, limit, offset}`

- `items`: Sliced results `[offset : offset + limit]`
- `total`: Total matches before slicing
- `limit`: Requested limit (1-100, default 20)
- `offset`: Requested offset (≥0, default 0)

**Validation:**
- Invalid `limit`/`offset` → 422 error
- `limit` > 100 → capped to 100
- `offset` < 0 → 422 error

### 8.2 Deterministic Ordering

**Sort priority:**
1. **Primary sort**: Field specified in `sort` parameter
2. **Tie-break**: `entity_id` (or `node_id` for graph elements)

**Allowed sort fields:**
| Entity Type | Allowed Sort Fields | Default |
|-------------|-------------------|---------|
| All entities | `relevance`, `created_at`, `updated_at` | `relevance` |
| Documents | `title`, `document_type`, `confidence` | `created_at` |
| Deals | `price`, `status`, `stage` | `created_at` |
| Clients | `full_name`, `confidence` | `created_at` |

**Relevance sorting:**
- Prefix matches first
- Then `created_at DESC`
- Then `entity_id` for tie-break

### 8.3 Graph-Specific Pagination

**Traversal operations:**
- `neighbors`: Paginated by neighbor count
- `paths`: Paginated by path count
- `related`: Paginated by document/entity count

**Performance considerations:**
- `total` calculated with COUNT before slicing
- No N+1 queries — single COUNT + single SELECT
- Depth limits prevent infinite traversal

---

## 9. Provenance + explainability обязательны в результате

### 9.1 Provenance Requirements

**Provenance tracking** — complete audit trail:
- Edge provenance: source of relationship creation
- Entity provenance: source of entity information
- Document provenance: source of extracted data
- Confidence scoring: evidence-based confidence levels

**Provenance data structure:**
```python
@dataclass(frozen=True)
class EdgeProvenance:
    edge_id: UUID
    source: str  # extraction, resolution, manual
    confidence: float
    evidence: List[str]  # supporting evidence
    timestamp: datetime
    actor: str  # system, user, service
    metadata: dict
```

### 9.2 Explainability Requirements

**Explainability features:**
- Path explanation: "Client A owns Property X because..."
- Confidence explanation: "High confidence due to exact match on INN"
- Alternative paths: "Alternative route: Client A → Deal Y → Property X"
- Evidence summary: "Supporting evidence: document Z, resolution W"

**Explanation formats:**
- Human-readable text
- Structured JSON with confidence breakdown
- Visual path representation (future extension)
- Evidence chain documentation

### 9.3 Integration with Existing Models

**Frozen response models (Q8):**
- `EntityDetail`: Includes provenance list
- `ExplainResult`: Includes path explanation and alternatives
- `EdgeProvenance`: Standard provenance format
- `SearchPage`: Extended with confidence metadata

**No modification of frozen models:**
- D2 uses existing frozen response structures
- Additive extensions only
- Backward compatibility maintained

---

## 10. Ограничения graph traversal (depth, cycles)

### 10.1 Traversal Limits

**Depth limits:**
- Maximum depth: 6 levels (configurable per endpoint)
- Default depth: 3 levels for most operations
- Performance protection: prevents infinite traversal

**Cycle detection:**
- BFS traversal with visited set tracking
- Cycle-safe path finding
- Self-loop prevention (entity → same entity)

**Performance constraints:**
- Time limit: 5 seconds per query
- Result limit: 1000 items max
- Memory limit: Query-specific bounds

### 10.2 Edge Type Filtering

**Allowed edge types:**
- `SAME_AS`: Entity identity relationships
- `BELONGS_TO`: Ownership/possession relationships
- `REFERENCES`: Document reference relationships
- `MENTIONED_IN`: Text mention relationships

**Edge type filtering:**
- `edge_types` parameter in traversal requests
- Default: all edge types
- Filtering improves performance and relevance

### 10.3 Result Size Management

**Pagination for large results:**
- `limit` parameter controls result size
- `offset` for deep pagination
- `total` indicates full result count

**Degradation handling:**
- Timeout → partial results with timeout flag
- Memory limit → truncated results with warning
- Deep traversal → depth-first with early termination

---

## 11. Latency, degradation, partial-result contracts

### 11.1 Performance Contracts

**Latency targets:**
- Simple entity lookup: < 100ms
- Search with filters: < 500ms
- Graph traversal (depth 3): < 2000ms
- Complex explainability: < 5000ms

**Degradation handling:**
- Timeout → partial results with timeout metadata
- Memory pressure → simplified results
- Database load → cached fallback projections

### 11.2 Partial Result Contracts

**Partial result scenarios:**
```python
@dataclass(frozen=True)
class PartialResult:
    items: List[Any]  # available results
    total: int | None  # None if incomplete
    status: ResultStatus  # COMPLETE, PARTIAL, TIMEOUT
    error: Optional[str]  # error message if applicable
    metadata: dict  # execution metrics, timeout info
```

**Status types:**
- `COMPLETE`: Full successful result
- `PARTIAL`: Incomplete but usable results
- `TIMEOUT`: Timeout occurred, partial results available
- `ERROR`: Query failed, no results

### 11.3 Monitoring and Metrics

**Query execution metrics:**
- Execution time
- Result count
- Memory usage
- Database query count
- Cache hit/miss ratio

**Health monitoring:**
- Query success rate
- Average response time
- Error rate by endpoint
- Resource utilization

---

## 12. Запрет write-effects из query layer (I15)

### 12.1 Read-Only Enforcement

**Strict read-only constraint:**
- All D2 endpoints return `HTTP 200` or `HTTP 4xx` only
- No `201`, `204`, or other success codes with side effects
- No database writes from query layer
- No event emission from query layer

**Verification methods:**
- Code review: grep for `INSERT/UPDATE/DELETE` in query services
- Testing: Verify no writes in test databases
- Monitoring: Track database write operations
- Architecture tests: Automated I15 compliance checks

### 12.2 Service Layer Separation

**Query services (read-only):**
- `KnowledgeQueryService`
- `GraphTraversalService`
- `CrossDocumentIntelligenceService`

**Write services (separate):**
- `KnowledgeEdgeWriter` (I13)
- `EntityResolutionService` (I14)
- `GraphLifecycleService` (I13)

**No direct calls:**
- Query services never call write services
- All writes go through proper bounded contexts
- Event emission only from designated emitters

### 12.3 Data Consistency

**Read consistency guarantees:**
- Transactional reads for single queries
- Consistent snapshot for complex traversals
- No write conflicts during reads
- Eventual consistency for cross-service data

**Cache invalidation:**
- Read-only caches only
- No cache invalidation writes
- Time-based cache expiration only
- Projection store updates via KnowledgeEdgeWriter only

---

## 13. Критерии требующие новый ADR

### 13.1 ADR Required Scenarios

**New ADR required when:**

1. **New query contract** — any change to existing response models
   - Modification of frozen models (Q8)
   - New endpoint with different response format
   - Breaking change to existing API

2. **New data source** — addition of read-only sources
   - New table integration
   - New external data source
   - Change in canonical source

3. **New bounded context** — separation of concerns
   - New context for query logic
   - New service with query responsibilities
   - Change in ownership matrix

4. **New edge type** — graph schema changes
   - New relationship type in graph_edges
   - Change in edge semantics
   - New confidence calculation method

5. **New identity rule** — ADR-051 modifications
   - Change in entity identity rules
   - New confidence taxonomy levels
   - Change in merge policy

### 13.2 ADR Not Required Scenarios

**No new ADR needed for:**

1. **Implementation-level changes**
   - Code refactoring within frozen boundaries
   - Performance optimizations
   - Bug fixes in existing logic

2. **Additive extensions**
   - New endpoints with existing contracts
   - New filters within existing query model
   - Additional logging/metrics

3. **Configuration changes**
   - Parameter adjustments
   - Cache configuration
   - Timeout settings

4. **Data migration**
   - Backfill operations
   - Data cleanup
   - Index additions

### 13.3 ADR Process

**ADR creation process:**
1. Identify change impact on frozen artifacts
2. Document affected contracts and models
3. Define migration path (forward + rollback)
4. Review against all existing ADRs
5. Get approval from architecture team
6. Update all affected documents atomically

**Impact assessment:**
- Documents affected: list of files
- Models affected: list of model files
- Migration required: yes/no + migration name
- ADRs superseded: none / list of ADR numbers
- Re-implementation required: what existing code must change

---

## 14. Decomposition D2.2–D2.n

### 14.1 D2.2 Knowledge Query Model

**Scope:**
- Define `KnowledgeSearchRequest` / `KnowledgeSearchResult`
- Extend existing frozen response models
- Implement query parameter validation
- Add confidence scoring logic

**Dependencies:**
- D2.1 ✅ (this proposal)
- ADR-051 ✅ (Entity Resolution)
- Knowledge Runtime ✅ (existing)

** deliverables:**
- Frozen dataclasses for knowledge queries
- Query validation logic
- Confidence calculation algorithms
- Unit tests for query models

### 14.2 D2.3 Knowledge Read Layer

**Scope:**
- Implement `KnowledgeQueryService` methods
- Create `GraphTraversalService` for graph operations
- Build `CrossDocumentIntelligenceService`
- Implement organization visibility filtering

**Dependencies:**
- D2.2 ✅ (Knowledge Query Model)
- D2.1 ✅ (this proposal)
- Existing services ✅

**Deliverables:**
- Service implementations
- Database query optimization
- Pagination logic
- Error handling

### 14.3 D2.4 Timelines & Issues

**Scope:**
- Entity timeline construction from graph
- Deal timeline integration with existing checkpoints
- Organization timeline from events
- Issue detection and reporting

**Dependencies:**
- D2.3 ✅ (Knowledge Read Layer)
- D2.2 ✅ (Knowledge Query Model)
- Existing timeline events ✅

**Deliverables:**
- Timeline query services
- Issue detection algorithms
- Event aggregation logic
- Timeline visualization data

### 14.4 D2.5 Explainability/Provenance APIs

**Scope:**
- Path explanation generation
- Provenance tracking and retrieval
- Confidence explanation algorithms
- Alternative path finding

**Dependencies:**
- D2.4 ✅ (Timelines & Issues)
- D2.3 ✅ (Knowledge Read Layer)
- Existing frozen models ✅

**Deliverables:**
- Explain result generation
- Provenance tracking system
- Explanation formatting
- Confidence breakdown services

### 14.5 D2.6 Интеграционная верификация

**Scope:**
- End-to-end testing of all D2 components
- Performance benchmarking
- Integration with existing D1 Search
- Cross-service compatibility verification

**Dependencies:**
- D2.5 ✅ (Explainability/Provenance)
- D2.4 ✅ (Timelines & Issues)
- D2.3 ✅ (Knowledge Read Layer)
- D2.2 ✅ (Knowledge Query Model)

**Deliverables:**
- Integration test suite
- Performance benchmarks
- Compatibility verification
- Deployment readiness assessment

---

## 15. ADR Assessment

### 15.1 Affected ADRs

**Existing ADRs (no changes required):**
- ADR-051: Entity Resolution Contract ✅ (used as-is)
- ADR-052: Single Edge Writer ✅ (used as-is)
- ADR-005: Multi-organization isolation ✅ (used as-is)
- ADR-042: Deal Lifecycle State Machine ✅ (read-only only)

**Frozen artifacts (no changes):**
- Architecture Freeze v4 ✅ (D2 builds on existing baseline)
- Knowledge Query API contracts ✅ (D2 extends, doesn't modify)
- Response models Q8 ✅ (D2 uses existing frozen models)

### 15.2 New ADRs Required

**No new ADRs required for D2.1–D2.6:**
- All changes are additive within frozen boundaries
- No new bounded contexts created
- No modification of existing contracts
- All work is implementation within existing architecture

**Potential future ADRs:**
- ADR-XXX: Knowledge Graph as Bounded Context (deferred)
- ADR-YYY: Advanced Semantic Search (future extension)

### 15.3 Compliance Status

**Architecture Freeze v4 compliance:**
- ✅ I1–I15: All invariants respected
- ✅ Read-only query layer (I15)
- ✅ No write-effects from query layer
- ✅ Organization visibility (B2/ADR-005)
- ✅ Entity resolution integration (ADR-051)
- ✅ Single edge writer (I13, ADR-052)

**Program D alignment:**
- ✅ Builds on D1 Search Platform
- ✅ Uses existing Knowledge Runtime
- ✅ No new bounded contexts without ADR
- ✅ Implementation within frozen boundaries

---

## 16. Статус

|| Пункт | Статус |
|-------|:------:|
| D2.1 Knowledge Intelligence Proposal | 📋 Draft (готов к архитектурному ревью) |
| Граница D1 vs D2 | 📋 Зафиксировано |
| Разрешённые источники чтения | 📋 Зафиксировано |
| Identity resolution integration | 📋 Зафиксировано |
| Query contracts и response models | 📋 Зафиксировано |
| Organization visibility | 📋 Зафиксировано |
| Pagination + deterministic ordering | 📋 Зафиксировано |
| Provenance + explainability | 📋 Зафиксировано |
| Graph traversal limits | 📋 Зафиксировано |
| Latency + degradation contracts | 📋 Зафиксировано |
| Read-only constraints | 📋 Зафиксировано |
| ADR criteria | 📋 Зафиксировано |
| Decomposition D2.2–D2.6 | 📋 Планирование завершено |
| ADR assessment | 📋 Завершено |

**READY/NOT READY:** 🟡 READY WITH CONDITIONS

*Создан 2026-08-03. Base: Architecture Freeze v4 (HEAD `2ca0bb8`, D1 complete).*
*Следующие документы: D2.2 — Knowledge Query Model (после GO по D2.1).*
*Условия: Требуется архитектурное ревью и утверждение 12 зафиксированных пунктов.*