---
status: Frozen
date: 2026-08-02
author: Architect (RealtorOS)
version: 4.0.0
context: Program C Complete → Baseline for Program D (entry point)
predecessors:
  - docs/architecture/architecture-freeze-v3.md
  - docs/architecture/architecture-freeze-v2.md
  - docs/adr/ADR-043-automation-bounded-context.md
  - docs/adr/ADR-051-entity-resolution-contract.md
  - docs/adr/ADR-052-single-edge-writer.md
  - docs/architecture/program-d-backlog.md
base_commit: 688eb68
---

# Architecture Freeze v4 — Baseline для Program D

> Настоящий документ фиксирует архитектурное состояние проекта после завершения Program C (HEAD `688eb68`, Freeze v3 sync) и **является точкой входа для Program D**. Freeze v3 остаётся в силе и наследуется полностью; v4 **консолидирует** состояние в компактный baseline: карта bounded contexts, инварианты I1–I15, Ownership Matrix v4, query- и event-контракты, список «что стабильно».
>
> Все перечисленные ниже решения — **Frozen**. Изменение требует нового ADR.

---

## 1. Product Layer после Program C

После Program C продукт состоит из **8 bounded contexts**. Knowledge Graph **не** выделен в отдельный контекст (ADR-050 **deferred**, не формализован): полный жизненный цикл графа остаётся за **расширенным Knowledge Runtime**. **Entity Resolution** выделен в 8-й контекст (ADR-051, Accepted 2026-08-02); **Automation** — 7-й контекст (ADR-043, Draft).

| # | Bounded Context | Канонический источник | Владелец записи | События (EMIT) |
|:-:|-----------------|-----------------------|-----------------|----------------|
| 1 | **Document Intake** | `public.document_intake` | DocumentLifecycle | `document.ready` |
| 2 | **Deal Management** | `deals`, `deal_participants` | DealLifecycleService (sole writer status/stage, ADR-042) | `deal.status_changed`, `deal.accounting_ready` |
| 3 | **Organization Domain** | `compliance.organization_profiles` | — | — |
| 4 | **Business Workflows** | `deal_checkpoints`, `deal_slas` | CheckpointService / SLAService / ComplianceService (gate) | `checkpoint.completed`, `sla.*`, `compliance.*` |
| 5 | **Knowledge Runtime** (расширен) | `graph_nodes`, `graph_edges` | GraphLifecycleService (nodes, sole writer) + **KnowledgeEdgeWriter** (edges, sole writer, ADR-052) | потребляет `entity.resolved`; graph-события не эмитит |
| 6 | **Accounting** | `accounting_documents` | DealAccountingConsumer / DealAccountingService | — |
| 7 | **Automation** (ADR-043) | `automation_tasks`, `automation_reminders`, `automation_escalations` | TaskOrchestrator / ReminderService / EscalationService | `task.*`, `reminder.*`, `escalation.*` (по ADR-043 Draft) |
| 8 | **Entity Resolution** (ADR-051) | `entity_resolutions`, `resolution_reviews`, `resolution_audit_log` | **EntityResolutionService — sole writer resolution-решений** | `entity.resolved`, `entity.merged`, `entity.review_needed` |

**Knowledge Runtime (расширенный):** владеет узлами (`graph_nodes`, GraphLifecycleService — sole writer через GraphSyncConsumer / KnowledgeRuntimeConsumer / sync_entity), рёбрами (`graph_edges`, KnowledgeEdgeWriter — sole writer, ADR-052), проекциями (`knowledge.projection_store` — остаются в accounting_binding, ADR-053) и read-only query-слоем (KnowledgeQueryService, GraphTraversalService, CrossDocumentIntelligenceService). Граница: извлечение и хранение знаний + запросы к графу; не мутирует Deal, не участвует в compliance gate.

**Entity Resolution (8-й контекст):** владеет **решениями о тождественности** (identity rules, confidence taxonomy, merge policy по ADR-051). НЕ владеет самими сущностями (Client, Property, Deal) и НЕ пишет в `graph_edges` — материализацию `entity.resolved` → SAME_AS выполняет KnowledgeEdgeWriter (Knowledge Runtime).

---

## 2. Инварианты I1–I15 (полный список)

Инварианты I1–I12 (Freeze v2) + I13–I15 (Freeze v3). Все — **Frozen и Verified/Enforced**. Program D не имеет права их нарушать.

| # | Инвариант | Проверка | Статус |
|:-:|-----------|----------|:------:|
| **I1** | **DealLifecycleService — sole writer `deal.status`** | `grep "deal\.status ="` — единственное production-вхождение `deal_lifecycle_service.py:189` | ✅ Clean |
| **I2** | **DealLifecycleService — sole writer `deal.lifecycle_stage`** | Единственное production-вхождение `deal_lifecycle_service.py:346` | ✅ Clean |
| **I3** | **`public.document_intake` — canonical source** | Document identity всегда `public.document_intake.document_id`; `accounting.document_intake`, `knowledge.*` — проекции | ✅ Enforced |
| **I4** | **Все `event_outbox` события имеют `correlation_id`** | `EventAdapter.to_integration()` всегда устанавливает `metadata.correlation_id`; все 5 emitters проходят через него | ✅ Enforced |
| **I5** | **Все `event_outbox` события имеют `organization_id` в payload** | Проверены все 5 emitters (status_changed, compliance, sla, accounting_ready, document.ready); P0 fix `57d735c` | ✅ Enforced |
| **I6** | **PlaybookService — read-only** | Все методы — только `_repo.get_*`; нет INSERT/UPDATE/DELETE | ✅ Clean |
| **I7** | **CheckpointService — own state, delegates transitions** | Пишет только `deal_checkpoints` + `deal_timeline_events`; status transition — через `DealLifecycleService.transition()` | ✅ Clean |
| **I8** | **ComplianceService — gate, never mutates Deal** | `check_transition()` возвращает `ComplianceResult`; пишет только `event_outbox` | ✅ Clean |
| **I9** | **SLAService — tracking, never mutates Deal** | Пишет только `deal_slas` + `event_outbox`; никогда не вызывает `transition()` | ✅ Clean |
| **I10** | **Transactional Outbox — единственный путь публикации** | Все emitters INSERT в `event_outbox` в той же транзакции; нет прямых вызовов брокера | ✅ Enforced |
| **I11** | **Все workflow-сервисы (Mortgage, Registration, Closing) — delegate to CheckpointService** | Каждый вызывает `complete_checkpoint()` → `transition()`; ни один не пишет `deal.status =` | ✅ Clean |
| **I12** | **Correlation chain: document.ready → deal.accounting_ready** | `deal.accounting_ready.metadata.correlation_id` = `document.ready.event_id` (`deal_context_resolution_consumer.py:349`) | ✅ Enforced |
| **I13** | **KnowledgeEdgeWriter — sole writer `graph_edges`** | Grep-аудит (2026-08-02): активные писатели — только KnowledgeEdgeWriter; KnowledgeGraphBuilder — только `POST /knowledge/rebuild` (bootstrap); `backend/ai/pipeline/orchestrator.py` — dead code (0 импортов, кандидат PD-01). UNIQUE `(source_node_id, target_node_id, edge_type)` + CHECK `ck_graph_edges_edge_type` | ✅ Verified |
| **I14** | **Entity resolution — по контракту ADR-051** | Canonical identity rules per entity type, дискретная confidence taxonomy (EXACT/HIGH/MEDIUM/LOW/NONE), merge policy — единственны; решения — только EntityResolutionService; `entity.resolved` → SAME_AS через KnowledgeEdgeWriter | ✅ Enforced |
| **I15** | **Query-слой read-only** | KnowledgeQueryService / GraphTraversalService / CrossDocumentIntelligenceService — только SELECT; RelationshipEnrichmentService пишет только через KnowledgeEdgeWriter; frozen результаты (Q8): `EntityDetail`, `SearchPage`, `ExplainResult`, `EdgeProvenance` | ✅ Clean |

> **PD-02** (program-d-backlog.md) автоматизирует проверку I13 исполняемым архитектурным тестом — единственный пункт, который «добавляет» проверку, а не меняет инвариант.

---

## 3. Ownership Matrix v4

### 3.1 Сервисы и владение записью

| Сервис | Модуль | Владеет записью (пишет) | Читает | Мутирует Deal? |
|--------|--------|-------------------------|--------|:---:|
| **DealLifecycleService** | `backend/services/deal_lifecycle_service.py` | `deals.status`, `deals.lifecycle_stage` (только `transition()`/`transition_lifecycle()`), `event_outbox` (`deal.status_changed`) | `deals`, `deal_participants` | ✅ сам (sole writer, I1/I2) |
| **DocumentLifecycle** | `backend/services/document_lifecycle.py` | `public.document_intake` (lifecycle, `mark_document_ready`), `event_outbox` (`document.ready`) | `public.document_intake` | ❌ |
| **PlaybookService** | `backend/services/playbook_service.py` | — (read-only) | `playbook_definitions`, `deal_workflows` | ❌ (I6) |
| **CheckpointService** | `backend/services/checkpoint_service.py` | `deal_checkpoints`, `deal_timeline_events` (`checkpoint.completed`) | `deal_checkpoints`, playbook | ❌ делегирует переход в DealLifecycleService (I7) |
| **ComplianceService** | `backend/services/compliance_service.py` | `event_outbox` (`compliance.check_passed` / `check_failed`) | `deals`, `deal_checkpoints`, `deal_slas`, `document_requirements`, `deal_document_packages` | ❌ gate (I8) |
| **SLAService** | `backend/services/sla_service.py` | `deal_slas`, `event_outbox` (`sla.breached` / `sla.warning`) | `deal_slas`, `deals` | ❌ (I9) |
| **Mortgage/Registration/ClosingWorkflowService** | `backend/services/{mortgage,registration,closing}_workflow_service.py` | свои checkpoint-операции через CheckpointService | `deals`, checkpoints | ❌ делегируют (I11) |
| **DealContextResolutionConsumer** | `backend/infrastructure/consumers/deal_context_resolution_consumer.py` | `event_outbox` (`deal.accounting_ready`) | `public.document_intake`, `deals` | ❌ |
| **DealAccountingConsumer / DealAccountingService** | `backend/services/deal_accounting/` | `accounting_documents` | `event_outbox` (`deal.accounting_ready`), `deals` | ❌ |
| **GraphLifecycleService** | `backend/services/graph_lifecycle_service.py` | `graph_nodes` (sole writer, через GraphSyncConsumer / KnowledgeRuntimeConsumer / `sync_entity`), каскадный soft delete | `graph_nodes`, `graph_edges` | ❌ |
| **KnowledgeEdgeWriter** | `backend/services/knowledge_edge_writer.py` | `graph_edges` (**sole writer**, I13; `create_edge` / `create_edge_between_entities`, идемпотентный ON CONFLICT DO NOTHING) | `graph_nodes`, `graph_edges` | ❌ |
| **KnowledgeGraphBuilder** | `backend/ai/graph/__init__.py` | `graph_edges`/`graph_nodes` — **только** bootstrap `POST /knowledge/rebuild` (`build_full()`) | — | ❌ |
| **EntityResolvedConsumer** | `backend/infrastructure/consumers/entity_resolved_consumer.py` | рёбра — только через KnowledgeEdgeWriter (SAME_AS); узлы — через GraphLifecycleService | `entity.resolved` события | ❌ |
| **RelationshipEnrichmentService** | Wave C | рёбра — **только** через KnowledgeEdgeWriter (BELONGS_TO 0.95, REFERENCES 0.90, MENTIONED_IN 0.90, SAME_AS) | `graph_nodes`, `graph_edges`, Document/Deal | ❌ |
| **EntityResolutionService** | ADR-051 | `entity_resolutions`, `resolution_reviews`, `resolution_audit_log` (sole writer, I14); `event_outbox` (`entity.resolved` / `entity.merged` / `entity.review_needed`) | entity-данные (Client/Property/Deal), resolution-таблицы | ❌ |
| **Automation (TaskOrchestrator / ReminderService / EscalationService)** | ADR-043 (Draft) | `automation_tasks`, `automation_reminders`, `automation_escalations` | deal/checkpoint/sla-состояние | ❌ |

### 3.2 Write contracts (кто пишет ключевые таблицы)

| Таблица | Кто пишет | Запрещено |
|---------|-----------|-----------|
| `deals.status` / `deals.lifecycle_stage` | **только** DealLifecycleService (I1/I2) | всем остальным, включая consumers и AI |
| `public.document_intake` | **только** DocumentLifecycle (I3) | прямые записи из других контекстов |
| `graph_nodes` | **только** GraphLifecycleService | query-слой (I15), AI-код |
| `graph_edges` | **только** KnowledgeEdgeWriter + KnowledgeGraphBuilder (bootstrap/rebuild) (I13) | всем остальным (Workflow, Deal, SLA, Compliance, Automation — только emit событий) |
| `entity_resolutions` / `resolution_reviews` / `resolution_audit_log` | **только** EntityResolutionService (I14) | ad-hoc identity-правила, AI-код без контракта |
| `event_outbox` | все 5+ emitters через Transactional Outbox в той же транзакции (I10) | прямые вызовы брокера |
| `deal_checkpoints` / `deal_slas` / `automation_*` | CheckpointService / SLAService / Automation-сервисы (own state) | DealLifecycleService не пишет в них |

### 3.3 Read contracts (кто читает)

| Потребитель | Что читает | Источник |
|-------------|-----------|----------|
| KnowledgeQueryService / GraphTraversalService / CrossDocumentIntelligenceService (I15) | `graph_nodes`, `graph_edges`, Document, Deal, DealParticipant | query-роуты `/knowledge/*` |
| ComplianceService | `deals`, `deal_checkpoints`, `deal_slas`, `document_requirements`, `deal_document_packages` | compliance gate |
| PlaybookService | `playbook_definitions`, `deal_workflows` | read-only навигация |
| DealAccountingConsumer | `deal.accounting_ready` → `deals` | accounting-контекст |
| KnowledgeEdgeWriter / RelationshipEnrichmentService | `graph_nodes` (поиск узлов по entity) | создание рёбер |
| Automation-сервисы | deal/checkpoint/sla-состояние | триггеры задач (ADR-043) |

---

## 4. Query Contracts (Program C Wave D, Frozen)

Knowledge Query API — **read-only** (I15), prefix `/api/v1/knowledge`, все роуты с `get_session`.

### 4.1 Route Table

| Route | Параметры | Сервис | Ответ |
|-------|-----------|--------|-------|
| `GET /knowledge/entities/{entity_id}` (D1) | `entity_type`, `organization_id` | `KnowledgeQueryService.get_entity` | entity detail + confidence (max инцидентных рёбер) + provenance; **404** если нет/скрыт org-scope |
| `GET /knowledge/search` (D2) | `q`, `type`, `min_confidence`, `organization_id`, `date_from`, `date_to`, `limit`, `offset`, `sort` (`relevance`/`created_at`/`title`) | `KnowledgeQueryService.search` | B4-пагинация `{items, total, limit, offset}`; `min_confidence` через EXISTS; JSONB-фильтр org-scope в SQL |
| `GET /knowledge/explain` (D3) | `source`, `target`, `max_depth` (≤6), `source_type`, `target_type`, `organization_id` | `KnowledgeQueryService.explain` | кратчайший путь (BFS, cycle-safe) + confidence/provenance рёбер; `overall_confidence = min` по рёбрам; **404** если пути нет |
| `GET /knowledge/related` (C1) | `entity_id`, `entity_type` (client/property/organization), `limit`, `offset` | `CrossDocumentIntelligenceService` | related documents + duplicates (или related deals) + `{total, limit, offset}` |
| `GET /knowledge/traverse/neighbors` (C3) | `entity_id`, `depth` (≤6), `entity_type`, `edge_types`, `limit`, `offset`, `organization_id` | `GraphTraversalService.neighbors` | `{neighbors[], total, limit, offset}` |
| `GET /knowledge/traverse/paths` (C3) | `source`, `target`, `max_depth` (≤6), `source_type`, `target_type`, `limit`, `offset`, `organization_id` | `GraphTraversalService.paths` | `{paths[], total, limit, offset}` |

**Вне контракта (не замораживаются):** `POST /knowledge/search` (векторный, KnowledgeSearchService) и `POST /knowledge/rebuild` (KnowledgeGraphBuilder — bootstrap, I13).

### 4.2 Pagination — формат B4

Единый контракт со всем продукт-API (B4 Phase 3/4): **`{items, total, limit, offset}`**. `items` — срез `[offset : offset + limit]`; `total` — полное число совпадений **до среза**; `limit`/`offset` — запрошенные. Применяется к: search, related, traverse/neighbors, traverse/paths. Невалидные `limit`/`offset`/`sort`/`min_confidence`/org-UUID → **422**. Детерминизм (P8): при `sort=relevance` — префиксные совпадения первыми, затем `created_at DESC, node_id`.

### 4.3 Org Visibility Boundary (B2 / ADR-005)

1. Роуты парсят `organization_id` (CSV UUID) через `_parse_org_scope()` → `set[UUID] | None`; невалидный UUID → 422.
2. `GraphTraversalService._org_visible(node, org_ids)`: scope пуст/None → всё видимо; иначе узел виден **только** если `meta.organization_id ∈ scope`.
3. **Узел без `organization_id` в meta при активном scope невидим** — «нет org → нет доступа», а не «доступно всем» (строгая граница B2).
4. Применение: traversal исключает узлы вне scope из обхода (пути не «протекают» через чужие организации); D1 — 404; D2 — JSONB-фильтр в SQL; D3 — scope пробрасывается в traversal. `meta.organization_id` пишут GraphLifecycleService / EntityResolvedConsumer при создании узла; query-слой ничего не пишет (I15).

---

## 5. Event Contracts (актуальные)

Все события проходят через **Transactional Outbox** (I10): `DomainEvent` → `EventAdapter.to_integration()` → `IntegrationEvent` → `event_outbox` (в той же транзакции). Обязательные поля metadata: `correlation_id` (I4); обязательные поля payload: `organization_id` (I5).

| Событие | Источник (единственная точка) | Consumer | Контракт |
|---------|-------------------------------|----------|----------|
| **`document.ready`** | `DocumentLifecycle.mark_document_ready` (`document_lifecycle.py:112-189`) | `DealContextResolutionConsumer` | payload: `document_id`, `organization_id`, `status: READY`, `previous_status`, `profile`, `contract_number`, `total_price`, `buyer_name`, `seller_name`; идемпотентность: повторный emit для READY — no-op |
| **`deal.status_changed`** | `DealLifecycleService.transition()` (`_emit_status_changed_event`, `deal_lifecycle_service.py:214-296`) | `TimelineConsumer` | payload: `deal_id`, `organization_id`, `old_status`, `new_status`, `old_stage`, `new_stage`, `reason`, `actor`, `timestamp`; единственная точка эмиссии — transition |
| **`deal.accounting_ready`** | `DealContextResolutionConsumer._emit_accounting_ready` (`deal_context_resolution_consumer.py:299-386`) | `DealAccountingConsumer` | payload: `deal_id`, `price`, `price_currency`, `commission`, `deposit_amount`, `organization_id`, `original_event_id` (= document.ready event_id), `original_event_type`; correlation chain I12 |
| **`checkpoint.completed`** | `CheckpointService._emit_checkpoint_completed` (`checkpoint_service.py:226-267`) | — (timeline) | хранилище `deal_timeline_events` (**не** `event_outbox` — timeline event); поля: `source_component`, `deal_id`, `checkpoint_id`, `checkpoint_key`, `stage`, `title`, `description` |
| **`sla.breached` / `sla.warning`** | `SLAService._emit_sla_event` / `_emit_sla_breached` / `_emit_sla_warning` (`sla_service.py:243-332`) | `SlaBreachConsumer` | payload: `deal_id`, `organization_id`, `sla_id`, `stage_key`, `due_date`, `status` (`breached`/`warning`), `progress` |
| **`compliance.check_passed` / `compliance.check_failed`** | `ComplianceService._emit_compliance_event` (`compliance_service.py:360-431`), вызывается из `check_transition()` перед transition | `ComplianceCheckConsumer` | payload: `deal_id`, `organization_id`, `current_status`, `target_status`, `lifecycle_stage` |
| **`entity.resolved`** | `EntityResolutionService` (решение DECIDED/APPLIED; ADR-051, entity-resolution-model.md §7.1) | `EntityResolvedConsumer` → KnowledgeEdgeWriter (SAME_AS, metadata: strategy/evidence/resolution_status) | payload: `resolution_id`, `entity_type`, `decision_type` (`auto_merge`/…), `confidence_level` (EXACT/HIGH/MEDIUM/LOW/NONE), `matched_entity_id`, `source_entity_id`, `source`, `organization_id` |

**Сопутствующие события Entity Resolution:** `entity.merged` (payload: `resolution_id`, `entity_type`, `target_entity_id`, `source_entity_id`, `fields_changed`, `changed_fields`, `organization_id`) и `entity.review_needed` (payload: `resolution_id`, `review_task_id`, `entity_type`, `confidence_level`, `extracted_label`, `candidates_count`, `conflict`, `organization_id`) — по ADR-051 §7.2–7.3.

**Automation-события** (`task.*`, `reminder.*`, `escalation.*`) — по ADR-043 (Draft), не заморожены до принятия ADR.

---

## 6. Что стабильно — не менять без ADR

| Решение | Инвариант/ADR | Что именно защищено |
|---------|---------------|---------------------|
| **DealLifecycleService — sole writer `deal.status`** | I1/I2, ADR-042 | Никакой код вне `transition()`/`transition_lifecycle()` не пишет `deal.status` / `deal.lifecycle_stage`; новые статусы/переходы — через ADR |
| **KnowledgeEdgeWriter — sole writer `graph_edges`** | I13, ADR-052 | Прямая запись рёбер вне KnowledgeEdgeWriter (кроме bootstrap `KnowledgeGraphBuilder.build_full()`) запрещена; новый edge_type — через миграцию + словарь EdgeType |
| **`public.document_intake` — canonical source** | I3 | Document identity всегда `public.document_intake.document_id`; все остальные таблицы документов — проекции |
| **Entity resolution rules (ADR-051)** | I14 | Identity rules (ИНН/паспорт/кад. номер/OGRN/document_id), confidence taxonomy (EXACT…NONE), merge policy и conflict resolution — единственны и неизменны без нового ADR |
| Query-слой read-only | I15 | Новый query-роут с записью запрещён; frozen результаты Q8 (`EntityDetail`, `SearchPage`, `ExplainResult`, `EdgeProvenance`) |
| Event contracts (таблица §5) | I4/I5/I10 | Новый EventType или изменение payload — breaking change для consumers, требует ADR; outbox — единственный путь публикации |
| Knowledge Runtime / ER границы | Freeze v3 §3 | KG не выделяется в отдельный контекст (ADR-050 deferred); EntityResolutionService не пишет `graph_edges` |
| `knowledge_revisions` ↔ `graph_nodes` не интегрируются | ADR-053 | «Два мира» не объединяются до Program D (Compliance & Audit) |

**Program D (backlog, program-d-backlog.md):** PD-01 (удаление dead code `backend/ai/pipeline/orchestrator.py` / `DocumentPipeline`) и PD-02 (автоматизация I13 архитектурным тестом) — **не меняют** замороженные контракты; выполняются в рамках данного freeze. Удаление `KnowledgeGraphBuilder` — требует ADR (запрещено).

---

## 7. Summary

| Domain | Status |
|--------|--------|
| Bounded Context Map (8 contexts; KG — в Knowledge Runtime, ADR-050 deferred; ER — 8-й) | ✅ Frozen |
| Invariants I1–I15 | ✅ All clean (I13 Verified grep-аудит, I14 Enforced, I15 Clean) |
| Ownership Matrix v4 (write/read contracts) | ✅ Frozen |
| Knowledge Query API (D1/D2/D3 + C1/C3) | ✅ Frozen |
| Pagination B4 `{items, total, limit, offset}` | ✅ Enforced |
| Org visibility boundary (B2/ADR-005) | ✅ Enforced |
| Event Contracts (7 актуальных + 2 сопутствующих ER) | ✅ Frozen |
| Stable surface (§6) — требует ADR для изменения | ✅ Frozen |
| Program D backlog (PD-01, PD-02) | 📋 Backlog (совместим с freeze) |

### 7.1 ADR Status Index

| ADR | Title | Status | Accepted |
|-----|-------|--------|----------|
| ADR-042 | Deal Lifecycle State Machine | ✅ Accepted | 2026-07-29 |
| ADR-043 | Automation Bounded Context | ⚠️ Draft (контекст заморожен в Freeze v2/v3/v4) | — |
| ADR-050 | Knowledge Graph as Bounded Context | ⛔ **Deferred** — не формализован (KG остаётся в Knowledge Runtime) | — |
| ADR-051 | Entity Resolution Contract | ✅ **Accepted** | 2026-08-02 |
| ADR-052 | Single Edge Writer — KnowledgeEdgeWriter | ✅ **Accepted** | 2026-08-02 |
| ADR-053 | Accounting «два мира» (knowledge_revisions ↔ graph) | ✅ Deferred до Program D | — |

---

*Документ создан 2026-08-02. Версия 4.0.0.*
*Base commit: `688eb68` (docs: ADR-051/052 Accepted, freeze v3 sync, Program D backlog).*
*Predecessors: Architecture Freeze v3 (base `fd076ff`), Freeze v2 (base `0e1c9b2`), ADR-043, ADR-051, ADR-052, program-d-backlog.md.*
*Следующий checkpoint: Architecture Freeze v5 (после Program D — Compliance & Audit, AI-inferred relationships).*
