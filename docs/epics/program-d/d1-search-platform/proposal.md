---
title: "D1.1 — Search Architecture Proposal: Universal Search Platform"
status: Draft
date: 2026-08-02
author: RealtorOS Architecture
version: 0.1.0
context: Program D — D1 Search Platform (entry point, Phase 0 — no code)
based_on:
  - Architecture Freeze v4 (2026-08-02, base 688eb68 / HEAD 17f2696)
  - B4 API Consolidation (Specification pattern, pagination B4)
  - Program C Wave D (Knowledge Query API — query-слой read-only, I15)
  - ADR-005 / B2 (Org visibility boundary)
---

# D1.1 — Search Architecture Proposal: Universal Search Platform

> **Phase 0 — код не пишем.** Документ фиксирует архитектуру **Universal Search**
> (D1) для Program D: единый read-side поиск по Deal, Organization, Document,
> Workflow поверх замороженного baseline Freeze v4.
>
> **Жёсткие ограничения:** write-side не трогаем; инварианты I1–I15 (Freeze v4)
> не нарушаем; новые query-контракты — только read-only (I15).

---

## 1. Цели и границы D1

### 1.1 Цель

Write-side (Programs B/C) создаёт факты: сделки, организации, документы,
workflow-состояние, события. Read-side должен **организовывать эти факты для
пользователя**. D1 даёт единый, предсказуемый, контрактный способ поиска по
четырём доменным сущностям:

| Сущность | Канонический источник (Freeze v4 §1) | Что ищем |
|----------|--------------------------------------|----------|
| **Deal** | `deals` (+ `deal_participants`) | title, description, status, stage, участники, price |
| **Organization** | `compliance.organization_profiles` | название, ИНН, OGRN, статус, tax regime |
| **Document** | `public.document_intake` (I3) | contract_number, buyer/seller, profile, статус |
| **Workflow** | `deal_checkpoints`, `deal_slas`, `deal_workflows` | stage, checkpoint, SLA due/status |

### 1.2 Входит в D1 ✅

- **Universal Search контракт** — единая модель запросов `SearchRequest` /
  `SearchResult` (B4-пагинация) для всех Product API.
- **Query Layer** — read-only search-сервисы поверх существующих Application
  Services (DealApplicationService, OrganizationApplicationService,
  DocumentApplicationService, WorkflowApplicationService).
- **Search Service + Specifications** — Repository/Specification pattern как в
  B4 (`DealSpecification`, `PaginatedResult`).
- **Projection strategy** — определение read-side представлений: какие таблицы
  читаются, какие агрегаты доступны, какие JOIN допустимы (раздел 3).
- **Per-entity search** (deals, organizations, documents, workflows) с единым
  контрактом + **universal search** (один запрос, фильтр `entity_type`,
  ответ с дискриминатором `entity_type`).

### 1.3 ❌ НЕ входит в D1 (→ D2 Knowledge Search)

| Исключено | Куда | Почему |
|-----------|------|--------|
| **Knowledge Search** (граф: `GET /knowledge/search`, `POST /knowledge/search` векторный) | D2 | Граф — отдельный read-side (Knowledge Runtime, I15, Q8 frozen `SearchPage`) |
| **Graph traversal** (neighbors/paths, Wave C/D) | D2 | Уже реализовано в KnowledgeQueryService/GraphTraversalService |
| **Semantic ranking / relevance по графу** | D2 | D1 — детерминированный структурный поиск (B4 ILIKE + фильтры) |
| **Vector search / embeddings / AI retrieval** | D2 | D1 не использует AI-компоненты (v1 = rule-based) |
| **Explainability / provenance рёбер** (`ExplainResult`, `EdgeProvenance`) | D2 | Q8 frozen-результаты Knowledge Runtime, не трогаем |
| **Entity Resolution** (identity rules, confidence, merge, ADR-051) | I14 / D2 | Решения о тождественности — только EntityResolutionService |
| **Изменение write-side** (новые писатели, события, consumers) | — | Запрещено Freeze v4 (I1–I15, §6 stable surface) |

> **Граница:** D1 ищет **структурные сущности** по их полям (как B4 deals list).
> D2 ищет **знания в графе** (связи, confidence, provenance). Разные домены,
> разные сервисы, разные контракты. D1 не вызывает KnowledgeQueryService и
> наоборот.

### 1.4 Принципы (Freeze v4 compliance)

1. **Read-only** — query-слой ничего не пишет (I15). Новый query-роут с записью запрещён.
2. **Sole writers не трогаем** — никакой код D1 не пишет `deal.status` /
   `deal.lifecycle_stage` (I1/I2), `graph_edges` (I13), `document_intake` (I3),
   resolution-таблицы (I14).
3. **Application Layer mandatory** — роуты — тонкие адаптеры:
   `Route → ApplicationService → Repository/Specification` (B4 конвенция).
4. **Один контракт** — B4 пагинация `{items, total, limit, offset}` для всего
   Product API (Freeze v4 §4.2).
5. **Детерминизм** — стабильный порядок результатов: primary sort + tie-break
   по `id` (как Wave D P8).
6. **Org visibility (ADR-005/B2)** — поиск уважает org-scope:
   `organization_id ∈ scope`; сущность без org при активном scope невидима.
7. **Проекции — read-представления**, не копии-источники: canonical sources
   остаются единственными источниками истины (I3 и др.).

---

## 2. Универсальная модель запросов

Единая модель для **всех** search-эндпоинтов Product API (per-entity и
universal). Реализация — frozen dataclasses (доменный слой, 0 зависимостей),
как в B3/B4 и Wave D.

### 2.1 SearchRequest

```python
@dataclass(frozen=True)
class SearchRequest:
    """Универсальный запрос поиска. Все поля опциональны."""
    q: str | None = None                 # текст поиска (ILIKE по whitelist-полям)
    filters: FilterSet = field(default_factory=FilterSet)
    sort: SortSpec | None = None         # None → default sort
    page: PageSpec = field(default_factory=PageSpec)  # limit/offset (B4)
    entity_type: EntityType | None = None  # universal search: сузить тип
```

- `q` — строка поиска; пустая строка = «все записи» (list-режим).
- `filters` — типизированный набор фильтров (2.3).
- `sort` — whitelist-поле + направление (2.4).
- `page` — B4-пагинация (2.4).
- `entity_type` — только для universal search (`deal`/`organization`/`document`/`workflow`); для per-entity эндпоинтов фиксирован.

### 2.2 SearchResult (формат B4)

```python
@dataclass(frozen=True)
class SearchResult:
    """Единый ответ поиска — B4 формат (Freeze v4 §4.2)."""
    items: list[SearchItem]
    total: int      # полное число совпадений ДО среза
    limit: int      # запрошенный limit
    offset: int     # запрошенный offset
```

- `items` — срез `[offset : offset + limit]`.
- Каждый `SearchItem` — сериализация доменного агрегата (раздел 3.2) + обязательный
  дискриминатор `entity_type` (для universal search).
- **Невалидные** `limit`/`offset`/`sort`/`entity_type`/org-UUID → **422**
  (AppError, единый error-контракт B4).
- **Не конфликтует** с frozen `SearchPage` (Q8, Knowledge Runtime): это другой
  контракт другого read-side. Имя результата D1 — `SearchResult`.

### 2.3 QuerySpecification / Filter

Композируемые спецификации — **ровно как B4** (`DealSpecification.apply(stmt) -> Select`):

```python
class QuerySpecification(ABC):
    @abstractmethod
    def apply(self, stmt: Select) -> Select: ...

class FilterSet:
    """Набор фильтров → список спецификаций."""
    def to_specs(self) -> list[QuerySpecification]: ...
```

| Filter | Спецификация | Семантика |
|--------|--------------|-----------|
| Текстовый поиск | `TextSearchSpec(q, fields)` | `ILIKE %q%` по whitelist-полям сущности (как B4 `SearchSpec`) |
| Статус | `StatusSpec(value)` | equality по каноническому статусу |
| Стадия (Deal/Workflow) | `LifecycleStageSpec(value)` | equality по `lifecycle_stage` |
| Дата-диапазон | `DateRangeSpec(from, to)` | `created_at`/`due_date` BETWEEN (как B4 `DateRangeSpec`) |
| Организация | `OrganizationIdSpec(org_ids)` | org-scope: `organization_id ∈ set` (ADR-005) |
| Тип сущности | `EntityTypeSpec(entity_type)` | universal search: WHERE по типу |
| Не удалено | `NotDeletedSpec()` | `deleted_at IS NULL` (как B4) |

### 2.4 Sort / Pagination

**Sort — whitelist, детерминизм обязателен:**

| Сущность | Допустимые поля sort | Default |
|----------|----------------------|---------|
| Deal | `created_at`, `updated_at`, `price`, `status` | `created_at DESC, id` |
| Organization | `created_at`, `name` | `created_at DESC, id` |
| Document | `created_at`, `document_type`, `status` | `created_at DESC, id` |
| Workflow | `created_at`, `due_date` (SLA), `stage` | `created_at DESC, id` |

- Любой `sort` **дополняется tie-break по `id`** (детерминизм, Wave D P8).
- Неизвестное поле sort → **422** (не тихий fallback).

**Pagination (B4):**

- Канонические параметры: `limit` (1..100, default 20), `offset` (≥0, default 0).
- Совместимость с B4 deals (`page`/`page_size`): `offset = (page - 1) * page_size`.
  D1 контракт нормализует оба входа, ответ всегда B4 `{items, total, limit, offset}`.
- `total` — COUNT **до** среза; всегда один COUNT-запрос + один SELECT (никаких N+1).

### 2.5 Контракт для всех Product API

Единый контракт применяется к:

| Эндпоинт | Статус |
|----------|--------|
| `GET /api/v1/search` — universal (entity_type опционален) | 🆕 D1.4 |
| `GET /api/v1/deals` — per-entity search (B4 уже соответствует) | ✅ существует, контракт совпадает |
| `GET /api/v1/organizations` — per-entity search | 🆕 контракт-адаптация D1.4 |
| `GET /api/v1/documents/list` — per-entity search | 🆕 контракт-адаптация D1.4 |
| `GET /api/v1/deals/{id}/workflow` + workflow search | 🆕 контракт-адаптация D1.4 |

Правила контракта:
1. Одинаковые имена параметров: `q`, `limit`, `offset`, `sort`, `organization_id`, `entity_type`.
2. Одинаковый формат ответа: `{items, total, limit, offset}` (B4, Freeze v4 §4.2).
3. Одинаковый error-контракт: AppError → `{"error": {code, message, details}}`; невалидный ввод → 422.
4. Одинаковое поведение org-scope (ADR-005).

---

## 3. Read-side контракты

Определяет, **что именно читает query-слой D1**. Всё — read-only (I15).

### 3.1 Таблицы чтения (проекции)

| Сущность | Таблицы (read) | Статус в Freeze v4 | Роль |
|----------|----------------|--------------------|------|
| Deal | `deals` | canonical (I1/I2 — статус/stage) | основной источник deal-полей |
| Deal | `deal_participants` | часть Deal Management | участники (ФИО, роль) для поиска |
| Organization | `compliance.organization_profiles` | Organization Domain (3-й контекст) | основной источник org-полей |
| Document | `public.document_intake` | **canonical source** (I3) | document identity + извлечённые поля (contract_number, buyer_name, seller_name, profile, total_price) |
| Document | `documents` (ORM) | read-проекция | файловые метаданные (file_name, mime_type, file_size), связь deal_id |
| Workflow | `deal_checkpoints` | Business Workflows (4-й контекст, I7) | checkpoints: stage, key, is_completed, due |
| Workflow | `deal_slas` | Business Workflows (I9) | SLA: stage_key, due_date, status |
| Workflow | `deal_workflows` / `playbook_definitions` | Business Workflows / Playbook (I6 read-only) | стадии workflow, определения |

**Принцип проекции:** D1 читает **существующие** таблицы напрямую через
Repository/Specification («виртуальные проекции»). Материализованные read-таблицы
**не требуются для v1** — данные уже нормализованы и индексированы. Если D1.3
покажет необходимость материализации (производительность), новые таблицы —
**только в Product Layer** (не Platform), с событийным обновлением через
существующие события (I10 outbox) и **без** новых писателей в canonical-таблицы.

### 3.2 Доступные агрегаты

Query-слой возвращает **агрегаты**, а не сырые строки:

| Агрегат | Состав | Источник |
|---------|--------|----------|
| `DealAggregate` | deal + участники (`deal_participants`) + контекст property (адрес) | `deals`, `deal_participants`, `properties` (JOIN) |
| `OrganizationProfile` | все профильные поля (frozen dataclass, compliance) | `compliance.organization_profiles` |
| `DocumentAggregate` | identity из `document_intake` + файловые метаданные + связанный deal_id | `public.document_intake`, `documents` (JOIN по document identity) |
| `WorkflowSummary` | stage + checkpoints (сводка: всего/выполнено) + SLA (due_date, status) | `deal_workflows`, `deal_checkpoints`, `deal_slas` |

### 3.3 Допустимые JOIN

Разрешены **только read-only JOIN по существующим FK/identity**, без обхода
sole-writer'ов:

| JOIN | Зачем | Ограничение |
|------|-------|-------------|
| `deals` ↔ `deal_participants` | участники в результатах поиска | read-only |
| `deals` ↔ `properties` | адрес/контекст недвижимости | read-only; property не является искомой сущностью D1 |
| `deals` ↔ `compliance.organization_profiles` | org-scope фильтрация | через `deals.organization_id` (FK, миграция 044) |
| `document_intake` ↔ `documents` | метаданные файла + deal_id | по document identity (I3); `documents` — проекция |
| `deal_checkpoints` / `deal_slas` ↔ `deals` | workflow-поиск по deal | read-only (I7/I9 — сервисы не мутируют) |

**Запрещено:**
- JOIN, ведущие к записи (никаких `INSERT/UPDATE/DELETE` в query-слое — I15).
- JOIN к `graph_nodes`/`graph_edges` (это Knowledge Runtime, D2).
- JOIN к `event_outbox` (I10 — публикация, не чтение для поиска).
- Обход `DealLifecycleService` для чтения статуса через прямые мутации — чтение
  статуса через SELECT допустимо и не нарушает I1/I2 (sole writer — про запись).

### 3.4 Границы projection vs domain (Freeze v4)

| Граница | Правило |
|---------|---------|
| **Query layer read-only** | I15: никаких записей из search-кода; новые query-роуты с записью запрещены |
| **Canonical sources неприкосновенны** | I3 (`document_intake`), I1/I2 (`deals.status/stage`), I13 (`graph_edges`), I14 (resolution) — D1 только читает |
| **Sole writers не дублируются** | D1 не создаёт «второй путь записи»; проекции не пишутся напрямую |
| **Замороженные контракты не меняются** | Q8 (`EntityDetail`, `SearchPage`, `ExplainResult`, `EdgeProvenance`) и query-контракты Freeze v4 §4 остаются как есть |
| **Новые read-представления** | только Product Layer, read-only, без новых writers |
| **Org visibility** | ADR-005/B2: сущность без `organization_id` в meta/поле при активном scope невидима |
| **События** | D1 не эмитит событий; не добавляет consumers (I10/I4/I5 — только существующие) |

---

## 4. Search Platform архитектура

### 4.1 Слои и поток

```
API Route (тонкий адаптер: валидация параметров)
  → SearchApplicationService (use case, владеет read-транзакцией)
      → Repository / Specification (построение SELECT + COUNT)
          → таблицы-проекции (раздел 3.1)
  → SearchResult (B4) → сериализация → JSON
```

- Никакой бизнес-логики в роутах.
- Ошибки — AppError, глобальный handler (B4 error-контракт).

### 4.2 Query layer поверх существующих Application Services

D1 **переиспользует** существующие read-пути, а не строит параллельный слой:

| Существующий сервис | Что даёт D1 | Модуль |
|---------------------|-------------|--------|
| `DealApplicationService` | per-entity поиск по deals (уже B4: filters + search + pagination) | `backend/application/deal_application_service.py` |
| `DealRepository` + `DealSpecification` | готовый Specification pattern | `backend/application/deal_repository.py` |
| `OrganizationApplicationService` | per-entity поиск по организациям | `backend/application/organization_application_service.py` |
| `DocumentApplicationService` / DocumentRepository | per-entity поиск по документам | `backend/application/document_application_service.py` |
| `WorkflowApplicationService` | per-entity поиск по workflow | `backend/application/workflow_application_service.py` |

**Universal Search** (`UniversalSearchService`, D1.4) — оркестратор: принимает
`SearchRequest`, делегирует в per-entity сервисы (параллельно или по
`entity_type`), объединяет результаты в единый `SearchResult` с
дискриминатором `entity_type`. **Не содержит SQL** — только оркестрация.

**Ключевое правило:** Query layer D1 **не дублирует** write-логику и не создаёт
новые Application Services там, где read-путь уже существует (B4 deals).
Новые сервисы — только там, где read-пути нет (universal orchestration).

### 4.3 НЕ raw SQL в роутерах

- **Запрет:** `text("SELECT ...")` / asyncpg/psycopg2 напрямую в роутах —
  нарушение B4 API Consolidation и принципа Application Layer mandatory
  (Freeze v4: роуты — тонкие адаптеры; бизнес-логика и data access в роутах
  запрещены — тот же принцип, что I7-делегирование для CheckpointService).
- **Проверка (grep-аудит после каждого изменения):**
  ```bash
  rg -n 'text\(\s*["\x27]' backend/api/ | grep -v test   # → пусто
  rg -n 'asyncpg\.connect|psycopg2\.connect' backend/api/ # → пусто (кроме legacy, вне D1)
  ```
- Весь data access — через Repository/Specification.

### 4.4 Repository/Specification pattern (как B4)

Повторяем проверенный B4-паттерн для каждой сущности:

```python
# backend/application/<entity>_repository.py
class <Entity>Specification(ABC):
    @abstractmethod
    def apply(self, stmt: Select) -> Select: ...

class TextSearchSpec(<Entity>Specification):
    def __init__(self, query: str, fields: tuple[str, ...]): ...
    def apply(self, stmt):
        pattern = f"%{self._query}%"
        return stmt.where(or_(*[col.ilike(pattern) for col in self._fields]))

class NotDeletedSpec(<Entity>Specification): ...

# Репозиторий возвращает PaginatedResult(items, total, limit, offset)
# — всегда COUNT + SELECT, без commit (транзакция — у Application Service).
```

- Спецификации композируются из `FilterSet.to_specs()` (B4 `DealFilterParams`).
- Repository **не делает commit** — read-only слой D1 открывает read-транзакцию
  в Application Service.
- Структура модулей — по образцу B4: `backend/application/<entity>_repository.py`.

---

## 5. Критерии готовности к реализации

D1.1 — Phase 0 (архитектура). Реализация начинается только после выполнения
всех трёх критериев.

### 5.1 Контракты зафиксированы

- [ ] `SearchRequest` / `SearchResult` / `QuerySpecification` / `FilterSet` /
      `SortSpec` / `PageSpec` — frozen dataclasses утверждены (раздел 2).
- [ ] B4-пагинация `{items, total, limit, offset}` подтверждена для всех
      per-entity эндпоинтов.
- [ ] Синхронизирован Freeze v4: раздел query-контрактов (§4) расширен
      записью о Universal Search (read-only, I15) — **без изменения**
      существующих контрактов; ADR не требуется, т.к. D1 не меняет
      замороженные решения (§6 stable surface) — только добавляет
      read-only query-контракт.
- [ ] Error-контракт (422 на невалидный ввод) подтверждён.

### 5.2 Read-side определён

- [ ] Таблицы чтения (раздел 3.1) согласованы — только существующие,
      canonical sources не тронуты.
- [ ] Агрегаты (3.2) и JOIN-карта (3.3) утверждены; запрещённые JOIN
      перечислены.
- [ ] Границы projection vs domain (3.4) проверены против Freeze v4
      (I1–I15, §6 stable surface) — нарушений нет.
- [ ] Решение по материализации проекций принято: v1 = «виртуальные
      проекции» (прямое read), материализация — только при необходимости
      в D1.3, таблицы в Product Layer.

### 5.3 Этапы реализации

| Этап | Содержание | Зависит от |
|------|------------|------------|
| **D1.2 — Модель** | frozen dataclasses: `SearchRequest`, `SearchResult`, `FilterSet`, `QuerySpecification`, `SortSpec`, `PageSpec` + unit-тесты (детерминизм, композиция спецификаций) | D1.1 ✅ |
| **D1.3 — Проекции (read-side)** | Repository/Specification для каждой сущности (Deal — адаптация B4, Organization, Document, Workflow); COUNT+SELECT; org-scope; тесты read-контрактов | D1.2 |
| **D1.4 — API** | Роуты: per-entity search-адаптация + `GET /api/v1/search` (UniversalSearchService); OpenAPI (description/examples); E2E-тесты; grep-аудит raw SQL | D1.3 |

Порядок строго топологический: D1.2 → D1.3 → D1.4. Каждый этап завершается
зелёным прогоном тестов и commit'ом.

### 5.4 GO/NO-GO

| Критерий | Проверка |
|----------|----------|
| Freeze v4 compliance | Ни один инвариант I1–I15 не затронут; write-side = 0 изменений |
| Контракты | Раздел 2 утверждён без открытых вопросов |
| Read-side | Раздел 3 утверждён; JOIN-карта и границы без «серых зон» |
| Raw SQL guard | Grep-аудит пуст; все запросы через Repository/Specification |
| Нет AI/векторов | D1 не содержит semantic/vector/AI — всё это в D2 |
| Нет событий | D1 не эмитит событий, не добавляет consumers |

---

## 6. Статус

| Пункт | Статус |
|-------|:------:|
| D1.1 Search Architecture Proposal | 📋 Draft (ожидает архитектурного ревью) |
| Контракты (раздел 2) | 📋 Кандидаты на фиксацию |
| Read-side (раздел 3) | 📋 Кандидаты на фиксацию |
| D1.2 — Модель | ⬜ Не начат |
| D1.3 — Проекции | ⬜ Не начат |
| D1.4 — API | ⬜ Не начат |

*Создан 2026-08-02. Base: Architecture Freeze v4 (HEAD `17f2696`).*
*Следующий документ: D1.2 — модель (после GO по D1.1).*
