---
status: Frozen
date: 2026-08-02
author: Architect (RealtorOS)
version: 3.0.0
context: Program C Complete (Entity Resolution, Single Edge Writer, Cross-document Intelligence, Knowledge Query API) → Pre-Program D
predecessors:
  - docs/architecture/architecture-freeze-v2.md
  - docs/adr/ADR-043-automation-bounded-context.md
  - docs/adr/ADR-051-entity-resolution-contract.md
  - docs/adr/ADR-052-single-edge-writer.md
base_commit: fd076ff
---

# Architecture Freeze v3 — Knowledge Graph, Query Contracts, Invariants v3

> Настоящий документ фиксирует архитектурное состояние проекта после завершения Program C (commit `fd076ff`) и **перед стартом Program D**. Все перечисленные ниже решения являются **Frozen**. Изменение требует нового ADR.
>
> Freeze v2 (commit `0e1c9b2`) остаётся в силе: разделы §1–§7 v2 наследуются полностью, если явно не изменены ниже. V3 **дополняет** v2: Knowledge Graph архитектура, query-контракты, обновлённая карта bounded contexts, инварианты I13–I15, запреты Program D.

---

## 1. Knowledge Graph Architecture (Frozen)

Knowledge Graph в RealtorOS — это **оперативный граф** `graph_nodes` + `graph_edges` (PostgreSQL Adjacency List), наполняемый **event-driven** и читаемый через **read-only** Knowledge Query API. Два фундаментальных решения заморожены: **Entity Resolution contract** (ADR-051, **Accepted** 2026-08-02) и **Single Edge Writer** (ADR-052, **Accepted** 2026-08-02).

### 1.1 Entity Resolution Contract (ADR-051, Accepted 2026-08-02)

**Канонические entity types, подлежащие resolution:**

| Entity Type | DB Table | Приоритет | Ключевой identity признак |
|-------------|----------|:---:|---------------------------|
| **Client** | `clients` | P0 | ИНН (0.40) / паспорт (0.30) / телефон+ФИО (0.20+0.25) |
| **Property** | `properties` | P0 | Кадастровый номер (0.60, нормализованный) |
| **Organization** | `clients` (is_organization=true) | P1 | ИНН (0.50) / ОГРН (0.30) / наименование (0.25) |
| **Deal** | `deals` | P2 | `document_id` canonical bridge (0.50) |

**Не являются entity для resolution:** Document (уникален по checksum), User, Lead (резолвится при конвертации в Client), Task/Checkpoint/SLA.

**Canonical identity rules (что делает две записи одной сущностью):**
- **Client:** ИНН exact ИЛИ паспорт exact ИЛИ (телефон exact + ФИО fuzzy ≥ 0.80) ИЛИ (ФИО fuzzy ≥ 0.90 + дата рождения exact).
- **Property:** кадастровый номер exact (после нормализации: `77:01:0004545:1234` → `770100045451234`) ИЛИ (адрес fuzzy ≥ 0.85 + площадь tolerance ≤ 5% + комнаты exact).
- **Organization:** ИНН exact ИЛИ ОГРН exact ИЛИ наименование fuzzy ≥ 0.85.
- **Deal:** `document_id` exact (promoted_deal_id) ИЛИ (property_id + все client_ids exact + start_date ± 7 дней).

**Matching confidence taxonomy (дискретная, заменяет плавающие пороги ADR-0007):**

| Уровень | Диапазон score | Действие | Требует review? |
|---------|---------------|----------|:---:|
| **EXACT** | 0.95–1.00 | Auto-merge | ❌ |
| **HIGH** | 0.80–0.94 | Auto-merge + нотификация | ❌ (нотификация) |
| **MEDIUM** | 0.50–0.79 | Human review | ✅ |
| **LOW** | 0.20–0.49 | Human review + caution | ✅ |
| **NONE** | 0.00–0.19 | Новый entity | ❌ |

- Формула: `combined_confidence = 1.0 - Π(1.0 - w_i)`; конфликт сигналов на разных кандидатов → penalty ×0.7.
- Правила перехода между уровнями (EXACT→MEDIUM при расходящемся ФИО, HIGH→MEDIUM при конфликте кандидатов и т.д.) — ADR-051 §2.3.

**Merge policy:** `enrich` / `enrich_verify` / `no_automerge` (Deal) / `union` (списки) / `append` (notes). Conflict resolution: `immutable` (id, created_at), `db_wins` (status, source), `manual_review` (full_name), `keep_both` (phone), `higher_confidence` (address, area_total), `most_recent` (email, employer).

**Lifecycle resolution-решения:** `PENDING → SEARCHING → SCORING → DECIDED → APPLIED` / `NEEDS_REVIEW → IN_REVIEW → DECIDED → APPLIED`; `RETIRED` — из любого состояния (отзыв оператором). Каждый переход пишется в `resolution_audit_log` (append-only, ADR-030).

**Ownership:** `EntityResolutionService` — единственный writer resolution-решений. Таблицы: `entity_resolutions`, `resolution_reviews`, `resolution_audit_log`. Исходящие события: `entity.resolved`, `entity.merged`, `entity.review_needed`.

**Статус реализации:** контракт и данные-модель (entity-resolution-model.md) — Frozen. Event-driven pipeline (`entity.resolved` → SAME_AS) — реализован (Wave B). Human-review UI и embedding-based matching (ADR-0007 Stage 3) — Program D.

### 1.2 Edge Ownership: KnowledgeEdgeWriter — единственный writer (ADR-052, Accepted 2026-08-02)

**Правило sole writer (I13):**

| Поток | Кто создаёт рёбра | Статус |
|-------|-------------------|:------:|
| Production (event-driven) | **KnowledgeEdgeWriter** | ✅ Единственный writer |
| Bootstrap / восстановление | KnowledgeGraphBuilder (`build_full()`, `POST /knowledge/rebuild`) | ⚠️ Только ручной rebuild |
| Каскадное удаление | GraphLifecycleService (soft delete при удалении узла) | ✅ Не создаёт рёбра |
| Все остальные сервисы (Workflow, Deal, SLA, Compliance, Automation) | ❌ Запрещено — только emit событий | — |

**KnowledgeEdgeWriter API:** `create_edge(source_node_id, target_node_id, edge_type, confidence, metadata)` — идемпотентный `INSERT ... ON CONFLICT (source_node_id, target_node_id, edge_type) DO NOTHING`; `create_edge_between_entities(...)` — поиск узлов по `(source_entity_type, source_entity_id)` с fallback на `(node_type, entity_id)`, при отсутствии узлов — warning и пропуск (узел не создаётся); `handle_entity_resolved(payload)` — `entity.resolved` → SAME_AS.

**Канонический словарь edge types** (enum `EdgeType` + CHECK `ck_graph_edges_edge_type`, миграция `046_add_graph_edge_constraints`):

| EdgeType | Направление | Семантика | Источник |
|----------|-------------|-----------|----------|
| **BELONGS_TO** | entity → entity | Принадлежность (deal/client → organization) | FK/структурные |
| **REFERENCES** | entity → entity | Ссылка (deal → property, document → entity) | FK/экстракция |
| **SAME_AS** | entity ↔ entity | Тождественность (resolution) | `entity.resolved` |
| **RELATED_TO** | entity → entity | Общая семантическая связь | Semantic Engine |
| **OWNS** | client → property | Владение | FK |
| **PARTICIPATES_IN** | client → deal | Участие в сделке | FK |
| **GENERATED_FROM** | deal → document | Сделка порождена документом | ДКП/promoted_deal |
| **CONVERTS_TO** | lead → client | Конверсия лида | lead.converted |
| **MENTIONED_IN** | entity → document | Упоминание в документе | document.ready |

**Legacy mapping:** `owns`→`OWNS`, `participates_in`→`PARTICIPATES_IN`, `refers_to`/`relates_to`→`REFERENCES`, `generated_from`→`GENERATED_FROM`, `converts_to`→`CONVERTS_TO`, `related_to`→`RELATED_TO`.

**Идемпотентность — два уровня:** delivery (BaseConsumer dedup по `event_id` в `consumer_processed_events`) + storage (UNIQUE `uq_graph_edges_source_target_type` + `ON CONFLICT DO NOTHING`).

**Grep-аудит production-писателей `graph_edges` (2026-08-02):**
- `backend/services/knowledge_edge_writer.py` — `create_edge` / `create_edge_between_entities` — единственный активный путь.
- `backend/ai/graph/__init__.py` (`KnowledgeGraphBuilder._upsert_edge`) — вызывается только из `POST /knowledge/rebuild` (bootstrap) и `EntityResolvedConsumer`-пути не касается.
- `backend/ai/pipeline/orchestrator.py` (`DocumentPipeline`, Step 6 Graph: `_upsert_edge(..., "refers_to")`) — **dead code**: класс нигде не импортируется (grep по `DocumentPipeline`/`from backend.ai.pipeline` — 0 вхождений вне файла). Legacy-путь, кандидат на удаление в Program D; не считается активным писателем.
- `backend/services/processing/steps/knowledge_step.py` — строит **domain** `GraphEdge` (слой `domain/business_relationship/`), не пишет в таблицу `graph_edges`.

**Вывод: I13 подтверждён — активный писатель рёбер ровно один (KnowledgeEdgeWriter), плюс KnowledgeGraphBuilder только для ручного rebuild.** ✅

### 1.3 Event-Driven Edge Creation

```
entity.resolved (ADR-051, ResolutionResult payload)
└── EntityResolvedConsumer
    ├── 1. Извлечь entity_type, source_entity_id, target_entity_id (payload → fallback aggregate_type/id)
    ├── 2. GraphLifecycleService.sync_entity() для source и target (идемпотентный upsert узлов)
    ├── 3. KnowledgeEdgeWriter.create_edge_between_entities(..., SAME_AS,
    │         confidence=payload.confidence, metadata={strategy, evidence, resolution_status})
    └── 4. commit
```

**Правила:** статус `AMBIGUOUS`/`CREATED` (нет `target_entity_id`) → SAME_AS не создаётся; replay безопасен (dedup + ON CONFLICT DO NOTHING).

**RelationshipEnrichmentService (Wave C)** — семантические рёбра, все через `KnowledgeEdgeWriter` (I13): `enrich_belongs_to` (BELONGS_TO, 0.95 = EXACT), `enrich_same_as` (SAME_AS), `enrich_references` (REFERENCES, 0.90 = HIGH), `enrich_mentioned_in` (MENTIONED_IN, 0.90), `enrich_document_entities` (batch MENTIONED_IN). Confidence — точная реализация формулы ADR-051 §2.3 (`score_confidence`, `confidence_level`). Provenance в `metadata` ребра: `strategy`, `evidence`, `source_event`, `source_document_id`.

**Узлы:** `GraphLifecycleService.sync_entity()` — единственный writer `graph_nodes` (через GraphSyncConsumer на entity-события и KnowledgeRuntimeConsumer на `document.ready`). Рёбра создаются event-driven только для resolution-пути; enrichment вызывается через сервис/route (consumer на `document.ready`/`deal.status_changed` — кандидат Wave D/Program D, см. §5).

### 1.4 Incremental Projection Model (Digest-Based Freshness)

Слой `knowledge_revisions` + `projection_store` остаётся в accounting_binding (ADR-053: «два мира» **не интегрируются** до Program D). Проекции перестраиваются **инкрементально** (Wave C):

- **Deterministic digest (fix бага `hash()`):** `graph_hash = f"{revision_id}:{revision_number}"` (ревизия иммутабельна → пара однозначно идентифицирует состояние); `metadata_hash` — через `_stable_serialize()` (json sort_keys, dataclass → asdict). Никакого `hash()` — PYTHONHASHSEED-нестабильность устранена.
- **`materialize_incremental(domain_state, registry, store, plan)`:** перестраивает только **STALE/MISSING** проекции (digest не совпадает с текущей revision); **FRESH** пропускаются (`skipped_fresh`).
- **BuildPlan-зависимости:** ENTITY перестроена → downstream (AGREEMENT → GRAPH → PROVENANCE) тоже (digest зависит от revision целиком).
- **Изоляция ошибок:** сломанный builder не роняет остальные проекции (`errors`).
- **P9:** инкрементальный проход с пустым store ≡ полный `materialize()`.
- **P1/P2/P4/P8/P10:** проекция выводится только из Domain state; store replace-only; детерминизм; ProjectionVersion = f(knowledge_revision, schema_version).

---

## 2. Query Contracts (Frozen)

Knowledge Query API — read-only (I15), все роуты с `get_session`, prefix `/api/v1/knowledge`.

### 2.1 Route Table

| Route | Параметры | Сервис | Ответ |
|-------|-----------|--------|-------|
| `GET /knowledge/entities/{entity_id}` (D1) | `entity_type`, `organization_id` | `KnowledgeQueryService.get_entity` | entity detail + confidence + provenance; **404** если нет/скрыт org-scope |
| `GET /knowledge/search` (D2) | `q`, `type`, `min_confidence`, `organization_id`, `date_from`, `date_to`, `limit`, `offset`, `sort` | `KnowledgeQueryService.search` | B4-пагинация `{items, total, limit, offset}` |
| `GET /knowledge/explain` (D3) | `source`, `target`, `max_depth` (≤6), `source_type`, `target_type`, `organization_id` | `KnowledgeQueryService.explain` | кратчайший путь + confidence/provenance рёбер; **404** если пути нет |
| `GET /knowledge/related` (C1) | `entity_id`, `entity_type` (client/property/organization), `limit`, `offset` | `CrossDocumentIntelligenceService` | related documents + duplicates (или related deals) + `{total, limit, offset}` |
| `GET /knowledge/traverse/neighbors` (C3) | `entity_id`, `depth` (≤6), `entity_type`, `edge_types`, `limit`, `offset`, `organization_id` | `GraphTraversalService.neighbors` | `{neighbors[], total, limit, offset}` |
| `GET /knowledge/traverse/paths` (C3) | `source`, `target`, `max_depth` (≤6), `source_type`, `target_type`, `limit`, `offset`, `organization_id` | `GraphTraversalService.paths` | `{paths[], total, limit, offset}` |

**Не входят в контракт v3 (legacy, не замораживаются):** `POST /knowledge/search` (векторный поиск KnowledgeSearchService) и `POST /knowledge/rebuild` (KnowledgeGraphBuilder — bootstrap, см. I13). `impact_analysis` / `dependency_traversal` — сервисные методы GraphTraversalService, роутов не имеют.

### 2.2 D1 — Entity Detail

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

- **confidence = max инцидентных рёбер** (по обоим направлениям); изолированный узел → 1.0 (отсутствие связей — не недостоверность).
- **provenance** — по одному `EdgeProvenance` на ребро (frozen dataclass, Q8): `edge_type`, `confidence`, `strategy`, `source_event`, `source_document_id`, `evidence` — читается из `edge.meta`, куда пишет KnowledgeEdgeWriter / RelationshipEnrichmentService (ADR-052 §2.3).
- **Disambiguation:** сначала `source_entity_type+source_entity_id`, затем `node_type+entity_id`; без типа — первый активный узел с entity_id.
- **404** если сущность отсутствует **или скрыта org-scope**.

### 2.3 D2 — Search

Параметры: `q` (`title ILIKE %q%`; пустой q → все узлы), `type` (node_type), `min_confidence` [0,1] (EXISTS-подзапрос по инцидентным рёбрам — не JOIN, total корректен), `organization_id` (CSV UUID), `date_from`/`date_to`, `limit`/`offset`, `sort` (`relevance` | `created_at` | `title`).

```json
{
  "items": [{"node_id": "…", "entity_type": "client", "entity_id": "…",
             "title": "…", "confidence": 0.95, "created_at": "…"}],
  "total": 42, "limit": 20, "offset": 0
}
```

- **Детерминизм (P8):** при `sort=relevance` — префиксные совпадения первыми, затем `created_at DESC, node_id` (ти-брейк).
- **Org scope — JSONB-фильтр в SQL** (`meta["organization_id"].astext.in_(scope)`), не пост-фильтр: детерминизм + корректный total.

### 2.4 D3 — Explain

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

- **Путь** — кратчайший (BFS, cycle-safe, `MAX_TRAVERSAL_DEPTH=6`, ≤10 путей); рёбра пути перечитываются и дополняются confidence + provenance.
- **overall_confidence = min по рёбрам пути** (консервативная оценка — цепь достоверна настолько, насколько самое слабое звено).
- **404** «No path between entities (or entity missing from graph)»; source == target → путь длины 0, confidence 1.0.

### 2.5 Pagination — формат B4

Единый контракт пагинации со всем продукт-API (B4 Phase 3/4): **`{items, total, limit, offset}`**.

| Поле | Семантика |
|------|-----------|
| `items` | Срез `[offset : offset + limit]` результата |
| `total` | Полное число совпадений **до среза** |
| `limit` | Размер страницы (запрошенный) |
| `offset` | Смещение (запрошенное) |

Применяется к: `GET /knowledge/search` (`items`), `GET /knowledge/related` (списки + `total`/`related_total`/`duplicates_total`), `GET /knowledge/traverse/neighbors`, `GET /knowledge/traverse/paths`. Валидация: невалидные `limit`/`offset`/`sort`/`min_confidence`/org-UUID → **422**.

### 2.6 Org Visibility Boundary (B2 / ADR-005)

Строгая multi-tenant граница во **всех** query-путях (D1/D2/D3 + C1/C3 роуты):

1. Роуты парсят `organization_id` (CSV UUID) через `_parse_org_scope()` → `set[UUID] | None`; невалидный UUID → 422.
2. `GraphTraversalService._org_visible(node, org_ids)`: scope пуст/None → всё видимо; иначе узел виден **только** если `meta.organization_id ∈ scope`.
3. **Узел без `organization_id` в meta при активном scope невидим** — «нет org → нет доступа», а не «доступно всем» (строгая граница B2).
4. Применение: traversal исключает узлы вне scope из обхода (пути не «протекают» через чужие организации); D1 — 404; D2 — JSONB-фильтр в SQL; D3 — scope пробрасывается в traversal.

Чтение: `meta.organization_id` пишется GraphLifecycleService / EntityResolvedConsumer при создании узла. Query-слой ничего не пишет (I15).

---

## 3. Bounded Context Map (Обновлённый)

**Решение по ADR-050:** ADR-050 (Knowledge Graph как отдельный bounded context) **не был формализован** — в кодовой базе существует только как candidate в assessment и ссылка «планируется» в ADR-052. Следовательно: **Knowledge Graph — НЕ отдельный контекст; Knowledge Runtime (Freeze v2 §1.5) расширен** и владеет полным жизненным циклом графа. При этом **Entity Resolution выделен в отдельный 8-й контекст** (ADR-051), а **Automation добавлен 7-м контекстом** (ADR-043, B5). Итого после Program C: **8 bounded contexts**.

### 3.1 Сводная карта

| # | Bounded Context | Канонический источник | Владелец записи | События (EMIT) | Изменение vs v2 |
|:-:|-----------------|-----------------------|-----------------|----------------|-----------------|
| 1 | **Document Intake** | `public.document_intake` | DocumentLifecycle | `document.ready` | — |
| 2 | **Deal Management** | `deals`, `deal_participants` | DealLifecycleService (sole writer status/stage) | `deal.status_changed`, `deal.accounting_ready` | — |
| 3 | **Organization Domain** | `compliance.organization_profiles` | — | — | — |
| 4 | **Business Workflows** | `deal_checkpoints`, `deal_slas` | CheckpointService / SLAService / ComplianceService (gate) | `checkpoint.*`, `sla.*`, `compliance.*` | — |
| 5 | **Knowledge Runtime** (расширен) | `graph_nodes`, `graph_edges` | GraphLifecycleService (nodes, sole writer) + **KnowledgeEdgeWriter (edges, sole writer, ADR-052)** | `entity.resolved` потребляет; graph-события не эмитит | ✅ Расширен |
| 6 | **Accounting** | `accounting_documents` | DealAccountingConsumer | — | — |
| 7 | **Automation** (ADR-043) | `automation_tasks`, `automation_reminders`, `automation_escalations` | TaskOrchestrator / ReminderService / EscalationService | `task.*`, `reminder.*`, `escalation.*` | ✅ Новый (B5) |
| 8 | **Entity Resolution** (ADR-051) | `entity_resolutions`, `resolution_reviews`, `resolution_audit_log` | **EntityResolutionService — sole writer resolution-решений** | `entity.resolved`, `entity.merged`, `entity.review_needed` | ✅ Новый (Program C) |

### 3.2 Knowledge Runtime (расширенный, замена v2 §1.5)

| Аспект | Значение |
|--------|----------|
| **Модуль** | `backend/services/knowledge_runtime/`, `backend/services/knowledge/`, `backend/services/knowledge_edge_writer.py` |
| **Владеет узлами** | `graph_nodes` — `GraphLifecycleService` (sole writer, через GraphSyncConsumer / KnowledgeRuntimeConsumer / sync_entity) |
| **Владеет рёбрами** | `graph_edges` — **`KnowledgeEdgeWriter`** (sole writer, ADR-052); KnowledgeGraphBuilder — только bootstrap/rebuild |
| **Проекции** | `knowledge.projection_store` (materialized views) — остаются в accounting_binding (ADR-053) |
| **Query-слой** | read-only: `KnowledgeQueryService`, `GraphTraversalService`, `CrossDocumentIntelligenceService` (I15) |
| **Граница** | Knowledge Runtime — извлечение и хранение знаний из документов + запросы к графу. Не мутирует Deal, не участвует в compliance gate, не пишет в чужие таблицы. |

### 3.3 Entity Resolution (новый контекст, ADR-051)

| Аспект | Значение |
|--------|----------|
| **Канонический источник** | `entity_resolutions` (+ `resolution_reviews`, `resolution_audit_log`) |
| **Владелец** | `EntityResolutionService` — единственный writer resolution-решений |
| **Модель** | MatchRequest → CandidateSearch → SignalCollection → ResolutionDecision (entity-resolution-model.md) |
| **Исходящие события** | `entity.resolved`, `entity.merged`, `entity.review_needed` |
| **Потребляемые события** | `document.analyzed` (extraction complete), `entity.created` |
| **Граница** | Владеет **решениями о тождественности** (identity rules, confidence, merge policy по ADR-051). НЕ владеет самими сущностями (Client, Property, Deal) и НЕ пишет в `graph_edges` — материализацию `entity.resolved` → SAME_AS выполняет KnowledgeEdgeWriter (Knowledge Runtime). |

---

## 4. Invariants v3

**Инварианты I1–I12 из Freeze v2 остаются Frozen и Verified** (см. v2 §4 — sole writer deal.status, canonical source document_intake, correlation_id/organization_id в событиях, outbox, делегирование workflow-сервисов). Ниже — дополнение v3.

| # | Инвариант | Проверка | Статус |
|:-:|-----------|----------|:------:|
| **I13** | **KnowledgeEdgeWriter — sole writer `graph_edges`** | Grep-аудит: активные писатели — только `KnowledgeEdgeWriter` (`create_edge`/`create_edge_between_entities`, через EntityResolvedConsumer и RelationshipEnrichmentService); `KnowledgeGraphBuilder._upsert_edge` — только `POST /knowledge/rebuild` (bootstrap); legacy `backend/ai/pipeline/orchestrator.py` (DocumentPipeline) — **dead code** (0 импортов), кандидат на удаление. UNIQUE `(source_node_id, target_node_id, edge_type)` + CHECK `ck_graph_edges_edge_type` (миграция 046). | ✅ Verified |
| **I14** | **Entity resolution — по контракту ADR-051** | Canonical identity rules per entity type (ИНН/паспорт/кад. номер/OGRN/document_id), дискретная confidence taxonomy (EXACT/HIGH/MEDIUM/LOW/NONE), merge policy и conflict resolution — задокументированы и единственны. Решения — только `EntityResolutionService`; `entity.resolved` → SAME_AS через KnowledgeEdgeWriter (strategy/evidence в metadata). Нет ad-hoc identity правил. | ✅ Enforced |
| **I15** | **Query-слой read-only** | `KnowledgeQueryService`, `GraphTraversalService`, `CrossDocumentIntelligenceService` — только SELECT по `graph_nodes`/`graph_edges`/Document/Deal/DealParticipant; ни один query-роут не пишет. `RelationshipEnrichmentService` — пишет **только** через `KnowledgeEdgeWriter` (не напрямую). Frozen результаты (Q8): `EntityDetail`, `SearchPage`, `ExplainResult`, `EdgeProvenance` — frozen dataclasses. | ✅ Clean |

### 4.1 Grep Audit (v3)

**`graph_edges` production-писатели (2026-08-02):**
```
backend/services/knowledge_edge_writer.py        → create_edge / create_edge_between_entities  ← ЕДИНСТВЕННЫЙ активный путь
backend/ai/graph/__init__.py                     → KnowledgeGraphBuilder._upsert_edge          ← только /knowledge/rebuild (bootstrap)
backend/ai/pipeline/orchestrator.py              → DocumentPipeline._upsert_edge("refers_to")  ← DEAD CODE (не импортируется)
backend/services/processing/steps/knowledge_step.py → domain GraphEdge (не таблица)             ← не писатель БД
```

**Роуты query-слоя — только GET + `get_session`, без INSERT/UPDATE/DELETE:** подтверждено по `backend/api/routes/knowledge.py` (D1/D2/D3, C1, C3).

---

## 5. Что запрещено без ADR (Program D)

### 5.1 Наследуемые запреты (v2 §6, остаются в силе)
Изменение `deal.status`/`lifecycle_stage` вне DealLifecycleService (I1/I2); новый EventType или изменение payload (v2 §3); изменение canonical source `public.document_intake` (I3); новый bounded context без обновления этого документа.

### 5.2 Новые запреты (Program D)

| Изменение | Требует ADR? | Обоснование |
|-----------|:-----------:|-------------|
| **AI не владеет бизнес-правилами без контракта** | ✅ | AI-inferred relationships (ADR-0008 Source 3) отложены до Program D. Semantic edges — только через задокументированные `enrich_*` методы RelationshipEnrichmentService с confidence по ADR-051. Никакой AI-код не создаёт рёбра/identity-решения напрямую. |
| **Изменение edge ownership (I13)** | ✅ | Прямая запись `graph_edges` вне `KnowledgeEdgeWriter` (кроме bootstrap-пути `KnowledgeGraphBuilder.build_full()`) нарушает I13. |
| **Изменение entity identity rules (I14)** | ✅ | Новый identity-признак, изменение весов/порогов, новая merge-стратегия или конфликт-правило — меняет ADR-051 контракт. |
| Новый edge_type | ✅ | CHECK `ck_graph_edges_edge_type` — расширение требует миграции + обновления словаря EdgeType (ADR-052). |
| Интеграция `knowledge_revisions` ↔ `graph_nodes` | ✅ | ADR-053: «два мира» не объединяются до Program D (Compliance & Audit). |
| Удаление KnowledgeGraphBuilder | ✅ | Нужен для bootstrap/восстановления графа (ADR-052 §2.5). |
| Новый query-роут с записью | ✅ | Нарушает I15 — query-слой строго read-only. |
| Новый consumer на `document.ready`/`deal.status_changed` для enrichment | ❌ | Эволюция Event Backbone (кандидат Wave D/Program D) — если пишет через KnowledgeEdgeWriter (I13) и не меняет edge-словарь. |

### 5.3 Program D — известные кандидаты (не заморожены)
- AI-inferred relationships (ADR-0008 Source 3) — с обязательным контрактом и confidence.
- Embedding-based resolution (ADR-0007 Stage 3) — расширение pipeline, identity rules не меняет.
- Human-review UI для MEDIUM/LOW resolution-решений.
- Удаление dead code: `KnowledgeRuntimeIntegrator`, `backend/ai/pipeline/orchestrator.py` (DocumentPipeline).
- Consumer-обёртки для RelationshipEnrichmentService (сейчас вызывается через сервис/route).
- Organization Domain → граф (sync entity + BELONGS_TO) — G10/G11 из assessment.

---

## 6. ADR Trigger Matrix v3

| Изменение | Требует ADR? | Причина |
|-----------|:-----------:|---------|
| Изменение identity rules / confidence taxonomy / merge policy | ✅ | Нарушает I14 / ADR-051 |
| Прямая запись `graph_edges` вне KnowledgeEdgeWriter | ✅ | Нарушает I13 / ADR-052 |
| Новый edge_type | ✅ | CHECK-ограничение + словарь ADR-052 |
| Запись в граф из query-слоя | ✅ | Нарушает I15 |
| AI-сгенерированные рёбра/identity-решения без контракта | ✅ | §5.2 — AI не владеет бизнес-правилами |
| Интеграция knowledge_revisions ↔ graph_nodes | ✅ | ADR-053 (Program D) |
| Новый consumer для enrichment (через KnowledgeEdgeWriter) | ❌ | Эволюция Event Backbone |
| Новый read-only query-роут | ❌ | Если не нарушает I13–I15 |
| Изменение `deal.status`/переходов / event payload / canonical source | ✅ | v2 §6 (I1–I12) |

---

## 7. Summary

| Domain | Status |
|--------|--------|
| Entity Resolution contract (ADR-051, Accepted 2026-08-02) | ✅ Frozen |
| Single Edge Writer — KnowledgeEdgeWriter (ADR-052, Accepted 2026-08-02) | ✅ Verified (grep audit) |
| Event-driven edge creation (entity.resolved → SAME_AS) | ✅ Enforced |
| Incremental projection (digest-based freshness, C4) | ✅ Verified (P1–P10) |
| Knowledge Query API (D1/D2/D3 + C1/C3 routes) | ✅ Frozen |
| Pagination B4 `{items, total, limit, offset}` | ✅ Enforced (единый контракт) |
| Org visibility boundary (B2/ADR-005) во всех query-путях | ✅ Enforced |
| Bounded Context Map (8 contexts; KG — в Knowledge Runtime; ER — 8-й) | ✅ Frozen |
| Invariants I1–I12 (v2) + I13–I15 (v3) | ✅ All clean |
| Grep audit (edge writers, query read-only) | ✅ Passed |

### 7.1 ADR Status Index (Program C)

| ADR | Title | Status | Accepted |
|-----|-------|--------|----------|
| ADR-042 | Deal Lifecycle State Machine | ✅ Accepted | 2026-07-29 |
| ADR-043 | Automation Bounded Context | ⚠️ Draft (B5; контекст заморожен в Freeze v2/v3) | — |
| ADR-050 | Knowledge Graph as 8th Bounded Context | ⛔ **Deferred** — не формализован (KG остаётся в Knowledge Runtime, Freeze v3 §3) | — |
| ADR-051 | Entity Resolution Contract | ✅ **Accepted** | 2026-08-02 |
| ADR-052 | Single Edge Writer — KnowledgeEdgeWriter | ✅ **Accepted** | 2026-08-02 |

**Примечание:** ADR-050 не принимается — Knowledge Graph **не** выделяется в отдельный bounded context; полный lifecycle графа остаётся за расширенным Knowledge Runtime (Freeze v3 §3.1, §3.2). ADR-051/052 приняты 2026-08-02 (Program C Wave A/B) и заморожены настоящим документом.

---

*Документ создан 2026-08-02. Версия 3.0.0.*
*Base commit: `fd076ff` (feat(program-c): Wave D — Knowledge Query API).*
*Predecessors: Architecture Freeze v2 (base `0e1c9b2`), ADR-043, ADR-051, ADR-052.*
*Следующий checkpoint: Architecture Freeze v4 (после Program D — Compliance & Audit, AI-inferred relationships).*
