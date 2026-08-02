---
status: Accepted
date: 2026-07-31
accepted: 2026-08-02
author: Architect (RealtorOS)
context: Program C Wave A — Entity Resolution Contract
based_on:
  - Architecture Freeze v2 (2026-07-31)
  - ADR-0007 (Entity Resolution Pipeline)
  - ADR-042 (Deal Lifecycle State Machine)
  - Program C Architecture Assessment (2026-07-31)
supersedes:
  - ADR-0007 § Decision (confidence thresholds and merge strategy refined)
extends: Architecture Freeze v2 §1.5 (Knowledge Runtime) — adds Entity Resolution Bounded Context
---

# ADR-051: Entity Resolution Contract — Canonical Identity, Confidence Levels, Merge Policy, Ownership

---

## 1. Контекст

### 1.1 Текущее состояние Entity Resolution

ADR-0007 (2026-06-07) определил 4-стадийный cascading pipeline для entity resolution:
- Stage 1: Exact match (phone, passport, cadastral, INN)
- Stage 2: Fuzzy string match (pg_trgm + Levenshtein + Soundex)
- Stage 3: Embedding similarity (pgvector, multilingual-e5-small, 384d)
- Stage 4: Review & Merge (confidence scoring + human review)

Реализация частичная: `EntityResolutionService` (`backend/ai/resolution/__init__.py`) покрывает только person и property через SequenceMatcher. `CandidateFinder` (`domain/deal_resolution/candidate_finder.py`) работает в DDD-слое deal resolution. `DealContextResolver` оркестрирует resolution для сделки. Knowledge Runtime (graph_nodes/graph_edges) синхронизирует сущности, но не участвует в resolution-решениях.

**Чего нет:**
- ❌ Нет канонического определения, что является Entity в системе
- ❌ Нет формализованных identity rules per entity type (что делает два Client'a одним и тем же?)
- ❌ Нет контракта на matching confidence levels (EXACT, HIGH, MEDIUM, LOW) — ADR-0007 использует плавающие пороги
- ❌ Нет формальной merge policy (кто побеждает при конфликте значений?)
- ❌ Нет ownership model для Entity Resolution как bounded context
- ❌ Нет lifecycle для resolution-решения (создание → matching → merging → retiring)
- ❌ Нет audit trail per resolution decision

### 1.2 Почему сейчас

Program C строит Knowledge Graph vNext. Entity Resolution — краеугольный камень: неправильное объединение сущностей ломает граф. Без формального контракта resolution-решения принимаются ad-hoc, что приводит к:
- Дубликатам клиентов с разными написаниями ФИО
- Потере связей между документами и правильными сущностями
- Невозможности аудита — непонятно, почему система решила, что Иванов И.И. и Иванов Иван Иванович — один человек

Architecture Freeze v2 фиксирует 7 bounded contexts. Entity Resolution логически выделяется в 8-й — он владеет decisions о тождественности сущностей.

### 1.3 Что решает ADR-051

ADR-051 определяет:
1. **Каноническое определение Entity** — какие типы сущностей подлежат resolution
2. **Canonical identity per entity type** — что делает две записи одной и той же сущностью
3. **Matching confidence taxonomy** — EXACT, HIGH, MEDIUM, LOW (дискретные уровни)
4. **Merge policy** — auto-merge vs manual review, правила разрешения конфликтов
5. **Conflict resolution** — кто побеждает при противоречивых значениях полей
6. **Ownership** — Entity Resolution как bounded context, владелец resolution-решений
7. **Lifecycle** — создание → matching → merging → retiring resolution-записи

---

## 2. Решение

### 2.1 Определение Entity

**Entity** — доменный объект, обладающий собственной идентичностью (identity), независимой от атрибутов. Два экземпляра одного Entity type с разными идентификаторами могут представлять один и тот же реальный объект.

**Entity types, подлежащие resolution:**

| Entity Type | DB Table | Описание | Приоритет resolution |
|-------------|----------|----------|:---:|
| **Client** | `clients` | Физическое лицо (покупатель/продавец) | P0 — наибольший источник дубликатов |
| **Property** | `properties` | Объект недвижимости | P0 — кадастровый номер даёт точное совпадение |
| **Organization** | `clients` (is_organization=true) | Юридическое лицо (застройщик, банк, агентство) | P1 — меньше дубликатов из-за ИНН |
| **Deal** | `deals` | Сделка между сторонами | P2 — редко дублируется; bridge через document_id |

**Что НЕ является Entity для resolution:**
- Document — документ всегда уникален (checksum), не требует resolution
- User — пользователь системы (аутентифицирован), не требует resolution
- Lead — маркетинговый лид; resolution происходит при конвертации в Client
- Task/Checkpoint/SLA — операционные сущности, не требуют resolution

### 2.2 Canonical Identity per Entity Type

#### Client: INN + full_name fuzzy match

Каноническая идентичность клиента определяется комбинацией:

| Признак | Вес | Тип совпадения | Примечание |
|---------|-----|---------------|------------|
| **ИНН** (inn) | 0.40 | Exact | 12 цифр для ФЛ. Если совпадает → это один человек |
| **Паспорт** (passport_series + passport_number) | 0.30 | Exact | 4516 123456 — уникален |
| **Телефон** (phone) | 0.20 | Exact (нормализованный) | +79161234567; может быть общим (семейный) |
| **ФИО** (full_name) | 0.25 | Fuzzy (trigram ≥ 0.75) | Иванов Иван Иванович vs Иванов И.И. |
| **Email** | 0.15 | Exact (lowercase) | Менее надёжен — люди меняют email |
| **Telegram ID** | 0.15 | Exact | Привязка к боту |
| **Дата рождения** | 0.15 | Exact | Дополнительный подтверждающий признак |

**Правило:** Два Client'a считаются одним, если:
- ИНН совпадает (EXACT), ИЛИ
- Паспорт совпадает (EXACT), ИЛИ
- Телефон + ФИО fuzzy ≥ 0.80 (HIGH), ИЛИ
- ФИО fuzzy ≥ 0.90 + Дата рождения exact (HIGH)

**Важно:** ИНН — наиболее надёжный идентификатор для граждан РФ. Паспорт — второй по надёжности. Телефон может меняться, поэтому требует подтверждения ФИО.

#### Property: cadastral_number exact match

Каноническая идентичность объекта недвижимости:

| Признак | Вес | Тип совпадения | Примечание |
|---------|-----|---------------|------------|
| **Кадастровый номер** (cadastral_number) | 0.60 | Exact (после нормализации) | 77:01:0004545:1234 — уникален в пределах РФ |
| **Адрес** (address) | 0.30 | Fuzzy (trigram ≥ 0.70) + embedding cosine ≥ 0.85 | ул. Ленина, д. 5 vs Ленина 5 |
| **Площадь + комнаты** (area_total + rooms) | 0.15 | Numeric tolerance 5% + exact rooms | 54.2 m², 2 rooms vs 54.0 m², 2 rooms |
| **Владелец** (owner_id) | 0.15 | Client match (delegated to Client resolution) | Тот же владелец = тот же объект (слабо) |

**Правило:** Два Property считаются одним, если:
- Кадастровый номер совпадает (EXACT), ИЛИ
- Адрес fuzzy ≥ 0.85 + Площадь tolerance ≤ 5% + Комнаты exact (HIGH)

**Нормализация кадастрового номера:** Удалить пробелы и двоеточия → сравнить чистые цифры. `77:01:0004545:1234` → `770100045451234`.

#### Organization: INN + name match

Каноническая идентичность организации:

| Признак | Вес | Тип совпадения | Примечание |
|---------|-----|---------------|------------|
| **ИНН** (inn) | 0.50 | Exact | 10 цифр для ЮЛ. Уникален |
| **ОГРН** (ogrn) | 0.30 | Exact | 13 цифр. Уникален |
| **Наименование** (name) | 0.25 | Fuzzy (trigram ≥ 0.80) | ООО «Ромашка» vs Общество с ограниченной ответственностью «Ромашка» |
| **Юридический адрес** | 0.15 | Fuzzy address (trigram ≥ 0.70) | Вторичный признак |

**Правило:** Две Organization считаются одной, если:
- ИНН совпадает (EXACT), ИЛИ
- ОГРН совпадает (EXACT), ИЛИ
- Наименование fuzzy ≥ 0.85 (HIGH) — для случаев, когда ИНН не извлечён

#### Deal: document_id canonical bridge

Сделка — составная сущность. Её идентичность определяется не внутренними атрибутами, а тем, какие документы её образуют.

| Признак | Вес | Тип совпадения | Примечание |
|---------|-----|---------------|------------|
| **document_id** (canonical bridge) | 0.50 | Exact | Документ, из которого создана сделка |
| **property_id + client_ids** | 0.35 | Exact composite | Тот же объект + те же стороны |
| **Дата сделки** (start_date) | 0.15 | Exact ± 7 дней | Дополнительный признак |

**Правило:** Два Deal считаются одним, если:
- document_id совпадает (EXACT — promoted_deal_id), ИЛИ
- property_id + все client_ids совпадают + start_date в пределах 7 дней (HIGH)

**Bridge-модель:** Deal не имеет собственного уникального естественного ключа. document_id выступает как canonical bridge — один документ порождает одну сделку. Если два документа refer к одной сделке, они связываются через deal_id, а не через resolution.

### 2.3 Matching Confidence Taxonomy

ADR-0007 использовал непрерывные числовые пороги (0.85, 0.75, 0.50). ADR-051 вводит **дискретную таксономию** для предсказуемости и аудируемости:

| Уровень | Обозначение | Диапазон score | Действие | Требует review? |
|---------|------------|---------------|----------|:---:|
| **EXACT** | Детерминированное совпадение | 0.95–1.00 | Auto-merge | ❌ |
| **HIGH** | Высокая уверенность | 0.80–0.94 | Auto-merge с нотификацией | ❌ (нотификация) |
| **MEDIUM** | Средняя уверенность | 0.50–0.79 | Human review | ✅ |
| **LOW** | Низкая уверенность | 0.20–0.49 | Human review + caution | ✅ |
| **NONE** | Совпадений не найдено | 0.00–0.19 | Новый entity | ❌ |

**Правила перехода между уровнями:**

1. **EXACT → HIGH**: Если единственный exact-признак (телефон) даёт 0.99, но ФИО различается (trigram < 0.50) → downgrade до MEDIUM (возможна смена номера)
2. **HIGH → MEDIUM**: Если два кандидата имеют HIGH confidence к одному extracted entity → конфликт, downgrade до MEDIUM
3. **MEDIUM → HIGH**: Если human review подтверждает match → upgrade до HIGH, auto-merge применяется
4. **LOW → MEDIUM**: Если embedding similarity ≥ 0.85 при LOW string similarity → upgrade до MEDIUM

**Weighted confidence formula:**

```
combined_confidence = 1.0 - Π(1.0 - w_i)
```

где `w_i` — вес каждого совпавшего признака. Пример:
- ИНН exact (0.40) + ФИО fuzzy 0.85 (0.25 × 0.85 = 0.2125)
- combined = 1.0 - (1.0 - 0.40) × (1.0 - 0.2125) = 1.0 - 0.60 × 0.7875 = 0.5275
- Результат: MEDIUM (только ИНН без сильного ФИО)

**Пенальти за конфликт:** Если признаки указывают на разных кандидатов (телефон → Client A, ФИО → Client B), combined умножается на 0.7.

### 2.4 Merge Policy

#### Стратегии слияния

| Стратегия | Описание | Применяется к |
|-----------|----------|---------------|
| **enrich** | Заполнить пустые поля, не перезаписывать существующие | Client, Property |
| **enrich_verify** | Заполнить пустые + проверить консистентность заполненных | Property (площадь, комнаты) |
| **no_automerge** | Никогда не сливать автоматически | Deal |
| **union** | Объединить списки (tags, photos, documents) | Client (tags), Property (photos) |
| **append** | Дописать в текстовое поле с пометкой источника | Client (notes), Property (notes) |

#### Merge Conflict Resolution

При конфликте значений (оба источника имеют непустые, но разные значения):

| Тип поля | Стратегия | Пример |
|----------|-----------|--------|
| **immutable** | Никогда не перезаписывать | `id`, `created_at`, `entity_type` |
| **db_wins** | Значение в БД всегда побеждает | `status`, `source` |
| **manual_review** | Требуется решение оператора | `full_name` (разные ФИО для одного паспорта) |
| **keep_both** | Сохранить оба значения | `phone` — добавить как secondary |
| **higher_confidence** | Побеждает значение с более высокой confidence extraction | `address`, `area_total` |
| **most_recent** | Побеждает более новое значение (по document date) | `email`, `employer` |

### 2.5 Ownership: Entity Resolution Bounded Context

Entity Resolution выделяется в **самостоятельный Bounded Context** (8-й):

| Аспект | Значение |
|--------|----------|
| **Канонический источник** | `entity_resolutions` table (resolution decisions) |
| **Владелец** | `EntityResolutionService` — единственный writer resolution-решений |
| **Модель** | MatchRequest → CandidateSearch → SignalCollection → ResolutionDecision |
| **Исходящие события** | `entity.resolved`, `entity.merged`, `entity.review_needed` |
| **Потребляемые события** | `document.analyzed` (extraction complete), `entity.created` (новый entity) |
| **Граница** | Entity Resolution владеет **решениями о тождественности**. Он НЕ владеет самими сущностями (Client, Property, etc.) |

**Интеграция с другими bounded contexts:**

| Bounded Context | Как взаимодействует |
|:----------------|:--------------------|
| **Document Intake** | После extraction → Entity Resolution получает extracted entities |
| **Deal Management** | При promote_to_deal → Entity Resolution резолвит Property + Clients |
| **Knowledge Runtime** | При entity.resolved → синхронизирует graph_nodes (merge/update) |
| **Organization Domain** | Organization resolution при создании/обновлении profile |

### 2.6 Lifecycle Resolution-решения

Каждое resolution-решение проходит жизненный цикл:

```
PENDING → SEARCHING → SCORING → DECIDED → APPLIED
                                  ↓
                           NEEDS_REVIEW → IN_REVIEW → DECIDED → APPLIED
                                  ↓
                           RETIRED (решение отозвано)
```

| Статус | Описание | Кто меняет |
|--------|----------|------------|
| **PENDING** | Запрос на resolution создан, ожидает обработки | Система (автоматически) |
| **SEARCHING** | Поиск кандидатов по identity rules | ResolutionPipeline |
| **SCORING** | Вычисление confidence по всем сигналам | ResolutionScorer |
| **DECIDED** | Решение принято (auto_merge или new_entity) | ResolutionScorer |
| **NEEDS_REVIEW** | Требуется human review (MEDIUM/LOW confidence) | ResolutionScorer |
| **IN_REVIEW** | Оператор просматривает кандидатов | Human (назначение) |
| **APPLIED** | Решение применено — merge выполнен или entity создан | EntityMerger |
| **RETIRED** | Решение отозвано (ошибка, пересмотр) | Оператор или Supervisor |

**Audit trail:** Каждый переход статуса записывается в `resolution_audit_log`:
- `resolution_id` — ссылка на entity_resolutions
- `from_status` / `to_status` — переход
- `actor` — system | user_id
- `reason` — текстовое обоснование
- `timestamp` — когда произошло
- `details` — JSONB с дополнительным контекстом

---

## 3. Последствия

### 3.1 Positive

✅ **Формальная identity model** — каждый entity type имеет задокументированные правила идентичности; нет ad-hoc решений

✅ **Дискретная confidence taxonomy** — EXACT/HIGH/MEDIUM/LOW предсказуемы и аудируемы; упрощает human review

✅ **Чёткая merge policy** — определено, какие поля как сливаются; устранена неоднозначность при конфликтах

✅ **Entity Resolution как Bounded Context** — изолированная ответственность; не размазана по Document/Deal/Knowledge слоям

✅ **Audit trail** — каждое resolution-решение имеет полную историю; reversibility (RETIRED статус)

✅ **Conflict resolution rules** — формализовано, кто побеждает при конфликте значений; нет потери данных (keep_both для телефонов)

### 3.2 Negative

❌ **Усложнение архитектуры** — +1 bounded context, +3 таблицы (entity_resolutions, resolution_reviews, resolution_audit_log)

❌ **Миграция существующих данных** — существующие clients/properties/deals не имеют resolution-записей; потребуется backfill

❌ **Двойная запись** — resolution-решение записывается и в entity_resolutions, и в Knowledge Graph (graph_nodes); риск рассинхронизации

❌ **Human review bottleneck** — MEDIUM-confidence случаи требуют оператора; при высоком потоке документов возможна очередь

### 3.3 Влияние на Bounded Contexts

| Bounded Context | Влияние |
|:----------------|:--------|
| **Entity Resolution** (NEW) | Новый контекст. Владеет resolution decisions. API: resolve, review, merge, retire. |
| **Document Intake** | После extraction → вызывает Entity Resolution API. Без изменений в document lifecycle. |
| **Deal Management** | `promote_to_deal` → вызывает Entity Resolution для Property + Clients. Существующий flow сохраняется. |
| **Knowledge Runtime** | Подписывается на `entity.resolved` и `entity.merged`. GraphSyncConsumer обновляет graph_nodes. |
| **Organization Domain** | Organization resolution при создании profile. Аддитивное изменение. |

### 3.4 Совместимость

| Слой | Статус | Примечание |
|:-----|:-------|:-----------|
| **ADR-0007** | ⚠️ Уточняется | 4-stage pipeline остаётся; confidence taxonomy детализируется; merge policy формализуется |
| **API** | ✅ Совместимо | Новые endpoints аддитивны |
| **Event Backbone** | ✅ Совместимо | Новые события `entity.resolved`, `entity.merged`, `entity.review_needed` — без существующих consumer'ов |
| **Database** | ⚠️ Новые таблицы | `entity_resolutions`, `resolution_reviews`, `resolution_audit_log` — новые, не затрагивают существующие |
| **Knowledge Runtime** | ⚠️ Адаптация | GraphSyncConsumer должен обрабатывать merge-события (перепривязка рёбер) |

---

## 4. Статус

**Accepted** — принято 2026-08-02 (Program C, Wave A review). Контракт и data-модель заморожены (Architecture Freeze v3 §1.1); event-driven pipeline (`entity.resolved` → SAME_AS) реализован в Wave B; human-review UI и embedding-based matching (ADR-0007 Stage 3) — Program D.

---

## 5. Связь с другими ADR

| ADR | Отношение |
|:----|:----------|
| ADR-0007 | Уточняет confidence taxonomy, merge policy, formal identity rules |
| ADR-001 | Event Backbone — `entity.resolved` и `entity.merged` добавляются как новые события |
| ADR-042 | Deal Lifecycle — resolution вызывается при promote_to_deal и deal context resolution |
| ADR-030 | Append-only Event Log — resolution audit log как append-only журнал |
| ADR-005 | Multi-org изоляция — resolution в рамках organization_id |

---

## Appendix A: Сравнение ADR-0007 и ADR-051

| Аспект | ADR-0007 (2026-06-07) | ADR-051 (2026-07-31) |
|:-------|:----------------------|:---------------------|
| **Confidence** | Непрерывные пороги: 0.85, 0.75, 0.50 | Дискретная таксономия: EXACT, HIGH, MEDIUM, LOW, NONE |
| **Identity** | Неявные правила через resolution_fields | Формальные canonical identity rules per entity type |
| **Merge** | enrich для Client/Property, no_automerge для Deal | 5 стратегий + conflict resolution matrix |
| **Ownership** | Размазано по extraction pipeline | Выделенный Entity Resolution Bounded Context |
| **Lifecycle** | Нет | PENDING → SEARCHING → … → APPLIED / RETIRED |
| **Audit** | merge_log JSONB в entity_resolutions | resolution_audit_log table + resolution_reviews |
| **Conflict** | Не формализован | 6 стратегий: immutable, db_wins, manual_review, keep_both, higher_confidence, most_recent |

## Appendix B: Основание

| Документ | Роль |
|----------|------|
| `docs/adr/0007-entity-resolution.md` | Оригинальный ADR — pipeline design, confidence scoring |
| `docs/architecture/entity_resolution.md` | Детальная архитектура — matchers, schema, merge logic |
| `docs/architecture/program-c-knowledge-graph-assessment.md` | Program C assessment — gaps analysis |
| `docs/architecture/architecture-freeze-v2.md` | Architecture Freeze v2 — bounded contexts, ownership |
| `docs/domain/entities.md` | Domain entities overview |
